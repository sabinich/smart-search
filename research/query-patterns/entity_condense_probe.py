#!/usr/bin/env python3
"""Measure how many zero-result queries start returning products after entity extraction."""
import json
import os
import re
import subprocess
import sys
import time

BASE = "/Users/sabinich/.hermes/cache/scratch/smart-search/research/query-patterns"
SRC = BASE + "/site-probe-classified.json"
OUT = BASE + "/entity-condense-probe.jsonl"
LIMIT = int(sys.argv[1]) if len(sys.argv) > 1 else 0

ENTITIES = [
    ("1с бухгалтерия", r"1с[:\s-]*бухгалтер"),
    ("1с", r"\b1с\b"),
    ("астра linux", r"астра\s*linux|\bастр[ау]\b"),
    ("office", r"\boffice\b|\bофис\b(?!н(?:ое|ый|ую|ой))"),
    ("windows", r"\bwindows\b|\bвиндоус\b"),
    ("kaspersky", r"касперск|kaspersky"),
    ("антивирус", r"антивирус|антивирь"),
    ("ideco", r"\b(?:айдеко|ideco)\b"),
    ("криптопро", r"крипто[ -]?про"),
    ("резервное копирование", r"резервн\w*\s+копировани\w*|бэкап"),
    ("softline", r"софтлайн|softline"),
    ("сервер", r"\bсервер\w*\b"),
    ("эдо", r"\bэдо\b|документооборот"),
    ("maxpatrol", r"макс.?патрол|max.?patrol"),
    ("dr web", r"доктор веб|dr.?web"),
    ("ноутбук", r"\bноутбук\w*\b"),
    ("коммутатор", r"\bкоммутатор\w*\b"),
]

rows = [r for r in json.load(open(SRC, encoding="utf-8")) if r["class"] == "zero"]
done = set()
if os.path.exists(OUT):
    for line in open(OUT, encoding="utf-8"):
        try:
            done.add(json.loads(line)["query"])
        except Exception:
            pass


def ask(q):
    payload = json.dumps({"query": q, "filters": {}, "limit": 10}, ensure_ascii=False)
    proc = subprocess.run(
        ["curl", "-s", "-m", "30", "-H", "Content-Type: application/json",
         "--data-binary", "@-", "https://forge.sabini.ch/api/v1/search"],
        input=payload.encode("utf-8"), capture_output=True,
    )
    try:
        data = json.loads(proc.stdout.decode("utf-8", "replace"))
        primary = data.get("primary") or []
        return data.get("status"), len(primary), (primary[0].get("title", "")[:90] if primary else "")
    except Exception as exc:
        return "error", 0, str(exc)[:80]


count = 0
for r in rows:
    q = r["query"]
    if q in done:
        continue
    if LIMIT and count >= LIMIT:
        break
    found = [name for name, pat in ENTITIES if re.search(pat, q.lower())][:2]
    if found:
        status, n, top = ask(" ".join(found))
    else:
        status, n, top = "no_entity", 0, ""
    rec = {"query": q, "intent_group": r["intent_group"], "before_status": r["status"],
           "entities": found, "after_status": status, "after_count": n, "top": top}
    with open(OUT, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    count += 1
    if count % 20 == 0:
        print("probed", count, flush=True)
    time.sleep(0.1)
print("DONE this run", count)
