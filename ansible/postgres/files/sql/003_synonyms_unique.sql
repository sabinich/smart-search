-- Idempotency for synonym fixtures
CREATE UNIQUE INDEX IF NOT EXISTS synonyms_unique_idx
  ON search.synonyms (kind, coalesce(group_id, 0), src, coalesce(dst, ''));
