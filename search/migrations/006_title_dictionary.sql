CREATE TABLE catalog_title_terms (
    term text PRIMARY KEY,
    document_count integer NOT NULL
);
CREATE INDEX catalog_title_terms_trigram ON catalog_title_terms USING gin(term gin_trgm_ops);

CREATE FUNCTION refresh_catalog_title_terms() RETURNS void LANGUAGE SQL AS $$
    DELETE FROM catalog_title_terms;
    INSERT INTO catalog_title_terms(term,document_count)
    SELECT term,count(DISTINCT doc_key)
    FROM search_documents
    CROSS JOIN LATERAL regexp_split_to_table(title_norm, '[^[:alnum:]]+') AS words(term)
    WHERE length(term) BETWEEN 3 AND 32 AND term ~ '^[[:alpha:]]+$'
    GROUP BY term;
$$;

SELECT refresh_catalog_title_terms();
