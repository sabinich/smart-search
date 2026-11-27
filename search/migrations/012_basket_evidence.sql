CREATE TABLE recommendation_basket_snapshot (
    singleton boolean PRIMARY KEY DEFAULT TRUE CHECK (singleton),
    source text NOT NULL CHECK (source ~ '^[a-z0-9][a-z0-9_-]{0,63}$'),
    fingerprint text NOT NULL CHECK (fingerprint ~ '^[a-f0-9]{64}$'),
    basket_count bigint NOT NULL CHECK (basket_count >= 0),
    mapped_basket_count bigint NOT NULL CHECK (mapped_basket_count BETWEEN 0 AND basket_count),
    unmapped_offer_count bigint NOT NULL CHECK (unmapped_offer_count >= 0),
    min_support bigint NOT NULL CHECK (min_support >= 2),
    min_lift double precision NOT NULL CHECK (min_lift > 1 AND min_lift < 'Infinity'::double precision),
    published_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE recommendation_basket_pairs (
    offer_a text NOT NULL,
    offer_b text NOT NULL,
    support_count bigint NOT NULL CHECK (support_count >= 2),
    count_a bigint NOT NULL CHECK (count_a >= support_count),
    count_b bigint NOT NULL CHECK (count_b >= support_count),
    lift double precision NOT NULL CHECK (lift > 1 AND lift < 'Infinity'::double precision),
    PRIMARY KEY (offer_a, offer_b),
    CHECK (offer_a <> '' AND offer_a COLLATE "C" < offer_b COLLATE "C")
);

CREATE INDEX recommendation_basket_pairs_reverse ON recommendation_basket_pairs (offer_b);
