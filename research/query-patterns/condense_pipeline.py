#!/usr/bin/env python3
"""Prototype: long thought-stream query -> short QueryPlan with guaranteed non-empty fallback.

No LLM, no new services, no new indexes. Uses only regex + dictionaries + the
existing /api/v1/search endpoint and the category vocabulary already in the image.
"""
import json
import os
import re
import subprocess
import sys
import time

BASE = "/Users/sabinich/.hermes/cache/scratch/smart-search/research/query-patterns"
CORPUS = BASE + "/corpus.csv"
OUT = BASE + "/condense-pipeline-probe.jsonl"
URL = "https://forge.sabini.ch/api/v1/search"

# entity name -> (regex, search phrase to send)
ENTITIES = [
    ("1c", r"\b1с\b|1с:", "1с"),
    ("1c_accounting", r"1с[:\s-]*бухгалтер|зуп|управление персоналом|зарплат", "1с бухгалтерия"),
    ("office", r"\boffice\b|\bофис\b(?!н(?:ое|ый|ую|ой))|365", "office"),
    ("windows", r"\bwindows\b|виндоус|win\s?11|win\s?10", "windows"),
    ("astra", r"астра\s*linux|\bастр[ау]\b|\bальт\b|\bред\s*ос\b", "Astra Linux"),
    ("antivirus", r"антивирус|антивирь|касперск|kaspersky|доктор веб|dr.?web", "антивирус"),
    ("ideco", r"\bайдеко\b|\bideco\b", "ideco"),
    ("maxpatrol", r"макс.?патрол|max.?patrol", "maxpatrol"),
    ("cryptopro", r"крипто[ -]?про|\bэцп\b|электронн\w+\s+подпис", "криптопро"),
    ("backup", r"резервн\w*\s+копировани\w*|бэкап|backup", "резервное копирование"),
    ("server", r"\bсервер\w*\b|\brack\b|\btower\b", "серверы"),
    ("network", r"коммутатор|роутер|маршрутизатор|сетев\w+\s+оборудован", "коммутаторы"),
    ("laptop", r"ноутбук|ноут", "ноутбуки"),
    ("softline", r"софтлайн|softline", "софтлайн"),
    ("license", r"лиценз|лицензион", "лицензии ПО"),
    ("edo", r"\bэдо\b|документооборот|сбис|диадок", "эдо"),
]
ANALOGS = [
    (r"аналог\w*|вместо|замена|импортозамещ", r"windows|виндоус", "Astra Linux"),
    (r"аналог\w*|вместо|замена|импортозамещ", r"office|офис(?!н)", "Р7 Office"),
    (r"аналог\w*|вместо|замена|импортозамещ", r"касперск|kaspersky", "антивирус"),
]
WRONG_SENSE = re.compile(r"недр|добыч|алкоголь|такси|пирацетам|футбол|мебель|кресло|диван", re.I)
PROBLEM = re.compile(r"ошибк|не работает|не активир|не продлева|нет лиценз|не приходит|не видит|зависл", re.I)
AUTO_DEDUCT = re.compile(r"автопродл|отключить подписк|продлить подписк|списали деньги", re.I)
SEATS = re.compile(r"\bна\s+(\d{1,3})\s+(?:сотрудник\w*|человек\w*|персон\w*|пк|компьютер\w*|пользовател\w*|рабоч\w+\s+мест\w*)", re.I)
CATEGORY_FALLBACKS = ["лицензии ПО", "офисные программы", "антивирус", "серверы",
                      "резервное копирование", "Astra Linux", "ноутбуки", "коммутаторы"]


def build_plan(query):
    raw = query.strip()
    q = raw.lower().replace("ё", "е")
    attrs = {}
    if m := SEATS.search(q):
        attrs["min_seats"] = int(m.group(1))
    found = []
    for name, pattern, phrase in ENTITIES:
        if re.search(pattern, q, re.I) and phrase not in found:
            found.append(phrase)
    analogs = []
    for trigger, source, target in ANALOGS:
        if re.search(trigger, q, re.I) and re.search(source, q, re.I) and target not in analogs:
            analogs.append(target)
    for target in analogs:
        if target not in found:
            found.append(target)
    intent = "buy"
    if PROBLEM.search(q):
        intent = "troubleshoot"
    if AUTO_DEDUCT.search(q):
        intent = "renew"
    if re.search(r"пират|налогов|фнс|обман|мошенник|подделал", q, re.I):
        intent = "trust"
    if re.search(r"аналог|вместо|импортозамещ", q, re.I):
        intent = "alternative"
    if WRONG_SENSE.search(q) and "лицензии ПО" in found and len(found) == 1:
        return {"query": raw, "mode": "clarify", "intent": intent, "attributes": attrs,
                "entities": [], "primary": "", "fallbacks": [],
                "clarify": "Вы имеете в виду лицензию на ПО или другой вид лицензии?"}
    primary = " ".join(found[:2]) if found else ""
    fallbacks = [f for f in CATEGORY_FALLBACKS if f != primary][:4]
    return {"query": raw, "mode": "search" if primary else "fallback", "intent": intent,
            "attributes": attrs, "entities": found, "primary": primary, "fallbacks": fallbacks,
            "clarify": None}


def ask(q):
    payload = json.dumps({"query": q, "filters": {}, "limit": 10}, ensure_ascii=False)
    proc = subprocess.run(
        ["curl", "-s", "-m", "30", "-H", "Content-Type: application/json",
         "--data-binary", "@-", URL], input=payload.encode("utf-8"), capture_output=True)
    try:
        data = json.loads(proc.stdout.decode("utf-8", "replace"))
        items = data.get("primary") or []
        return data.get("status"), len(items), (items[0].get("title", "")[:70] if items else "")
    except Exception as exc:
        return "error", 0, str(exc)[:70]


limit = int(sys.argv[1]) if len(sys.argv) > 1 else 0
import csv
rows = [r["query"] for r in csv.DictReader(open(CORPUS, encoding="utf-8"))]
done = set()
if os.path.exists(OUT):
    for line in open(OUT, encoding="utf-8"):
        try:
            done.add(json.loads(line)["query"])
        except Exception:
            pass
count = 0
for q in rows:
    if q in done:
        continue
    if limit and count >= limit:
        break
    plan = build_plan(q)
    record = dict(plan)
    record["attempts"] = []
    if plan["mode"] == "search":
        for candidate in [plan["primary"]] + plan["fallbacks"]:
            status, n, top = ask(candidate)
            record["attempts"].append({"query": candidate, "status": status, "n": n, "top": top})
            if n > 0:
                break
    elif plan["mode"] == "fallback":
        for candidate in plan["fallbacks"]:
            status, n, top = ask(candidate)
            record["attempts"].append({"query": candidate, "status": status, "n": n, "top": top})
            if n > 0:
                break
    record["final_n"] = record["attempts"][-1]["n"] if record["attempts"] else 0
    record["final_query"] = record["attempts"][-1]["query"] if record["attempts"] else ""
    record["final_top"] = record["attempts"][-1]["top"] if record["attempts"] else ""
    with open(OUT, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    count += 1
    if count % 40 == 0:
        print("probed", count, flush=True)
    time.sleep(0.05)
print("DONE this run", count)
