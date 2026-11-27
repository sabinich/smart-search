"""The storefront sends the original query, accumulated answer and original filters on every turn."""
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from fastapi import Response

from searchapp import api


@pytest.fixture
def storefront(monkeypatch):
    seen = []

    class Connection:
        def execute(self, sql, params=None):
            rows = []
            if 'candidate.name' in sql:
                rows = [{"name": name} for name in params[0] if name in {"sven", "epson", "атол"}]
            if 'RECURSIVE selected' in sql:
                rows = [{"category_id": category} for category in params[0]]
            return rows if "RECURSIVE selected" in sql else SimpleNamespace(fetchall=lambda: rows)

    def retrieve(conn, query, filters, *args, **kwargs):
        seen.append((query, filters.copy()))
        return dict(status="ok", route="catalog_capability", primary=[{"offer_id": "7"}],
                    reason="catalog_match", top_four=[], timings_ms={})

    monkeypatch.setattr(api, "search", retrieve)
    app = api.create_app(SimpleNamespace(assistant_url=None, assistant_auto=True, allowed_origins=(),
                                         allow_eval_modes=True))
    app.state.pool = SimpleNamespace(connection=lambda: nullcontext(Connection()))
    app.state.semantic = None
    endpoint = next(route.endpoint for route in app.routes if getattr(route, "path", "") == "/api/v1/search")

    def submit(query, answer=None, filters=None, previous=None, *, selected=False):
        payload = {"query": query, "mode": "adaptive", "filters": filters or {}, "clarification_selected": selected}
        if answer:
            payload.update(answer=answer, previous_search_id=previous)
        return endpoint(api.SearchInput(**payload), SimpleNamespace(app=app), Response())

    return submit, seen


@pytest.mark.parametrize("query,answer,category,cue", [
    ("Ищем сканер для стойки регистрации", "Для штрих-кодов, не для документов", "91872", "штрих"),
    ("Как подобрать сетевой адаптер?", "Карта Ethernet для ПК, Wi-Fi не нужен", "86247", "wi-fi"),
    ("Хотим делать резервные копии в офисе", "Программа, диски уже есть", "1033", "программ"),
    ("Нужно уничтожить старый архив", "Бумажные документы", "97732", "бума"),
    ("Какие есть колонки?", "Акустика к компьютеру", "93761", "звук"),
])
def test_ambiguous_request_then_positive_answer(storefront, query, answer, category, cue):
    submit, seen = storefront
    first = submit(query)
    assert (first["status"], first["primary"]) == ("clarify", [])
    assert cue in first["guidance"]["question"].lower()
    assert first["guidance"]["follow_up"]
    assert not seen
    second = submit(query, answer, previous=first["search_id"])
    assert second["status"] == "ok" and not second.get("guidance")
    assert seen[-1][1]["category_id"] == category


@pytest.mark.parametrize("query", [
    "Кабель для сканера", "Колонки SVEN SPS-509", "Нужен проводной сетевой адаптер Ethernet",
    "NAS для резервного копирования", "Уничтожить бумажный архив", "Нужен сканер уязвимостей",
    "Зарядка для колонки без Bluetooth", "Сканер для штрихкодов Zebra", "Сканеры штрихкодов",
])
def test_resolved_or_different_subject_goes_to_normal_retrieval(storefront, query):
    submit, seen = storefront
    assert submit(query)["status"] == "ok"
    assert seen == [(query, {})]


def test_budget_then_branch_choice_keeps_original_brand_and_host_filters(storefront):
    submit, seen = storefront
    query = "Что есть из колонок SVEN до 8000 рублей?"
    filters = {"available": True, "max_price": 9000}
    first = submit(query, filters=filters)
    second = submit(query, "до 6000 рублей", filters, first["search_id"])
    assert second["status"] == "no_match" and second["dialog_complete"]
    choice = first["guidance"]["options"][0]
    assert choice["action"] == "answer"
    third = submit(query, "до 6000 рублей; " + choice["query"], filters, second["search_id"])
    assert third["status"] == "ok"
    assert seen[-1][1] == {"category_id": "93761", "available": True, "max_price": 6000, "vendor": "sven"}


def test_host_category_already_resolves_the_question(storefront):
    submit, seen = storefront
    assert submit("Ищу сканер", filters={"category_id": "94641"})["status"] == "ok"
    assert seen[-1][1]["category_id"] == "94641"


def test_rejected_choices_never_become_the_product(storefront):
    submit, seen = storefront
    query = "Нужен сетевой адаптер"
    first = submit(query)
    second = submit(query, "Не нужен ни Ethernet, ни Wi-Fi", previous=first["search_id"])
    assert second["status"] in {"clarify", "no_match"}
    assert not seen


def test_filtered_section_outside_offered_choices_uses_catalog_search(storefront):
    submit, seen = storefront
    assert submit("Нужен сканер", filters={"category_id": "74117"})["status"] == "ok"
    assert seen == [("Нужен сканер", {"category_id": "74117"})]


def test_brand_in_a_free_text_answer_becomes_a_hard_filter(storefront):
    submit, seen = storefront
    submit("Какие есть колонки?", "Акустика для компьютера SVEN")
    assert seen[-1][1]["vendor"] == "sven"


def test_excluded_vendor_intersects_existing_store_vendor_filter(storefront):
    submit, seen = storefront
    submit("Ищу сканер", "Для документов, кроме Epson", {"vendor": ["Epson", "HP"]})
    assert seen[-1][1]["vendor"] == ["hp"]
    assert seen[-1][1]["category_id"] == "94641"
    assert "epson" not in seen[-1][0].lower()


def test_declining_only_allowed_vendor_does_not_search(storefront):
    submit, seen = storefront
    assert submit("Ищу сканер", "Для документов, кроме Epson", {"vendor": "Epson"})["status"] == "no_match"
    assert not seen


def test_qualification_stays_in_branch_query(storefront):
    submit, seen = storefront
    submit("Какие есть колонки?", "Для компьютера без Bluetooth, только с разъемом USB-C")
    query, scope = seen[-1]
    assert scope["category_id"] == "93761" and "без bluetooth" in query and "usb-c" in query


def test_text_filters_within_a_follow_up_are_reconciled_with_the_original_request(storefront):
    submit, seen = storefront
    result = submit("Ищу сканер от 10000 рублей", "Для штрихкодов до 5000 рублей")
    assert result["reason"] == "conflicting_constraints" and not seen


def test_negative_brand_from_first_turn_applies_to_later_choice(storefront):
    submit, seen = storefront
    query = "Нужен сканер, кроме Epson"
    filters = {"vendor": ["HP", "Epson"]}
    first = submit(query, filters=filters)
    assert first["status"] == "clarify"
    submit(query, "Документы", filters, first["search_id"])
    assert seen[-1][1] == {"category_id": "94641", "vendor": ["hp"]}


def test_missing_scoped_offer_does_not_reopen_the_product_question(storefront, monkeypatch):
    submit, _ = storefront
    monkeypatch.setattr(api, "search", lambda *a, **kw: {
        "status": "clarify", "reason": "low_confidence", "route": "clarify", "primary": [],
        "top_four": [], "timings_ms": {}, "suggestions": ["Unrelated"],
        "guidance": {"question": "Что вам нужно найти?", "options": []},
    })
    result = submit("Какие есть колонки?", "Для компьютера", {"max_price": 1})
    assert result["status"] == "no_match"
    assert result["dialog_complete"] and result["guidance"] is None
    assert result["suggestions"] == []


def test_non_dialog_follow_up_never_retries_without_an_original_brand(storefront, monkeypatch):
    submit, _ = storefront
    queries = []
    def retrieve(conn, query, *args, **kwargs):
        queries.append(query)
        return dict(status="no_match", reason="no_candidates", route="lexical", primary=[], timings_ms={}, top_four=[])
    monkeypatch.setattr(api, "search", retrieve)
    submit("Монитор Epson для офиса", "Монитор")
    assert len(queries) == 1 and "Epson" in queries[0]


def test_negative_vendor_list_keeps_every_exclusion(storefront):
    submit, seen = storefront
    submit("Что есть из колонок?", "Для компьютера, кроме Epson и SVEN", {"vendor": ["Epson", "SVEN", "JBL"]})
    assert seen[-1][1]["vendor"] == ["jbl"]


@pytest.mark.parametrize("family_id,filters,refinements,fixed", [
    ("123", {}, {}, False),
    ("123", {"license_type": "Полная версия"}, {}, True),
    ("123", {}, {"license_type": "Продление"}, True),
    ("999", {}, {}, False),
])
def test_named_family_expansion_uses_grounded_docs_and_license_scope(monkeypatch, family_id, filters, refinements, fixed):
    app = api.create_app(SimpleNamespace(assistant_url=None, allowed_origins=()))
    conn = SimpleNamespace(transaction=nullcontext, execute=lambda *a: None)
    app.state.pool = SimpleNamespace(connection=lambda: nullcontext(conn))
    family = SimpleNamespace(docs={"family:123"})
    queries = []
    def match(query):
        queries.append(query)
        return family
    app.state.offer_index = SimpleNamespace(family_names=SimpleNamespace(match=match))
    monkeypatch.setattr(api, "search_parameters", lambda *a, **kw: {"base": True})
    calls = []
    def parameters(connection, intent, resolved, inventory, selected, *, fixed_license):
        calls.append((selected, inventory, fixed_license, resolved))
        return {"family_scope": True}
    monkeypatch.setattr(api, "named_family_parameters", parameters)
    def offers(connection, fid, params, **kwargs):
        assert fid == "123" and params == {"family_scope": True}
        return {"offers": [{"offer_id":"100"}], "total": 1}
    monkeypatch.setattr(api, "family_offers", offers)
    endpoint = next(r.endpoint for r in app.routes if getattr(r, "path", "") == "/api/v1/families/{family_id}/offers")
    payload = api.FamilyOfferInput(query="Astra Linux", filters=filters, refinements=refinements, inventory="quote")
    result = endpoint(family_id, payload, SimpleNamespace(app=app), Response())
    assert queries == [payload.query]
    if family_id == "999":
        assert calls == [] and result == {"offers": [], "total": 0, "next_offset": None, "options": {}, "event_tracking": False}
    else:
        assert calls == [(family, "quote", fixed, {k:v.lower() for k,v in (filters | refinements).items()})]
        assert result["offers"] == [{"offer_id":"100"}]


def test_one_turn_with_the_answer_already_in_the_request(storefront):
    submit, seen = storefront
    assert submit("Подберите сканер для кассы")["status"] == "ok"
    assert seen[-1][1]["category_id"] == "91872"


def test_cyrillic_catalog_vendor_is_preserved_on_both_turns(storefront):
    submit, seen = storefront
    first = submit("Ищу сканер Атол")
    assert first["status"] == "clarify"
    submit("Ищу сканер Атол", "Штрихкоды", previous=first["search_id"])
    assert seen[-1][1]["vendor"] == "атол"
    submit("Ищу сканер", "Штрихкоды, кроме Атол", {"vendor": ["Атол", "Zebra"]})
    assert seen[-1][1]["vendor"] == ["zebra"]


def test_selected_branch_consumes_the_same_question_as_a_typed_answer(storefront):
    submit, _ = storefront
    query = "Нужен сетевой адаптер"
    assert submit(query)["guidance"]["question"]
    completed = submit(query, selected=True)
    assert completed["status"] == "no_match" and completed["dialog_complete"]
    assert completed["guidance"] is None and not completed["suggestions"]
    assert submit(query)["guidance"]["question"]
