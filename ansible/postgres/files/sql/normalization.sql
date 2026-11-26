-- Query normalization and synonym expansion for the demo orchestrator
CREATE OR REPLACE FUNCTION search.normalize_query(q text)
RETURNS text LANGUAGE sql IMMUTABLE AS $$
  SELECT btrim(regexp_replace(replace(lower(q), 'ё', 'е'), '[^[:alnum:][:space:]:.]+', ' ', 'g'));
$$;

CREATE OR REPLACE FUNCTION search.expand_query(q text)
RETURNS TABLE(expanded text, src_kind text, group_id integer)
LANGUAGE sql STABLE AS $$
  WITH norm AS (SELECT search.normalize_query(q) AS nq),
  tokens AS (
    SELECT btrim(t) AS tok
    FROM regexp_split_to_table((SELECT nq FROM norm), '\s+') AS t
    WHERE btrim(t) <> ''
  ),
  matched AS (
    SELECT DISTINCT s.kind, s.group_id, s.src, s.dst
    FROM search.synonyms s, tokens
    WHERE lower(s.src) = tokens.tok
       OR (position(' ' in lower(s.src)) > 0
           AND char_length(s.src) >= 5
           AND (SELECT nq FROM norm) LIKE '%' || lower(s.src) || '%')
  )
  SELECT DISTINCT coalesce(g.src, m.dst, m.src) AS expanded,
                  m.kind AS src_kind,
                  m.group_id
  FROM matched m
  LEFT JOIN search.synonyms g ON g.kind = 'group' AND g.group_id = m.group_id
  WHERE coalesce(g.src, m.dst, m.src) IS NOT NULL;
$$;
