CREATE OR REPLACE VIEW recommendation_structural_edges AS
SELECT 'category'::text AS source_kind, category_id AS source_id,
       'parent_category'::text AS relation, 'category'::text AS target_kind,
       parent_id AS target_id, NULL::text AS attribute_name
FROM catalog_categories
WHERE NULLIF(parent_id, '') IS NOT NULL

UNION ALL

SELECT 'offer', o.offer_id, edge.relation, edge.target_kind, edge.target_id, NULL
FROM catalog_offers AS o
CROSS JOIN LATERAL (VALUES
    ('in_family', 'family', o.family_id),
    ('of_vendor', 'vendor', btrim(o.vendor)),
    ('in_category', 'category', o.category_id)
) AS edge(relation, target_kind, target_id)
WHERE NULLIF(edge.target_id, '') IS NOT NULL

UNION ALL

SELECT 'offer', o.offer_id, 'has_attribute', 'attribute', attr.value, attr.name
FROM catalog_offers AS o
CROSS JOIN LATERAL (
    SELECT DISTINCT btrim(named.name) AS name, btrim(named.value) AS value
    FROM (
        VALUES ('license_type', o.license_type), ('duration', o.duration), ('platform', o.platform)

        UNION ALL

        SELECT raw.key, item.value #>> '{}'
        FROM jsonb_each(CASE jsonb_typeof(o.attributes)
            WHEN 'object' THEN o.attributes ELSE '{}'::jsonb END) AS raw
        CROSS JOIN LATERAL jsonb_array_elements(CASE jsonb_typeof(raw.value)
            WHEN 'array' THEN raw.value ELSE jsonb_build_array(raw.value) END) AS item(value)
        WHERE jsonb_typeof(item.value) IN ('string', 'number', 'boolean')
    ) AS named(name, value)
    WHERE btrim(named.name) <> '' AND lower(btrim(named.value)) NOT IN (
        '', '-', '—', 'n/a', 'unknown', 'другое или отсутствует', 'не определено', 'не указано'
    )
) AS attr;

CREATE TABLE IF NOT EXISTS recommendation_verified_edges (
    source_kind text NOT NULL CHECK (source_kind IN ('offer', 'family')),
    source_id text NOT NULL CHECK (btrim(source_id) <> ''),
    relation text NOT NULL CHECK (relation IN ('compatible_with', 'complements', 'topical')),
    target_kind text NOT NULL CHECK (target_kind IN ('offer', 'family')),
    target_id text NOT NULL CHECK (btrim(target_id) <> ''),
    version text NOT NULL CHECK (btrim(version) <> ''),
    reason text NOT NULL CHECK (btrim(reason) <> ''),
    source_url text NOT NULL CHECK (source_url ~ '^https://[a-zA-Z0-9.-]+([/?#][^[:space:]]*)?$'),
    verified_on date NOT NULL,
    PRIMARY KEY (source_kind, source_id, relation, target_kind, target_id),
    CHECK ((source_kind, source_id) <> (target_kind, target_id)),
    CHECK (relation = 'topical' OR (source_kind = 'offer' AND target_kind = 'offer'))
);

CREATE INDEX IF NOT EXISTS recommendation_available_offer_doc_idx
    ON catalog_offers (doc_key, family_id) WHERE available IS TRUE;

-- Reviewed family topics. Runtime resolves the endpoints against the current catalog.
INSERT INTO recommendation_verified_edges
    (source_kind, source_id, relation, target_kind, target_id, version, reason, source_url, verified_on)
VALUES
    ('family', '121231', 'topical', 'family', '173615',
     'Кибер Бэкап 17.3, агент Linux / Astra Linux SE 1.6–1.8.0',
     'Резервное копирование Astra Linux. В руководстве есть требования к агенту Linux. Перед выбором лицензии проверьте редакцию, версию ОС и состав компонентов.',
     'https://docs.cyberprotect.ru/ru-RU/CyberBackup/17.3/CyberBackup_userguide_ru-RU.pdf',
     DATE '2026-11-26'),
    ('family', '121231', 'topical', 'family', '22268',
     'КриптоПро CSP 5.0, 5.0 R2 и 5.0 R3 / Astra Linux по таблице платформ',
     'Криптография и электронная подпись для среды Astra Linux. Проверьте версию CSP, архитектуру и тип лицензии по документации производителя.',
     'https://cryptopro.ru/products/csp/compare', DATE '2026-11-26'),
    ('family', '121231', 'topical', 'family', '46421',
     'Сканер-ВС 7 / Astra Linux SE 1.6, 1.7 и 1.8 на странице продукта',
     'Анализ защищённости инфраструктуры с Astra Linux. Проверьте версию ОС, редакцию сканера и условия эксплуатации выбранной лицензии.',
     'https://npo-echelon.ru/scaner_vs/', DATE '2026-11-26')
ON CONFLICT (source_kind, source_id, relation, target_kind, target_id) DO NOTHING;
