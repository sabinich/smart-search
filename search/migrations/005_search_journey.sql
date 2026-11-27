ALTER TABLE analytics_searches ADD COLUMN previous_search_id uuid
    REFERENCES analytics_searches(search_id) ON DELETE SET NULL;
CREATE INDEX analytics_searches_previous ON analytics_searches(previous_search_id)
    WHERE previous_search_id IS NOT NULL;
