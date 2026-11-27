"""Read-only accessory recommendations backed by exact catalog fields."""

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from decimal import Decimal
from functools import lru_cache
from itertools import zip_longest

from .feed import safe_url
from .normalize import sku_key, text_key
from .offers import ELIGIBLE


_PRINTER = "Принтеры и МФУ"
_CARTRIDGES = "Расходные материалы"
_MONITOR = "Мониторы"
_NOTEBOOK = "Ноутбуки"
_SWITCH = "Коммутаторы"
_ACCESS_POINTS = "Точки доступа"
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
                 AND o.title ~* '(hdmi.*hdmi|displayport.*displayport)')
             OR (c.name = %(monitor_category)s AND o.attributes ?| %(video_fields)s::text[])
             OR (c.name = %(ap_category)s AND lower(o.vendor) = 'tp-link'
                 AND o.vendor_code_norm = ANY(%(ap_codes)s::text[]))
             OR (c.name = %(switch_category)s AND o.attributes ?| %(poe_fields)s::text[]))
"""
_TARGET_ORDER = " ORDER BY o.offer_id"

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
_DISPLAYPORT = re.compile(r"display[ -]?port(?:\s*[12]\.[0-9](?:[a-z])?)?")
_RJ45 = re.compile(r"rj[ -]?45")
_NETWORK = {"fast ethernet", "gigabit ethernet", "ethernet", "2.5g ethernet", "5g ethernet", "10g ethernet"}
_PORT_COUNT = re.compile(r"[1-9][0-9]?")
_NEGATED_PORT = re.compile(r"\b(?:без|нет|не|no|without)\b")
_VIDEO_PROTOCOLS = {"HDMI": _HDMI, "DisplayPort": _DISPLAYPORT}
_BAD_CABLE_TITLE = re.compile(
    r"\b(?:адаптер\w*|переходник\w*|конвертер\w*|удлинител\w*|разветвител\w*|"
    r"сплиттер\w*|переключател\w*|kvm|adapter|converter|extender|splitter|"
    r"(?:mini|micro)[ -]?(?:hdmi|display[ -]?port)|hdmi[ -]?(?:mini|micro)|vga|dvi|"
    r"usb[ -]?(?:type[ -]?)?[ac])\b"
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
_SWITCH_TITLE = re.compile(r"^(?:(?:сетевой|управляемый) )?(?:коммутатор|switch)\b")
_NOTEBOOK_TITLE = re.compile(r"^(?:ноутбук|notebook|laptop)\b")
_AP_TITLE = re.compile(r"^(?:точка доступа|access point)\b")
_POE_FIELDS = ("ПредоставлениеPoE", "Предоставление PoE")
_POE_STANDARD = re.compile(r"\b802[.]3(af|at|bt)\b")
_PASSIVE_OR_NEGATED = re.compile(r"\b(?:пассивн\w*|passive|нет|без|не|no|not|without)\b")
_POE_LEVELS = {"af": ("af",), "at": ("af", "at"), "bt": ("af", "at", "bt")}
_OMADA_POWER_GUIDE = "https://support.omadanetworks.com/kz/document/13093/"
_CEILING_AP_SPECS = ("https://static.tp-link.com/upload/product-overview/2023/202307/20230703/"
                     "EAP%20Datasheet%20%28full%20version%29.pdf")
_AP_POWER = {
    "eap115": ("af", _CEILING_AP_SPECS), "eap223": ("af", _CEILING_AP_SPECS),
    "eap225-outdoor": ("af", "https://www.tp-link.com/de/compare/?productIds=26674%2C53413%2C54199&type=smb&typeId=5795"),
    "eap610": ("at", _OMADA_POWER_GUIDE), "eap620 hd": ("at", _OMADA_POWER_GUIDE),
    "eap650": ("at", _OMADA_POWER_GUIDE), "eap660 hd": ("at", _OMADA_POWER_GUIDE),
    "eap650-wall": ("af", "https://www.tp-link.com/uk/business-networking/wall-plate-ap/eap650-wall/v1/"),
    "eap650-outdoor": ("at", "https://www.tp-link.com/ca/business-networking/outdoor-ap/eap650-outdoor/v1/"),
}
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
_PLUG_PAIRS = {
    name: re.compile(rf"(?<![\w.+-]){plug}\s*(?:[/↔–-]\s*|\s+){plug}(?![\w.-])")
    for name, connector in (("HDMI", "hdmi"), ("DisplayPort", "display[ -]?port"))
    for plug in [rf"{connector}\s*\((?:m|male|папа)\)"]
}
_LINK_CONFLICT = {
    "HDMI": re.compile(r"display[ -]?port|rj[ -]?45"),
    "DisplayPort": re.compile(r"hdmi|rj[ -]?45|(?:^|[ (])dp\+\+"),
    "RJ45": re.compile(r"hdmi|display[ -]?port|\bsfp\b|\bтелефон"),
}
_AMBIGUOUS_CABLE_TITLE = re.compile(
    r"\b(?:без|не|для|вместо|комплект\w*|аналог\w*|совместим\w*|оптическ\w*|активн\w*|for|optical|active)\b"
)
_TITLE_FIELD = "Заголовок карточки"
_MONO = frozenset({"черно-белая", "монохромная", "monochrome", "black and white"})
_BLACK = frozenset({"черный", "black", "bk", "k"})

_CANON_GI490 = {
    "g1410": "https://www.canon.ru/media/PIXMA%20G1410_PR_Spec%20Sheet_EM_Final_tcm203-1645303.pdf",
    "g2410": "https://www.canon-europe.com/printers/pixma-g2410/specifications/",
    "g3410": "https://www.canon.ru/printers/pixma-g3410/specifications/",
}
_CANON_GI490_SKUS = {
    "0663c001": "черный", "0664c001": "голубой", "0665c001": "пурпурный", "0666c001": "желтый",
}
_CANON_GI490_TITLE = re.compile(r"\bgi[ -]490\b")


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


def _canon_ink(row):
    if _vendor(row["vendor"]) != "canon":
        return None
    part = _identifier(row.get("vendor_code"))
    color = _CANON_GI490_SKUS.get(sku_key(part))
    title = text_key(row["title"])
    types = _fields(row, "Тип товара")
    colors = _fields(row, "Цвет")
    brand = _fields(row, "Производитель принтера")
    if (not color or _values(colors) != {color} or _values(brand) != {"canon"}
            or _values(types) != {"картридж"} or not _CANON_GI490_TITLE.search(title)
            or _BAD_CARTRIDGE_TITLE.search(title) or _NOT_REPLACEMENT.search(title)):
        return None
    return {**types, **colors, **brand, "Артикул производителя": [part]}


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


def _matching_ports(fields, connector):
    if any(connector.search(value) and _NEGATED_PORT.search(value) for value in _values(fields)):
        return {}
    return {name: matched for name, values in fields.items()
            if (matched := [value for value in values if connector.fullmatch(text_key(value))])}


def _port_count(row, connector, *names):
    counts = _fields(row, f"Разъёмы {connector}", f"Количество разъёмов {connector}", *names)
    return counts if counts and all(map(_PORT_COUNT.fullmatch, _values(counts))) else {}


def _active_poe(fields):
    reported = _values(fields)
    if any(_PASSIVE_OR_NEGATED.search(item) for item in reported):
        return set()
    return {supported for item in reported for found in _POE_STANDARD.findall(item)
            for supported in _POE_LEVELS[found]}


def _access_point(row):
    code = sku_key(row.get("vendor_code"))
    if _vendor(row.get("vendor")) == "tp-link" and code in _AP_POWER and _AP_TITLE.search(text_key(row["title"])):
        return _AP_POWER[code][0]
    return None


def _device_role(row):
    category, title = text_key(row["category"]), text_key(row["title"])
    if category == text_key(_MONITOR) and _MONITOR_TITLE.match(title):
        return "Входной", "монитора"
    if category == text_key(_GPU) and _GPU_TITLE.match(title):
        return "Выходной", "видеокарты"
    if category in _DESKTOP_NAMES and _DESKTOP_TITLE.match(title):
        return "Выходной", "настольного компьютера"
    if category == text_key(_NOTEBOOK) and _NOTEBOOK_TITLE.match(title):
        return "Выходной", "ноутбука"
    return None


def _video_ports(row, direction, device):
    opposite = "Входной" if direction == "Выходной" else "Выходной"
    fields = _fields(row, "Интерфейсы", f"{direction} интерфейс", f"{direction} разъём",
                     f"{opposite} интерфейс", f"{opposite} разъём",
                     *(f"{prefix} {name}" for name in _VIDEO_PROTOCOLS
                       for prefix in ("Разъёмы", "Количество разъёмов", "Количество выходов")))
    ports = {"attributes": fields}
    explicit = _fields(ports, f"{direction} интерфейс", f"{direction} разъём")
    reverse = _fields(ports, f"{opposite} интерфейс", f"{opposite} разъём")
    interfaces = _fields(ports, "Интерфейсы")
    for name, connector in _VIDEO_PROTOCOLS.items():
        count_fields = _fields(ports, f"Разъёмы {name}", f"Количество разъёмов {name}",
                               f"Количество выходов {name}")
        counts = count_fields if all(map(_PORT_COUNT.fullmatch, _values(count_fields))) else {}
        if count_fields and not counts:
            continue
        if explicit:
            proof = _matching_ports(explicit, connector)
        elif any(connector.search(value) for value in _values(reverse)):
            continue
        elif interfaces:
            proof = _matching_ports(interfaces, connector)
        else:
            # In laptops a DisplayPort count may mean DP Alt Mode through USB-C.
            proof = counts if name == "HDMI" and device != "монитора" else {}
        if proof:
            yield name, proof


def _video_cable(row, name):
    connector = _VIDEO_PROTOCOLS[name]
    title = text_key(row["title"])
    if _BAD_CABLE_TITLE.search(title) or _LINK_CONFLICT[name].search(title):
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
        if any(not connector.fullmatch(value) for value in _values(endpoint)) or not _values(gender) <= _MALE:
            return None
        typed = typed and bool(endpoint) and bool(gender)
        proof.update(endpoint)
        proof.update(gender)
    if typed:
        return proof
    if _CABLE_TITLE.match(title) and _PLUG_PAIRS[name].search(title) and not _AMBIGUOUS_CABLE_TITLE.search(title):
        return {**proof, _TITLE_FIELD: [row["title"]]}
    return None


def _ethernet_cable(row):
    title = text_key(row["title"])
    if (_BAD_CABLE_TITLE.search(title) or _LINK_CONFLICT["RJ45"].search(title)
            or not re.search(r"\bпатч[ -]?корд\b", title)):
        return None
    proof = _fields(row, "Тип кабеля")
    if _values(proof) != {"патч-корд"}:
        return None
    for direction, gender_field in (("Входной", "Тип входного разъёма"), ("Выходной", "Тип выходного разъёма")):
        connectors = _fields(row, f"{direction} разъём")
        interfaces = _fields(row, f"{direction} интерфейс")
        genders = _fields(row, gender_field)
        if (not connectors or not all(map(_RJ45.fullmatch, _values(connectors)))
                or not genders or not _values(genders) <= _MALE or not _values(interfaces) <= _NETWORK):
            return None
        proof.update(connectors | interfaces | genders)
    return proof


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
_ANCHOR_CATEGORIES = (_PRINTER, _UPS, _MONITOR, _GPU, _NOTEBOOK, _SWITCH, _ACCESS_POINTS, *_DESKTOPS)


def catalog_addons(conn, primary: Sequence[Mapping[str, object]], limit: int = 4,
                   *, scope: Mapping[str, object] | None = None) -> list[dict]:
    """Return exact, available, priced hardware add-ons on a psycopg dict-row connection.

    Each anchor needs its selected offer_id. A supplied doc_key also pins the
    anchor. Optional target filters are applied before candidate selection.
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
    printers, ups_units, displays, networks, points, power_switches, seen_sources = [], [], [], [], [], [], set()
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
        elif row["category"] == _SWITCH and _SWITCH_TITLE.match(text_key(row["title"])):
            fields = _fields(row, "Интерфейсы Client", "Интерфейсы Uplink")
            if proof := _matching_ports(fields, _RJ45):
                networks.append((row, proof))
            poe = _fields(row, *_POE_FIELDS)
            if active := _active_poe(poe):
                power_switches.append((row, active, poe))
        elif row["category"] == _ACCESS_POINTS:
            if active := _access_point(row):
                points.append((row, active))
        elif role := _device_role(row):
            direction, device = role
            for connector, fields in _video_ports(row, direction, device):
                displays.append((row, connector, fields, device))
            if device in {"ноутбука", "настольного компьютера"}:
                if fields := _port_count(row, "RJ45"):
                    networks.append((row, fields))

    categories = ([_CARTRIDGES] if printers else []) + ([_BATTERIES] if ups_units else [])
    if points:
        categories.append(_SWITCH)
    if power_switches:
        categories.append(_ACCESS_POINTS)
    if displays or networks:
        categories.extend(_CABLES)
    if any(device in {"ноутбука", "настольного компьютера"} for _, _, _, device in displays):
        categories.append(_MONITOR)
    if not categories:
        return []
    query = _TARGETS if scope is None else f"{_TARGETS} AND {ELIGIBLE}"
    targets = [row for row in conn.execute(query + _TARGET_ORDER, {
        **(scope or {}), "categories": categories, "excluded_ids": ids, "excluded_docs": sorted(docs),
        "battery_category": _BATTERIES, "cable_categories": list(_CABLES), "monitor_category": _MONITOR,
        "video_fields": ["Интерфейсы", "Входной интерфейс", "Входной разъём", "Входной разъем"],
        "ap_category": _ACCESS_POINTS, "ap_codes": list(_AP_POWER),
        "switch_category": _SWITCH, "poe_fields": list(_POE_FIELDS),
    }).fetchall() if (_eligible(row) and _positive_price(row.get("price"))
                    and row["doc_key"] not in docs and row["offer_id"] not in ids)]
    cartridges = [row for row in targets if row["category"] == _CARTRIDGES]
    batteries = {}
    for row in targets:
        if row["category"] == _BATTERIES and (match := _replacement_battery(row)):
            key, evidence = match
            batteries.setdefault(key, []).append((row, evidence))
    cables = [row for row in targets if text_key(row["category"]) in _CABLE_NAMES]
    video_cables = {}
    for connector in dict.fromkeys(connector for _, connector, _, _ in displays):
        matches = [(row, proof) for row in cables if (proof := _video_cable(row, connector))]
        video_cables[connector] = sorted(matches, key=lambda item: _TITLE_FIELD in item[1])
    ethernet = [(row, proof) for row in cables if networks and (proof := _ethernet_cable(row))]
    monitors = {connector: [] for _, connector, _, device in displays
                if device in {"ноутбука", "настольного компьютера"}}
    if monitors:
        monitor_rows = sorted(
            (row for row in targets if row["category"] == _MONITOR),
            key=lambda row: (row["currency"] != "RUB", row["price"], row["offer_id"]),
        )
        for row in monitor_rows:
            if not _device_role(row):
                continue
            for connector, proof in _video_ports(row, "Входной", "монитора"):
                options = monitors.get(connector)
                if options is not None and len(options) < limit:
                    options.append((row, proof))
            if all(len(options) >= limit for options in monitors.values()):
                break

    candidates = defaultdict(dict)

    def emit(source, target, relation, reason, rule, source_fields, target_fields, *, purpose=None,
             manufacturer=None, hardware_family=None):
        # Gather all proofs before spending the budget on copies of one accessory.
        sku = (_vendor(target["vendor"]), sku_key(target.get("vendor_code")))
        card = _card(source, target, relation, reason, rule, source_fields, target_fields)
        if card:
            if manufacturer:
                card.update(evidence_kind="catalog_and_vendor_model", evidence_url=manufacturer,
                            source_url=manufacturer, hardware_family=hardware_family)
                card["evidence_detail"].update(provenance="local_catalog_feed_and_vendor",
                                               manufacturer_url=manufacturer)
            lane = candidates[purpose or rule]
            lane.setdefault(card["doc_key"], (card, sku))

    for source, (vendor, model_key, fields) in printers:
        declared_model = next(iter(fields.values()))[0]
        manual = _CANON_GI490.get(model_key) if vendor == "canon" else None
        for target in cartridges:
            if manual and (proof := _canon_ink(target)):
                if "лазерный" in _values(_fields(source, "Тип принтера")) or _values(_fields(source, "Печать")) & _MONO:
                    continue
                reason = f"Canon указывает GI-490 в спецификации PIXMA {model_key.upper()}."
                emit(source, target, "compatible_with", reason, "manufacturer_ink", fields, proof,
                     purpose="printer_model", manufacturer=manual, hardware_family="canon:gi-490")
            elif proof := _cartridge_match(target, vendor, model_key, source):
                reason = f"По данным каталога, для картриджа указана модель {declared_model}."
                emit(source, target, "compatible_with", reason, "printer_model", fields, proof)

    for source, (vendor, code, fields) in ups_units:
        model = next(iter(fields.values()))[0]
        for target, proof in batteries.get((vendor, code), ()):
            reason = f"По данным каталога, для этого ИБП указана сменная батарея {model}."
            emit(source, target, "compatible_with", reason, "ups_replacement_battery", fields, proof)

    if points or power_switches:
        price_key = lambda row: (row["currency"] != "RUB", row["price"], row["offer_id"])
        target_points = sorted((row for row in targets if row["category"] == _ACCESS_POINTS), key=price_key)
        target_switches = sorted((row for row in targets if row["category"] == _SWITCH), key=price_key)

        def emit_power(switch, access, level, fields, *, reverse=False):
            manufacturer = _AP_POWER[sku_key(access["vendor_code"])][1]
            point_proof = {"Питание по спецификации TP-Link": ["IEEE 802.3" + level]}
            source, target, left, right = ((access, switch, point_proof, fields) if reverse
                                           else (switch, access, fields, point_proof))
            emit(source, target, "compatible_with",
                 f"Совместимы по IEEE 802.3{level} для питания одной точки. "
                 "Для нескольких устройств учитывайте общий бюджет PoE.",
                 "active_poe_link", left, right, manufacturer=manufacturer)

        for source, supported, fields in power_switches:
            for target in target_points:
                if (level := _access_point(target)) in supported:
                    emit_power(source, target, level, fields)
        for source, level in points:
            for target in target_switches:
                if not _SWITCH_TITLE.match(text_key(target["title"])):
                    continue
                fields = _fields(target, *_POE_FIELDS)
                if level in _active_poe(fields):
                    emit_power(target, source, level, fields, reverse=True)
                    if len(candidates["active_poe_link"]) >= 2 * limit:
                        break

    for source, connector, fields, device in displays:
        for target, proof in video_cables[connector][:limit]:
            reason = (f"По данным каталога, у {device} указан разъём {connector}, "
                      f"у кабеля — два штекера {connector}.")
            rule = "native_hdmi_cable" if connector == "HDMI" else "native_displayport_cable"
            emit(source, target, "complements", reason, rule, fields, proof, purpose="video_cable")
        if device in {"ноутбука", "настольного компьютера"}:
            for target, proof in monitors[connector]:
                reason = f"У {device} есть выход {connector}, у монитора — вход {connector}."
                emit(source, target, "complements", reason, "external_display", fields, proof)

    for source, fields in networks:
        for target, proof in ethernet[:limit]:
            reason = "У устройства есть разъём RJ45. У патч-корда — два штекера RJ45 для проводной сети."
            emit(source, target, "complements", reason, "ethernet_patch_cord", fields, proof)

    result, seen_docs, seen_skus, seen_urls = [], set(), set(), set()
    for lap in zip_longest(*(lane.values() for lane in candidates.values())):
        for card, sku in (candidate for candidate in lap if candidate is not None):
            if card["doc_key"] in seen_docs or card["url"] in seen_urls or (all(sku) and sku in seen_skus):
                continue
            seen_docs.add(card["doc_key"])
            seen_urls.add(card["url"])
            if all(sku):
                seen_skus.add(sku)
            result.append(card)
            if len(result) == limit:
                return result
    return result
