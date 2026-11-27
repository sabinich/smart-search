CREATE FUNCTION catalog_typo_keys(term text) RETURNS text[] LANGUAGE SQL IMMUTABLE STRICT PARALLEL SAFE AS $$
    SELECT ARRAY[term] || ARRAY(SELECT DISTINCT substr(term,1,n-1) || substr(term,n+1)
                                FROM generate_series(1,length(term)) AS points(n));
$$;
ALTER TABLE catalog_title_terms ADD COLUMN typo_keys text[]
    GENERATED ALWAYS AS (catalog_typo_keys(term)) STORED;
CREATE INDEX catalog_title_terms_deletes ON catalog_title_terms USING gin(typo_keys);

CREATE OR REPLACE FUNCTION refresh_catalog_title_terms() RETURNS void LANGUAGE SQL AS $$
    DELETE FROM catalog_title_terms;
    INSERT INTO catalog_title_terms(term,document_count)
    SELECT term,count(DISTINCT doc_key)
    FROM catalog_offers
    CROSS JOIN LATERAL regexp_split_to_table(title_norm, '[^[:alnum:]]+') AS words(term)
    WHERE length(term) BETWEEN 3 AND 32 AND term ~ '^[[:alpha:]]+$'
    GROUP BY term;
$$;

ALTER TABLE catalog_offers ADD COLUMN title_fts_ru tsvector
    GENERATED ALWAYS AS (to_tsvector('pg_catalog.russian', title_norm)) STORED;
ALTER TABLE catalog_offers ADD COLUMN title_fts_simple tsvector
    GENERATED ALWAYS AS (to_tsvector('pg_catalog.simple', title_norm)) STORED;
CREATE INDEX catalog_offers_title_ru ON catalog_offers USING gin(title_fts_ru);
CREATE INDEX catalog_offers_title_simple ON catalog_offers USING gin(title_fts_simple);
CREATE INDEX catalog_offers_vendor ON catalog_offers(lower(vendor),doc_key);
SELECT refresh_catalog_title_terms();
