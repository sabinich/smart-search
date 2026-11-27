\pset format unaligned
SELECT 'COUNTS|' || (SELECT count(*) FROM catalog.products) || ':' || (SELECT count(*) FROM search.synonyms);
\echo 'NORMALIZATION'
SELECT 'NORM|' || search.normalize_query('Здравствуйте! Подскажите, пожалуйста, где купить КриптоПро 5.0 для 10 компьютеров?');
SELECT 'NORM|' || search.normalize_query('не хочу пиратить и без подписки');
SELECT 'NORM|' || search.normalize_query('1С 8.3.27 Office 2021 5.0');
SELECT 'NORM|' || search.normalize_query('закон о КИИ 187-ФЗ');
SELECT 'NORM|' || search.normalize_query('купить office 2021 лицензию на 5 пк');
\echo 'EXPANSIONS'
SELECT 'EXP|криптопро 5.0 есд|' || coalesce(string_agg(DISTINCT expanded, ','), '<empty>') FROM search.expand_query('криптопро 5.0 есд');
SELECT 'EXP|где купить 1с официально|' || coalesce(string_agg(DISTINCT expanded, ','), '<empty>') FROM search.expand_query('где купить 1с официально');
SELECT 'EXP|закон о КИИ|' || coalesce(string_agg(DISTINCT expanded, ','), '<empty>') FROM search.expand_query('закон о КИИ');
SELECT 'EXP|office для mac|' || coalesce(string_agg(DISTINCT expanded, ','), '<empty>') FROM search.expand_query('office для mac');
\echo 'INDEXES'
SELECT 'IDX|' || indexname FROM pg_indexes WHERE schemaname='search' AND tablename='synonyms';
