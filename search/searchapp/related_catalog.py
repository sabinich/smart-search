"""Related software when the catalog cannot verify the requested application."""

import re

from .normalize import interpret, text_key
from .offers import OFFER_COLUMNS, OFFER_FILTERS, public_offer
from .search import effective_filters, search_parameters
from .product_lookup import stated_vendor
from .offer_retrieval import offer_demand
from .suggestions import diverse_browse_rows
from .topics import topics_for


# Match the requested class before considering profile history. The narrow SQL
# sections describe catalog products; training and consulting are separate purchases.
_ASSISTANT = (
    r"\b(?:(?:личн\w*|персональн\w*|виртуальн\w*|цифров\w*|ии|ai|personal|virtual)[ -]+(?:ассистент\w*|помощник\w*|assistant)"
    r"|(?:ассистент\w*|помощник\w*)\s+(?:на|для|под)\s+(?:пк|компьютер\w*|windows|macos)|copilot|копилот)\b",
    "Цифровые ассистенты", "a^",
    r"^(искусственный интеллект|нейросети|готовые ии-модели и алгоритмы)$",
    r"\m(copilot|копилот|assistant|ассистент|помощник)",
)
# Deployment evidence is tied to a product, independently of the shopper's wording.
# The family key and the title must both match the reviewed vendor documentation.
_KES = "https://support.kaspersky.com/KESWin/12.4/ru-RU/KESWin-12.4-ru-RU.pdf"
_JAY = "https://jaycopilot.com/help/jaycopilot/how-to-contact-support/"
_DELIVERY = {
    "family:438491": ("just ai jay copilot", "web", _JAY),
    "family:443597": ("just ai jay copilot с jay guard", "web", _JAY),
    "family:3935": ("kaspersky endpoint security для бизнеса расширенный", "windows", _KES),
    "family:3953": ("kaspersky endpoint security для бизнеса стандартный", "windows", _KES),
}
_LOCAL_ONLY = re.compile(r"\b(?:локальн\w*|автономн\w*|офлайн\w*|offline|on[ -]prem\w*|нативн\w*|"
                         r"без (?:доступа к )?(?:интернет\w*|сет[ьи]|облак\w*|браузер\w*)|не (?:в браузере|облачн\w*))\b")
_TOPICS = (
    (r"\b(?:антивирус\w*|антивирь|antivirus)\b", "Антивирусы", r"^антивирусы для (организаций|дома)$", "a^", "a^"),
    (r"\b(?:ии|ai|нейросет\w*|искусственн\w* интеллект\w*)\b",
     "искусственный интеллект", "a^",
     r"^(искусственный интеллект|нейросети|готовые ии-модели и алгоритмы|системы автоматизации|управление документами|системы документооборота)$",
     r"\m((ии|ai)[ -]*(ассистент|агент|agent|assistant)|copilot)\M"),
    (r"\b(?:crm|срм)\b", "CRM", r"\mcrm\M|управление взаимоотношениями с клиентами",
     r"^системы автоматизации$", r"\mcrm\M"),
    (r"\b(?:rpa|роботизац\w* бизнес[- ]процесс\w*)\b", "Роботизация процессов",
     r"роботизация бизнес.процессов|\mrpa\M", r"^системы автоматизации$", r"\mrpa\M"),
    (r"\b(?:сапр|cad)\b", "САПР", r"\mсапр\M|системы автоматизированного проектирования",
     r"^проектирование$", r"\m(cad|сапр)\M"),
)
_OTHER_PURCHASE = re.compile(r"\b(?:ноутбук|видеокарт|сервер|ускорител|рабочая станция|курс|обучени|тренинг)\w*\b")
_RESTRICTED = re.compile(r"\b(?:кроме|без|исключая|несовместим\w*|не(?!\s+(?:дороже|дешевле|больше|меньше|более|менее)\b))\b")


def solution_topic(query, *, inferred=True):
    text = text_key(query)
    if _OTHER_PURCHASE.search(text):
        return None
    if re.search(_ASSISTANT[0], text):
        return _ASSISTANT
    matches = [entry for entry in _TOPICS if re.search(entry[0], text)]
    if len(matches) == 1 and matches[0][1] == "Антивирусы":
        cue, label, section, adjacent, identity = matches[0]
        if re.search(r"\b(?:офис\w*|бизнес\w*|организаци\w*|корпоратив\w*)\b", text):
            section = "^антивирусы для организаций$"
        elif re.search(r"\b(?:дом\w*|семь\w*)\b", text):
            section = "^антивирусы для дома$"
        return cue, label, section, adjacent, identity
    if matches:
        return matches[0] if len(matches) == 1 else None
    if inferred:
        catalog_topics, domestic = topics_for(text)
        if len(catalog_topics) == 1 and catalog_topics[0].kind == "software" and not domestic:
            topic = catalog_topics[0]
            if topic.category_pattern:
                return (("", topic.label, "a^", topic.category_pattern, topic.title_pattern) if topic.title_pattern
                        else ("", topic.label, topic.category_pattern, "a^", "a^"))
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
      AND (NOT %(prefer_base_license)s OR (coalesce(o.license_type,'') !~ 'поддерж|продлен|обновлен'
           AND o.title_norm !~ '\\m(upgrade|renewal|продление|обновление|техподдержка|add-on)\\M'))
      AND (%(reviewed_docs)s::text[] IS NULL OR (o.doc_key=ANY(%(reviewed_docs)s) AND o.platform IS NULL
           AND NOT coalesce(o.quality_details->'blocked_fields','[]'::jsonb) ? 'Платформа'))
      AND (%(system_evidence)s = '' OR string_to_array(o.platform,'|') && %(wanted_systems)s::text[]
           OR (o.platform IS NULL AND o.title_norm ~* %(system_evidence)s
               AND NOT coalesce(o.quality_details->'blocked_fields','[]'::jsonb) ? 'Платформа'
               AND o.title_norm !~* '\\m(без|кроме|не|without|except)\\M'))
      AND {OFFER_FILTERS}
    ORDER BY o.doc_key,(o.title_norm ~* %(identity)s) DESC,s.dedicated DESC,
             length(o.title),o.offer_id
)
SELECT * FROM models ORDER BY named DESC,dedicated DESC,title,offer_id LIMIT 4
"""


def nearby_software(conn, query, filters, topic, *, platforms=()):
    if filters.get("kind") == "hardware" or _RESTRICTED.search(text_key(query)):
        return []
    intent = interpret(query)
    vendor = stated_vendor(conn, text_key(query))
    scope = effective_filters(intent, filters, {"vendor": vendor} if vendor else None)
    if scope is None:
        return []
    scope["kind"] = "software"
    if platforms:
        scope["platform"] = list(platforms)
    system = scope.get("platform")
    if _LOCAL_ONLY.search(text_key(query)):
        return []
    _, _, section, adjacent, identity = topic
    results = []
    for inventory in (("unavailable",) if scope.get("available") is False else ("priced", "quote")):
        params = search_parameters(conn, intent, scope, inventory=inventory)
        selection = {**params, "section": section, "adjacent": adjacent, "identity": identity}
        wanted = params["platform"] or []
        supported = {"windows": "windows", "linux": "(linux|линукс)", "macos": "(mac ?os( x)?|macos)"}
        names = [supported[name] for name in wanted if name in supported]
        evidence = (r"\m(for|для|под) (ос |microsoft )?(" + "|".join(names) + r")\M") if names else ""
        selection.update(wanted_systems=wanted, system_evidence=evidence, reviewed_docs=None)
        if evidence and not filters.get("platform"):
            selection["platform"] = None
        rows = conn.execute(_RELATED, selection).fetchall()
        access_fallback = not rows and system and not filters.get("platform")
        if access_fallback:
            reviewed = [key for key, (_, channel, _) in _DELIVERY.items() if channel == "web" or channel in wanted]
            rows = conn.execute(_RELATED, {**selection, "platform": None, "system_evidence": "", "reviewed_docs": reviewed}).fetchall()
        for row in rows:
            delivery = _DELIVERY.get(row["doc_key"])
            if delivery and not row["title_norm"].startswith(delivery[0]):
                delivery = None
            if access_fallback and not delivery:
                continue
            card = public_offer(row)
            card.pop("dedicated", None)
            card.pop("named", None)
            reason = "Раздел каталога — " + row["category"] + ". Соответствие всем условиям запроса не подтверждено."
            if delivery:
                _, channel, url = delivery
                reason = ("Доступ через браузер. Установка отдельного приложения на ПК не подтверждена."
                          if channel == "web" else "Вендор указывает это семейство лицензий для Endpoint Security под Windows.")
                card["evidence_url"] = url
            if inventory == "quote":
                card["inventory"] = "quote"
            card.update(relation="related_solution", reason=reason)
            results.append(card)
        if results:
            break
    return results


def nearby_models(conn, query, filters, index):
    """A missing named model may have siblings of the same catalog class and brand."""
    if not index or filters.get("kind") == "software":
        return []
    intent = interpret(query)
    words = intent.lexical.split()
    if not 2 <= len(words) <= 9 or offer_demand(query).hard:
        return []
    # A model identifier after a catalog product type is a safe distinction to
    # explain. Free-form compatibility conditions require separate evidence.
    for width in range(min(4, len(words) - 1), 0, -1):
        topic = index.overview.match(" ".join(words[:width]))
        model = " ".join(words[width:])
        if topic and topic.kind == "hardware" and re.fullmatch(r"[a-z][a-z0-9 ./_-]{2,80}", model):
            break
    else:
        return []
    if not re.search(r"[a-z][-_]?[0-9]|[0-9][a-z]", model) or re.search(
        r"\b(?:for|with|without|usb|hdmi|ddr[2345]?|rj45|wifi|poe|nvme|tb|gb|inch)\b", model
    ):
        return []
    vendor = index.brand(model) or stated_vendor(conn, model)
    if isinstance(vendor, list):
        return []
    scope = effective_filters(intent, filters, {"vendor": vendor} if vendor else None)
    if scope is None:
        return []
    params = search_parameters(conn, intent, {**scope, "kind": "hardware"})
    rows = topic.rows(conn, topic.parameters(params))
    cards = []
    for row in diverse_browse_rows(rows, distinct=True)[:4]:
        card = public_offer(row)
        card.pop("vendor_rank", None)
        card.update(relation="related_solution", reason="Тот же тип товара. Модель отличается от запрошенной.")
        cards.append(card)
    return cards
