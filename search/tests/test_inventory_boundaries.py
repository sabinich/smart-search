from searchapp.inventory_selection import InventorySelection


def test_range_and_negative_need_measured_screen_size():
    rows = [
        dict(
            offer_id=str(n),
            title=f"Монитор тест {n}",
            vendor="Example",
            category_id="monitor",
            category_name="Мониторы",
            attributes={"Диагональ": [str(n)]} if n else {},
        )
        for n in (0, 21, 24, 27, 32)
    ]
    index = InventorySelection(rows)
    assert set(index.rank(index.plan("мониторы Example от 24 до 27 дюймов"))) == {"24", "27"}
    assert set(index.rank(index.plan("мониторы Example не 27 дюймов"))) == {"21", "24", "32"}


def test_capacity_belongs_to_its_component():
    rows = [
        dict(
            offer_id=oid,
            title=f"Ноутбук Example Test {oid}",
            vendor="Example",
            category_id="laptop",
            category_name="Ноутбуки",
            attributes={"Объем установленной ОЗУ": [ram], "Объем установленного SSD": [ssd]},
        )
        for oid, ram, ssd in (("a", "16 ГБ", "256 ГБ"), ("b", "32 ГБ", "512 ГБ"), ("c", "16 ГБ", "512 ГБ"))
    ]
    index = InventorySelection(rows)
    assert index.rank(index.plan("ноутбук Example 16 ГБ ОЗУ и SSD на 512 ГБ")) == ["c"]


def test_distinct_notebook_chassis_survive_processor_variants():
    rows = [
        dict(
            offer_id=str(i),
            title=f"Ноутбук Example {model} Intel Core {cpu}",
            vendor="Example",
            category_id="laptop",
            category_name="Ноутбуки",
            attributes={},
        )
        for i, (model, cpu) in enumerate((("Vector 15", "i5"), ("Vector 15", "i7"), ("Vector 16", "i5")))
    ]
    index = InventorySelection(rows)
    assert index.model_families["0"] == index.model_families["1"]
    assert index.model_families["2"] != index.model_families["0"]
