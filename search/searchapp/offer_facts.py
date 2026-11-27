"""Extract offer-owned evidence from the hardware feed."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from html import unescape

from .normalize import UNKNOWN, text_key
from .offer_attributes import catalog_capabilities


_short_text_key = lru_cache(maxsize=2048)(text_key)


@dataclass(frozen=True, slots=True)
class OfferFacts:
    """Normalized identity, explicit uses, interfaces and outward compatibility targets."""

    identity: str
    purpose: tuple[str, ...]
    interfaces: frozenset[str]
    compatibility: frozenset[str]
    negative_interfaces: frozenset[str] = frozenset()
    capabilities: frozenset[str] = frozenset()
    input_interfaces: frozenset[str] = frozenset()
    output_interfaces: frozenset[str] = frozenset()


_INTERFACE_ALIASES = {
    "mini_hdmi": r"mini[ -]?hdmi|hdmi[ -]mini",
    "micro_hdmi": r"micro[ -]?hdmi|hdmi[ -]micro",
    "hdmi": r"hdmi",
    "mini_displayport": r"mini[ -]?displayport|displayport[ -]mini",
    "displayport": r"display[ -]?port",
    "usb_c": r"(?:usb\s*(?:[234](?:\.\d){0,2}\s*)?(?:[- ]?(?:type|тип)\s*)?[- ]?|type[- ]?)c",
    "usb_a": r"(?:usb\s*(?:[234](?:\.\d){0,2}\s*)?(?:[- ]?(?:type|тип)\s*)?[- ]?|type[- ]?)a",
    "micro_usb": r"micro[ -]?usb",
    "mini_usb": r"mini[ -]?usb",
    "usb_b": r"(?:usb\s*(?:[234](?:\.\d){0,2}\s*)?(?:[- ]?type\s*)?[- ]?|type[- ]?)b",
    "usb": r"usb(?:\s*[234](?:\.\d){0,2})?",
    "rj45": r"rj[ -]?45",
    "ethernet": r"(?:[\d.]+\s*g\s+|gigabit\s+|fast\s+)?ethernet",
    "qsfp28": r"qsfp28",
    "qsfp_plus": r"qsfp\+",
    "qsfp": r"qsfp(?!\+)",
    "sfp28": r"sfp28",
    "sfp_plus": r"sfp\+",
    "sfp": r"sfp(?!\+)",
    "pcie": r"pci[ -]?e|pci[ -]+express",
    "wifi": r"wi[ -]?fi(?:\s*[4-7]e?)?|вай[ -]?фай|(?:ieee\s+)?802\.11(?:a|b|g|n|ac|ax|be)(?=[^\w]|$)",
    "bluetooth": r"bluetooth|блюту[зс]",
    "thunderbolt": r"thunderbolt",
    "m2": r"m\.2",
    "sata": r"(?:sata|сата)(?:[ -]?(?:iii|ii|[123](?:\.0)?))?",
    "nvme": r"nvme",
    "sas": r"sas",
    "vga": r"vga",
    "dvi": r"dvi(?:-[di])?",
    "rs232": r"rs[ -]?232",
    "ps2": r"ps[ /-]?2",
    **{f"iec_{code}": rf"(?:iec(?:\s*60320)?\s*)?[cс]{code[1:]}" for code in ("c13", "c14", "c19", "c20")},
    "lc": r"lc",
    "sc": r"sc",
}
_INTERFACE_NAMES = {name: name.replace("_plus", "+").replace("_", "-") for name in _INTERFACE_ALIASES}
_INTERFACE_NAMES["m2"] = "m.2"
_USB_DEVICE = re.compile(r"^(?:usb[- ](?:концентратор|хаб|hub|разветвитель))\b")
_COUNT_PREFIX = r"(?:(?P<count>\d{1,3})\s*[xх×]\s*)?"
_END_TOKEN = r"(?![\w]|[-.](?=\w))"
_INTERFACE = re.compile(
    r"(?<![\w.-])" + _COUNT_PREFIX
    + "(?:" + "|".join(f"(?P<{name}>{alias})" for name, alias in _INTERFACE_ALIASES.items()) + ")"
    + _END_TOKEN
)
# LC and SC are unambiguous in connector specifications, but also common in model names.
_CONNECTOR_CONTEXT = re.compile(r"(?:разъем|коннектор|connector|оптич|уплинк|uplink|[+/(])")

_ADF = r"(?:автопод(?:атчик|ач)\w*|(?:д)?апд|(?:d|r)?adf|automatic document feeder)"
_DUPLEX = r"(?:дву(?:х)?сторон\w*|двухсторон\w*|duplex|double-sided|two-sided)"
_SCAN = r"(?:скан(?:ировани|ер)\w*|scann\w*)"
_CAPABILITY_RULES = (
    ("adf", re.compile(rf"\b{_ADF}\b")),
    ("duplex_scan", re.compile(
        rf"\b(?:дапд|dadf|radf|{_DUPLEX}\s+(?:{_SCAN}|(?:устройств\w*\s+)?{_ADF})|"
        rf"(?:{_SCAN}|{_ADF})\s+{_DUPLEX})\b"
    )),
)
_AIR = (r"(?:воздушн\w+\s+(?:систем\w+\s+)?(?:охлаждени\w*|кулер\w*)|кулер\w*\s+воздушн\w*|"
        r"башенн\w+\s+(?:процессорн\w+\s+)?кулер\w*|(?:air|tower)\s+(?:cpu\s+)?cool(?:ing|er))")
_LIQUID = (r"(?:(?:жидкостн|водян)\w+\s+(?:систем\w+\s+)?охлаждени\w*|"
           r"(?:систем\w+\s+)?охлаждени\w+\s+(?:жидкостн|водян)\w+|(?:liquid|water)\s+cool(?:ing|er)|сжо)")
_COOLING_RULES = (
    ("air_cooling", re.compile(rf"\b{_AIR}\b")),
    ("liquid_cooling", re.compile(rf"\b{_LIQUID}\b")),
)
_COOLING_PRODUCT = re.compile(rf"\b(?:{_AIR}|{_LIQUID}|кулер\w*|(?:cpu\s+)?cooler|(?:систем|устройств)\w+\s+охлаждения)\b")
_OTHER_COOLING_PRODUCT = re.compile(r"^(?:термопаста|помпа|видеокарта|вентилятор|процессор|processor)\b")
_COOLING_PARTS = re.compile(r"\b(?:(?P<fan>вентилятор\w*|fans?)|(?P<pipe>теплотруб\w+|теплов\w+\s+труб\w+|heat[ -]?pipes?))\b")
_INCLUDED_FAN = re.compile(r"^(?:в комплект входит|важным компонентом является)\s+вентилятор\b")
_COOLING_ID = re.compile(r"\b[a-z][a-z-]{2,}\s+[a-z0-9-]*\d[a-z0-9-]*(?![\w-])")
_COOLING_REFERENCE = re.compile(r"\b(?:в отличие|по сравнению|сравнени\w*|альтернатив\w*|друг\w+\s+модел\w*|"
                                r"сравниваем\w*|подключаем\w*|unlike|compared|alternative)\b")
_CLASSIFICATION = re.compile(r"\b(?:это|представля\w+\s+собой|являет\w+|is\s+(?:an?\s+)?)\s*")

_SECTION = re.compile(r"[;•\r\n]+|[.!?](?=\s+(?!\d)|$|[а-яё])", re.I)
_CONTRAST = re.compile(r"\s+(?:но|однако|but|however)\s+")
_NEGATION = r"(?:без|without|no|нет|отсутству\w*|не\s+(?:поддержива\w*|предусмотр\w*|совместим\w*|установлен\w*)|does\s+not\s+support)"
_NEGATIVE_BEFORE = re.compile(
    rf"\b{_NEGATION}\s*[:=-]?\s*(?:(?:поддержк\w*|порт\w*|разъем\w*|интерфейс\w*|сканирован\w*|"
    r"socket|сокет\w*|с|with)\s+)*$"
)
_NEGATIVE_AFTER = re.compile(
    r"^\s*(?:[:=-]\s*)?(?:нет|отсутству\w*|не\s+(?:поддержива\w*|предусмотр\w*|установлен\w*)|"
    r"not (?:supported|included)|none)\b"
)
_UNCERTAIN_BEFORE = re.compile(
    r"\b(?:опциональн\w*|optional|требу\w*|requires?|внешн\w*|external)\s*$"
)
_UNCERTAIN_AFTER = re.compile(
    r"^\s*\(?\s*(?:опциональн\w*|опция|optional|продается отдельно|sold separately|"
    r"(?:через|с|via)\s+(?:(?:внешн|external)\w*\s+)?(?:адаптер|переходник|модул|adapter|module)\w*)\b"
)
_LIST_LINK = re.compile(r"^[\s,()/+&]*(?:(?:и|или|and|or)\s+)?$")
_ABSENT = frozenset({"0", "нет", "no", "false", "отсутствует", "не установлен", "не предусмотрен", "нет поддержки"})
_PRESENT = frozenset({"есть", "да", "yes", "true", "поддерживается", "встроенный", "стандартно", "standard"})
_UNKNOWN = UNKNOWN | {"нет", "не применимо", "n/a", "none", "unknown", "прочее", "другое"}

_TYPE_FIELDS = frozenset({
    "тип", "тип устройства", "тип товара", "тип продукта", "тип носителя", "тип кабеля",
    "тип кресла", "тип колонок", "тип стабилизатора", "тип сумки", "тип пылесоса",
    "тип кофемашины", "тип посудомоечной машины", "тип микроволновой печи",
    "тип духового шкафа", "тип варочной панели", "product type", "device type",
})
_GENERIC_TYPES = frozenset({"электроника", "оборудование", "hardware", "electronics", "товар"})
_PURPOSE_FIELDS = frozenset({"назначение", "назначение пк", "назначение памяти", "область применения", "purpose", "intended use"})
_INTERFACE_FIELDS = frozenset({
    "интерфейс", "интерфейсы", "интерфейс подключения", "интерфейсы подключения",
    "интерфейс lan", "интерфейсы client", "интерфейсы uplink", "видеоинтерфейс",
    "разъем", "разъемы", "консольный порт", "тип шины",
    "interface", "interfaces", "ports", "connectors", "connector",
})
_DIRECTION_FIELDS = {
    "входной разъем": "input", "входной интерфейс": "input", "input connector": "input", "input interface": "input",
    "выходной разъем": "output", "выходной интерфейс": "output", "output connector": "output", "output interface": "output",
    "вход питания": "input", "входные разъемы": "input", "выходные разъемы": "output",
}
_WIFI_FIELDS = frozenset({"протоколы wi-fi", "wi-fi", "wifi", "поддержка wi-fi", "стандарт wi-fi", "wifi protocols"})
_SOCKET_FIELDS = frozenset({"сокет", "совместимый сокет", "совместимые сокеты", "socket", "compatible socket", "compatible sockets"})
_TARGET_FIELDS = frozenset({
    "модель принтера", "совместимая батарея", "совместимые модели", "совместимая модель",
    "совместимость", "совместимая архитектура/платформа", "совместимая платформа",
    "совместимые платформы", "совместимые устройства", "совместимые принтеры",
    "совместимость с", "compatible models", "compatible devices", "compatible platforms", "compatibility",
})
_COMPOSITION_FIELDS = frozenset({"состав", "состав мфу", "composition"})
_ADF_FIELDS = frozenset({"автоподатчик", "автоподатчик документов", "автоподача", "наличие автоподатчика", "апд", "adf"})
_DUPLEX_FIELDS = frozenset({"двустороннее сканирование", "двухстороннее сканирование", "duplex scanning", "duplex scan"})
_COOLING_FIELDS = frozenset({"тип охлаждения", "вид охлаждения", "система охлаждения", "cooling type", "cooling method"})
_COOLING_VALUES = {"воздушное": "air_cooling", "башенное": "air_cooling", "air": "air_cooling",
                   "жидкостное": "liquid_cooling", "водяное": "liquid_cooling", "liquid": "liquid_cooling", "water": "liquid_cooling"}
_CONNECTOR_FIELD = re.compile(r"^(?:разъемы?|порты?|количество\s+(?:разъемов|портов))\s*(?P<name>.+)$")
_SPEC_LABEL = re.compile(
    r"^(?:интерфейс(?:ы| подключения)?|видеоинтерфейс|(?:входные |выходные )?разъемы?|"
    r"порты|(?:интерфейсы |порты )?(?:client|uplink)|interfaces?|ports?|connectors?)\s*[:=]\s*"
)
_FLAT_SPEC_TAIL = re.compile(
    r"^(?:\s*(?:\d(?:[.][0-9]{1,2})?|x\d{1,2}|gen\s*\d|[a-z]{1,3}/[a-z]{1,3}|"
    r"802\.11[abgncxe/]+|\d{1,5}\s*(?:мбит/с|гбит/с|mbps|gbps)|"
    r"\([\d./]+\s*(?:mb/s|mbps|gbps|гбит/с|мбит/с)\)))*[. ]*$"
)
_FLAT_SPEC_PREFIX = re.compile(r"^(?:(?:lan|wan|high speed|питание|порт|разъем|подключение)\s*)?$")

_SOCKET_FAMILY = r"(?:am\s*-?\s*[2-5]\+?|fm\s*-?\s*[12]\+?|sp\s*-?\s*[356]|s?tr[45]|trx4|swrx8)"
_LGA_NUMBERS = "775 1150 1151 1155 1156 1200 1356 1366 1700 1851 1954 2011-3 2011 2066 2551 3647 4094 4189 4677 4710 6096 7529"
_LGA = "|".join(_LGA_NUMBERS.split())
_SOCKET = re.compile(
    rf"(?<![\w.-])(?:[аa][мm]\s*-?\s*[2-5]\+?|[сs][пp]\s*-?\s*[356]|{_SOCKET_FAMILY}|"
    rf"(?:lga|лга)\s*-?\s*(?:{_LGA})|bga\s*812){_END_TOKEN}"
)
_SOCKET_TRANSLATION = str.maketrans("амсплг", "amsplg", " -")
_SOCKET_LABEL = re.compile(r"\b(?:socket|soc|сокет(?:ы|а)?)\s*(?:[:=-]\s*)?(?=\w)")
_SOCKET_LIST = re.compile(
    rf"(?:{_SOCKET_FAMILY}|(?:lga[ -]*)?(?:{_LGA}))(?:\s*[/,]\s*(?:{_SOCKET_FAMILY}|(?:lga[ -]*)?(?:{_LGA})))*"
)
_NUMERIC_SOCKET = re.compile(rf"(?<![\w.-])(?:{_LGA})(?![\w.-])")
_PLATFORM = re.compile(
    r"(?<![\w.-])(?:windows(?:\s+(?:xp|vista|7|8(?:\.1)?|10|11))?|linux|mac[ -]?os(?:\s+x)?|"
    r"chrome[ -]?os|android|ios|ipados|x86[-_]64|arm64|aarch64)(?![\w.-])"
)
_PHONE_MODELS = (
    r"\b(?:iphone\s+\d{1,2}(?:\s+pro\s+max|\s+(?:pro|max|mini|plus|air))?|"
    r"redmi(?:\s+note)?\s+\d{1,2}[a-z]?(?:\s+pro\+?)?|"
    r"(?:galaxy\s+[as]|poco\s+[fmx]|tecno\s+pova)\s*\d{1,3}(?:\s+(?:ultra|pro|plus|fe))?)(?:\s+[45]g)?\b"
)
_PHONE_MODEL = re.compile(_PHONE_MODELS)
_MODEL_FAMILY = re.compile(
    _PHONE_MODELS + r"|\b(?:ryzen\s+[3579]\s+\d{4,5}[a-z0-9]*|"
    r"(?:workcentre|versalink|imageclass|laserjet|ecotank|ecosys|pixma)\s+\d{3,5}[a-z]?)\b"
)
_SKU_CHARACTERS = r"[a-zа-я0-9._+#-]"
_SKU_PART = r"[a-zа-я0-9]+(?:[._+#-]+[a-zа-я0-9]+)*[+#]?"
_MODEL = re.compile(
    rf"(?<![\w.+#-])(?={_SKU_CHARACTERS}{{3,64}})(?={_SKU_CHARACTERS}*\d)(?={_SKU_CHARACTERS}*[a-zа-я])"
    rf"{_SKU_PART}(?:/\d{{1,6}}[a-z]?)?(?![\w+#]|[-.](?=\w))"
)
_MODEL_NOISE = re.compile(
    r"^(?:[аa][мm]\d+|(?:lga|лга|bga|soc)[ -]?\d+|ddr\d+|gddr\d+|cat\d+[ae]?|"
    r"usb\d.*|wi-?fi\d.*|rj\d+|wpa\d+|rfc\d+|802\..*|ip\d{2}|[asа]\d|(?:iec|sata|pcie|sfp|qsfp)\d.*|"
    r"\d+(?:\.\d+)?(?:[kmg][bh]z?|[kmgt][bб]|[mg]|mm|мм|cm|см|вт|va|kva|ва|w|в|v|ah|mah|ач|мач|pin|u|rpm|шт|стр))$"
)
_TARGET = re.compile("|".join(f"(?P<{name}>{pattern.pattern})" for name, pattern in (
    ("socket", _SOCKET), ("platform", _PLATFORM), ("family", _MODEL_FAMILY), ("model", _MODEL),
)))
_NON_TARGET_PREFIX = re.compile(r"^(?:офис\w*|игр\w*|запис\w*|подключени\w*|заряд\w*|чистк\w*|монтаж\w*|работ\w*|защит\w*|корпуса)\b")
_PURPOSE_TITLE = re.compile(
    r"^(?:запис\w*|видеоконференц\w*|видеонаблюдени\w*|игр\w*|офис\w*|печати|"
    r"защит\w*|подключени\w*|монтаж\w*|охлаждени\w*|хранени\w*|архиваци\w*|"
    r"сервер\w*|сканировани\w*|презентаци\w*|обработк\w*|трансляци\w*|заряд\w*|"
    r"пк|ибп|нас|nas|цод|компьютер\w*|ноутбук\w*|моноблок\w*|планшет\w*)\b"
)
_PURPOSE_CLAIM = re.compile(r"\b(?:предназначен\w*\s+для|разработан\w*\s+для|создан\w*\s+для|designed\s+for|intended\s+for)\s+")
_SUPPORTS = r"(?:поддерживает|поддерживают|supports?)"
_COMPAT_CLAIM = re.compile(rf"\b(?:совместим\w*\s+с|подходит\s+для|{_SUPPORTS}|compatible\s+with|works\s+with)\s+")
_OWNED_CLAIM = re.compile(rf"\b(?:оснащен\w*|имеет|оборудован\w*|{_SUPPORTS}|has|provides|features|is equipped with)\s+")
_SELF = re.compile(r"(?:(?:данное|это|само)\s+)?(?:устройство|изделие|модель|продукт|товар)|(?:the|this)\s+(?:device|product|unit|model)")
_CLAIM_END = re.compile(
    r"\s+(?:но|однако|but|зато|(?:и\s+)?не\s+(?:совместим\w*|поддержива\w*)|"
    r"а\s+также|что|котор\w*|для\s+подключения|(?:and\s+)?does\s+not)\s+"
)
_REFERENCE = re.compile(
    r"\b(?:для|for|совместим\w*|compatible|поддерживаем\w*|подключаем\w*|друг\w+\s+модел\w*|"
    r"в\s+комплект\w*|в\s+качестве\s+опции|отдельно)\b"
)
_TITLE_RELATION = re.compile(
    r"\b(?:для|for)\s+|\b(?:совместим\w*\s+с|compatible\s+with|подходит\s+для|"
    r"в\s+комплекте\s+с|комплектуется|опционально)\s+"
)
_INCLUDED_OPTICAL_MODULE = re.compile(
    r"\b(?:с|with)\s+(?:(?:sfp|qsfp)(?:\+|28)?[ -]+)?(?:трансивер(?:ом|ами)|оптическ\w+\s+модул\w*|transceivers?)\b"
)
_LEADING_UPS = re.compile(r"^(?:для\s+ибп|for\s+ups)\s+")
_INLINE_HOST = re.compile(r"^(?P<host>ибп|ups|cpu|процессора|ноутбука)(?:\s*/\s*|\s+)(?P<tail>.+)$")
_FAMILY_HOST = re.compile(r"\b(?:smart[ -]?ups|back[ -]?ups|ryzen|xeon|intel\s+core|(?:smt|srt|sua)\d+)\b")
_GENERIC_HOST = re.compile(r"^(?:ибп|ups|cpu|процессор\w*|ноутбук\w*|пк|компьютер\w*|сервер\w*)$")
_BATTERY_TYPE = re.compile(r"\bбатаре(?:я|и)\b")
_SELF_BATTERY_SERIES = re.compile(r"^(?:(?:батареи ибп|bat)\s+|(?:dtm?|hrl?|rb[mрp]|gel|gpl?|ups|inf|ca|bpse?|br|bmr|ip|hm)[\s-]*\d)")
_SCREEN_CLAUSE = re.compile(r"\bдля экрана\s+(?=.+\bдля\s)")
_REPEATED_BAG_CLAUSE = re.compile(r"^сумка для ноутбука\s*/\s*(?=сумка\b)")
_LAPTOP_PERIPHERAL_CODE = re.compile(r"^ноутбука\s+(\([\w.#+/-]+\))$")
_TITLE_TARGET_END = re.compile(r"\s+(?:цвет|(?:прозрачн|черн|бел|красн|син)\w*|сер(?:ый|ая|ое|ые)|ресурс|в упаковке|\d+\s*шт)\b")
_TARGET_SUFFIX_CODE = re.compile(r"\s+\([^()]+\)\s*$")
_LEADING_ACCESSORY = re.compile(r"\b(?:картридж\w*|батаре\w*|кулер\w*|адаптер\w*|переходник\w*|"
                               r"чехол\w*|стекло|зарядн\w*|ролик\w*|модуль\w*|трансивер\w*|"
                               r"опци\w*|кронштейн\w*|рукоят\w*|креплени\w*|ремкомплект\w*|"
                               r"направляющ\w*|катридж\w*|battery|charger|adapter|cartridge|cooler|case)\b")
_RELATION_NEGATED = re.compile(r"\b(?:не|not)\s*$")
_USE_NEGATED = re.compile(r"^(?:не|not|без|without)\s")


def _normalized(value):
    if not isinstance(value, str):
        return ""
    if "&" in value:
        value = unescape(value)
    return _short_text_key(value) if len(value) <= 128 else text_key(value)


def _claim_matches(text, pattern):
    """Yield named occurrences with polarity and scope inherited by an adjacent list."""
    for clause in _CONTRAST.split(text):
        previous = None
        group = []
        for match in pattern.finditer(clause):
            before = clause[:match.start()]
            after = clause[match.end():]
            if previous is not None and not _LIST_LINK.fullmatch(clause[previous:match.start()]):
                yield from _claim_group(group)
                group = []
            optional = _UNCERTAIN_BEFORE.search(before) or _UNCERTAIN_AFTER.match(after)
            negative = bool(_NEGATIVE_BEFORE.search(before) or _NEGATIVE_AFTER.match(after))
            group.append((match, None if optional else negative))
            previous = match.end()
        if group:
            yield from _claim_group(group)


def _claim_group(group):
    negative = any(state for _, state in group)
    for match, state in group:
        if state is not None:
            yield match, negative


def _interface_claims(text, *, connector_context=False):
    positive, negative = set(), set()
    for match, excluded in _claim_matches(text, _INTERFACE):
        term = _INTERFACE_NAMES[match.lastgroup]
        if term in {"lc", "sc"} and not (connector_context or _CONNECTOR_CONTEXT.search(text)):
            continue
        if term.startswith("iec-") and not (connector_context or match[match.lastgroup].startswith("iec")):
            continue
        target = negative if excluded or match["count"] in {"0", "00", "000"} else positive
        target.add(term)
    return positive, negative


def interface_terms(text: str | None) -> frozenset[str]:
    """Return canonical positive interface mentions in query text."""
    positive, negative = set(), set()
    for section in _SECTION.split(text or ""):
        present, absent = _interface_claims(_normalized(section), connector_context=True)
        positive.update(present)
        negative.update(absent)
    return frozenset(positive - negative)


def _socket_key(match):
    return match[0].translate(_SOCKET_TRANSLATION).replace("lga20113", "lga2011-3")


def _targets(value, *, sockets_only=False):
    """Recognize target shapes after the caller has established claim ownership."""
    targets = set()
    if not value:
        return targets
    label = _SOCKET_LABEL.search(value)
    if label and not _NEGATIVE_BEFORE.search(value[:label.start()]):
        socket_list = _SOCKET_LIST.match(value, label.end())
        if socket_list and (socket_list.end() == len(value) or value[socket_list.end()] in " ,("):
            declared = socket_list[0]
            targets.update(_socket_key(match) for match in _SOCKET.finditer(declared))
            targets.update(f"lga{match[0]}" for match in _NUMERIC_SOCKET.finditer(declared))
            value = value[:label.start()] + " " + value[socket_list.end():]
    pattern = _SOCKET if sockets_only else _TARGET
    for match, excluded in _claim_matches(value, pattern):
        if excluded:
            continue
        if sockets_only or match.lastgroup == "socket":
            targets.add(_socket_key(match))
        elif match.lastgroup in {"platform", "family"}:
            key = re.sub(r"[\s_-]", "", match[0])
            targets.add({"aarch64": "arm64", "osx": "macos"}.get(key, key))
        elif not (_MODEL_NOISE.fullmatch(match[0]) or _INTERFACE.fullmatch(match[0])):
            targets.add(match[0])
    return targets


def compatibility_terms(text: str | None) -> frozenset[str]:
    """Normalize possible query targets. The caller supplies their query role."""
    return frozenset(_targets(_normalized(text)))


def _title_parts(title, vendor):
    leading = _LEADING_UPS.match(title)
    if leading:
        return title[leading.end():], "", "для ибп"

    title = _REPEATED_BAG_CLAUSE.sub("", _SCREEN_CLAUSE.sub("", title, count=1), count=1)
    if included := _INCLUDED_OPTICAL_MODULE.search(title):
        title = title[:included.start()].rstrip(" ,/(-")
    relation = _TITLE_RELATION.search(title)
    if not relation:
        return title, "", ""
    primary = title[:relation.start()].rstrip(" ,/(-")
    if negative := _RELATION_NEGATED.search(primary):
        return primary[:negative.start()].rstrip(" ,/(-"), "", ""
    target = _CLAIM_END.split(title[relation.end():], maxsplit=1)[0].strip(" ,/")
    if primary and re.search(r"\b(?:мышь|клавиатура|mouse|keyboard)\b", primary):
        if generic_code := _LAPTOP_PERIPHERAL_CODE.fullmatch(target):
            return f"{primary} {generic_code[1]}", "", "для ноутбука"
    purpose = f"для {target}" if _GENERIC_HOST.fullmatch(target) else ""

    # A few feed title templates put the generic host between the product type and its model.
    inline = _INLINE_HOST.match(target)
    if inline and relation[0].strip() in {"для", "for"}:
        host, tail = inline["host"], inline["tail"]
        own_tail = tail.removeprefix(vendor + " ") if vendor else tail
        no_named_host = not _FAMILY_HOST.search(tail) and not _SOCKET.search(tail)
        if (no_named_host or tail.startswith("cpu cooler ")) and (
            (host in {"cpu", "процессора"} and _COOLING_PRODUCT.search(primary))
            or (host in {"ибп", "ups"} and _BATTERY_TYPE.search(primary)
                and own_tail != tail and _SELF_BATTERY_SERIES.match(own_tail))
            or (host == "ноутбука" and vendor and re.match(rf'\d+(?:[.,]\d+)?"\s+{re.escape(vendor)}\b', tail))
        ):
            return f"{primary} {tail}".strip(), "", f"для {host}"
        if host in {"ибп", "ups"} and no_named_host and own_tail != tail and _BATTERY_TYPE.search(primary):
            return primary, "", f"для {host}"

    if not purpose and relation[0].strip() in {"для", "for"} and _PURPOSE_TITLE.match(target):
        if not _targets(target) or _NON_TARGET_PREFIX.match(target):
            purpose = f"для {target}"
    if relation[0].strip() in {"для", "for"} and (
        _NON_TARGET_PREFIX.match(target)
        or not (_LEADING_ACCESSORY.search(primary) or _SOCKET.search(target) or _PLATFORM.search(target)
                or _MODEL_FAMILY.search(target) or _INLINE_HOST.match(target))
    ):
        target = ""
    if relation[0].strip() in {"в комплекте с", "комплектуется", "опционально"}:
        target = ""
    if phones := _PHONE_MODEL.findall(target):
        target = " / ".join(phones)
    else:
        target = _TITLE_TARGET_END.split(target, maxsplit=1)[0]
        leading, trailing = _TARGET_SUFFIX_CODE.subn("", target)
        if trailing and _targets(leading):
            target = leading
    return primary, target, purpose


@lru_cache(maxsize=512)
def _field(name):
    key = _normalized(name)
    if key in _TYPE_FIELDS:
        return "identity", None
    if key in _PURPOSE_FIELDS:
        return "purpose", None
    if key in _INTERFACE_FIELDS:
        return "interface", None
    if direction := _DIRECTION_FIELDS.get(key):
        return direction, None
    if key in _WIFI_FIELDS:
        return "wifi", "wifi"
    if key in _SOCKET_FIELDS:
        return "socket", None
    if key in _TARGET_FIELDS:
        return "target", None
    if key in _COMPOSITION_FIELDS:
        return "composition", None
    if key in _ADF_FIELDS:
        return "capability", "adf"
    if key in _DUPLEX_FIELDS:
        return "capability", "duplex_scan"
    if key in _COOLING_FIELDS:
        return "cooling", None
    if match := _CONNECTOR_FIELD.fullmatch(key):
        if term_match := _INTERFACE.fullmatch(match["name"]):
            return "presence", _INTERFACE_NAMES[term_match.lastgroup]
    return "", None


def _owned_prefix(clause, pattern, identity):
    match = pattern.search(clause)
    if not match:
        return None
    subject = clause[:match.start()].strip(" ,:-")
    if not subject or _SELF.fullmatch(subject) or re.search(rf"(?<!\w){re.escape(subject)}(?!\w)", identity):
        return _CLAIM_END.split(clause[match.end():], maxsplit=1)[0]
    return None


def _flat_interfaces(part):
    positive, negative = set(), set()
    matches = list(_INTERFACE.finditer(part))
    if not matches:
        return positive, negative
    before, after = part[:matches[0].start()], part[matches[-1].end():]
    if ((_FLAT_SPEC_PREFIX.fullmatch(before) or _NEGATIVE_BEFORE.search(before))
            and (_FLAT_SPEC_TAIL.fullmatch(after) or _NEGATIVE_AFTER.match(after))
            and all(_LIST_LINK.fullmatch(part[left.end():right.start()]) for left, right in zip(matches, matches[1:]))):
        return _interface_claims(part)
    return positive, negative


def _named_claims(text, rules, *, flat=False):
    positive, negative = set(), set()
    for capability, rule in rules:
        for match, excluded in _claim_matches(text, rule):
            if flat and text[:match.start()].strip() and not _NEGATIVE_BEFORE.search(text[:match.start()]):
                continue
            (negative if excluded else positive).add(capability)
    return positive, negative


def _cooling_parts_declared(text):
    return {match.lastgroup for match, excluded in _claim_matches(text, _COOLING_PARTS) if not excluded}


def extract_offer_facts(
    title: str | None,
    vendor: str | None,
    attributes: Mapping[str, object] | None,
    description: str | None,
) -> OfferFacts:
    """Extract per-offer evidence from the product title, typed fields and owned claims.

    Directional interface sets only use explicit input and output fields.
    Named capabilities include typed catalog facets and explicit product claims.
    """
    primary, target, stated_use = _title_parts(_normalized(title), _normalized(vendor))
    labels = []
    purposes = [stated_use] if stated_use else []
    positive, negative = _interface_claims(primary)
    if _USB_DEVICE.search(primary):
        positive.add("usb")
    directional = {direction: (set(), set()) for direction in ("input", "output")}
    compatibility = _targets(target)
    capabilities, negative_capabilities = _named_claims(primary, _CAPABILITY_RULES)
    capabilities.update(catalog_capabilities(attributes))
    cooling_values = []
    if _SOCKET_LABEL.search(primary):
        compatibility.update(_targets(primary, sockets_only=True))

    for name, raw_values in (attributes or {}).items():
        field, term = _field(name)
        if not field:
            continue
        values = raw_values if isinstance(raw_values, (list, tuple)) else (raw_values,)
        for raw in values:
            if field in {"presence", "wifi", "capability"} and isinstance(raw, int):
                raw = str(raw)
            value = _normalized(raw)
            if field in {"presence", "wifi", "capability"} and value in _ABSENT:
                (negative_capabilities if field == "capability" else negative).add(term)
                continue
            if not value or value in _UNKNOWN:
                continue
            if field == "identity" and value not in _GENERIC_TYPES:
                label, _, _ = _title_parts(value, "")
                if label and label not in primary:
                    labels.append(label)
            elif field == "purpose" and not _USE_NEGATED.match(value):
                purposes.append(value)
            elif field in {"interface", "wifi"}:
                present, absent = _interface_claims(value, connector_context=True)
                positive.update(present)
                negative.update(absent)
                if field == "wifi" and (value in _PRESENT or re.fullmatch(r"802\.11[abgncxe/]+", value)):
                    positive.add("wifi")
            elif field in directional:
                present, absent = _interface_claims(value, connector_context=True)
                known, excluded = directional[field]
                known.update(present)
                excluded.update(absent)
            elif field == "presence" and (value in _PRESENT or re.fullmatch(r"[1-9]\d*", value)):
                positive.add(term)
            elif field in {"socket", "target"}:
                compatibility.update(_targets(value, sockets_only=field == "socket"))
            elif field in {"composition", "capability"}:
                present, absent = _named_claims(value, _CAPABILITY_RULES)
                capabilities.update(present)
                negative_capabilities.update(absent)
                if field == "capability" and (value in _PRESENT or re.fullmatch(r"[1-9]\d*(?:\s+лист\w*)?", value)):
                    capabilities.add(term)
            elif field == "cooling":
                cooling_values.append(value)

    identity = " ".join(x for x in dict.fromkeys([primary, *labels]) if x)
    cooler = _COOLING_PRODUCT.search(identity) and not _OTHER_COOLING_PRODUCT.match(primary)
    cooling_methods, negative_cooling = set(), set()
    cooler_ids = ()
    cooling_parts = set()
    if cooler:
        cooling_methods, negative_cooling = _named_claims(_COOLING_REFERENCE.split(identity, 1)[0], _COOLING_RULES)
        for value in cooling_values:
            present, absent = _named_claims(value, _COOLING_RULES)
            cooling_methods.update(present)
            negative_cooling.update(absent)
            if method := _COOLING_VALUES.get(value):
                cooling_methods.add(method)
        cooler_ids = tuple(_COOLING_ID.findall(primary))
        cooling_parts = _cooling_parts_declared(primary)

    for section in _SECTION.split(description or ""):
        clause = _normalized(section)
        if not clause:
            continue
        if use := _owned_prefix(clause, _PURPOSE_CLAIM, primary):
            if not _USE_NEGATED.match(use):
                purposes.append(f"для {use.strip(' ,')}")
        if supported := _owned_prefix(clause, _COMPAT_CLAIM, primary):
            compatibility.update(_targets(supported))
        spec = _SPEC_LABEL.match(clause)
        owned = clause[spec.end():] if spec else _owned_prefix(clause, _OWNED_CLAIM, primary)
        if cooler:
            cooling_spec = owned or _owned_prefix(clause, _CLASSIFICATION, primary)
            if not cooling_spec and any(model in clause for model in cooler_ids) and not _COOLING_REFERENCE.search(clause):
                cooling_spec = clause
            if _INCLUDED_FAN.match(clause):
                cooling_parts.add("fan")
            if cooling_spec:
                cooling_spec = _COOLING_REFERENCE.split(cooling_spec, 1)[0]
                cooling_spec = _REFERENCE.split(cooling_spec, 1)[0]
                present, absent = _named_claims(cooling_spec, _COOLING_RULES)
                cooling_methods.update(present)
                negative_cooling.update(absent)
                cooling_parts.update(_cooling_parts_declared(cooling_spec))
        if owned and not _REFERENCE.search(owned):
            present, absent = _interface_claims(owned, connector_context=bool(spec))
            positive.update(present)
            negative.update(absent)
            present, absent = _named_claims(owned, _CAPABILITY_RULES)
            capabilities.update(present)
            negative_capabilities.update(absent)
            continue
        for part in clause.split(","):
            part = part.strip()
            if _REFERENCE.search(part):
                break
            present, absent = _flat_interfaces(part)
            positive.update(present)
            negative.update(absent)
            present, absent = _named_claims(part, _CAPABILITY_RULES, flat=True)
            capabilities.update(present)
            negative_capabilities.update(absent)

    if cooling_parts == {"fan", "pipe"} and "liquid_cooling" not in cooling_methods:
        cooling_methods.add("air_cooling")
    cooling_methods.difference_update(negative_cooling)
    if len(cooling_methods) == 1:
        capabilities.update(cooling_methods)
    inputs, input_negatives = directional["input"]
    outputs, output_negatives = directional["output"]
    inputs.difference_update(input_negatives, negative)
    outputs.difference_update(output_negatives, negative)
    positive.update(inputs, outputs)
    return OfferFacts(
        identity,
        tuple(dict.fromkeys(purpose for purpose in purposes if purpose)),
        frozenset(positive - negative),
        frozenset(compatibility),
        frozenset(negative),
        frozenset(capabilities - negative_capabilities),
        frozenset(inputs),
        frozenset(outputs),
    )
