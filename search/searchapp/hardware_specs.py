"""Typed hardware constraints and their offer-level PostgreSQL predicate.

Merge ``parse_specs(text).sql_args`` into the offer parameters and append
``AND {SPEC_ELIGIBILITY}`` where alias ``o`` is ``catalog_offers``. Use
``.lexical`` for text retrieval and keep the same parameters in every lane.
An empty parameter list leaves offer eligibility unchanged.
"""

import re
from bisect import bisect_left
from dataclasses import dataclass
from decimal import Decimal

from .catalog_intent import requested_spec_text
from .normalize import text_key


@dataclass(frozen=True, slots=True)
class Spec:
    field: str
    operator: str
    value: str


@dataclass(frozen=True, slots=True)
class HardwareSpecs:
    lexical: str
    constraints: tuple[Spec, ...]

    @property
    def sql_args(self) -> dict[str, list[str]]:
        return {"hardware_specs": [f"{s.field}:{s.operator}:{s.value}" for s in self.constraints]}


_NUMBER = r"(?:[0-9]{1,3}(?: [0-9]{3}){1,2}|[0-9]{1,8})(?:[.,][0-9]{1,6})?"
_OPERATORS = {
    "не менее": "ge", "не меньше": "ge", "не ниже": "ge", "как минимум": "ge", "минимум": "ge",
    "от": "ge", ">=": "ge", "≥": "ge", "at least": "ge",
    "не более": "le", "не больше": "le", "не выше": "le", "максимум": "le", "до": "le",
    "<=": "le", "≤": "le", "at most": "le",
    "более": "gt", "свыше": "gt", ">": "gt", "менее": "lt", "меньше": "lt", "<": "lt", "ровно": "eq",
}
_COMPARISON = "|".join(map(re.escape, _OPERATORS))
_UNITS = {
    "gb": Decimal(1), "гб": Decimal(1), "tb": Decimal(1000), "тб": Decimal(1000),
    "gib": Decimal("1.073741824"), "гиб": Decimal("1.073741824"),
    "tib": Decimal("1099.511627776"), "тиб": Decimal("1099.511627776"),
    "kw": Decimal(1000), "квт": Decimal(1000), "квт·а": Decimal(1000), "kva": Decimal(1000), "ква": Decimal(1000),
}
_CAPACITY = r"gib|tib|гиб|тиб|gb|tb|гб|тб"
_PORT = r"порт(?:ами|овый|ового|овых|овая|овые|ов|ам|а|ы)?|ports?"
_SCREEN = re.compile(r"\b(?:диагонал\w*|монитор\w*|ноутбук\w*|ноуты?|лэптоп\w*|экран\w*|диспле\w*|телевизор\w*|monitors?|laptops?|screens?)\b")
_SWITCH = re.compile(r"\b(?:коммутатор\w*|свитч\w*|switch(?:es)?)\b")
_UPS = re.compile(r"\b(?:ибп|ups|бесперебойник\w*|бесперебойн\w+\s+питани\w*)\b")
_PSU = re.compile(r"\b(?:блок\w*\s+питани\w*|бп|psu|power supply)\b")
_POWER_USAGE = re.compile(r"\b(?:потреблени\w*|потребля\w*|входн\w*|бюджет\w*|budget)\b")
_EXCLUDED = re.compile(r"\b(?:без|кроме|исключая|не|without|no)\s+(?:(?:поддержк\w*|нуж\w*)\s+)?$")
_POST_EXCLUDED = re.compile(r"\s+(?:не\s+(?:нуж\w*|требу\w*)|excluded)\b")
_OR = re.compile(r"\b(?:или|либо|or)\b")
_DANGLING = re.compile(r"(?:^|\s+)(?:с|со|на|и|with|and)\b[\s,/;:+-]*$|[\s,/;:+-]+$")


def _quantity(units=""):
    unit = rf"\s*(?P<unit>{units})" if units else ""
    return (rf"(?:(?P<op>{_COMPARISON})\s*)?"
            rf"(?:(?P<lower>{_NUMBER})\s*(?:-|до)\s*)?(?P<value>{_NUMBER}){unit}")


def _rule(pattern):
    return re.compile(rf"(?<![\w.-])(?:{pattern})(?![\w-]|\.(?=\w))")


def _around(marker, quantity):
    return (_rule(rf"(?:{marker})\s*[:=]?\s*{quantity}"), _rule(rf"{quantity}\s+(?:{marker})"))


_CAPACITY_RULES = tuple((field, pat) for field, marker in (
    ("ram_gb", r"ram|озу|оперативн\w+\s+памят\w*"),
    ("ssd_gb", r"ssd|ссд|твердотельн\w+\s+накопител\w*"),
    ("hdd_gb", r"hdd|жестк\w+\s+диск\w*"),
    ("disk_gb", r"диск\w*|накопител\w*|storage"),
) for pat in _around(marker, _quantity(_CAPACITY)))
_CONNECTOR_RULES = tuple((field, pat) for field, marker in (
    ("ports_hdmi", "hdmi"), ("ports_usb_c", r"usb[ -]?c|type[ -]?c"),
    ("ports_rj45", r"rj[ -]?45"), ("ports_dp", "displayport"), ("ports_usb2", r"usb\s*2[.]0"),
) for pat in (
    _rule(rf"{_quantity()}\s*(?:(?:{_PORT})\s+)?(?:{marker})"),
    _rule(rf"(?:{marker})\s*[:=]?\s*{_quantity()}\s*(?:{_PORT})"),
))
_INCHES = r'дюйм\w*|inches|inch|in|["″”]'
_SCREEN_RULES = (
    _rule(_quantity(_INCHES)),
    _rule(rf"диагонал\w*\s*[:=]?\s*{_quantity(_INCHES)}"),
    _rule(rf"диагонал\w*\s*[:=]?\s*{_quantity()}(?!\s*(?:мм|см|mm|cm)\b)"),
)

_MONITOR = re.compile(r"\b(?:монитор(?:а|у|ом|е|ы|ов)?|monitors?)\b")
_REFRESH = _rule(_quantity(r"гц|hz"))
_RESOLUTIONS = {
    "4k": "3840x2160", "4к": "3840x2160", "uhd": "3840x2160",
    "qhd": "2560x1440", "wqhd": "2560x1440", "1440p": "2560x1440",
    "fullhd": "1920x1080", "fhd": "1920x1080", "1080p": "1920x1080",
}
_RESOLUTION = _rule(r"(?:разрешени\w*[ :=]+)?(?P<mode>4[kк]|uhd|w?qhd|full ?hd|fhd|1080p|1440p|"
                    r"[1-9][0-9]{2,4}\s*[xх×]\s*[1-9][0-9]{2,4})")
_CONTRADICTORY_SCREEN = re.compile(
    rf"\bровно\s+(?P<first>{_NUMBER})(?:\s*(?:{_INCHES}))?\s+(?:и|а\s+также)\s+"
    rf"ровно\s+(?P<second>{_NUMBER})\s*(?:{_INCHES})"
)
_SWITCH_PORTS = _rule(rf"{_quantity()}\s*(?:-\s*)?(?:{_PORT})")
_VA = _rule(_quantity(r"квт·а|ква|kva|ва|va"))
_W = _rule(_quantity(r"киловатт\w*|квт|kw|ватт\w*|вт|watts?|w"))
_FEATURE_EXCLUSION = r"(?:(?P<negative>без(?:\s+поддержки)?|without|no)\s+)?"
_POE = _rule(rf"{_FEATURE_EXCLUSION}(?:(?P<passive>passive|пассивн\w*)\s+)?poe(?P<plus>\+{{1,2}})?")
_WIFI = _rule(rf"{_FEATURE_EXCLUSION}(?:wi[ -]?fi|вай[ -]?фай)(?:\s*(?P<generation>6e|[4-7]))?")
_WIFI_PROTOCOL = _rule(rf"{_FEATURE_EXCLUSION}(?:ieee\s+)?802[.]11(?P<protocol>ac|ax|be|[abgn])")
_NO_DISK = _rule(rf"(?:без|without|no)\s+(?P<medium>ssd|hdd)(?!\s*{_NUMBER}\s*(?:{_CAPACITY})\b)")
_MEMORY = re.compile(r"\b(?:озу|памят\w*|ram)\b")
_DDR = _rule(r"(?:строго\s+)?(?:ddr|ддр)\s*(?P<generation>[345])")
_INTERFACE = _rule(
    r"(?:usb|юсб)\s*(?P<generation>[23]\.[012])\s*(?:type|тип)\s*[- ]?\s*(?P<form>[ac])",
)
_STORAGE_INTERFACE = _rule(r"(?:sata|сата)[ -]?(?P<generation>iii|ii|3(?:[.]0)?|2(?:[.]0)?)")
_STORAGE_DEVICE = re.compile(r"\b(?:ssd|ссд|hdd|накопител\w*|твердотельн\w+)\b")
_PCIE = _rule(r"pci(?:[ -]?e|[ -]+express)(?:\s+(?P<generation>[2-7])(?:[.]0)?)?")
_MOTHERBOARD = re.compile(
    r"\b(?:(?:материнская|системная)\s+плата|(?:материнскую|системную)\s+плату|"
    r"(?:материнские|системные)\s+платы|матплат(?:а|у|ы)|материнк(?:а|у|и)|motherboards?|mainboards?|"
    r"плат\w*[^.;!?]{0,42}(?:сокет\w*|разъем\w*)\s+(?:am[45]|lga[ -]?\d+|sp5))\b"
)
_DEVICE_REFERENCE = re.compile(r"\b(?:для|к|от|for)\s+$")
_SOCKET_SEPARATOR = r"\s*-?\s*"
_SOCKET = _rule(
    r"(?:(?:обязательно|строго|только)\s+)?(?:(?:на|под|с|со|with)\s+)?"
    r"(?:(?:socket|сокет(?:е|ом|а)?)(?:\s*[:=]\s*|\s+))?"
    rf"(?P<socket>(?:am|ам){_SOCKET_SEPARATOR}[45]|(?:sp|сп){_SOCKET_SEPARATOR}5|"
    rf"(?:lga|лга){_SOCKET_SEPARATOR}[0-9]{{3,4}})",
)
_SOCKET_KEY = str.maketrans({"а": "a", "м": "m", "л": "l", "г": "g", "с": "s", "п": "p", " ": None, "-": None})
_SOCKET_ALTERNATIVE = re.compile(r"\s*/\s*(?:[0-9]|socket|сокет|am|ам|lga|лга|sp|сп)")
_PLUG_CODE = r"(?:iec\s+60320\s+)?[cс](?:13|14|19|20)"
_PLUG_ALTERNATIVE = re.compile(rf"\s*(?:[/,]|и\b|and\b)\s*{_PLUG_CODE}\b")
_UPS_PLUGS = tuple((field, _rule(rf"(?:{direction})\s*[:=]?\s*(?P<plug>{_PLUG_CODE})")) for field, direction in (
    ("ups_input_plug", r"вход(?:ом|е|а)?(?:\s+питания)?|входн\w+\s+разъем\w*|input"),
    ("ups_output_plug", r"выход(?:ом|е|а)?|выходн\w+\s+разъем\w*|розетк\w*|output"),
))
_RACK_SERVER = re.compile(r"\b(?:rack[ -](?:сервер\w*|servers?)|стоечн\w+\s+сервер\w*)\b")
_RACK_HEIGHT = _rule(rf"(?:(?:высот(?:а|е|ой|ы)|height)\s*[:=]?\s*)?{_quantity(r'u|юнит\w*')}")


def _number(value):
    return Decimal(value.replace(" ", "").replace(",", "."))


def _numeric_spec(field, match):
    groups = match.groupdict()
    unit = groups.get("unit") or ""
    factor = Decimal(1000) if unit.startswith("киловатт") else _UNITS.get(unit, Decimal(1))
    value = _number(groups["value"]) * factor
    if value <= 0 or ("ports" in field and value != value.to_integral_value()):
        return None
    if first := groups["lower"]:
        lower = _number(first) * factor
        if lower <= 0 or lower > value or groups["op"] not in {None, "от"}:
            return None
        return Spec(field, "between", f"{lower.normalize():f},{value.normalize():f}")
    return Spec(field, _OPERATORS.get(groups["op"], "eq"), f"{value.normalize():f}")


def _can_consume(query, match):
    return not (_EXCLUDED.search(query[:match.start()]) or _POST_EXCLUDED.match(query, match.end()))


def _device_is_requested(query, pattern):
    match = pattern.search(query)
    return match is not None and not _DEVICE_REFERENCE.search(query[:match.start()])


def _capacity_candidates(query):
    matches = [(match.start(), match.end(), spec, match.span("value"))
               for field, rule in _CAPACITY_RULES for match in rule.finditer(query)
               if _can_consume(query, match) and (spec := _numeric_spec(field, match))]
    specific = {(start, end, amount) for start, end, spec, amount in matches if spec.field != "disk_gb"}
    candidates = sorted({(start, end, spec) for start, end, spec, amount in matches
                         if spec.field != "disk_gb" or not any(
                             left <= start and end <= right and amount == value for left, right, value in specific
                         )}, key=lambda item: item[:2])

    # Keep only bindings shared by every maximum nonoverlapping interpretation.
    # For example "16 GB RAM 512 GB SSD" is complete, but "16 GB SSD 512 GB"
    # cannot establish which quantity the SSD marker qualifies.
    starts = [start for start, _, _ in candidates]
    best = [(0, frozenset())] * (len(candidates) + 1)
    for index in range(len(candidates) - 1, -1, -1):
        candidate = candidates[index]
        count, included = best[bisect_left(starts, candidate[1])]
        skipped_count, skipped = best[index + 1]
        if count + 1 > skipped_count:
            best[index] = (count + 1, included | {candidate})
        elif count + 1 == skipped_count:
            best[index] = (skipped_count, skipped & (included | {candidate}))
        else:
            best[index] = best[index + 1]
    return best[0][1]


def _power_output(query, match):
    return not _POWER_USAGE.search(re.split(r"[,;/]", query[:match.start()])[-1])


def parse_specs(text: str, *, category_id: str | None = None) -> HardwareSpecs:
    """Extract unambiguous, conjunctive specs from a normalized buyer query."""
    query = text_key(text)
    if _OR.search(query):
        return HardwareSpecs(query, ())
    rules = list(_CONNECTOR_RULES)
    if category_id in {"70824", "80843", "92427", "73180"} or _SCREEN.search(query):
        rules.extend(("screen_in", rule) for rule in _SCREEN_RULES)
    native_display = _device_is_requested(query, _MONITOR)
    if native_display:
        rules.append(("refresh_hz", _REFRESH))
    if category_id == "85741" or _SWITCH.search(query):
        rules.append(("switch_ports", _SWITCH_PORTS))
    rules.append(("ups_va", _VA))
    if category_id == "74887" or _PSU.search(query):
        rules.append(("psu_w", _W))
    elif category_id == "82080" or _UPS.search(query) or any(_power_output(query, match) for match in _VA.finditer(query)):
        rules.append(("ups_w", _W))

    candidates = list(_capacity_candidates(query))
    if native_display:
        for match in _RESOLUTION.finditer(query):
            if _can_consume(query, match):
                mode = re.sub(r"\s+", "", match["mode"]).replace("×", "x").replace("х", "x")
                candidates.append((*match.span(), Spec("native_resolution", "has", _RESOLUTIONS.get(mode, mode))))
    for field, rule in rules:
        for match in rule.finditer(query):
            if field in {"ups_va", "ups_w", "psu_w"} and not _power_output(query, match):
                continue
            if _can_consume(query, match) and (spec := _numeric_spec(field, match)):
                candidates.append((*match.span(), spec))
    for match in _POE.finditer(query):
        if _can_consume(query, match):
            value = "passive" if match["passive"] else {"+": "at", "++": "bt"}.get(match["plus"], "any")
            candidates.append((*match.span(), Spec("poe", "lacks" if match["negative"] else "has", value)))
    for match in _WIFI.finditer(query):
        if _can_consume(query, match):
            candidates.append((*match.span(), Spec("wifi", "lacks" if match["negative"] else "has", match["generation"] or "any")))
    for match in _WIFI_PROTOCOL.finditer(query):
        if _can_consume(query, match):
            candidates.append((*match.span(), Spec("wifi", "lacks" if match["negative"] else "has", match["protocol"])))
    for match in _NO_DISK.finditer(query):
        if _can_consume(query, match):
            candidates.append((*match.span(), Spec(f"{match['medium']}_gb", "lacks", "any")))
    if category_id == "76963" or _MEMORY.search(query):
        for match in _DDR.finditer(query):
            if _can_consume(query, match):
                candidates.append((*match.span(), Spec("memory_standard", "has", "ddr" + match["generation"])))
    for match in _INTERFACE.finditer(query):
        if _can_consume(query, match):
            interface = f"usb {match['generation']} type-{match['form']}"
            candidates.append((*match.span(), Spec("interface_standard", "has", interface)))
    for match in _STORAGE_INTERFACE.finditer(query):
        if _can_consume(query, match):
            generation = "3" if match["generation"] == "iii" or match["generation"].startswith("3") else "2"
            candidates.append((*match.span(), Spec("storage_interface", "has", "sata" + generation)))
    if category_id in {"78997", "79574", "90092"} or _STORAGE_DEVICE.search(query):
        for match in _PCIE.finditer(query):
            if _can_consume(query, match):
                candidates.append((*match.span(), Spec("storage_interface", "has", "pcie" + (match["generation"] or ""))))
    if category_id == "75936" or _device_is_requested(query, _MOTHERBOARD):
        sockets = list(_SOCKET.finditer(query))
        if len(sockets) == 1 and _can_consume(query, match := sockets[0]) and not _SOCKET_ALTERNATIVE.match(query, match.end()):
            candidates.append((*match.span(), Spec("motherboard_socket", "has", match["socket"].translate(_SOCKET_KEY))))
    if category_id == "82080" or _device_is_requested(query, _UPS):
        for field, rule in _UPS_PLUGS:
            for match in rule.finditer(query):
                if _can_consume(query, match) and not _PLUG_ALTERNATIVE.match(query, match.end()):
                    candidates.append((*match.span(), Spec(field, "has", "c" + match["plug"][-2:])))
    if category_id == "86563" or _device_is_requested(query, _RACK_SERVER):
        heights = list(_RACK_HEIGHT.finditer(query))
        if len(heights) == 1 and _can_consume(query, match := heights[0]):
            if spec := _numeric_spec("rack_height_u", match):
                candidates.append((*match.span(), spec))

    parts, specs, cursor = [], [], 0
    for start, end, spec in sorted(candidates, key=lambda item: (item[0], -item[1], item[2].field == "disk_gb")):
        if start < cursor:
            continue
        parts.append(_DANGLING.sub("", query[cursor:start].strip()))
        specs.append(spec)
        cursor = end
    if not specs:
        return HardwareSpecs(query, ())
    parts.append(query[cursor:].strip(" .,!?/;:+-"))
    lexical = text_key(" ".join(parts))
    lexical = re.sub(r"^(?:с|со|и|with|and)$", "", lexical)
    return HardwareSpecs(lexical, tuple(dict.fromkeys(specs)))


def parse_requested_specs(text, *, category_id=None):
    return parse_specs(requested_spec_text(text), category_id=category_id)


def conflicting_screen_sizes(text):
    text = text_key(text)
    if not _SCREEN.search(text) or _OR.search(text):
        return False
    return any(Decimal(match["first"].replace(" ", "").replace(",", ".")) !=
               Decimal(match["second"].replace(" ", "").replace(",", "."))
               for match in _CONTRADICTORY_SCREEN.finditer(text))


def _attributes(*keys):
    return " || ".join(f"COALESCE(o.attributes->'{key}', '[]'::jsonb)" for key in keys)


def _scoped(categories, evidence):
    return f"CASE WHEN o.category_id IN ({categories}) THEN {evidence} ELSE '[]'::jsonb END"


_SSD = _attributes("Объем установленного SSD")
_HDD = _attributes("Объем установленного HDD")
_DISK_CAPACITY = _attributes("Ёмкость диска", "Емкость диска")
_STANDALONE_SSD = _scoped("'79574'", _DISK_CAPACITY)
_STANDALONE_HDD = ("CASE WHEN o.category_id IN ('78997','90092') AND o.title_norm ~ "
                   "'^(?:внешний )?(?:жесткий диск|hdd)( |$)' "
                   f"THEN {_DISK_CAPACITY} ELSE '[]'::jsonb END")
_STANDALONE_DISK = _scoped("'79574','78997','90092'", _DISK_CAPACITY)
_UPS_CATEGORIES = "'82080','83736'"

# Only an explicit port count in the switch's own title is exact. Structured
# Matrix entries each prove a lower bound for their reported speed class.
_SWITCH_COUNTS = _attributes("Количество портов", "Количество сетевых портов") + r"""
    || COALESCE((SELECT jsonb_agg(found[1]) FROM regexp_matches(o.title_norm,
       '^(?:коммутатор +)?([1-9][0-9]{0,2})[ -]*(?:порт(?:овый|ов|а|ы)?|ports?)( |$)', 'g') found), '[]'::jsonb)
    || CASE WHEN req.operator IN ('ge','gt') AND split_part(CASE WHEN o.quality_status IS NULL THEN o.description ELSE o.index_description END, ' · ', 1) = 'Матрица'
       THEN COALESCE((SELECT jsonb_agg(found[1]) FROM regexp_matches(split_part(CASE WHEN o.quality_status IS NULL THEN o.description ELSE o.index_description END, ' · ', 2),
       '(?:^|,)[ ]*([1-9][0-9]{0,2})[ ]*×[ ]*(?:[0-9]+(?:/[0-9]+)+|gigabit)[ ]+ports?(?=[ ,]|$)', 'gi') found), '[]'::jsonb)
       ELSE '[]'::jsonb END
"""
_EVIDENCE = {
    "screen_in": _attributes("Диагональ экрана", "Диагональ"),
    "native_resolution": _attributes("Разрешение экрана", "Максимальное разрешение экрана"),
    "refresh_hz": _attributes("Частота обновления", "Частота обновления экрана"),
    "ram_gb": _attributes("Объем установленной ОЗУ", "Оперативная память"),
    "ssd_gb": f"{_SSD} || {_STANDALONE_SSD}",
    "hdd_gb": f"{_HDD} || {_STANDALONE_HDD}",
    "disk_gb": f"{_SSD} || {_HDD} || {_STANDALONE_DISK} || {_attributes('Емкость накопителя')}",
    "ups_va": _scoped(_UPS_CATEGORIES, _attributes("Выходная мощность")),
    "ups_w": _scoped(_UPS_CATEGORIES, _attributes("Эффективная мощность")),
    "psu_w": _attributes("Мощность блока питания", "Мощность БП") + " || " + _scoped("'74887'", _attributes("Мощность")),
    "ports_hdmi": _attributes("Разъемы HDMI"),
    "ports_usb_c": _attributes("Разъемы Type-C"),
    "ports_rj45": _attributes("Разъемы RJ45"),
    "ports_dp": _attributes("Разъемы DisplayPort"),
    "ports_usb2": _attributes("Разъемы USB 2.0"),
    "switch_ports": _scoped("'85741'", _SWITCH_COUNTS),
    "poe": _attributes("ПредоставлениеPoE", "Предоставление PoE"),
    "wifi": _attributes("Протоколы Wi-Fi"),
    "memory_standard": _attributes("Тип памяти", "Тип установленной памяти"),
    "interface_standard": _attributes("Интерфейс подключения", "Интерфейс устройства"),
    "storage_interface": _attributes("Интерфейс", "Интерфейс подключения"),
    "motherboard_socket": _scoped("'75936'", _attributes("Сокет")),
    "ups_input_plug": _scoped("'82080'", _attributes("Вход питания")),
    "ups_output_plug": _scoped("'82080'", _attributes("Выходной разъем")),
    "rack_height_u": _scoped("'86563'", _attributes("Высота Rackmount")),
}
_SQL_EVIDENCE = "\n".join(f"WHEN '{field}' THEN {expression}" for field, expression in _EVIDENCE.items())

SPEC_ELIGIBILITY = rf"""
CASE
    WHEN COALESCE(cardinality(%(hardware_specs)s::text[]), 0) = 0 THEN TRUE
    WHEN o.kind IS DISTINCT FROM 'hardware' THEN FALSE
    ELSE NOT EXISTS (
        SELECT 1
        FROM unnest(%(hardware_specs)s::text[]) AS requested(spec)
        CROSS JOIN LATERAL (
            SELECT split_part(requested.spec,':',1) AS field, split_part(requested.spec,':',2) AS operator,
                   split_part(requested.spec,':',3) AS value
        ) AS req
        CROSS JOIN LATERAL (SELECT CASE req.field
            {_SQL_EVIDENCE}
            ELSE '[]'::jsonb END AS items
        ) AS evidence
        WHERE NOT COALESCE((
            SELECT CASE WHEN req.operator = 'lacks' THEN bool_and(COALESCE(
                item.value IN ('нет','отсутствует','не поддерживается','не установлен','не установлено','0'), FALSE))
            ELSE bool_or(CASE
                WHEN req.field IN ('memory_standard','interface_standard') AND req.operator = 'has'
                    THEN regexp_replace(item.value,'[[:space:]]+',' ','g') = req.value
                WHEN req.field = 'native_resolution' AND req.operator = 'has' THEN
                    CASE regexp_replace(translate(item.value,'х×','xx'),'[[:space:]]+','','g')
                        WHEN '4k' THEN '3840x2160' WHEN '4к' THEN '3840x2160' WHEN 'uhd' THEN '3840x2160'
                        WHEN 'qhd' THEN '2560x1440' WHEN 'wqhd' THEN '2560x1440' WHEN '1440p' THEN '2560x1440'
                        WHEN 'fhd' THEN '1920x1080' WHEN 'fullhd' THEN '1920x1080' WHEN '1080p' THEN '1920x1080'
                        ELSE regexp_replace(translate(item.value,'х×','xx'),'[[:space:]]+','','g')
                    END = req.value
                WHEN req.field = 'storage_interface' AND req.operator = 'has' THEN
                    CASE req.value
                        WHEN 'sata3' THEN item.value ~ '^sata[ -]?(iii|3(?:[.]0)?)$'
                        WHEN 'sata2' THEN item.value ~ '^sata[ -]?(ii|2(?:[.]0)?)$'
                        WHEN 'pcie' THEN item.value ~ '^pci(?:[ -]?e|[ -]+express)([[:space:]]|$)'
                        ELSE req.value ~ '^pcie[2-7]$' AND item.value ~ (
                            '^pci(?:[ -]?e|[ -]+express)[[:space:]]+' || right(req.value,1) || '(?:[.]0)?([[:space:]]|$)')
                    END
                WHEN req.field = 'motherboard_socket' AND req.operator = 'has' THEN
                    regexp_replace(item.value, '^(?:(?:socket|сокет)[[:space:]]+)?(am|lga|sp)[[:space:]]*-?[[:space:]]*([0-9]+)$',
                                   '\1\2') = req.value
                WHEN req.field IN ('ups_input_plug','ups_output_plug') AND req.operator = 'has' THEN
                    regexp_replace(item.value, '^iec[[:space:]]+60320[[:space:]]+', '') = req.value
                WHEN req.field = 'poe' AND req.operator = 'has' THEN CASE req.value
                    WHEN 'any' THEN item.value ~ '802[.]3(af|at|bt)([^[:alnum:]]|$)'
                    WHEN 'passive' THEN item.value = 'passive poe'
                    ELSE item.value ~ ('802[.]3' || req.value || '([^[:alnum:]]|$)') END
                WHEN req.field = 'wifi' AND req.operator = 'has' THEN CASE req.value
                    WHEN 'any' THEN item.value ~ '802[.]11[[:alpha:]]+'
                    WHEN '6e' THEN item.value ~ '(wi[ -]?fi[ ]*6e)([^[:alnum:]]|$)'
                    WHEN 'a' THEN item.value ~ '802[.]11a([^[:alnum:]]|$)'
                    WHEN 'b' THEN item.value ~ '802[.]11b([^[:alnum:]]|$)'
                    WHEN 'g' THEN item.value ~ '802[.]11g([^[:alnum:]]|$)'
                    WHEN 'n' THEN item.value ~ '802[.]11n([^[:alnum:]]|$)'
                    WHEN 'ac' THEN item.value ~ '802[.]11ac([^[:alnum:]]|$)'
                    WHEN 'ax' THEN item.value ~ '802[.]11ax([^[:alnum:]]|$)'
                    WHEN 'be' THEN item.value ~ '802[.]11be([^[:alnum:]]|$)'
                    ELSE item.value ~ ('802[.]11' || (CASE req.value WHEN '4' THEN 'n' WHEN '5' THEN 'ac'
                                                WHEN '6' THEN 'ax' WHEN '7' THEN 'be' END) || '([^[:alnum:]]|$)') END
                WHEN measured.value IS NOT NULL THEN CASE req.operator
                    WHEN 'eq' THEN measured.value = req.value::numeric
                    WHEN 'ge' THEN measured.value >= req.value::numeric
                    WHEN 'gt' THEN measured.value > req.value::numeric
                    WHEN 'le' THEN measured.value <= req.value::numeric
                    WHEN 'lt' THEN measured.value < req.value::numeric
                    WHEN 'between' THEN measured.value BETWEEN split_part(req.value,',',1)::numeric
                                                          AND split_part(req.value,',',2)::numeric
                    ELSE FALSE END
                ELSE FALSE END) END
            FROM jsonb_array_elements_text(CASE jsonb_typeof(evidence.items)
                WHEN 'array' THEN evidence.items ELSE jsonb_build_array(evidence.items) END) AS raw(value)
            CROSS JOIN LATERAL (SELECT lower(btrim(raw.value)) AS value) AS item
            CROSS JOIN LATERAL (SELECT regexp_match(item.value,
                '^([0-9]{{1,12}}(?:[.,][0-9]{{1,12}})?)[ ]*([[:alpha:]"″·]*)$') AS parts) AS numeric_text
            CROSS JOIN LATERAL (SELECT replace(numeric_text.parts[1],',','.')::numeric * CASE
                WHEN req.field = 'rack_height_u' THEN CASE WHEN numeric_text.parts[2] = 'u' THEN 1 END
                WHEN numeric_text.parts[2] = '' THEN 1
                WHEN req.field IN ('ram_gb','ssd_gb','hdd_gb','disk_gb') THEN CASE numeric_text.parts[2]
                    WHEN 'gb' THEN 1 WHEN 'гб' THEN 1 WHEN 'tb' THEN 1000 WHEN 'тб' THEN 1000
                    WHEN 'gib' THEN 1.073741824 WHEN 'гиб' THEN 1.073741824
                    WHEN 'tib' THEN 1099.511627776 WHEN 'тиб' THEN 1099.511627776 END
                WHEN req.field = 'ups_va' AND numeric_text.parts[2] IN ('va','ва') THEN 1
                WHEN req.field = 'ups_va' AND numeric_text.parts[2] IN ('kva','ква','квт·а') THEN 1000
                WHEN req.field IN ('ups_w','psu_w') AND numeric_text.parts[2] IN ('w','вт','ватт','watts') THEN 1
                WHEN req.field IN ('ups_w','psu_w') AND numeric_text.parts[2] IN ('kw','квт','киловатт') THEN 1000
                WHEN req.field = 'refresh_hz' AND numeric_text.parts[2] IN ('hz','гц') THEN 1
                WHEN req.field = 'screen_in' AND numeric_text.parts[2] IN ('in','inch','inches','"','″','дюйма','дюймов') THEN 1
                ELSE NULL END AS value) AS measured
        ), FALSE)
    )
END
"""
