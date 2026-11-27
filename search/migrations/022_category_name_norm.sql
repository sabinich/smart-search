-- Cheap expression index carried over from the retired demo database.
-- Category lookup filters on replace(lower(name),'ё','е') ~ 'prefix';
-- text_pattern_ops lets a btree serve that anchored condition.
CREATE INDEX IF NOT EXISTS catalog_categories_name_norm_idx
    ON catalog_categories (replace(lower(name), 'ё', 'е') text_pattern_ops);
