"""Replay the team's labeled query and dialogue package on a test storefront."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from time import monotonic
from urllib.error import URLError
from urllib.request import Request, urlopen


def read_rows(directory, manifest, name):
    content = (directory / name).read_bytes()
    if sha256(content).hexdigest() != manifest[name]:
        raise ValueError(f"Checksum mismatch for {name}")
    return [json.loads(line) for line in content.splitlines() if line.strip()]


def scenarios(queries, dialogs):
    for row in queries:
        yield row["query_id"], row["intent_route"], 1, {"query": row["query_text"]}
    for row in dialogs:
        first, *answers = row["user_turns"]
        yield row["dialog_id"], "dialog", 1, {"query": first}
        for index in range(1, len(answers) + 1):
            yield (
                row["dialog_id"],
                "dialog",
                index + 1,
                {"query": first, "answer": "; ".join(answers[:index])},
            )


def observe(endpoint, payload, assist):
    req = Request(
        endpoint,
        json.dumps({**payload, "limit": 8, "assist": assist}).encode(),
        {"Content-Type": "application/json"},
    )
    started = monotonic()
    try:
        with urlopen(req, timeout=15) as response:
            result = json.load(response)
        record = {
            "status": result["status"],
            "route": result.get("route"),
            "reason": result.get("reason"),
            "primary": [item["offer_id"] for item in result["primary"]],
            "related": [item["offer_id"] for item in result["alternatives"]],
            "dialog_complete": bool(result.get("dialog_complete")),
        }
    except (OSError, URLError, ValueError, KeyError) as exc:
        record = {"status": "error", "error": str(exc)}
    return {**record, "ms": round((monotonic() - started) * 1000, 1)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    parser.add_argument("output", type=Path, help="New JSONL output file")
    parser.add_argument("--url", default="http://127.0.0.1:8955")
    parser.add_argument("--assist", action="store_true")
    args = parser.parse_args()
    package = json.loads((args.corpus / "manifest.json").read_text(encoding="utf-8"))
    manifest = {row["path"]: row["sha256"] for row in package["files"]}
    queries, dialogs = (read_rows(args.corpus, manifest, name) for name in ("queries.jsonl", "dialogs.jsonl"))
    counts = Counter()
    with args.output.open("x", encoding="utf-8") as output:
        for case, intent, turn, payload in scenarios(queries, dialogs):
            result = observe(args.url.rstrip("/") + "/api/v1/search", payload, args.assist)
            counts[result["status"]] += 1
            output.write(
                json.dumps(
                    {"id": case, "turn": turn, "intent": intent, **result},
                    ensure_ascii=False,
                )
                + "\n"
            )
    print(json.dumps(counts, ensure_ascii=False))
    return int(bool(counts["error"]))


if __name__ == "__main__":
    raise SystemExit(main())
