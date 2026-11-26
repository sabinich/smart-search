\pset format unaligned
SELECT 'CHECK|PRODUCTS|' || count(*) FROM catalog.products;
SELECT 'NORM|' || search.normalize_query('КриптоПро 5.0 ЕСД!');
\echo 'EXPANSIONS'
SELECT 'EXP|криптопро 5.0 есд|' || string_agg(DISTINCT expanded, ',' ORDER BY expanded)
FROM search.expand_query('криптопро 5.0 есд');
SELECT 'EXP|ут 11 проф|' || string_agg(DISTINCT expanded, ',' ORDER BY expanded)
FROM search.expand_query('ут 11 проф');
SELECT 'EXP|импортозамещение ос|' || string_agg(DISTINCT expanded, ',' ORDER BY expanded)
FROM search.expand_query('импортозамещение ос');
\echo 'LEXICAL'
WITH q AS (SELECT plainto_tsquery('russian', 'криптопро') AS tsq)
SELECT 'LEX|' || p.sku || '|' || round(ts_rank_cd(p.search_tsv, q.tsq)::numeric, 5)
FROM catalog.products p, q WHERE p.search_tsv @@ q.tsq ORDER BY ts_rank_cd(p.search_tsv, q.tsq) DESC;
\echo 'VECTOR AND RRF'
WITH query AS (
  SELECT (SELECT embedding FROM catalog.products WHERE sku='CPRO-50-ESD') AS emb,
         plainto_tsquery('russian', 'криптопро') AS tsq
),
lex AS (
  SELECT p.sku, row_number() OVER (ORDER BY ts_rank_cd(p.search_tsv, query.tsq) DESC) AS r
  FROM catalog.products p, query WHERE p.search_tsv @@ query.tsq LIMIT 10
),
sem AS (
  SELECT p.sku, row_number() OVER (ORDER BY p.embedding <=> query.emb) AS r
  FROM catalog.products p, query ORDER BY p.embedding <=> query.emb LIMIT 10
)
SELECT 'RRF|' || coalesce(l.sku, s.sku) || '|' ||
       round((coalesce(1.0/(60+l.r),0) + coalesce(1.0/(60+s.r),0))::numeric, 6)
FROM lex l FULL JOIN sem s ON l.sku = s.sku
ORDER BY (coalesce(1.0/(60+l.r),0) + coalesce(1.0/(60+s.r),0)) DESC LIMIT 10;
