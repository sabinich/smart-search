import io
import unittest

from searchapp.basket import BasketData, evaluate_holdout, mine_pairs, read_baskets


SECRET = b"test-key-for-baskets-at-least-32-bytes"


def baskets(lines, *, source="erp"):
    return read_baskets(io.StringIO("order_id,status,offer_id,quantity\n" + lines), source=source, secret=SECRET)


class BasketEvidenceTests(unittest.TestCase):
    def test_distinct_paid_baskets_and_known_offers_preserve_denominator(self):
        data = baskets(
            "a,paid,A,3\na,paid,A,1\na,paid,B,1\nb,paid,A,1\nb,paid,B,1\n"
            "c,paid,A,1\nd,paid,C,1\ne,paid,obsolete,1\nf,refunded,A,1\nf,refunded,B,1\n"
            "g,confirmed,A,1\ng,confirmed,B,1\nh,completed,A,1\nh,completed,B,1\n"
        )
        report = mine_pairs(data, {"A", "B", "C"}, min_support=2, min_lift=1.5)
        self.assertEqual((report.basket_count, report.mapped_basket_count, report.unmapped_offer_count), (5, 4, 1))
        self.assertEqual(len(report.pairs), 1)
        pair = report.pairs[0]
        self.assertEqual((pair.offer_a, pair.offer_b, pair.support_count, pair.count_a, pair.count_b), ("A", "B", 2, 3, 2))
        self.assertAlmostEqual(pair.lift, 5 / 3)
        self.assertAlmostEqual(pair.support_fraction, 0.4)
        self.assertEqual(mine_pairs(data, {"A", "B", "C"}, min_support=3).pairs, ())
        self.assertEqual(mine_pairs(data, {"A", "B", "C"}, min_support=2, min_lift=2).pairs, ())

    def test_pseudonymous_ids_and_fingerprint_ignore_line_order_and_duplicates(self):
        data = baskets("private-id,paid,A,1\nprivate-id,paid,B,2\n")
        replay = baskets("private-id,PAID,B,2\nprivate-id,paid,A,1\nprivate-id,paid,A,1\n")
        self.assertIsInstance(data, BasketData)
        self.assertEqual(data, replay)
        self.assertNotIn("private-id", repr(data))
        self.assertNotEqual(data.paid_baskets.keys(), baskets("private-id,paid,A,1\n", source="crm").paid_baskets.keys())

    def test_conflicting_final_statuses_fail_without_echoing_order_id(self):
        with self.assertRaisesRegex(ValueError, "conflicting final statuses") as raised:
            baskets("private-id,paid,A,1\nprivate-id,cancelled,A,1\n")
        self.assertNotIn("private-id", str(raised.exception))

    def test_rejects_invalid_quantity_and_unmapped_status(self):
        with self.assertRaisesRegex(ValueError, "quantity"):
            baskets("a,paid,A,0\n")
        with self.assertRaisesRegex(ValueError, "status"):
            baskets("a,awaiting_invoice,A,1\n")

    def test_holdout_reports_observed_targets_and_rejects_training_order_overlap(self):
        known = {"A", "B", "C"}
        data = baskets("a,paid,A,1\na,paid,B,1\nb,paid,A,1\nb,paid,B,1\nc,paid,C,1\nd,paid,C,1\n")
        report = mine_pairs(data, known, min_support=2)
        holdout = baskets("e,paid,A,1\ne,paid,B,1\ne,paid,C,1\nf,paid,C,1\nf,paid,obsolete,1\n")
        metrics = evaluate_holdout(data, report, holdout, known, k=1)
        self.assertEqual((metrics["eligible_baskets"], metrics["evaluated_anchors"], metrics["anchors_with_recommendations"]), (1, 3, 2))
        self.assertAlmostEqual(metrics["recall_at_k"], 1 / 3)
        with self.assertRaisesRegex(ValueError, "overlap"):
            evaluate_holdout(data, report, data, known, k=1)
