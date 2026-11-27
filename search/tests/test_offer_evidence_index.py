from searchapp.inventory_selection import InventorySelection
from searchapp.offer_evidence_index import EvidenceIndex


def make_index(*specs, category="Wi-Fi роутеры"):
    rows = [
        dict(
            offer_id=str(i),
            title="Wi-Fi роутер Example R" + str(i),
            vendor="Example",
            category_id="leaf",
            category_name=category,
            attributes=attrs,
            description=description,
        )
        for i, (description, attrs) in enumerate(specs)
    ]
    selector = InventorySelection(rows)
    return EvidenceIndex(rows, selector), selector


def test_wan_speed_cannot_be_borrowed_from_lan_or_wireless():
    index, selector = make_index(
        ("WAN 1 × 2.5G Ethernet, LAN 1 × Gigabit Ethernet", {}),
        ("LAN 1 × 2.5G Ethernet, WAN 1 × Gigabit Ethernet", {}),
        ("Wi-Fi до 2.5 Гбит/с", {}),
    )
    q = "Есть у Example роутер с WAN на 2,5 гигабита?"
    assert index.retrieve(q, selector.plan(q)) == ("example", ["0"])


def test_model_and_unsupported_option_do_not_relax_to_popular_brand():
    index, selector = make_index(("WAN 1 × 2.5G Ethernet", {"Особенности": ["PoE"]}))
    for q in ("Есть роутер Example XYZ999 с PoE?", "Роутер Example PoE с IP69K"):
        assert index.retrieve(q, selector.plan(q)) == ("example", [])


def test_optional_battery_does_not_prove_included_battery():
    index, selector = make_index(
        ("Детектор • Аккумулятор приобретается отдельно", {}),
        ("Детектор • Аккумулятор входит в комплект", {}),
        category="Детекторы банкнот",
    )
    q = "Подбираем детектор банкнот Example с аккумулятором в комплекте"
    assert index.retrieve(q, selector.plan(q)) == ("example", ["1"])


def test_indexed_nominal_is_authoritative_for_storage_size():
    rows = [
        dict(offer_id="part", title="SSD Example A", vendor="Example", category_id="d",
             category_name="Внешние SSD", attributes={"Ёмкость диска": ["32 ГБ"]},
             description="Совместим с накопителями до 128 GB",
             quality_status="declared", quality_details={"capacity_status": "matched", "nominal_capacity_gb": "32"}),
        dict(offer_id="unknown", title="SSD Example B", vendor="Example", category_id="d",
             category_name="Внешние SSD", attributes={}, description="До 64 GB",
             quality_status="conflicting", quality_details={"capacity_status": "conflicting"}),
    ]
    index = EvidenceIndex(rows, InventorySelection(rows))
    assert {r.id: r.amounts["gb"] for r in index.by_vendor["example"]} == {"part": {32}, "unknown": set()}
