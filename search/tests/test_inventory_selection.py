from searchapp.inventory_selection import InventorySelection


def row(oid, brand, screen, ports):
    return dict(
        offer_id=oid,
        category_id="leaf",
        category_name="Мониторы",
        vendor=brand,
        title=f"Монитор {brand} Model-{oid}",
        attributes={"Диагональ": [screen], "Интерфейсы": ports},
    )


def test_thresholds_intersect_with_supplier_before_ranking():
    index = InventorySelection(
        [
            row("a", "BenQ", "27", ["HDMI", "DisplayPort"]),
            row("b", "BenQ", "24", ["HDMI"]),
            row("c", "Acer", "30", ["DisplayPort"]),
        ]
    )
    plan = index.plan("покажите мониторы BenQ от 26 дюймов с DisplayPort")
    assert index.rank(plan) == ["a"]
    assert index.rank(index.plan("мониторы BenQ от 34 дюймов с DisplayPort")) == []


def test_output_socket_requires_output_evidence():
    def ups(oid, input_, output):
        return dict(
            offer_id=oid,
            category_id="power",
            category_name="ИБП (Источники бесперебойного питания)",
            vendor="Powercom",
            title="ИБП Powercom " + oid,
            attributes={
                "Вход питания": [input_],
                "Выходной разъем": [output],
                "Эффективная мощность": ["650"],
            },
        )

    index = InventorySelection([ups("a", "Shuko", "IEC C13"), ups("b", "IEC C14", "розетка CEE 7/4 Shuko")])
    assert index.rank(index.plan("ИБП Powercom от 640 Вт, выход Schuko")) == ["b"]


def test_model_code_cannot_be_relaxed_into_generic_brand():
    index = InventorySelection([row("a", "BenQ", "27", ["HDMI"])])
    assert index.rank(index.plan("Монитор BenQ MY999 HDMI")) == []
