-- Existing receipts have no recorded placement timestamp. Keep that distinction.
ALTER TABLE analytics_served_results ADD COLUMN registered_at timestamptz;
ALTER TABLE analytics_served_results ALTER COLUMN registered_at SET DEFAULT clock_timestamp();

CREATE INDEX analytics_served_results_offer_search_idx
    ON analytics_served_results (offer_id, search_id);
