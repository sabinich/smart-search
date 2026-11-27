-- Search-quality analytics: keep the sanitized query text and the widget
-- session so exit-after-search beacons can be attributed to a receipt.
ALTER TABLE analytics_searches ADD COLUMN IF NOT EXISTS query_text text;
ALTER TABLE analytics_searches ADD COLUMN IF NOT EXISTS session_id uuid;

CREATE INDEX IF NOT EXISTS analytics_searches_query_text_idx
    ON analytics_searches (query_text) WHERE query_text IS NOT NULL;
CREATE INDEX IF NOT EXISTS analytics_searches_session_id_idx
    ON analytics_searches (session_id) WHERE session_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS analytics_search_exits (
    exit_id uuid PRIMARY KEY,
    session_id uuid NOT NULL,
    search_id uuid NOT NULL REFERENCES analytics_searches (search_id) ON DELETE CASCADE,
    left_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    dwell_ms integer NOT NULL CHECK (dwell_ms BETWEEN 0 AND 3600000),
    engaged boolean NOT NULL DEFAULT false
);

CREATE INDEX IF NOT EXISTS analytics_search_exits_left_at_idx
    ON analytics_search_exits (left_at);
CREATE INDEX IF NOT EXISTS analytics_search_exits_search_id_idx
    ON analytics_search_exits (search_id);