from types import SimpleNamespace

import pytest

from searchapp import api, suggestions
from searchapp.normalize import interpret
from searchapp.task_catalog import TaskProfile


@pytest.fixture
def catalog():
    def row(cid, category, title, vendor, heading="", types=()):
        return dict(category_id=cid, name=category, kind="hardware", title=title, vendor=vendor,
                    heading=heading, types=list(types))
    rows = [
        row("rad", "Измерительные приборы", "Термометр Acme", "Acme", "Термометр"),
        row("rad", "Измерительные приборы", "Гигрометр Acme", "Acme", "Гигрометр"),
        row("bell", "Звонки", "Сигнализатор Acme Home", "Acme", "Дверной звонок"),
        row("foam", "Резаки", "Резак PaperCo", "PaperCo"),
    ]
    profile = TaskProfile("rad", "Термометры", "^термометр", ("Измеряют температуру воздуха",),
                          ("Сколько градусов в комнате?",))
    return suggestions.BrowseCatalog(rows, [profile])


def test_device_type_in_real_catalog_resolves_without_using_storefront_scene(catalog):
    match = catalog.rank("гигрометр", vendor="acme")[0]
    assert match.topic.category_id == "rad" and match.topic.title_pattern
    assert not catalog.rank("гигрометр", vendor="paperco")


def test_actual_description_heading_is_an_alternate_name_for_the_catalog_class(catalog):
    match = catalog.rank("Покажите дверные звонки")[0]
    assert match.topic.category_id == "bell"


def test_subtype_purpose_can_suggest_a_class_in_another_catalog(catalog):
    match = catalog.rank("Измерять температуру воздуха")[0]
    assert match.topic.label == "Термометры"


def test_broad_brand_request_then_a_new_product_class_keeps_the_budget(catalog):
    class Connection:
        def execute(self, sql, params):
            return SimpleNamespace(fetchall=lambda: [{"name": "acme"}] if "acme" in params[0] else [])

    original = "Подбираю подарок. Предпочитает Acme, бюджет до 5000 рублей"
    state = SimpleNamespace(browse_catalog=catalog, semantic=None)
    def turn(answer=None):
        return api.catalog_turn(Connection(), original, answer, {"available": True}, interpret(original), state)
    assert turn().prompt["status"] == "clarify"
    chosen = turn("Звонок уже есть. Нужен гигрометр до 3500 рублей.")
    assert chosen.topic.category_id == "rad" and chosen.topic.title_pattern
    assert chosen.scope == {"available": True, "max_price": 3500, "vendor": "acme", "category_id": "rad"}


def test_a_named_model_and_compatibility_target_are_not_browsed_as_a_whole_class(catalog):
    topic = catalog.rank("Термометр")[0].topic
    assert not catalog.simple_request("термометр Aurora", topic)
    assert not catalog.simple_request("термометр для системы SmartHome", topic)


def test_browse_spreads_explicit_color_variants_across_visible_models():
    rows = [dict(offer_id=str(i), kind="hardware", vendor="Acme", category_id="lamp", title_norm=title)
            for i, title in enumerate(("лампа arc mini, цвет белый", "лампа arc mini, цвет синий",
                                       "лампа arc mini pro, цвет белый", "лампа nova"))]
    assert [r["offer_id"] for r in suggestions.diverse_browse_rows(rows)] == ["0", "2", "3", "1"]


def test_only_a_unique_misspelled_class_word_in_an_answer_gets_recovered(catalog):
    matches = catalog.rank("Нужен гигромтер", answer=True)
    assert matches and matches[0].topic.label.lower() == "гигрометр"
    assert not catalog.rank("Acm3-440", answer=True)


def test_request_for_advice_is_separate_from_product_details():
    from searchapp.guidance import shopping_frame
    assert shopping_frame(interpret("В закупке записана только марка. Что стоит уточнить?"))
    assert shopping_frame(interpret("Хотим купить запчасть. Уточните, что именно выбрать?"))
    assert not shopping_frame(interpret("Подберите термометр Acme T-419 для помещения"))


def test_catalog_vendor_alias_has_to_be_a_whole_unambiguous_leading_word():
    def row(name):
        return dict(category_id="mixed", name="Приборы", kind="hardware", title="Прибор " + name,
                    vendor=name, heading="", types=[])
    index = suggestions.BrowseCatalog([row("Ampere Labs"), row("June Tools"), row("June Lighting")], [])
    assert index.brand("У нас техника Ampere") == "ampere labs"
    assert not index.brand("Крепление для AmperePlus")
    assert not index.brand("В заявке только June")
    assert index.brand("Ищем June Lighting") == "june lighting"


def test_visible_four_and_expansion_keep_distinct_models_before_colors(monkeypatch, catalog):
    titles = ["лампа arc, цвет белый", "лампа arc, цвет синий", "лампа arc pro",
              "лампа luna", "лампа nova"]
    rows = [dict(offer_id=str(i), doc_key=f"offer:{i}", kind="hardware", vendor="Acme", category_id="lamp",
                 url=str(i), title=t, title_norm=t) for i, t in enumerate(titles)]
    monkeypatch.setattr(api, "search_parameters", lambda *a, **kw: {})
    monkeypatch.setattr(api, "_topic_offers", lambda *a, **kw: (rows, {}))
    monkeypatch.setattr(api, "add_supplements", lambda *a: None)
    turn = api.SearchTurn("лампы", {}, topic=catalog.rank("Термометр")[0].topic)
    settings = SimpleNamespace(query_budget_ms=400)
    first = api.browse_result(None, turn, 4, settings)
    expanded = api.browse_result(None, turn, 8, settings)
    assert [p["offer_id"] for p in first["top_four"]] == ["0", "2", "3", "4"]
    assert first["next_limit"] and expanded["top_four"] == first["top_four"]
    assert [p["offer_id"] for p in expanded["primary"]] == ["0", "2", "3", "4", "1"]


def test_capacity_and_catalog_color_code_variants_leave_room_for_other_models():
    titles = ["device acme nx100 64gb", "device acme nx100 128gb", "supply acme tk-7551c",
              "supply acme tk-7551m", "supply acme tk-7551y", "device acme nx100 pro 64gb", "device acme nx120"]
    rows = [dict(offer_id=i, kind="hardware", vendor="Acme", category_id="c", title_norm=name) for i,name in enumerate(titles)]
    assert [r["offer_id"] for r in suggestions.diverse_browse_rows(rows)][:4] == [0, 2, 5, 6]


def test_an_isolated_letter_suffix_alone_does_not_merge_models():
    titles = ["device acme rx-503c", "device acme rx-503m", "device acme rx-504"]
    rows = [dict(kind="hardware", vendor="Acme", category_id="c", title_norm=name) for name in titles]
    assert suggestions.diverse_browse_rows(rows) == rows


def test_a_vendor_fragment_is_not_spell_corrected_into_a_device(catalog):
    assert not catalog.rank("от гигромтер", answer=True)


def test_equally_close_catalog_spellings_require_more_detail():
    rows = [dict(category_id=d, name=n, title=n, kind="hardware", vendor="Acme", heading="", types=[])
            for d, n in [("a", "Гигрометр"), ("b", "Гидрометр")]]
    assert not suggestions.BrowseCatalog(rows, []).rank("Гиррометр", answer=True)


def test_a_host_class_does_not_remove_a_specific_host_model_or_an_exclusion():
    from searchapp.guidance import has_unstructured_conditions
    assert not has_unstructured_conditions("тонер-картридж для лазерных принтеров", "Тонер-картридж")
    assert has_unstructured_conditions("тонер-картридж для лазерного принтера ZX-410", "Тонер-картридж")
    assert has_unstructured_conditions("тонер-картридж без чипа для лазерных принтеров", "Тонер-картридж")
    assert has_unstructured_conditions("чернила для лазерных принтеров", "Чернила")
