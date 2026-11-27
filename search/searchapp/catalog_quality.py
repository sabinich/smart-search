"""Pure per-variant reconciliation and a snapshot adapter for search-index builders."""

import gzip
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from html import unescape
from pathlib import Path

from .feed import TextOnly, field, platform_field
from .normalize import UNKNOWN, text_key, visible_text

MANUAL = "https://static.ippon.ru/data/download/backbasic_1500-2200_euro_manual.pdf#page=14"
WATTS = "Эффективная мощность"
VA = "Выходная мощность"
DISK = "Ёмкость диска"
FLASH = "Ёмкость"
CARD = "Объем памяти"
_MISSING = UNKNOWN | {"", "unknown", "n/a", "неизвестно", "нет сведений"}
_NEGATIVE = {"нет", "не установлен", "не установлена", "не поддерживается", "отсутствует", "no"}
_NUM = r"\d{1,13}(?:[.,]\d{1,15})?"
_CAP = re.compile(
    rf"(?<![\w.,-])({_NUM})\s*(GiB|TiB|MiB|GB|TB|MB|ГиБ|ТиБ|МиБ|ГБ|ТБ|МБ)"
    r"(?![\w/]|[\s-]*(?:/|в секунду))"
)
_CAP_LABEL = re.compile(r"(?:[её]мкость(?:\s+(?:диска|накопителя|карты памяти))?|объ[её]м\s+(?:диска|накопителя|карты памяти))\s*[:=]\s*$", re.I)
_SECONDARY_CAP = re.compile(r"(?:к[еэ]ш[\w -]*|cache|буфер[\w -]*|озу|ram|до|up to)\s*[:=-]?\s*$", re.I)
_KIT = re.compile(r"(?:\b\d+\s*[xх×]\s*\d+(?:[.,]\d+)?\s*(?:[гт]б|[gt]b)\b|\d\s*(?:[гт]б|[gt]b)\s*[xх×]\s*\d|\b(?:набор|комплект)\s+(?:из\s+)?\d|\b(?:[2-9]|[1-9]\d+)\s*шт\b)", re.I)
_ACCESSORY = re.compile(r"^(?:адаптер|переходник|картридер|ридер|корпус|бокс|док-станция|салазки|крепление|набор скоб|кабель)\b|\b(?:набор скоб|для установки ssd|без накопител\w*)\b")
_FOREIGN_HEAD = re.compile(r"^(?:(?:оперативная память|озу|ram|ноутбук|видеокарта|компьютер|материнская плата|сервер|nas|аккумулятор|планшет)\b)")
_CATEGORIES = {
    "ssd": {"внутренние твердотельные накопители (ssd)", "твердотельные накопители", "ssd", "внешние ssd", "внешние твердотельные накопители"},
    "hdd": {"жесткие диски", "внешние hdd", "внутренние hdd", "внешние жесткие диски", "hdd"},
    "usb_flash": {"флешки usb", "usb-флеш-накопители", "usb-накопители", "флеш-накопители"},
    "memory_card": {"карты памяти", "карты памяти sd", "карты памяти microsd"},
}
_STORAGE = {name: group for group, names in _CATEGORIES.items() for name in names}
_FIELD = {"disk_unspecified": DISK, "ssd": DISK, "hdd": DISK, "usb_flash": FLASH, "memory_card": CARD}
_FIELD_UNIT = re.compile(r"\s*[(,]\s*(гб|gb|тб|tb|gib|гиб)\)?$")
_CAP_FIELDS = {
    DISK: {"емкость диска", "объем диска", "емкость накопителя", "объем накопителя", "емкость"},
    FLASH: {"емкость", "емкость накопителя", "объем накопителя", "объем флеш-памяти", "объем памяти"},
    CARD: {"объем памяти", "емкость", "емкость карты памяти", "объем карты памяти"},
}
_CAP_UNITS = {
    "gb": ("gb", 1), "гб": ("gb", 1), "tb": ("gb", 1000), "тб": ("gb", 1000),
    "mb": ("gb", Decimal(".001")), "мб": ("gb", Decimal(".001")),
    "gib": ("gib", 1), "гиб": ("gib", 1), "гибибайт": ("gib", 1),
    "tib": ("gib", 1024), "тиб": ("gib", 1024),
    "mib": ("gib", Decimal(1) / 1024), "миб": ("gib", Decimal(1) / 1024),
}
_POWER_UNITS = {"вт": ("w", 1), "w": ("w", 1), "квт": ("w", 1000), "kw": ("w", 1000),
                "ва": ("va", 1), "в·а": ("va", 1), "va": ("va", 1), "ква": ("va", 1000), "kva": ("va", 1000)}
_POWER = re.compile(rf"(?<![\w.,-])({_NUM})\s*(ква|kva|квт|kw|в·а|ва|va|вт|w)(?![\w·/])", re.I)
_UPS_ACCESSORY = re.compile(r"^(?:аккумулятор\w*|батаре[яй]\w*|блок батарей|комплект батарей|батарейный модуль)\b")
_UPS = {"ибп (источники бесперебойного питания)", "источники бесперебойного питания", "ибп"}
_IPPON_TITLE = re.compile(r"(?:ибп |источник бесперебойного питания )?(?:ippon )?back basic 2200 euro(?: 2200\s*(?:va|ва))?(?: \(1108028\))?")
_LICENSE = {
    "Продление": r"\bпродление\s+лицензии\b", "Полная версия": r"\bполн(?:ая|ую)\s+(?:лицензи[яю]|верси[яю])\b",
    "Подписка": r"\bподписка\b",
}
_OS = r"(?:windows|linux|macos|android|ios)\b"
_ARCH = r"(?:x86[-_]64|armv8|aarch64|arm64)\b"


@dataclass(frozen=True)
class ReconciledOffer:
    offer_id: str
    attributes: dict[str, list[str]]
    blocked_fields: tuple[str, ...]
    claims: tuple[dict, ...]
    summary: str
    warnings: tuple[dict, ...]
    status: str
    storage_class: str | None
    capacity_status: str
    nominal_capacity_gb: str | None
    search_title: str
    description_mode: str

    def search_row(self, row: dict) -> dict:
        """Project a private index row; keep the caller's display row and identity intact."""
        if str(row.get("offer_id") or "") != self.offer_id:
            raise ValueError("offer identity mismatch")
        identity = {c["field"]: c["value"] for c in self.claims if c["field"] in ("title", "vendor", "vendor_code", "category_name")
                    and any(e["source"] == c["field"] for e in c["evidence"])}
        for key in ("title", "vendor", "vendor_code", "category_name"):
            if visible_text(identity.get(key)) != visible_text(row.get(key)):
                raise ValueError(f"variant identity mismatch for {self.offer_id}: {key}")
        projected = {**row, "attributes": {k: list(v) for k, v in self.attributes.items()},
                     "title": self.search_title, "nominal_capacity_gb": self.nominal_capacity_gb,
                     "capacity_status": self.capacity_status, "blocked_fields": self.blocked_fields}
        if self.description_mode != "source":
            projected["description"] = self.summary
        elif "index_description" in row:
            projected["description"] = row["index_description"]
        if "index_description" in row:
            projected["index_description"] = projected.get("description", "")
        if "title_norm" in projected:
            projected["title_norm"] = text_key(self.search_title)
        if "license_type" in projected:
            projected["license_type"] = field(self.attributes, "Тип лицензии")
        if "platform" in projected:
            projected["platform"] = platform_field(self.attributes, self.search_title, row.get("kind"))
        return projected


def _ev(source, value, unit=None):
    item = {"source": source, "value": value}
    if unit:
        item["unit"] = unit
    return item


def _decimal(value):
    return Decimal(value.replace(",", "."))


def _num(value):
    return format(value.normalize(), "f")


def _number_unit(value, explicit_unit, table):
    match = re.fullmatch(rf"({_NUM})\s*([a-zа-яё·]+)?", value.strip(), re.I)
    if not match or any(unit in {"Gb", "Tb", "Mb"} for unit in (match[2], explicit_unit)):
        return None
    inner = text_key(match[2])
    outer = text_key(explicit_unit)
    if inner and outer and outer != "smart" and (inner not in table or table.get(inner) != table.get(outer)):
        return None
    unit = inner or outer
    number = _decimal(match[1])
    if not unit:
        return "unitless", number
    if unit not in table:
        return None
    dimension, scale = table[unit]
    return dimension, number * scale


class _Review:
    def __init__(self, row):
        self.attrs = {}
        self.raw = defaultdict(list)
        self.claims = []
        self.warnings = []
        units = row.get("attribute_units") or {}
        for name, values in (row.get("attributes") or {}).items():
            values = values if isinstance(values, (tuple, list)) else [values]
            unit_list = units.get(name, [])
            unit_list = unit_list if isinstance(unit_list, (tuple, list)) else [unit_list] * len(values)
            for i, value in enumerate(values):
                unit = unit_list[i] if i < len(unit_list) else None
                self.raw[name].append(_ev("attributes." + name, value, unit))
                if value is None or text_key(str(value)) in _MISSING:
                    continue
                bucket = self.attrs.setdefault(name, [])
                if str(value) not in bucket:
                    bucket.append(str(value))
            unknown = [e for e in self.raw[name] if text_key(str(e["value"] or "")) in _MISSING and e["value"] != 0]
            if unknown:
                self.warn(name, "unknown_value", "missing", unknown)

    def warn(self, field, code, status, evidence):
        self.warnings.append({"field": field, "code": code, "status": status, "evidence": list(evidence)})

    def claim(self, field, value, status, evidence):
        self.claims.append({"field": field, "value": value, "status": status, "evidence": list(evidence)})


def _capacity(review, group, title, body):
    canonical = _FIELD[group]
    aliases = _CAP_FIELDS[canonical]
    fields = {}
    observations = []
    issues = []
    for name in list(review.attrs):
        base = _FIELD_UNIT.sub("", text_key(name))
        if base not in aliases:
            continue
        fields[name] = review.attrs.pop(name)
        field_unit = _FIELD_UNIT.search(text_key(name))
        for e in review.raw[name]:
            if str(e["value"]) not in fields[name]:
                continue
            parsed = _number_unit(str(e["value"]), e.get("unit") or (field_unit[1] if field_unit else None), _CAP_UNITS)
            if parsed and parsed[1] > 0:
                observations.append((*parsed, e))
            else:
                issues.append(e)
    for source, text in (("title", title), ("description", body)):
        for m in _CAP.finditer(text):
            prefix = text[max(0, m.start() - 60):m.start()]
            if _SECONDARY_CAP.search(prefix) or (source == "description" and not _CAP_LABEL.search(prefix)):
                continue
            dimension, scale = _CAP_UNITS[text_key(m[2])]
            size = _decimal(m[1]) * scale
            if size > 0:
                observations.append((dimension, size, _ev(source, m[0])))
            else:
                issues.append(_ev(source, m[0]))
    decimals = {n for d, n, _ in observations if d == "gb"}
    binary = {n for d, n, _ in observations if d == "gib"}
    bare = {n for d, n, _ in observations if d == "unitless"}
    evidence = [e for _, _, e in observations] + issues
    if issues:
        review.warn(canonical, "unparsed_capacity", "unverified", issues)
    if bare:
        review.warn(canonical, "capacity_unit_missing", "unverified", [e for d, _, e in observations if d == "unitless"])
    title_nominals = {n for d, n, e in observations if d == "gb" and e["source"] == "title"}
    binary_conflict = False
    if len(title_nominals or decimals) == 1:
        nominal = next(iter(title_nominals or decimals))

        def fits_binary_reading(n):
            return abs(n * Decimal("1.073741824") - nominal) <= max(Decimal(".01"), nominal * Decimal(".001"))

        if any(n != nominal and fits_binary_reading(n) for n in bare | decimals) or any(fits_binary_reading(n) for n in binary):
            review.warn(canonical, "possible_binary_conversion", "hypothesis", evidence)
        binary_conflict = any(not fits_binary_reading(n) for n in binary)
    elif not decimals and any(n != n.to_integral_value() for n in bare):
        review.warn(canonical, "unknown_capacity_basis", "hypothesis", evidence)
    if len(decimals) > 1 or binary_conflict or (not decimals and len(binary) > 1):
        review.warn(canonical, "capacity_conflict", "conflicting", evidence)
        return "conflicting", None
    if not decimals:
        if binary:
            review.warn(canonical, "binary_only_no_nominal", "unverified", evidence)
        return "missing", None
    value = _num(next(iter(decimals)))
    # Keep recognized original spellings usable for existing consumers.
    for name in (canonical, *fields):
        if name == canonical or text_key(name) in aliases:
            review.attrs[name] = [value + " GB"]
    review.claim("nominal_capacity_gb", value, "matched", [e for d, _, e in observations if d == "gb"])
    return "matched", value


def _ups(review, title, vendor, code, body):
    official = text_key(vendor) == "ippon" and code == "1108028" and _IPPON_TITLE.fullmatch(text_key(title))
    official = official and not any(w["code"] == "identity_conflict" for w in review.warnings)
    readings = {}
    for name, dimension, suffix in ((WATTS, "w", "Вт"), (VA, "va", "ВА")):
        observations = []
        errors = []
        for e in review.raw.get(name, []):
            if str(e["value"]) not in review.attrs.get(name, ()):
                continue
            parsed = _number_unit(str(e["value"]), e.get("unit") or "", _POWER_UNITS)
            if parsed and parsed[0] in (dimension, "unitless"):
                # These two exact UPS schema fields use W and VA respectively.
                observations.append((parsed[1], e))
            else:
                errors.append(e)
        for source, text in (("title", title), ("description", body)):
            for m in _POWER.finditer(text):
                unit, scale = _POWER_UNITS[text_key(m[2])]
                if source == "description" and not re.search(re.escape(name) + r"\s*[:=]?\s*$", text[max(0, m.start()-48):m.start()], re.I):
                    continue
                if unit == dimension:
                    observations.append((_decimal(m[1]) * scale, _ev(source, m[0])))
                elif source == "description":
                    errors.append(_ev(source, m[0]))
        numbers = {n for n, _ in observations}
        evidence = [e for _, e in observations] + errors
        if official:
            number = Decimal(1320 if dimension == "w" else 2200)
            proof = _ev(MANUAL, "1108028 / Back Basic 2200 Euro", suffix)
            proof["rating"] = _num(number)
            status = "verified"
            if errors or numbers - {number}:
                review.warn(name, "official_override", "corrected", [*evidence, proof])
            evidence = [proof, *evidence]
        elif errors or len(numbers) > 1:
            review.attrs.pop(name, None)
            review.warn(name, "ups_rating_conflict", "conflicting", evidence)
            continue
        elif numbers:
            number = next(iter(numbers))
            status = "matched" if len({e["source"] for e in evidence}) > 1 else "declared"
        else:
            continue
        readings[name] = number
        # The existing numeric selector expects base-unit scalars for both UPS fields.
        review.attrs[name] = [_num(number)]
        review.claim(name, f"{_num(number)} {suffix}", status, evidence)
    if set(readings) == {WATTS, VA} and readings[WATTS] > readings[VA]:
        evidence = [e for c in review.claims if c["field"] in readings for e in c["evidence"]]
        review.claims[:] = [c for c in review.claims if c["field"] not in readings]
        for name in readings:
            review.attrs.pop(name, None)
            review.warn(name, "watts_exceed_va", "conflicting", evidence)


def _software(review, title):
    # Licensing action and OS/CPU compatibility are separate dimensions.
    key = text_key(title)
    license_types = [value for value, pattern in _LICENSE.items() if re.search(pattern, key)]
    if len(license_types) == 1 and not re.search(r"\b(?:без|не|право|правом|возможност\w*|опци\w*)\b", key):
        value = license_types[0]
        name = "Тип лицензии"
        existing = review.attrs.get(name, [])
        if not existing or {text_key(v) for v in existing} == {text_key(value)}:
            review.attrs[name] = [value]
            review.claim(name, value, "matched" if existing else "declared", [_ev("title", title), *review.raw.get(name, [])])
        elif value in ("Полная версия", "Продление") and any(v in ("Полная версия", "Продление") for v in existing):
            review.attrs.pop(name)
            review.warn(name, "license_action_conflict", "conflicting", [_ev("title", title), *review.raw[name]])
    for name, pattern in (("Платформа", _OS), ("Совместимая архитектура/платформа", _ARCH)):
        matches = list(re.finditer(r"\b(?:только\s+)?(?:для|for|под)\s+(" + pattern + ")", key))
        if len(matches) != 1 or re.search(r"\b(?:без|не|кроме|или|либо)\b|[/+]", key):
            continue
        m = matches[0]
        if re.match(r"\s*(?:,|и\b|and\b|&)\s*(?:" + pattern + ")", key[m.end():]):
            continue
        value = m[1]
        existing = review.attrs.get(name, [])
        if not existing or value in {text_key(v) for v in existing}:
            if not existing:
                review.attrs[name] = [value]
            review.claim(name, value, "matched" if existing else "declared", [_ev("title", m[0]), *review.raw.get(name, [])])
        elif m[0].startswith("только") and all(re.fullmatch(pattern, text_key(v)) for v in existing):
            review.attrs.pop(name)
            review.warn(name, "exclusive_platform_conflict", "conflicting", [_ev("title", m[0]), *review.raw[name]])


def reconcile(row: dict) -> ReconciledOffer:
    """Return an independent search projection. Optional attribute_units parallel raw XML values."""
    review = _Review(row)
    title, vendor, code, category, kind = (str(row.get(k) or "").strip() for k in
                                         ("title", "vendor", "vendor_code", "category_name", "kind"))
    body = str(row.get("index_description", row.get("description")) or "")
    for field, value in (("title", title), ("vendor", vendor), ("vendor_code", code), ("category_name", category)):
        if value:
            review.claim(field, value, "declared", [_ev(field, value)])
        elif field in ("vendor", "vendor_code"):
            review.warn(field, "missing_identity_component", "missing", [_ev(field, row.get(field))])
    for name, value, source in (("Производитель", vendor, "vendor"), ("Артикул производителя", code, "vendor_code"),
                                ("Код производителя", code, "vendor_code")):
        if value and name in review.attrs and {text_key(v) for v in review.attrs[name]} != {text_key(value)}:
            review.attrs.pop(name)
            review.warn(name, "identity_conflict", "conflicting", [_ev(source, value), *review.raw[name]])
    cat = text_key(category)
    group = _STORAGE.get(cat) if kind == "hardware" else None
    if group and (_ACCESSORY.search(text_key(title)) or _FOREIGN_HEAD.search(text_key(title)) or _KIT.search(title)):
        review.warn("nominal_capacity_gb", "accessory_or_kit", "out_of_scope", [_ev("title", title)])
        for name in list(review.attrs):
            if _FIELD_UNIT.sub("", text_key(name)) in _CAP_FIELDS[_FIELD[group]]:
                review.attrs.pop(name)
        group = None
    if (group or cat in _UPS) and "<" in body:
        parser = TextOnly()
        parser.feed(body)
        parser.close()
        body = visible_text(" ".join(parser.parts))
    if group in ("ssd", "hdd"):
        head = re.match(r"^(?:(?:внешний|внутренний)\s+)?(ssd|твердотельный накопитель|жесткий диск|hdd)\b", text_key(title))
        if head and group != ("ssd" if head[1] in ("ssd", "твердотельный накопитель") else "hdd"):
            review.warn("storage_class", "disk_subtype_disagreement", "unverified",
                        [_ev("category_name", category), _ev("title", title)])
            group = "disk_unspecified"
    cap_status, capacity = _capacity(review, group, unescape(title), body) if group else ("not_applicable", None)
    if kind == "hardware" and cat in _UPS:
        if _ACCESSORY.search(text_key(title)) or _UPS_ACCESSORY.search(text_key(title)):
            for name in (WATTS, VA):
                if name in review.attrs:
                    review.attrs.pop(name)
                    review.warn(name, "ups_accessory_rating", "out_of_scope", [_ev("title", title), *review.raw[name]])
        else:
            _ups(review, title, vendor, code, body)
    if kind == "software":
        _software(review, title)
    used = {c["field"] for c in review.claims}
    for name, values in review.attrs.items():
        if name in used or (group and text_key(name) in _CAP_FIELDS[_FIELD[group]]):
            continue
        for value in values:
            review.claim(name, value, "negative" if text_key(value) in _NEGATIVE else "declared",
                         [e for e in review.raw.get(name, []) if str(e["value"]) == value])
    statuses = {w["status"] for w in review.warnings}
    status = ("conflicting" if "conflicting" in statuses else "corrected" if "corrected" in statuses
              else "unverified" if statuses & {"hypothesis", "unverified"} else "declared")
    summary_title = title
    for warning in review.warnings:
        if warning["status"] != "conflicting":
            continue
        if warning["code"] == "license_action_conflict":
            for pattern in _LICENSE.values():
                summary_title = re.sub(pattern, "", summary_title, flags=re.I)
        else:
            for fact in warning["evidence"]:
                if fact["source"] == "title":
                    summary_title = summary_title.replace(fact["value"], "")
    if (group and cap_status != "matched") or any(w["code"] == "accessory_or_kit" for w in review.warnings):
        # Downstream free-text and category matchers normalize case and otherwise
        # rediscover a vetoed size (including the ambiguous spelling "Gb").
        summary_title = re.sub(r"\d+(?:[.,]\d+)?\s*(?:[gmt]i?b|[гмт]и?б)\b", "", summary_title, flags=re.I)
    search_title = visible_text(summary_title).strip(" ,;-") or category
    parts = [search_title]
    for value in (vendor, code):
        if value and text_key(value) not in text_key(parts[0]):
            parts.append(value)
    if capacity is not None:
        parts.append(f"Номинальная ёмкость — {capacity} GB")
    for claim in review.claims:
        if claim["field"] in ("title", "category_name", "vendor", "vendor_code", "nominal_capacity_gb"):
            continue
        if len(parts) >= 10:
            break
        ev = claim["evidence"]
        unit = ev[0].get("unit") if ev else None
        val = claim["value"]
        if unit and unit != "smart" and re.fullmatch(_NUM, val):
            val += " " + unit
        parts.append(f"{claim['field']} — {val}")
    return ReconciledOffer(str(row.get("offer_id") or ""), review.attrs, tuple(sorted(review.raw.keys() - review.attrs.keys())),
                           tuple(review.claims), ". ".join(p for p in parts if p), tuple(review.warnings), status,
                           group, cap_status, capacity, search_title,
                           "composed" if not body.strip() else "reconciled" if group or cat in _UPS
                           or statuses & {"conflicting", "corrected", "out_of_scope"} else "source")



def project_search_rows(rows, audit_dir, *, xml_sha256):
    """Join the published XML projection to index-input rows once per catalogue snapshot."""
    directory = Path(audit_dir)
    stats = json.loads((directory / "stats.json").read_text(encoding="utf-8"))
    if stats["schema_version"] != 1 or stats["xml_sha256"] != xml_sha256:
        raise ValueError("canonical audit schema or XML snapshot mismatch")
    rows = list(rows)
    requested = {str(row["offer_id"]): row for row in rows}
    if len(requested) != len(rows):
        raise ValueError("duplicate index-input offer ID")
    projected = {}
    with gzip.open(directory / "offers.jsonl.gz", "rt", encoding="utf-8") as f:
        for line in f:
            record = json.loads(line)
            key = record["offer_id"]
            if key not in requested:
                continue
            row = requested[key]
            if key in projected or any(str(row[k]) != record[k] for k in ("category_id", "kind") if k in row):
                raise ValueError(f"duplicate or mismatched audit identity: {key}")
            result = ReconciledOffer(**{k: record[k] for k in ReconciledOffer.__dataclass_fields__})
            projected[key] = result.search_row(row)
    if requested.keys() != projected.keys():
        raise ValueError("requested offers missing from canonical audit")
    return [projected[str(row["offer_id"])] for row in rows]
