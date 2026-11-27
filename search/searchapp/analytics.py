"""Search receipts, attributed events, and protected analyst reports."""

import re
import unicodedata
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from math import isfinite
from secrets import compare_digest
from typing import Annotated, Literal, get_args
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from .analytics_commerce import COMMERCE_REPORT, record_order_line, record_review


router = APIRouter(prefix="/api/v1")
_bearer = HTTPBearer(auto_error=False)

ResultGroup = Literal["primary", "alternatives", "complements", "variants", "bought_together"]
SearchRoute = Literal[
    "exact", "lexical", "adaptive", "hybrid", "semantic", "graph", "fallback",
    "catalog_title", "catalog_glossary", "catalog_capability",
    "clarify", "navigation", "error", "other",
]
ChartGroup = Literal["day", "route", "status"]
JourneyStage = Literal["served_result", "impression", "click", "quote", "order", "paid"]
FilterUse = Literal["with_filters", "without_filters"]
ProductView = Literal["offer", "position"]
ProductSort = Literal["impressions", "clicks", "ctr", "quote_requests", "linked_purchases", "paid_conversion"]
ChartMetric = Literal[
    "searches", "no_match", "clarify", "navigation", "errors", "no_match_rate", "p50_ms", "p95_ms",
    "served_results", "impressions", "impression_coverage", "clicks", "ctr", "quote_requests", "linked_purchases",
    "reformulations", "recovered_searches", "search_ctr", "quote_search_rate", "paid_search_rate",
]

_REASONS = frozenset({
    "empty_query", "too_short", "ambiguous", "ambiguous_query", "ambiguous_sku", "ambiguous_recovery",
    "missing_constraints", "missing_required_attribute", "conflicting_constraints",
    "invalid_filters", "filters_excluded_all", "no_eligible_offers", "no_candidates",
    "no_match", "no_named_offer", "unsupported_requirement", "catalog_gap", "out_of_stock",
    "low_confidence", "timeout", "technical_error", "semantic_unavailable",
    "catalog_match", "catalog_navigation", "exact_code",
})
_TIMING_STAGES = frozenset({
    "total", "normalize", "parse", "filters", "exact", "lexical", "embedding",
    "vector", "semantic", "adaptive", "hybrid", "graph", "rank", "rerank", "db", "assist", "discovery",
    "priced_search", "quote_search",
})
_SAFE_TERMS = frozenset({
    "1с", "1c", "adobe", "autodesk", "backup", "cad", "corel", "eset", "exchange",
    "kaspersky", "linux", "microsoft", "office", "oracle", "postgresql", "r7", "server",
    "sql", "visio", "vmware", "vpn", "windows", "антивирус", "архиватор", "облако",
    "лицензия", "лицензии", "продление", "сервер", "сапр",
})
_CONTACT_TEXT = re.compile(r"(?:\S+@\S+|(?:https?://|www\.)\S+|(?<!\w)\+?[\d(][\d().\s-]{7,}\d(?!\w))", re.I)
_WORD = re.compile(r"[^\W_]+")
_METRIC_LABELS = {
    "searches": ("Submitted searches", "count"),
    "no_match": ("No-match searches", "count"),
    "clarify": ("Searches requiring clarification", "count"),
    "navigation": ("Searches returning a navigation link", "count"),
    "errors": ("Search errors", "count"),
    "no_match_rate": ("No-match share of resolved searches", "ratio"),
    "p50_ms": ("Median latency", "ms"),
    "p95_ms": ("95th-percentile latency", "ms"),
    "served_results": ("Served placements", "count"),
    "impressions": ("Observed rendered placements", "count"),
    "impression_coverage": ("Share of searches with results that reported an impression", "ratio"),
    "clicks": ("Placements with a click", "count"),
    "ctr": ("Share of rendered placements with a click", "ratio"),
    "quote_requests": ("Placements with a quote request", "count"),
    "linked_purchases": ("Linked orders with confirmed payment", "count"),
    "reformulations": ("Searches linked to a previous search in the same widget", "count"),
    "recovered_searches": ("Searches with results following an unresolved search", "count"),
    "search_ctr": ("Share of searches with a visible result that was clicked", "ratio"),
    "quote_search_rate": ("Share of searches with a quote request", "ratio"),
    "paid_search_rate": ("Share of searches with an observed linked payment", "ratio"),
}


def _offer_id(value: object) -> str:
    if type(value) is int or isinstance(value, UUID):
        value = str(value)
    if not isinstance(value, str) or not 1 <= len(value) <= 256 or not value.isprintable() or not value.strip():
        raise ValueError("offer_id must be a nonempty catalog identifier")
    return value


class _Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    search_id: UUID
    result_group: ResultGroup
    position: Annotated[int, Field(strict=True, ge=1, le=2_147_483_647)]
    offer_id: str

    @field_validator("offer_id", mode="before")
    @classmethod
    def normalize_offer_id(cls, value: object) -> str:
        return _offer_id(value)


class _BrowserEvent(_Selection):
    event_id: UUID
    event_type: Literal["impression", "click", "quote"]


class _OrderStatus(_Selection):
    event_id: UUID
    order_id: UUID
    source: Literal["order", "crm"]
    status: Literal["pending", "qualified", "confirmed", "paid", "completed", "cancelled", "lost"]
    occurred_at: AwareDatetime


class _CommerceEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    source: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")]
    offer_id: str
    occurred_at: AwareDatetime

    @field_validator("offer_id", mode="before")
    @classmethod
    def normalize_offer_id(cls, value: object) -> str:
        return _offer_id(value)


class _OrderLineEvent(_CommerceEvent):
    order_id: UUID
    line_id: UUID
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
    paid_at: AwareDatetime
    status: Literal["paid", "partially_refunded", "refunded", "cancelled"]
    net_units: Annotated[int | None, Field(strict=True, ge=0, le=1_000_000_000)] = None
    net_revenue: Annotated[Decimal | None, Field(ge=0, lt=1_000_000_000_000, max_digits=18, decimal_places=6)] = None

    @field_validator("net_revenue", mode="before")
    @classmethod
    def require_exact_decimal(cls, value):
        if value is not None and (not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,6})?", value)):
            raise ValueError("net_revenue must be a decimal string in major currency units")
        return value

    @model_validator(mode="after")
    def validate_line_state(self):
        if self.occurred_at < self.paid_at:
            raise ValueError("occurred_at must be on or after paid_at")
        if self.status in ("refunded", "cancelled") and (self.net_units or self.net_revenue):
            raise ValueError("fully refunded or cancelled lines cannot have a remaining amount or quantity")
        return self


class _ReviewEvent(_CommerceEvent):
    review_id: UUID
    reviewed_at: AwareDatetime
    published: Annotated[bool, Field(strict=True)]
    verified_purchase: Annotated[bool, Field(strict=True)]
    rating: Annotated[int | None, Field(strict=True, ge=1, le=5)] = None

    @model_validator(mode="after")
    def validate_review_state(self):
        if self.occurred_at < self.reviewed_at:
            raise ValueError("occurred_at must be on or after reviewed_at")
        if self.published and self.rating is None:
            raise ValueError("published reviews require a rating")
        return self


def _require_token(expected, response, credentials):
    if isinstance(expected, SecretStr):
        expected = expected.get_secret_value()
    if not (
        isinstance(expected, str) and expected.strip() and credentials
        and compare_digest(expected.encode(), credentials.credentials.encode())
    ):
        raise HTTPException(401, "Bearer token required", headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"})
    response.headers["Cache-Control"] = "no-store"


def _require_admin(
    request: Request, response: Response,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> None:
    _require_token(getattr(request.app.state.settings, "analytics_token", None), response, credentials)


def _require_orders(
    request: Request, response: Response,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> None:
    _require_token(getattr(request.app.state.settings, "orders_token", None), response, credentials)


def _duration(value: object) -> float | None:
    if type(value) not in (int, float):
        return None
    try:
        duration = float(value)
    except OverflowError:
        return None
    return duration if isfinite(duration) and duration >= 0 else None


def _catalog_title(value: object) -> str:
    if not isinstance(value, str):
        return ""
    clean = "".join(character if character.isprintable() else " " for character in value)
    return " ".join(_CONTACT_TEXT.sub(" ", clean).split())[:160]


def record_search(
    connection: Connection, search_id: UUID, request: dict, response: dict, elapsed_ms: float,
) -> None:
    """Write an immutable receipt on the caller's connection before returning the search response."""
    query = unicodedata.normalize("NFKC", str(request.get("query") or "")).casefold()
    terms = sorted(_SAFE_TERMS.intersection(_WORD.findall(_CONTACT_TEXT.sub(" ", query))))
    session_id = request.get("session_id")
    filters = request.get("filters")
    has_filters = isinstance(filters, dict) and any(
        value not in (None, "", [], {}) for value in filters.values()
    )
    timings = {
        stage: duration for stage, value in (response.get("timings_ms") or {}).items()
        if stage in _TIMING_STAGES and (duration := _duration(value)) is not None
    }
    route, status, reason = response.get("route"), response.get("status"), response.get("reason")
    route = route if route in get_args(SearchRoute) else "other"
    status = status if status in ("ok", "no_match", "clarify", "navigation", "error") else "error"
    reason = reason if isinstance(reason, str) and reason in _REASONS else "other"

    results = [
        (search_id, group, position, _offer_id(offer["offer_id"]), _catalog_title(offer.get("title")))
        for group in get_args(ResultGroup)
        for position, offer in enumerate(response.get(group) or (), start=1)
    ]
    with connection.transaction():
        inserted = connection.execute(
            """
            INSERT INTO analytics_searches
                (search_id, route, status, reason, terms, has_filters, elapsed_ms, timings_ms, variant_scope,
                 previous_search_id, session_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s,
                    (SELECT search_id FROM analytics_searches WHERE search_id=%s
                     AND submitted_at > clock_timestamp() - interval '30 minutes'), %s)
            ON CONFLICT (search_id) DO NOTHING
            RETURNING search_id
            """,
            (search_id, route, status, reason, terms, has_filters, _duration(elapsed_ms), Jsonb(timings),
             request.get("variant_scope"), request.get("previous_search_id"), session_id),
        ).fetchone()
        if inserted and results:
            with connection.cursor() as cursor:
                cursor.executemany(
                    """
                    INSERT INTO analytics_served_results (search_id, result_group, position, offer_id, title)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    results,
                )


_SELECTED_RESULT = """
    SELECT search_id, result_group, position, offer_id
    FROM analytics_served_results
    WHERE search_id = %(search_id)s AND result_group = %(result_group)s
      AND position = %(position)s AND offer_id = %(offer_id)s
"""


def register_variant_placements(conn, search_id, family_id, variant_scope, offers):
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s::text, 493021))", (search_id,))
        parent = conn.execute("""
            SELECT s.search_id FROM analytics_searches s
            WHERE s.search_id=%s AND s.route <> 'exact'
              AND s.variant_scope=%s
              AND s.submitted_at > now() - interval '30 minutes'
              AND EXISTS (
                SELECT 1 FROM analytics_served_results a JOIN catalog_offers o USING (offer_id)
                WHERE a.search_id=s.search_id AND a.result_group='primary' AND o.family_id=%s
              )
        """, (search_id, variant_scope, family_id)).fetchone()
        if not parent:
            return {}
        identifiers = [offer["offer_id"] for offer in offers]
        previous = conn.execute("""
            SELECT offer_id,position FROM analytics_served_results
            WHERE search_id=%s AND result_group='variants' AND offer_id=ANY(%s)
        """, (search_id, identifiers))
        positions = {row["offer_id"]: row["position"] for row in previous}
        missing = [offer for offer in offers if offer["offer_id"] not in positions]
        if not missing:
            return positions
        maximum = conn.execute("""
            SELECT coalesce(max(position),0) AS last FROM analytics_served_results
            WHERE search_id=%s AND result_group='variants'
        """, (search_id,)).fetchone()["last"]
        with conn.cursor() as cursor:
            cursor.executemany("""
                INSERT INTO analytics_served_results (search_id,result_group,position,offer_id,title)
                VALUES (%s,'variants',%s,%s,%s)
            """, [(search_id, position, offer["offer_id"], _catalog_title(offer["title"]))
                  for position, offer in enumerate(missing, start=maximum + 1)])
        positions.update({offer["offer_id"]: position for position, offer in enumerate(missing, start=maximum + 1)})
        return positions


def _check_existing(existing: dict | None, data: dict, *, missing: str, conflict: str) -> None:
    if existing is None:
        raise HTTPException(404, missing)
    if any(value != data[key] for key, value in existing.items()):
        raise HTTPException(409, conflict)


@router.post("/events")
def ingest_event(event: _BrowserEvent, request: Request) -> dict:
    data = event.model_dump()
    with request.app.state.pool.connection() as connection:
        inserted = connection.execute(
            f"""
            INSERT INTO analytics_events (event_id, event_type, search_id, result_group, position, offer_id)
            SELECT %(event_id)s, %(event_type)s, selected.* FROM ({_SELECTED_RESULT}) AS selected
            ON CONFLICT (event_id) DO NOTHING
            RETURNING event_id
            """,
            data,
        ).fetchone()
        if inserted is None:
            existing = connection.execute(
                """
                SELECT event_type, search_id, result_group, position, offer_id
                FROM analytics_events WHERE event_id = %(event_id)s
                """,
                data,
            ).fetchone()
            _check_existing(existing, data, missing="Served result not found", conflict="Event ID already used")
    return {"accepted": True, "duplicate": inserted is None}


class _SearchExit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    exit_id: UUID
    session_id: UUID
    search_id: UUID
    dwell_ms: Annotated[int, Field(strict=True, ge=0, le=3_600_000)]
    engaged: Annotated[bool, Field(strict=True)] = False


@router.post("/analytics/exits")
def ingest_search_exit(exit: _SearchExit, request: Request) -> dict:
    """Accept a browser beacon idempotently by exit ID and verify the session when recorded."""
    data = exit.model_dump()
    with request.app.state.pool.connection() as connection:
        receipt = connection.execute(
            "SELECT session_id FROM analytics_searches WHERE search_id = %(search_id)s",
            data,
        ).fetchone()
        if receipt is None:
            raise HTTPException(404, "Search receipt not found")
        if receipt["session_id"] is not None and receipt["session_id"] != data["session_id"]:
            raise HTTPException(409, "Exit session does not match the search receipt")
        inserted = connection.execute(
            """
            INSERT INTO analytics_search_exits (exit_id, session_id, search_id, dwell_ms, engaged)
            VALUES (%(exit_id)s, %(session_id)s, %(search_id)s, %(dwell_ms)s, %(engaged)s)
            ON CONFLICT (exit_id) DO NOTHING
            RETURNING exit_id
            """,
            data,
        ).fetchone()
        if inserted is None:
            existing = connection.execute(
                "SELECT session_id, search_id, dwell_ms, engaged FROM analytics_search_exits WHERE exit_id = %(exit_id)s",
                data,
            ).fetchone()
            _check_existing(existing, data, missing="Search receipt not found", conflict="Exit ID already used")
    return {"accepted": True, "duplicate": inserted is None}


@router.post("/analytics/orders", dependencies=[Depends(_require_orders)])
def ingest_order_status(event: _OrderStatus, request: Request) -> dict:
    data = event.model_dump()
    with request.app.state.pool.connection() as connection, connection.transaction():
        linked = connection.execute(
            f"""
            INSERT INTO analytics_order_links (source, order_id, search_id, result_group, position, offer_id)
            SELECT %(source)s, %(order_id)s, selected.* FROM ({_SELECTED_RESULT}) AS selected
            ON CONFLICT (source, order_id) DO NOTHING
            RETURNING order_id
            """,
            data,
        ).fetchone()
        if linked is None:
            existing = connection.execute(
                """
                SELECT search_id, result_group, position, offer_id FROM analytics_order_links
                WHERE source = %(source)s AND order_id = %(order_id)s
                """,
                data,
            ).fetchone()
            _check_existing(existing, data, missing="Served result not found", conflict="Order attribution already set")

        inserted = connection.execute(
            """
            INSERT INTO analytics_order_statuses (event_id, source, order_id, status, occurred_at)
            VALUES (%(event_id)s, %(source)s, %(order_id)s, %(status)s, %(occurred_at)s)
            ON CONFLICT (event_id) DO NOTHING
            RETURNING event_id
            """,
            data,
        ).fetchone()
        if inserted is None:
            existing = connection.execute(
                """
                SELECT source, order_id, status, occurred_at FROM analytics_order_statuses
                WHERE event_id = %(event_id)s
                """,
                data,
            ).fetchone()
            _check_existing(existing, data, missing="Order status not found", conflict="Event ID already used")
    return {"accepted": True, "duplicate": inserted is None}


@router.post("/analytics/order-lines", dependencies=[Depends(_require_orders)])
def ingest_order_line(event: _OrderLineEvent, request: Request) -> dict:
    with request.app.state.pool.connection() as connection:
        return record_order_line(connection, event.model_dump())


@router.post("/analytics/reviews", dependencies=[Depends(_require_orders)])
def ingest_review(event: _ReviewEvent, request: Request) -> dict:
    with request.app.state.pool.connection() as connection:
        return record_review(connection, event.model_dump())


_PLACEMENTS = """
WITH cohort AS (
    SELECT *, (submitted_at AT TIME ZONE 'UTC')::date AS day
    FROM analytics_searches
    WHERE submitted_at >= %(start)s AND submitted_at < %(end)s
      AND (%(route)s::text IS NULL OR route = %(route)s)
      AND (%(filter_use)s::text IS NULL OR has_filters = (%(filter_use)s = 'with_filters'))
      AND (%(search_id)s::uuid IS NULL OR search_id = %(search_id)s)
), placement_activity AS (
    SELECT e.search_id, e.result_group, e.position,
           min(e.received_at) FILTER (WHERE e.event_type = 'impression') AS impressed_at,
           min(e.received_at) FILTER (WHERE e.event_type = 'click') AS clicked_at,
           min(e.received_at) FILTER (WHERE e.event_type = 'quote') AS quoted_at
    FROM analytics_events e JOIN cohort c USING (search_id)
    WHERE e.received_at < %(end)s AND (%(offer_id)s::text IS NULL OR e.offer_id = %(offer_id)s)
    GROUP BY e.search_id, e.result_group, e.position
), latest_orders AS (
    SELECT link.search_id, link.result_group, link.position, link.source, link.order_id,
           latest.status, latest.occurred_at,
           CASE WHEN link.source = 'order' AND latest.status = 'paid' THEN latest.occurred_at
                WHEN link.source = 'order' AND latest.status = 'completed' AND payment.status = 'paid'
                THEN payment.occurred_at END AS paid_at,
           link.source = 'order' AND (latest.status = 'paid' OR
               (latest.status = 'completed' AND coalesce(payment.status = 'paid', false))) AS paid
    FROM analytics_order_links link
    JOIN cohort c ON c.search_id = link.search_id
    JOIN analytics_served_results r ON (r.search_id, r.result_group, r.position) =
                                        (link.search_id, link.result_group, link.position)
    JOIN LATERAL (
        SELECT s.status, s.occurred_at FROM analytics_order_statuses s
        WHERE s.source = link.source AND s.order_id = link.order_id
          AND s.occurred_at >= coalesce(r.registered_at, c.submitted_at)
          AND s.occurred_at < %(end)s AND s.received_at < %(end)s
        ORDER BY s.occurred_at DESC, s.received_at DESC, s.event_id DESC LIMIT 1
    ) latest ON true
    LEFT JOIN LATERAL (
        SELECT s.status, s.occurred_at FROM analytics_order_statuses s
        WHERE link.source = 'order' AND latest.status = 'completed'
          AND s.source = link.source AND s.order_id = link.order_id
          AND s.status IN ('paid', 'cancelled', 'lost')
          AND s.occurred_at >= coalesce(r.registered_at, c.submitted_at)
          AND s.occurred_at < %(end)s AND s.received_at < %(end)s
        ORDER BY s.occurred_at DESC, s.received_at DESC, s.event_id DESC LIMIT 1
    ) payment ON true
    WHERE (%(offer_id)s::text IS NULL OR link.offer_id = %(offer_id)s)
), placement_orders AS (
    SELECT search_id, result_group, position,
           count(*) FILTER (WHERE source = 'order') AS linked_orders,
           count(*) FILTER (WHERE source = 'crm') AS linked_crm_records,
           count(*) FILTER (WHERE paid) AS purchases
    FROM latest_orders GROUP BY search_id, result_group, position
), placements AS (
    SELECT r.search_id, r.offer_id, r.title, r.result_group, r.position, c.submitted_at, c.route, c.status,
           coalesce(r.registered_at, CASE WHEN r.result_group <> 'variants' THEN c.submitted_at END) AS served_at,
           a.impressed_at, a.clicked_at, a.quoted_at,
           a.impressed_at IS NOT NULL AS impressed, a.clicked_at IS NOT NULL AS clicked,
           a.quoted_at IS NOT NULL AS quoted,
           coalesce(o.linked_orders, 0) AS linked_orders, coalesce(o.linked_crm_records, 0) AS linked_crm_records,
           coalesce(o.purchases, 0) AS purchases
    FROM analytics_served_results r JOIN cohort c USING (search_id)
    LEFT JOIN placement_activity a USING (search_id, result_group, position)
    LEFT JOIN placement_orders o USING (search_id, result_group, position)
    WHERE (%(offer_id)s::text IS NULL OR r.offer_id = %(offer_id)s)
      AND (r.registered_at < %(end)s OR (r.registered_at IS NULL AND
            (NOT %(historical)s OR r.result_group <> 'variants' OR a.search_id IS NOT NULL OR o.search_id IS NOT NULL)))
)
"""

_EXIT_ACTIVITY = """
exit_activity AS (
    SELECT x.search_id, count(*) AS exits, sum(x.dwell_ms)::bigint AS dwell_sum,
           bool_or(x.dwell_ms <= 15000) AND NOT EXISTS (
               SELECT 1 FROM analytics_events e
               WHERE e.search_id = x.search_id AND e.event_type IN ('click', 'quote')
                 AND e.received_at >= c.submitted_at AND e.received_at < %(end)s
           ) AS bounced
    FROM analytics_search_exits x JOIN cohort c USING (search_id)
    WHERE x.left_at >= c.submitted_at AND x.left_at < %(end)s
    GROUP BY x.search_id, c.submitted_at
)
"""

_MEASUREMENTS = _PLACEMENTS + """
, """ + _EXIT_ACTIVITY + """
, engagement AS (
    SELECT search_id, count(*) AS served_results,
           count(*) FILTER (WHERE impressed) AS impressions,
           count(*) FILTER (WHERE clicked) AS clicks,
           count(*) FILTER (WHERE impressed AND clicked) AS rendered_clicks,
           count(*) FILTER (WHERE quoted) AS quote_requests,
           sum(linked_orders) AS linked_orders, sum(linked_crm_records) AS linked_crm_records,
           sum(purchases) AS purchases
    FROM placements GROUP BY search_id
), measurements AS (
    SELECT CASE WHEN grouping(c.day) = 0 THEN 'day'
                WHEN grouping(c.route) = 0 THEN 'route'
                WHEN grouping(c.status) = 0 THEN 'status'
                ELSE 'overview' END AS bucket,
           coalesce(c.day::text, c.route, c.status) AS key,
           count(*) AS searches,
           max(c.submitted_at) AS latest_search_at,
           count(*) FILTER (WHERE c.status = 'ok') AS ok,
           count(*) FILTER (WHERE c.status = 'no_match') AS no_match,
           count(*) FILTER (WHERE c.status = 'clarify') AS clarify,
           count(*) FILTER (WHERE c.status = 'navigation') AS navigation,
           count(*) FILTER (WHERE c.status = 'error') AS errors,
           count(*) FILTER (WHERE c.has_filters) AS filtered_searches,
           count(*) FILTER (WHERE c.previous_search_id IS NOT NULL) AS reformulations,
           count(*) FILTER (WHERE c.status='ok' AND previous.status IN ('no_match','clarify')) AS recovered_searches,
           count(*) FILTER (WHERE x.search_id IS NOT NULL) AS searches_with_exit,
           coalesce(sum(x.exits), 0)::bigint AS exits,
           count(*) FILTER (WHERE x.bounced) AS bounces,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY c.elapsed_ms) AS p50_ms,
           percentile_cont(0.95) WITHIN GROUP (ORDER BY c.elapsed_ms) AS p95_ms,
           coalesce(sum(e.served_results), 0)::bigint AS served_results,
           coalesce(sum(e.impressions), 0)::bigint AS impressions,
           coalesce(sum(e.clicks), 0)::bigint AS clicks,
           coalesce(sum(e.rendered_clicks), 0)::bigint AS rendered_clicks,
           coalesce(sum(e.quote_requests), 0)::bigint AS quote_requests,
           coalesce(sum(e.linked_orders), 0)::bigint AS linked_orders,
           coalesce(sum(e.linked_crm_records), 0)::bigint AS linked_crm_records,
           CASE WHEN sum(e.linked_orders) > 0 THEN sum(e.purchases)::bigint END AS linked_purchases,
           count(*) FILTER (WHERE e.served_results > 0) AS searches_with_results,
           count(*) FILTER (WHERE e.impressions > 0) AS searches_with_impressions,
           count(*) FILTER (WHERE e.clicks > 0) AS searches_with_clicks,
           count(*) FILTER (WHERE e.rendered_clicks > 0) AS searches_with_rendered_clicks,
           count(*) FILTER (WHERE e.quote_requests > 0) AS searches_with_quote_requests,
           count(*) FILTER (WHERE e.linked_orders > 0) AS searches_with_order_status,
           CASE WHEN sum(e.linked_orders) > 0 THEN count(*) FILTER (WHERE e.purchases > 0) END
                AS searches_with_linked_purchase
    FROM cohort c
    LEFT JOIN engagement e USING (search_id)
    LEFT JOIN exit_activity x USING (search_id)
    LEFT JOIN analytics_searches previous ON previous.search_id=c.previous_search_id
    GROUP BY GROUPING SETS ((c.day), (c.route), (c.status), ())
)
"""

_PRODUCT_METRICS = """
, product_metrics AS (
    SELECT offer_id, result_group, position, max(nullif(title, '')) AS title, count(*) AS served_results,
           count(DISTINCT search_id) AS searches,
           count(*) FILTER (WHERE impressed) AS impressions,
           count(*) FILTER (WHERE clicked) AS clicks,
           count(*) FILTER (WHERE impressed AND clicked) AS rendered_clicks,
           count(*) FILTER (WHERE quoted) AS quote_requests,
           count(DISTINCT search_id) FILTER (WHERE quoted) AS searches_with_quote_requests,
           count(DISTINCT search_id) FILTER (WHERE linked_orders > 0) AS searches_with_order_status,
           sum(linked_orders)::bigint AS linked_orders, sum(linked_crm_records)::bigint AS linked_crm_records,
           CASE WHEN sum(linked_orders) > 0 THEN sum(purchases)::bigint END AS linked_purchases,
           CASE WHEN sum(linked_orders) > 0 THEN count(DISTINCT search_id) FILTER (WHERE purchases > 0) END
                AS searches_with_linked_purchase
    FROM placements
    WHERE (%(product_group)s::text IS NULL OR result_group = %(product_group)s)
    GROUP BY GROUPING SETS ((offer_id), (offer_id, result_group, position), (result_group))
)
"""

_PRODUCT_RANKINGS = _PLACEMENTS + _PRODUCT_METRICS + """
SELECT * FROM product_metrics
WHERE offer_id IS NOT NULL AND (result_group IS NOT NULL) = (%(view)s::text = 'position')
ORDER BY CASE %(sort)s::text
    WHEN 'impressions' THEN impressions
    WHEN 'clicks' THEN clicks
    WHEN 'ctr' THEN rendered_clicks::numeric / nullif(impressions, 0)
    WHEN 'quote_requests' THEN quote_requests
    WHEN 'linked_purchases' THEN linked_purchases
    WHEN 'paid_conversion' THEN searches_with_linked_purchase::numeric / nullif(searches_with_order_status, 0)
END DESC NULLS LAST,
impressions DESC, clicks DESC, served_results DESC, offer_id, result_group, position
LIMIT %(fetch_limit)s
"""

_DASHBOARD = _MEASUREMENTS + _PRODUCT_METRICS + """
, reasons AS (
    SELECT status, route, reason, count(*) AS searches
    FROM cohort WHERE status IN ('no_match', 'clarify', 'error')
    GROUP BY status, route, reason
    ORDER BY searches DESC, status, route, reason LIMIT 30
), terms AS (
    SELECT term, count(*) AS searches, count(*) FILTER (WHERE status = 'no_match') AS no_match,
           count(*) FILTER (WHERE status = 'clarify') AS clarify
    FROM cohort CROSS JOIN LATERAL unnest(cohort.terms) AS known(term)
    WHERE status IN ('no_match', 'clarify')
    GROUP BY term ORDER BY searches DESC, term LIMIT 30
), products AS (
    SELECT offer_id, title, served_results, searches, impressions, clicks, rendered_clicks, quote_requests,
           searches_with_quote_requests, searches_with_order_status, linked_orders, linked_crm_records,
           linked_purchases, searches_with_linked_purchase
    FROM product_metrics WHERE result_group IS NULL
    ORDER BY quote_requests DESC, clicks DESC, impressions DESC, served_results DESC, offer_id LIMIT 30
), product_positions AS (
    SELECT * FROM product_metrics WHERE offer_id IS NOT NULL AND result_group IS NOT NULL
    ORDER BY coalesce(linked_purchases, 0) DESC, quote_requests DESC, clicks DESC, impressions DESC,
             served_results DESC, offer_id, result_group, position
    LIMIT 100
)
SELECT
    (SELECT jsonb_agg(g ORDER BY g.result_group)
     FROM product_metrics g WHERE g.offer_id IS NULL) AS placement_groups,
    (SELECT jsonb_agg(m ORDER BY m.bucket, m.key) FROM measurements m) AS measurements,
    (SELECT jsonb_agg(r ORDER BY r.searches DESC, r.status, r.route, r.reason) FROM reasons r) AS reasons,
    (SELECT jsonb_agg(t ORDER BY t.searches DESC, t.term) FROM terms t) AS terms,
    (SELECT jsonb_agg(p ORDER BY p.quote_requests DESC, p.clicks DESC, p.impressions DESC,
                              p.served_results DESC, p.offer_id) FROM products p) AS products,
    (SELECT jsonb_agg(p ORDER BY coalesce(p.linked_purchases, 0) DESC, p.quote_requests DESC, p.clicks DESC,
                              p.impressions DESC, p.served_results DESC, p.offer_id, p.result_group, p.position)
     FROM product_positions p) AS product_positions
"""

_JOURNEYS = _PLACEMENTS + """
SELECT p.search_id, p.offer_id, p.title, coalesce(nullif(o.vendor_code, ''), p.offer_id) AS sku,
       p.result_group, p.position, p.submitted_at, p.route, p.status AS search_status,
       p.served_at, p.impressed_at, p.clicked_at, p.quoted_at,
       CASE WHEN l.order_id IS NOT NULL THEN jsonb_build_object(
           'order_id', l.order_id, 'source', l.source, 'status', l.status,
           'occurred_at', l.occurred_at, 'paid', l.paid, 'paid_at', l.paid_at
       ) END AS "order"
FROM placements p
LEFT JOIN latest_orders l ON %(stage)s::text IN ('order', 'paid')
    AND (l.search_id, l.result_group, l.position) = (p.search_id, p.result_group, p.position)
LEFT JOIN catalog_offers o ON o.offer_id = p.offer_id
WHERE (%(result_group)s::text IS NULL OR p.result_group = %(result_group)s)
  AND (%(position)s::integer IS NULL OR p.position = %(position)s)
  AND CASE %(stage)s::text
      WHEN 'served_result' THEN true
      WHEN 'impression' THEN p.impressed
      WHEN 'click' THEN p.clicked
      WHEN 'quote' THEN p.quoted
      WHEN 'order' THEN l.order_id IS NOT NULL
      WHEN 'paid' THEN l.paid
  END
ORDER BY p.submitted_at DESC, p.search_id, p.result_group, p.position, l.source, l.order_id
LIMIT %(fetch_limit)s OFFSET %(offset)s
"""

_NULL_METRICS = frozenset({
    "p50_ms", "p95_ms", "linked_purchases", "searches_with_linked_purchase",
    "ctr", "no_match_rate", "impression_coverage", "search_ctr", "quote_search_rate", "paid_search_rate",
    "bounce_rate", "latest_search_at",
})


def _window(
    days: int, route: SearchRoute | None, as_of: datetime | None = None, filter_use: FilterUse | None = None,
) -> tuple[dict, dict]:
    end = as_of.astimezone(timezone.utc) if as_of is not None else datetime.now(timezone.utc)
    start = datetime.combine(end.date() - timedelta(days=days - 1), time.min, tzinfo=timezone.utc)
    period = {"days": days, "route": route, "timezone": "UTC", "from": start, "to": end}
    if filter_use is not None:
        period["filter_use"] = filter_use
    return (
        {"start": start, "end": end, "route": route, "search_id": None, "offer_id": None,
         "filter_use": filter_use, "product_group": None, "historical": False},
        period,
    )


def _snapshot_window(
    days: int, route: SearchRoute | None, as_of: datetime | None, filter_use: FilterUse | None = None,
) -> tuple[dict, dict]:
    if as_of is not None and as_of > datetime.now(timezone.utc):
        raise HTTPException(422, "as_of must be in the past")
    try:
        return _window(days, route, as_of, filter_use)
    except (OverflowError, ValueError):
        raise HTTPException(422, "as_of is outside the supported datetime range") from None


def _ratio(numerator: int | None, denominator: int) -> float | None:
    return numerator / denominator if numerator is not None and denominator else None


def _metrics(row: dict, *, include_search: bool = True) -> dict:
    metrics = dict(row)
    metrics["ctr"] = _ratio(metrics["rendered_clicks"], metrics["impressions"])
    if include_search:
        metrics["no_match_rate"] = _ratio(metrics["no_match"], metrics["ok"] + metrics["no_match"])
        metrics["impression_coverage"] = _ratio(metrics["searches_with_impressions"], metrics["searches_with_results"])
        metrics["search_ctr"] = _ratio(metrics["searches_with_rendered_clicks"], metrics["searches_with_impressions"])
        metrics["quote_search_rate"] = _ratio(metrics["searches_with_quote_requests"], metrics["searches"])
        metrics["paid_search_rate"] = _ratio(metrics["searches_with_linked_purchase"], metrics["searches"])
        # Yandex-Metrica-style bounce analog: the visitor left right after the search
        # (exit beacon within 15 seconds, dwell_ms <= 15000) without any engagement.
        metrics["bounce_rate"] = _ratio(metrics["bounces"], metrics["searches_with_exit"])
    else:
        metrics["paid_conversion"] = _ratio(metrics["searches_with_linked_purchase"], metrics["searches_with_order_status"])
        metrics["payment_search_coverage"] = _ratio(metrics["searches_with_order_status"], metrics["searches"])
    return metrics


def _buckets(rows: list[dict], window: dict, *, fill_days: bool) -> dict:
    groups = {"overview": {}, "day": {}, "route": {}, "status": {}}
    for row in rows:
        values = {name: value for name, value in row.items() if name not in ("bucket", "key")}
        groups[row["bucket"]][row["key"]] = _metrics(values)
    if fill_days:
        empty = {name: None if name in _NULL_METRICS else 0 for name in groups["overview"][None]}
        by_day = groups["day"]
        days = ((window["from"].date() + timedelta(days=offset)).isoformat() for offset in range(window["days"]))
        groups["day"] = {day: by_day.get(day, empty) for day in days}
    return groups


_FUNNEL = (
    ("search", "searches"), ("served_result", "searches_with_results"),
    ("impression", "searches_with_impressions"), ("click", "searches_with_clicks"),
    ("quote", "searches_with_quote_requests"),
    ("linked_purchase", "searches_with_linked_purchase"),
)


def _conversion(overview: dict) -> dict:
    return {
        "method": "observed_independent",
        "stages": [{"stage": stage, "searches": overview[key],
                    "share_of_searches": _ratio(overview[key], overview["searches"])} for stage, key in _FUNNEL],
        "search_ctr": overview["search_ctr"],
        "quote_search_rate": overview["quote_search_rate"],
        "paid_search_rate": overview["paid_search_rate"],
    }


def _payment_coverage(overview: dict) -> dict:
    return {
        "status": "observed" if overview["linked_orders"] else "unavailable",
        "linked_orders": overview["linked_orders"],
        "searches_with_order_status": overview["searches_with_order_status"],
    }


def _crm_coverage(overview: dict) -> dict:
    linked_records = overview["linked_crm_records"]
    return {"status": "observed" if linked_records else "unavailable", "linked_crm_records": linked_records}


def _warnings(overview: dict, has_baseline: bool) -> list[dict[str, str]]:
    return [
        {"code": "observational_comparison", "message": "The previous period is an observational comparison. It does not measure causal lift."}
        if has_baseline else
        {"code": "no_baseline", "message": "No comparable baseline is available for lift or impact estimates."},
        {"code": "no_customer_counts", "message": "Search counts measure requests. Unique customer counts are unavailable."},
        {"code": "client_event_coverage", "message": "Impressions, clicks and quote requests depend on browser telemetry. Funnel stages are observed independently."},
        {"code": "no_purchase_data", "message": "No trusted order statuses were observed for this cohort. Payment coverage is unavailable."}
        if overview["linked_purchases"] is None else
        {"code": "linked_purchases_only", "message": "Purchase figures cover only observed, linked orders. Store-wide coverage is unknown."},
    ]


@router.get("/analytics/dashboard", dependencies=[Depends(_require_admin)])
def dashboard(
    request: Request,
    days: Annotated[int, Query(ge=1, le=90)] = 7,
    route: SearchRoute | None = None,
    compare: Literal["previous"] | None = None,
    filter_use: FilterUse | None = None,
) -> dict:
    params, window = _window(days, route, filter_use=filter_use)
    comparison = None
    with request.app.state.pool.connection() as connection, connection.transaction():
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        connection.execute("SET LOCAL statement_timeout = '4s'")
        report = connection.execute(_DASHBOARD, params).fetchone()
        if compare == "previous":
            previous, previous_window = _window(days, route, params["end"] - timedelta(days=days), filter_use)
            row = connection.execute(
                _MEASUREMENTS + "SELECT * FROM measurements WHERE bucket = 'overview'",
                {**previous, "historical": True},
            ).fetchone()
            prior_overview = _buckets([row], previous_window, fill_days=False)["overview"][None]
            comparison = {
                "period": previous_window,
                "overview": prior_overview,
                "conversion": _conversion(prior_overview),
                "payment_coverage": _payment_coverage(prior_overview),
                "crm_coverage": _crm_coverage(prior_overview),
            }
    groups = _buckets(report["measurements"], window, fill_days=True)
    overview = groups["overview"][None]
    return {
        "period": window,
        "overview": overview,
        "series": [{"date": day, **metrics} for day, metrics in groups["day"].items()],
        "routes": [{"route": route, **metrics} for route, metrics in groups["route"].items()],
        "statuses": [{"status": status, **metrics} for status, metrics in groups["status"].items()],
        "reasons": report["reasons"] or [],
        "terms": report["terms"] or [],
        "products": [_metrics(row, include_search=False) for row in report["products"] or []],
        "placement_groups": [_metrics(row, include_search=False) for row in report["placement_groups"] or []],
        "product_positions": [_metrics(row, include_search=False) for row in report["product_positions"] or []],
        "funnel": [{"stage": stage, "searches": overview[key]} for stage, key in _FUNNEL],
        "conversion": _conversion(overview),
        "payment_coverage": _payment_coverage(overview),
        "crm_coverage": _crm_coverage(overview),
        "comparison": comparison,
        "chart_options": {
            "metrics": [{"key": key, "label": label, "unit": unit} for key, (label, unit) in _METRIC_LABELS.items()],
            "group_by": get_args(ChartGroup),
            "routes": get_args(SearchRoute),
        },
        "warnings": _warnings(overview, bool(comparison and comparison["overview"]["searches"])),
    }


@router.get("/analytics/products", dependencies=[Depends(_require_admin)])
def products(
    request: Request,
    days: Annotated[int, Query(ge=1, le=90)] = 7,
    route: SearchRoute | None = None,
    as_of: Annotated[AwareDatetime | None, Query()] = None,
    view: ProductView = "offer",
    sort: ProductSort = "impressions",
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    filter_use: FilterUse | None = None,
    result_group: ResultGroup | None = None,
) -> dict:
    params, window = _snapshot_window(days, route, as_of, filter_use)
    with request.app.state.pool.connection() as connection:
        connection.execute("SET LOCAL statement_timeout = '4s'")
        rows = connection.execute(_PRODUCT_RANKINGS, {
            **params, "product_group": result_group, "view": view, "sort": sort, "fetch_limit": limit + 1,
        }).fetchall()
    return {
        "period": window, "view": view, "sort": sort,
        "items": [_metrics(row, include_search=False) for row in rows[:limit]],
        "has_more": len(rows) > limit, "low_sample_threshold": 10,
        "satisfaction": {"status": "unavailable"},
    }


@router.get("/analytics/commerce", dependencies=[Depends(_require_admin)])
def commerce(
    request: Request,
    days: Annotated[int, Query(ge=1, le=90)] = 7,
    as_of: Annotated[AwareDatetime | None, Query()] = None,
    offer_id: Annotated[str | None, Query(min_length=1, max_length=256)] = None,
    sort: Literal["sales", "reviews"] = "sales",
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> dict:
    if offer_id is not None:
        try:
            _offer_id(offer_id)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
    params, window = _snapshot_window(days, None, as_of)
    return _commerce_report(request, params, window, offer_id, sort, limit)


def _commerce_report(request, params, window, offer_id, sort, limit):
    with request.app.state.pool.connection() as connection:
        connection.execute("SET LOCAL statement_timeout = '4s'")
        report = connection.execute(COMMERCE_REPORT, {
            **params, "offer_id": offer_id, "sort": sort, "fetch_limit": limit + 1,
        }).fetchone()
    items = report["items"] or []
    return {
        "period": window, "sort": sort, "items": items[:limit], "has_more": len(items) > limit,
        "coverage": {"sales": "observed" if report["sales_observed"] else "unavailable",
                     "reviews": "observed" if report["reviews_observed"] else "unavailable"},
        "rating_scale": [1, 5], "low_sample_threshold": 10,
    }


@router.get("/analytics/journeys", dependencies=[Depends(_require_admin)])
def journeys(
    request: Request,
    days: Annotated[int, Query(ge=1, le=90)] = 7,
    route: SearchRoute | None = None,
    search_id: UUID | None = None,
    offer_id: Annotated[str | None, Query(min_length=1, max_length=256)] = None,
    result_group: ResultGroup | None = None,
    position: Annotated[int | None, Query(ge=1, le=2_147_483_647)] = None,
    stage: JourneyStage = "served_result",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=250_000)] = 0,
    as_of: Annotated[AwareDatetime | None, Query()] = None,
    filter_use: FilterUse | None = None,
) -> dict:
    if offer_id is not None:
        try:
            _offer_id(offer_id)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
    params, window = _snapshot_window(days, route, as_of, filter_use)
    with request.app.state.pool.connection() as connection:
        connection.execute("SET LOCAL statement_timeout = '4s'")
        rows = connection.execute(_JOURNEYS, {
            **params, "search_id": search_id, "offer_id": offer_id, "result_group": result_group,
            "stage": stage, "position": position, "fetch_limit": limit + 1, "offset": offset,
        }).fetchall()
    return {"period": window, "items": rows[:limit],
            "next_offset": offset + limit if len(rows) > limit and offset + limit <= 250_000 else None}


@router.get("/analytics/chart", dependencies=[Depends(_require_admin)])
def chart(
    request: Request,
    days: Annotated[int, Query(ge=1, le=90)] = 7,
    route: SearchRoute | None = None,
    metric: ChartMetric = "searches",
    group_by: ChartGroup = "day",
    filter_use: FilterUse | None = None,
) -> dict:
    params, window = _window(days, route, filter_use=filter_use)
    with request.app.state.pool.connection() as connection:
        connection.execute("SET LOCAL statement_timeout = '4s'")
        rows = connection.execute(
            _MEASUREMENTS + "SELECT * FROM measurements WHERE bucket IN ('overview', %(group_by)s) ORDER BY key",
            {**params, "group_by": group_by},
        ).fetchall()
    groups = _buckets(rows, window, fill_days=group_by == "day")
    label, unit = _METRIC_LABELS[metric]
    return {
        "period": window, "metric": metric, "group_by": group_by, "label": label, "unit": unit,
        "points": [{"key": key, "value": values[metric]} for key, values in groups[group_by].items()],
    }


# Mounted only when explicitly enabled. The authenticated router above stays separate.
public_router = APIRouter(prefix="/api/v1/analytics/public")
_PublicDays = Annotated[int, Query(ge=1, le=90)]
_PUBLIC_METRICS = (
    "searches", "ok", "no_match", "no_match_rate", "clarify", "served_results", "impressions",
    "clicks", "rendered_clicks", "ctr", "quote_requests", "linked_orders", "linked_purchases", "p50_ms", "p95_ms",
    "bounces", "bounce_rate", "searches_with_exit", "exits",
)


def _public_window(days, as_of=None):
    params, period = _snapshot_window(days, None, as_of)
    if days == 1:
        try:
            start = params["end"] - timedelta(hours=24)
        except OverflowError:
            raise HTTPException(422, "as_of is outside the supported datetime range") from None
        params["start"] = period["from"] = start
    return params, period

_PUBLIC_PRODUCTS = _PLACEMENTS + _PRODUCT_METRICS + """
SELECT o.offer_id, o.title, o.vendor_code AS sku, p.served_results, p.impressions,
       p.clicks, p.quote_requests, p.linked_purchases
FROM product_metrics p JOIN catalog_offers o USING (offer_id)
WHERE p.result_group IS NULL
ORDER BY p.impressions DESC, p.clicks DESC, p.served_results DESC, o.offer_id
LIMIT 30
"""


class _PublicRevenue(BaseModel):
    currency: str
    net_revenue: str | None
    known_lines: int
    observed_lines: int


class _PublicSales(BaseModel):
    paid_orders: int
    net_units: int | None
    quantity_lines: int
    observed_lines: int
    revenue: list[_PublicRevenue]


class _PublicRating(BaseModel):
    average_rating: float
    rating_count: int


class _PublicCommerceItem(BaseModel):
    offer_id: str
    title: str | None
    sku: str
    sales: _PublicSales | None
    feedback: _PublicRating | None


@public_router.get("/dashboard")
def public_dashboard(request: Request, response: Response, days: _PublicDays = 7) -> dict:
    response.headers["Cache-Control"] = "no-store"
    params, period = _public_window(days)
    with request.app.state.pool.connection() as connection:
        connection.execute("SET LOCAL statement_timeout = '4s'")
        rows = connection.execute(
            _MEASUREMENTS + "SELECT * FROM measurements WHERE bucket IN ('overview', 'day')", params,
        ).fetchall()
    calendar_days = (period["to"].date() - period["from"].date()).days + 1
    groups = _buckets(rows, {**period, "days": calendar_days}, fill_days=True)
    overview = groups["overview"][None]
    return {
        "period": period,
        "overview": {name: overview[name] for name in _PUBLIC_METRICS},
        "series": [{"date": day, **{name: values[name] for name in _PUBLIC_METRICS}}
                   for day, values in groups["day"].items()],
    }


@public_router.get("/products")
def public_products(request: Request, response: Response, days: _PublicDays = 7,
                    as_of: Annotated[AwareDatetime | None, Query()] = None) -> dict:
    response.headers["Cache-Control"] = "no-store"
    params, period = _public_window(days, as_of)
    with request.app.state.pool.connection() as connection:
        connection.execute("SET LOCAL statement_timeout = '4s'")
        rows = connection.execute(_PUBLIC_PRODUCTS, params).fetchall()
    return {"period": period, "items": rows}


@public_router.get("/commerce")
def public_commerce(request: Request, response: Response, days: _PublicDays = 7,
                    as_of: Annotated[AwareDatetime | None, Query()] = None,
                    sort: Literal["sales", "reviews"] = "sales") -> dict:
    response.headers["Cache-Control"] = "no-store"
    params, period = _public_window(days, as_of)
    report = _commerce_report(request, params, period, offer_id=None, sort=sort, limit=30)
    return {
        "period": report["period"],
        "items": [_PublicCommerceItem.model_validate(row) for row in report["items"]],
    }


# The legacy response keys remain stable. Public rows are catalog terms, never query text.
_PUBLIC_TERM_MIN_SEARCHES = 5
_SEARCH_QUERIES = """
WITH cohort AS (
    SELECT search_id, status, terms, submitted_at
    FROM analytics_searches
    WHERE submitted_at >= %(start)s AND submitted_at < %(end)s
), """ + _EXIT_ACTIVITY + """
, catalog_terms AS (
    SELECT c.search_id, c.status, known.term,
           (c.submitted_at AT TIME ZONE 'UTC')::date AS day
    FROM cohort c CROSS JOIN LATERAL (
        SELECT DISTINCT term FROM unnest(c.terms) AS t(term)
        WHERE term = ANY(%(safe_terms)s::text[])
    ) known
), no_match_queries AS (
    SELECT term, count(*) AS searches, max(day) AS last_at
    FROM catalog_terms WHERE status = 'no_match'
    GROUP BY term HAVING count(*) >= %(min_searches)s
    ORDER BY searches DESC, term
    LIMIT %(limit)s
), exit_queries AS (
    SELECT c.term, count(*) AS searches, sum(x.exits)::bigint AS exits,
           count(*) FILTER (WHERE x.bounced) AS bounces,
           (sum(x.dwell_sum)::numeric / nullif(sum(x.exits), 0))::float8 AS avg_dwell_ms,
           max(c.day) AS last_at
    FROM catalog_terms c JOIN exit_activity x USING (search_id)
    GROUP BY c.term HAVING count(*) >= %(min_searches)s
    ORDER BY bounces DESC, searches DESC, c.term
    LIMIT %(limit)s
)
SELECT
    (SELECT count(*) FROM cohort WHERE status = 'no_match') AS no_match,
    (SELECT count(*) FROM exit_activity WHERE bounced) AS bounces,
    (SELECT count(*) FROM exit_activity) AS searches_with_exit,
    (SELECT coalesce(sum(exits), 0)::bigint FROM exit_activity) AS exits_observed,
    (SELECT count(*) FROM cohort) AS searches,
    (SELECT jsonb_agg(nm ORDER BY nm.searches DESC, nm.term) FROM no_match_queries nm) AS no_match_queries,
    (SELECT jsonb_agg(eq ORDER BY eq.bounces DESC, eq.searches DESC, eq.term) FROM exit_queries eq) AS exit_queries
"""


@public_router.get("/search-queries")
def public_search_queries(request: Request, response: Response, days: _PublicDays = 7,
                          as_of: Annotated[AwareDatetime | None, Query()] = None,
                          limit: Annotated[int, Query(ge=1, le=100)] = 30) -> dict:
    response.headers["Cache-Control"] = "no-store"
    params, period = _public_window(days, as_of)
    with request.app.state.pool.connection() as connection:
        connection.execute("SET LOCAL statement_timeout = '4s'")
        row = connection.execute(_SEARCH_QUERIES, {
            **params, "limit": limit, "safe_terms": sorted(_SAFE_TERMS), "min_searches": _PUBLIC_TERM_MIN_SEARCHES,
        }).fetchone()
    no_match = row["no_match"]
    bounces = row["bounces"]
    searches_with_exit = row["searches_with_exit"]
    exits_observed = row["exits_observed"]
    searches = row["searches"]
    return {
        "period": period,
        "overview": {
            "no_match": no_match,
            "bounces": bounces,
            "bounce_rate": _ratio(bounces, searches_with_exit),
            "exit_coverage": _ratio(searches_with_exit, searches),
        },
        "no_match_queries": [
            {"query": item["term"], "searches": item["searches"], "last_at": item["last_at"] + "T00:00:00Z"}
            for item in row["no_match_queries"] or []
        ],
        "exit_queries": [
            {"query": item["term"], "searches": item["searches"], "exits": item["exits"],
             "bounces": item["bounces"], "avg_dwell_ms": item["avg_dwell_ms"],
             "last_at": item["last_at"] + "T00:00:00Z"}
            for item in row["exit_queries"] or []
        ],
        "coverage": {"exits_observed": exits_observed, "searches": searches,
                     "status": "observed" if exits_observed else "unavailable"},
    }
