import csv
import io

import pytest

from scripts.wordstat_candidates import review_rows, wordstat_csv, wordstat_json, write_review
from searchapp.glossary import Glossary


def test_market_counts_are_kept_separate_without_summing_or_adding_synonyms(tmp_path):
    glossary_path = tmp_path / "glossary.csv"
    glossary_path.write_text(
        "kind,group_id,src,dst,weight\none_way,,сетевое хранилище,NAS,0.6\n", encoding="utf-8"
    )
    rows = wordstat_json({
        "totalCount": "35",
        "results": [{"phrase": "сетевое хранилище", "count": "25"},
                    {"phrase": "Сетевое хранилище", "count": "24"}],
        "associations": [{"phrase": "сетевое хранилище", "count": "12"}],
    })
    review = review_rows(rows, "хранилище", "2026-09-30", "77", Glossary.from_csv(glossary_path))
    output = io.StringIO()
    write_review(output, review)
    records = list(csv.DictReader(io.StringIO(output.getvalue())))
    assert [(row["source"], row["count"], row["known_glossary"]) for row in records] == [
        ("results", "25", "true"), ("associations", "12", "true"),
    ]
    assert {row["decision"] for row in records} == {"review"}


def test_ui_export_column_choice_and_invalid_inputs():
    export = io.StringIO("Фраза;Число запросов\nдисковая полка;1 234\n")
    assert list(wordstat_csv(export, "Фраза", "Число запросов", "results")) == [
        ("results", "дисковая полка", "1 234"),
    ]
    with pytest.raises(ValueError):
        review_rows([("results", "=formula()", "10")], "хранилище", "2026-09-30", "77", None)
    with pytest.raises(ValueError):
        review_rows([("results", "дисковая полка", "-1")], "хранилище", "2026-09-30", "77", None)
