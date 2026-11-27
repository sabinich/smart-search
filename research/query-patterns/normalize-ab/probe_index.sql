\pset format unaligned
\echo 'WITH_INDEX'
EXPLAIN (ANALYZE, COSTS OFF, TIMING OFF, SUMMARY ON)
SELECT s.src FROM search.synonyms s, (VALUES ('криптопро'), ('office'), ('1с')) AS t(tok)
WHERE lower(s.src) = t.tok;
DROP INDEX search.synonyms_src_lower_idx;
\echo 'WITHOUT_INDEX'
EXPLAIN (ANALYZE, COSTS OFF, TIMING OFF, SUMMARY ON)
SELECT s.src FROM search.synonyms s, (VALUES ('криптопро'), ('office'), ('1с')) AS t(tok)
WHERE lower(s.src) = t.tok;
CREATE INDEX synonyms_src_lower_idx ON search.synonyms (lower(src));
ANALYZE search.synonyms;
