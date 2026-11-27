#!/usr/bin/env python3
"""Resumable probe of forge.sabini.ch /api/v1/search over the strange-query corpus."""
import csv
import json
import os
import subprocess
import sys
import time

BASE = "/Users/sabinich/.hermes/cache/scratch/smart-search/research/query-patterns"
CSV = BASE + "/corpus.csv"
OUT = BASE + "/site-probe.jsonl"
URL = "https://forge.sabini.ch/api/v1/search"

limit = int(sys.argv[1]) if len(sys.argv) > 1 else 0
delay = float(sys.argv[2]) if len(sys.argv) > 2 else 0.2

rows = list(csv.DictReader(open(CSV, encoding="utf-8")))
done = set()
if os.path.exists(OUT):
    for line in open(OUT, encoding="utf-8"):
        try:
            done.add(json.loads(line)["query"])
        except Exception:
            pass


def titles(items, n=8):
    out = []
    for item in (items or [])[:n]:
        if isinstance(item, dict):
            out.append(item.get("title") or item.get("name") or str(item)[:80])
        else:
            out.append(str(item)[:80])
    return out


count = 0
for i, row in enumerate(rows, 1):
    q = row["query"].strip()
    if not q or q in done:
        continue
    if limit and count >= limit:
        break
    payload = json.dumps({"query": q, "filters": {}, "limit": 10}, ensure_ascii=False)
    proc = subprocess.run(
        ["curl", "-s", "-m", "30", "-H", "Content-Type: application/json", "--data-binary", "@-", URL],
        input=payload.encode("utf-8"), capture_output=True,
    )
    body = proc.stdout.decode("utf-8", "replace")
    rec = {
        "n": i,
        "query": q,
        "intent_group": row.get("intent_group", ""),
        "expected": row.get("expected_product", ""),
        "expected_failure": row.get("failure_reason_code", ""),
        "status": "error",
        "reason": None,
        "route": None,
        "primary_count": 0,
        "primary": [],
        "alternatives": [],
        "complements": [],
        "suggestions": [],
        "guidance": None,
        "assist": None,
        "raw_len": len(body),
    }
    try:
        data = json.loads(body)
        rec.update({
            "status": data.get("status", "unknown"),
            "reason": data.get("reason"),
            "route": data.get("route"),
            "primary_count": len(data.get("primary") or []),
            "primary": titles(data.get("primary")),
            "alternatives": titles(data.get("alternatives"), 4),
            "complements": titles(data.get("complements"), 4),
            "suggestions": titles(data.get("suggestions"), 4),
            "guidance": data.get("guidance"),
            "assist": data.get("assist"),
        })
    except Exception as exc:
        rec["error"] = str(exc)[:180]
    with open(OUT, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    count += 1
    print(f"[{i:03d}] {rec['status']:9s} p={rec['primary_count']:2d} {q[:64]}", flush=True)
    time.sleep(delay)

print("DONE, probed this run:", count)
