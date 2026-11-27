"""Read current offers and normalize evidence owned by an exact configurator SKU."""

import re
from dataclasses import dataclass, field
from decimal import Decimal

from .configurator_requirements import OS_PATTERNS, architectures, capacity_gb, os_identity
from .fact_provenance import offer_claims
from .feed import safe_url
from .normalize import sku_key, text_key


HOST_CATEGORIES = {
    "Rack-серверы": "rack", "Микросерверы": None, "Tower-серверы": "tower", "Blade-серверы": "blade",
}
BACKUP_CATEGORY = "Программное обеспечение для резервного копирования"
OS_ROOT = "Операционные системы"
_HOST_TITLE = re.compile(r"^(?:(?:rack|tower|blade)[ -]?)?(?:микро)?сервер\b", re.I)
_ACCESS = re.compile(r"\b(?:rds|rds[- ]?cal|cal|client access licen[cs]e)\b|клиентск\w+\s+лиценз", re.I)
_SUPPORT = re.compile(r"^(?:техподдержка|техническая поддержка|поддержка)$", re.I)
_NON_BASE = re.compile(r"\b(?:продлени\w*|апгрейд\w*|обновлени\w*|renewal|upgrade|дистрибутив)\b", re.I)
_WORKSTATION = re.compile(r"\bрабоч(?:ая|ей|ую|ие|их)\s+станци\w*|\bworkstation\b", re.I)
_SERVER_SCOPE = re.compile(r"\bсервер\w*\b|\bserver\b", re.I)

INTEL_4410Y = (
    "https://www.intel.com/content/www/us/en/products/sku/232376/"
    "intel-xeon-silver-4410y-processor-30m-cache-2-00-ghz/specifications.html"
)
INTEL_4314 = (
    "https://www.intel.com/content/www/us/en/products/sku/215269/"
    "intel-xeon-silver-4314-processor-24m-cache-2-40-ghz/specifications.html"
)
INFERIT_RS108 = "https://inferit.com/catalog/servery/1u/inferit-server-rs-108r1g3d32"
INFERIT_RED_OS = (
    "https://back.inferit.com/storage/uploads/50979c18-59db-4558-ab9e-7d0b64c9020e/"
    "Сертификат-совместимости-серверов-серии-RS-c-операционной-системой-RedOS.pdf"
)
RED_OS_8_SKU = (
    "https://www.xcom-shop.ru/"
    "red_os_standartnaya_redaktsiya_konfigyratsiya_server_vklyuchaet_1_god_garantii_yroven_obnovleniya_nachalnyy_1271189.html"
)
_SUPERMICRO = {
    ("482054", "sys-621p-trt"): "https://www.supermicro.com/en/products/system/mainstream/2u/sys-621p-trt",
    ("482071", "sys-621p-tr"): "https://www.supermicro.com/en/products/system/Mainstream/2U/SYS-621P-TR",
}


@dataclass(frozen=True, slots=True)
class Fact:
    value: str | float | int
    field: str
    shown: str
    url: str | None
    source: str = "catalog"

    def public(self):
        return {"field": self.field, "value": self.shown, "url": self.url, "source": self.source}


@dataclass(frozen=True, slots=True)
class CatalogOffer:
    offer_id: str
    title: str
    vendor: str
    vendor_code: str | None
    category: str
    category_root: str
    kind: str
    available: bool
    price: Decimal | None
    currency: str
    url: str
    description: str = ""
    attributes: dict = field(default_factory=dict)
    raw_attributes: dict | None = None
    attribute_units: dict = field(default_factory=dict)
    quality_details: dict = field(default_factory=dict)
    license_type: str | None = None
    duration: str | None = None
    family_id: str | None = None

    @property
    def link(self):
        return safe_url(self.url)

    @property
    def os(self):
        family, release, edition = os_identity(self.title)
        if not release and self.documented_release:
            release = self.documented_release.value
        return family, release, edition

    @property
    def documented_release(self):
        if (self.offer_id == "499417" and text_key(self.vendor) == "ред софт"
                and self.vendor_code == "REDOS-SRV-STD-UP0-1YE-0126"):
            return Fact("8", "Карточка точного артикула у поставщика", "Версия 8", RED_OS_8_SKU, "seller")
        return None

    @property
    def role(self):
        if self.kind == "hardware":
            if (self.category_root == "Серверы и опции" and self.category in HOST_CATEGORIES
                    and _HOST_TITLE.match(self.title)):
                return "host"
            return None
        if self.kind != "software":
            return None
        if self.category_root == OS_ROOT and self.os[0]:
            if self.os[0] == "windows_server" and _ACCESS.search(self.title):
                return "access"
            if _SUPPORT.fullmatch(self.license_type or ""):
                return "support"
            if _NON_BASE.search(self.license_type or "") or _WORKSTATION.search(self.title):
                return None
            if self.os[0] in {"astra", "red_os"} and not any(
                _SERVER_SCOPE.search(value) for value in (self.title, *(f.shown for f in self.facts("Назначение")))
            ):
                return None
            return "os"
        if self.category == BACKUP_CATEGORY and not (
            _NON_BASE.search(self.license_type or "") or _SUPPORT.fullmatch(self.license_type or "")
        ):
            return "backup"
        return None

    def facts(self, *names):
        # A reconciled reference-only field cannot become a configurator check.
        row = {"offer_id": self.offer_id, "attributes": self.attributes, "source": {
            "raw_attributes": self.attributes if self.raw_attributes is None else self.raw_attributes,
            "attribute_units": self.attribute_units,
        }}
        for claim in offer_claims(row, self.quality_details):
            if claim["field"] not in names or claim["retrieval_policy"] == "reference_only":
                continue
            item = next((e for e in claim["evidence"] if str(e["value"]) == str(claim["value"])), {})
            value = str(claim["value"])
            shown = f"{value} {item['unit']}" if item.get("unit") else value
            yield Fact(value, claim["field"], shown, self.link)

    def public(self):
        return {
            "offer_id": self.offer_id, "sku": self.vendor_code or self.offer_id,
            "title": self.title, "vendor": self.vendor, "category": self.category,
            "available": self.available, "price": str(self.price) if self.price is not None else None,
            "currency": self.currency, "url": self.link, "license_type": self.license_type,
            "duration": self.duration,
        }


def _unique(facts):
    facts = list(facts)
    return facts[0] if len({fact.value for fact in facts}) == 1 else None


def _number_facts(offer, names, pattern, convert):
    for item in offer.facts(*names):
        if match := pattern.fullmatch(item.shown):
            yield Fact(convert(match), item.field, item.shown, item.url)


_AMOUNT = r"(?P<number>[0-9]{1,9}(?:[.,][0-9]{1,6})?)\s*(?P<unit>gib|tib|гиб|тиб|gb|tb|гб|тб)"
_VALUE = re.compile(rf"(?:{_AMOUNT}|(?P<bare>[0-9]{{1,9}}(?:[.,][0-9]{{1,6}})?))", re.I)
_RACK = re.compile(r"(?P<count>[1-9]|[1-3][0-9]|4[0-8])\s*[uу]", re.I)
_CPU_COUNT = re.compile(r"[1-9][0-9]?")
_SUMMARY = re.compile(r"^rackmount\s*,\s*[1-9][0-9]?[uу]\s*,", re.I)
_SUMMARY_RAM = re.compile(rf"{_AMOUNT}\s+DDR[3-5](?:\s+ECC)?", re.I)
_SUMMARY_STORAGE = re.compile(rf"(?P<type>SSD|HDD)\s+{_AMOUNT}", re.I)
_INFERIT_RAM = re.compile(
    r"^Сервер INFERIT (?P<model>RS\d{3} [A-Z0-9]+)/(?:(?P<cpus>[1-8])[xх×])?(?P<cpu>\d{4}[A-Z]?)/"
    r"(?P<count>[1-9][0-9]?)[xх×](?P<number>[1-9][0-9]{0,3})\s*GB/",
    re.I,
)
_INFERIT_MODEL = re.compile(r"^Сервер INFERIT (?P<model>RS[12]\d{2} R1G[23][A-Z0-9]{3})/", re.I)
_INFERIT_DISKS = re.compile(
    r"(?P<disk>(?:[1-9][0-9]?[xх×][0-9]+(?:[.,][0-9]+)?\s*[GTГТ][BБ]/)+)[0-9]{3,4}-[0-9]{1,2}i/",
    re.I,
)
_DISK_ITEM = re.compile(rf"(?P<count>[1-9][0-9]?)[xх×]{_AMOUNT}", re.I)
_RAM_FIELDS = ("Объем установленной ОЗУ", "Установленная оперативная память",
               "Объем оперативной памяти", "Оперативная память")
_STORAGE_FIELDS = {
    "ssd": ("Объем SSD", "Емкость установленного SSD", "Объем установленных SSD"),
    "hdd": ("Объем HDD", "Емкость установленного HDD", "Объем установленных HDD"),
    "any": ("Объем установленных накопителей", "Общий объем установленных накопителей"),
    "usable": ("Полезная емкость массива", "Полезный объем хранилища"),
}


def _capacity(match):
    if match.groupdict().get("bare"):
        return float(match["bare"].replace(",", "."))
    return capacity_gb(match["number"], match["unit"])


def _inferit_config(offer):
    return _INFERIT_RAM.match(offer.title) if text_key(offer.vendor) in {"inferit", "инферит"} else None


def host_dimensions(offer):
    """Only catalogued configurations have installed-capacity facts."""
    blocked = set(offer.quality_details.get("blocked_fields", ()))
    disks_disputed = any(blocked.intersection(_STORAGE_FIELDS[kind]) for kind in ("ssd", "hdd"))
    summary = offer.description.strip()
    parts = [part.strip() for part in summary.split(",")] if _SUMMARY.match(summary) else []
    rack = list(_number_facts(offer, ("Высота Rackmount",), _RACK, lambda match: int(match["count"])))
    if parts:
        height = _RACK.fullmatch(parts[1])
        if height:
            rack.append(Fact(int(height["count"]), "Описание SKU", parts[1], offer.link))

    ram = list(_number_facts(offer, _RAM_FIELDS, _VALUE, _capacity))
    storage = {
        kind: list(_number_facts(offer, fields, _VALUE, _capacity))
        for kind, fields in _STORAGE_FIELDS.items()
    }
    for part in parts[2:]:
        if match := _SUMMARY_RAM.fullmatch(part):
            ram.append(Fact(_capacity(match), "Описание SKU", part, offer.link))
        if match := _SUMMARY_STORAGE.fullmatch(part):
            storage[match["type"].lower()].append(Fact(_capacity(match), "Описание SKU", part, offer.link))
    if match := _inferit_config(offer):
        ram.append(Fact(int(match["count"]) * int(match["number"]), "Название SKU",
                        f"{match['count']} × {match['number']} ГБ", offer.link))
        if match["model"].upper() == "RS108 R1G3D32":
            rack.append(Fact(1, "Спецификация INFERIT", "Высота 1U", INFERIT_RS108, "manufacturer"))
        if not disks_disputed and (drives := _INFERIT_DISKS.match(offer.title, match.end())):
            labels = drives["disk"].strip("/").split("/")
            parsed = [_DISK_ITEM.fullmatch(label) for label in labels]
            if all(parsed):
                size = sum(int(item["count"]) * _capacity(item) for item in parsed)
                storage["any"].append(Fact(size, "Название SKU", " + ".join(labels), offer.link))

    if blocked.intersection(_RAM_FIELDS):
        ram = []
    for kind, fields in _STORAGE_FIELDS.items():
        if blocked.intersection(fields):
            storage[kind] = []

    # Sum the explicitly listed SSD/HDD from one compact installed configuration.
    listed = [_unique(storage[kind]) for kind in ("ssd", "hdd") if storage[kind]]
    if parts and listed and all(listed) and not disks_disputed:
        storage["any"].append(Fact(sum(f.value for f in listed), "Описание SKU",
                                   " + ".join(f.shown for f in listed), offer.link))
    height = _unique(rack)
    form = HOST_CATEGORIES[offer.category]
    form_fact = Fact(form, "Категория", offer.category, offer.link) if form else None
    if not form_fact and height:
        form_fact = Fact("rack", height.field, height.shown, height.url, height.source)
    return {"form": form_fact, "rack_units": height, "ram": _unique(ram),
            **{f"storage_{kind}": _unique(facts) for kind, facts in storage.items()}}


def _architecture_facts(offer, *fields):
    result = {}
    for item in offer.facts(*fields):
        if re.search(r"\b(?:не|без|кроме|not|except|without)\b", item.shown, re.I):
            continue
        for architecture in architectures(item.shown):
            result[architecture] = Fact(architecture, item.field, item.shown, item.url)
    return result


def host_architectures(offer):
    facts = _architecture_facts(offer, "Архитектура процессора", "Архитектура CPU", "Архитектура")
    if (not facts and _supermicro_url(offer) and _SUMMARY.match(offer.description)
            and re.search(r"\bIntel Xeon Silver 4410Y\b", offer.description, re.I)):
        facts["x86_64"] = Fact("x86_64", "Intel Xeon Silver 4410Y", "Intel 64", INTEL_4410Y, "manufacturer")
    if not facts and (config := _inferit_config(offer)) and config["cpu"] == "4314":
        facts["x86_64"] = Fact("x86_64", "Intel Xeon Silver 4314", "Intel 64", INTEL_4314, "manufacturer")
    return facts if len(facts) == 1 else {}


def software_architectures(offer):
    facts = _architecture_facts(offer, "Совместимая архитектура/платформа", "Архитектура")
    match = re.search(r"\b(?:архитектура|арх\.|architecture)\s+([a-zа-я0-9_-]+)", offer.title, re.I)
    if offer.os[0] == "alt_server" and match:
        for architecture in architectures(match[1]):
            if facts and architecture not in facts:
                return {}
            facts.setdefault(architecture, Fact(architecture, "Название SKU", match[0], offer.link))
    return facts


def installed_sockets(offer):
    facts = list(_number_facts(offer, ("Установлено CPU",), _CPU_COUNT, lambda match: int(match[0])))
    if (config := _inferit_config(offer)) and config["cpus"]:
        facts.append(Fact(int(config["cpus"]), "Название SKU", f"{config['cpus']} × {config['cpu']}", offer.link))
    return _unique(facts)


def _supermicro_url(offer):
    if text_key(offer.vendor) != "supermicro":
        return None
    return _SUPERMICRO.get((offer.offer_id, (offer.vendor_code or "").strip().lower().rstrip(".")))


def documented_host_os(offer, family, release):
    # Keep this positive evidence scoped to two exact model identities and exact OS releases.
    if family == "windows_server" and release in {"2022", "2025"} and (url := _supermicro_url(offer)):
        return Fact(release, "Список ОС Supermicro", f"Windows Server {release}", url, "manufacturer")
    if family == "red_os" and release == "8" and text_key(offer.vendor) in {"inferit", "инферит"}:
        if match := _INFERIT_MODEL.match(offer.title):
            return Fact(release, "Сертификат INFERIT и РЕД СОФТ",
                        f"{match['model']} · РЕД ОС 8", INFERIT_RED_OS, "manufacturer")
    supported = offer.facts("Поддерживаемые операционные системы", "Поддерживаемые ОС", "Supported operating systems")
    for item in supported:
        if re.search(r"\b(?:не|без|кроме|not|except|without|beta|preview|бета)\b", item.shown, re.I):
            continue
        for part in re.split(r"[,;/\n]", item.shown):
            if os_identity(part)[:2] == (family, release):
                return item
    return None


_COLUMNS = """
    o.offer_id, o.title, o.vendor, o.vendor_code, c.name AS category, c.path[1] AS category_root,
    o.kind, o.available, o.price, o.currency, o.url, o.description, o.attributes,
    o.raw_attributes, o.attribute_units, o.quality_details, o.license_type, o.duration, o.family_id
"""
_CATALOG = f"SELECT {_COLUMNS} FROM catalog_offers o JOIN catalog_categories c USING (category_id)"
_HOSTS = """
    c.path[1] = 'Серверы и опции' AND c.name = ANY(%(host_categories)s::text[])
    AND o.kind = 'hardware' AND o.title ~* %(host_title)s
"""
_OS = """
    c.path[1] = 'Операционные системы' AND o.kind = 'software'
    AND o.title ~* %(os_title)s
"""
_LICENSE_LINE = "lower(coalesce(o.license_type, ''))"


def _offers(conn, condition, params, *, order="", limit=100):
    rows = conn.execute(
        f"{_CATALOG} WHERE {condition} {order} LIMIT %(row_limit)s",
        {**params, "row_limit": limit},
    )
    return [CatalogOffer(**row) for row in rows]


def exact_offers(conn, ids):
    if not ids:
        return {}
    return {offer.offer_id: offer for offer in _offers(conn, "o.offer_id = ANY(%(ids)s::text[])", {"ids": list(ids)})}


def host_reference_matches(offers, ref):
    key = sku_key(ref)
    hosts = [offer for offer in offers if offer.role == "host"]
    exact = [offer for offer in hosts if offer.offer_id == ref]
    codes = [offer for offer in hosts if key and key == sku_key(offer.vendor_code)]
    return exact or codes or [offer for offer in hosts if key and
                              key.rstrip(".") == sku_key(offer.vendor_code).rstrip(".")]


def candidates(conn, requirements):
    pools = {}
    host_params = {"host_categories": list(HOST_CATEGORIES), "host_title": _HOST_TITLE.pattern.replace(r"\b", r"\y")}
    available_order = "ORDER BY o.available DESC, o.price ASC NULLS LAST, o.offer_id"
    if ref := requirements.host_ref:
        key = sku_key(ref).rstrip(".")
        pools["host"] = _offers(conn, f"{_HOSTS} AND (o.offer_id = %(ref)s OR o.vendor_code_norm = ANY(%(keys)s::text[]))",
                                {**host_params, "ref": ref, "keys": [key, key + "."]}, order=available_order, limit=12)
    elif requirements.host_mode == "new":
        pools["host"] = _offers(conn, f"{_HOSTS} AND o.available", host_params, order=available_order)

    if pattern := OS_PATTERNS.get(requirements.os_family):
        release = requirements.os_release
        # A missing feed release is eligible as a draft, but a specific different release
        # takes lower priority when the buyer asked for an exact edition or version.
        prefer = r"(?:^|[^[:alnum:].])" + re.escape(release) + r"(?:$|[^[:alnum:].])" if release else "^"
        arch = {"x86_64": r"x86[-_ ]64|х86[-_ ]64|amd64|x64",
                "arm64": r"aarch64|arm[-_ ]?64|armv8", "x86": r"x86",
                "elbrus": r"e2k|эльбрус"}.get(requirements.architecture, "^")
        edition = text_key(requirements.os_edition or "")
        edition_hints = {
            "standard": r"standard|стандартн", "datacenter": "datacenter", "essentials": "essentials",
            "smolensk": "смоленск", "voronezh": "воронеж", "orel": "ор[её]л", "certified": "сертифицированн",
        }
        params = {"os_title": pattern, "release": prefer, "arch": arch,
                  "edition": edition_hints.get(edition, "^"), "cal": _ACCESS.pattern,
                  "support": _SUPPORT.pattern, "non_base": _NON_BASE.pattern,
                  "workstation": _WORKSTATION.pattern}
        order = """
            ORDER BY (o.title ~* %(release)s) DESC, o.available DESC, (o.title ~* %(edition)s) DESC,
                (concat_ws(' ', o.platform, o.title) ~* %(arch)s) DESC, o.price ASC NULLS LAST, o.offer_id
        """
        # PostgreSQL uses \y for word boundaries. Python uses \b.
        params = {key: value.replace(r"\b", r"\y") for key, value in params.items()}
        pools["os"] = _offers(conn, f"""{_OS} AND o.title !~* %(cal)s AND o.title !~* %(workstation)s
                              AND {_LICENSE_LINE} !~* %(support)s AND {_LICENSE_LINE} !~* %(non_base)s""",
                              params, order=order, limit=80)
        if requirements.access_count or requirements.rds:
            if requirements.os_family == "windows_server":
                pools["access"] = _offers(conn, f"{_OS} AND o.title ~* %(cal)s", params, order=order, limit=24)
        if requirements.support:
            pools["support"] = _offers(conn, f"{_OS} AND {_LICENSE_LINE} ~* %(support)s", params,
                                       order=order, limit=24)

    if requirements.backup or requirements.backup_gb:
        pools["backup"] = _offers(conn, """c.name = %(category)s AND o.kind = 'software' AND o.available
            AND lower(coalesce(o.license_type, '')) !~* %(excluded)s
            AND o.title ~* %(server)s AND o.title !~* %(workstation)s""",
            {"category": BACKUP_CATEGORY, "excluded": r"продлен|техподдержка|обновлен|upgrade",
             "server": r"сервер|server", "workstation": _WORKSTATION.pattern.replace(r"\b", r"\y")},
            order="ORDER BY o.price ASC NULLS LAST, o.offer_id",
            limit=30)
    return {slot: [offer for offer in choices if offer.role == slot] for slot, choices in pools.items()}


def graph_evidence(conn, offers):
    """Reuse published, current, identity-pinned exact compatibility edges."""
    if len(offers) < 2:
        return {}
    rows = conn.execute("""
        SELECT e.source_id, e.target_id, e.reason, e.version, e.source_url
        FROM recommendation_published_edges e
        JOIN catalog_offers a ON a.offer_id = e.source_id
            AND a.vendor = e.source_vendor AND a.vendor_code = e.source_vendor_code
        JOIN catalog_offers b ON b.offer_id = e.target_id
            AND b.vendor = e.target_vendor AND b.vendor_code = e.target_vendor_code
        WHERE e.source_kind = 'offer' AND e.target_kind = 'offer' AND e.relation = 'compatible_with'
          AND e.source_id = ANY(%(ids)s::text[]) AND e.target_id = ANY(%(ids)s::text[])
    """, {"ids": list(offers)})
    return {(r["source_id"], r["target_id"]):
            Fact(r["version"], "Проверенная связь каталога", f"{r['reason']} ({r['version']})", r["source_url"], "graph")
            for r in rows}
