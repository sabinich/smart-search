import csv, pathlib, subprocess

root = pathlib.Path('/Users/sabinich/.hermes/cache/scratch/smart-search')
old_sql = subprocess.check_output(
    ['git', 'show', 'HEAD:ansible/postgres/files/sql/normalization.sql'], cwd=root
).decode().replace('search.', 'search_old.')

queries = [r['query'] for r in csv.DictReader(open(root / 'research/query-patterns/corpus.csv'))]
def lit(s):
    return "'" + s.replace("'", "''") + "'"

parts = [
    '\\pset format unaligned',
    'DROP SCHEMA IF EXISTS search_old CASCADE;',
    'CREATE SCHEMA search_old;',
    'CREATE TABLE search_old.synonyms AS SELECT * FROM search.synonyms;',
    old_sql,
    'DROP TABLE IF EXISTS probe_queries;',
    'CREATE TABLE probe_queries (id serial PRIMARY KEY, q text NOT NULL);',
    'INSERT INTO probe_queries(q) VALUES\n' + ',\n'.join(f'({lit(q)})' for q in queries) + ';',
    '''
\echo 'TOKENS'
SELECT 'TOKENS|old=' || round(avg(array_length(string_to_array(search_old.normalize_query(q), ' '), 1)), 2)
       || '|new=' || round(avg(array_length(string_to_array(search.normalize_query(q), ' '), 1)), 2)
FROM probe_queries;
SELECT 'EMPTY|old=' || count(*) FILTER (WHERE btrim(search_old.normalize_query(q)) = '')
       || '|new=' || count(*) FILTER (WHERE btrim(search.normalize_query(q)) = '')
FROM probe_queries;
\echo 'EXPANSIONS'
WITH o AS (SELECT p.id, count(*) AS c FROM probe_queries p, search_old.expand_query(p.q) e GROUP BY p.id),
     n AS (SELECT p.id, count(*) AS c FROM probe_queries p, search.expand_query(p.q) e GROUP BY p.id),
     c AS (SELECT p.id, coalesce(o.c,0) AS old, coalesce(n.c,0) AS new
           FROM probe_queries p LEFT JOIN o ON o.id=p.id LEFT JOIN n ON n.id=p.id)
SELECT 'EXP|total_old=' || sum(old) || '|total_new=' || sum(new)
       || '|queries_lost=' || count(*) FILTER (WHERE new < old)
       || '|queries_gained=' || count(*) FILTER (WHERE new > old) FROM c;
\echo 'SAMPLE_LOSSES'
WITH o AS (SELECT DISTINCT p.id, e.expanded FROM probe_queries p, search_old.expand_query(p.q) e),
     n AS (SELECT DISTINCT p.id, e.expanded FROM probe_queries p, search.expand_query(p.q) e),
     lost AS (SELECT o.id, o.expanded FROM o LEFT JOIN n ON n.id=o.id AND n.expanded=o.expanded
              WHERE n.id IS NULL)
SELECT 'LOSS|' || left(q.q, 90) || '|' || l.expanded
FROM lost l JOIN probe_queries q ON q.id=l.id LIMIT 25;
''',
]
(root / 'compare_norm.sql').write_text('\n'.join(parts))
print('wrote', root / 'compare_norm.sql', 'queries', len(queries))
