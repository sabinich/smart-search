from searchapp.offer_attributes import catalog_capabilities, requested_capabilities
from searchapp.hardware_topics import hardware_request
from searchapp.offer_facts import extract_offer_facts
from searchapp.offer_retrieval import OfferRecord, OfferTaskIndex, offer_demand


def test_catalog_fields_confirm_mode_and_technology_without_confusing_a_feature_mention():
    claims = catalog_capabilities({
        "Печать": ["Черно-белая"], "Тип принтера": ["Лазерный"],
        "Особенности": ["цветной экран", "как у струйной модели"],
    })
    assert claims == {"print:mono", "print:laser"}
    assert requested_capabilities("нужна цветная печать, чтобы печатать этикетки") == {"print:color"}
    assert requested_capabilities("ищу лазерный принтер для бухгалтеров") == {"print:laser"}
    assert not requested_capabilities("нужен принтер с цветным экраном")
    assert not requested_capabilities("нужен принтер, лазерный не нужен")


def test_each_card_has_to_confirm_requested_topology_and_waveform():
    fixtures = {
        "online": {"Тип ИБП": ["С двойным преобразованием (online)"], "Форма сигнала": ["Синусоида"]},
        "line": {"Тип ИБП": ["Интерактивный (line-interactive)"], "Форма сигнала": ["Синусоида"]},
        "approximation": {"Тип ИБП": ["С двойным преобразованием (online)"],
                          "Форма сигнала": ["Ступенчатая аппроксимация синусоиды"]},
    }
    records = []
    for offer_id, attributes in fixtures.items():
        facts = extract_offer_facts("ИБП для рабочих станций", "", attributes, "")
        records.append(OfferRecord(offer_id, "82080", facts.identity, (), frozenset(), frozenset(), facts.capabilities))
    index = OfferTaskIndex(records)
    text = "Нужен ИБП с двойным преобразованием и чистой синусоидой"
    demand = offer_demand(text)
    assert demand.capabilities == {"ups:online", "ups:pure_sine"}
    assert index.rank(text, None, {"82080"}, demand) == ["online"]


def test_fiber_mode_has_distinct_values_and_nearby_role_context():
    assert catalog_capabilities({"Тип опотволокна": ["Одномодовое 9/125 μ"]}) == {"fiber:single"}
    assert catalog_capabilities({"Тип оптоволокна": ["Многомодовое 50/125 μ"]}) == {"fiber:multi"}
    assert requested_capabilities("подберите модуль для многомодового оптоволокна") == {"fiber:multi"}
    assert not requested_capabilities("есть многомодовое подключение, нужна помощь с настройкой")


def test_panel_technology_is_a_facet_of_a_monitor():
    topic = hardware_request("нужен монитор с ips матрицей")
    assert topic and topic.label == "мониторы"
    assert requested_capabilities("нужен монитор с ips матрицей") == {"display:ips"}
    assert not requested_capabilities("защита сети с IPS")
