from searchapp.property_graph import PropertyGraph
from searchapp.offer_retrieval import OfferRecord, OfferTaskIndex


def device(oid, *, material, length, unit, color, brand="Contoso"):
    return {
        "offer_id": oid,
        "vendor": brand,
        "category_id": "probes",
        "category_name": "Щупы",
        "attributes": {"Материал": [material], "Длина": [length], "Цвет": [color]},
        "attribute_units": {"Длина": [unit]},
    }


def graph():
    return PropertyGraph(
        [
            device("a", material="медь", length="30", unit="см", color="красный"),
            device("b", material="сталь", length="80", unit="см", color="черный"),
            device("c", material="медь", length="1", unit="м", color="черный"),
            device("d", material="медь", length="80", unit=None, color="черный"),
            device(
                "e",
                material="медь",
                length="90",
                unit="см",
                color="черный",
                brand="Northwind",
            ),
        ],
        "snapshot-1",
    )


def test_intersection_is_on_the_same_offer_and_unit():
    index = graph()
    match = index.match("Ищу щупы Contoso, материал медь и длина от 70 см")
    assert match.ids == ("c",)
    assert match.labels == ("Материал", "Длина")
    assert index.match("Щупы Contoso, длина до 45 см, цвет черный").ids == ()
    assert index.match("Щупы Contoso. Цвет: красный; материал: медь").ids == ("a",)


def test_other_conditions_and_disjunction_are_preserved():
    index = graph()
    for query in (
        "щупы Contoso, длина от 70 см или цвет красный",
        "щупы Contoso, не материал медь и цвет черный",
        "щупы Contoso, материал медь и цвет черный для iPhone 16",
        "щупы Contoso Northwind, материал медь и цвет черный",
        "щупы Contoso длина до -3 см и цвет черный",
        "щупы Contoso, цвет черный",
    ):
        assert index.match(query) is None


def test_recovers_scoped_field_and_value_with_units_and_compound_constraints_intact():
    index = graph()
    matched = index.match("Нужны шупы Contoso. Условия: Матреиал медь и Цвет чёрынй и Длина 100 см")
    assert matched.ids == ("c",)
    assert matched.labels == ("Материал", "Цвет", "Длина")
    assert index.match("Щупы Contoso, материал медь и длина 900 см").ids == ()
    assert index.match("Щупы Contoso, материал медь и длина 100").ids == ()
    for query in ("Щупы Contoso материал неизвестный и цвет черный",
                  "Щупы Contoso не матреиал медь и цвет чёрынй"):
        assert index.match(query) is None


def test_protocol_is_a_literal_constraint_not_a_spelling_hint():
    gateway = device("secure", material="сталь", length="80", unit="см", color="белый")
    gateway.update(category_name="Шлюзы", attributes={"Протокол": ["HTTPS"], "Цвет": ["Белый"]})
    index = PropertyGraph([gateway], "snapshot-1")
    assert index.match("Шлюзы Contoso, протокол HTTPS и цвет белый").ids == ("secure",)
    assert index.match("Шлюзы Contoso, протокол HTTP и цвет белый").ids == ()


def test_planner_intersects_observations_and_cannot_import_a_fact_from_another_offer(
    monkeypatch,
):
    from time import monotonic
    from searchapp.property_planner import PropertyPlanner

    index = graph()
    planner = PropertyPlanner("http://127.0.0.1:18197")

    def choose(instruction, data, schema, deadline):
        if "categories" in data:
            return {
                "category": "probes",
                "conditions": ["длина от 70 см", "черный цвет"],
            }
        if "fields" in data:
            labels = {v[0]: i for i, v in data["fields"].items()}
            return {"c0": [labels["Длина"]], "c1": [labels["Цвет"]]}
        # Deliberately mark the short probe and the unitless value as long. The numeric validator rejects both.
        return {
            "c0": [i for i, _, _ in data["observations"]["c0"]],
            "c1": [i for i, _, v in data["observations"]["c1"] if v == "черный"],
        }

    monkeypatch.setattr(planner, "_ask", choose)
    plan = planner._plan(
        index,
        "Ищу щупы Contoso длиной от 70 см с черной ручкой",
        "contoso",
        monotonic() + 2,
    )
    assert set(plan.ids) == {"b", "c"}
    assert plan.evidence["b"] == (("Длина", "80 см"), ("Цвет", "черный"))


def test_invalid_cross_condition_fact_reference_falls_back(monkeypatch):
    from searchapp.property_planner import PropertyPlanner

    planner = PropertyPlanner("http://127.0.0.1:18197")
    answers = iter(
        [
            {"category": "probes", "conditions": ["материал", "цвет"]},
            {"c0": [0], "c1": [1]},
            {"c0": [999999], "c1": [1]},
        ]
    )
    monkeypatch.setattr(planner, "_ask", lambda *args: next(answers))
    assert planner.match(graph(), "Мне нужны щупы Contoso с подтверждённым материалом и цветом") is None


def test_model_must_preserve_direction_and_multiplicity_of_bounds(monkeypatch):
    from time import monotonic
    from searchapp.property_planner import PropertyPlanner

    planner = PropertyPlanner("http://127.0.0.1:18197")
    calls = []

    def propose(instruction, data, schema, deadline):
        calls.append(data)
        return {"category": "probes", "conditions": ["длина 80 см", "черный цвет"]}

    monkeypatch.setattr(planner, "_ask", propose)
    for query in (
        "Щупы Contoso длиной до 80 см, цвет черный",
        "Щупы Contoso длиной 80 см и шириной 80 см",
    ):
        assert planner._plan(graph(), query, "contoso", monotonic() + 2) is None
    assert len(calls) == 2


def test_implicit_directional_bounds_and_unknown_negation():
    from searchapp.property_graph_units import measurements
    from searchapp.property_planner import _unsupported_operator

    parsed = list(measurements("считывает хотя бы с 30 сантиметров"))
    assert [(dim, num, op) for _, dim, num, op in parsed] == [("length", 300, "min")]
    assert _unsupported_operator("черный щуп без экрана")
    assert not _unsupported_operator("черный щуп не больше 40 см")
    assert graph().match("щупы Contoso длина > 80 см и цвет черный") is None


def test_reviewed_alias_is_scoped_to_the_observed_attribute():
    docs = [device(oid, material="медь", length="1", unit="м", color="черный") for oid in ("a", "b", "c")]
    docs[0]["attributes"].update({"Поддерживаемые штрих-коды": ["QR-код"], "Плата": ["mATX"]})
    docs[1]["attributes"].update({"Поддерживаемые штрих-коды": ["QR-код"], "Плата": ["ATX"]})
    docs[2]["attributes"].update({"Описание упаковки": ["QR-код"], "Плата": ["mATX"]})
    index = PropertyGraph(docs, "r1")
    assert index.match("Нужны щупы Contoso с QR и под microATX").ids == ("a",)
    assert index.match("Нужны щупы Contoso с QR и под microATX без подсветки") is None


def test_distinct_lengths_must_be_grounded_in_distinct_fields(monkeypatch):
    from time import monotonic
    from searchapp.property_planner import PropertyPlanner

    docs = [device("a", material="медь", length="30", unit="см", color="черный")]
    docs[0]["attributes"]["Ширина"] = ["20"]
    docs[0]["attribute_units"]["Ширина"] = ["см"]
    index = PropertyGraph(docs, "r1")
    planner = PropertyPlanner("http://127.0.0.1:18197")
    fields = ["Длина", "Длина"]

    def choose(instruction, data, schema, deadline):
        if "categories" in data:
            return {"category": "probes", "conditions": ["длина от 25 см", "ширина от 15 см"]}
        if "fields" in data:
            ids = {v[0]: i for i, v in data["fields"].items()}
            return {f"c{i}": [ids[field]] for i, field in enumerate(fields)}
        return {slot: [options[0][0]] for slot, options in data["observations"].items()}

    monkeypatch.setattr(planner, "_ask", choose)
    query = "Щупы Contoso, длина от 25 см, ширина от 15 см"
    assert planner._plan(index, query, "contoso", monotonic() + 2) is None
    fields[1] = "Ширина"
    assert planner._plan(index, query, "contoso", monotonic() + 2).ids == ("a",)


def test_category_word_inside_an_attribute_belongs_to_the_purchased_item():
    docs = [
        device("lead", material="медь", length="30", unit="см", color="черный"),
        device("screen", material="медь", length="30", unit="см", color="черный"),
    ]
    docs[0]["attributes"]["Тип монитора"] = ["LCD"]
    docs[1].update(category_id="monitors", category_name="Мониторы")
    index = PropertyGraph(docs, "r1")
    found = index.match("Щупы Contoso, тип монитора LCD и материал медь")
    assert found.named_fields and found.ids == ("lead",)
    assert index.match("Щупы Contoso или мониторы, материал медь и цвет черный") is None


def test_bound_accessory_field_preserves_host_filters_without_adding_screen_specs(monkeypatch):
    from searchapp.api import SearchTurn, browse_result
    from searchapp.property_graph import PropertyMatch

    captured = []
    monkeypatch.setattr(PropertyMatch, "rows", lambda _, conn, params: captured.append(params) or [])
    result = PropertyMatch("mounts", "contoso", ("a",), ("Размер", "Цвет"), "snapshot", named_fields=True)
    turn = SearchTurn(
        "Крепления Contoso размер 27 дюймов и цвет черный",
        {"kind": "hardware", "vendor": "contoso", "max_price": 7000, "available": True},
        topic=result,
    )
    assert browse_result(None, turn, 4, None)["primary"] == []
    assert len(captured) == 1
    assert captured[0]["hardware_specs"] == []
    assert captured[0]["vendor"] == ["contoso"]
    assert captured[0]["max_price"] == 7000 and captured[0]["available"] is True


def test_named_fields_can_search_across_vendors_and_tolerate_purchase_context():
    index = graph()
    match = index.match("Подберите щупы для закупки. Материал медь и длина от 70 см. Что есть в наличии?")
    assert match.named_fields
    assert match.ids == ("c", "e")
    assert index.match("Подберите щупы. Материал медь и длина от 70 см для iPhone 16") is None
    assert index.match("Подберите щупы. Материал медь и длина от 70 см без покрытия") is None


def test_standalone_category_plan_has_no_authority_over_hard_requirements(monkeypatch):
    from searchapp.property_planner import PropertyPlanner

    planner = PropertyPlanner("http://127.0.0.1:18197")
    index = graph()
    calls = []

    def choose(instruction, data, schema, deadline):
        calls.append(data)
        return {"category": "probes", "conditions": []}

    monkeypatch.setattr(planner, "_ask", choose)
    found = planner.match(index, "Для проверки цепи нужно приложить контакты к двум выводам")
    assert found.ids == ("a", "b", "c", "d", "e")
    assert found.label == "Раздел каталога: Щупы"
    for query in ("Нужно приложить контакты к двум выводам длиной от 30 см",
                  "Нужно приложить контакты к двум выводам без отдельного экрана"):
        assert planner.match(index, query) is None
    assert len(calls) == 2


def test_category_name_inside_field_is_not_a_second_purchase_without_vendor():
    lead = device("lead", material="медь", length="30", unit="см", color="черный")
    lead["attributes"]["Тип монитора"] = ["LCD"]
    screen = device("screen", material="медь", length="30", unit="см", color="черный")
    screen.update(category_id="monitors", category_name="Мониторы")
    index = PropertyGraph([lead, screen], "r1")
    match = index.match("Щупы, если нужны тип монитора LCD и материал медь")
    assert match is not None and match.ids == ("lead",)
    assert index.match("Щупы и мониторы, тип монитора LCD и материал медь") is None


def test_explicit_property_list_keeps_brands_and_field_words_inside_values():
    rows = [device(oid, material="медь", length="1", unit="м", color="черный") for oid in ("a", "b")]
    rows[0].update(category_id="rack", category_name="Rack-серверы", attributes={
        "Контроллер дисков": ["LSI MegaRAID 9361-24i"],
        "Интерфейсы": ["Тревожный интерфейс"],
        "Крепление": ["Без крепления"],
    })
    rows[1].update(category_id="controllers", category_name="Контроллеры", vendor="LSI", attributes={})
    index = PropertyGraph(rows, "snapshot-1")
    match = index.match("Нжуны Rack-серверы. Требованя: Контроллер дисков LSI MegaRAID 9361-24i и "
                        "Интерфейсы тревожный интерфейс и Крепление без крепления")
    assert match.ids == ("a",)
    assert match.vendor is None
    absent = index.match("Нужны Rack-серверы. Параметры: Контроллер дисков LSI MegaRAID 9361-16i и "
                         "Интерфейсы тревожный интерфейс")
    assert absent.ids == ()


def test_explicit_unit_is_not_inferred_from_a_bare_number():
    index = graph()
    assert index.match("Щупы. Параметры: длина 100 см; цвет черный").ids == ("c",)
    assert index.match("Щупы. Параметры: длина 80 см; цвет черный").ids == ("b",)


def test_narrative_conditions_and_ports_use_evidence_from_one_offer():
    rows = [
        {"offer_id": oid, "vendor": "Nord", "category_id": "monitors", "category_name": "Мониторы",
         "title": "Монитор Nord " + oid, "attributes": {"Диагональ": [size], "Тип матрицы": ["TFT VA"]}}
        for oid, size in (("a", "27"), ("b", "27"), ("c", "32"))
    ]
    graph = PropertyGraph(rows, "snapshot")
    selection = OfferTaskIndex([
        OfferRecord(oid, "monitors", "Монитор Nord " + oid, (), frozenset(ports), frozenset(), ())
        for oid, ports in (("a", ("hdmi",)), ("b", ("displayport",)), ("c", ("hdmi",)))
    ])
    result = graph.narrative("Нужен монитор 27 дюймов VA с HDMI.")
    assert result.ids == ("a", "b")
    assert selection.confirm(result.ids, result.remaining_query) == ("a",)
