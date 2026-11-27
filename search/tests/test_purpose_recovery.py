from searchapp.purpose_recovery import PurposeRequest, select_purpose
from searchapp.task_catalog import TaskCandidate, TaskProfile


def candidate(category, score, *, neighbor=0.42, lexical=22):
    return TaskCandidate(TaskProfile(category, category, "", ("Назначение",), ("Пример",)),
                         score, neighbor, lexical, 0.85, 0)


def test_purpose_requests_keep_goal_and_owned_device_separate():
    request = PurposeRequest.read("Монитор уже стоит. Ищем отдельное устройство для рисования пером на столе", {})
    assert request
    assert "монитор" not in request.goal
    assert "монитор" in request.context


def test_unverified_compatibility_quantity_and_article_never_become_generic_browse():
    for query in (
        "Нужна штука чтобы рисовать на экране, совместимая с Acer",
        "Хочу запитать технику, обязательно автономность 24 часа",
        "Нужна техника для рисования, ищу артикул KN50060",
    ):
        assert PurposeRequest.read(query, {}) is None


def test_pick_requires_confidence_and_gap_between_different_scopes():
    first, second = candidate("A", 3.9), candidate("B", 3.3)
    assert select_purpose((first, second)) == first
    assert select_purpose((first, candidate("B", 3.86))) is None
    assert select_purpose((candidate("A", 3.9, lexical=0), second)) is None


def test_classifier_only_accepts_allowed_type_and_quote_from_requested_action(monkeypatch):
    from searchapp.assistance import Assistant

    request = PurposeRequest.read(
        "Монитор уже стоит. Ищем отдельное устройство для рисования пером на столе", {})
    assistant = Assistant("http://127.0.0.1:18198", timeout=1)
    offered = (candidate("A", 3.9), candidate("B", 3.3))
    responses = iter([
        {"id": 2, "evidence": "рисования пером"},
        {"id": 0, "evidence": "монитор уже стоит"},
        {"id": 0, "evidence": "рисования пером"},
    ])
    monkeypatch.setattr(assistant, "_complete", lambda *args, **kwargs: (next(responses), "planned"))
    assert assistant.purpose(request, offered)[0] is None
    assert assistant.purpose(request, offered)[0] is None
    assert assistant.purpose(request, offered)[0] == offered[0]
