from searchapp.hardware_topics import hardware_subject
from searchapp.offer_retrieval import OfferDemand, OfferRecord, OfferTaskIndex, offer_demand


def record(offer_id, *, title="вставной модуль", ports=(), compatible=(), purposes=()):
    return OfferRecord(offer_id, "86456", title, purposes, frozenset(ports), frozenset(compatible), ())


def test_technical_connector_is_not_an_unfamiliar_model():
    assert hardware_subject("Хотим соединить кабель витой пары через RJ45 с оптоволокном")


def test_rank_never_uses_a_similar_offer_to_fill_missing_interface_and_compatibility():
    index = OfferTaskIndex([
        record("ports-only", ports=("sfp+", "rj45")),
        record("wrong-interface", ports=("sfp",), compatible=("crs326-24g-2s+rm",)),
        record("ready", ports=("sfp+",), compatible=("crs326-24g-2s+rm",)),
    ])
    required = OfferDemand(interfaces=frozenset({"sfp+"}), compatibility=frozenset({"crs326-24g-2s+rm"}))
    ranks = index.rank("вставной модуль", None, {"86456"}, required, limit=4)
    assert ranks == ["ready"]


def test_rank_compares_catalog_purpose_when_titles_do_not_distinguish():
    index = OfferTaskIndex([
        record("monitoring", title="блок", purposes=("контроль напряжения",)),
        record("conversion", title="блок", purposes=("преобразование сигнала между медью и оптоволокном",)),
    ])
    ranks = index.rank("преобразовать сигнал с меди в оптоволокно", None, {"86456"}, OfferDemand(), limit=2)
    assert ranks[0] == "conversion"


def test_explicit_product_model_in_a_compatibility_clause_is_a_target():
    request = offer_demand("Ищу модуль для коммутатора, нужна совместимость с CRS326-24G-2S+RM.")
    assert request.compatibility == frozenset({"crs326-24g-2s+rm"})
    assert request.role == "optical_module"


def test_separate_box_to_bridge_copper_and_fiber_is_not_the_pluggable_module():
    request = offer_demand("Надо перевести медный кабель на волокно отдельной коробкой, вход RJ45 и выход SFP.")
    assert request.role == "media_converter"
    assert request.interfaces == frozenset({"rj45", "sfp"})


def test_flat_or_wrong_direction_interface_does_not_verify_an_input():
    request = offer_demand("Хочу вести HDMI на вход, нужен вход HDMI для записи")
    assert request.inputs == frozenset({"hdmi"})
    index = OfferTaskIndex([
        OfferRecord("flat", "86456", "модуль", (), frozenset({"hdmi"}), frozenset(), ()),
        OfferRecord("out", "86456", "модуль", (), frozenset({"hdmi"}), frozenset(), (),
                    outputs=frozenset({"hdmi"})),
        OfferRecord("in", "86456", "модуль", (), frozenset({"hdmi"}), frozenset(), (),
                    inputs=frozenset({"hdmi"})),
    ])
    assert index.rank("модуль", None, {"86456"}, request, limit=4) == ["in"]


def test_ups_connectors_keep_their_direction_from_request_to_catalog_offer():
    from searchapp.offer_facts import extract_offer_facts

    required = offer_demand("Нужен ИБП, на входе IEC 60320 C20 и C19 на выходе")
    assert required.inputs == frozenset({"iec-c20"})
    assert required.outputs == frozenset({"iec-c19"})
    assert required.interfaces == frozenset({"iec-c20", "iec-c19"})
    typed = extract_offer_facts("ИБП Back Pro", "Back", {
        "Вход питания": ["IEC 60320 C20"], "Выходной разъем": ["IEC 60320 C13", "IEC 60320 C19"],
    }, "")
    flat = extract_offer_facts("ИБП Back Pro C20", "Back", {"Интерфейс": ["IEC C19", "IEC C20"]}, "")
    assert typed.input_interfaces == frozenset({"iec-c20"})
    assert typed.output_interfaces == frozenset({"iec-c13", "iec-c19"})
    index = OfferTaskIndex([
        OfferRecord("typed", "ups", typed.identity, (), typed.interfaces, frozenset(), (),
                    inputs=typed.input_interfaces, outputs=typed.output_interfaces),
        OfferRecord("flat", "ups", flat.identity, (), flat.interfaces, frozenset(), ()),
    ])
    assert index.rank("ИБП", None, {"ups"}, required) == ["typed"]


def test_excluded_port_can_never_turn_into_a_required_port():
    request = offer_demand("Нужна док-станция с DisplayPort, без HDMI")
    assert request.interfaces == frozenset({"displayport"})
    assert request.absent == frozenset({"hdmi"})


def test_separately_required_and_excluded_port_is_a_conflict():
    request = offer_demand("Нужна док-станция с HDMI", rejected="не нужен HDMI")
    assert request.conflicting


def test_a_port_that_cannot_be_omitted_remains_required():
    request = offer_demand("Нужна док-станция, без HDMI не обойтись")
    assert request.interfaces == frozenset({"hdmi"})
    assert not request.absent


def test_only_change_variants_when_their_interface_evidence_was_checked():
    from searchapp.search import _attach_family_counts

    class UnexpectedQuery:
        def execute(self, *_args):
            raise AssertionError("Unverified family lookup")

    cards = [{"offer_id": "1", "family_id": "9", "doc_key": "family:9"}]
    _attach_family_counts(UnexpectedQuery(), cards, {}, offer_demand("Нужна док-станция с HDMI"))
    assert "family" not in cards[0]
