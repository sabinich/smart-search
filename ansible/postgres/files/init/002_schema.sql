CREATE TABLE IF NOT EXISTS catalog.products (
  sku             text PRIMARY KEY,
  title           text NOT NULL,
  brand           text,
  category_path   text,
  license_type    text,
  client_type     text,
  price           numeric,
  stock           integer,
  popularity      real,
  margin_tier     smallint,
  searchable_text text,
  embedding       vector(384)
);

ALTER TABLE catalog.products ADD COLUMN IF NOT EXISTS search_tsv tsvector
GENERATED ALWAYS AS (
  setweight(to_tsvector('russian', coalesce(title, '')), 'A') ||
  setweight(to_tsvector('russian', coalesce(brand, '')), 'B') ||
  setweight(to_tsvector('russian', coalesce(searchable_text, '')), 'C')
) STORED;

CREATE INDEX IF NOT EXISTS products_tsv_idx ON catalog.products USING gin (search_tsv);
CREATE INDEX IF NOT EXISTS products_title_trgm_idx ON catalog.products USING gin (title gin_trgm_ops);
CREATE INDEX IF NOT EXISTS products_embedding_idx ON catalog.products USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS products_facets_idx ON catalog.products (brand, license_type, client_type);

CREATE TABLE IF NOT EXISTS search.synonyms (
  id bigserial PRIMARY KEY,
  kind text CHECK (kind IN ('group', 'one_way')),
  group_id integer,
  src text NOT NULL,
  dst text,
  weight real DEFAULT 0.6
);
-- expand_query() matches tokens with lower(src) = token. Without this index
-- every token scans all 1240 synonym rows.
CREATE INDEX IF NOT EXISTS synonyms_src_lower_idx ON search.synonyms (lower(src));

CREATE TABLE IF NOT EXISTS events.outbox (
  id bigserial PRIMARY KEY,
  event_type text NOT NULL,
  payload jsonb NOT NULL,
  created_at timestamptz DEFAULT now(),
  processed_at timestamptz
);
CREATE INDEX IF NOT EXISTS outbox_unprocessed_idx ON events.outbox (id) WHERE processed_at IS NULL;

CREATE TABLE IF NOT EXISTS analytics.search_events (
  event_id bigserial PRIMARY KEY,
  event_time timestamptz DEFAULT now(),
  query_raw text,
  query_normalized text,
  user_type text,
  zero_results boolean DEFAULT false,
  was_corrected boolean DEFAULT false,
  response_time_ms integer DEFAULT 0,
  total_hits integer DEFAULT 0
);

CREATE TABLE IF NOT EXISTS analytics.search_impressions (
  id bigserial PRIMARY KEY,
  event_id bigint REFERENCES analytics.search_events(event_id),
  sku text,
  position integer,
  score real
);

CREATE TABLE IF NOT EXISTS analytics.search_clicks (
  id bigserial PRIMARY KEY,
  event_id bigint REFERENCES analytics.search_events(event_id),
  sku text,
  position integer,
  dwell_ms integer,
  add_to_cart boolean DEFAULT false
);

CREATE MATERIALIZED VIEW IF NOT EXISTS analytics.daily_search AS
SELECT date_trunc('day', event_time) AS day,
       count(*) AS searches,
       count(*) FILTER (WHERE zero_results) AS zero_searches,
       avg(response_time_ms) AS avg_ms
FROM analytics.search_events
GROUP BY 1;
CREATE UNIQUE INDEX IF NOT EXISTS daily_search_day_idx ON analytics.daily_search (day);
