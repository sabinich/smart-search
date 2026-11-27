import logging
import re
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from dataclasses import replace
from itertools import chain, islice
from threading import BoundedSemaphore
from time import perf_counter

from psycopg import DatabaseError
from psycopg.errors import QueryCanceled

from .analogs import analogous_offers
from .catalog_addons import catalog_addons
from .catalog_intent import catalogue_topics, focused_terms, requested_text, requests_software
from .family_identity import conflicting_purchases, identity_releases
from .catalog_names import declared_software_identity, has_standard_license_term, variant_proof
from .function_intent import function_requirements, function_topic
from .encoder import vector_literal
from .graph import recommend, recommend_bought_together
from .guidance import dead_end_guidance, is_repeated_input, is_unspecified_product_request
from .hardware_purposes import purpose_topics
from .hardware_specs import conflicting_screen_sizes, parse_requested_specs
from .hardware_topics import HARDWARE_TOPICS, hardware_request, hardware_subject, typed_purchase_topic
from .model_diversity import diversify, model_code_for_generic_title
from .normalize import Recovery, compact_query, composed_variant_terms, interpret, layout_candidates, layout_variant_terms, one_edit, recovery_candidates, structured_code, text_key, tokens
from .offer_retrieval import OfferDemand, demand_topic, offer_demand
from .offers import ELIGIBLE as _ELIGIBLE, OFFER_COLUMNS as _OFFER_COLUMNS
from .offers import OFFER_FILTERS, category_scope, family_counts, list_values, public_offer
from .procurement import capability, prepare_intent, product_text, same_alias, title_evidence
from .product_lookup import embedded_model, owned_title, prefer_product_titles, requires_exact_part_number, stated_vendor, title_words
from .promotions import mark_promotion, offer_promotion
from .task_catalog import load_task_profiles, select_task, task_subject
from .structured_facets import incompatible_factory_os, requested_values
from .software_addons import software_addons
from .software_choices import software_choice
from .task_match import hardware_choice, has_search_choices, task_frames, task_matches
from .topics import TAXONOMY_STOPWORDS, Topic, describes_task, has_unbound_name, topics_for
from .workplace_addons import red_workplace_addons, workplace_addons


SERVER_LEAVES = ("86563", "87093", "87268", "87276")
LANE_SIZE = 45
MAX_RESULTS = 40
RELEASE = re.compile(r"(?<![\w./-])(?:\d{1,4}\.){1,2}\d{1,4}(?![\w./-])")
log = logging.getLogger(__name__)

_CARD_LATERAL = f"""
    JOIN LATERAL (
        SELECT {_OFFER_COLUMNS}
        FROM catalog_offers o JOIN catalog_categories c USING (category_id)
        WHERE o.doc_key = hit.doc_key AND {_ELIGIBLE}
        ORDER BY (o.title_norm = %(term)s) DESC,
                 (strpos(o.title_norm, %(term)s) > 0) DESC,
                 CASE WHEN %(prefer_base_license)s AND o.family_id IS NOT NULL THEN
                    CASE o.license_type WHEN 'полная версия' THEN 2 WHEN 'подписка' THEN 1 ELSE 0 END
                 END DESC NULLS LAST,
                 CASE WHEN %(prefer_base_license)s AND o.family_id IS NOT NULL AND o.currency = 'RUB'
                    THEN o.price END ASC NULLS LAST,
                 o.available DESC, length(o.title),o.offer_id
        LIMIT 1
    ) slot ON TRUE
"""
_LEXICAL = f"""
WITH query AS (
    SELECT plainto_tsquery('pg_catalog.russian',%(term)s)
              || plainto_tsquery('pg_catalog.russian',%(layout_term)s) AS ru,
           plainto_tsquery('pg_catalog.simple',%(term)s)
              || plainto_tsquery('pg_catalog.simple',%(layout_term)s) AS raw
), hit AS (
    SELECT d.doc_key,
           CASE WHEN d.title_norm=%(term)s THEN 10
                WHEN starts_with(d.title_norm,%(term)s || ' ') THEN 6
                WHEN strpos(d.title_norm,%(term)s)>0 THEN 3 ELSE 0 END
           + CASE WHEN %(preferred_prefix)s::text IS NOT NULL AND starts_with(d.title_norm,%(preferred_prefix)s) THEN 12 ELSE 0 END
           + 2 * ts_rank_cd(d.fts_ru,query.ru,32)
           + ts_rank_cd(d.fts_simple,query.raw,32) AS score
    FROM search_documents d CROSS JOIN query
    WHERE ((numnode(query.ru)>0 AND d.fts_ru @@ query.ru) OR
           (numnode(query.raw)>0 AND d.fts_simple @@ query.raw))
      AND (%(available)s IS DISTINCT FROM TRUE OR d.has_available)
      AND (%(kind)s::text IS NULL OR d.kind=%(kind)s)
      AND (%(equipment)s::text[] IS NULL OR d.category_id=ANY(%(equipment)s))
)
SELECT slot.*, hit.score FROM hit {_CARD_LATERAL}
ORDER BY hit.score DESC, hit.doc_key LIMIT %(cap)s
"""
_FUZZY = f"""
WITH hit AS (
    SELECT d.doc_key, word_similarity(%(term)s,d.title_norm) AS score
    FROM search_documents d
    WHERE d.title_norm %%> %(term)s
      AND (%(available)s IS DISTINCT FROM TRUE OR d.has_available)
      AND (%(kind)s::text IS NULL OR d.kind=%(kind)s)
      AND (%(equipment)s::text[] IS NULL OR d.category_id=ANY(%(equipment)s))
)
SELECT slot.*,hit.score FROM hit {_CARD_LATERAL}
WHERE hit.score >= 0.67
ORDER BY hit.score DESC, hit.doc_key LIMIT %(cap)s
"""
_DENSE = f"""
WITH scored AS MATERIALIZED (
    SELECT d.doc_key, 1 - (v.embedding <=> %(embedding)s::vector) AS score
    FROM search_vectors v JOIN search_documents d ON d.doc_key=v.doc_key AND d.text_hash=v.text_hash
    WHERE v.model_id=%(model_id)s AND d.has_available
      AND (%(kind)s::text IS NULL OR d.kind=%(kind)s)
      AND (%(equipment)s::text[] IS NULL OR d.category_id=ANY(%(equipment)s))
      AND (NOT %(restrict_offers)s OR EXISTS (SELECT 1 FROM catalog_offers o WHERE o.doc_key=d.doc_key AND {_ELIGIBLE}))
), hit AS MATERIALIZED (
    SELECT * FROM scored WHERE score >= %(floor)s ORDER BY score DESC,doc_key LIMIT %(cap)s
)
SELECT slot.*,hit.score, node.path[2] AS class_name
FROM hit {_CARD_LATERAL} JOIN catalog_categories node ON node.category_id=slot.category_id
ORDER BY hit.score DESC, hit.doc_key
"""
_EXACT = f"""
SELECT {_OFFER_COLUMNS}, 1 AS score
FROM catalog_offers o JOIN catalog_categories c USING (category_id)
WHERE (o.vendor_code_norm=ANY(%(model_codes)s::text[]) OR (%(numeric_code)s AND o.offer_id=%(code)s)) AND {_ELIGIBLE}
  AND (%(model_color)s = '' OR concat_ws(' ',o.title_norm,o.attributes->>'Цвет') ~* %(model_color)s)
ORDER BY (o.offer_id=%(code)s) DESC,o.available DESC,o.price NULLS LAST,o.offer_id
LIMIT %(cap)s
"""
_VARIANTS = f"""
WITH terms AS (
    SELECT plainto_tsquery('pg_catalog.russian',%(term)s) AS ru,
           plainto_tsquery('pg_catalog.simple',%(term)s) AS raw
), matched AS (
    SELECT {_OFFER_COLUMNS},
        CASE WHEN o.title_norm=%(term)s THEN 10 WHEN strpos(o.title_norm,%(term)s)>0 THEN 4 ELSE 0 END
        + CASE WHEN %(product_phrase)s::text IS NOT NULL AND
                       strpos(o.title_norm,%(product_phrase)s) BETWEEN 1 AND length(o.vendor)+3 THEN 8 ELSE 0 END
        + CASE WHEN %(context_pattern)s <> '' AND c.name ~* %(context_pattern)s THEN 22 ELSE 0 END
        + CASE WHEN %(context_pattern)s <> '' AND o.title_norm ~* %(context_pattern)s THEN 8 ELSE 0 END
        + 4 * ts_rank_cd(o.title_fts_ru,terms.ru,32) + 2 * ts_rank_cd(o.title_fts_simple,terms.raw,32) AS score
    FROM catalog_offers o JOIN catalog_categories c USING (category_id) CROSS JOIN terms
    WHERE (o.title_fts_ru @@ terms.ru OR o.title_fts_simple @@ terms.raw) AND {_ELIGIBLE}
), candidates AS (
    SELECT DISTINCT ON (doc_key) * FROM matched
    ORDER BY doc_key,score DESC,availability DESC,length(title),offer_id
)
SELECT * FROM candidates ORDER BY score DESC,doc_key LIMIT %(cap)s
"""
_NAMED_FAMILIES = f"""
SELECT DISTINCT ON (o.doc_key) {_OFFER_COLUMNS}
FROM catalog_offers o JOIN catalog_categories c USING(category_id)
WHERE o.doc_key = ANY(%(family_docs)s) AND {OFFER_FILTERS}
ORDER BY o.doc_key, CASE WHEN o.license_type IN ('полная версия','базовая','full') THEN 0 ELSE 1 END,
CASE WHEN o.title_norm ~ '\\m(?:education|educational|академическая|mobile server|upgrade|обновление|продление|модуль|техподдержка)\\M' THEN 1 ELSE 0 END,
length(o.title_norm), o.available DESC, o.price ASC NULLS LAST, o.offer_id
"""
_VERBATIM_OFFER = f"""
SELECT {_OFFER_COLUMNS}
FROM catalog_offers o JOIN catalog_categories c USING(category_id)
WHERE o.doc_key = %(named_doc)s AND {OFFER_FILTERS}
  AND btrim(regexp_replace(o.title_norm, '[^[:alnum:]]+', ' ', 'g')) = %(name_signature)s
ORDER BY o.available DESC, o.price ASC NULLS LAST, o.offer_id
LIMIT 1
"""
_SOFTWARE_VARIANT_PROOF = r"""
  AND NOT EXISTS (SELECT 1 FROM unnest(%(variant_proof)s::text[]) pattern WHERE o.title_norm !~* pattern)
  AND (NOT %(prefer_base_license)s OR (
       coalesce(o.license_type,'') !~ 'продление|техподдержка|обновление|add-on'
       AND o.title_norm !~ '\m(?:продлени[[:alpha:]]*|расширени[[:alpha:]]*|дополнительн[[:alpha:]]+ лицензия)\M'))
"""
_MENTION_OFFER = f"""
SELECT {_OFFER_COLUMNS}
FROM catalog_offers o JOIN catalog_categories c USING(category_id)
WHERE o.doc_key = %(named_doc)s AND {OFFER_FILTERS} {_SOFTWARE_VARIANT_PROOF}
ORDER BY o.available DESC,(o.license_type IN ('полная версия','базовая','подписка','full')) DESC NULLS LAST,
         o.price ASC NULLS LAST,length(o.title_norm),o.offer_id
LIMIT 1
"""
_DECLARED_SOFTWARE = f"""
WITH variants AS (
  SELECT DISTINCT ON (o.doc_key) {_OFFER_COLUMNS}
  FROM catalog_offers o JOIN catalog_categories c USING(category_id)
  WHERE o.title_fts_simple @@ plainto_tsquery('pg_catalog.simple', %(named_term)s)
    AND {OFFER_FILTERS} {_SOFTWARE_VARIANT_PROOF}
  ORDER BY o.doc_key, o.available DESC,
           (o.license_type IN ('полная версия','базовая','подписка','full')) DESC NULLS LAST,
           o.price ASC NULLS LAST, length(o.title_norm),o.offer_id
)
SELECT * FROM variants ORDER BY price NULLS LAST, length(title_norm),offer_id LIMIT %(cap)s
"""
_SUPPLIER_TITLES = f"""
WITH hit AS MATERIALIZED (
    SELECT DISTINCT o.doc_key, 0 AS score
    FROM catalog_offers o
    WHERE lower(o.vendor) = ANY(%(vendor)s) AND {_ELIGIBLE}
    ORDER BY o.doc_key LIMIT 701
)
SELECT slot.*,hit.score FROM hit {_CARD_LATERAL}
"""
_TOPIC_DEVICE = r"""
    AND (CASE %(topic_label)s
        WHEN 'МФУ' THEN coalesce(o.attributes->'Тип устройства','[]'::jsonb) ? 'МФУ'
            OR o.title_norm ~ '\mмфу\M|многофункциональн'
        WHEN 'принтеры' THEN coalesce(o.attributes->'Тип устройства','[]'::jsonb) ? 'Принтер'
            OR (o.title_norm ~ '^(?:лазерный |струйный )?принтер' AND o.title_norm !~ '\mмфу\M')
        WHEN 'Принтеры этикеток' THEN concat_ws(' ',o.title_norm,o.index_description)
             ~ '\m(?:этикет[[:alpha:]]*|печ[.] *(?:накл|этик)[.]|label printer)'
        WHEN 'ИБП для рабочего места' THEN coalesce(o.attributes->>'Тип ИБП','') ~* 'интерактив|резерв|line-interactive|standby'
             AND coalesce(o.attributes->>'Выходной разъем','') ~* 'shuko|schuko|cee 7|евророзет'
             AND concat_ws(' ',o.title_norm,o.attributes->>'Форм-фактор') !~* '\m(?:rack|стоеч[[:alpha:]]*|[1-9]u)\M'
        WHEN 'Удалённое управление компьютерами' THEN o.license_type IN ('полная версия','подписка','базовая')
             AND o.title_norm !~* 'расширени[[:alpha:]]*|продлени[[:alpha:]]*'
             AND concat_ws(' ',o.title_norm,o.index_description) ~*
                 '(?:удал[её]н|дистанцион)[[:alpha:]]+ (?:доступ|управлен|мониторинг|подключен)|remote (?:desktop|access|control)'
        WHEN 'ПО для видеонаблюдения' THEN o.license_type IN ('полная версия','подписка','базовая')
             AND o.title_norm !~* 'ключ защиты|проектир|design|панел[[:alpha:]]* управлен|распознаван'
        WHEN 'Резервное копирование' THEN o.license_type IN ('полная версия','подписка','базовая')
        ELSE true END)
"""
_TOPIC_OFFERS = f"""
WITH matched AS (
    SELECT {_OFFER_COLUMNS},
           CASE o.license_type WHEN 'полная версия' THEN 6 WHEN 'подписка' THEN 5
                WHEN 'обновление' THEN -2 WHEN 'техподдержка' THEN -3 ELSE 0 END
           + CASE WHEN o.price IS NOT NULL THEN 1 ELSE 0 END AS score
    FROM catalog_offers o JOIN catalog_categories c USING (category_id)
    WHERE {_ELIGIBLE} {_TOPIC_DEVICE}
      AND (NOT %(domestic)s OR array_to_string(c.path,' > ') ~* 'импортозамещение|российск')
), selected AS (
    SELECT DISTINCT ON (doc_key) * FROM matched
    ORDER BY doc_key, score DESC, availability DESC,
             CASE WHEN %(topic_label)s='ИБП для рабочего места' THEN price END ASC NULLS LAST,length(title),offer_id
)
SELECT * FROM selected ORDER BY score DESC,
          CASE WHEN %(topic_label)s='ИБП для рабочего места' THEN price END ASC NULLS LAST,
          length(title),doc_key LIMIT %(cap)s
"""
_TASK_OFFER_QUERY = f"""
SELECT {_OFFER_COLUMNS}, 1 AS score
FROM unnest(%(ranked_offers)s::text[]) WITH ORDINALITY AS ranked(offer_id, position)
JOIN catalog_offers o USING (offer_id) JOIN catalog_categories c USING (category_id)
WHERE {{eligibility}} {_TOPIC_DEVICE}
  AND (NOT %(domestic)s OR array_to_string(c.path,' > ') ~* 'импортозамещение|российск')
  AND %(fact_revision)s = (SELECT sha256 FROM catalog_snapshots ORDER BY imported_at DESC,sha256 DESC LIMIT 1)
ORDER BY ranked.position LIMIT %(cap)s
"""
_TASK_OFFERS = _TASK_OFFER_QUERY.format(eligibility=_ELIGIBLE)
_TASK_OFFERS_WITHOUT_SPECS = _TASK_OFFER_QUERY.format(eligibility=OFFER_FILTERS)
_COMPATIBLE_OFFERS = """
SELECT target.offer_id, source.vendor_code_norm AS model
FROM recommendation_published_edges edge
JOIN catalog_offers source ON source.offer_id=edge.source_id
JOIN catalog_offers target ON target.offer_id=edge.target_id
WHERE edge.source_kind='offer' AND edge.target_kind='offer' AND edge.relation='compatible_with'
  AND source.vendor_code_norm=ANY(%s)
  AND (edge.source_vendor IS NULL OR edge.source_vendor=source.vendor)
  AND (edge.source_vendor_code IS NULL OR edge.source_vendor_code=source.vendor_code)
  AND (edge.target_vendor IS NULL OR edge.target_vendor=target.vendor)
  AND (edge.target_vendor_code IS NULL OR edge.target_vendor_code=target.vendor_code)
"""
_TAXONOMY_TERMS = """
WITH ignored AS (
    SELECT tsvector_to_array(to_tsvector('pg_catalog.russian', %(ignored)s)) AS words
), candidate AS (
    SELECT DISTINCT c.name, cardinality(c.path) AS depth,
        tsvector_to_array(to_tsvector('pg_catalog.russian', c.name)) AS terms
    FROM catalog_categories c
    WHERE cardinality(c.path) BETWEEN 2 AND 3 AND length(c.name) BETWEEN 8 AND 80
      AND EXISTS (SELECT 1 FROM catalog_categories child WHERE child.parent_id = c.category_id)
), evidence AS (
    SELECT name, depth,
           count(*) FILTER (WHERE term = ANY(tsvector_to_array(to_tsvector('pg_catalog.russian', %(query)s)))) AS hits,
           count(*) AS terms
    FROM candidate CROSS JOIN ignored CROSS JOIN LATERAL unnest(candidate.terms) AS word(term)
    WHERE length(term) >= 3 AND NOT term = ANY(ignored.words)
      AND term !~ '[0-9]'
    GROUP BY name,depth
)
SELECT name,hits,terms FROM evidence WHERE hits >= 2 AND hits >= terms - 1
ORDER BY hits DESC, terms - hits, depth, name LIMIT 3
"""
_CODE_EXISTS = """
SELECT EXISTS(SELECT 1 FROM catalog_offers WHERE vendor_code_norm=%(code)s
              OR (%(numeric_code)s AND offer_id=%(code)s)) AS found
"""
_TERM_NEIGHBORS = """
SELECT term,document_count FROM catalog_title_terms
WHERE typo_keys && %(keys)s::text[]
"""
_GENERIC = frozenset("для на с в к и по от под нужны сервер стойка стойки задача системы пакет редакция конфигурация лицензия купить".split())
_LICENSE_QUESTIONS = {"лицензия", "лицензию", "нужна лицензия", "купить лицензию", "помогите выбрать", "подобрать по"}
_WINDOWS_CLIENT = Topic(
    "Windows для ПК", r"^(?:windows[[:space:][:digit:]]+.*лицензии|операционные системы windows)",
    re.compile(""), r"^(?:microsoft )?windows(?:[[:space:]]|$)",
)
_ANCHOR_FILLER = frozenset("""
for на самом нужна нужно нужен нужен для новая новый новое выбор подобрать андроид компьютер компьютера
ограничения конечных кол-во продлить архивная продление лицензии лицензия лицензией купить ключ расширение
сопровождение подписка электронная подпиской нужен работ рабочих пользователей поставка поставки офис офиса
версии версия редакция редакции linux os ос программы программ приложение управление решения для бизнеса
пакет пакетами профессиональная полная полный постоянной режим релиз релиза пк нужно конфигурация
совместим совместимый x86 rack 64 требуются нужна стойки рабочий защиты продукт средство векторной графики
или как чтобы календарный план диаграмм блок схем редактор лицензия программа экран новое поколения год
совместимость действует включенным включая составить подходящее наименованием без условий модуль
""".split()) | _GENERIC


def _correct(conn, query):
    replacements = {}
    words = list(dict.fromkeys(token for token in tokens(query) if 4 <= len(token) <= 24 and token.isalpha()))[:8]
    if not words:
        return None
    known = {row["term"] for row in conn.execute("SELECT term FROM catalog_title_terms WHERE term=ANY(%s)", (words,))}
    for word in words:
        if word in known:
            continue
        deletion_keys = [word, *(word[:i] + word[i + 1:] for i in range(len(word)))]
        neighbors = conn.execute(_TERM_NEIGHBORS, {"keys": deletion_keys}).fetchall()
        choices = sorted((row for row in neighbors if one_edit(word, row["term"])),
                         key=lambda row: (-row["document_count"], row["term"]))
        if choices and (len(choices) == 1 or choices[0]["document_count"] >= 3 * choices[1]["document_count"]):
            replacements[word] = choices[0]["term"]
    return re.sub(r"\w+", lambda match: replacements.get(match[0], match[0]), query) if replacements else None


def _show_word_correction(query, term, corrected):
    replacements = {old: new for old, new in zip(tokens(term), tokens(corrected), strict=True) if old != new}
    visible = re.sub(r"\w+", lambda match: replacements.get(text_key(match[0]), match[0]), query)
    return {"query": visible, "label": visible} if visible != query else None


def _category_constraints(intent, kind):
    if kind != "hardware" or not intent.equipment_only:
        return None
    literal = intent.literal
    if re.search(r"\bмикросервер\w*\b", literal):
        return ["87268"]
    if re.search(r"\b(?:rack|стоечн\w*|стойк\w*)\b", literal):
        return ["86563"]
    if re.search(r"\b(?:tower|башенн\w*)\b", literal):
        return ["87093"]
    if re.search(r"\b(?:blade|блейд\w*)\b", literal):
        return ["87276"]
    return list(SERVER_LEAVES)


def _lexical_terms(intent, equipment):
    term = compact_query(intent.alternate or intent.lexical) or intent.lexical
    if equipment:
        term = re.sub(r"\b(?:небольш\w*|стоечн\w*|микросервер\w*|rack|tower|blade|\d+-дюймов\w*)\b", " ", term)
        term = re.sub(r"\b(?:для\s+(?:офиса|стойк\w*)|помещен\w*)\b", " ", term)
        term = re.sub(r"\bинферит\b", "inferit", term).strip() or "сервер"
    return re.sub(r"\s+", " ", term).strip(" ,")


def _title_anchors(conn, term, *, server_os, concrete_vendor):
    candidates = list(dict.fromkeys(token for token in tokens(term) if len(token) >= 2 and
                         (token not in _ANCHOR_FILLER or (server_os and token == "сервер"))))
    if len(candidates) < 2:
        return []
    known = {row["term"] for row in conn.execute(
        "SELECT term FROM catalog_title_terms WHERE term=ANY(%s)", (candidates,)).fetchall()}
    anchors = [word for word in candidates if word in known or word.isdigit()]
    # A year by itself or a single surviving generic name is unsuitable for recovery.
    if len(anchors) < 2 or not any(word.isalpha() for word in anchors):
        return []
    if all(word.isdigit() or word.isascii() for word in anchors) and len(anchors) < 3 and not concrete_vendor:
        return []
    return anchors[:9]


def _variant_candidates(conn, params, term, anchors, server_os):
    anchors = list(dict.fromkeys([*params["title_anchors"], *anchors]))
    options = [anchors]
    latin = [word for word in anchors if word.isascii()]
    if len(latin) >= 2 and params["vendor"]:
        options.append(latin)
    if server_os and "сервер" in anchors:
        special = list(dict.fromkeys(re.findall(r"\b(?:альт|ред\s+ос|сервер|\d+)\b", term)))
        if len(special) >= 2:
            options.append(special)
    product = re.search(r"\b(?:альт(?:\s+сп)?\s+сервер|ред\s+ос)\b", term) if server_os else None
    for choice in options:
        if len(choice) < 2:
            continue
        rows = conn.execute(_VARIANTS, {**params, "term": " ".join(choice), "title_anchors": choice,
                                       "product_phrase": product[0] if product else None}).fetchall()
        if rows:
            return rows
    return []


def merge_ranks(lexical, dense):
    positions = {}
    for lane, keys in (("lexical", lexical), ("dense", dense)):
        for position, key in enumerate(dict.fromkeys(keys), start=1):
            positions.setdefault(key, {})[lane] = position

    result = [(key, sum((1.4 if lane == "lexical" else 1.0) / (20 + rank)
                       for lane, rank in ranks.items()), ranks) for key, ranks in positions.items()]
    return sorted(result, key=lambda row: (-row[1], row[2].get("lexical", 999), row[0]))


class Semantic:
    def __init__(self, encoder, purpose_index=None, task_catalog=None):
        self.encoder = encoder
        self.purpose_index = purpose_index
        self.task_catalog = task_catalog
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="embedding")
        self.slot = BoundedSemaphore(1)

    def encode(self, query, timeout, *, wait=0):
        start = perf_counter()
        if timeout <= 0 or not self.slot.acquire(timeout=min(wait, timeout)):
            return None
        task = self.executor.submit(self.encoder.encode, [query], query=True)
        task.add_done_callback(lambda _: self.slot.release())
        try:
            return task.result(timeout=max(0, timeout - (perf_counter() - start)))[0]
        except TimeoutError:
            return None
        except (RuntimeError, MemoryError) as error:
            log.warning("Search encoder unavailable: %s", type(error).__name__)
            return None

    def close(self):
        self.executor.shutdown(wait=True)


def _cards(rows, limit, reason):
    result = []
    seen = set()
    for row in rows:
        display = row
        if row["kind"] == "hardware":
            model = model_code_for_generic_title(row)
            keys = {("title", model or row["title_norm"]), ("url", row["url"])}
            if model:
                display = {**row, "title": f'{row["title"]} · {model.upper()}'}
            if code := row.get("model_identity"):
                signature = re.sub(r"[\s_-]+", "", code) if re.search(r"\d", code) else code
                keys.add(("sku", text_key(row["vendor"]), signature))
        else:
            keys = {("document", row["doc_key"])}
        repeated = bool(keys & seen)
        seen.update(keys)
        if repeated:
            continue
        result.append(mark_promotion({**public_offer(display), "reason": reason}))
        if len(result) == limit:
            break
    return result


def _primary_page(result, rows, limit, reason):
    cards = _cards(rows, limit + 1, reason)
    if len(cards) > limit and limit < MAX_RESULTS:
        result["next_limit"] = min(limit + 8, MAX_RESULTS)
    else:
        result["next_limit"] = None
    return cards[:limit]


def top_four(result):
    slots, seen = [], set()
    for group in ("primary", "complements", "alternatives", "bought_together"):
        for position, card in enumerate(result.get(group, ()), 1):
            if group == "alternatives":
                if card.get("relation") != "functional_analog" or (
                    result.get("primary") and result.get("inventory") != "quote"
                ):
                    continue
            elif group != "primary" and not card.get("programmatically_verified"):
                continue
            doc_key = card["doc_key"]
            family = card.get("hardware_family") or doc_key
            if family in seen:
                continue
            seen.add(family)
            slots.append({"result_group": group, "position": position, "offer_id": card["offer_id"],
                          "doc_key": doc_key})
            if len(slots) == 4:
                return slots
    return slots


def _facet_values(cards):
    facets = {}
    for name in ("vendor", "license_type", "duration", "platform"):
        values = {part.strip() for card in cards for part in (card.get(name) or "").split("|") if part.strip()}
        if values:
            facets[name] = sorted(values, key=str.casefold)
    return facets


def _direct_names(rows, term):
    if len(tokens(term)) < 2:
        return rows
    return _matching_names(rows, term) or rows


def _matching_names(rows, term):
    query_words = tokens(term)
    if not query_words:
        return []
    direct = []
    for row in rows:
        name, vendor = tokens(row["title_norm"]), tokens(row["vendor"])
        names = (name, name[len(vendor):]) if vendor and name[:len(vendor)] == vendor else (name,)
        if any(candidate[:len(query_words)] == query_words for candidate in names):
            direct.append(row)
    return direct


def _verified_titles(conn, params, term, *, acronym=False):
    rows = conn.execute(_VARIANTS, {**params, "term": term, "product_phrase": term}).fetchall()
    return [row for row in rows if title_evidence(term, row["title_norm"], row["vendor"]) >= 84
            or (acronym and term in tokens(row["title_norm"]))]


def _product_titles(conn, params, term, *, deadline):
    words = set(tokens(term))
    if not 2 <= len(words) <= 6 or words & {"для", "под", "без", "или", "не", "к", "от", "вместо"}:
        return []
    if perf_counter() >= deadline:
        return []
    try:
        with conn.transaction():
            rows = conn.execute(_VARIANTS, {**params, "term": term, "product_phrase": term}).fetchall()
    except QueryCanceled:
        return []
    own = [row for row in rows if (label := owned_title(row)) == row["title_norm"]
           or words <= set(tokens(label)) | set(tokens(row["vendor"]))]
    own = prefer_product_titles(own, term)
    direct = _matching_names(own, term)
    if direct:
        own = direct
    return sorted(own, key=lambda row: (-row["score"], len(row["title"]), row["doc_key"]))


def _supplier_titles(conn, params, term):
    rows = conn.execute(_SUPPLIER_TITLES, params).fetchall()
    if len(rows) > 700:
        return []
    scored = [(title_evidence(term, row["title_norm"], row["vendor"]), row) for row in rows]
    order = sorted((item for item in scored if item[0]), key=lambda hit: (-hit[0], len(hit[1]["title"]), hit[1]["doc_key"]))
    if not order:
        return []
    best = order[0][0]
    matches = [row for score, row in order if score == best]
    # Multiple one-edit or initials matches are insufficient to guess a product identity.
    return matches if best >= 84 or len(matches) == 1 else []


def _optional_titles(conn, params, term, *, supplier, deadline, acronym=False):
    remaining = int((deadline - perf_counter()) * 1000)
    if remaining < 5 or not tokens(term):
        return []
    try:
        with conn.transaction():
            timeout = conn.execute("SHOW statement_timeout").fetchone()["statement_timeout"]
            conn.execute("SELECT set_config('statement_timeout',%s,true)", (f"{remaining}ms",))
            rows = _verified_titles(conn, params, term, acronym=supplier and acronym)
            if not rows and supplier:
                rows = _supplier_titles(conn, params, term)
            conn.execute("SELECT set_config('statement_timeout',%s,true)", (timeout,))
            return rows
    except QueryCanceled:
        return []


def _glossary_titles(conn, glossary, params, intent, procurement, *, deadline):
    source = procurement.get("source") or compact_query(product_text(intent.lexical)[0])
    if params["kind"] == "hardware":
        return [], None
    ambiguous = {"проф", "корп", "тз", "кп", "по", "ос"}
    expansions = glossary.expansions(source, limit=12) if source not in ambiguous else []
    contextual = False
    if not expansions and not procurement.get("named"):
        matches = [item for item in glossary.contextual_sources(source) if item not in ambiguous]
        if len(matches) == 1 and not recovery_candidates(source):
            contextual = True
            source = matches[0]
            expansions = glossary.expansions(source, limit=12)
    for expansion in expansions:
        if contextual and expansion.kind != "one_way":
            continue
        target = text_key(expansion.query)
        consistent_acronym = (not procurement.get("named") and len(source) >= 3 and source.isascii()
                              and source.isalpha() and expansion.matched_source.isupper() and source in tokens(target))
        if expansion.kind == "group" and not (same_alias(source, target) or consistent_acronym):
            continue
        if [word for word in tokens(source) if word.isdigit()] != [word for word in tokens(target) if word.isdigit()]:
            continue
        if rows := _optional_titles(conn, params, target, supplier=False, deadline=deadline):
            return rows, target
    return [], None


def _topic_lookup(conn, params, topic, domestic):
    if params["kind"] and params["kind"] != topic.kind:
        return {**params, "category_scope": []}
    roots = [topic.category_id] if topic.category_id else [row["category_id"] for row in conn.execute("""
        SELECT category_id FROM catalog_categories WHERE replace(lower(name),'ё','е') ~ %(pattern)s
    """, {"pattern": topic.category_pattern})]
    scope = category_scope(conn, roots)
    allowed = params["category_scope"]
    if allowed is not None:
        accepted = set(allowed)
        scope = [category for category in scope if category in accepted]
    return {**params, "kind": topic.kind, "category_scope": scope, "topic_title": topic.title_pattern,
            "topic_label": topic.label, "domestic": domestic}


def _literal_catalog_topic(conn, literal, params):
    if not 1 <= len(tokens(literal)) <= 8:
        return None
    rows = conn.execute("""
        SELECT DISTINCT c.category_id,c.name,o.kind
        FROM catalog_categories c JOIN catalog_offers o USING(category_id)
        WHERE replace(lower(btrim(c.name)), 'ё', 'е')=%(label)s
          AND (%(kind)s::text IS NULL OR o.kind=%(kind)s)
          AND (%(category_scope)s::text[] IS NULL OR c.category_id=ANY(%(category_scope)s))
        ORDER BY c.category_id,o.kind LIMIT 2
    """, {**params, "label": literal}).fetchall()
    if len(rows) == 1:
        row = rows[0]
        return Topic(row["name"], "", re.compile(""), "", row["kind"], row["category_id"])
    if rows and len({row["kind"] for row in rows}) == 1:
        return Topic(rows[0]["name"], "^" + re.escape(literal) + "$", re.compile(""), "", rows[0]["kind"])
    return None


def _topic_offers(conn, params, topic, domestic, *, deadline, allow_outside_scope=True):
    remaining = int((deadline - perf_counter()) * 1000)
    if remaining < 5:
        return [], params
    try:
        with conn.transaction():
            timeout = conn.execute("SHOW statement_timeout").fetchone()["statement_timeout"]
            conn.execute("SELECT set_config('statement_timeout',%s,true)", (f"{remaining}ms",))
            scoped = _topic_lookup(conn, params, topic, domestic)
            rows = conn.execute(_TOPIC_OFFERS, scoped).fetchall() if scoped["category_scope"] else []
            if allow_outside_scope and not rows and params["vendor"] and topic.title_pattern and scoped["kind"] == topic.kind:
                # A vendor-defined feature can be named correctly in a different catalog branch.
                scoped = {**scoped, "category_scope": params["category_scope"]}
                rows = conn.execute(_TOPIC_OFFERS, scoped).fetchall()
            conn.execute("SELECT set_config('statement_timeout',%s,true)", (timeout,))
            return rows, scoped
    except QueryCanceled:
        return [], params


def _fact_offers(conn, params, topic, domestic, index, query, embedding, demand, *, deadline):
    remaining = int((deadline - perf_counter()) * 1000)
    if remaining < 5:
        return [], params
    try:
        with conn.transaction():
            timeout = conn.execute("SHOW statement_timeout").fetchone()["statement_timeout"]
            conn.execute("SELECT set_config('statement_timeout',%s,true)", (f"{remaining}ms",))
            scoped = _topic_lookup(conn, params, topic, domestic)
            candidates = set(scoped["category_scope"])
            if not candidates:
                conn.execute("SELECT set_config('statement_timeout',%s,true)", (timeout,))
                return [], scoped
            live = {}
            if demand.compatibility:
                for row in conn.execute(_COMPATIBLE_OFFERS, (list(demand.compatibility),)):
                    live.setdefault(row["offer_id"], set()).add(row["model"])
            ids = index.rank(query, embedding, candidates, demand, topic=topic, live_compatibility=live, limit=None)
            proven_type = (topic.category_id, topic.title_pattern) in index.memberships or demand.role in {
                "cpu_cooler", "document_feeder",
            }
            if proven_type:
                scoped = {**scoped, "topic_title": ""}
            statement = _TASK_OFFERS if scoped["hardware_specs"] else _TASK_OFFERS_WITHOUT_SPECS
            rows = conn.execute(statement, {**scoped, "fact_revision": index.revision,
                                "ranked_offers": ids}).fetchall() if ids else []
            conn.execute("SELECT set_config('statement_timeout',%s,true)", (timeout,))
            return rows, scoped
    except QueryCanceled:
        return [], params


_SPECIAL_VIDEO_MODE = re.compile(
    r"(?<!\w)(?:[48][kк]|[uw]?qhd|uhd|full ?hd|fhd|1080p|1440p|hdr\d*|vrr|\d{3,5}\s*[xх×]\s*\d{3,5}|"
    r"(?:hdmi|display\s?port)\s+\d(?:\.\d)?|[1-9]\d{1,3}\s*(?:hz|гц))(?!\w)", re.I,
)


_CONNECTOR_ONLY_VIDEO = frozenset({"native_hdmi_cable", "native_displayport_cable", "external_display"})
_NETWORK_MODE = re.compile(r"(?<!\w)(?:poe(?:\+{1,2})?|cat\.?\s*[5-8][ea]?|"
                           r"\d+(?:[.,]\d+)?\s*(?:gbe|gbps|гбит|mbps|мбит))(?!\w)", re.I)


def _supplemental_offers(conn, primary, target_scope, *, query=""):
    def read(source, load):
        try:
            with conn.transaction():
                return load()
        except DatabaseError as error:
            log.warning("Recommendation source unavailable source=%s db_error=%s", source, type(error).__name__)
            return []

    if not primary:
        return []
    catalog = read("catalog", lambda: catalog_addons(conn, primary, limit=12, scope=target_scope))
    blocked_rules = set()
    if _SPECIAL_VIDEO_MODE.search(query):
        blocked_rules.update(_CONNECTOR_ONLY_VIDEO)
    if _NETWORK_MODE.search(query):
        blocked_rules.add("ethernet_patch_cord")
    catalog = [item for item in catalog if item["evidence_detail"]["rule"] not in blocked_rules]
    software = read("software", lambda: software_addons(conn, primary))
    workplace = read("workplace", lambda: workplace_addons(conn, primary, query))
    workplace += read("red-workplace", lambda: red_workplace_addons(conn, primary, query))
    reviewed = read("vendor", lambda: recommend(conn, primary, limit=12, scope=target_scope, require_verified=True))
    verified = {(item["source_offer_id"], item["offer_id"]): {**item, "programmatically_verified": True}
                for item in workplace + catalog + software + reviewed}
    if not verified:
        return []
    paid = read("baskets", lambda: recommend_bought_together(
        conn, primary, limit=8, verified_pairs=verified,
    ))
    observed = []
    for item in paid:
        if match := verified.pop((item["source_offer_id"], item["offer_id"]), None):
            observed.append({**match, **item, "reason": match["reason"] + " " + item["reason"],
                             "evidence_url": match["evidence_url"], "source_url": match["source_url"]})
    offers = [*verified.values(), *observed]
    if target_scope is None:
        return offers
    try:
        with conn.transaction():
            eligible = conn.execute(f"""
                SELECT o.offer_id FROM catalog_offers o WHERE o.offer_id = ANY(%(offers)s) AND {_ELIGIBLE}
            """, {**target_scope, "offers": [item["offer_id"] for item in offers]})
            eligible_ids = {item["offer_id"] for item in eligible}
        return [item for item in offers if item["offer_id"] in eligible_ids]
    except DatabaseError as error:
        log.warning("Recommendation filters unavailable db_error=%s", type(error).__name__)
        return []


def _taxonomy_terms(conn, query, *, deadline):
    remaining = int((deadline - perf_counter()) * 1000)
    if remaining < 5 or len(tokens(query)) < 5 or not describes_task(query):
        return []
    try:
        with conn.transaction():
            timeout = conn.execute("SHOW statement_timeout").fetchone()["statement_timeout"]
            conn.execute("SELECT set_config('statement_timeout',%s,true)", (f"{min(remaining, 90)}ms",))
            candidates = conn.execute(_TAXONOMY_TERMS, {"query": query, "ignored": TAXONOMY_STOPWORDS}).fetchall()
            conn.execute("SELECT set_config('statement_timeout',%s,true)", (timeout,))
    except QueryCanceled:
        return []
    if not candidates:
        return []
    highest = (candidates[0]["hits"], candidates[0]["terms"])
    names = dict.fromkeys(row["name"] for row in candidates if (row["hits"], row["terms"]) == highest)
    return [Topic(name, "^" + re.escape(text_key(name)) + "$", re.compile("")) for name in names]


def _conversational_topics(conn, query, params, *, deadline, named_class=False):
    remaining = int((deadline - perf_counter()) * 1000)
    if remaining < 8 or not query:
        return []
    try:
        with conn.transaction():
            timeout = conn.execute("SHOW statement_timeout").fetchone()["statement_timeout"]
            conn.execute("SELECT set_config('statement_timeout',%s,true)", (f"{min(remaining, 50)}ms",))
            topics = catalogue_topics(conn, query, params, named_class=named_class)
            conn.execute("SELECT set_config('statement_timeout',%s,true)", (timeout,))
            return topics
    except QueryCanceled:
        return []


def _category_vote(rows, query):
    if len(tokens(query)) < 6 or not describes_task(query):
        return []
    near = [row for row in rows[:8] if row["score"] >= 0.85 and row["class_name"] and row["kind"] == "software"]
    if not near or near[0]["score"] < 0.88:
        return []
    class_name = near[0]["class_name"]
    cluster = [row for row in near if row["class_name"] == class_name]
    if len(cluster) < 3 or len(cluster) <= len(near) / 2:
        return []
    if len({row["vendor"] for row in cluster}) < 2:
        return []
    query_words = set(tokens(query)) - _GENERIC - set(tokens(TAXONOMY_STOPWORDS))
    catalog_terms = set(tokens(class_name))
    catalog_terms.update(word for row in cluster for word in tokens(row["title"]))
    if not any(len(word) >= 4 for word in query_words & catalog_terms):
        return []
    return cluster


def _product_term(term, params):
    if params["releases"]:
        return re.sub(r"\s+", " ", RELEASE.sub(" ", term)).strip(" ,") or term
    return term


def _version_candidates(conn, params):
    term = _product_term(params["term"], params)
    if term == params["term"] or len(tokens(term)) < 2:
        return []
    rows = conn.execute(_VARIANTS, {**params, "term": term, "product_phrase": term}).fetchall()
    return _matching_names(rows, term)


def _space_repairs(conn, query):
    words = list(re.finditer(r"[^\W\d_]+", query))
    spans = []
    for left, right in zip(words, words[1:]):
        if not query[left.end():right.start()].isspace() or min(len(left[0]), len(right[0])) > 4:
            continue
        joined = left[0] + right[0]
        if 4 <= len(joined) <= 24:
            spans.append((left.start(), right.end(), joined))
    if not spans:
        return
    known = {row["term"] for row in conn.execute("SELECT term FROM catalog_title_terms WHERE term=ANY(%s)",
                                                ([text_key(word) for _, _, word in spans],))}
    for start, end, word in spans:
        if text_key(word) in known:
            repaired = query[:start] + word + query[end:]
            yield Recovery(repaired, repaired, "separator")


def _shopper_term(term):
    reduced = re.sub(r"^(?:(?:народ|ребят[а]?|мужики|пожалуйста|подскажите|есть|ищу|нам бы|где|взять|раздобыть|на)[,\s]+)+", "", term)
    reduced = re.sub(r"[\s,]+(?:есть|для работы|чтоб архивы распаковывать)[?!]*$|[?!]+$", "", reduced)
    return reduced.strip(" ,") or term


def _recover(conn, query, intent, params, filters, *, missing, deadline):
    candidates = recovery_candidates(query)
    if missing:
        candidates.extend(layout_candidates(query))
    seen = {params["term"]}
    for candidate in chain(candidates[:5], islice(_space_repairs(conn, query), 4)):
        if perf_counter() >= deadline:
            break
        alternate, _ = prepare_intent(conn, interpret(candidate.query))
        resolved = effective_filters(alternate, filters)
        if resolved is None or (alternate.filters != intent.filters
                                and candidate.method != "keyboard_layout_typo"):
            continue
        repaired = search_parameters(conn, alternate, resolved, inventory=params["inventory"])
        term = _shopper_term(repaired["term"])
        if term in seen:
            continue
        seen.add(term)
        repaired = _with_layout(conn, repaired, term)
        rows = conn.execute(_LEXICAL, repaired).fetchall()
        best = _matching_names(rows, _product_term(term, repaired)) or _version_candidates(conn, repaired)
        if best:
            return best, term, candidate, repaired
    return [], None, None, params


def _optional_recovery(conn, query, intent, params, filters, *, missing, deadline):
    remaining = int((deadline - perf_counter()) * 1000)
    if remaining < 5:
        return [], None, None, params
    try:
        with conn.transaction():
            timeout = conn.execute("SHOW statement_timeout").fetchone()["statement_timeout"]
            conn.execute("SELECT set_config('statement_timeout',%s,true)", (f"{remaining}ms",))
            result = _recover(conn, query, intent, params, filters, missing=missing, deadline=deadline)
            conn.execute("SELECT set_config('statement_timeout',%s,true)", (timeout,))
            return result
    except QueryCanceled:
        return [], None, None, params


def effective_filters(intent, filters, refinements=None):
    resolved = filters.copy()
    for conditions in (intent.filters, refinements or {}):
        for key, value in conditions.items():
            if key in {"min_price", "max_price"} and resolved.get(key) is not None:
                combine = max if key == "min_price" else min
                resolved[key] = combine(value, resolved[key])
                continue
            choices = list_values(resolved.get(key))
            if choices is not None and value not in choices:
                return None
            resolved[key] = value
    if resolved.get("min_price") is not None and resolved.get("max_price") is not None:
        if resolved["min_price"] > resolved["max_price"]:
            return None
    return resolved


def _with_layout(conn, params, term):
    """Rebind an overridden lexical term together with its layout variant."""
    return {**params, "term": term, "layout_term": _layout_term(conn, term)}


def _deletion_keys(word):
    """SymSpell-style keys: the word and every one-character deletion."""
    return {word, *(word[:index] + word[index + 1:] for index in range(len(word)))}


def _layout_term(conn, term):
    """Build a catalog-anchored OR alternative for wrong-layout words."""
    probes = {word for word in tokens(term) if len(word) >= 4 and word.isalpha()}
    for word in tuple(probes):
        for candidate in layout_candidates(word):
            probes.add(candidate.query)
    if not probes:
        return term
    rows = conn.execute(
        "SELECT term, document_count FROM catalog_title_terms WHERE term = ANY(%s)",
        (list(probes),),
    ).fetchall()
    known = {row["term"] for row in rows}
    counts = {row["term"]: row["document_count"] for row in rows}
    nearby = {}
    for word in tokens(term):
        if len(word) < 4 or not word.isalpha() or word in known:
            continue
        keys = set()
        for candidate in layout_candidates(word):
            keys.update(_deletion_keys(candidate.query))
        if not keys:
            continue
        near_rows = conn.execute(
            "SELECT term, document_count FROM catalog_title_terms WHERE typo_keys && %s",
            (list(keys),),
        ).fetchall()
        nearby[word] = [row["term"] for row in near_rows]
        for row in near_rows:
            known.add(row["term"])
            counts[row["term"]] = row["document_count"]
    return composed_variant_terms(term, known, counts, nearby) or term


def search_parameters(conn, intent, resolved, *, equipment_request=None, inventory=None):
    query_kind = "hardware" if equipment_request else resolved.get("kind", intent.kind)
    equipment = _category_constraints(intent, query_kind)
    term = _lexical_terms(intent, equipment)
    subject = requested_text(intent.lexical)
    hardware = query_kind == "hardware" or (query_kind is None and any(
        topic.kind == "hardware" for topic in topics_for(focused_terms(subject), HARDWARE_TOPICS)[0]
    ))
    spec_args = {"hardware_specs": []}
    if hardware:
        specs = parse_requested_specs(intent.lexical, category_id=equipment_request.category_id if equipment_request else None)
        if specs.constraints:
            spec_args = specs.sql_args
            query_kind = "hardware"
            term = compact_query(specs.lexical) or term
    for key in ("duration", "platform"):
        values = list_values(resolved.get(key))
        if values and len(values) == 1:
            term = re.sub(r"(?<!\w)(?:на\s+)?" + re.escape(values[0]) + r"(?!\w)", " ", term).strip() or term
    inventory = inventory or ("unavailable" if resolved.get("available") is False else "priced")
    default_stock = None if inventory == "quote" else True
    params = {"term": term, "kind": query_kind, "available": resolved.get("available", default_stock),
              "offer_family": resolved.get("offer_family"),
              "inventory": inventory,
              "prefer_base_license": not (resolved.get("license_type") or re.search(
                  r"\b(?:поддержк\w*|поддержани\w*|продлен\w*|обновлен\w*|продлить|обновить|upgrade|renewal|support)\b",
                  intent.literal,
              )),
              "equipment": equipment, "category_scope": category_scope(conn, resolved.get("category_id")),
              "min_price": resolved.get("min_price"), "max_price": resolved.get("max_price"),
              "min_seats": resolved.get("min_seats"),
              "topic_title": "",
              "releases": list(dict.fromkeys(RELEASE.findall(intent.literal)))[:3] if query_kind != "hardware" else [],
              "context_pattern": "",
              "title_anchors": [], "license_counts": [], "preferred_prefix": "microsoft 365 для семьи" if intent.literal == "365" else None,
              "code": intent.exact_code, "numeric_code": bool(intent.exact_code and len(intent.exact_code) >= 6 and intent.exact_code.isdigit()),
              "cap": LANE_SIZE}
    params.update(spec_args)
    params.update({name: list_values(resolved.get(name)) for name in
                   ("vendor", "license_type", "platform", "duration", "edition", "organization_type")})
    if re.search(r"\bwindows\s+server\b", term):
        params["title_anchors"] = [word for word in tokens(term) if word.isdigit() or word in
                                   {"windows", "server", "datacenter", "standard", "essential", "essentials"}]
    return params


def guidance_for(intent, filters, result):
    if result["status"] == "navigation":
        return None
    if result["status"] == "ok":
        if intent.literal not in {"сервер", "серверы", "серверное оборудование"}:
            return None
        choices = {"86563": ("Стоечные", "стоечный сервер"), "87093": ("Башенные", "башенный сервер"),
                   "87268": ("Микросерверы", "микросервер"), "87276": ("Лезвийные", "blade-сервер")}
        categories = result.get("guide_categories", {item["category_id"] for item in result["primary"] if item.get("category_id")})
        options = [{"label": label, "query": query} for category, (label, query) in choices.items() if category in categories]
        return {"question": "Какой сервер вам нужен?", "options": options} if options else None
    if clarification := dead_end_guidance(intent, filters, result):
        return clarification
    if result["reason"] == "conflicting_constraints":
        return {"question": "Какое условие должно действовать? В запросе и в витрине выбраны разные параметры.",
                "options": [{"label": "Изменить запрос", "action": "edit"},
                            {"label": "Проверить условия витрины", "action": "filters"}]}
    if result["reason"] == "no_named_offer":
        return {"question": "Не нашли такое предложение с указанными условиями. Можете уточнить название, производителя или артикул?",
                "options": [{"label": "Уточнить запрос", "action": "edit"}]}
    if result.get("directions"):
        return {"question": "Что именно вы хотите подобрать?",
                "options": result["directions"] + [{"label": "Уточнить задачу", "action": "edit"}]}
    if result["suggestions"] and not intent.filters and not RELEASE.search(intent.literal) and result["reason"] != "too_short":
        return {"question": "Вы ищете один из этих товаров?",
                "options": [{"label": title, "query": title} for title in result["suggestions"][:3]] +
                           [{"label": "Уточнить запрос", "action": "edit"}]}
    if result["route"] == "exact":
        return {"question": "Можете проверить артикул или указать производителя и модель?",
                "options": [{"label": "Уточнить артикул", "action": "edit"}]}
    if filters or intent.filters:
        options = [{"label": "Изменить запрос", "action": "edit"}]
        if filters:
            options.append({"label": "Проверить условия витрины", "action": "filters"})
        return {"question": "Не нашли подходящих предложений с этими условиями. Что можно уточнить?", "options": options}
    return {"question": "Что вам нужно найти? Напишите название, производителя или задачу, которую должен решить товар.",
            "options": [{"label": "Уточнить запрос", "action": "edit"}]}


def _question_options(conn, intent, params):
    if intent.filters or params["releases"] or params["title_anchors"] or params["kind"] == "hardware":
        return []
    phrases = ()
    if re.search(r"\b(?:защит\w*|безопасност\w*|инфобез\w*)\b", intent.literal):
        phrases = ("антивирус", "межсетевой экран", "сканер уязвимостей")
    elif re.search(r"\b(?:бэкап\w*|бекап\w*|backup|резерв\w*)\b", intent.literal):
        phrases = ("резервное копирование", "Кибер Бэкап")
    elif intent.literal in _LICENSE_QUESTIONS:
        phrases = ("Microsoft Office", "Astra Linux", "антивирус")
    options = []
    for phrase in phrases:
        found = conn.execute(_LEXICAL, {**_with_layout(conn, params, text_key(phrase)), "cap": 1}).fetchone()
        if found:
            options.append({"label": phrase[:1].upper() + phrase[1:], "query": phrase})
    return options


def _inventory_rows(conn, selector, selected, revision, params, *, limit=None, ranked=None):
    ids = selector.rank(selected) if ranked is None else ranked
    if not ids:
        return [], 0
    live = {**params, "kind": "hardware", "topic_label": "", "domestic": False, "equipment": None,
            "releases": [], "ranked_offers": ids, "fact_revision": revision, "cap": limit or len(ids)}
    rows = conn.execute(_TASK_OFFERS_WITHOUT_SPECS, live).fetchall()
    seen, first, additional = set(), [], []
    for row in rows:
        code = row.get("model_identity")
        if code and any(len(word) >= 4 and code.startswith(word) and code != word
                        for word in row["title_norm"].split()
                        if re.search(r"[a-z]-[a-z]|[a-z]\d", word)):
            # Some hardware pages carry the same shortened title for different
            # manufacturer models. Expose the verified code to distinguish them.
            if code not in row["title_norm"]:
                row["title"] += " · " + code.upper()
                row["title_norm"] += " " + code
        family = selector.model_families.get(row["offer_id"]) or row["doc_key"]
        if family != row["doc_key"]:
            row["hardware_family"] = family
        (additional if family in seen else first).append(row)
        seen.add(family)
    return diversify(first) + additional, len(ids)


def _inventory_guidance(conn, query, selected, selector, revision, params, filters):
    fields = list(dict.fromkeys(key for group, _, _ in selected.numbers for key in group))
    fields += list(dict.fromkeys(word for word, _ in selected.required))
    detail = ", ".join(fields[:4])
    question = (f"Какие из условий можно изменить ({detail})?" if detail
                else "Можно уточнить модель или выбрать другого производителя?")
    options = []
    if selected.vendor and "vendor" not in filters and (selected.numbers or selected.required):
        other_query = re.sub(r"(?<![\w-])" + re.escape(selected.vendor) + r"(?![\w-])", "", query, flags=re.I)
        other_query = re.sub(r"\s+", " ", other_query).strip()
        other = selector.plan(interpret(other_query).lexical)
        if (other and not other.vendor and other.scope == selected.scope and other.numbers == selected.numbers
                and other.required == selected.required and other.excluded == selected.excluded
                and other.unresolved == selected.unresolved):
            hits, _ = _inventory_rows(conn, selector, other, revision, {**params, "vendor": None}, limit=1)
            if hits:
                options.append({"label": "Сравнить другие бренды с этими параметрами",
                                "query": other_query, "action": "select"})
    options.append({"label": "Изменить условия", "action": "edit"})
    return {"question": question, "options": options, "follow_up": True}


def named_family_parameters(conn, intent, resolved, inventory, family, *, fixed_license=False):
    params = search_parameters(conn, replace(intent, kind="software"), resolved, inventory=inventory)
    releases = list(identity_releases(intent.literal, family.identity))
    if family.release and family.release not in releases:
        releases.append(family.release)
    params.update(family_docs=list(family.docs), kind="software", equipment=None,
                  title_anchors=list(family.qualifiers), releases=releases)
    counts = dict((unit, amount) for amount, unit in family.counts)
    if "user" in counts:
        params["min_seats"] = max(params["min_seats"] or 0, counts["user"])
    license_counts = {"device": r"(?:пк\M|компьютер[[:alpha:]]*|устройств[[:alpha:]]*)",
                      "projector": r"проектор[[:alpha:]]*"}
    params["license_counts"] = [rf"\m{counts[unit]}[- ]?{pattern}" for unit, pattern in license_counts.items()
                                if unit in counts]
    constraints = {}
    if family.duration:
        constraints["duration"] = [family.duration]
    if family.academic:
        constraints["organization_type"] = ["академическая"]
    elif family.business:
        constraints["organization_type"] = ["коммерческая"]
    if family.subscription:
        constraints["license_type"] = ["подписка"]
    elif family.initial and not fixed_license:
        constraints["license_type"] = ["полная версия", "базовая", "full"]
    for key, values in constraints.items():
        existing = params.get(key)
        if key == "license_type" and family.initial and not fixed_license and existing == ["полная версия"]:
            existing = None
        params[key] = [value for value in values if existing is None or value in existing]
    return params


def supplementary_groups(conn, primary, alternatives, filters, query="", limit=4):
    groups = {"complements": [], "bought_together": []}
    if not primary:
        return groups
    target_scope = search_parameters(conn, interpret(""), filters, inventory="priced") if filters else None
    supplemental = _supplemental_offers(conn, primary, target_scope, query=query)
    sources = {item["offer_id"]: item for item in primary}
    # Fill an actual dependency before an optional cable. An active campaign
    # breaks ties between eligible options; catalog price alone is not margin.
    supplemental.sort(key=lambda item: (
        item.get("relation") not in {"compatible_with", "bought_together"},
        offer_promotion(item) is None,
    ))
    occupied = {item["doc_key"] for item in chain(primary, alternatives)}
    purposes = {section: set() for section in groups}
    first, postponed = [], []
    for item in supplemental:
        purpose = (item.get("evidence_detail") or {}).get("rule") or item.get("category_id")
        section = "bought_together" if item.get("relation") == "bought_together" else "complements"
        if purpose and purpose in purposes[section]:
            postponed.append(item)
        else:
            first.append(item)
            purposes[section].add(purpose)
    supplemental = [*first, *postponed]
    for item in supplemental:
        source = sources.get(item["source_offer_id"])
        if source is None or not item.get("offer_id") or item["doc_key"] in occupied:
            continue
        section = "bought_together" if item.get("relation") == "bought_together" else "complements"
        if len(groups[section]) >= limit:
            continue
        occupied.add(item["doc_key"])
        groups[section].append(mark_promotion({
            **item, "availability": True, "evidence_url": item.get("evidence_url") or item.get("source_url"),
            "anchor": {"offer_id": source["offer_id"], "title": source["title"], "url": source.get("url")},
        }))
    return groups


def add_supplements(conn, result, filters, query):
    result.update(supplementary_groups(conn, result["primary"], result["alternatives"], filters, query))


def _attach_family_counts(conn, cards, params, demand):
    # The variant endpoint cannot carry offer-level proof for a hardware task.
    if not demand.hard and not demand.role:
        family_counts(conn, cards, params)


def _known_replacement(conn, query, filters):
    intent = interpret(query)
    if not intent.exact_code or offer_demand(query).hard or parse_requested_specs(intent.lexical).constraints:
        return []
    resolved = effective_filters(intent, filters)
    if resolved is None:
        return []
    try:
        with conn.transaction():
            params = search_parameters(conn, intent, resolved, inventory="priced")
            anchors = conn.execute("""
                SELECT offer_id,vendor,vendor_code_norm FROM catalog_offers
                WHERE kind='hardware'
                  AND (vendor_code_norm=%(code)s OR (%(numeric_code)s AND offer_id=%(code)s))
                LIMIT 2
            """, params).fetchall()
            if len(anchors) != 1:
                return []
            anchor = anchors[0]
            # A numeric offer ID can resolve the anchor. Candidate matching uses the verified vendor SKU.
            params["code"] = anchor["vendor_code_norm"]
            return [{**item, "relation": "functional_analog"}
                    for item in analogous_offers(conn, anchor, params, limit=4)]
    except DatabaseError as error:
        log.warning("Functional analogs unavailable db_error=%s", type(error).__name__)
        return []


def _compare_software(conn, query, filters, choice, settings):
    started = perf_counter()
    intent = interpret(query)
    inventory = "unavailable" if filters.get("available") is False else "priced"
    result = {"query": query, "status": "clarify", "reason": "ambiguous_query", "route": "clarify",
              "primary": [], "alternatives": [], "complements": [], "bought_together": [], "suggestions": [],
              "facets": {}, "minimum_products": 4, "next_limit": None, "inventory": inventory,
              "distinct_products": 0, "minimum_distinct_met": False,
              "guidance": {"question": choice.question, "options": [{"label": "Уточнить условия", "action": "edit"}],
                           "follow_up": True}}
    resolved = effective_filters(intent, filters)
    if choice.category_pattern and resolved is not None and resolved.get("kind", "software") == "software":
        if choice.seats:
            resolved["min_seats"] = max(resolved.get("min_seats", 0), choice.seats)
        topic = Topic(choice.label, choice.category_pattern, re.compile(""), choice.title_pattern, "software")
        deadline = started + settings.query_budget_ms / 1000
        clean_intent = replace(intent, exact_code=None, literal=choice.label, lexical=choice.label,
                               alternate=None, equipment_only=False, kind="software")
        tiers = [inventory]
        if inventory == "priced" and not {"min_price", "max_price"} & resolved.keys():
            tiers.append("quote")
        for tier in tiers:
            params = search_parameters(conn, clean_intent, resolved, inventory=tier)
            rows, _ = _topic_offers(conn, params, topic, False, deadline=deadline, allow_outside_scope=False)
            if rows:
                result.update(inventory=tier, status="ok", reason="catalog_match", route="catalog_capability",
                              alternatives=[{**item, "relation": "functional_analog"} for item in
                                            _cards(rows, 4, "Вариант той же задачи для сравнения")])
                break
    result["top_four"] = top_four(result)
    result["minimum_met"] = len(result["top_four"]) == 4
    result["timings_ms"] = {"total": round((perf_counter() - started) * 1000, 2)}
    return result


def search(conn, query, filters, limit, mode, semantic, settings, *, trace=False, offer_index=None):
    if conn is not None and (choice := software_choice(query)):
        return _compare_software(conn, query, filters, choice, settings)
    options = {"trace": trace, "offer_index": offer_index}
    inventory = "unavailable" if filters.get("available") is False else "priced"
    result = _search_pass(conn, query, filters, limit, mode, semantic, settings, inventory=inventory, **options)
    if (conn is None or inventory != "priced" or result["primary"]
            or result["reason"] not in {"no_candidates", "no_eligible_offers", "no_named_offer"}
            or (result["route"] == "exact" and result["reason"] == "no_candidates")):
        return result
    if not ({"min_price", "max_price"} & (filters.keys() | interpret(query).filters.keys())):
        try:
            with conn.transaction():
                reserve = _search_pass(conn, query, filters, limit, mode, semantic, settings, inventory="quote", **options)
            if reserve["primary"]:
                reserve["timings_ms"]["priced_search"] = result["timings_ms"].get("total", 0)
                result = reserve
            else:
                result["timings_ms"]["quote_search"] = reserve["timings_ms"].get("total", 0)
        except DatabaseError as error:
            log.warning("Quote inventory unavailable db_error=%s", type(error).__name__)
    if alternatives := _known_replacement(conn, query, filters):
        result["alternatives"] = alternatives
        result["top_four"] = top_four(result)
        result["minimum_met"] = len(result["top_four"]) == 4
    return result


def _search_pass(conn, query, filters, limit, mode, semantic, settings, *, inventory, trace=False, offer_index=None):
    started = perf_counter()
    timings = {}
    result = {"query": query, "status": "no_match", "reason": "no_candidates", "route": "lexical",
              "primary": [], "alternatives": [], "complements": [], "bought_together": [], "suggestions": [], "facets": {},
              "timings_ms": timings, "minimum_products": 4, "minimum_met": False, "next_limit": None,
              "inventory": inventory}

    intent = interpret(query)
    demand = OfferDemand()

    def finish():
        result["top_four"] = top_four(result)
        result["minimum_met"] = len(result["top_four"]) == result["minimum_products"]
        result["distinct_products"] = len({offer.get("hardware_family") or offer["doc_key"] for offer in result["primary"]})
        result["minimum_distinct_met"] = result["distinct_products"] >= result["minimum_products"]
        guidance = result.get("guidance") or guidance_for(intent, filters, result)
        if demand.hard and result["reason"] == "no_eligible_offers" and guidance:
            question = ("Какую модель оборудования нужно проверить на совместимость?"
                        if demand.compatibility else "Какие разъёмы или характеристики обязательны?")
            guidance["question"] = f"В карточках нет подтверждения всех условий. {question}"
        if guidance:
            result["guidance"] = guidance
        result.pop("directions", None)
        result.pop("guide_categories", None)
        timings["total"] = round((perf_counter() - started) * 1000, 2)
        return result

    timings["normalize"] = round((perf_counter() - started) * 1000, 2)
    if intent.navigation and not any(key != "available" for key in filters):
        result.update(status="navigation", route="navigation", reason="catalog_navigation",
                      navigation={"title": "Вебинары Softline", "url": intent.navigation})
        return finish()
    if len(intent.literal) < 2 or not tokens(intent.literal):
        result.update(status="clarify", route="clarify", reason="too_short",
                      suggestions=["Укажите название товара, производителя или артикул"])
        return finish()
    if is_repeated_input(intent.literal):
        return finish()
    if is_unspecified_product_request(intent):
        result.update(status="clarify", reason="unspecified_product", route="clarify")
        return finish()
    if incompatible_factory_os(intent.literal) or conflicting_screen_sizes(intent.literal):
        result.update(status="clarify", reason="conflicting_constraints", route="clarify")
        return finish()
    models = getattr(offer_index, "models", None)
    model = models.find(query) if models else None
    function = function_topic(query)
    if model and filters.get("kind", model.kind) != model.kind:
        result.update(status="clarify", reason="conflicting_constraints", route="exact")
        return finish()
    catalog_names = getattr(offer_index, "catalog_names", None)
    mention = None
    declared = None
    if (not model and catalog_names and filters.get("kind") != "hardware" and not intent.explicit_code
            and not structured_code(intent.exact_code)):
        named = catalog_names.find(query)
        if not named:
            declared = declared_software_identity(query)
            if not declared and not function and not has_standard_license_term(query):
                mention = catalog_names.find_in_sentence(query)
        named = named or mention
    else:
        named = None
    if named or declared:
        conditions = intent if mention or declared else interpret("")
        refinements = None if mention or declared else {key: value for key, value in intent.filters.items()
                                                        if key in {"min_price", "max_price", "available"}}
        scope = effective_filters(conditions, {**filters, "kind": "software"}, refinements)
        if scope is not None:
            params = search_parameters(conn, conditions, scope, inventory=inventory)
            params.update(kind="software", equipment=None)
            if declared:
                term, proof = declared
                rows = conn.execute(_DECLARED_SOFTWARE, {**params, "named_term": term, "variant_proof": proof}).fetchall()
            elif mention:
                params.update(named_doc=named.doc_key,
                              title_anchors=[word for word in mention.anchors if not re.search(r"[.,]\d", word)])
                params["variant_proof"] = variant_proof(query, mention.role)
                params["releases"] = list(dict.fromkeys([*params["releases"],
                    *(word.replace(",", ".") for word in mention.anchors if re.fullmatch(r"\d+[.,]\d+", word))]))
                rows = conn.execute(_MENTION_OFFER, params).fetchall()
            else:
                params.update(named_doc=named.doc_key,
                              name_signature=" ".join(re.findall(r"[^\W_]+", text_key(named.title))))
                rows = conn.execute(_VERBATIM_OFFER, params).fetchall()
            if rows:
                result.update(status="ok", reason="catalog_match", route="catalog_title", primary_total=len(rows))
                result["primary"] = _primary_page(result, rows, limit, "Название и условия совпадают с карточкой")
                result["facets"] = _facet_values(result["primary"])
                if mention and mention.correction:
                    result["correction"] = {"query": mention.correction, "label": mention.correction}
                elif named and not mention and named.corrected:
                    result["correction"] = {"query": named.title, "label": named.title}
                # Pagination of other offers in this family needs the original
                # query to be resolved and checked, like any other family search.
                add_supplements(conn, result, filters, intent.literal)
                return finish()
        if mention or declared:
            result.update(route="catalog_title", reason="no_eligible_offers" if scope is not None else "conflicting_constraints")
            return finish()
    if (intent.kind == "software" and not intent.filters and "kind" not in filters
            and not intent.explicit_code):
        purchase = requested_text(task_frames(intent.literal).goal)
        if typed_purchase_topic(purchase) and requested_values(purchase) and interpret(purchase).kind != "software":
            intent = replace(intent, kind="hardware")
    if (intent.kind != "software" and not intent.explicit_code and "kind" not in filters
            and requests_software(intent.literal)
            and not typed_purchase_topic(requested_text(intent.literal), exact=True)):
        intent = replace(intent, kind="software")
    intent, procurement = prepare_intent(conn, intent)
    if procurement.get("unknown_supplier"):
        result.update(reason="no_named_offer", route="clarify")
        return finish()
    resolved = effective_filters(intent, filters)
    if resolved is None:
        result.update(reason="conflicting_constraints")
        return finish()
    if not intent.explicit_code and any(spec.field in {"refresh_hz", "native_resolution"}
                                        for spec in parse_requested_specs(intent.lexical).constraints):
        if resolved.get("kind") == "software":
            result.update(reason="conflicting_constraints")
            return finish()
        resolved["kind"] = "hardware"
        intent = replace(intent, kind="hardware")
    if conn is not None and (model or (not intent.explicit_code and not structured_code(intent.exact_code))):
        if model and model.unverified_conditions:
            result.update(reason="no_eligible_offers", route="exact", guidance={
                "question": "Нашли модель по каталогу. Все указанные характеристики требуют подтверждения.",
                "options": [{"label": "Изменить запрос", "action": "edit"}],
            })
            return finish()
        embedded = model.code if model else embedded_model(conn, intent.literal)
        if embedded:
            intent = replace(intent, exact_code=embedded, explicit_code=True,
                             kind=model.kind if model else resolved.get("kind"), equipment_only=False)
            if model:
                resolved["kind"] = model.kind
        elif requires_exact_part_number(query):
            result.update(route="exact")
            return finish()
    names = getattr(offer_index, "family_names", None)
    family, repaired_name = None, None
    if (names and not function and not intent.explicit_code and not structured_code(intent.exact_code)
            and resolved.get("kind") != "hardware"):
        family = names.match(query)
        if family is None and (repair := names.recover(query)):
            repaired_name, family = repair
    if family:
        if conflicting_purchases(query, family):
            result.update(status="clarify", reason="conflicting_constraints", route="clarify")
            return finish()
        params = named_family_parameters(conn, intent, resolved, inventory, family, fixed_license="license_type" in filters)
        rows = conn.execute(_NAMED_FAMILIES, params).fetchall()
        result["primary_total"] = len(rows)
        result["primary"] = _primary_page(result, rows, limit, "Семейство и условия лицензии из каталога")
        if rows:
            result.update(status="ok", reason="catalog_match", route="catalog_title", facets=_facet_values(result["primary"]))
            if repaired_name:
                result["correction"] = {"query": repaired_name, "label": repaired_name}
            family_counts(conn, result["primary"], params)
            add_supplements(conn, result, filters, intent.literal)
        else:
            result.update(reason="no_eligible_offers", route="clarify")
        return finish()
    if (not intent.explicit_code and not structured_code(intent.exact_code)
            and not (procurement.get("supplier") or procurement.get("quoted"))
            and function and filters.get("kind", function.kind) == function.kind):
        # Merely mentioning the current server or scanner does not make the
        # requested software an equipment purchase.
        scope = {**resolved, "kind": function.kind}
        params = search_parameters(conn, replace(intent, kind=function.kind, equipment_only=False), scope,
                                   inventory=inventory)
        params.update(equipment=None)
        deadline = started + settings.query_budget_ms / 1000
        conditions = function_requirements(function, query)
        demand = offer_demand(query) if function.kind == "hardware" else OfferDemand()
        if conditions:
            demand = replace(demand, values=(*demand.values, *conditions))
        if demand.hard:
            rows, proven = (_fact_offers(conn, params, function, False, offer_index, query, None, demand,
                                        deadline=deadline) if offer_index is not None else ([], params))
            if not rows:
                result.update(reason="no_eligible_offers", route="clarify")
                return finish()
        else:
            rows, proven = _topic_offers(conn, params, function, False, deadline=deadline, allow_outside_scope=False)
        if rows:
            result["primary"] = _primary_page(result, rows, limit, function.label)
            result.update(status="ok", reason="catalog_match", route="catalog_capability",
                          facets=_facet_values(result["primary"]))
            family_counts(conn, result["primary"], proven)
            add_supplements(conn, result, filters, intent.literal)
        else:
            result.update(reason="no_eligible_offers", route="clarify")
        return finish()
    selector = getattr(offer_index, "inventory_selection", None)
    if selector and not intent.explicit_code and resolved.get("kind") != "software":
        # The snapshot proves the offer-level conjunction. Live SQL rechecks price,
        # inventory, host filters and snapshot revision before any display cutoff.
        raw = interpret(query)
        selected = selector.plan(raw.alternate or raw.lexical, vendor_filter=resolved.get("vendor"))
        ranked = selector.rank(selected) if selected else []
        evidence = getattr(selector, "evidence", None)
        if not ranked and evidence:
            recovered = evidence.retrieve(query, selected)
            if recovered is not None:
                selected, ranked = evidence.selection(selected, recovered)
        if selected:
            params = search_parameters(conn, replace(intent, kind="hardware"), resolved, inventory=inventory)
            rows, candidates = _inventory_rows(conn, selector, selected, offer_index.revision, params, ranked=ranked)
            result["route"] = "catalog_capability"
            result["primary"] = _primary_page(result, rows, limit, "Соответствует условиям по данным карточки")
            if trace:
                result["offer_selection"] = {"vendor": selected.vendor, "categories": selected.scope,
                    "numeric_fields": [keys for keys, _, _ in selected.numbers],
                    "required": [word for word, _ in selected.required], "title_terms": selected.unresolved,
                    "candidates": candidates, "eligible": len(rows)}
            if result["primary"]:
                result.update(status="ok", reason="catalog_match", facets=_facet_values(result["primary"]))
                add_supplements(conn, result, filters, intent.literal)
            else:
                result.update(status="clarify", reason="no_eligible_offers", route="clarify")
                result["guidance"] = _inventory_guidance(conn, query, selected, selector, offer_index.revision, params, filters)
            return finish()
    equipment_request, possible_purposes = None, []
    semantic_purposes_need_confirmation = False
    purpose_embedding = None
    task_embedding = None
    task_goal = None
    retail_hardware = False
    generic = not procurement.get("named") or (procurement.get("supplier") and not procurement.get("quoted"))
    if (generic and not intent.explicit_code and resolved.get("kind", intent.kind) != "software"
            and not structured_code(intent.exact_code)
            and (not RELEASE.search(intent.literal) or parse_requested_specs(intent.lexical).constraints
                 or requested_values(intent.literal))):
        subject = procurement.get("source") or intent.literal
        function = task_subject(subject) if semantic and semantic.task_catalog and mode != "lexical" else None
        frame = function[0] if function else task_frames(subject)
        if 2 <= len(tokens(subject)) <= 8 and not has_search_choices(subject):
            typed = typed_purchase_topic(subject)
            brand_source = intent.alternate or intent.lexical
            brand = stated_vendor(conn, brand_source) if typed else None
            base = re.sub(rf"(?<![\w-]){re.escape(brand)}(?![\w-])", " ", brand_source) if brand else ""
            exact_brand_class = brand and typed_purchase_topic(base.strip(), exact=True)
            if typed and (exact_brand_class or parse_requested_specs(intent.lexical).constraints
                          or (offer_index and offer_demand(subject).hard)):
                equipment_request = typed
                retail_hardware = True
                if "vendor" not in resolved and brand:
                    resolved["vendor"] = brand
        if offer_index and offer_index.revision and len(tokens(subject)) >= 3:
            goal = frame.goal
            if not has_search_choices(goal):
                demand = offer_demand(goal, rejected=frame.rejected)
                if trace and demand.values:
                    result["offer_constraint_fields"] = list(dict.fromkeys(rule.key for rule in demand.values))
                if demand.conflicting:
                    result.update(status="clarify", reason="conflicting_constraints", route="clarify")
                    return finish()
                if demand.hard or demand.role or function:
                    task_goal = goal
                    equipment_request = demand_topic(demand, load_task_profiles()) or equipment_request
                if not equipment_request and demand.values:
                    equipment_request = typed_purchase_topic(goal)
        equipment_request = equipment_request or hardware_request(frame.goal)
        if not equipment_request and demand.hard:
            equipment_request = hardware_request(f"нужен {task_goal}")
        if not equipment_request:
            possible_purposes = task_matches(subject)
            if len(possible_purposes) == 1:
                equipment_request = possible_purposes[0]
        needs_type = not equipment_request and not possible_purposes
        needs_similarity = task_goal and not (demand.hard or demand.role)
        if function and (needs_type or needs_similarity):
            frame, disjunction = function
            content = f"{frame.goal}. Уже имеется: {frame.context}" if frame.context else frame.goal
            phase = perf_counter()
            remaining = settings.query_budget_ms / 1000 - (phase - started)
            embedding = semantic.encode(content, min(remaining, 0.09), wait=0.05)
            if embedding is not None:
                task_embedding = embedding
                if content == intent.literal and not intent.alternate:
                    purpose_embedding = embedding
                if trace or needs_type:
                    scope = category_scope(conn, resolved.get("category_id"))
                    ranked = semantic.task_catalog.rank(frame.goal, embedding, category_scope=None if scope is None else set(scope))
                    if trace:
                        result["task_candidates"] = [item.trace() for item in ranked]
                    if not equipment_request and not possible_purposes:
                        task_topic, options = select_task(ranked, disjunction=disjunction,
                                                         offer_index=offer_index, demand=demand,
                                                         available=resolved.get("available", None if inventory == "quote" else True),
                                                         inventory=inventory)
                        if task_topic:
                            equipment_request = task_topic
                        elif options:
                            possible_purposes = options
                            semantic_purposes_need_confirmation = True
            timings["task_candidates"] = round((perf_counter() - phase) * 1000, 2)
        if not equipment_request and not possible_purposes and demand.values:
            scope = category_scope(conn, resolved.get("category_id"))
            supported = offer_index.structured_topics(demand, None if scope is None else set(scope),
                                                       resolved.get("available", None if inventory == "quote" else True),
                                                       inventory)
            if len(supported) == 1:
                equipment_request = supported[0]
            elif supported:
                possible_purposes = supported
                semantic_purposes_need_confirmation = True
        if not equipment_request and not possible_purposes and len(tokens(subject)) >= 7 and hardware_subject(subject):
            stated_categories = _conversational_topics(
                conn, focused_terms(subject), {"available": resolved.get("available", True),
                                               "kind": "hardware", "category_scope": None},
                deadline=started + settings.query_budget_ms / 1000, named_class=True,
            )
            if len(stated_categories) == 1:
                equipment_request = stated_categories[0]
        if not equipment_request and not possible_purposes:
            possible_purposes = purpose_topics(subject)
            if len(possible_purposes) == 1:
                equipment_request = possible_purposes[0]
            elif (not possible_purposes and semantic and semantic.purpose_index and mode != "lexical"
                  and len(tokens(subject)) >= 7 and hardware_subject(subject)):
                remaining = settings.query_budget_ms / 1000 - (perf_counter() - started)
                if purpose_embedding is None:
                    purpose_embedding = semantic.encode(intent.alternate or intent.literal, min(remaining, 0.085))
                if purpose_embedding is not None:
                    equipment_request, close_purposes = semantic.purpose_index.classify(purpose_embedding, subject)
                    if close_purposes:
                        possible_purposes = close_purposes
                        semantic_purposes_need_confirmation = True
        if trace and equipment_request and equipment_request.category_id and "task_candidates" not in result:
            result["task_candidates"] = [{"category_id": equipment_request.category_id,
                                          "label": equipment_request.label,
                                          "title_pattern": equipment_request.title_pattern}]
    params = search_parameters(conn, intent, resolved, equipment_request=equipment_request, inventory=inventory)
    if retail_hardware:
        subject = focused_terms(intent.alternate or intent.lexical)
        remainder = parse_requested_specs(subject).lexical
        if names := title_words(remainder, params['vendor']):
            params['title_anchors'] = names
    lexical_term, query_kind = params["term"], params["kind"]
    if params["category_scope"] == []:
        result["reason"] = "filters_excluded_all"
        return finish()
    if generic and not intent.explicit_code and not structured_code(intent.exact_code) and query_kind != "software":
        choices = hardware_choice(intent.literal)
        if choices and not any(offer_demand(phrase).hard or parse_requested_specs(phrase).constraints
                               for _, phrase in choices):
            deadline = started + settings.query_budget_ms / 1000
            chooser = {**params, "equipment": None, "cap": 1, "releases": []}
            if all(_topic_offers(conn, chooser, topic, False, deadline=deadline,
                                 allow_outside_scope=False)[0] for topic, _ in choices):
                directions = [{"label": topic.label.capitalize(), "query": phrase} for topic, phrase in choices]
                result.update(status="clarify", route="clarify", reason="ambiguous_query", directions=directions)
                return finish()
    if intent.literal in _LICENSE_QUESTIONS and (directions := _question_options(conn, intent, params)):
        result.update(status="clarify", route="clarify", reason="ambiguous_query", directions=directions)
        return finish()
    if intent.literal == "офис" and set(filters) <= {"kind", "available"} and query_kind != "hardware":
        result.update(status="clarify", route="clarify", reason="ambiguous_query", directions=[
            {"label": "Офисные программы Microsoft", "query": "Microsoft Office"},
            {"label": "Российские офисные программы", "query": "российское офисное ПО"},
            {"label": "Облачный офис для команды", "query": "виртуальный офис"},
        ])
        return finish()
    explicit_constraints = any(params[key] is not None for key in
                               ("vendor", "license_type", "duration", "platform", "edition", "organization_type",
                                "category_scope", "min_price", "max_price", "min_seats")) or bool(
                                    params["hardware_specs"]) or params["available"] is False
    windows_server = bool(re.search(r"\bwindows\s+server\b", lexical_term))
    is_network_task = (not params["releases"] and not re.search(r"[a-z\d]", lexical_term)
                       and bool(re.search(r"\b(?:защит\w*|безопасност\w*)\b", intent.literal))
                       and bool(re.search(r"\bсет(?:ь|и)\b", intent.literal))
                       and not re.search(r"межсетев|антивирус|сканер|фильтр|\bибп\b|напряжени|питан", intent.literal))
    exact, lexical, dense = [], [], []
    code_exists = False
    fuzzy = False
    exact_like = structured_code(intent.exact_code)
    if intent.exact_code:
        phase = perf_counter()
        exact = conn.execute(_EXACT, {**params, "releases": [],
                             "numeric_code": params["numeric_code"] and model is None,
                             "model_codes": list(model.variants) if model and model.variants else [params["code"]],
                             "topic_title": model.title_pattern if model else "",
                             "model_color": r"\m" + model.color + r"[а-я]+\M" if model and model.color else ""}).fetchall()
        if model and model.variants:
            exact = exact[:1]
        code_exists = bool(exact) or conn.execute(_CODE_EXISTS, params).fetchone()["found"]
        timings["exact"] = round((perf_counter() - phase) * 1000, 2)
        if intent.explicit_code and not code_exists:
            result["route"] = "exact"
            return finish()
    correction = None
    correction_notice = None
    if not code_exists:
        phase = perf_counter()
        deadline = started + settings.query_budget_ms / 1000
        named_product = procurement.get("named", False)
        topic_source = procurement.get("source") if named_product else intent.literal
        task = capability(topic_source)
        focused = focused_terms(lexical_term if params["hardware_specs"] else topic_source)
        topics, domestic = topics_for(intent.literal, HARDWARE_TOPICS)
        focused_topics, _ = topics_for(focused, HARDWARE_TOPICS)
        if focused_topics and not named_product:
            topics = focused_topics
        if named_product:
            topics, _ = topics_for(topic_source, HARDWARE_TOPICS)
            if has_unbound_name(topic_source, topics):
                topics = []
        topics = [topic for topic in topics if query_kind in (None, topic.kind)]
        name_source = lexical_term if params["hardware_specs"] else (intent.alternate or intent.lexical)
        catalog_name = not named_product and has_unbound_name(focused_terms(name_source), topics)
        if catalog_name:
            topics, task = [], None
        if named_product:
            scoped = {**params, "context_pattern": procurement["context"]}
            lexical = _optional_titles(conn, scoped, _product_term(lexical_term, params),
                                       supplier=procurement["supplier"], deadline=deadline, acronym=procurement["acronym"])
            if lexical:
                result["route"] = "catalog_title"
        if lexical_term == "windows" and not named_product and not exact_like:
            topical, topic_params = _topic_offers(conn, params, _WINDOWS_CLIENT, False, deadline=deadline,
                                                allow_outside_scope=False)
            if not topical:
                result.update(reason="no_eligible_offers", route="clarify")
                return finish()
            lexical, params = topical, topic_params
            result["route"] = "catalog_capability"
        elif equipment_request and not exact_like:
            scoped = {**params, "equipment": None}
            topical, topic_params = [], scoped
            if task_goal:
                phase = perf_counter()
                topical, topic_params = _fact_offers(conn, scoped, equipment_request, domestic, offer_index,
                                                    task_goal, task_embedding, demand, deadline=deadline)
                timings["offer_facts"] = round((perf_counter() - phase) * 1000, 2)
                if trace:
                    result["task_offer_candidates"] = [row["offer_id"] for row in topical[:24]]
            if not topical and not (demand.hard or demand.role):
                topical, topic_params = _topic_offers(conn, scoped, equipment_request, domestic, deadline=deadline,
                                                    allow_outside_scope=False)
            if topical:
                lexical, lexical_term, params = topical, equipment_request.label, topic_params
                result["route"] = "catalog_capability"
            elif topic_params is not scoped or demand.hard or demand.role:
                result.update(reason="no_eligible_offers", route="clarify")
                return finish()
        elif not lexical and not named_product and not exact_like and not params["releases"] and (
            topic := _literal_catalog_topic(conn, intent.literal, params)
        ):
            lexical, params = _topic_offers(conn, params, topic, False, deadline=deadline, allow_outside_scope=False)
            if lexical:
                lexical_term = topic.label
                result["route"] = "catalog_capability"
        elif not lexical and (semantic_purposes_need_confirmation
                              or (len(possible_purposes) > 1 and not explicit_constraints)):
            options = []
            confirmed = []
            for purpose in possible_purposes:
                option_params = {**params, "equipment": None, "cap": LANE_SIZE if demand.hard else 1}
                if purpose.category_id:
                    option_params.update(parse_requested_specs(intent.lexical, category_id=purpose.category_id).sql_args)
                    option_params["releases"] = []
                if task_goal and demand.hard:
                    rows, proof_params = _fact_offers(conn, option_params, purpose, domestic, offer_index,
                                                      task_goal, task_embedding, demand, deadline=deadline)
                    if rows:
                        confirmed.append((rows, proof_params, purpose))
                else:
                    rows, _ = _topic_offers(conn, option_params, purpose, domestic,
                                            deadline=deadline, allow_outside_scope=False)
                if rows:
                    options.append({"label": purpose.label[:1].upper() + purpose.label[1:], "query": purpose.label})
            if len(confirmed) == 1:
                lexical, params, chosen = confirmed[0]
                lexical_term, query_kind = chosen.label, params["kind"]
                result["route"] = "catalog_capability"
                if trace:
                    result["task_offer_candidates"] = [row["offer_id"] for row in lexical[:24]]
            elif options and (len(options) > 1 or semantic_purposes_need_confirmation):
                result.update(status="clarify", route="clarify", reason="ambiguous_query", directions=options)
                return finish()
        if demand.hard and not lexical:
            result.update(reason="no_eligible_offers", route="clarify")
            return finish()
        if not lexical and not named_product and not exact_like and not intent.explicit_code:
            term = _product_term(lexical_term, params).strip(" .?!,;:")
            if lexical := _product_titles(conn, params, term, deadline=deadline):
                lexical_term = term
                result["route"] = "catalog_title"
        glossary = getattr(settings, "glossary", None)
        if named_product and not lexical and glossary and not exact_like and not params["releases"]:
            lexical, expanded_term = _glossary_titles(conn, glossary, params, intent, procurement, deadline=deadline)
            if lexical:
                lexical_term = expanded_term
                result["route"] = "catalog_glossary"
        if named_product and not lexical and not topics and procurement["supplier"] and not procurement["quoted"]:
            if not has_unbound_name(focused, ()) and not params["releases"]:
                topics = _conversational_topics(conn, focused, params, deadline=deadline)
        if named_product and not lexical and not task and not topics:
            result.update(reason="no_named_offer", route="clarify")
            return finish()
        if exact_like:
            params["title_anchors"] = list(dict.fromkeys(tokens(lexical_term)))
        protected_titles = bool(lexical)
        if not protected_titles:
            lexical = conn.execute(_LEXICAL, _with_layout(conn, params, params["term"])).fetchall()
        if not protected_titles and not exact_like and not params["releases"]:
            direct = _matching_names(lexical[:3], lexical_term)
            if topics and not direct and not named_product and not catalog_name:
                head = re.split(r"\s+(?:для|под)\s+", lexical_term, maxsplit=1)[0]
                if head != lexical_term and 2 <= len(tokens(head)) <= 4:
                    if _optional_titles(conn, params, head, supplier=False, deadline=deadline):
                        topics, task, catalog_name = [], None, True
            if not direct and not named_product and glossary and not topics:
                glossary_rows, expanded_term = _glossary_titles(conn, glossary, params, intent, procurement, deadline=deadline)
                if glossary_rows:
                    lexical, lexical_term, protected_titles = glossary_rows, expanded_term, True
                    result["route"] = "catalog_glossary"
            if not direct and not protected_titles and query_kind != "hardware" and task and not topics and (named_product or task != lexical_term):
                task_rows = _optional_titles(conn, {**params, "kind": "software"}, task, supplier=False, deadline=deadline)
                if task_rows:
                    lexical, lexical_term, protected_titles = task_rows, task, True
                    result["route"] = "catalog_capability"
            if not direct and not protected_titles and not named_product:
                core = compact_query(product_text(lexical_term)[0])
                if core != lexical_term and 1 <= len(tokens(core)) <= 7:
                    if title_rows := _optional_titles(conn, params, core, supplier=False, deadline=deadline):
                        lexical, lexical_term, protected_titles = title_rows, core, True
                        result["route"] = "catalog_title"
            if not direct and not protected_titles and not topics and not named_product and not catalog_name:
                topics = _conversational_topics(conn, focused, params, deadline=deadline)
                if not topics and query_kind != "hardware":
                    topics = _taxonomy_terms(conn, intent.literal, deadline=deadline)
            if not direct and not protected_titles and len(topics) == 1:
                topical, topic_params = _topic_offers(conn, params, topics[0], domestic, deadline=deadline)
                if topical:
                    lexical, lexical_term, protected_titles = topical, topics[0].label, True
                    params = topic_params
                    result["route"] = "catalog_capability"
                elif topics[0].title_pattern or domestic or params["hardware_specs"]:
                    result.update(reason="no_eligible_offers", route="clarify")
                    return finish()
            if not direct and not protected_titles and len(topics) > 1 and not explicit_constraints:
                options = []
                for topic in topics[:3]:
                    rows, _ = _topic_offers(conn, {**params, "cap": 1}, topic, domestic, deadline=deadline)
                    if rows:
                        options.append({"query": topic.label, "label": topic.label[:1].upper() + topic.label[1:]})
                if len(options) > 1:
                    result.update(status="clarify", route="clarify", reason="ambiguous_query", directions=options)
                    return finish()
        if named_product and not protected_titles:
            result.update(reason="no_named_offer", route="clarify")
            return finish()
        if not protected_titles and is_network_task and not _matching_names(lexical[:3], lexical_term):
            directions = _question_options(conn, intent, params)
            result.update(status="clarify", route="clarify", reason="ambiguous_query", directions=directions)
            return finish()
        if intent.alternate and not lexical:
            lexical = conn.execute(_LEXICAL, _with_layout(conn, params, intent.lexical)).fetchall()
        if not protected_titles and not exact_like and (not lexical or not _matching_names(lexical[:3], _product_term(lexical_term, params))):
            recovered, repaired_term, candidate, repaired = _optional_recovery(
                conn, query, intent, params, filters, missing=not lexical, deadline=deadline,
            )
            if recovered:
                lexical, correction, fuzzy = recovered, repaired_term, True
                params = repaired
                query_kind = params["kind"]
                if candidate.method != "alias":
                    correction_notice = {"query": candidate.query, "label": candidate.label}
            elif (shorter := _shopper_term(lexical_term)) != lexical_term:
                shorter_rows = conn.execute(_LEXICAL, _with_layout(conn, params, shorter)).fetchall()
                if names := _matching_names(shorter_rows, _product_term(shorter, params)):
                    lexical, lexical_term = names, shorter
        if not protected_titles and params["releases"] and not exact_like and not _matching_names(lexical[:3], _product_term(correction or lexical_term, params)):
            scoped = _version_candidates(conn, params)
            if scoped:
                lexical = scoped
        if not lexical and not exact_like and (correction := _correct(conn, lexical_term)):
            lexical = conn.execute(_LEXICAL, _with_layout(conn, params, correction)).fetchall()
            if lexical:
                fuzzy = True
                correction_notice = _show_word_correction(query, lexical_term, correction)
        server_os = query_kind == "software" and bool(re.search(r"\bсервер\w*\b", intent.literal)) and not windows_server
        if not protected_titles and not exact_like and (explicit_constraints or server_os) and (not lexical or lexical[0]["score"] < 1 or server_os):
            anchor_term = correction or lexical_term
            if server_os:
                anchor_term = re.sub(r"\bсерверн\w*\s+(?:ос|конфигураци\w*)\b", "сервер", anchor_term)
            anchors = _title_anchors(conn, anchor_term, server_os=server_os, concrete_vendor=bool(params["vendor"]))
            relaxed = _variant_candidates(conn, params, anchor_term, anchors, server_os)
            if relaxed:
                lexical = relaxed
        if not lexical and re.fullmatch(r"[^\W\d_]{5,24}", lexical_term):
            lexical = conn.execute(_FUZZY, params).fetchall()
            if lexical:
                fuzzy = True
        timings["lexical"] = round((perf_counter() - phase) * 1000, 2)
        if exact_like and not lexical:
            result["route"] = "exact"
            return finish()
    if code_exists:
        result.update(route="exact", reason="no_eligible_offers" if not exact else "exact_code",
                      primary=_primary_page(result, exact, limit, "Совпадение по артикулу"))
    else:
        phase = perf_counter()
        tokens_in_query = tokens(intent.alternate or intent.lexical)
        long_or_weak = (not lexical or lexical[0]["score"] < 1 or
                        (len(tokens_in_query) >= 4 and "для" in tokens_in_query))
        ask_dense = (mode == "hybrid" or (mode == "adaptive" and long_or_weak and not fuzzy and not explicit_constraints)) and not protected_titles
        if ask_dense and semantic and params["available"] is True:
            timeout = settings.query_budget_ms / 1000 - (perf_counter() - started)
            embedding = purpose_embedding if purpose_embedding is not None else semantic.encode(
                intent.alternate or intent.literal, timeout,
            )
            timings["embedding"] = round((perf_counter() - phase) * 1000, 2)
            if embedding is not None and perf_counter() - started < settings.query_budget_ms / 1000:
                phase = perf_counter()
                dense = conn.execute(_DENSE, {**params, "embedding": vector_literal(embedding), "restrict_offers": explicit_constraints,
                                     "model_id": semantic.encoder.model_id, "floor": settings.semantic_floor}).fetchall()
                timings["vector"] = round((perf_counter() - phase) * 1000, 2)
        # Semantic-only matches need corroboration before appearing as primary products.
        # When lexical evidence is weak, preserve a short list of explicitly related options.
        if dense and lexical and (mode == "hybrid" or lexical[0]["score"] < 2):
            lexical_by_key = {row["doc_key"]: row for row in lexical}
            ranks = merge_ranks(lexical_by_key, [row["doc_key"] for row in dense])
            first = [row for row in lexical if row["score"] >= 3]
            protected = {row["doc_key"] for row in first}
            lexical = first + [lexical_by_key[key] for key, _, _ in ranks if key in lexical_by_key and key not in protected]
            result["route"] = "hybrid" if mode == "hybrid" else "adaptive"
        if lexical:
            ranked = lexical if protected_titles else _direct_names(lexical, _product_term(correction if fuzzy and correction else lexical_term, params))
            if inventory == "quote" and not protected_titles:
                ranked = _matching_names(ranked, _product_term(correction or lexical_term, params))
            result["primary"] = _primary_page(
                result, ranked, limit, "Близкое написание" if fuzzy else "Совпадение по каталогу",
            )
            if intent.equipment_only:
                result["guide_categories"] = {row["category_id"] for row in lexical}
            if correction_notice:
                result["correction"] = correction_notice
        elif dense and not explicit_constraints:
            query_terms = set(tokens(lexical_term)) - _GENERIC
            # One shared noun can explain a category, but not the rest of a long request.
            minimum_hint_match = 2 if len(query_terms) >= 3 else 1
            related = [row for row in dense if row["score"] >= max(0.82, settings.semantic_floor)
                       and len(query_terms.intersection(tokens(row["title"]))) >= minimum_hint_match]
            distinct = len(query_terms) >= 2 and [row for row in related
                if len(query_terms.intersection(tokens(row["title"]))) >= 2 and row["score"] >= 0.86]
            if not distinct and query_kind != "hardware" and not topics and not catalog_name and not params["releases"]:
                distinct = _category_vote(dense, intent.literal)
            if distinct and query_kind != "hardware":
                result["primary"] = _primary_page(result, distinct, limit, "Совпадение ключевых слов и смысла")
                result["route"] = "semantic"
            related = related[:2]
            result["suggestions"] = [row["title"] for row in related]
            if related and not result["primary"]:
                result.update(status="clarify", reason="low_confidence", route="clarify")

    if inventory == "quote" and result["route"] == "semantic":
        result.update(primary=[], route="clarify", next_limit=None)
    if result["primary"]:
        result.update(status="ok", facets=_facet_values(result["primary"]))
        if not code_exists:
            result["reason"] = "catalog_match"
        _attach_family_counts(conn, result["primary"], params, demand)
        phase = perf_counter()
        add_supplements(conn, result, filters, intent.literal)
        timings["graph"] = round((perf_counter() - phase) * 1000, 2)
    elif result["route"] != "exact" and not result["suggestions"]:
        result["directions"] = _question_options(conn, intent, params)
    return finish()
