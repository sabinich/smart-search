-- Query normalization and synonym expansion for the demo orchestrator
--
-- Three cheap improvements from research/query-patterns/architecture-notes.md:
--   1. stop words are removed from the token stream;
--   2. build numbers of dotted versions are cut (8.3.27 -> 8.3); years stay;
--      short versions (5.0) and negation words are preserved;
--   3. search.synonyms gets an expression index on lower(src) (see 002_schema.sql).
--
-- normalize_raw() keeps the original behaviour and is used by expand_query()
-- for multi-word synonym substrings. Removing stop words from that raw text
-- would break 101 existing synonyms such as "закон о КИИ" or "Office для Mac".
CREATE OR REPLACE FUNCTION search.normalize_raw(q text)
RETURNS text LANGUAGE sql IMMUTABLE AS $$
  SELECT btrim(regexp_replace(replace(lower(q), 'ё', 'е'), '[^[:alnum:][:space:]:.]+', ' ', 'g'));
$$;

-- Bare years (2021, 2024) are NOT removed: Office 2021 and Office 2024 are
-- different SKUs. Only build numbers of dotted versions are cut:
-- 8.3.18.1334 -> 8.3, while 5.0 and 7.7 stay as they are.
CREATE OR REPLACE FUNCTION search.normalize_query(q text)
RETURNS text LANGUAGE sql IMMUTABLE AS $$
  WITH cleaned AS (
    SELECT search.normalize_raw(q) AS c
  ),
  unversioned AS (
    SELECT regexp_replace(c, '\m(\d{1,4})\.(\d{1,4})(?:\.\d{1,4})+\M', '\1.\2', 'g') AS c
    FROM cleaned
  ),
  stopped AS (
    SELECT c AS raw,
           regexp_replace(
      c,
      '\m(?:здравствуйте|добрый|день|пожалуйста|подскажите|подскажи|спасибо|благодарю|'
      || 'помогите|помоги|ребята|коллеги|где|можно|какой|какая|какое|какие|какую|каком|'
      || 'что|чего|как|когда|сколько|почему|зачем|ли|же|бы|для|на|в|во|с|со|из|к|у|от|'
      || 'до|про|о|об|по|при|за|а|но|и|или|да|хочу|хотел|нужен|нужна|нужно|'
      || 'нужны|ищу|подобрать|подберите|посоветуйте|рекомендуйте|выбрать|выберите|'
      || 'есть|это|этот|та|те|так|уже|еще|очень|просто|мне|мы|нам|вы|вас|он|она|они|'
      || 'его|ее|их|однако|поэтому|итоге)\M',
      ' ', 'g') AS c
    FROM unversioned
  ),
  squeezed AS (
    SELECT btrim(regexp_replace(raw, '\s+', ' ', 'g')) AS raw,
           btrim(regexp_replace(c, '\s+', ' ', 'g')) AS c
    FROM stopped
  )
  -- For one-token queries keep the raw form: aggressive trimming can destroy
  -- a short synonym such as "где купить" or leave a bare "не".
  SELECT CASE WHEN c = '' OR array_length(string_to_array(c, ' '), 1) < 2
              THEN raw ELSE c END
  FROM squeezed;
$$;

CREATE OR REPLACE FUNCTION search.expand_query(q text)
RETURNS TABLE(expanded text, src_kind text, group_id integer)
LANGUAGE sql STABLE AS $$
  WITH norm AS (
    SELECT search.normalize_raw(q) AS nq_raw,
           search.normalize_query(q) AS nq_tokens
  ),
  tokens AS (
    SELECT btrim(t) AS tok
    FROM regexp_split_to_table((SELECT nq_tokens FROM norm), '\s+') AS t
    WHERE btrim(t) <> ''
  ),
  matched AS (
    SELECT DISTINCT s.kind, s.group_id, s.src, s.dst
    FROM search.synonyms s, tokens
    -- This exact form uses the expression index on lower(src).
    WHERE lower(s.src) = tokens.tok
       OR (position(' ' in lower(s.src)) > 0
           AND char_length(s.src) >= 5
           AND (SELECT nq_raw FROM norm) LIKE '%' || lower(s.src) || '%')
  )
  SELECT DISTINCT coalesce(g.src, m.dst, m.src) AS expanded,
                  m.kind AS src_kind,
                  m.group_id
  FROM matched m
  LEFT JOIN search.synonyms g ON g.kind = 'group' AND g.group_id = m.group_id
  WHERE coalesce(g.src, m.dst, m.src) IS NOT NULL;
$$;
