"""Store-supplied commerce and verified product ratings for analyst reports."""

from fastapi import HTTPException
from psycopg import sql


def _columns(names):
    return sql.SQL(", ").join(map(sql.Identifier, names))


def _parameters(names):
    return sql.SQL(", ").join(map(sql.Placeholder, names))


def _record(connection, data, *, subject, events, key, identity, fields):
    keys = ("source", key)
    subject_columns = keys + identity
    event_columns = ("event_id", *keys, "occurred_at", *fields)
    with connection.transaction():
        # Preserve mapped identities after an offer disappears from the active catalog.
        if connection.execute(sql.SQL("""
            INSERT INTO {} ({}) SELECT {}
            WHERE EXISTS (SELECT 1 FROM catalog_offers WHERE offer_id = %(offer_id)s)
            ON CONFLICT ({}) DO NOTHING RETURNING 1
        """).format(sql.Identifier(subject), _columns(subject_columns), _parameters(subject_columns),
                    _columns(keys)), data).fetchone() is None:
            previous = connection.execute(sql.SQL("SELECT {} FROM {} WHERE source = %(source)s AND {} = {}").format(
                _columns(identity), sql.Identifier(subject), sql.Identifier(key), sql.Placeholder(key),
            ), data).fetchone()
            if previous is None:
                raise HTTPException(404, "Catalog offer not found")
            if any(previous[name] != data[name] for name in identity):
                raise HTTPException(409, "Record identity already set")

        inserted = connection.execute(sql.SQL("""
            INSERT INTO {} ({}) VALUES ({}) ON CONFLICT (event_id) DO NOTHING RETURNING 1
        """).format(sql.Identifier(events), _columns(event_columns), _parameters(event_columns)), data).fetchone()
        if inserted is not None:
            return {"accepted": True, "duplicate": False}
        previous = connection.execute(sql.SQL("SELECT {} FROM {} WHERE event_id = %(event_id)s").format(
            _columns(event_columns), sql.Identifier(events),
        ), data).fetchone()
        if previous is None or any(previous[name] != data[name] for name in event_columns):
            raise HTTPException(409, "Event ID already used")
        return {"accepted": True, "duplicate": True}


def record_order_line(connection, data):
    return _record(connection, data, subject="analytics_sales_lines", events="analytics_sales_line_events",
                   key="line_id", identity=("order_id", "offer_id", "currency", "paid_at"),
                   fields=("status", "net_units", "net_revenue"))


def record_review(connection, data):
    return _record(connection, data, subject="analytics_review_subjects", events="analytics_review_events",
                   key="review_id", identity=("offer_id", "reviewed_at"),
                   fields=("published", "verified_purchase", "rating"))


COMMERCE_REPORT = """
WITH sale_states AS (
    SELECT line.offer_id, line.source, line.order_id, line.currency,
           state.status IN ('paid', 'partially_refunded') AS active,
           CASE WHEN state.status IN ('refunded', 'cancelled') THEN 0 ELSE state.net_units END AS units,
           CASE WHEN state.status IN ('refunded', 'cancelled') THEN 0 ELSE state.net_revenue END AS revenue
    FROM analytics_sales_lines line
    JOIN LATERAL (
        SELECT status, net_units, net_revenue
        FROM analytics_sales_line_events event
        WHERE event.source = line.source AND event.line_id = line.line_id
          AND event.occurred_at < %(end)s AND event.received_at < %(end)s
        ORDER BY occurred_at DESC, received_at DESC, event_id DESC LIMIT 1
    ) state ON true
    WHERE line.paid_at >= %(start)s AND line.paid_at < %(end)s
      AND (%(offer_id)s::text IS NULL OR line.offer_id = %(offer_id)s)
), sale_totals AS (
    SELECT offer_id, count(*) AS observed_lines, count(units) AS quantity_lines, sum(units) AS net_units,
           count(DISTINCT (source, order_id)) FILTER (WHERE active) AS paid_orders
    FROM sale_states GROUP BY offer_id
), currency_totals AS (
    SELECT offer_id, currency, count(*) AS observed_lines, count(revenue) AS known_lines,
           trim_scale(sum(revenue))::text AS net_revenue
    FROM sale_states GROUP BY offer_id, currency
), revenues AS (
    SELECT offer_id, jsonb_agg(to_jsonb(currency_totals) - 'offer_id' ORDER BY currency) AS revenue
    FROM currency_totals GROUP BY offer_id
), reviews AS (
    SELECT subject.offer_id, count(*) AS rating_count, avg(state.rating)::float8 AS average_rating,
           ARRAY[count(*) FILTER (WHERE rating = 1), count(*) FILTER (WHERE rating = 2),
                 count(*) FILTER (WHERE rating = 3), count(*) FILTER (WHERE rating = 4),
                 count(*) FILTER (WHERE rating = 5)] AS rating_counts
    FROM analytics_review_subjects subject
    JOIN LATERAL (
        SELECT rating, published, verified_purchase
        FROM analytics_review_events event
        WHERE event.source = subject.source AND event.review_id = subject.review_id
          AND event.occurred_at < %(end)s AND event.received_at < %(end)s
        ORDER BY occurred_at DESC, received_at DESC, event_id DESC LIMIT 1
    ) state ON true
    WHERE subject.reviewed_at >= %(start)s AND subject.reviewed_at < %(end)s
      AND (%(offer_id)s::text IS NULL OR subject.offer_id = %(offer_id)s)
      AND state.published AND state.verified_purchase
    GROUP BY subject.offer_id
), report_rows AS (
    SELECT merged.offer_id, nullif(offer.title, '') AS title,
           coalesce(nullif(offer.vendor_code, ''), merged.offer_id) AS sku,
           CASE WHEN sales.offer_id IS NOT NULL THEN jsonb_build_object(
               'paid_orders', sales.paid_orders, 'observed_lines', sales.observed_lines,
               'quantity_lines', sales.quantity_lines, 'net_units', sales.net_units, 'revenue', revenues.revenue
           ) END AS sales,
           CASE WHEN reviews.offer_id IS NOT NULL THEN to_jsonb(reviews) - 'offer_id' END AS feedback,
           sales.paid_orders, reviews.rating_count
    FROM (SELECT offer_id FROM sale_totals UNION SELECT offer_id FROM reviews) merged
    LEFT JOIN sale_totals sales USING (offer_id)
    LEFT JOIN revenues USING (offer_id)
    LEFT JOIN reviews USING (offer_id)
    LEFT JOIN catalog_offers offer USING (offer_id)
), ranked AS (
    SELECT *, CASE WHEN %(sort)s::text = 'sales' THEN paid_orders ELSE rating_count END AS rank_value
    FROM report_rows ORDER BY rank_value DESC NULLS LAST, offer_id LIMIT %(fetch_limit)s
)
SELECT (SELECT jsonb_agg(to_jsonb(ranked) - ARRAY['paid_orders', 'rating_count', 'rank_value']
                         ORDER BY rank_value DESC NULLS LAST, offer_id) FROM ranked) AS items,
       EXISTS (SELECT 1 FROM sale_totals) AS sales_observed,
       EXISTS (SELECT 1 FROM reviews) AS reviews_observed
"""
