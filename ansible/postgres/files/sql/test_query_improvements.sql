-- Regression checks for the three cheap search improvements.
-- Run: psql -v ON_ERROR_STOP=1 -f /sql/test_query_improvements.sql
DO $$
DECLARE
  got text;
  hits integer;
BEGIN
  -- Stop words are gone, the intent verb "купить" and the entity remain.
  got := search.normalize_query('Здравствуйте! Подскажите, пожалуйста, где купить КриптоПро 5.0 для 10 компьютеров?');
  IF got <> 'купить криптопро 5.0 10 компьютеров' THEN
    RAISE EXCEPTION 'stop words: expected "купить криптопро 5.0 10 компьютеров", got "%"', got;
  END IF;

  -- Negation is not a stop word.
  got := search.normalize_query('не хочу пиратить и без подписки');
  IF got <> 'не пиратить без подписки' THEN
    RAISE EXCEPTION 'negation: expected "не пиратить без подписки", got "%"', got;
  END IF;

  -- Only build numbers are cut; years are part of a SKU (Office 2021).
  got := search.normalize_query('1С 8.3.27 Office 2021 5.0 на 5 пк');
  IF got <> '1с 8.3 office 2021 5.0 5 пк' THEN
    RAISE EXCEPTION 'version cut: expected "1с 8.3 office 2021 5.0 5 пк", got "%"', got;
  END IF;

  -- A query that collapses to one token keeps its raw form.
  got := search.normalize_query('где купить');
  IF got <> 'где купить' THEN
    RAISE EXCEPTION 'short-query guard: expected "где купить", got "%"', got;
  END IF;

  -- Multi-word synonyms with stop words still match: expand_query() uses
  -- the unfiltered text for substring matching.
  SELECT count(*) INTO hits FROM search.expand_query('где купить 1с официально');
  IF hits = 0 THEN
    RAISE EXCEPTION 'multi-word synonym "где купить 1с официально" was lost';
  END IF;

  SELECT count(*) INTO hits FROM search.expand_query('office для mac');
  IF hits = 0 THEN
    RAISE EXCEPTION 'multi-word synonym "office для mac" was lost';
  END IF;

  -- Exact token lookup still works after removing the version from the query.
  SELECT count(*) INTO hits FROM search.expand_query('криптопро 5.0 есд');
  IF NOT EXISTS (SELECT 1 FROM search.expand_query('криптопро 5.0 есд')
                 WHERE expanded = 'КриптоПро 5.0') THEN
    RAISE EXCEPTION 'exact synonym expansion for КриптоПро was lost';
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_indexes
    WHERE schemaname = 'search' AND tablename = 'synonyms'
      AND indexname = 'synonyms_src_lower_idx'
  ) THEN
    RAISE EXCEPTION 'expression index search.synonyms(lower(src)) is missing';
  END IF;

  RAISE NOTICE 'query improvement checks: OK';
END $$;
