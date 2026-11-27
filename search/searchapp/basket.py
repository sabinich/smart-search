"""Evaluate a normalized order-line export and optionally publish aggregate pair evidence."""

import csv
import hashlib
import hmac
import json
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import combinations
from typing import TextIO


DEFAULT_MIN_SUPPORT = 5
DEFAULT_MIN_LIFT = 1.5
OTHER_STATUSES = {"pending", "qualified", "confirmed", "completed", "cancelled", "lost", "refunded", "partially_refunded"}
FIELDS = {"order_id", "status", "offer_id", "quantity"}


@dataclass(frozen=True)
class BasketData:
    source: str
    order_ids: frozenset[str]
    paid_baskets: dict[str, frozenset[str]]

    @property
    def offer_ids(self) -> set[str]:
        return {offer_id for offers in self.paid_baskets.values() for offer_id in offers}


@dataclass(frozen=True)
class BasketPair:
    offer_a: str
    offer_b: str
    support_count: int
    count_a: int
    count_b: int
    support_fraction: float
    lift: float


@dataclass(frozen=True)
class BasketReport:
    source: str
    fingerprint: str
    basket_count: int
    mapped_basket_count: int
    unmapped_offer_count: int
    min_support: int
    min_lift: float
    pairs: tuple[BasketPair, ...]


def read_baskets(stream: TextIO, *, source: str, secret: bytes) -> BasketData:
    """Load one final-state snapshot. Raw order IDs are scoped and HMACed as lines are read."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", source):
        raise ValueError("Use a lowercase source namespace of 1–64 letters, digits, hyphens or underscores")
    if len(secret) < 32:
        raise ValueError("Configure a basket secret with at least 32 bytes")
    order_key = hmac.new(secret, b"softline-basket-order:v1\0" + source.encode(), "sha256").digest()
    reader = csv.DictReader(stream, strict=True)
    statuses = {}
    paid = defaultdict(set)
    try:
        if len(reader.fieldnames or ()) != len(FIELDS) or set(reader.fieldnames or ()) != FIELDS:
            raise ValueError("CSV must have order_id,status,offer_id,quantity columns")
        for row in reader:
            line = reader.line_num
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"CSV line {line} has the wrong number of columns")
            order_id, status, offer_id, quantity = (row[field].strip() for field in ("order_id", "status", "offer_id", "quantity"))
            if not order_id or len(order_id) > 256 or "\0" in order_id:
                raise ValueError(f"Invalid order_id at CSV line {line}")
            if not offer_id or len(offer_id) > 128 or "\0" in offer_id:
                raise ValueError(f"Invalid offer_id at CSV line {line}")
            if not re.fullmatch(r"[1-9][0-9]{0,17}", quantity):
                raise ValueError(f"Invalid quantity at CSV line {line}. Use a positive integer")
            status = status.lower()
            if status != "paid" and status not in OTHER_STATUSES:
                raise ValueError(f"Unmapped order status at CSV line {line}")
            order = hmac.new(order_key, order_id.encode(), "sha256").hexdigest()
            if statuses.setdefault(order, status) != status:
                raise ValueError(f"Order has conflicting final statuses at CSV line {line}")
            if status == "paid":
                paid[order].add(offer_id)
    except (csv.Error, UnicodeError) as error:
        raise ValueError(f"Invalid UTF-8 CSV near line {reader.line_num}") from error
    return BasketData(source, frozenset(statuses), {order: frozenset(offers) for order, offers in paid.items()})


def validate_thresholds(min_support: int, min_lift: float) -> None:
    if min_support < 2 or not math.isfinite(min_lift) or min_lift <= 1:
        raise ValueError("Use min-support of at least 2 and finite min-lift greater than 1")


def mine_pairs(
    data: BasketData, known_offer_ids: set[str], *,
    min_support: int = DEFAULT_MIN_SUPPORT, min_lift: float = DEFAULT_MIN_LIFT,
) -> BasketReport:
    """Count distinct baskets, including singles and baskets with no current catalog IDs."""
    validate_thresholds(min_support, min_lift)
    known = data.offer_ids & known_offer_ids
    digest = hashlib.sha256()
    digest.update(json.dumps([data.source, sorted(known)]).encode())
    for order, offers in sorted(data.paid_baskets.items()):
        digest.update(json.dumps([order, sorted(offers)]).encode())

    total = len(data.paid_baskets)
    mapped = [offers & known for offers in data.paid_baskets.values()]
    counts = Counter(offer_id for offers in mapped for offer_id in offers)
    frequent = {offer_id for offer_id, count in counts.items() if count >= min_support}
    cooccurrences = Counter(pair for offers in mapped for pair in combinations(sorted(offers & frequent), 2))
    pairs = []
    for (offer_a, offer_b), support in cooccurrences.items():
        count_a, count_b = counts[offer_a], counts[offer_b]
        lift = support * total / (count_a * count_b)
        if support >= min_support and lift >= min_lift:
            pairs.append(BasketPair(offer_a, offer_b, support, count_a, count_b, support / total, lift))
    pairs.sort(key=lambda pair: (-pair.support_count, -pair.lift, pair.offer_a, pair.offer_b))
    return BasketReport(data.source, digest.hexdigest(), total, sum(map(bool, mapped)),
                        len(data.offer_ids - known), min_support, min_lift, tuple(pairs))


def evaluate_holdout(
    training: BasketData, report: BasketReport, holdout: BasketData, known_offer_ids: set[str], *, k: int = 4,
) -> dict:
    """Use other exact offers in each held-out paid basket as observed relevance labels."""
    if training.source != holdout.source or training.source != report.source:
        raise ValueError("Training and holdout must have the same source namespace")
    if training.order_ids & holdout.order_ids:
        raise ValueError("Training and holdout order IDs overlap")
    if k < 1:
        raise ValueError("Use a positive holdout k")
    ranked = defaultdict(list)
    for pair in report.pairs:
        ranked[pair.offer_a].append((-pair.support_count, -pair.lift, pair.offer_b))
        ranked[pair.offer_b].append((-pair.support_count, -pair.lift, pair.offer_a))
    predictions = {anchor: {target for _, _, target in sorted(rows)[:k]} for anchor, rows in ranked.items()}
    eligible = evaluated = covered = 0
    recall = 0.0
    for offers in holdout.paid_baskets.values():
        offers = offers & known_offer_ids
        if len(offers) < 2:
            continue
        eligible += 1
        for anchor in sorted(offers):
            targets = offers - {anchor}
            recommended = predictions.get(anchor, set())
            recall += len(targets & recommended) / len(targets)
            evaluated += 1
            covered += bool(recommended)
    return {"k": k, "eligible_baskets": eligible, "evaluated_anchors": evaluated,
            "anchors_with_recommendations": covered, "recall_at_k": recall / evaluated if evaluated else None}


def catalog_offer_ids(conn, offer_ids: set[str]) -> set[str]:
    """Resolve exact IDs from the local catalog, including unavailable historical items."""
    if not offer_ids:
        return set()
    return {row["offer_id"] for row in conn.execute(
        "SELECT offer_id FROM catalog_offers WHERE offer_id = ANY(%s::text[])", (sorted(offer_ids),)
    )}


def publish_basket_report(conn, report: BasketReport) -> bool:
    """Atomically replace the active cohort with aggregate rows. Return whether it changed."""
    with conn.transaction():
        conn.execute("LOCK TABLE recommendation_basket_snapshot IN SHARE ROW EXCLUSIVE MODE")
        current = conn.execute("""
            SELECT fingerprint, min_support, min_lift FROM recommendation_basket_snapshot WHERE singleton
        """).fetchone()
        revision = (report.fingerprint, report.min_support, report.min_lift)
        if current and revision == (current["fingerprint"], current["min_support"], current["min_lift"]):
            return False
        conn.execute("DELETE FROM recommendation_basket_pairs")
        conn.execute("""
            INSERT INTO recommendation_basket_snapshot
                (source, fingerprint, basket_count, mapped_basket_count, unmapped_offer_count, min_support, min_lift)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (singleton) DO UPDATE SET
                source = EXCLUDED.source, fingerprint = EXCLUDED.fingerprint, basket_count = EXCLUDED.basket_count,
                mapped_basket_count = EXCLUDED.mapped_basket_count, unmapped_offer_count = EXCLUDED.unmapped_offer_count,
                min_support = EXCLUDED.min_support, min_lift = EXCLUDED.min_lift, published_at = clock_timestamp()
        """, (report.source, report.fingerprint, report.basket_count, report.mapped_basket_count,
              report.unmapped_offer_count, report.min_support, report.min_lift))
        if report.pairs:
            with conn.cursor().copy("""
                COPY recommendation_basket_pairs (offer_a, offer_b, support_count, count_a, count_b, lift) FROM STDIN
            """) as copy:
                for pair in report.pairs:
                    copy.write_row((pair.offer_a, pair.offer_b, pair.support_count, pair.count_a, pair.count_b, pair.lift))
    return True
