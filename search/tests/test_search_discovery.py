
import re

from searchapp.assistance import can_assist, clarified_query, standalone_answer
from searchapp.discovery import _catalog_picks, discovery_context, discover, public_discovery
from searchapp.hardware_topics import HARDWARE_TOPICS
from searchapp.topics import topics_for


def test_discovery_context_uses_the_store_filter_before_the_recent_kind():
    assert discovery_context({"kind": "software"}, "hardware") == "software"
    assert discovery_context({}, "hardware") == "hardware"
    assert discovery_context({}, None) is None


def test_discovery_cannot_show_an_unavailable_pick_when_requested_scope_excludes_it():
    class NoConnection:
        def execute(self, *_args):
            raise AssertionError("no query is needed")

    assert discover(NoConnection(), {"available": False}, "hardware") is None


def test_discovery_card_list_is_distinct_and_contains_no_popularity_counts():
    offers = [{"doc_key": "a", "offer_id": "1", "traffic": 90},
              {"doc_key": "a", "offer_id": "2", "traffic": 500},
              {"doc_key": "b", "offer_id": "3", "traffic": 30}]
    result = public_discovery(offers, "hardware", "popular")
    assert [item["offer_id"] for item in result["items"]] == ["1", "3"]
    assert all("traffic" not in item for item in result["items"])


def test_partial_popularity_is_completed_with_catalog_inventory_using_an_accurate_label():
    from types import SimpleNamespace

    popular = [{"doc_key": "a", "offer_id": "1"}]
    catalog = [{"doc_key": key, "offer_id": key} for key in "abcd"]

    class Connection:
        def __init__(self):
            self.queries = iter((popular, catalog))

        def execute(self, *_):
            return SimpleNamespace(fetchall=lambda: next(self.queries))

    response = _catalog_picks(Connection(), {}, "hardware")
    assert [item["doc_key"] for item in response["items"]] == list("abcd")
    assert response["kind"] == "catalog"


def test_follow_up_keeps_the_original_request_and_only_passes_safe_standalone_answers():
    assert clarified_query("Нужно оснастить пост", "проводные наушники") == (
        "Нужно оснастить пост. Уточнение покупателя: проводные наушники"
    )
    assert standalone_answer("Нужен монитор или проектор для переговорной", "монитор")
    assert not standalone_answer("Нужен монитор для переговорной, диагональ 28 дюймов", "монитор")
    assert not standalone_answer("Нужен блок с совместимостью с CRS326-24G-2S+RM", "сетевой модуль")


def test_an_answer_that_found_cards_does_not_call_the_model_again():
    query = clarified_query("Уточните товар", "Проводная клавиатура")
    success = {"status": "ok", "primary": [{"offer_id": "12"}], "route": "lexical"}
    assert can_assist(query, success)
    assert not can_assist(query, success, answered=True)
    assert can_assist(query, {**success, "status": "no_match", "primary": []}, answered=True)


def test_a_barcode_scanner_requires_the_device_not_another_product_with_a_scanner():
    topics, _ = topics_for("Нужен сканер штрихкодов для кассы", HARDWARE_TOPICS)
    [topic] = topics
    assert topic.label == "сканеры штрихкодов"
    assert re.search(topic.title_pattern, "беспроводной 2d сканер штрихкодов", re.I)
    assert not re.search(topic.title_pattern, "прайс-чекер со сканером штрихкодов", re.I)
