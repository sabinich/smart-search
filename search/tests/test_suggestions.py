import os
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.rows import dict_row

from searchapp.api import SearchFilters, normalized_filters
from searchapp.database import import_catalog, migrate
from searchapp.normalize import interpret
from searchapp.search import effective_filters, search_parameters
from searchapp.suggestions import complete


@pytest.fixture(scope="module")
def catalog(tmp_path_factory):
    dsn = os.getenv("GRAPH_TEST_DSN")
    if not dsn:
        pytest.skip("set GRAPH_TEST_DSN for PostgreSQL tests")

    def offer(offer_id, title, vendor="Fixture", *, family=None, available=True, platform="linux", category="tools"):
        group = f'group_id="{family}"' if family else ""
        return f'''<offer id="{offer_id}" available="{str(available).lower()}" {group}>
        <name>{title}</name><vendor>{vendor}</vendor><categoryId>{category}</categoryId>
        <url>https://store.softline.ru/test/{offer_id}/</url><price>1200</price><currencyId>RUB</currencyId>
        <param name="Тип продукта">софт</param><param name="Совместимая архитектура/платформа">{platform}</param></offer>'''

    offers = [offer(f"common-{i}", f"Sift Alpha {i:03}", category="common") for i in range(85)] + [
        offer("scope", "Sift Scope Core Professional", "Scoped Vendor"),
        offer("copper", "Copper Prism", family="fixture-family"),
        offer("aurora", "Aurora Suite Professional", family="fixture-family", platform="windows"),
        offer("astra", "Astra Linux 1.8 Fixture", family="121231"),
        offer("compatible", "Other Tool for Astra Linux"),
        offer("quoted", '"Quoted Kit"'),
        offer("antivirus", "Антивирус Fixture"),
        offer("archived", "Sift Archive", available=False),
        offer("browse", "Inventory-backed category example", category="browse"),
    ]
    feed = tmp_path_factory.mktemp("suggestions") / "synthetic.xml"
    feed.write_text('''<yml_catalog><shop><categories>
    <category id="root">Software</category>
    <category id="tools" parentId="root">Field Tools</category>
    <category id="common" parentId="root">Common Tools</category>
    <category id="browse" parentId="root">Антивирусы для организаций</category>
    </categories><offers>''' + "".join(offers) + "</offers></shop></yml_catalog>", encoding="utf-8")
    schema = sql.Identifier("suggestions_test_" + uuid4().hex)
    with psycopg.connect(dsn, row_factory=dict_row, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        try:
            conn.execute(sql.SQL("SET search_path TO {}, public").format(schema))
            migrate(conn)
            import_catalog(conn, feed)
            yield conn
        finally:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


def suggestions(conn, query, **filters):
    intent = interpret(query)
    resolved = effective_filters(intent, normalized_filters(SearchFilters(**filters)))
    return complete(conn, query, intent, search_parameters(conn, intent, resolved)) if resolved is not None else []


@pytest.mark.parametrize("query", ["\u0000\u200b", "Astra % _ Linux", "Astra🙃Linux", "тонер совместимый с ZQX-94317-VX-77"])
def test_malformed_or_unsupported_drafts_stay_quiet(catalog, query):
    assert suggestions(catalog, query) == []


def test_empty_archive_scope_stays_quiet(catalog):
    assert suggestions(catalog, "", available=False) == []


def test_initial_category_choices_have_priced_inventory_in_scope(catalog):
    items = suggestions(catalog, "", kind="software", category_id="root", max_price=1200)
    assert items == [{"title": "Антивирусы для организаций", "query": "Антивирусы для организаций",
                      "kind": "software", "category_id": "browse"}]
    assert suggestions(catalog, "", kind="software", max_price=100) == []


def test_draft_with_inline_platform_does_not_offer_a_replacement_that_drops_it(catalog):
    assert suggestions(catalog, "Астра Линукс для Linux") == []


def test_vendor_and_category_scope_apply_before_the_completion_limit(catalog):
    items = suggestions(catalog, "Sift", vendor="Scoped Vendor", category_id="root")
    assert [item["query"] for item in items] == ["Sift Scope Core Professional"]


@pytest.mark.parametrize("query", ["Copper", "Prism"])
def test_family_representative_cannot_supply_title_evidence_for_a_different_variant(catalog, query):
    assert suggestions(catalog, query, platform="windows") == []


@pytest.mark.parametrize("query", ["Au", "Suite Pro"])
def test_eligible_variant_can_supply_its_own_title_evidence(catalog, query):
    assert [item["query"] for item in suggestions(catalog, query, platform="windows")] == ["Aurora Suite Professional"]


def test_family_completion_keeps_the_typed_release(catalog):
    items = suggestions(catalog, "Astra Linux 1.8")
    assert [item["query"] for item in items] == ["Astra Linux 1.8 Fixture"]


def test_multiword_title_prefix_does_not_add_products_that_only_mention_the_name(catalog):
    assert [item["query"] for item in suggestions(catalog, "Astra Lin")] == ["Astra Linux Special Edition"]


def test_unfinished_curated_alias_completes_only_to_an_eligible_title(catalog):
    assert [item["query"] for item in suggestions(catalog, "астра ли", kind="software")] == [
        "Astra Linux Special Edition",
    ]
    assert suggestions(catalog, "астра ли", kind="hardware") == []


def test_literal_title_can_start_with_punctuation(catalog):
    assert [item["query"] for item in suggestions(catalog, '"Qu')] == ['"Quoted Kit"']


def test_category_and_typo_completion_preserve_the_host_scope(catalog):
    assert suggestions(catalog, "Field", vendor="Scoped Vendor") == [
        {"title": "Field Tools", "query": "Field Tools", "kind": "software", "category_id": "tools"},
    ]
    assert suggestions(catalog, "Field", category_id="common") == []
    assert [item["query"] for item in suggestions(catalog, "Asta Linx", kind="software")] == ["Astra Linux Special Edition"]
    assert suggestions(catalog, "Asta Linx", kind="hardware") == []


def test_availability_and_price_apply_to_nonempty_drafts(catalog):
    assert [item["query"] for item in suggestions(catalog, "Sift", available=False)] == ["Sift Archive"]
    assert suggestions(catalog, "Sift", max_price=1) == []
