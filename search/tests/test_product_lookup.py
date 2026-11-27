import os
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.rows import dict_row

from searchapp.database import import_catalog, migrate
from searchapp.normalize import interpret
from searchapp.product_lookup import CatalogModels, requires_exact_part_number
from searchapp.search import search
from searchapp.software_choices import software_choice


CATALOG = """<yml_catalog><shop><categories>
<category id="10">Компьютеры</category>
<category id="11" parentId="10">Ноутбуки</category>
<category id="12" parentId="10">Док-станции для ноутбуков</category>
<category id="13" parentId="10">Мониторы</category>
<category id="14" parentId="10">Картриджи</category>
<category id="15" parentId="10">Принтеры и МФУ</category>
<category id="16" parentId="10">Моноблоки</category>
</categories><offers>{offers}</offers></shop></yml_catalog>"""


@pytest.fixture
def catalog(tmp_path):
    dsn = os.getenv("GRAPH_TEST_DSN")
    if not dsn:
        pytest.skip("set GRAPH_TEST_DSN for PostgreSQL tests")
    rows = [
        ("11", "Ноутбук Nord ThinkPro 13", "Nord", "NP13-ZX", ""),
        ("11", "Ноутбук Nord ThinkPro 14", "Nord", "NP14-ZX", ""),
        ("11", "Ноутбук Nord ThinkPro 15", "Nord", "NP15-ZX", ""),
        ("11", "Ноутбук Nord ThinkPro 16", "Nord", "NP16-ZX", ""),
        ("12", "Док-станция Nord для ThinkPro", "Nord", "NDN17-ZX", ""),
        ("13", "Монитор Nord Vision", "Nord", "NV20-ZX", ""),
        ("15", "Принтер PrintCo Color", "PrintCo", "PT406-X2", ""),
        ("14", "Картридж PrintCo", "PrintCo", "PC900-X2", "Подходит для PrintCo PT406-X2"),
        ("16", "Персональный компьютер Nord Station", "Nord", "NS870-ZX", ""),
        ("13", "Монитор Nord Vision 2", "Nord", "NORD-P200 GT-907B", ""),
    ]
    offers = []
    for number, (category, title, vendor, code, description) in enumerate(rows, 100001):
        offers.append(f'''<offer id="{number}" available="true"><name>{title}</name><vendor>{vendor}</vendor>
        <vendorCode>{code}</vendorCode><categoryId>{category}</categoryId><price>200</price><currencyId>RUB</currencyId>
        <url>https://store.softline.ru/test/{number}/</url><description>{description}</description>
        <param name="Тип продукта">электроника</param></offer>''')
    feed = tmp_path / "retail.xml"
    feed.write_text(CATALOG.format(offers="".join(offers)), encoding="utf-8")
    name = sql.Identifier("catalog_test_" + uuid4().hex)
    with psycopg.connect(dsn, row_factory=dict_row, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(name))
        try:
            conn.execute(sql.SQL("SET search_path TO {}, public").format(name))
            migrate(conn)
            import_catalog(conn, feed)
            yield conn
        finally:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(name))


def run(catalog, query, filters=None):
    return search(catalog, query, filters or {}, 8, "lexical", None, SimpleNamespace(query_budget_ms=650))


def test_exact_model_in_purchase_sentence_keeps_the_requested_anchor(catalog):
    query = "В смете укажите точный экран NV20-ZX. Отдельно нужен кабель HDMI для компьютера."
    answer = run(catalog, query)
    assert [(row["offer_id"], row["category_id"]) for row in answer["primary"]] == [("100006", "13")]
    assert answer["route"] == "exact"
    assert run(catalog, query, {"max_price": 100})["primary"] == []


def test_exact_model_reference_for_add_on_cannot_show_the_host_as_primary(catalog):
    answer = run(catalog, "Нужен картридж для принтера PrintCo PT406-X2")
    assert all(card["category_id"] == "14" for card in answer["primary"])


def test_model_with_spaces_keeps_the_anchor_when_the_secondary_type_is_explicit(catalog):
    answer = run(catalog, "NORD-P200 GT-907B монитор. Нужен также провод для подключения к компьютеру.")
    assert answer["route"] == "exact"
    assert [row["offer_id"] for row in answer["primary"]] == ["100010"]


def test_named_second_item_cannot_replace_anchor_in_a_bundle(catalog):
    answer = run(catalog, "Принтер PrintCo PT406-X2 плюс подходящий картридж PC900-X2")
    assert answer["route"] == "exact"
    assert [row["offer_id"] for row in answer["primary"]] == ["100007"]


def test_exact_model_with_unrecognized_requested_variant_cannot_silently_return_host(catalog):
    answer = run(catalog, "Нужен NV20-ZX в белом цвете")
    assert answer["route"] != "exact" or answer["primary"] == []


def test_family_search_does_not_treat_dock_as_the_named_laptop(catalog):
    answer = run(catalog, "Nord ThinkPro")
    assert len(answer["top_four"]) == 4
    assert {row["category_id"] for row in answer["primary"]} == {"11"}


def test_category_name_can_find_a_product_whose_title_uses_a_different_word(catalog):
    answer = run(catalog, "моноблоки", {"category_id": "16"})
    assert [row["offer_id"] for row in answer["primary"]] == ["100009"]


def test_explicit_full_license_wins_over_mentioned_excluded_renewals():
    intent = interpret("Nova Suite, полная лицензия на год. Продления и обновления не рассматриваем.")
    assert intent.filters["license_type"] == "полная версия"
    assert intent.filters["duration"] == "12 мес."
    assert interpret("Продлить лицензию Nova Suite").filters["license_type"] == "продление"


def test_comparison_requires_comparable_license_capacity_and_does_not_guess_price():
    av = software_choice("Подберите антивирус дешевле Kaspersky на 4 компьютера")
    assert av.seats == 4
    assert "ориентир" in av.question
    assert "антивирусы" in av.category_pattern
    assert software_choice("Kaspersky на 4 компьютера") is None


def test_scope_change_and_conflicting_brand_answer_keep_empty_result(catalog):
    answer = run(catalog, "аналог Windows 11 российского производства", {"kind": "hardware"})
    assert (answer["status"], answer["primary"], answer["alternatives"]) == ("clarify", [], [])
    assert answer["guidance"]["question"]


def test_incompatible_exact_sizes_on_the_same_screen_request_clarification():
    query = "Ноутбук ровно 13 и ровно 15 дюймов по диагонали"
    answer = run(None, query)
    assert (answer["status"], answer["reason"], answer["top_four"]) == ("clarify", "conflicting_constraints", [])


def test_purchase_codes_keep_digits_and_require_a_positive_identity():
    models = CatalogModels([
        {"vendor_code":"KV550-A03", "vendor":"Норд", "title":"Принтер Норд KV550-A03"},
        {"vendor_code":"NS-FT680-15", "vendor":"Wayscan", "title":"Сканер WayScan FT680"},
        {"vendor_code":"DK501", "vendor":"WayScan", "title":"Док-станция для сканера DK501"},
        {"vendor_code":"WV12/X", "vendor":"Horizon", "title":"Монитор Horizon WV12/X"},
    ])
    for query, code in (
        ("kv550a03 норд, позиция из ведомости", "kv550-a03"),
        ("ns ft680 15, подскажите цену", "ns-ft680-15"),
        ("нужен норд кv550-a03, срок поставки какой?", "kv550-a03"),
        ("WV12/X можно заказать на нашу организацию?", "wv12/x"),
    ):
        assert models.find(query).code == code
    for query in ("не KV550A03", "нужна док-станция для WayScan DK501", "NS-FT680-16",
                  "Модуль, который совместим с NS FT680 15", "KV550A03 или NSFT68015"):
        assert models.find(query) is None


def test_model_alias_is_backed_by_the_offers_and_the_chosen_color():
    models = CatalogModels([
        {"vendor_code":"101111", "vendor":"XP", "title":"Мышь XP Ergo Master 7S 101111, цвет белый"},
        {"vendor_code":"101112", "vendor":"XP", "title":"Мышь XP Ergo Master 7S 101112, цвет черный"},
        {"vendor_code":"Avalon Sable", "vendor":"Avalon", "title":"Сканер Avalon Sable"},
    ])
    assert models.find("Есть чёрная XP Ergo Master 7S?").code == "101112"
    assert models.find("XP Ergo Master 7S в белом цвете").code == "101111"
    assert models.find("Какая цена у Avalon Sble?").code == "avalon sable"
    assert models.find("XP Ergo Master 7S, синяя") is None
    assert models.find("Какая цена у Avalon Sble или другого?") is None


def test_catalog_codes_work_for_software_skus_and_owned_hardware_names():
    models = CatalogModels([
        {"vendor_code":"XRA-BMG002-16", "vendor":"Nova Systems", "title":"Монитор Nova Systems N4425PW"},
        {"vendor_code":"VT55X-1050", "vendor":"Nova Systems", "title":"Фотобарабан Nova Systems VT55X-1050"},
    ], software=[{"vendor_code":"VFX-ESD-LIC-1Y"}, {"vendor_code":"511872255"}])
    assert models.find("Ищем VFX-ESD-LIC-1Y на рабочую станцию").kind == "software"
    assert models.find("Для счета нужна позиция 511872255, программа").code == "511872255"
    assert models.find("Цена до 511872255 рублей") is None
    assert models.find("Нова N4425PW монитор").code == "xra-bmg002-16"
    drum = models.find("Тонер-картридж по артикулу VT55X-1050, барабан не подойдёт")
    assert drum.code == "vt55x-1050" and "картридж" in drum.title_pattern
    assert requires_exact_part_number("Именно XRA-BMG002-18 нужен, это точный артикул")
    assert not requires_exact_part_number("Нужна док-станция для монитора с артикулом XRA-BMG002-16")
