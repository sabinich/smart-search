ALTER TABLE recommendation_verified_edges
    ADD COLUMN source_vendor_code text CHECK (source_vendor_code IS NULL OR source_kind = 'offer'),
    ADD COLUMN target_vendor_code text CHECK (target_vendor_code IS NULL OR target_kind = 'offer');

-- Vendor codes protect the seed if either catalog ID is reassigned in a later feed.
INSERT INTO recommendation_verified_edges
    (source_kind, source_id, relation, target_kind, target_id, version, reason, source_url, verified_on,
     source_vendor_code, target_vendor_code)
VALUES
    ('offer', '233412', 'compatible_with', 'offer', '233405',
     'CRS326-24G-2S+RM / S+85DLC03D, 10G SFP+',
     'MikroTik указывает этот модуль в таблице совместимости коммутатора. Для оптической линии 10 Гбит/с проверьте мультимодовое волокно, разъём LC и оборудование на другом конце.',
     'https://help.mikrotik.com/docs/spaces/ROS/pages/220233794/MikroTik%20wired%20interface%20compatibility',
     DATE '2026-11-26', 'CRS326-24G-2S+RM', 'S+85DLC03D')
ON CONFLICT (source_kind, source_id, relation, target_kind, target_id) DO NOTHING;
