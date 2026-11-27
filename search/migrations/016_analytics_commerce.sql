CREATE TABLE analytics_sales_lines (
    source text NOT NULL CHECK (source ~ '^[a-z0-9][a-z0-9_-]{0,63}$'),
    line_id uuid NOT NULL,
    order_id uuid NOT NULL,
    offer_id text NOT NULL CHECK (char_length(offer_id) BETWEEN 1 AND 256),
    currency text NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    paid_at timestamptz NOT NULL,
    PRIMARY KEY (source, line_id)
);

CREATE INDEX analytics_sales_lines_period ON analytics_sales_lines (paid_at);
CREATE INDEX analytics_sales_lines_offer_period ON analytics_sales_lines (offer_id, paid_at);

CREATE TABLE analytics_sales_line_events (
    event_id uuid PRIMARY KEY,
    source text NOT NULL,
    line_id uuid NOT NULL,
    occurred_at timestamptz NOT NULL,
    received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    status text NOT NULL CHECK (status IN ('paid', 'partially_refunded', 'refunded', 'cancelled')),
    net_units integer CHECK (net_units BETWEEN 0 AND 1000000000),
    net_revenue numeric(18,6) CHECK (net_revenue >= 0 AND net_revenue < 1000000000000),
    CHECK (status IN ('paid', 'partially_refunded') OR (coalesce(net_units, 0) = 0 AND coalesce(net_revenue, 0) = 0)),
    FOREIGN KEY (source, line_id) REFERENCES analytics_sales_lines (source, line_id) ON DELETE CASCADE
);

CREATE INDEX analytics_sales_line_events_latest ON analytics_sales_line_events
    (source, line_id, occurred_at DESC, received_at DESC, event_id DESC);

CREATE TABLE analytics_review_subjects (
    source text NOT NULL CHECK (source ~ '^[a-z0-9][a-z0-9_-]{0,63}$'),
    review_id uuid NOT NULL,
    offer_id text NOT NULL CHECK (char_length(offer_id) BETWEEN 1 AND 256),
    reviewed_at timestamptz NOT NULL,
    PRIMARY KEY (source, review_id)
);

CREATE INDEX analytics_review_subjects_period ON analytics_review_subjects (reviewed_at);
CREATE INDEX analytics_review_subjects_offer_period ON analytics_review_subjects (offer_id, reviewed_at);

CREATE TABLE analytics_review_events (
    event_id uuid PRIMARY KEY,
    source text NOT NULL,
    review_id uuid NOT NULL,
    occurred_at timestamptz NOT NULL,
    received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    published boolean NOT NULL,
    verified_purchase boolean NOT NULL,
    rating smallint CHECK (rating BETWEEN 1 AND 5),
    CHECK (NOT published OR rating IS NOT NULL),
    FOREIGN KEY (source, review_id) REFERENCES analytics_review_subjects (source, review_id) ON DELETE CASCADE
);

CREATE INDEX analytics_review_events_latest ON analytics_review_events
    (source, review_id, occurred_at DESC, received_at DESC, event_id DESC);
