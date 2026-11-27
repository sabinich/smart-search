"""Related software when the catalog cannot verify the requested application."""

import re

from .normalize import interpret, text_key
from .offers import OFFER_COLUMNS, OFFER_FILTERS, public_offer
from .search import search_parameters
from .topics import topics_for


# Match the requested class before considering profile history. The narrow SQL
# sections describe catalog products; training and consulting are separate purchases.
_TOPICS = (
    (r"\b(?:ии|ai|нейросет\w*|искусственн\w* интеллект\w*)\b",
     "искусственный интеллект", r"^(искусственный интеллект|нейросети)$",
     r"^(системы автоматизации|управление документами|системы документооборота)$",
     r"\m(ии|ai)[ -]*(ассистент|агент|agent|assistant)"),
    (r"\b(?:crm|срм)\b", "CRM", r"\mcrm\M|управление взаимоотношениями с клиентами",
     r"^системы автоматизации$", r"\mcrm\M"),
    (r"\b(?:rpa|роботизац\w* бизнес[- ]процесс\w*)\b", "Роботизация процессов",
     r"роботизация бизнес.процессов|\mrpa\M", r"^системы автоматизации$", r"\mrpa\M"),
    (r"\b(?:сапр|cad)\b", "САПР", r"\mсапр\M|системы автоматизированного проектирования",
     r"^проектирование$", r"\m(cad|сапр)\M"),
)
_OTHER_PURCHASE = re.compile(r"\b(?:ноутбук|видеокарт|сервер|ускорител|рабочая станция|курс|обучени|тренинг)\w*\b")
_RESTRICTED = re.compile(r"\b(?:кроме|без|исключая|несовместим\w*|не нужен|не нужна)\b")


def solution_topic(query, *, inferred=True):
    text = text_key(query)
    if _OTHER_PURCHASE.search(text):
        return None
    matches = [entry for entry in _TOPICS if re.search(entry[0], text)]
    if matches:
        return matches[0] if len(matches) == 1 else None
    if inferred and len(text.split()) >= 4:
        catalog_topics, domestic = topics_for(text)
        if len(catalog_topics) == 1 and catalog_topics[0].kind == "software" and not domestic:
            topic = catalog_topics[0]
            if topic.category_pattern:
                return ("", topic.label, topic.category_pattern, "a^", topic.title_pattern or "a^")
    return None


_RELATED = f"""
WITH sections AS MATERIALIZED (
    SELECT category_id, name ~* %(section)s AS dedicated
    FROM catalog_categories WHERE name ~* %(section)s OR name ~* %(adjacent)s
), models AS (
    SELECT DISTINCT ON (o.doc_key) {OFFER_COLUMNS}, s.dedicated,
           o.title_norm ~* %(identity)s AS named
    FROM sections s JOIN catalog_offers o USING(category_id) JOIN catalog_categories c USING(category_id)
    WHERE o.kind='software' AND (s.dedicated OR o.title_norm ~* %(identity)s)
      AND {OFFER_FILTERS}
    ORDER BY o.doc_key,(o.title_norm ~* %(identity)s) DESC,s.dedicated DESC,
             length(o.title),o.offer_id
)
SELECT * FROM models ORDER BY named DESC,dedicated DESC,title,offer_id LIMIT 4
"""


def nearby_software(conn, query, filters, topic):
    if filters.get("kind") == "hardware" or _RESTRICTED.search(text_key(query)):
        return []
    intent = interpret(query)
    # Preserve restrictions parsed from the request as well as store facets.
    scope = {**intent.filters, **filters, "kind": "software"}
    options = search_parameters(conn, intent, scope, inventory="priced")
    _, _, section, adjacent, identity = topic
    rows = conn.execute(_RELATED, {**options, "section": section, "adjacent": adjacent, "identity": identity}).fetchall()
    results = []
    for row in rows:
        card = public_offer(row)
        card.pop("dedicated", None)
        card.pop("named", None)
        card.update(relation="related_solution", reason="Раздел каталога — " + row["category"]
                    + ". Соответствие всем условиям запроса не подтверждено.")
        results.append(card)
    return results
