\pset format unaligned
SELECT 'NORM|' || search.normalize_query('Здравствуйте! Подскажите, пожалуйста, где купить КриптоПро 5.0 для 10 компьютеров?');
SELECT 'NORM|' || search.normalize_query('не хочу пиратить и без подписки');
SELECT 'NORM|' || search.normalize_query('1С 8.3.27 Office 2021 5.0 на 5 пк');
SELECT 'NORM|' || search.normalize_query('где купить');
SELECT 'NORM|' || search.normalize_query('не');
SELECT 'NORM|' || search.normalize_query('office 2021');
SELECT 'NORM|' || search.normalize_query('закон о КИИ 187-ФЗ');
SELECT 'EXP|' || coalesce(string_agg(DISTINCT expanded, ','), '<empty>') FROM search.expand_query('криптопро 5.0 есд');
SELECT 'EXP|' || coalesce(string_agg(DISTINCT expanded, ','), '<empty>') FROM search.expand_query('office 2021 лицензия');
