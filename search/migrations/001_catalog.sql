CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE catalog_categories (
    category_id text PRIMARY KEY,
    parent_id text REFERENCES catalog_categories(category_id) DEFERRABLE INITIALLY DEFERRED,
    name text NOT NULL,
    root_id text NOT NULL,
    path text[] NOT NULL
);
CREATE INDEX catalog_categories_root ON catalog_categories(root_id);

CREATE TABLE catalog_offers (
    offer_id text PRIMARY KEY,
    doc_key text NOT NULL,
    family_id text,
    title text NOT NULL,
    title_norm text NOT NULL,
    vendor text NOT NULL,
    vendor_code text,
    vendor_code_norm text,
    category_id text NOT NULL REFERENCES catalog_categories(category_id),
    kind text NOT NULL CHECK (kind IN ('software', 'hardware', 'unknown')),
    available boolean NOT NULL,
    price numeric CHECK (price > 0),
    currency text NOT NULL,
    url text NOT NULL,
    image_url text,
    description text NOT NULL,
    attributes jsonb NOT NULL,
    license_type text,
    duration text,
    platform text
);
CREATE INDEX catalog_offer_doc_available ON catalog_offers(doc_key, available, offer_id);
CREATE INDEX catalog_offer_code ON catalog_offers(vendor_code_norm) WHERE vendor_code_norm IS NOT NULL;
CREATE INDEX catalog_offer_category ON catalog_offers(category_id, available);

CREATE TABLE search_documents (
    doc_key text PRIMARY KEY,
    title text NOT NULL,
    title_norm text NOT NULL,
    vendor text NOT NULL,
    category_id text NOT NULL REFERENCES catalog_categories(category_id),
    category_text text NOT NULL,
    kind text NOT NULL,
    document_text text NOT NULL,
    has_available boolean NOT NULL,
    text_hash text NOT NULL,
    fts_ru tsvector GENERATED ALWAYS AS (
        setweight(to_tsvector('pg_catalog.russian', title), 'A') ||
        setweight(to_tsvector('pg_catalog.russian', vendor), 'A') ||
        setweight(to_tsvector('pg_catalog.russian', category_text), 'B') ||
        setweight(to_tsvector('pg_catalog.russian', document_text), 'C')
    ) STORED,
    fts_simple tsvector GENERATED ALWAYS AS (
        setweight(to_tsvector('pg_catalog.simple', title), 'A') ||
        setweight(to_tsvector('pg_catalog.simple', vendor), 'A') ||
        setweight(to_tsvector('pg_catalog.simple', category_text), 'B') ||
        setweight(to_tsvector('pg_catalog.simple', document_text), 'C')
    ) STORED
);
CREATE INDEX search_documents_russian ON search_documents USING gin(fts_ru);
CREATE INDEX search_documents_simple ON search_documents USING gin(fts_simple);
CREATE INDEX search_documents_trigram ON search_documents USING gin(title_norm gin_trgm_ops);
CREATE INDEX search_documents_category ON search_documents(category_id, has_available);

CREATE TABLE search_vectors (
    doc_key text NOT NULL REFERENCES search_documents(doc_key) ON DELETE CASCADE,
    model_id text NOT NULL,
    text_hash text NOT NULL,
    embedding vector(384) NOT NULL,
    PRIMARY KEY (doc_key, model_id)
);
CREATE INDEX search_vectors_model ON search_vectors(model_id);

CREATE TABLE catalog_snapshots (
    sha256 text PRIMARY KEY,
    source_date text,
    imported_at timestamptz NOT NULL DEFAULT now(),
    offer_count integer NOT NULL,
    category_count integer NOT NULL
);
