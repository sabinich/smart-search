import os
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from searchapp.basket import mine_pairs, publish_basket_report, read_baskets
from searchapp.graph import recommend, recommend_bought_together, review_candidates
from searchapp.graph_import import import_reviewed_edges, parse_reviewed_edges
from searchapp.relationship_import import apply_relationships, parse_relationships, preview_relationships


MIGRATION = Path(__file__).resolve().parents[1] / "migrations" / "003_graph.sql"
BASKET_MIGRATION = MIGRATION.with_name("012_basket_evidence.sql")
MIKROTIK_MIGRATION = MIGRATION.with_name("013_mikrotik_recommendation.sql")
RELATIONSHIP_MIGRATION = MIGRATION.with_name("017_relationship_revisions.sql")
CORE_SCHEMA = """
CREATE TABLE catalog_categories (
    category_id text PRIMARY KEY, parent_id text, name text, root_id text, path text[]
);
CREATE TABLE catalog_offers (
    offer_id text PRIMARY KEY, doc_key text, family_id text, title text, vendor text,
    title_norm text GENERATED ALWAYS AS (lower(title)) STORED,
    vendor_code text, category_id text, kind text, available bool, price numeric,
    currency text, url text, description text NOT NULL DEFAULT '', attributes jsonb, license_type text, duration text,
    platform text, quality_status text, index_description text NOT NULL DEFAULT ''
);
CREATE TABLE search_documents (
    doc_key text PRIMARY KEY, title text, vendor text, category_id text, kind text,
    document_text text, has_available bool
);
CREATE TABLE catalog_snapshots (sha256 text PRIMARY KEY, imported_at timestamptz DEFAULT now());
INSERT INTO catalog_snapshots (sha256) VALUES (repeat('a', 64));
"""


def relationship(target, *, reviewed_at="2026-01-01T00:00:00Z", **fields):
    return {"source_kind": "offer", "source_id": "base", "relation": "compatible_with",
            "target_kind": "offer", "target_id": target, "review_status": "verified",
            "version": "pinned configuration", "reason": "The matrix lists this exact combination.",
            "source_url": "https://example.org/matrix", "source_ref": "REL-10", "reviewed_by": "catalog-review",
            "reviewed_at": reviewed_at, **fields}


def relationship_batch(*edges, source="customer-catalog"):
    return parse_relationships({"source": source, "relationships": list(edges)})


def offer_scope(**filters):
    return {
        **dict.fromkeys(("kind", "vendor", "license_type", "duration", "platform", "edition",
                         "organization_type", "category_scope", "min_price", "max_price", "min_seats", "equipment")),
        "available": True, "inventory": "priced", "topic_title": "", "releases": [], "title_anchors": [], "hardware_specs": [],
        **filters,
    }


class EmptyGraphTests(unittest.TestCase):
    def test_no_usable_primary_or_nonpositive_limit_needs_no_connection(self):
        self.assertEqual(recommend(None, []), [])
        self.assertEqual(recommend(None, [{}, {"doc_key": " "}, {"offer_id": 42}]), [])
        self.assertEqual(recommend(None, [{"offer_id": "sku"}], limit=0), [])
        self.assertEqual(review_candidates(None, "sku", []), [])

    def test_pending_candidates_cannot_be_used_as_verified_import(self):
        with self.assertRaisesRegex(ValueError, "review_status"):
            parse_reviewed_edges([{"review_status": "needs_review", "offer_id": "unreviewed"}])

    def test_managed_import_requires_named_provenance_and_unambiguous_utc_time(self):
        with self.assertRaisesRegex(ValueError, "reviewed_by"):
            relationship_batch(relationship("addon", reviewed_by=""))
        with self.assertRaisesRegex(ValueError, "reviewed_at"):
            relationship_batch(relationship("addon", reviewed_at="2026-01-01"))
        with self.assertRaisesRegex(ValueError, "repeats an edge key"):
            relationship_batch(relationship("addon"), relationship("addon"))


@unittest.skipUnless(os.environ.get("GRAPH_TEST_DSN"), "set GRAPH_TEST_DSN for PostgreSQL tests")
class PostgreSQLGraphTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
        from psycopg.rows import dict_row

        self.conn = psycopg.connect(os.environ["GRAPH_TEST_DSN"], row_factory=dict_row)
        self.addCleanup(self.conn.close)
        self.addCleanup(self.conn.rollback)
        schema = sql.Identifier(f"graph_test_{uuid4().hex}")
        self.conn.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        self.conn.execute(sql.SQL("SET LOCAL search_path TO {}, pg_catalog").format(schema))
        self.conn.execute(CORE_SCHEMA)
        self.conn.execute(MIGRATION.read_text(encoding="utf-8"))
        self.conn.execute(MIKROTIK_MIGRATION.read_text(encoding="utf-8"))
        self.conn.execute(RELATIONSHIP_MIGRATION.read_text(encoding="utf-8"))
        self.conn.execute("""
            INSERT INTO catalog_categories VALUES
                ('root', NULL, 'Root', 'root', ARRAY['root']),
                ('leaf', 'root', 'Leaf', 'root', ARRAY['root', 'leaf']);
        """)

    def offer(self, offer_id, *, family=None, kind="software", available=True,
              has_available=True, attributes=None, license_type=None, platform=None, price=123):
        from psycopg.types.json import Jsonb

        doc_key = f"family:{family}" if family else f"offer:{offer_id}"
        self.conn.execute(
            """INSERT INTO search_documents VALUES (%s, %s, 'Vendor', 'leaf', %s, '', %s)
               ON CONFLICT (doc_key) DO NOTHING""",
            (doc_key, f"Card {doc_key}", kind, has_available),
        )
        self.conn.execute(
            """INSERT INTO catalog_offers
                   (offer_id, doc_key, family_id, title, vendor, category_id, kind,
                    available, price, currency, url, attributes, license_type, platform)
               VALUES (%s, %s, %s, %s, 'Vendor', 'leaf', %s, %s, %s, 'RUB', %s, %s, %s, %s)""",
            (offer_id, doc_key, family, f"Offer {offer_id}", kind, available, price,
             f"https://example.org/{offer_id}", Jsonb(attributes), license_type, platform),
        )
        return doc_key

    def edge(self, source_kind, source_id, relation, target_kind, target_id):
        self.conn.execute(
            """INSERT INTO recommendation_verified_edges
                   (source_kind, source_id, relation, target_kind, target_id,
                    version, reason, source_url, verified_on)
               VALUES (%s, %s, %s, %s, %s, 'source 1.0 / target 2.0',
                       'Reviewed example', 'https://example.org/manual', DATE '2026-11-26')""",
            (source_kind, source_id, relation, target_kind, target_id),
        )

    def test_managed_preview_is_order_independent_and_does_not_publish(self):
        self.offer("base", kind="hardware")
        self.offer("addon-a", kind="hardware")
        self.offer("addon-b", kind="hardware")
        a, b = relationship("addon-a"), relationship("addon-b")
        first = preview_relationships(self.conn, relationship_batch(a, b))
        self.assertEqual(first, preview_relationships(self.conn, relationship_batch(b, a)))
        self.assertEqual([row["action"] for row in first["changes"]], ["insert", "insert"])
        self.assertEqual(self.conn.execute("SELECT count(*) AS n FROM recommendation_relationship_revisions").fetchone()["n"], 0)
        self.assertEqual(recommend(self.conn, [{"offer_id": "base"}]), [])

    def test_managed_publication_requires_matching_preview_and_pins_live_identity(self):
        self.offer("base", kind="hardware")
        self.offer("addon", kind="hardware")
        self.conn.execute("UPDATE catalog_offers SET vendor_code = 'PART-1' WHERE offer_id = 'addon'")
        batch = relationship_batch(relationship("addon"))
        plan = preview_relationships(self.conn, batch)
        self.conn.execute("UPDATE catalog_offers SET vendor_code = 'PART-2' WHERE offer_id = 'addon'")
        with self.assertRaisesRegex(ValueError, "preview changed"):
            apply_relationships(self.conn, batch, expected_sha256=plan["plan_sha256"])
        self.assertEqual(recommend(self.conn, [{"offer_id": "base"}]), [])
        plan = preview_relationships(self.conn, batch)
        apply_relationships(self.conn, batch, expected_sha256=plan["plan_sha256"])
        self.assertEqual([row["offer_id"] for row in recommend(self.conn, [{"offer_id": "base"}])], ["addon"])
        self.assertEqual(preview_relationships(self.conn, batch)["changes"][0]["action"], "unchanged")
        self.conn.execute("UPDATE catalog_offers SET vendor_code = 'PART-1' WHERE offer_id = 'addon'")
        self.assertEqual(recommend(self.conn, [{"offer_id": "base"}]), [])
        self.conn.execute("UPDATE catalog_offers SET vendor_code = 'PART-2' WHERE offer_id = 'addon'")
        for offer_id in ("base", "addon"):
            with self.subTest(offer_id=offer_id), self.conn.transaction(force_rollback=True):
                self.conn.execute("UPDATE catalog_offers SET vendor = 'Other Vendor' WHERE offer_id = %s", (offer_id,))
                self.assertEqual(recommend(self.conn, [{"offer_id": "base"}]), [])

    def test_managed_update_expiry_and_withdrawal_never_resurrect_an_old_edge(self):
        self.offer("base", kind="hardware")
        self.offer("addon", kind="hardware")

        def apply(edge):
            batch = relationship_batch(edge)
            preview = preview_relationships(self.conn, batch)
            apply_relationships(self.conn, batch, expected_sha256=preview["plan_sha256"])

        first = relationship("addon")
        apply(first)
        self.assertEqual([row["offer_id"] for row in recommend(self.conn, [{"offer_id": "base"}])], ["addon"])
        updated = relationship("addon", reviewed_at="2026-01-02T00:00:00Z", expires_on="2026-01-03", source_ref="REL-11")
        apply(updated)
        self.assertEqual(recommend(self.conn, [{"offer_id": "base"}]), [])
        apply(relationship("addon", reviewed_at="2026-01-04T00:00:00Z", source_ref="REL-12"))
        self.assertEqual([row["offer_id"] for row in recommend(self.conn, [{"offer_id": "base"}])], ["addon"])
        self.conn.execute("DELETE FROM catalog_offers WHERE offer_id = 'addon'")
        apply(relationship("addon", reviewed_at="2026-01-05T00:00:00Z", review_status="withdrawn", source_ref="REL-13"))
        self.offer("addon", kind="hardware")
        self.assertEqual(recommend(self.conn, [{"offer_id": "base"}]), [])
        self.edge("offer", "base", "compatible_with", "offer", "addon")
        self.assertEqual(recommend(self.conn, [{"offer_id": "base"}]), [])
        with self.assertRaisesRegex(ValueError, "newer"):
            preview_relationships(self.conn, relationship_batch(first))
        self.assertEqual([row["source_ref"] for row in self.conn.execute(
            "SELECT source_ref FROM recommendation_relationship_revisions ORDER BY reviewed_at"
        )], ["REL-10", "REL-11", "REL-12", "REL-13"])

    def test_managed_source_cannot_adopt_a_legacy_or_other_source_edge(self):
        self.offer("base", kind="hardware")
        self.offer("addon", kind="hardware")
        self.edge("offer", "base", "compatible_with", "offer", "addon")
        with self.assertRaisesRegex(ValueError, "legacy"):
            preview_relationships(self.conn, relationship_batch(relationship("addon")))
        self.conn.execute("DELETE FROM recommendation_verified_edges WHERE target_id = 'addon'")
        batch = relationship_batch(relationship("addon"))
        preview = preview_relationships(self.conn, batch)
        apply_relationships(self.conn, batch, expected_sha256=preview["plan_sha256"])
        with self.assertRaisesRegex(ValueError, "another source"):
            preview_relationships(self.conn, relationship_batch(relationship("addon"), source="other-catalog"))

    def test_built_in_seed_is_idempotent_and_serves_only_topical_family_cards(self):
        self.conn.execute(MIGRATION.read_text(encoding="utf-8"))
        astra = self.offer("astra-a", family="121231")
        self.offer("crypto-a", family="22268", available=False)
        self.offer("crypto-c", family="22268")
        self.offer("crypto-b", family="22268")
        self.conn.execute("UPDATE catalog_offers SET category_id = 'root' WHERE offer_id = 'crypto-b'")
        self.offer("backup-a", family="173615")
        self.offer("scanner-a", family="46421")
        self.offer("same-vendor-category")

        recommendations = recommend(self.conn, [{"doc_key": astra}])

        self.assertEqual([row["doc_key"] for row in recommendations],
                         ["family:173615", "family:22268", "family:46421"])
        self.assertEqual([row["title"] for row in recommendations],
                         ["Offer backup-a", "Offer crypto-b", "Offer scanner-a"])
        self.assertEqual([row["offer_id"] for row in recommendations], ["backup-a", "crypto-b", "scanner-a"])
        self.assertEqual([row["category"] for row in recommendations], ["Leaf", "Root", "Leaf"])
        for row in recommendations:
            self.assertEqual(row["relation"], "topical")
            self.assertEqual(row["source_doc_key"], astra)
            self.assertTrue(row["availability"])
            self.assertEqual(row["category_root_id"], "root")
            self.assertEqual(row["url"], f'https://example.org/{row["offer_id"]}')
            self.assertEqual(row["evidence_url"], row["source_url"])
            self.assertTrue(row["source_url"].startswith("https://"))
            self.assertTrue(row["reason"] and row["version"] and row["verified_on"])
        self.assertEqual(recommend(self.conn, [{"doc_key": "family:22268"}]), [])

    def test_mikrotik_seed_returns_one_directional_verified_offer(self):
        switch = self.offer("233412", kind="hardware")
        self.offer("233405", kind="hardware")
        self.offer("lookalike", kind="hardware", attributes={"Интерфейсы Uplink": ["SFP+"]})
        self.conn.execute("""UPDATE catalog_offers SET vendor = 'MikroTik', category_id = 'leaf',
                             vendor_code = CASE offer_id WHEN '233412' THEN 'CRS326-24G-2S+RM' ELSE 'S+85DLC03D' END
                             WHERE offer_id IN ('233412', '233405')""")
        rows = recommend(self.conn, [{"doc_key": switch}])
        self.assertEqual([(row["offer_id"], row["relation"]) for row in rows], [("233405", "compatible_with")])
        self.assertIn("MikroTik%20wired%20interface%20compatibility", rows[0]["evidence_url"])
        self.assertEqual(recommend(self.conn, [{"offer_id": "233405"}, {"offer_id": "lookalike"}]), [])
        self.conn.execute("UPDATE catalog_offers SET vendor_code = 'wrong revision' WHERE offer_id = '233405'")
        self.assertEqual(recommend(self.conn, [{"doc_key": switch}]), [])

    def test_mikrotik_seed_rejects_vendor_changes_even_with_the_same_vendor_codes(self):
        switch = self.offer("233412", kind="hardware")
        self.offer("233405", kind="hardware")
        self.conn.execute("""UPDATE catalog_offers SET vendor = 'MikroTik',
                             vendor_code = CASE offer_id WHEN '233412' THEN 'CRS326-24G-2S+RM' ELSE 'S+85DLC03D' END
                             WHERE offer_id IN ('233412', '233405')""")
        primary = [{"doc_key": switch, "offer_id": "233412"}]
        self.assertEqual([row["offer_id"] for row in recommend(self.conn, primary)], ["233405"])

        for offer_id in ("233412", "233405"):
            with self.subTest(offer_id=offer_id), self.conn.transaction(force_rollback=True):
                self.conn.execute("UPDATE catalog_offers SET vendor = 'Other Vendor' WHERE offer_id = %s", (offer_id,))
                self.assertEqual(recommend(self.conn, primary), [])

    def test_basket_publish_is_replayable_and_serves_only_exact_live_offers(self):
        self.conn.execute(BASKET_MIGRATION.read_text(encoding="utf-8"))
        anchor = self.offer("a", family="anchor")
        target = self.offer("b", kind="hardware")
        self.offer("a-sibling", family="anchor")
        self.offer("c", kind="hardware")
        primary = [{"doc_key": anchor, "offer_id": "a"}]
        self.assertEqual(recommend_bought_together(self.conn, primary), [])
        data = read_baskets(StringIO(
            "order_id,status,offer_id,quantity\n1,paid,a,1\n1,paid,b,1\n2,paid,a,1\n2,paid,b,1\n"
            "3,paid,a,1\n4,paid,c,1\n5,paid,obsolete,1\n"
            "6,completed,a,1\n6,completed,b,1\n7,refunded,a,1\n7,refunded,b,1\n"
        ), source="erp", secret=b"test-key-for-baskets-at-least-32-bytes")
        report = mine_pairs(data, {"a", "b", "c"}, min_support=2)
        self.assertTrue(publish_basket_report(self.conn, report))
        self.assertFalse(publish_basket_report(self.conn, report))
        self.assertEqual(recommend(self.conn, primary), [])
        self.edge("offer", "a", "complements", "offer", "b")
        reviewed = recommend(self.conn, primary)
        self.assertEqual([(row["offer_id"], row["relation"], row["evidence_kind"]) for row in reviewed],
                         [("b", "complements", "reviewed_catalog_edge")])
        rows = recommend_bought_together(self.conn, primary)
        self.assertEqual([(r["offer_id"], r["relation"], r["support_count"], r["basket_count"]) for r in rows],
                         [("b", "bought_together", 2, 5)])
        self.assertEqual(recommend_bought_together(self.conn, primary, verified_pairs=[("a", "c")]), [])
        only_verified = recommend_bought_together(self.conn, primary, limit=1, verified_pairs=[("a", "b")])
        self.assertEqual([row["offer_id"] for row in only_verified], ["b"])
        self.assertEqual(rows[0]["evidence_kind"], "paid_order_cooccurrence")
        self.assertIsNone(rows[0]["evidence_url"])
        self.assertIsNotNone(rows[0]["evidence_published_at"])
        self.assertAlmostEqual(rows[0]["lift"], 5 / 3)
        self.assertAlmostEqual(rows[0]["support_fraction"], 2 / 5)
        self.assertAlmostEqual(rows[0]["confidence"], 2 / 3)
        self.assertEqual(recommend_bought_together(self.conn, [{"doc_key": anchor}]), [])
        self.assertEqual(recommend_bought_together(self.conn, [{"offer_id": "a-sibling"}]), [])
        self.assertEqual(recommend_bought_together(self.conn, primary + [{"doc_key": target}]), [])
        reverse = recommend_bought_together(self.conn, [{"doc_key": target}])
        self.assertEqual([(row["offer_id"], row["confidence"]) for row in reverse], [("a", 1.0)])
        self.conn.execute("UPDATE catalog_offers SET available = FALSE WHERE offer_id = 'b'")
        self.assertEqual(recommend_bought_together(self.conn, primary), [])
        self.conn.execute("UPDATE catalog_offers SET available = TRUE WHERE offer_id = 'b'")
        self.assertTrue(publish_basket_report(self.conn, mine_pairs(data, {"a", "b", "c"}, min_support=3)))
        self.assertEqual(recommend_bought_together(self.conn, primary), [])

    def test_filters_stale_inventory_documents_and_all_primary_cards(self):
        astra = self.offer("astra-a", family="121231")
        crypto = self.offer("crypto-a", family="22268", available=False)
        backup = self.offer("backup-a", family="173615", has_available=False)
        scanner = self.offer("scanner-a", family="46421")
        self.offer("scanner-b", family="46421")

        self.assertEqual([r["doc_key"] for r in recommend(self.conn, [{"doc_key": astra}])],
                         [scanner])
        self.assertEqual(recommend(self.conn, [{"doc_key": astra}, {"offer_id": "scanner-a"}]), [])
        self.conn.execute("UPDATE catalog_offers SET available = false WHERE offer_id = 'astra-a'")
        self.assertEqual(recommend(self.conn, [{"doc_key": astra}]), [])
        self.assertEqual(recommend(self.conn, [{"offer_id": "astra-a"}, {"doc_key": crypto},
                                               {"doc_key": backup}]), [])

    def test_topical_card_can_link_an_available_standalone_license(self):
        astra = self.offer("astra-a", family="121231")
        self.offer("a-support", family="22268", license_type="Техподдержка")
        self.offer("b-unavailable", family="22268", license_type="Полная версия", available=False)
        self.offer("c-upgrade", family="22268", license_type="полная версия|перекрестное обновление")
        self.offer("d-full", family="22268", license_type="Полная версия")

        rows = recommend(self.conn, [{"doc_key": astra, "offer_id": "astra-a"}])

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["relation"], "topical")
        self.assertEqual(rows[0]["target_kind"], "family")
        self.assertEqual(rows[0]["offer_id"], "d-full")
        self.assertEqual(rows[0]["url"], "https://example.org/d-full")
        self.assertTrue(rows[0]["reason"].startswith("Тематическая связь."))

    def test_family_scope_selects_eligible_variant_before_family_and_card_limits(self):
        astra = self.offer("astra", family="121231")
        self.offer("backup", family="173615", price=500)
        self.offer("a-full", family="22268", license_type="full", price=200)
        self.offer("b-full", family="22268", license_type="full", price=80, available=False)
        self.offer("c-full", family="22268", license_type="full", price=100)
        self.offer("scanner", family="46421", price=75)
        primary = [{"doc_key": astra}]

        self.assertEqual([r["offer_id"] for r in recommend(self.conn, primary)], ["backup", "a-full", "scanner"])
        scope = offer_scope(max_price=100)
        rows = recommend(self.conn, primary, scope=scope)
        self.assertEqual([(r["offer_id"], r["relation"], r["target_kind"]) for r in rows],
                         [("c-full", "topical", "family"), ("scanner", "topical", "family")])
        self.assertEqual(recommend(self.conn, primary, limit=1, scope=scope), rows[:1])
        self.assertEqual(recommend(self.conn, primary, scope=offer_scope(max_price=1)), [])
        self.assertEqual(recommend(self.conn, primary, scope=offer_scope(available=False)), [])

    def test_scoped_lookup_skips_target_eligibility_for_incoming_only_hit(self):
        family = self.offer("incoming", family="incoming-family")
        self.offer("source")
        self.edge("offer", "source", "topical", "family", "incoming-family")
        primary = [{"doc_key": family, "offer_id": "incoming"}]

        with patch.object(self.conn, "execute", wraps=self.conn.execute) as execute:
            self.assertEqual(recommend(self.conn, primary, scope=offer_scope(max_price=100)), [])

        execute.assert_called_once()
        self.assertNotIn("%(hardware_specs)s", execute.call_args.args[0])

    def test_scope_excludes_exact_offer_before_family_deduplication(self):
        self.offer("source")
        self.offer("expensive", family="target", price=200)
        self.offer("eligible", family="target", price=100)
        self.edge("offer", "source", "compatible_with", "offer", "expensive")
        self.edge("offer", "source", "topical", "family", "target")
        primary = [{"offer_id": "source"}]

        rows = recommend(self.conn, primary, limit=1, scope=offer_scope(max_price=100))

        self.assertEqual([(r["offer_id"], r["relation"], r["evidence_kind"]) for r in rows],
                         [("eligible", "topical", "reviewed_catalog_edge")])

    def test_exact_software_evidence_does_not_transfer_to_sibling_skus(self):
        source = self.offer("source-sku", family="source")
        self.offer("sibling-sku", family="source")
        target = self.offer("tested-sku", family="target")
        self.offer("untested-sku", family="target")
        self.edge("offer", "source-sku", "compatible_with", "offer", "tested-sku")

        for primary in ([{"doc_key": source}], [{"offer_id": "sibling-sku"}],
                        [{"doc_key": target, "offer_id": "source-sku"}],
                        [{"doc_key": source, "offer_id": "missing"}]):
            self.assertEqual(recommend(self.conn, primary), [])
        rows = recommend(self.conn, [{"doc_key": source, "offer_id": "source-sku"}])
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["doc_key"], rows[0]["offer_id"], rows[0]["relation"]),
                         (target, "tested-sku", "compatible_with"))
        self.assertEqual(rows[0]["source_offer_id"], "source-sku")
        self.assertEqual(rows[0]["title"], "Offer tested-sku")
        self.conn.execute("UPDATE catalog_offers SET available = false WHERE offer_id = 'tested-sku'")
        self.assertEqual(recommend(self.conn, [{"offer_id": "source-sku"}]), [])

    def test_hardware_doc_resolves_and_stronger_evidence_deduplicates_family(self):
        source = self.offer("server", kind="hardware")
        target = self.offer("addon", family="addon-family")
        self.offer("backup", family="backup-family")
        self.edge("offer", "server", "topical", "family", "addon-family")
        self.edge("offer", "server", "complements", "offer", "addon")
        self.edge("offer", "server", "topical", "family", "backup-family")

        rows = recommend(self.conn, [{"doc_key": source}, {"offer_id": "server"}])
        self.assertEqual([(r["doc_key"], r["relation"]) for r in rows],
                         [(target, "complements"), ("family:backup-family", "topical")])
        self.assertEqual(recommend(self.conn, [{"doc_key": source}], limit=1), rows[:1])

    def test_allowlist_rejects_alternatives_and_family_compatibility(self):
        from psycopg.errors import CheckViolation

        for edge in (("offer", "source", "alternative_to", "offer", "target"),
                     ("family", "source", "compatible_with", "offer", "target"),
                     ("offer", "source", "complements", "family", "target")):
            with self.assertRaises(CheckViolation), self.conn.transaction():
                self.edge(*edge)

    def test_reviewed_import_checks_endpoints_and_is_idempotent(self):
        self.offer("parent", family="source-family")
        self.offer("target")
        approved = dict(review_status="verified", source_kind="family", source_id="source-family",
                        relation="topical", target_kind="offer", target_id="target", version="v1",
                        reason="Reviewed manual coverage", source_url="https://example.org/manual#scope",
                        verified_on="2026-11-26")
        unknown = approved | {"target_id": "unknown"}
        with self.assertRaisesRegex(ValueError, "unknown"):
            import_reviewed_edges(self.conn, parse_reviewed_edges([approved, unknown]))
        self.assertEqual(recommend(self.conn, [{"offer_id": "parent"}]), [])

        records = parse_reviewed_edges([approved])
        self.assertEqual(import_reviewed_edges(self.conn, records, check=True)["changed"], 1)
        self.assertEqual(recommend(self.conn, [{"offer_id": "parent"}]), [])
        self.assertEqual(import_reviewed_edges(self.conn, records)["changed"], 1)
        self.assertEqual(import_reviewed_edges(self.conn, records)["changed"], 0)
        self.assertEqual(recommend(self.conn, [{"offer_id": "parent"}])[0]["offer_id"], "target")

        stale = approved | {"version": "v0", "verified_on": "2026-11-25"}
        with self.assertRaisesRegex(ValueError, "newer"):
            import_reviewed_edges(self.conn, parse_reviewed_edges([stale]))
        refreshed = approved | {"version": "v2", "verified_on": "2026-11-27"}
        self.assertEqual(import_reviewed_edges(self.conn, parse_reviewed_edges([refreshed]))["changed"], 1)
        self.assertEqual(recommend(self.conn, [{"offer_id": "parent"}])[0]["version"], "v2")

    def test_structural_edges_and_review_overlap_are_catalog_facts_only(self):
        anchor = self.offer("source", family="source-family", attributes={
            "Версия": ["a", "b", " a ", "другое или отсутствует", {"extra": True}],
            "Архитектура": "b",
        }, license_type="Полная версия", platform=" ")
        self.offer("twin", family="source-family", attributes={"Версия": "a"})
        self.offer("shared", attributes={"Версия": ["a", "b"]})
        self.offer("different-name", attributes={"Редакция": "b"})
        self.offer("unavailable", available=False, attributes={"Версия": "a"})

        edges = self.conn.execute("""
            SELECT source_kind, source_id, relation, target_kind, target_id, attribute_name
            FROM recommendation_structural_edges
            WHERE source_id IN ('source', 'leaf')
        """).fetchall()
        facts = {tuple(r.values()) for r in edges}
        self.assertEqual(facts, {
            ("category", "leaf", "parent_category", "category", "root", None),
            ("offer", "source", "in_category", "category", "leaf", None),
            ("offer", "source", "in_family", "family", "source-family", None),
            ("offer", "source", "of_vendor", "vendor", "Vendor", None),
            ("offer", "source", "has_attribute", "attribute", "a", "Версия"),
            ("offer", "source", "has_attribute", "attribute", "b", "Версия"),
            ("offer", "source", "has_attribute", "attribute", "b", "Архитектура"),
            ("offer", "source", "has_attribute", "attribute", "Полная версия", "license_type"),
        })
        self.assertEqual(len(edges), len(facts))
        review = review_candidates(self.conn, "source", [
            "source", "twin", "shared", "different-name", "unavailable", "unknown",
        ])
        self.assertEqual([(r["offer_id"], r["shared_count"]) for r in review],
                         [("shared", 4), ("different-name", 2)])
        self.assertTrue(all(r["status"] == "needs_review" for r in review))
        self.assertEqual(recommend(self.conn, [{"doc_key": anchor, "offer_id": "source"}]), [])
