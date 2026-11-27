CREATE INDEX catalog_categories_parent ON catalog_categories(parent_id);

ALTER TABLE analytics_served_results DROP CONSTRAINT analytics_served_results_result_group_check;
ALTER TABLE analytics_served_results ADD CONSTRAINT analytics_served_results_result_group_check
    CHECK (result_group IN ('primary', 'alternatives', 'complements', 'variants'));
CREATE UNIQUE INDEX analytics_variant_offer ON analytics_served_results(search_id, offer_id)
    WHERE result_group = 'variants';
