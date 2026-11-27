import pytest

from searchapp.api import product_dialog
from searchapp.platform_choice import desktop_platform
from searchapp.related_catalog import solution_topic


def test_platform_exclusion_searches_all_remaining_platforms_immediately():
    turn = product_dialog(None, "редактор не под Windows", None, {})
    assert turn.scope == {"platform": ["linux", "macos"], "kind": "software"}
    assert turn.prompt is None


@pytest.mark.parametrize("query,answer,host,expected", [
    ("редактор не под Linux", "Windows", {}, "windows"),
    ("редактор не на Windows", None, {"platform": ["windows", "linux"]}, "linux"),
    ("антивирус кроме macOS", "для Linux", {"available": True}, "linux"),
])
def test_platform_answer_and_host_scope_are_preserved(query, answer, host, expected):
    turn = product_dialog(None, query, answer, host)
    assert turn.scope == {**host, "platform": [expected], "kind": "software"}
    assert not turn.prompt


def test_rejected_and_conflicting_platforms_do_not_open_catalog():
    for answer, scope in [("Linux", {}), (None, {"platform": ["linux"]})]:
        turn = product_dialog(None, "приложение не для линукс", answer, scope)
        assert turn.prompt["reason"] == "conflicting_constraints"
    assert desktop_platform("ноутбук без ОС", None, {}) is None
    assert desktop_platform("редактор под Linux", None, {}) is None


def test_topic_is_software_and_hardware_or_training_are_not_assumed():
    assert solution_topic("ИИ-агенты для автоматизации") is not None
    assert solution_topic("Курс по ИИ-агентам") is None
    assert solution_topic("видеокарта для нейросети") is None


@pytest.mark.parametrize("reason", ["ambiguous_query", "no_candidates", "no_named_offer",
                                     "no_eligible_offers", "conflicting_constraints"])
def test_unsuccessful_answer_finishes_the_turn_for_every_product_domain(reason):
    from searchapp.api import finish_search_turn
    result = dict(status="clarify", reason=reason, primary=[], alternatives=[], assist={"available": True},
                  discovery={"items": ["unrelated"]}, guidance={"question": "Повторите запрос", "follow_up": True},
                  suggestions=["retry"])
    finish_search_turn(result, "условия уже указаны")
    assert result["status"] == "no_match" and result["dialog_complete"]
    assert result["guidance"] is None and not result["suggestions"]
    assert ("discovery" in result) == (reason != "conflicting_constraints")
    assert not result["assist"]["available"]


@pytest.mark.parametrize("group", ["primary", "alternatives"])
def test_real_offers_take_precedence_over_a_question(group):
    from searchapp.api import finish_search_turn
    result = dict(status="ok", reason="catalog_match", primary=[], alternatives=[], guidance={"question": "Что ищете?"})
    result[group] = [{"offer_id": "product"}]
    finish_search_turn(result, None)
    assert result[group] and not result["guidance"]


def test_initial_ambiguity_with_actionable_options_keeps_the_question():
    from searchapp.api import finish_search_turn
    result = dict(status="clarify", reason="ambiguous_query", guidance={"options": [{"query": "Кабели"}]})
    finish_search_turn(result, None)
    assert result["guidance"]["options"][0]["query"] == "Кабели"
