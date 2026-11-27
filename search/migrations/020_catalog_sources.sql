CREATE TABLE catalog_sources (
    source_key text PRIMARY KEY CHECK (source_key ~ '^[a-z][a-z0-9_-]{0,31}$'),
    current_import_id bigint,
    vector_fields jsonb
);

CREATE TABLE catalog_source_imports (
    import_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_key text NOT NULL REFERENCES catalog_sources(source_key),
    sha256 text NOT NULL,
    mode text NOT NULL CHECK (mode IN ('snapshot', 'upsert')),
    source_date text,
    imported_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    offer_count integer NOT NULL,
    category_count integer NOT NULL,
    UNIQUE (source_key, import_id)
);

ALTER TABLE catalog_sources ADD CONSTRAINT catalog_sources_current_import
    FOREIGN KEY (source_key, current_import_id) REFERENCES catalog_source_imports(source_key, import_id);

-- Keep reservations even after a snapshot drops an entity.
CREATE TABLE catalog_source_ids (
    source_key text NOT NULL REFERENCES catalog_sources(source_key),
    entity_kind text NOT NULL CHECK (entity_kind IN ('offer', 'category', 'family')),
    local_id text NOT NULL,
    public_id text NOT NULL,
    PRIMARY KEY (source_key, entity_kind, local_id),
    UNIQUE (entity_kind, public_id)
);

INSERT INTO catalog_sources(source_key) VALUES ('softline');
INSERT INTO catalog_source_imports(source_key, sha256, mode, source_date, imported_at, offer_count, category_count)
SELECT 'softline', sha256, 'snapshot', source_date, imported_at, offer_count, category_count
FROM catalog_snapshots ORDER BY imported_at, sha256;

UPDATE catalog_sources SET current_import_id=(
    SELECT import_id FROM catalog_source_imports ORDER BY imported_at DESC, sha256 DESC LIMIT 1
) WHERE source_key='softline';

-- Reserve legacy IDs before taking exclusive locks on either live table.
INSERT INTO catalog_source_ids(source_key, entity_kind, local_id, public_id)
SELECT 'softline', 'category', category_id, category_id FROM catalog_categories
UNION ALL SELECT 'softline', 'offer', offer_id, offer_id FROM catalog_offers
UNION ALL SELECT 'softline', 'family', family_id, family_id FROM catalog_offers
          WHERE family_id IS NOT NULL GROUP BY family_id;

-- A storefront query can read these two tables in either order. Never
-- queue for the second exclusive lock while holding the first.
DO $$
BEGIN
    FOR attempt IN 1..20 LOOP
        BEGIN
            LOCK TABLE catalog_offers, catalog_categories IN ACCESS EXCLUSIVE MODE NOWAIT;
            RETURN;
        EXCEPTION WHEN lock_not_available THEN
            IF attempt = 20 THEN
                RAISE;
            END IF;
        END;
        PERFORM pg_sleep(0.01 + random() * 0.02);
    END LOOP;
END
$$;

ALTER TABLE catalog_categories
    ADD COLUMN source_key text NOT NULL DEFAULT 'softline' REFERENCES catalog_sources(source_key),
    ADD COLUMN local_category_id text,
    ADD UNIQUE (source_key, category_id),
    ADD CONSTRAINT catalog_categories_local_source_id
        CHECK (source_key='softline' OR local_category_id IS NOT NULL) NOT VALID;
ALTER TABLE catalog_categories ADD CONSTRAINT catalog_categories_source_parent
    FOREIGN KEY (source_key, parent_id) REFERENCES catalog_categories(source_key, category_id)
    DEFERRABLE INITIALLY DEFERRED NOT VALID;

-- A constant default uses PostgreSQL's fast ADD COLUMN path. Removing the
-- default keeps the synthesized value for old tuples and leaves new rows explicit.
DO $$
DECLARE legacy_origin bigint;
BEGIN
    SELECT current_import_id INTO legacy_origin FROM catalog_sources WHERE source_key='softline';
    EXECUTE format('ALTER TABLE catalog_offers
        ADD COLUMN source_key text NOT NULL DEFAULT ''softline'',
        ADD COLUMN local_offer_id text,
        ADD COLUMN local_family_id text,
        ADD COLUMN origin_import_id bigint DEFAULT %L', legacy_origin);
END
$$;

ALTER TABLE catalog_offers
    ALTER COLUMN origin_import_id DROP DEFAULT,
    ADD CONSTRAINT catalog_offers_source_fk FOREIGN KEY (source_key)
        REFERENCES catalog_sources(source_key) NOT VALID,
    ADD CONSTRAINT catalog_offers_source_identity
        CHECK (source_key='softline' OR (local_offer_id IS NOT NULL AND (family_id IS NULL) = (local_family_id IS NULL))) NOT VALID,
    ADD CONSTRAINT catalog_offers_source_origin FOREIGN KEY (source_key, origin_import_id)
        REFERENCES catalog_source_imports(source_key, import_id) NOT VALID,
    ADD CONSTRAINT catalog_offers_source_category FOREIGN KEY (source_key, category_id)
        REFERENCES catalog_categories(source_key, category_id) NOT VALID;

COMMENT ON COLUMN catalog_sources.current_import_id IS
    'Latest successful import of this source, including a no-op or a partial feed.';
COMMENT ON COLUMN catalog_offers.origin_import_id IS
    'Source import that last supplied changed offer data. Backfilled to the latest known legacy snapshot.';
