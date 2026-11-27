"""Read-only accessory recommendations backed by exact catalog fields."""

import re
from collections.abc import Mapping, Sequence
from decimal import Decimal
from functools import lru_cache

from .feed import safe_url
from .normalize import sku_key, text_key


_PRINTER = "Принтеры и МФУ"
_CARTRIDGES = "Расходные материалы"
_MONITOR = "Мониторы"
_GPU = "Видеокарты"
_UPS = "ИБП (Источники бесперебойного питания)"
_BATTERIES = "Сменные батареи для ИБП"
_DESKTOPS = ("Десктопы", "МиниПК")
_CABLES = ("Кабели, переходники, разъемы", "Кабели, переходники, разъёмы")

_COLUMNS = """
    o.doc_key, o.offer_id, o.family_id, o.title, o.vendor, o.vendor_code,
    c.name AS category, o.category_id, c.root_id AS category_root_id, o.kind,
    o.available AS availability, o.price, o.currency, o.url, o.image_url, o.attributes,
    o.license_type, o.duration
"""
_FROM_LIVE_CATALOG = """
    FROM catalog_offers AS o
    JOIN catalog_categories AS c ON c.category_id = o.category_id
    JOIN search_documents AS d ON d.doc_key = o.doc_key
        AND d.kind = 'hardware' AND d.has_available IS TRUE
    WHERE c.name = ANY(%(categories)s::text[])
        AND o.kind = 'hardware' AND o.available IS TRUE
        AND o.family_id IS NULL
        AND nullif(btrim(o.license_type), '') IS NULL
        AND nullif(btrim(o.duration), '') IS NULL
"""
_ANCHORS = f"""
    SELECT {_COLUMNS}
    {_FROM_LIVE_CATALOG}
        AND o.offer_id = ANY(%(offer_ids)s::text[])
"""
_TARGETS = f"""
    SELECT {_COLUMNS}
    {_FROM_LIVE_CATALOG}
        AND o.price > 0
        AND o.offer_id <> ALL(%(excluded_ids)s::text[])
        AND o.doc_key <> ALL(%(excluded_docs)s::text[])
        AND (o.attributes ? 'Модель принтера'
             OR o.attributes ? 'Входной интерфейс' OR o.attributes ? 'Входной разъем'
             OR o.attributes ? 'Входной разъём'
             OR (c.name = %(battery_category)s AND nullif(btrim(o.vendor_code), '') IS NOT NULL)
             OR (c.name = ANY(%(cable_categories)s::text[])
                 AND o.title ~* '^[[:space:]]*(кабель|hdmi[ -]кабель)[[:space:]]'
                 AND o.title ~* 'hdmi.*hdmi'))
    ORDER BY o.offer_id
"""
_PUBLIC_FIELDS = (
    "doc_key", "offer_id", "family_id", "title", "vendor", "category", "category_id",
    "category_root_id", "kind", "availability", "price", "currency", "url", "image_url",
)
_PRINTER_TYPES = frozenset({"принтер", "мфу", "плоттер"})
_CARTRIDGE_TYPES = frozenset({"картридж", "тонер-картридж", "принт-картридж", "фотокартридж"})
_CABLE_TYPES = frozenset({"патч-корд", "кабель", "кабель hdmi", "аудио-видео кабель"})
_MALE = frozenset({"штекер (папа)", "штекер", "папа", "male"})
_VENDOR_ALIASES = {"hp inc.": "hp", "hp inc": "hp", "hewlett packard": "hp", "hewlett-packard": "hp"}
_VENDOR_PREFIXES = frozenset({
    "brother", "canon", "deli", "epson", "hp", "kyocera", "lexmark", "oki", "pantum",
    "ricoh", "samsung", "sharp", "xerox", *_VENDOR_ALIASES,
})
_MODEL = re.compile(r"[a-zа-я0-9][a-zа-я0-9 ._#+-]{2,63}")
_MODEL_END = re.compile(r"[a-zа-я0-9][a-zа-я0-9._#+-]{2,35}")
_NON_MODEL = re.compile(r"\b(?:серия|серии|семейство|series|family|или|без|не|нет|not|without)\b")
_HDMI = re.compile(r"hdmi(?:\s*[12]\.[0-9])?(?:\s*(?:type[ -]?a|\(type[ -]?a\)))?")
_BAD_CABLE_TITLE = re.compile(
    r"\b(?:адаптер\w*|переходник\w*|конвертер\w*|удлинител\w*|разветвител\w*|"
    r"сплиттер\w*|переключател\w*|kvm|adapter|converter|extender|splitter|"
    r"(?:mini|micro)[ -]?hdmi|hdmi[ -]?(?:mini|micro)|display[ -]?port|vga|dvi|"
    r"usb[ -]?(?:type[ -]?)?[ac]|rj45)\b"
)
_BAD_PRINTER_TITLE = re.compile(
    r"^(?:картридж\w*|тонер\w*|платы?\b|модул\w*|кабел\w*|"
    r"комплект\s+техобслуживания|сервис\w*|драйвер\w*|лиценз\w*)\b"
)
_BAD_CARTRIDGE_TITLE = re.compile(
    r"\b(?:фотобарабан\w*|драм[ -]?картридж\w*|барабан\w*|контейнер\s+отработан\w*|"
    r"чип\w*|заправочн\w*|drum\s+(?:unit|cartridge)|waste\s+toner)\b"
)
_MONITOR_TITLE = re.compile(r"^(?:(?:жк|lcd|led)[ -])?(?:монитор|monitor)\b")
_GPU_TITLE = re.compile(r"^(?:видеокарта|graphics card)\b")
_DESKTOP_TITLE = re.compile(r"^(?:пк|мини[ -]?пк|компьютер|системный блок|неттоп|десктоп|desktop)\b")
_UPS_TITLE = re.compile(r"^(?:ибп|источник бесперебойного питания|ups)\b")
_UPS_ACCESSORY = re.compile(r"\b(?:батарейн\w+\s+(?:модул\w*|блок\w*|картридж\w*)|сменная\s+батарея|battery\s+pack)\b")
_BATTERY_TITLE = re.compile(r"^(?:(?:сменная |аккумуляторная )?батарея для ибп|replacement battery for ups)\b")
_NOT_REPLACEMENT = re.compile(
    r"\b(?:аналог\w*|вместо|адаптер\w*|кабел\w*|имитатор\w*|эмулятор\w*|заглушк\w*|"
    r"лицензи\w*|подписк\w*|adapter|cable|dummy|license|instead\s+of)\b"
)
_BATTERY_CODE = re.compile(
    r"(?=[a-zа-я0-9._+-]*[a-zа-я])(?=[a-zа-я0-9._+-]*[0-9])[a-zа-я0-9][a-zа-я0-9._+-]{2,47}"
)
_BATTERY_MEASUREMENT = re.compile(r"[0-9]+(?:[.,][0-9]+)?(?:v|va|ah|w|в|ва|ач|вт)")
_APC_RBC = re.compile(r"(?:apc)?(rbc[0-9]{1,5})")
_APC_RBC_IN_TITLE = re.compile(r"(?<![\w./+#-])(?:apc)?(rbc[0-9]{1,5})(?![\w/+#-]|\.[\w])")
_CABLE_TITLE = re.compile(r"^(?:кабель|hdmi[ -]кабель)\s")
_HDMI_PLUG = r"hdmi\s*\((?:m|male|папа)\)"
_HDMI_PLUG_PAIR = re.compile(rf"(?<![\w.+-]){_HDMI_PLUG}\s*[/↔-]\s*{_HDMI_PLUG}(?![\w.-])")
_AMBIGUOUS_CABLE_TITLE = re.compile(
    r"\b(?:без|не|для|вместо|комплект\w*|аналог\w*|совместим\w*|оптическ\w*|активн\w*|for|optical|active)\b"
)
_TITLE_FIELD = "Заголовок карточки"
_MONO = frozenset({"черно-белая", "монохромная", "monochrome", "black and white"})
_BLACK = frozenset({"черный", "black", "bk", "k"})


def _identifier(value):
    return value.strip() if isinstance(value, str) and value.strip() else None


@lru_cache(maxsize=256)
def _field_key(value):
    return re.sub(r"[^\w]", "", text_key(value))


def _fields(row, *names):
    wanted = {_field_key(name) for name in names}
    found = {}
    attributes = row.get("attributes")
    if not isinstance(attributes, Mapping):
        return found
    for name, raw in attributes.items():
        if _field_key(name) not in wanted:
            continue
        items = raw if isinstance(raw, (list, tuple)) else (raw,)
        values = [item for item in items if isinstance(item, str) and item.strip()]
        if values:
            found[name] = values
    return found


def _values(fields):
    return {text_key(value) for values in fields.values() for value in values}


def _eligible(row):
    if (row.get("kind") != "hardware" or row.get("availability") is not True or row.get("family_id")
            or _identifier(row.get("license_type")) or _identifier(row.get("duration"))):
        return False
    supply = _values(_fields(row, "Тип поставки"))
    return not supply or supply <= {"физическая", "физический", "physical"}


def _positive_price(value):
    if isinstance(value, Decimal):
        return value.is_finite() and value > 0
    return type(value) in (int, float) and 0 < value < float("inf")


def _vendor(value):
    key = text_key(value)
    return _VENDOR_ALIASES.get(key, key)


@lru_cache(maxsize=128)
def _brand_prefixes(vendor):
    own_names = {name for name, brand in _VENDOR_ALIASES.items() if brand == vendor} | {vendor}
    return sorted(_VENDOR_PREFIXES | own_names, key=lambda name: (-len(name), name)), own_names


def _model_identity(value, vendor):
    """Validate one declared model, retaining every model and variant character."""
    model = text_key(value)
    prefixes, own_names = _brand_prefixes(vendor)
    explicit_brand = False
    for name in prefixes:
        if model == name:
            return None
        if model.startswith(name + " "):
            if name not in own_names:
                return None
            model = model[len(name):].strip()
            explicit_brand = True
            break
    if not _MODEL.fullmatch(model) or _NON_MODEL.search(model):
        return None
    if any(model.startswith(name + " ") for name in prefixes):
        return None
    parts = model.split()
    last = parts[-1]
    if not _MODEL_END.fullmatch(last) or not re.search(r"[0-9]", last):
        return None
    if len(parts) == 1 and not re.search(r"[a-zа-я]", last):
        return None
    return model, explicit_brand


def _printer_model(row):
    classification = _fields(row, "Тип устройства")
    types = _values(classification)
    if len(types) != 1 or not types <= _PRINTER_TYPES or _BAD_PRINTER_TITLE.match(text_key(row["title"])):
        return None
    model = _fields(row, "Модель принтера")
    values = _values(model)
    vendor = _vendor(row["vendor"])
    if len(values) != 1 or not vendor:
        return None
    if identity := _model_identity(next(iter(values)), vendor):
        return vendor, identity[0], {**model, **classification, **_fields(row, "Тип принтера", "Печать")}
    return None


def _cartridge_match(row, vendor, key, source):
    types = _fields(row, "Тип товара")
    product_types = _values(types)
    if len(product_types) != 1 or not product_types <= _CARTRIDGE_TYPES or _BAD_CARTRIDGE_TITLE.search(text_key(row["title"])):
        return None
    brand = _fields(row, "Производитель принтера")
    if brand and {_vendor(value) for value in _values(brand)} != {vendor}:
        return None
    color = _fields(row, "Цвет", "Цвет картриджа", "Цвет печати")
    if _values(_fields(source, "Печать")) & _MONO and _values(color) - _BLACK:
        return None
    printer_type = _values(_fields(source, "Тип принтера"))
    if "струйный" in printer_type and "тонер-картридж" in product_types:
        return None
    for label, values in _fields(row, "Модель принтера").items():
        matches = [value for value in values if (identity := _model_identity(value, vendor))
                   and identity[0] == key and (brand or identity[1])]
        if matches:
            return {label: matches, **brand, **types, **color}
    return None


def _battery_code(value, vendor):
    code = sku_key(value)
    if not _BATTERY_CODE.fullmatch(code) or _BATTERY_MEASUREMENT.fullmatch(code):
        return None
    # APC's replacement-model field uses RBC and its catalog SKU can use APCRBC.
    if vendor == "apc" and (match := _APC_RBC.fullmatch(code)):
        return match[1]
    return code


def _ups_battery(row):
    title = text_key(row["title"])
    if (not _UPS_TITLE.match(title) or _NOT_REPLACEMENT.search(title) or _UPS_ACCESSORY.search(title)
            or not _positive_price(row.get("price"))):
        return None
    vendor = _vendor(row["vendor"])
    fields = _fields(row, "Совместимая батарея")
    declared = _values(fields)
    if len(declared) == 1 and vendor and (code := _battery_code(next(iter(declared)), vendor)):
        return vendor, code, fields
    return None


def _replacement_battery(row):
    title = text_key(row["title"])
    if not _BATTERY_TITLE.match(title) or _NOT_REPLACEMENT.search(title):
        return None
    sku = _identifier(row.get("vendor_code"))
    vendor = _vendor(row["vendor"])
    if not sku or not vendor or not (code := _battery_code(sku, vendor)):
        return None
    if vendor == "apc" and set(_APC_RBC_IN_TITLE.findall(title)) - {code}:
        return None
    return (vendor, code), {"Артикул производителя": [sku], _TITLE_FIELD: [row["title"]]}


def _matching_hdmi(fields):
    return {name: matched for name, values in fields.items()
            if (matched := [value for value in values if _HDMI.fullmatch(text_key(value))])}


def _native_hdmi(row):
    role = text_key(row["category"])
    title = text_key(row["title"])
    if role == text_key(_MONITOR) and _MONITOR_TITLE.match(title):
        direction, opposite = "Входной", "Выходной"
        name = "монитора"
    elif role == text_key(_GPU) and _GPU_TITLE.match(title):
        direction, opposite = "Выходной", "Входной"
        name = "видеокарты"
    elif role in _DESKTOP_NAMES and _DESKTOP_TITLE.match(title):
        direction, opposite = "Выходной", "Входной"
        name = "настольного компьютера"
    else:
        return None
    counts = _fields(row, "Разъемы HDMI", "Количество разъемов HDMI", "Количество выходов HDMI")
    if counts and not all(re.fullmatch(r"[1-9][0-9]?", v) for v in _values(counts)):
        return None
    explicit = _fields(row, f"{direction} интерфейс", f"{direction} разъем")
    if explicit:
        proof = _matching_hdmi(explicit)
    elif _matching_hdmi(_fields(row, f"{opposite} интерфейс", f"{opposite} разъем")):
        proof = {}
    elif name == "настольного компьютера":
        proof = counts
    else:
        interfaces = _fields(row, "Интерфейсы")
        proof = _matching_hdmi(interfaces) if interfaces else counts
    return (name, proof) if proof else None


def _hdmi_cable(row):
    title = text_key(row["title"])
    if _BAD_CABLE_TITLE.search(title):
        return None
    kinds = _fields(row, "Тип кабеля")
    kind = _values(kinds)
    if len(kind) > 1 or not kind <= _CABLE_TYPES:
        return None
    proof = dict(kinds)
    typed = bool(kind)
    for direction, gender_field in (("Входной", "Тип входного разъема"), ("Выходной", "Тип выходного разъема")):
        endpoint = _fields(row, f"{direction} интерфейс", f"{direction} разъем")
        gender = _fields(row, gender_field)
        if any(not _HDMI.fullmatch(value) for value in _values(endpoint)) or not _values(gender) <= _MALE:
            return None
        typed = typed and bool(endpoint) and bool(gender)
        proof.update(endpoint)
        proof.update(gender)
    if typed:
        return proof
    if _CABLE_TITLE.match(title) and _HDMI_PLUG_PAIR.search(title) and not _AMBIGUOUS_CABLE_TITLE.search(title):
        return {**proof, _TITLE_FIELD: [row["title"]]}
    return None


def _evidence_record(row, fields):
    return {
        "offer_id": row["offer_id"], "vendor": row["vendor"],
        "vendor_code": row.get("vendor_code"), "url": safe_url(row.get("url")), "fields": fields,
    }


def _card(source, target, relation, reason, rule, source_fields, target_fields):
    url = safe_url(target.get("url"))
    if not url:
        return None
    result = {key: target.get(key) for key in _PUBLIC_FIELDS}
    return {
        **result, "url": url, "target_kind": "offer", "relation": relation, "reason": reason,
        "evidence_kind": "catalog_verified", "source_offer_id": source["offer_id"],
        "source_doc_key": source["doc_key"], "source_url": url, "evidence_url": url,
        "evidence_detail": {
            "provenance": "local_catalog_feed", "rule": rule,
            "source": _evidence_record(source, source_fields),
            "target": {**_evidence_record(target, target_fields),
                       "price": result["price"], "currency": result["currency"]},
        },
    }


_DESKTOP_NAMES = frozenset(map(text_key, _DESKTOPS))
_CABLE_NAMES = frozenset(map(text_key, _CABLES))
_ANCHOR_CATEGORIES = (_PRINTER, _UPS, _MONITOR, _GPU, *_DESKTOPS)


def catalog_addons(conn, primary: Sequence[Mapping[str, object]], limit: int = 4) -> list[dict]:
    """Return exact, available, priced hardware add-ons on a psycopg dict-row connection.

    Each anchor needs its selected offer_id. A supplied doc_key also pins the
    anchor. The caller can apply request-specific filters to the returned cards.
    """
    if limit < 1:
        return []
    pins = list(dict.fromkeys(
        (offer_id, _identifier(row.get("doc_key"))) for row in primary
        if (offer_id := _identifier(row.get("offer_id")))
    ))
    if not pins:
        return []
    ids = sorted({offer_id for offer_id, _ in pins})
    sources = {row["offer_id"]: row for row in conn.execute(
        _ANCHORS, {"categories": list(_ANCHOR_CATEGORIES), "offer_ids": ids}
    ).fetchall()}
    docs = {doc_key for _, doc_key in pins if doc_key} | {row["doc_key"] for row in sources.values()}
    printers, ups_units, displays, seen_sources = [], [], [], set()
    for oid, doc_key in pins:
        row = sources.get(oid)
        if (row is None or oid in seen_sources or (doc_key and row["doc_key"] != doc_key)
                or not _eligible(row)):
            continue
        seen_sources.add(oid)
        if row["category"] == _PRINTER:
            if proof := _printer_model(row):
                printers.append((row, proof))
        elif row["category"] == _UPS:
            if proof := _ups_battery(row):
                ups_units.append((row, proof))
        elif proof := _native_hdmi(row):
            displays.append((row, proof))

    categories = ([_CARTRIDGES] if printers else []) + ([_BATTERIES] if ups_units else [])
    if displays:
        categories.extend(_CABLES)
    if not categories:
        return []
    targets = [row for row in conn.execute(_TARGETS, {
        "categories": categories, "excluded_ids": ids, "excluded_docs": sorted(docs),
        "battery_category": _BATTERIES, "cable_categories": list(_CABLES),
    }).fetchall() if (_eligible(row) and _positive_price(row.get("price"))
                    and row["doc_key"] not in docs and row["offer_id"] not in ids)]
    cartridges = [row for row in targets if row["category"] == _CARTRIDGES]
    batteries = {}
    for row in targets:
        if row["category"] == _BATTERIES and (match := _replacement_battery(row)):
            key, evidence = match
            batteries.setdefault(key, []).append((row, evidence))
    cables = [(row, proof) for row in targets
              if text_key(row["category"]) in _CABLE_NAMES and (proof := _hdmi_cable(row))]
    cables.sort(key=lambda item: _TITLE_FIELD in item[1])

    result, seen_docs, seen_skus, seen_urls = [], set(), set(), set()

    def emit(source, target, relation, reason, rule, source_fields, target_fields):
        sku = (_vendor(target["vendor"]), sku_key(target.get("vendor_code")))
        if target["doc_key"] in seen_docs or (all(sku) and sku in seen_skus):
            return False
        card = _card(source, target, relation, reason, rule, source_fields, target_fields)
        if card is None or card["url"] in seen_urls:
            return False
        result.append(card)
        seen_docs.add(card["doc_key"])
        seen_urls.add(card["url"])
        if all(sku):
            seen_skus.add(sku)
        return len(result) == limit

    for source, (vendor, model_key, fields) in printers:
        for target in cartridges:
            if proof := _cartridge_match(target, vendor, model_key, source):
                declared_model = next(iter(fields.values()))[0]
                reason = f"По данным каталога, для картриджа указана модель {declared_model}."
                if emit(source, target, "compatible_with", reason, "printer_model", fields, proof):
                    return result

    for source, (vendor, code, fields) in ups_units:
        model = next(iter(fields.values()))[0]
        for target, proof in batteries.get((vendor, code), ()):
            reason = f"По данным каталога, для этого ИБП указана сменная батарея {model}."
            if emit(source, target, "compatible_with", reason, "ups_replacement_battery", fields, proof):
                return result

    for source, (name, fields) in displays:
        for target, proof in cables:
            reason = f"По данным каталога, у {name} указан разъём HDMI, у кабеля — два штекера HDMI."
            if emit(source, target, "complements", reason, "native_hdmi_cable", fields, proof):
                return result
    return result
