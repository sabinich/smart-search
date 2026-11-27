CREATE TABLE IF NOT EXISTS analytics_searches (
    search_id uuid PRIMARY KEY,
    submitted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    route text NOT NULL,
    status text NOT NULL CHECK (status IN ('ok', 'no_match', 'clarify', 'error')),
    reason text NOT NULL,
    terms text[] NOT NULL,
    has_filters boolean NOT NULL,
    elapsed_ms double precision CHECK (elapsed_ms >= 0 AND elapsed_ms < 'Infinity'::float8),
    timings_ms jsonb NOT NULL
);

CREATE INDEX IF NOT EXISTS analytics_searches_submitted_at_idx
    ON analytics_searches (submitted_at);

CREATE INDEX IF NOT EXISTS analytics_searches_route_submitted_at_idx
    ON analytics_searches (route, submitted_at);

CREATE TABLE IF NOT EXISTS analytics_served_results (
    search_id uuid NOT NULL REFERENCES analytics_searches (search_id) ON DELETE CASCADE,
    result_group text NOT NULL CHECK (result_group IN ('primary', 'alternatives', 'complements')),
    position integer NOT NULL CHECK (position > 0),
    offer_id text NOT NULL CHECK (char_length(offer_id) BETWEEN 1 AND 256),
    title text NOT NULL,
    PRIMARY KEY (search_id, result_group, position),
    UNIQUE (search_id, result_group, position, offer_id)
);

CREATE TABLE IF NOT EXISTS analytics_events (
    event_id uuid PRIMARY KEY,
    search_id uuid NOT NULL,
    result_group text NOT NULL,
    position integer NOT NULL,
    offer_id text NOT NULL,
    event_type text NOT NULL CHECK (event_type IN ('impression', 'click', 'quote')),
    received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (search_id, result_group, position, offer_id)
        REFERENCES analytics_served_results (search_id, result_group, position, offer_id)
        ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS analytics_events_selected_result_idx
    ON analytics_events (search_id, result_group, position);

CREATE TABLE IF NOT EXISTS analytics_order_links (
    source text NOT NULL CHECK (source IN ('order', 'crm')),
    order_id uuid NOT NULL,
    search_id uuid NOT NULL,
    result_group text NOT NULL,
    position integer NOT NULL,
    offer_id text NOT NULL,
    PRIMARY KEY (source, order_id),
    FOREIGN KEY (search_id, result_group, position, offer_id)
        REFERENCES analytics_served_results (search_id, result_group, position, offer_id)
        ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS analytics_order_links_selected_result_idx
    ON analytics_order_links (search_id, result_group, position);

CREATE TABLE IF NOT EXISTS analytics_order_statuses (
    event_id uuid PRIMARY KEY,
    source text NOT NULL,
    order_id uuid NOT NULL,
    status text NOT NULL CHECK (status IN (
        'pending', 'qualified', 'confirmed', 'paid', 'completed', 'cancelled', 'lost'
    )),
    occurred_at timestamptz NOT NULL,
    received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (source, order_id) REFERENCES analytics_order_links (source, order_id)
        ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS analytics_order_statuses_latest_idx
    ON analytics_order_statuses (source, order_id, occurred_at DESC, received_at DESC, event_id DESC);
