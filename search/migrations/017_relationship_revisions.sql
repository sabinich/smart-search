CREATE TABLE recommendation_relationship_revisions (
    source_kind text NOT NULL CHECK (source_kind IN ('offer', 'family')),
    source_id text NOT NULL CHECK (btrim(source_id) <> ''),
    relation text NOT NULL CHECK (relation IN ('compatible_with', 'complements', 'topical')),
    target_kind text NOT NULL CHECK (target_kind IN ('offer', 'family')),
    target_id text NOT NULL CHECK (btrim(target_id) <> ''),
    source text NOT NULL CHECK (source ~ '^[a-z0-9][a-z0-9_-]{0,63}$'),
    review_status text NOT NULL CHECK (review_status IN ('verified', 'withdrawn')),
    reviewed_at timestamptz NOT NULL,
    reviewed_by text NOT NULL CHECK (btrim(reviewed_by) <> ''),
    source_ref text NOT NULL CHECK (btrim(source_ref) <> ''),
    source_url text NOT NULL CHECK (source_url ~ '^https://[a-zA-Z0-9.-]+([/?#][^[:space:]]*)?$'),
    version text NOT NULL CHECK (btrim(version) <> ''),
    reason text NOT NULL CHECK (btrim(reason) <> ''),
    expires_on date CHECK (expires_on IS NULL OR (
        review_status = 'verified' AND expires_on > (reviewed_at AT TIME ZONE 'UTC')::date
    )),
    source_vendor text,
    source_vendor_code text,
    target_vendor text,
    target_vendor_code text,
    catalog_sha256 text NOT NULL CHECK (catalog_sha256 ~ '^[a-f0-9]{64}$'),
    plan_sha256 text NOT NULL CHECK (plan_sha256 ~ '^[a-f0-9]{64}$'),
    published_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (source_kind, source_id, relation, target_kind, target_id, reviewed_at),
    CHECK ((source_kind, source_id) <> (target_kind, target_id)),
    CHECK (relation = 'topical' OR (source_kind = 'offer' AND target_kind = 'offer'))
);

CREATE VIEW recommendation_relationship_current AS
SELECT DISTINCT ON (source_kind, source_id, relation, target_kind, target_id) *
FROM recommendation_relationship_revisions
ORDER BY source_kind, source_id, relation, target_kind, target_id, reviewed_at DESC;

CREATE VIEW recommendation_published_edges AS
SELECT e.source_kind, e.source_id, e.relation, e.target_kind, e.target_id,
       e.version, e.reason, e.source_url, e.verified_on,
       NULL::text AS source_vendor, e.source_vendor_code,
       NULL::text AS target_vendor, e.target_vendor_code
FROM recommendation_verified_edges AS e
WHERE NOT EXISTS (
    SELECT 1 FROM recommendation_relationship_revisions AS r
    WHERE (r.source_kind, r.source_id, r.relation, r.target_kind, r.target_id) =
          (e.source_kind, e.source_id, e.relation, e.target_kind, e.target_id)
)

UNION ALL

SELECT source_kind, source_id, relation, target_kind, target_id, version, reason, source_url,
       (reviewed_at AT TIME ZONE 'UTC')::date AS verified_on,
       source_vendor, source_vendor_code, target_vendor, target_vendor_code
FROM recommendation_relationship_current
WHERE review_status = 'verified' AND reviewed_at <= statement_timestamp()
  AND (expires_on IS NULL OR expires_on > (statement_timestamp() AT TIME ZONE 'UTC')::date);
