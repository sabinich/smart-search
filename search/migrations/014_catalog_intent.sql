-- Searchable category labels with inventory coverage from the same catalogue snapshot.
CREATE MATERIALIZED VIEW catalog_query_categories AS
WITH inventory AS (
    SELECT category_id, kind, bool_or(available) AS has_available,
           bool_or(NOT available) AS has_unavailable
    FROM catalog_offers WHERE kind IN ('software','hardware') GROUP BY category_id,kind
)
SELECT c.category_id,c.name,i.kind,i.has_available,i.has_unavailable,
       trim(piece.label) AS label, replace(lower(trim(piece.label)),'ё','е') AS label_norm,
       tsvector_to_array(to_tsvector('pg_catalog.russian',trim(piece.label))) AS lexemes
FROM inventory i JOIN catalog_categories c USING (category_id)
CROSS JOIN LATERAL (
    SELECT c.name AS label
    UNION SELECT component FROM regexp_split_to_table(c.name, '[,;/]') AS component
) piece
WHERE cardinality(c.path) BETWEEN 2 AND 3 AND length(trim(piece.label)) BETWEEN 3 AND 72;

CREATE INDEX catalog_query_categories_scope ON catalog_query_categories (kind, category_id);
