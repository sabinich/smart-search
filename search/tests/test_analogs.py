import os
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from searchapp.analogs import analogous_offers
from searchapp.normalize import interpret, text_key
from searchapp.search import search_parameters


DISK_FIELDS = {
    "Тип": ["HDD"],
    "Назначение": ["для систем видеонаблюдения"],
    "Интерфейс": ["SATA3"],
    "Форм-фактор": ["3.5in"],
    "Ёмкость диска": ["4000"],
    "Кеш": ["256"],
    "Скорость вращения": ["5400"],
}


@pytest.fixture
def conn():
    dsn = os.getenv("GRAPH_TEST_DSN")
    if not dsn:
        pytest.skip("set GRAPH_TEST_DSN for PostgreSQL analog tests")
    schema = sql.Identifier("analogs_test_" + uuid4().hex)
    with psycopg.connect(dsn, row_factory=dict_row) as db, db.transaction(force_rollback=True):
        db.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        db.execute(sql.SQL("SET LOCAL search_path TO {}, pg_catalog").format(schema))
        db.execute("""
            CREATE TABLE catalog_categories (
                category_id text PRIMARY KEY, name text, parent_id text, root_id text
            );
            INSERT INTO catalog_categories VALUES
                ('78997', 'Жесткие диски', NULL, 'storage'),
                ('other', 'Другие накопители', NULL, 'storage');
            CREATE TABLE catalog_offers (
                offer_id text PRIMARY KEY, doc_key text, family_id text, title text, title_norm text,
                vendor text, vendor_code text, vendor_code_norm text, category_id text, kind text,
                available boolean, price numeric, currency text, url text, image_url text,
                license_type text, platform text, duration text, attributes jsonb,
                description text NOT NULL DEFAULT '', quality_status text, index_description text NOT NULL DEFAULT ''
            )
        """)
        yield db


def offer(conn, offer_id, *, vendor="Seagate", code=None, title=None, category="78997",
          available=True, price=100, fields=None, doc_key=None, url=None):
    code = code if code is not None else f"sku-{offer_id}"
    title = title or f"Жесткий диск {vendor} {code}"
    return conn.execute("""
        INSERT INTO catalog_offers
            (offer_id, doc_key, title, title_norm, vendor, vendor_code, vendor_code_norm,
             category_id, kind, available, price, currency, url, attributes)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'hardware', %s, %s, 'RUB', %s, %s)
        RETURNING *
    """, (offer_id, doc_key or f"offer:{offer_id}", title, text_key(title), vendor, code, code.lower(),
          category, available, price, url or f"https://example.test/{offer_id}",
          Jsonb(DISK_FIELDS if fields is None else fields))).fetchone()


def search_params(conn, **filters):
    return search_parameters(conn, interpret("артикул HDWT840UZSVA"), filters)


def test_verified_live_candidate_preserves_source_and_variant_identity(conn):
    anchor = offer(conn, "372501", vendor="Toshiba", code="HDWT840UZSVA", available=False)
    offer(conn, "541702", code="ST4000VX016")
    offer(conn, "repeated-page", code="ST4000VX016", price=120)
    offer(conn, "anchor-alias", vendor="Toshiba", code="HDWT840UZSVA", price=1)
    offer(conn, "missing-price", price=None)
    offer(conn, "out-of-stock", available=False)

    rows = analogous_offers(conn, anchor, search_params(conn))

    assert [r["offer_id"] for r in rows] == ["541702"]
    assert rows[0]["source_offer_id"] == "372501"
    assert rows[0]["source_doc_key"] == anchor["doc_key"]
    assert rows[0]["relation"] == "analog"
    assert rows[0]["availability"] and rows[0]["price"] == 100
    assert "назначение" in rows[0]["reason"].lower()


def test_incomplete_conflicting_or_wrong_role_matches_are_excluded(conn):
    anchor = offer(conn, "372501", vendor="Toshiba", code="HDWT840UZSVA", price=None)
    offer(conn, "wrong-leaf", category="other")
    offer(conn, "accessory", title="Кронштейн для жесткого диска")
    offer(conn, "wrong-purpose", fields=DISK_FIELDS | {"Назначение": ["для NAS"]})
    offer(conn, "wrong-interface", fields=DISK_FIELDS | {"Интерфейс": ["SATA2"]})
    offer(conn, "missing-cache", fields={k: v for k, v in DISK_FIELDS.items() if k != "Кеш"})
    offer(conn, "conflicting-size", fields=DISK_FIELDS | {"Ёмкость диска": ["4000", "8000"]})
    offer(conn, "wrong-rpm", fields=DISK_FIELDS | {"Скорость вращения": ["7200"]})
    offer(conn, "flagged", fields=DISK_FIELDS | {"Warning": ["Емкость диска указана неверно"]})
    offer(conn, "valid")

    rows = analogous_offers(conn, anchor, search_params(conn))

    assert [r["offer_id"] for r in rows] == ["valid"]


def test_unknown_mismatched_or_insufficient_anchor_abstains(conn):
    anchor = offer(conn, "372501", vendor="Toshiba", code="HDWT840UZSVA", available=False)
    offer(conn, "541702", code="ST4000VX016")
    params = search_params(conn)

    assert analogous_offers(conn, anchor | {"offer_id": "missing"}, params) == []
    assert analogous_offers(conn, anchor | {"vendor": "Other"}, params) == []
    assert analogous_offers(conn, anchor | {"vendor_code_norm": "old-model"}, params) == []
    assert analogous_offers(conn, anchor, params | {"code": "unknown-sku"}) == []
    conn.execute("UPDATE catalog_offers SET attributes = '{}' WHERE offer_id = '372501'")
    assert analogous_offers(conn, anchor, params) == []


def test_ambiguous_vendor_code_requires_exact_offer_id(conn):
    anchor = offer(conn, "372501", vendor="Toshiba", code="HDWT840UZSVA", available=False)
    offer(conn, "ambiguous", vendor="Toshiba", code="HDWT840UZSVA",
          fields=DISK_FIELDS | {"Ёмкость диска": ["8000"]})
    offer(conn, "541702", code="ST4000VX016")

    assert analogous_offers(conn, anchor, search_params(conn)) == []
    params = search_parameters(conn, interpret("372501"), {})
    assert [r["offer_id"] for r in analogous_offers(conn, anchor, params)] == ["541702"]


def test_hard_filters_apply_before_result_limit(conn):
    anchor = offer(conn, "372501", vendor="Toshiba", code="HDWT840UZSVA", available=False)
    for index in range(6):
        offer(conn, str(index), vendor="Other", price=10 + index)
    for index in range(6, 12):
        offer(conn, str(index), vendor="Seagate", price=10 + index)
    params = search_params(conn)

    rows = analogous_offers(conn, anchor, search_params(conn, vendor="seagate", max_price=20), limit=20)

    assert [r["offer_id"] for r in rows] == ["6", "7", "8", "9"]
    assert analogous_offers(conn, anchor, search_params(conn, category_id="other")) == []
    assert analogous_offers(conn, anchor, search_params(conn, max_price=1)) == []
    assert analogous_offers(conn, anchor, search_params(conn, available=False)) == []
    assert analogous_offers(conn, anchor, params | {"hardware_specs": ["storage_interface:has:sata2"]}) == []
    assert analogous_offers(conn, anchor, params | {"title_anchors": ["несуществующий"]}) == []
    assert analogous_offers(conn, anchor, params, limit=0) == []
