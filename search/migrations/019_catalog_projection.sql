-- Existing rows acquire evidence only when the original feed is imported again.
ALTER TABLE catalog_offers
    ADD COLUMN index_description text NOT NULL DEFAULT '',
    ADD COLUMN purchase_terms jsonb NOT NULL DEFAULT '{}',
    ADD COLUMN raw_attributes jsonb,
    ADD COLUMN attribute_units jsonb NOT NULL DEFAULT '{}',
    ADD COLUMN quality_status text,
    ADD COLUMN quality_details jsonb NOT NULL DEFAULT '{}';

COMMENT ON COLUMN catalog_offers.raw_attributes IS
    'Original named XML param values, in order. NULL means identical to attributes.';
COMMENT ON COLUMN catalog_offers.attribute_units IS
    'XML units parallel to the original values. A missing name means all its units were absent.';
COMMENT ON COLUMN catalog_offers.quality_status IS
    'Overall reconcile status. NULL identifies an offer awaiting its first projected import.';
COMMENT ON COLUMN catalog_offers.quality_details IS
    'Sparse reconcile evidence: claims, warnings, blocked_fields, storage_class, capacity_status, nominal_capacity_gb and search_title when applicable.';
