"""Compare a frozen relevance set against a local search instance."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from html import unescape
from http.client import HTTPConnection
import json
from math import ceil
from pathlib import Path
from random import Random
import re
from time import perf_counter
from unicodedata import normalize


def title_words(value):
    return " ".join(re.findall(r"[^\W_]+", normalize("NFKC", unescape(value)).casefold().replace("ё", "е")))


def correct_offer(card, expected):
    if expected["kind"] == "sku":
        return card["offer_id"] in expected["ids"]
    if (str(card["category_id"]) not in expected["categories"]
            and title_words(card.get("category") or "") not in expected["categories"]):
        return False
    if expected["kind"] == "category":
        return True
    title = f" {title_words(card['title'])} "
    return any(all(f" {word} " in title for word in group) for group in expected["title_any"])


def grade(case, result):
    primary = result["primary"][:4]
    expected = case["expected"]
    needs_four = bool(case["four_eligible"])
    if expected["kind"] == "negative":
        clean = result["status"] in {"clarify", "no_match"} and not primary
        return dict(strict=clean, hit=clean, needs_four=False, four=False, wrong=bool(primary))
    validity = [correct_offer(card, expected) for card in primary]
    hit = result["status"] == "ok" and any(validity)
    clean = hit and all(validity)
    families = {card.get("hardware_family") or card["doc_key"] for card, valid in zip(primary, validity) if valid}
    four = clean and len(families) >= 4
    return dict(strict=clean and (not needs_four or four), hit=hit, needs_four=needs_four,
                four=needs_four and four, wrong=any(not valid for valid in validity))


def read_cases(path, fingerprint):
    content = path.read_bytes()
    if sha256(content).hexdigest() != fingerprint:
        raise ValueError("Reference file does not match its recorded SHA-256.")
    rows = [json.loads(line) for line in content.splitlines() if line.strip()]
    if not rows or len(rows) != len({row["case_id"] for row in rows}):
        raise ValueError("The reference file must contain unique query IDs.")
    if len(rows) != len({title_words(row["query"]) for row in rows}):
        raise ValueError("The reference file contains repeated queries.")
    for row in rows:
        expected = row["expected"]
        if expected["kind"] == "sku":
            expected["ids"] = {str(oid) for oid in expected["ids"]}
        elif expected["kind"] in {"category", "product"}:
            expected["categories"] = {title_words(str(category)) for category in expected["categories"]}
            if expected["kind"] == "product":
                expected["title_any"] = [[title_words(token) for token in group] for group in expected["title_any"]]
        elif expected["kind"] != "negative":
            raise ValueError("Unknown reference type.")
    Random(203).shuffle(rows)
    return rows


def run(cases, connection, output):
    stats = defaultdict(Counter)
    latencies = []
    with output.open("x", encoding="utf-8") as attempts:
        for case in cases:
            payload = json.dumps({"query": case["query"], "mode": "adaptive", "assist": False, "limit": 4})
            started = perf_counter()
            result = None
            try:
                connection.request("POST", "/api/v1/search", payload, {"Content-Type": "application/json"})
                response = connection.getresponse()
                raw = response.read()
                status = response.status
                if status == 200:
                    result = json.loads(raw)
            except (OSError, ValueError) as error:
                status = type(error).__name__
                connection.close()
            elapsed = round((perf_counter() - started) * 1000, 2)
            if result is not None:
                marks = grade(case, result)
                latencies.append(elapsed)
            else:
                marks = {"needs_four": bool(case["four_eligible"])}
            counts = {"n": 1, "errors": int(result is None), **{key: int(value) for key, value in marks.items()}}
            stats["overall"].update(counts)
            stats[case["lane"]].update(counts)
            attempts.write(json.dumps({
                "id": case["case_id"], "query": case["query"], "lane": case["lane"],
                "status": status, "grade": marks, "ms": elapsed, "route": (result or {}).get("route"),
                "search_status": (result or {}).get("status"),
                "primary": (result or {}).get("primary", []),
            }, ensure_ascii=False) + "\n")
    latencies.sort()
    return {"stats": dict(stats), "p95_ms": latencies[ceil(0.95 * len(latencies)) - 1] if latencies else None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("labels", type=Path)
    parser.add_argument("output", type=Path, help="New JSONL file for per-query results")
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    reference = read_cases(args.labels, args.sha256)
    connection = HTTPConnection("127.0.0.1", args.port, timeout=10)
    try:
        report = run(reference, connection, args.output)
    finally:
        connection.close()
    print(json.dumps({"sha256": args.sha256, **report}, ensure_ascii=False, indent=2))
    return int(bool(report["stats"]["overall"]["errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
