"""Turn locally exported Wordstat counts into a human review queue."""

import argparse
import csv
import json
import re
from datetime import date
from pathlib import Path

from searchapp.glossary import Glossary
from searchapp.normalize import text_key


_SOURCES = ("results", "associations")
_FIELDS = ("seed", "period_end", "region", "source", "phrase", "count", "known_glossary", "decision")


def wordstat_json(export):
    if not isinstance(export, dict) or not any(source in export for source in _SOURCES):
        raise ValueError("Expected the results or associations array from Wordstat GetTop")
    for source in _SOURCES:
        items = export.get(source, [])
        if not isinstance(items, list):
            raise ValueError(f"Expected an array in {source}")
        for item in items:
            if not isinstance(item, dict) or not {"phrase", "count"} <= item.keys():
                raise ValueError(f"Invalid Wordstat row in {source}")
            yield source, item["phrase"], item["count"]


def wordstat_csv(export, phrase_column, count_column, source):
    dialect = csv.Sniffer().sniff(export.readline(), delimiters=",;\t")
    export.seek(0)
    reader = csv.DictReader(export, dialect=dialect, strict=True)
    if phrase_column == count_column or not {phrase_column, count_column} <= set(reader.fieldnames or []):
        raise ValueError("The selected CSV columns are missing or identical")
    for row in reader:
        yield source, row[phrase_column], row[count_column]


def label(value):
    if not isinstance(value, str) or not value.isprintable():
        raise ValueError("Invalid Wordstat text")
    value = value.strip()
    if not value or len(value) > 400 or not value[0].isalnum():
        raise ValueError("Invalid Wordstat text")
    return value


def review_rows(rows, seed, period_end, region, glossary):
    seed, region = label(seed), label(region)
    period_end = date.fromisoformat(period_end).isoformat()
    unique = {}
    for source, raw_phrase, raw_count in rows:
        phrase = label(raw_phrase)
        count = re.sub(r"[ \u00a0\u202f]", "", str(raw_count))
        if not re.fullmatch(r"[0-9]{1,19}", count):
            raise ValueError("Invalid Wordstat count")
        count = int(count)
        known = bool(glossary and (glossary.expansions(phrase) or glossary.contextual_sources(phrase)))
        key = (source, text_key(phrase))
        if key not in unique or count > unique[key][5]:
            unique[key] = (seed, period_end, region, source, phrase, count, str(known).lower(), "review")
    return sorted(unique.values(), key=lambda row: (_SOURCES.index(row[3]), -row[5], text_key(row[4])))


def write_review(output, review):
    writer = csv.writer(output)
    writer.writerow(_FIELDS)
    writer.writerows(review)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--seed", required=True)
    parser.add_argument("--period-end", required=True, help="Last day in the data, in YYYY-MM-DD format")
    parser.add_argument("--region", required=True)
    parser.add_argument("--glossary", type=Path)
    parser.add_argument("--section", choices=_SOURCES, help="Wordstat section for a CSV export")
    parser.add_argument("--phrase-column", default="Фраза")
    parser.add_argument("--count-column", default="Число запросов")
    args = parser.parse_args()
    try:
        glossary = Glossary.from_csv(args.glossary) if args.glossary else None
        with args.input.open(encoding="utf-8-sig", newline="") as source:
            if args.input.suffix.lower() == ".json":
                rows = wordstat_json(json.load(source))
            elif args.section and args.input.suffix.lower() == ".csv":
                rows = wordstat_csv(source, args.phrase_column, args.count_column, args.section)
            else:
                parser.error("Pass GetTop JSON or a CSV export with --section")
            review = review_rows(rows, args.seed, args.period_end, args.region, glossary)
        with args.output.open("x", encoding="utf-8-sig", newline="") as destination:
            write_review(destination, review)
    except (OSError, ValueError, csv.Error) as exc:
        parser.exit(2, f"Wordstat import failed: {exc}\n")


if __name__ == "__main__":
    main()
