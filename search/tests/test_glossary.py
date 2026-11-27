import csv
from time import perf_counter

import pytest

from searchapp.glossary import Glossary
from searchapp.normalize import interpret
from searchapp.search import _glossary_titles


HEADER = ("kind", "group_id", "src", "dst", "weight")


def write_glossary(tmp_path, rows, *, name="glossary.csv", header=HEADER):
    path = tmp_path / name
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(header)
        writer.writerows(rows)
    return path


def test_explicit_direction_wins_and_cannot_be_inferred_back_through_a_group(tmp_path):
    glossary = Glossary.from_csv(write_glossary(tmp_path, [
        ("group", "g1", "Северный комплект", "", "0.6"),
        ("group", "g1", "North Kit", "", "0.6"),
        ("group", "g1", "North Kit Standard", "", "0.6"),
        ("one_way", "", "Северный комплект", "North Kit", "0.6"),
        ("one_way", "", "North Kit", "External Kit", "0.6"),
    ]))

    assert glossary.row_count == 5
    assert glossary.weight == 0.6
    candidates = glossary.expansions("  северный   КОМПЛЕКТ ")
    assert [(item.query, item.kind, item.matched_source, item.group_id, item.weight) for item in candidates] == [
        ("North Kit", "one_way", "Северный комплект", None, 0.6),
        ("North Kit Standard", "group", "Северный комплект", "g1", 0.6),
    ]
    assert [item.query for item in glossary.expansions("North Kit")] == ["External Kit", "North Kit Standard"]
    assert glossary.expansions("External Kit") == []
    assert glossary.expansions("купить Северный комплект на 12 месяцев") == []
    assert glossary.expansions("северный\u200b комплект") == []


def test_overlapping_groups_do_not_link_unrelated_destinations(tmp_path):
    glossary = Glossary.from_csv(write_glossary(tmp_path, [
        ("group", "desk", "Desk Pro", "", "0.6"),
        ("group", "desk", "Pro", "", "0.6"),
        ("group", "cloud", "Cloud Pro", "", "0.6"),
        ("group", "cloud", "pro", "", "0.6"),
    ]))
    assert glossary.expansions("pro") == []
    assert [(item.query, item.group_id) for item in glossary.expansions("Desk Pro")] == [("Pro", "desk")]
    assert [(item.query, item.group_id) for item in glossary.expansions("Cloud Pro")] == [("pro", "cloud")]


def test_order_is_stable_under_reordered_rows_and_candidates_are_bounded(tmp_path):
    rows = [("group", "kits", "Kit", "", "0.60")]
    rows += [("group", "kits", f"Kit {number:02}", "", "0.6") for number in reversed(range(40))]
    rows += [("group", "kits", "kit 01", "", "0.6"), ("one_way", "", "Kit", "Zulu Kit", "0.6")]
    glossary = Glossary.from_csv(write_glossary(tmp_path, rows))
    reordered = Glossary.from_csv(write_glossary(tmp_path, reversed(rows), name="reordered.csv"))
    assert glossary.expansions("Kit") == reordered.expansions("Kit")
    assert [item.query for item in glossary.expansions("Kit", limit=3)] == ["Zulu Kit", "Kit 00", "Kit 01"]
    assert len(glossary.expansions("Kit")) == 8
    assert len(glossary.expansions("Kit", limit=500)) == 32
    assert glossary.expansions("Kit", limit=0) == []


def test_missing_optional_glossary_is_empty(tmp_path):
    glossary = Glossary.from_csv(tmp_path / "missing.csv")
    assert glossary.row_count == 0
    assert glossary.weight is None
    assert glossary.expansions("Kit") == []


@pytest.mark.parametrize("row", [
    ("unknown", "", "Private Sentinel", "North Kit", "0.6"),
    ("one_way", "g1", "Private Sentinel", "North Kit", "0.6"),
    ("one_way", "", "Private Sentinel", "", "0.6"),
    ("one_way", "", "Private Sentinel", "private sentinel", "0.6"),
    ("one_way", "", "Private Sentinel\nInjected", "North Kit", "0.6"),
    ("one_way", "", "Private Sentinel", "<script>North Kit</script>", "0.6"),
    ("one_way", "", "Private Sentinel", "https://example.test/kit", "0.6"),
    ("one_way", "", "Private Sentinel", "North Kit", "NaN"),
    ("group", "", "Private Sentinel", "", "0.6"),
    ("group", "g1", "Private Sentinel", "North Kit", "0.6"),
    ("group", "g1", "Private Sentinel", "", "0.6"),
])
def test_invalid_data_fails_closed_without_echoing_a_private_literal(tmp_path, row):
    with pytest.raises(ValueError) as error:
        Glossary.from_csv(write_glossary(tmp_path, [row]))
    assert "Private Sentinel" not in str(error.value)


def test_unequal_weights_and_invalid_headers_are_rejected(tmp_path):
    with pytest.raises(ValueError, match="uniform"):
        Glossary.from_csv(write_glossary(tmp_path, [
            ("one_way", "", "First", "Second", "0.6"),
            ("one_way", "", "Second", "Third", "0.7"),
        ]))
    with pytest.raises(ValueError, match="headers"):
        Glossary.from_csv(write_glossary(tmp_path, [], header=("kind", "group_id", "src", "dst", "dst")))


def test_contextual_source_respects_boundaries_and_excluded_mentions(tmp_path):
    from searchapp.glossary import Glossary
    path = tmp_path / "reviewed.csv"
    path.write_text("kind,group_id,src,dst,weight\n"
                    "one_way,,корпоративный бэкап,резервное копирование,0.6\n"
                    "one_way,,бэкап,резервное копирование,0.6\n"
                    "one_way,,архиватор,архивное ПО,0.6\n", encoding="utf-8")
    index = Glossary.from_csv(path)
    assert index.contextual_sources("ищем корпоративный бэкап для рабочих станций") == ["корпоративный бэкап"]
    assert index.contextual_sources("кроме корпоративный бэкап") == []
    assert index.contextual_sources("ищем систему без корпоративного бэкап, только для архива") == []
    assert index.contextual_sources("проверь SKU-архиватор-029") == []
    assert index.contextual_sources("суперархиватор") == []
    assert index.contextual_sources("ищем корпоративный бэкап или архиватор") == [
        "корпоративный бэкап", "архиватор",
    ]


@pytest.mark.parametrize("query", ["Astra Linuks", "astra liunx", "Astra Unlisted Model"])
def test_vendor_fragment_cannot_replace_the_requested_product_name(tmp_path, query):
    glossary = Glossary.from_csv(write_glossary(tmp_path, [
        ("group", "astra", "Astra", "", "0.6"),
        ("group", "astra", "Astra Automation", "", "0.6"),
        ("group", "astra", "Astra Linux", "", "0.6"),
    ]))

    class UnexpectedLookup:
        def transaction(self):
            raise AssertionError("an isolated vendor token is not a product name")

    assert _glossary_titles(UnexpectedLookup(), glossary, {"kind": None}, interpret(query), {},
                            deadline=perf_counter() + 2) == ([], None)
