# Анализ текущего поиска smart-search

Дата: 2026-11-27. Контекст: PostgreSQL 17 + pgvector + pg_trgm на `forge.sabini.ch` (2 vCPU / 4 GB), приложение поиска ещё не написано. Репозиторий: `/Users/sabinich/.hermes/cache/scratch/smart-search`.

## Что уже есть

- **`search.normalize_query(q text)`** (`normalization.sql`): `lower()` → замена `ё→е` → `regexp_replace('[^[:alnum:][:space:]:.]+', ' ')` → `btrim`. То есть: регистр, ё, пунктуация/эмодзи/спецсимволы → пробел. Всё.
- **`search.expand_query(q text)`** (`normalization.sql`):
  - токенизация по `\s+`;
  - точное совпадение `lower(s.src) = tokens.tok` (однострочные src);
  - подстрока `nq LIKE '%' || lower(s.src) || '%'` для многословных src (длина ≥ 5);
  - возврат `coalesce(g.src, m.dst, m.src)` — для групп: все члены группы, для `one_way`: `dst`.
- **`search.synonyms`**: 1240 строк (1111 group в `synonyms_high.sql`, 113 group в `synonyms_medium.sql`, 16 one_way в `synonyms_high.sql`). Уникальный индекс `synonyms_unique_idx (kind, coalesce(group_id,0), src, coalesce(dst,''))`.
- **`catalog.products`**: 10 mock-SKU, `search_tsv` (tsvector, `russian`, веса A/B/C: title/brand/searchable_text), GIN-индекс, trgm-индекс по title, HNSW-индекс по `embedding vector(384)`.
- **`verify_catalog.sql`**: ручные проверки `NORM|`, `EXP|`, `LEX|` (plainto_tsquery + ts_rank_cd), `RRF|` (лексический + векторный через `1/(60+rank)`).
- **`analytics.search_events` / `search_impressions` / `search_clicks` / `daily_search`**: схема готова, но никто не пишет в неё.
- **Ansible**: `postgres.yml` — идиотопотентная загрузка (ON CONFLICT DO NOTHING в fixtures), assert `10:1240`.

## Ограничения

1. **Нет обработки опечаток в `normalize_query`**. `regexp_replace` только чистит символы, не исправляет. `pg_trgm`-индекс по title есть, но `expand_query` его не использует.
2. **Нет транслита**. `kriptopro` не станет `криптопро`. Синонимы содержат `crypto pro`, `kriptopro CSP`, но только как точные строки — `krptopro` или `kriptopro` (без пробела) не попадут.
3. **Нет удаления стоп-слов и разговорных конструкций**. `normalize_query` не убирает `пожалуйста`, `здравствуйте`, `как`, `можно`, `где`, `купить`, `нужен`. Длинный форумный запрос «Здравствуйте! Подскажите, пожалуйста, где можно купить КриптоПро 5.0 для 10 компьютеров?» после нормализации: `здравствуйте подскажите пожалуйста где можно купить криптопро 5.0 для 10 компьютеров` — 10 токенов, из них 6 бесполезны.
4. **Нет обработки отрицаний и вопросительных форм**. `не нужен`, `без подписки`, `не 1С` — всё равно матчатся как положительные токены. `plainto_tsquery` не поддерживает `!` (negation).
5. **Нет извлечения намерения**. `купить`, `счет`, `лицензия`, `активация` — просто токены, не влияют на ранжирование или ответ.
6. **`expand_query` — O(N) по синонимам на запрос**. `LIKE '%' || src || '%'` по 1240 строкам без индекса. На 10 SKU незаметно, на 10k+ — проблема.
7. **`one_way` синонимы не используются в `expand_query`** как источник: функция возвращает `coalesce(g.src, m.dst, m.src)`, но для `one_way` `g.src` NULL (нет группы), `m.dst` есть — работает. Однако `one_way` src не участвует в групповом расширении.
8. **Нет индекса по `lower(src)`** в `search.synonyms`. Точное совпадение `lower(s.src) = tokens.tok` — последовательное сканирование.
9. **`search_tsv` не обновляется при изменении `searchable_text`** — `GENERATED ALWAYS AS ... STORED`, но `searchable_text` в mock-каталоге статичный. При реальном наполнении — проблема.
10. **Нет `websearch_to_tsquery`** — используется `plainto_tsquery`, который не поддерживает `AND`/`OR`/`"фразы"`.
11. **Векторный поиск**: `embedding` — фиктивные 384-мерные вектора, не реальное эмбеддинг-модель. RRF в `verify_catalog.sql` — только как пример.
12. **Нет лимита на длину запроса**. `normalize_query` не обрезает, `expand_query` не лимитирует токены.

## Паттерны запросов → механизм

| Паттерн | Пример | Текущий механизм | Проблема |
|---|---|---|---|
| Короткий точный | `криптопро 5.0` | `expand_query` → группа 1105 → `plainto_tsquery` | Работает |
| Аббревиатура | `ксп`, `эцп`, `скзи` | `expand_query` → one_way | Работает, но только точное |
| Опечатка | `криптопро`, `касперский` | Нет механизма | `pg_trgm`-индекс есть, не используется |
| Транслит | `kriptopro`, `kaspersky` | Синонимы как точные строки | `krptopro` не найдёт |
| Длинный разговорный | `Здравствуйте, подскажите, где купить КриптоПро 5.0 для 10 ПК, нужен счёт` | `normalize_query` чистит пунктуацию | 6+ стоп-слов, нет намерения |
| Отрицание | `не 1С`, `без подписки`, `не нужен антивирус` | Нет механизма | `plainto_tsquery` не поддерживает `!` |
| Вопросительная форма | `какой антивирус выбрать`, `что лучше: 1С или PRO32` | Нет механизма | Стоп-слов + сравнение не обрабатывается |
| Намерение: купить | `купить криптопро 5.0` | Токен `купить` игнорируется | Не влияет на ранжирование |
| Намерение: счёт | `нужен счёт на криптопро` | Токен `счёт` игнорируется | Не влияет на ответ |
| Намерение: лицензия | `лицензия на 10 пользователей` | `expand_query` → группа 1110 | Работает как расширение, не как намерение |
| Намерение: активация | `активация криптопро` | `expand_query` → группа 1068 | Работает как расширение, не как намерение |
| Многословная фраза в синонимах | `1с ут 11 проф црм` | `LIKE '%' || src || '%'` | Работает, но O(N) |
| Версии/номера | `8.3.27`, `2021`, `5.0` | Токены, `plainto_tsquery` | Работает, но `5.0` → `5 0` после normalize |

## Приоритетные доработки (SQL/код)

### P0: Дешёвые, высокий эффект

**1. Стоп-слова в `normalize_query`** (SQL, ~10 строк)
```sql
CREATE OR REPLACE FUNCTION search.normalize_query(q text)
RETURNS text LANGUAGE sql IMMUTABLE AS $$
  WITH cleaned AS (
    SELECT btrim(regexp_replace(replace(lower(q), 'ё', 'е'), '[^[:alnum:][:space:]:.]+', ' ', 'g')) AS c
  ),
  stopped AS (
    SELECT regexp_replace(c, '\b(здравствуйте|добрый|день|пожалуйста|подскажите|пожалуйста|где|можно|нужен|нужна|нужно|купить|куплю|хочу|хочу|какой|какая|какое|какие|что|как|когда|сколько|почему|зачем|для|на|в|во|с|со|из|к|ки|у|от|до|без|про|о|об|а|но|и|или|не|нет|да|конечно|спасибо|благодарю|помогите|помоги|посоветуйте|рекомендуйте|выберите|выбор)\b', ' ', 'g') AS s
    FROM cleaned
  )
  SELECT btrim(s) FROM stopped;
$$;
```
- Эффект: сокращение запроса с 10 до 4–5 токенов.
- Риск: `не` в стоп-словах ломает отрицания — см. P1.
- Стоимость: 0 CPU, только регэксп.

**2. Индекс по `lower(src)`** (SQL, 1 строка)
```sql
CREATE INDEX IF NOT EXISTS synonyms_src_idx ON search.synonyms (lower(src));
```
- Эффект: `expand_query` перестаёт сканировать 1240 строк на каждый токен.
- Стоимость: 1 индекс, ~10 КБ.

**3. Обрезка версии/номера** (SQL, ~5 строк)
```sql
-- В normalize_query: '5.0' → '5 0' уже происходит. Добавить:
-- '8.3.27' → '8 3 27', '2021' остаётся.
-- Не критично, но улучшает tsquery.
```

### P1: Средние, средний эффект

**4. Транслит в `normalize_query`** (SQL, ~20 строк)
```sql
-- Таблица search.translit (src text, dst text):
-- 'k' → 'к', 'a' → 'а', 'e' → 'е', 'o' → 'о', ...
-- Или regexp_replace с явной картой.
-- Эффект: 'kriptopro' → 'криптопро', 'kaspersky' → 'касперский'.
-- Риск: ложные срабатывания ('so' → 'со', 'no' → 'но').
-- Альтернатива: транслит только для токенов, которые не нашли совпадение.
```

**5. Обработка отрицаний** (SQL, ~15 строк)
```sql
-- В normalize_query: 'не X' → '!X' (для websearch_to_tsquery)
-- Или: 'без X' → '!X'
-- Требует перехода с plainto_tsquery на websearch_to_tsquery.
-- websearch_to_tsquery поддерживает "фразы" и ! (negation).
```

**6. Извлечение намерения** (SQL, ~30 строк)
```sql
CREATE TABLE search.intents (
  intent text PRIMARY KEY,
  patterns text[] NOT NULL,
  weight real DEFAULT 1.0
);
-- INSERT: ('buy', '{купить,куплю,заказать,заказ}', 1.0),
--         ('invoice', '{счёт,счет,счёт-фактура,invoice,упд}', 1.0),
--         ('license', '{лицензия,лицензии,key,ключ,product key}', 0.8),
--         ('activation', '{активация,активировать,activate}', 0.8);

CREATE OR REPLACE FUNCTION search.detect_intent(q text)
RETURNS TABLE(intent text, weight real) LANGUAGE sql STABLE AS $$
  SELECT i.intent, i.weight
  FROM search.intents i
  WHERE i.patterns && (
    SELECT array_agg(t) FROM regexp_split_to_table(search.normalize_query(q), '\s+') AS t
  );
$$;
```
- Эффект: приложение может менять ответ (показать цену, кнопку «заказать», сформировать счёт).
- Стоимость: 1 таблица, 1 функция.

### P2: Дороже, высокий эффект

**7. Fuzzy-матчинг через `pg_trgm`** (SQL, ~20 строк)
```sql
-- В expand_query: для токенов, не нашедших точного совпадения,
-- искать в search.synonyms.src через similarity() > 0.3.
-- Или: в основном поиске — WHERE title % q (trgm-оператор).
-- Эффект: 'криптопро' → 'криптопро', 'касперский' → 'касперский'.
-- Стоимость: trgm-индекс уже есть, GIN.
```

**8. `websearch_to_tsquery` вместо `plainto_tsquery`** (SQL, 1 строка)
```sql
-- В verify_catalog.sql и в приложении:
-- websearch_to_tsquery('russian', q) — поддерживает "фразы", AND, OR, !.
-- Требует: normalize_query не должен удалять кавычки и !.
```

**9. Релевантность: RRF в функции** (SQL, ~30 строк)
```sql
CREATE OR REPLACE FUNCTION search.search_products(q text, limit int DEFAULT 10)
RETURNS TABLE(sku text, title text, score real) LANGUAGE sql STABLE AS $$
  WITH lex AS (
    SELECT p.sku, p.title, row_number() OVER (ORDER BY ts_rank_cd(p.search_tsv, q.tsq) DESC) AS r
    FROM catalog.products p, (SELECT websearch_to_tsquery('russian', search.normalize_query(q)) AS tsq) q
    WHERE p.search_tsv @@ q.tsq
  ),
  sem AS (
    SELECT p.sku, p.title, row_number() OVER (ORDER BY p.embedding <=> q.emb) AS r
    FROM catalog.products p, (SELECT (SELECT embedding FROM catalog.products WHERE sku='CPRO-50-ESD') AS emb) q
    LIMIT 10
  )
  SELECT l.sku, l.title, (coalesce(1.0/(60+l.r),0) + coalesce(1.0/(60+s.r),0)) AS score
  FROM lex l FULL JOIN sem s ON l.sku = s.sku
  ORDER BY score DESC
  LIMIT limit;
$$;
```
- Эффект: единая точка входа для приложения.
- Стоимость: 1 функция.

**10. Реальные эмбеддинги** (код, не SQL)
- Заменить фиктивные вектора на реальные (например, через API или локальную модель).
- На 2 vCPU / 4 GB: только API (OpenAI, YandexGPT, или локальная `sentence-transformers` через Python).
- Эффект: семантический поиск «антивирус для бизнеса» → Kaspersky, Dr.Web.
- Стоимость: API-ключ, ~$0.01/1000 запросов.

### P3: Дорого, низкий приоритет

**11. LLM-извлечение намерения** — дорого, медленно, не нужно для хакатона.
**12. Персонализация** — нет данных, не нужно.
**13. A/B-тестирование** — нет трафика, не нужно.

## Как проверять

### 1. Локальные SQL-тесты (в `verify_catalog.sql`)

```sql
-- Нормализация
SELECT 'NORM|' || search.normalize_query('Здравствуйте! Где купить КриптоПро 5.0?!')
-- Ожидается: 'где купить криптопро 5 0' (после P1: 'купить криптопро 5 0')

-- Расширение
SELECT 'EXP|' || string_agg(DISTINCT expanded, ',' ORDER BY expanded)
FROM search.expand_query('криптопро 5.0 есд')
-- Ожидается: члены группы 1105

-- Транслит (после P1)
SELECT 'EXP|' || string_agg(DISTINCT expanded, ',' ORDER BY expanded)
FROM search.expand_query('kriptopro')
-- Ожидается: члены группы 1104

-- Отрицание (после P1)
SELECT 'NORM|' || search.normalize_query('не 1С, без подписки')
-- Ожидается: '!1с !подписка' (для websearch_to_tsquery)

-- Намерение (после P1)
SELECT 'INTENT|' || string_agg(intent, ',' ORDER BY intent)
FROM search.detect_intent('купить криптопро 5.0, нужен счёт')
-- Ожидается: 'buy,invoice'
```

### 2. Ansible-проверка (в `postgres.yml`)

```yaml
- name: Verify normalization and expansion
  ansible.builtin.command: >-
    docker compose -f {{ forge_root }}/docker-compose.yml exec -T postgres
    psql -U search -d search -tAc
    "SELECT search.normalize_query('Здравствуйте! Где купить КриптоПро 5.0?!')"
  register: norm_check
  changed_when: false

- name: Assert normalization works
  ansible.builtin.assert:
    that:
      - "'купить' in norm_check.stdout"
      - "'криптопро' in norm_check.stdout"
```

### 3. Нагрузочное тестирование

```sql
-- Время на 100 запросов
SELECT avg(EXTRACT(EPOCH FROM (now() - t)) * 1000) AS avg_ms
FROM (
  SELECT now() - (SELECT now()) AS t
  FROM generate_series(1, 100)
  WHERE search.normalize_query('криптопро 5.0') IS NOT NULL
) x;
-- Ожидается: < 1 ms
```

### 4. Интеграционные тесты (после написания приложения)

```
GET /search?q=Здравствуйте!+Где+купить+КриптоПро+5.0+для+10+ПК+нужен+счёт
Ожидается:
- SKU: CPRO-50-ESD (top-1)
- Intent: buy, invoice
- Response time: < 100 ms
```

### 5. Регрессия

```bash
# Запустить все SQL-тесты
cd ansible
.venv/bin/ansible-playbook postgres.yml --tags postgres
# Проверить assert '10:1240'
```

## Итого

| Приоритет | Задача | Стоимость | Эффект |
|---|---|---|---|
| P0 | Стоп-слова в `normalize_query` | 10 строк SQL | Высокий |
| P0 | Индекс по `lower(src)` | 1 строка SQL | Средний |
| P1 | Транслит | 20 строк SQL | Высокий |
| P1 | Отрицания + `websearch_to_tsquery` | 15 строк SQL | Средний |
| P1 | Извлечение намерения | 30 строк SQL | Высокий |
| P2 | Fuzzy через `pg_trgm` | 20 строк SQL | Высокий |
| P2 | RRF в функции | 30 строк SQL | Средний |
| P2 | Реальные эмбеддинги | API | Высокий |

**Рекомендация**: начать с P0 (стоп-слова + индекс), затем P1 (транслит + намерение). Это даст 80% эффекта при минимальной стоимости. Fuzzy и эмбеддинги — когда будет реальное приложение и реальные данные.