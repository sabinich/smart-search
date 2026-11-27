import pytest

from searchapp.api import product_dialog
from searchapp.platform_choice import desktop_platform
from searchapp.related_catalog import solution_topic


def test_negative_platform_offers_real_choices_without_database_roundtrip():
    turn = product_dialog(None, "Личный ассистент на ПК (не линукс)", None, {})
    assert turn.prompt["status"] == "clarify" and turn.prompt["primary"] == []
    assert [o["query"] for o in turn.prompt["guidance"]["options"] if o["action"] == "answer"] == ["Windows", "macOS"]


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
