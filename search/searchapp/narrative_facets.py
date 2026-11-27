"""Hard shopping constraints proved by the fields of one typed catalog offer."""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, replace
from decimal import Decimal
from functools import lru_cache
from operator import eq, ge, gt, le, lt
import re

from .normalize import SPOKEN_NUMBERS, text_key
from .property_graph_units import measurement
from .structured_facets import Condition


def _bounded(pattern):
    return rf"(?<!\w)(?:{pattern})(?!\w)"


@lru_cache(maxsize=1024)
def _label(label):
    return re.sub(r"[^\w]", "", text_key(label))


_PRODUCT_TYPES = (
    ("external_ssd", ("Внешние SSD", "Внешние твердотельные накопители"),
     r"внешн\w+\s+(?:ssd|ссд|твердотельн\w+\s+накопител\w*)|external\s+ssd"),
    ("external_hdd", ("Внешние HDD",),
     r"внешн\w+\s+(?:hdd|жестк\w+\s+диск\w*)|external\s+hdd"),
    ("ssd", ("Внутренние твердотельные накопители (SSD)", "Внутренние SSD (SSD)"),
     r"ssd|ссд|твердотельн\w+\s+накопител\w*"),
    ("hdd", ("Жесткие диски", "HDD"), r"hdd|жестк\w+\s+диск\w*|винчестер\w*"),
    ("nas", ("Сетевые хранилища (NAS)",), r"nas|сетев\w+\s+хранилищ\w*"),
    ("monitor", ("Мониторы",), r"монитор\w*|monitors?"),
    ("notebook", ("Ноутбуки",), r"ноутбук\w*|л[эе]птоп\w*|laptops?"),
    ("ram", ("Оперативная память", "ОЗУ"),
     r"оперативн\w+\s+памят\w*|оперативк\w*|озу|ram|модул\w+\s+памят\w*|"
     r"(?:планк\w*|памят\w*|модул\w*)(?=\s+(?:ddr[ -]?[1-5]|[lrut]dimm))"),
    ("motherboard", ("Материнские платы",),
     r"материнк\w*|(?:материнск|системн)\w+\s+плат\w*|motherboards?"),
    ("switch", ("Коммутаторы", "Сетевые коммутаторы"),
     r"коммутатор\w*|свитч\w*|(?:ethernet\s+)?switch(?:es)?"),
    ("power_strip", ("Сетевые фильтры и стабилизаторы", "Сетевые фильтры", "Сетевые удлинители"),
     r"сетев\w+\s+фильтр\w*|(?:сетев\w+\s+)?удлинител\w*|power\s+strips?|surge\s+protectors?"),
    ("headset", ("Наушники и микрофоны", "Гарнитуры"),
     r"гарнитур\w*|headsets?"),
    ("printer", ("Принтеры и МФУ", "Принтеры"),
     r"мфу|принтер\w*|многофункциональн\w+\s+устройств\w*|mfp|printers?"),
    ("ups", ("ИБП (Источники бесперебойного питания)", "ИБП"),
     r"ибп|упс|ups|бесперебойник\w*|источник\w*\s+бесперебойн\w+\s+питани\w*"),
    ("scale", ("Весы складские",), r"вес(?:ы|ов|ам|ами|ах)|(?:warehouse|bench)\s+scales?"),
    ("phone", ("IP-телефоны",),
     r"(?:ip|ип|sip|voip)[ -]?телефон(?:а|ов|ы|ом|у|ами|ах)?|"
     r"телефон\w*\s+(?:ip|sip|voip)|(?:ip|sip|voip)[ -]phones?"),
    ("terminal", ("Терминалы сбора данных",),
     r"тсд|терминал\w*\s+сбора\s+данных|(?:мобильн\w+\s+)?терминал\w*\s+для\s+сбора\s+данных"),
    ("scanner", ("Сканеры штрихкодов", "Сканеры штрих-кодов"),
     r"сканер\w*\s+штрих[ -]?код\w*|(?:штрих[ -]?код\w*\s+)?сканер\w*|barcode\s+scanners?"),
    ("recorder", ("Видеорегистраторы",), r"видео[ -]?регистратор\w*|nvr|dvr"),
    ("psu", ("Блоки питания",), r"блок\w*\s+питани\w*|бп|psu"),
)
_TYPES = tuple((kind, re.compile(_bounded(pattern))) for kind, _, pattern in _PRODUCT_TYPES)
_CATEGORY_NAMES = {kind: names for kind, names, _ in _PRODUCT_TYPES}
_CATEGORY_TYPES = {_label(name): kind for kind, names, _ in _PRODUCT_TYPES for name in names}
_ATTACHMENT = re.compile(
    r"\b(?:для|под|вместо|кроме|совместим\w*\s+с)\s+"
    r"(?:(?:игров|стар|нов|так|эт|офисн|внутренн|внешн)\w+\s+)*$"
)
_PRICE_CHECKER = re.compile(_bounded(r"прайс[ -]?чекер\w*|price[ -]?checker\w*"))
_PHONE_BASE = re.compile(_bounded(r"базов\w+\s+(?:блок\w*|станци\w*)|base\s+(?:station|unit)"))
_ONLINE_SPEC_BEFORE = re.compile(r"\b(?:ибп|ups|тип\w*|топологи\w*)\s*[:=]?\s*$")
_ONLINE_SPEC_AFTER = re.compile(r"^\s*[- ]?\s*(?:ибп|ups)\b")


_WORDS = {
    **SPOKEN_NUMBERS,
    "одну": 1, "две": 2, "двух": 2, "двумя": 2, "трех": 3, "тремя": 3,
    "четырех": 4, "четырьмя": 4, "пяти": 5, "пятью": 5, "шести": 6, "шестью": 6,
    "семи": 7, "восьми": 8, "восемью": 8, "девяти": 9, "десяти": 10, "пара": 2, "пару": 2,
}
_DIGITS = r"\d{1,9}(?:[.,]\d{1,6})?"
_NUMBER = rf"(?:{_DIGITS}|{'|'.join(sorted(_WORDS, key=len, reverse=True))})"
_QUANTITY_START = r"(?<![\w.-])"
_QUANTITY_END = r"(?!\w|[.,]\d)"
_DASHED_RANGE = re.compile(rf"{_QUANTITY_START}({_DIGITS})\s*-\s*({_DIGITS}){_QUANTITY_END}")

_OPERATORS = {
    "не менее": "ge", "не меньше": "ge", "не ниже": "ge", "как минимум": "ge", "хотя бы": "ge",
    "минимум": "ge", "от": "ge", ">=": "ge", "≥": "ge", "at least": "ge",
    "не более": "le", "не больше": "le", "не выше": "le", "максимум": "le",
    "не тяжелее": "le", "до": "le", "<=": "le", "≤": "le", "at most": "le",
    "больше": "gt", "выше": "gt", "свыше": "gt", ">": "gt",
    "меньше": "lt", "ниже": "lt", "менее": "lt", "легче": "lt", "<": "lt",
    "ровно": "eq", "точно": "eq", "именно": "eq", "строго": "eq", "exactly": "eq", "=": "eq",
}
_AFTER = {"больше": "ge", "выше": "ge", "меньше": "le", "ниже": "le"}
_COMPARE = {"eq": eq, "ge": ge, "gt": gt, "le": le, "lt": lt}
_OPERATOR = "|".join(re.escape(key) + (r"\b" if key[-1].isalpha() else "") for key in _OPERATORS)
_OP = rf"(?:{_OPERATOR})\s*"
_POST_WORD = rf"(?:{'|'.join(_AFTER)})\b(?!\s+{_NUMBER}(?!\w))"
_POST = rf"(?:\s+(?:и|или)\s+{_POST_WORD})"
_OR = rf"(?:\b(?:и\s*/\s*или|and/or)\b|/|\b(?:или|либо|or)\b(?!\s+{_POST_WORD}))"
_OR_LINK = re.compile(rf"[\s,]*{_OR}[\s,]*(?:\b(?:матриц\w*|панел\w*|экран\w*)\s+)?")
_AND_LINK = re.compile(r"[\s,]*(?:и|and)[\s,]*")
_NEGATIVE_FIRST = re.compile(
    r"\b(?:без|кроме|исключая|не(?:\s+(?:нуж\w*|подход\w*|предлага\w*|рассматрива\w*|поддерж\w*))?)"
    r"\s+(?:(?:поддержк\w*|с|со)\s+)?$"
)
_NEGATIVE_LAST = re.compile(
    r"\s+не\s+(?:нуж\w*|подход\w*|предлага\w*|рассматрива\w*|устраива\w*|проход\w*|поддерж\w*)\b"
)
_NEGATIVE_VALUE = re.compile(
    r"\b(?:нет|без|no|without|not\s+supported|не\s+(?:поддерж\w*|реализ\w*)|отсутств\w*)\b"
)
_UNKNOWN_VALUE = re.compile(r"\b(?:нет\s+(?:данных|информаци\w*)|не\s+(?:указан\w*|извест\w*)|unknown)\b")
_OPTIONAL_VALUE = re.compile(r"\b(?:опциональн\w*|optional|продает\w*\s+отдельно|sold\s+separately)\b")
_FEED_SEPARATOR = re.compile(r"[,;|\n]+")
_REQUIRED = re.compile(r"\s+не\s+(?:обойтись|обойдемся|подойдет)\b")


# Each spelling maps to a unit understood by the property graph's measurement
# normalizer. W and VA, capacity and mass have independent proof fields.
_UNITS = {
    "storage": (
        ("тб", r"тб|tb|терабайт\w*"), ("гб", r"гб|gb|гигабайт\w*"), ("мб", r"мб|mb|мегабайт\w*"),
    ),
    "frequency": (
        ("ггц", r"ггц|ghz"), ("мгц", r"мгц|mhz|mt\s*/\s*s|мт\s*/\s*с"), ("гц", r"гц|hz"),
    ),
    "power": (("квт", r"квт|kw|киловатт\w*"), ("вт", r"вт|w|ватт\w*")),
    "apparent_power": (
        ("ква", r"ква|kva|кв[·⋅* -]а"), ("ва", r"ва|va|в[·⋅* -]а|вольт[ -]ампер\w*"),
    ),
    "mass": (("кг", r"кг|kg|килограмм\w*"), ("г", r"г|g|грамм\w*")),
    "inches": (("дюйм", r'дюйм\w*|inch(?:es)?|[″”"]'),),
}
_UNIT_PATTERNS = {dim: "|".join(pattern for _, pattern in units) for dim, units in _UNITS.items()}
_UNIT_LOOKUP = {dim: tuple((name, re.compile(pattern)) for name, pattern in units) for dim, units in _UNITS.items()}
_ANY_UNIT = re.compile(rf"\s*-?\s*(?:{'|'.join(_UNIT_PATTERNS.values())}|₽|руб\w*)(?!\w)")
_UNIT_CONTINUATION = {
    "storage": r"(?!\s*(?:/\s*[sс](?!\w)|в\s+секунд\w*))",
    "power": r"(?!\s*(?:[/*·⋅]\s*)?(?:h|ч(?:ас\w*)?)\b)",
}
_QUERY_UNITS = {key: rf"(?:{pattern})(?!\w){_UNIT_CONTINUATION.get(key, '')}"
                for key, pattern in _UNIT_PATTERNS.items()}


@dataclass(frozen=True, slots=True)
class _Numeric:
    labels: str
    dimension: str
    default_unit: str
    marker: str = ""
    bare: bool = False
    unit_optional: bool = False
    title_fallback: bool = False


_DISKS = ("ssd", "hdd", "external_ssd", "external_hdd")
_SCALE_MAXIMUM = r"(?:макс(?:имальн\w+|\.)?\s*вес\w*|(?:верхн\w+\s+)?предел\w*\s+взвешивани\w*|максимальн\w+\s+нагрузк\w*|нпв)"
_SCALE_MINIMUM = r"(?:мин(?:имальн\w+|\.)?\s*вес\w*|нижн\w+\s+предел\w*\s+взвешивани\w*|нмпв)"
_SIP = r"(?:sip[ -]?(?:аккаунт\w*|лини\w*|учетн\w+\s+запис\w*|учеток)|(?:лини\w*|аккаунт\w*|учетн\w+\s+запис\w*)\s+sip)"
_BAY = (r"(?:(?:дисков\w+\s+)?(?:отсек\w*|корзин\w*)|(?:диск|накопител)(?:а|ов|ей|и|я|ах|ами)?"
        r"|bays?|мест\w*\s+под\s+диск\w*)")
_AC_SOCKET = r"(?:сетев\w+\s+)?(?:розет\w*|гнезд\w*|ac\s+outlets?|outlets?)(?!\s+usb\b)"
_UPS_OUTLET = rf"{_AC_SOCKET}|(?:силов\w+\s+)?выход(?:а|ов|ы|ами|ах)?"
_STRIP_USB = r"usb(?:[ -]+(?:порт\w*|выход\w*|разъем\w*|гнезд\w*))?(?![ -]?(?:type[ -]?)?[abc]\b)"
_USB_OUTLET = rf"{_STRIP_USB}|(?:порт\w*|выход\w*|разъем\w*|гнезд\w*)\s+{_STRIP_USB}"
_NUMERIC = {
    "disk_capacity": _Numeric("емкость диска|емкость накопителя|объем диска|объем накопителя",
                              "storage", "гб", bare=True),
    "bay_count": _Numeric("количество отсеков|кол-во отсеков|количество отсеков для дисков|"
                          "макс. кол-во накопителей|количество накопителей|количество дисков", "", "", _BAY),
    "diagonal": _Numeric("диагональ|диагональ экрана|диагональ дисплея", "inches", "дюйм",
                         r"диагонал\w*", bare=True, unit_optional=True, title_fallback=True),
    "memory_rate": _Numeric("частота памяти|частота оперативной памяти|эффективная частота памяти",
                            "frequency", "мгц", r"частот\w*(?:\s+(?:памят\w*|озу|модул\w*))?",
                            bare=True, unit_optional=True, title_fallback=True),
    "module_capacity": _Numeric("емкость одного модуля|емкость модуля|объем одного модуля|объем модуля",
                                "storage", "гб", bare=True),
    "installed_ram": _Numeric("объем установленной озу|объем оперативной памяти|объем озу",
                              "storage", "гб", r"озу|оперативн\w+\s+памят\w*|ram"),
    "installed_ssd": _Numeric("объем установленного ssd|емкость установленного ssd",
                              "storage", "гб", r"ssd|ссд"),
    "net_weight": _Numeric("вес нетто|масса нетто|вес ноутбука|вес устройства", "mass", "кг",
                           r"(?:вес|масс)\w*(?:\s+нетто)?", bare=True),
    "ups_power": _Numeric("эффективная мощность|активная мощность|нагрузка в ваттах|выходная активная мощность",
                          "power", "вт", bare=True),
    "ups_va": _Numeric("выходная мощность|полная мощность|номинальная полная мощность",
                       "apparent_power", "ва", bare=True),
    "ups_outlet_count": _Numeric("количество выходов|количество розеток|кол-во выходов|число выходных розеток",
                                "", "", _UPS_OUTLET),
    "ups_schuko_count": _Numeric("количество розеток schuko|количество выходов schuko|количество розеток типа f",
                                "", ""),
    "strip_outlet_count": _Numeric("количество розеток|кол-во розеток|число розеток|количество сетевых розеток",
                                  "", "", _AC_SOCKET),
    "strip_usb_count": _Numeric("количество usb-портов|количество usb|число usb-портов|количество usb-разъемов",
                               "", "", _USB_OUTLET),
    "scale_max": _Numeric("макс.вес|максимальный вес|максимальный вес взвешивания|"
                          "максимальная нагрузка|предел взвешивания|наибольший предел взвешивания|нпв",
                          "mass", "кг", _SCALE_MAXIMUM, bare=True),
    "scale_min": _Numeric("мин.вес|минимальный вес|минимальный вес взвешивания|"
                          "нижний предел взвешивания|наименьший предел взвешивания|нмпв",
                          "mass", "г", _SCALE_MINIMUM),
    "sip_count": _Numeric("к-воsip-аккаунтов|количество sip аккаунтов|sip аккаунты|количество sip-линий", "", "", _SIP),
    "channel_count": _Numeric("кол-во каналов|количество каналов|количество видеоканалов", "", "",
                              r"(?:видео[ -]?)?канал\w*"),
    "psu_power": _Numeric("мощность|номинальная мощность|общая мощность", "power", "вт", bare=True),
}


@dataclass(frozen=True, slots=True)
class _Choice:
    labels: str
    pattern: re.Pattern
    values: tuple[str, ...]
    multiple: bool = False
    title_fallback: bool = False


def _choice(labels, values, *, multiple=False, title_fallback=False):
    pattern = "|".join(f"(?P<v{i}>{pattern})" for i, (_, pattern) in enumerate(values))
    return _Choice(labels, re.compile(_bounded(pattern)), tuple(value for value, _ in values),
                   multiple, title_fallback)


_SATA = r"(?:sata|serial\s+ata)"
_SATA_RATE = r"(?:гбит\s*/\s*с|gb\s*/\s*s|gbps)"
_DDR = r"ddr[ -]?"
_SOCKETS = tuple(
    (name, rf"(?:socket\s+|сокет\w*\s+)?{prefix}[ -]?{number}")
    for prefix, canonical, numbers in (
        ("(?:am|ам)", "am", (2, 3, 4, 5)),
        ("lga", "lga", (1150, 1151, 1155, 1200, 1700, 1851, 2011, 2066, 3647, 4189, 4677, 4710, 7529)),
        ("sp", "sp", (3, 5, 6)), ("s?tr", "tr", (4, 5)),
    )
    for number in numbers
    for name in (f"{canonical}{number}",)
)
_POE_STANDARD = (r"(?:poe(?:[ -]plus|\+{1,2})?\s*(?:\(\s*|(?:по|стандарт\w*)\s+)?)?"
                 r"(?:ieee\s*)?802\s*\.\s*3")
_SFP_TYPES = (
    ("qsfp28", r"qsfp28"), ("qsfp_plus", r"qsfp\s*\+"), ("sfp28", r"sfp28"),
    ("sfp_plus", r"sfp\s*\+"), ("sfp", r"sfp(?!\s*\+)"),
)
_SCHUKO_NAME = r"(?:schuko|shuko|шуко)"
_TYPE_F = r"(?:тип(?:а|ом)?|type)[ -]?[fф]"
_SCHUKO_F = rf"(?:cee\s*7\s*/\s*[34](?:\s+{_SCHUKO_NAME})?|{_SCHUKO_NAME}(?!\s+france\b)|{_TYPE_F})"
_ONLY_SCHUKO = re.compile(rf"(?:розетк\w*\s+)?{_SCHUKO_F}(?:\s*(?:,|\()\s*{_TYPE_F}\s*\)?)?")
_USB_VERSION = r"(?:\s*[234](?:\.\d){0,2})?"
_USB_FORMS = (
    ("usb_c", rf"usb{_USB_VERSION}[ -]*(?:type[ -]*)?c|type[ -]?c"),
    ("usb_a", rf"usb{_USB_VERSION}[ -]*(?:type[ -]*)?a|type[ -]?a"),
)
_RJ45 = r"(?<!mini[ -])(?<!мини[ -])rj[ -]?45"
_LAN_RJ45 = (r"(?:(?:(?:\d+(?:\.\d+)?\s*g|fast|gigabit)\s+)?ethernet|gbe|lan|сетев\w+)"
             rf"[\s(]+(?:(?:порт\w*|разъем\w*)\s+)?{_RJ45}\)?")
_HDMI = r"(?<!mini-)(?<!micro-)hdmi(?![ -](?:mini|micro)\b)"
_GIGABIT = (r"gigabit(?:\s+ethernet)?|gbe|1000base[ -]?t|10\s*/\s*100\s*/\s*1000(?:\s*base[ -]?t)?|"
            r"(?:1\s*(?:гбит(?:\s*/\s*с)?|gbps|gbe)|1000\s*мбит(?:\s*/\s*с)?)|"
            r"гигабитн\w*\s+(?:(?:локальн\w+)\s+)?(?:сет\w*|порт\w*|lan|ethernet)")
_HEADSET_WORD = r"гарнитур\w*|headsets?"
_ONE_EAR = (r"(?:1|одн(?:о|им|ого|у)|one|single)[ -]+(?:наушник\w*|ух(?:о|ом|а)|динамик\w*|ear(?:piece)?)|"
            r"одноух\w*|моно[ -]?гарнитур\w*|монауральн\w*|monaural|mono")
_TWO_EARS = r"(?:2|дв(?:а|умя|ух)|dual|two)[ -]+(?:наушник\w*|ух\w*|динамик\w*|ear(?:piece)?s?)|двухух\w*|dual"
_MFP = r"мфу|mfp|многофункциональн\w+\s+устройств\w*"
_FILTER = r"сетев\w+\s+фильтр\w*|surge\s+protectors?"
_EXTENSION = r"(?:сетев\w+\s+)?удлинител\w*|extension\s+(?:cord|lead)s?"
_CHOICES = {
    "disk_interface": _choice(
        "интерфейс|интерфейс подключения|интерфейс накопителя|шина подключения",
        (
            ("sata", rf"{_SATA}(?=\s+{_DIGITS}\s*{_QUERY_UNITS['storage']})"),
            ("sata3", rf"{_SATA}(?:[ -]*(?:iii|3(?:\.0)?)(?!\w|[.,]\d|\s*(?:гбит|gb))|"
                      rf"\s+6(?:[.,]0)?\s*{_SATA_RATE})"),
            ("sata2", rf"{_SATA}(?:[ -]*(?:ii|2(?:\.0)?)(?!\w|[.,]\d)|\s+3(?:[.,]0)?\s*{_SATA_RATE})"),
            ("sata1", rf"{_SATA}(?:[ -]*(?:i|1(?:\.0)?)(?!\w|[.,]\d)|\s+1[.,]5\s*{_SATA_RATE})"),
            ("sata", rf"{_SATA}(?![ -]*\d|[ -]+[ivx]+\b)"),
            ("nvme", r"nvme"), ("pcie", r"pci[ -]?(?:express|e)"), ("sas", r"sas"),
            ("usb", r"usb(?:\s+[23](?:\.[0-9])?)?"),
        ), multiple=True,
    ),
    "panel": _choice("тип матрицы|тип панели|матрица|тип экрана|тип дисплея",
                     (("ips", r"ips"), ("va", r"(?:m|p|a?m)?va"), ("tn", r"tn"),
                      ("oled", r"oled|amoled")), title_fallback=True),
    "monitor_port": _choice(
        "интерфейсы|интерфейс подключения|видеоинтерфейсы|разъемы|порты|входы",
        (*_USB_FORMS, ("lan_rj45", _LAN_RJ45), ("rj45", _RJ45), ("hdmi", _HDMI),
         ("displayport", r"(?<!mini-)display[ -]?port|dp(?!\s*\d)"), ("vga", r"vga"), ("dvi", r"dvi")),
        multiple=True,
    ),
    "memory_type": _choice("тип памяти|тип оперативной памяти|стандарт памяти",
                           tuple((v, rf"{_DDR}{v[3:]}") for v in ("ddr3l", "ddr2", "ddr3", "ddr4", "ddr5")),
                           title_fallback=True),
    "memory_buffer": _choice(
        "буферизация|тип буферизации|тип модуля|форм-фактор|тип памяти",
        (("registered", r"rdimm|registered|регистров\w*"),
         ("unbuffered", r"udimm|unbuffered|нерегистров\w*|небуферизован\w*"),
         ("load_reduced", r"lrdimm|load[ -]reduced")),
    ),
    "memory_ecc": _choice(
        "контроль ошибок|коррекция ошибок|поддержка ecc|ecc|тип модуля|тип памяти",
        (("on_die", r"on[ -]?die[ -]?ecc|встроенн\w+\s+ecc"),
         ("non_ecc", r"non[ -]?ecc|без\s+ecc"),
         ("ecc", r"ecc|коррекци\w+\s+ошиб\w*")),
    ),
    "board_socket": _choice("сокет|процессорный сокет|разъем процессора|socket", _SOCKETS),
    "switch_poe": _choice(
        "предоставление poe|стандарт poe|выход poe|poe out|poe output",
        (("bt", rf"{_POE_STANDARD}bt(?:\s*\))?|poe\s*\+\+(?!\+)|4ppoe|poe[ -]+(?:type|тип)[ -]?[34]"),
         ("at", rf"{_POE_STANDARD}at(?:\s*\))?|poe\s*(?:\+(?!\+)|plus)"),
         ("af", rf"{_POE_STANDARD}af(?:\s*\))?"),
         ("passive", r"(?:passive|пассивн\w+)\s+poe|poe\s+(?:passive|пассивн\w*)"),
         ("poe", r"poe(?!\s*\+)")),
        multiple=True,
    ),
    "switch_uplink": _choice(
        "интерфейсы uplink|интерфейс uplink|порты uplink|uplink ports|uplink|интерфейс аплинка",
        _SFP_TYPES, multiple=True,
    ),
    "strip_kind": _choice("тип стабилизатора|тип устройства|тип",
                          (("filter", _FILTER), ("extension", _EXTENSION)), title_fallback=True),
    "ups_output_type": _choice(
        "выходной разъем|выходные разъемы|розетки|тип выходных розеток|тип розеток|выходные розетки",
        (("hybrid_ef", rf"cee\s*7\s*/\s*7(?:\s+{_SCHUKO_NAME})?(?:\s+france)?|{_SCHUKO_NAME}\s+france"),
         ("schuko_f", _SCHUKO_F), ("iec_c13", r"(?:iec(?:\s*60320)?\s*)?[cс]13"),
         ("iec_c19", r"(?:iec(?:\s*60320)?\s*)?[cс]19")),
        multiple=True,
    ),
    "headset_ear": _choice(
        "тип|тип устройства|тип товара|тип гарнитуры|конфигурация гарнитуры",
        (("single_ear", _ONE_EAR), ("two_ears", _TWO_EARS)), title_fallback=True,
    ),
    "headset_connection": _choice(
        "подключение|тип подключения|способ подключения",
        (("wired", r"проводн\w*|wired"), ("wireless", r"беспроводн\w*|wireless")),
    ),
    "headset_connector": _choice(
        "интерфейс подключения|интерфейсы подключения|тип разъема|разъем|разъем подключения",
        (*_USB_FORMS, ("usb", rf"usb{_USB_VERSION}(?![ -]?(?:type[ -]?)?[ac]\b)"),
         ("jack35", r"(?:mini[ -]?jack\s*)?3[.,]5\s*(?:мм|mm)?|мини[ -]?джек"),
         ("rj9", r"rj[ -]?9"), ("qd", r"qd|quick disconnect"),
         ("bluetooth", r"bluetooth|блютуз")),
        multiple=True,
    ),
    "printer_kind": _choice("тип устройства|тип аппарата|вид устройства",
                            (("mfp", _MFP), ("printer", r"принтер\w*|printers?"),
                             ("plotter", r"плоттер\w*|plotters?")), title_fallback=True),
    "print_color": _choice("печать|цветность печати|режим печати",
                           (("mono", r"черно[- ]?бел\w*|монохромн\w*|ч\s*/?\s*б|monochrome"),
                            ("color", r"цветн\w*|colou?r"))),
    "print_tech": _choice("тип принтера|технология печати|тип печати",
                          (("laser", r"лазерн\w*|laser"), ("inkjet", r"струйн\w*|ink[ -]?jet"),
                           ("led", r"светодиодн\w*|led"))),
    "print_function": _choice("состав мфу|функции мфу|функции устройства|функциональность",
                              (("fax", r"факс\w*|fax"), ("scan", r"сканировани\w*|scanning"),
                               ("copy", r"копировани\w*|copying")), multiple=True),
    "printer_network": _choice(
        "интерфейс подключения|интерфейсы подключения|сетевой интерфейс|интерфейс lan|скорость lan|порты lan",
        (("gigabit", _GIGABIT),), multiple=True,
    ),
    "ups_topology": _choice("тип ибп|топология|топология ибп",
                            (("interactive", r"line[ -]?interactive|(?:линейно[ -]?)?интерактивн\w*"),
                             ("online", r"on[ -]?line|онлайн|(?:с\s+)?двойн\w+\s+преобразовани\w*"),
                             ("offline", r"off[ -]?line|standby|резервн\w*|офлайн"))),
    "tare": _choice("режимы работы|функции взвешивания|функция тарирования|тарирование",
                    (("tare", r"(?:учет\w*|вычет\w*|вычест\w*|вычит\w*|компенсаци\w*|обнулени\w*)"
                              r"\s+(?:(?:вес\w*|масс\w*)\s+)?(?:пуст\w+\s+)?тар\w*|"
                              r"тарировани\w*|тарокомпенсаци\w*|tare"),), multiple=True),
    "provisioning": _choice("форматы настроек|формат настроек|формат конфигурации|форматы конфигурации",
                            (("xml", r"xml"),), multiple=True),
    "scanner_type": _choice("вид сканера|тип сканера",
                            (("stationary", r"стационарн\w*|настольн\w*|stationary|presentation"),
                             ("handheld", r"ручн\w*|handheld"), ("embedded", r"встраиваем\w*"),
                             ("ring", r"сканер[ -]кольцо"))),
    "barcode": _choice("поддерживаемые штрих-коды|поддерживаемые штрихкоды|форматы штрихкодов",
                       (("datamatrix", r"data[ -]?matrix|дата[ -]?матрикс"),
                        ("qr", r"qr(?:[ -]?(?:код\w*|code))?"), ("pdf417", r"pdf[ -]?417")), multiple=True),
    "codec": _choice("формат сжатия|форматы сжатия|видеокодеки|сжатие видео",
                     (("h265", r"[hн][. -]?265(?:\+)?|hevc"), ("h264", r"[hн][. -]?264(?:\+)?|avc"),
                      ("mjpeg", r"mjpeg")), multiple=True),
    "psu_cert": _choice("сертификаты|сертификация|сертификат 80 plus",
                        tuple((grade, rf"80\s*(?:plus\s*|\+\s*){grade}")
                              for grade in ("bronze", "silver", "gold", "platinum", "titanium")), multiple=True),
}

_RAID_LEVEL = r"0|1|5|6|10|50|60|jbod"
_INGRESS_CODE = r"[0-6xх][0-9xх]"
_ANDROID_VERSION = r"\d{1,2}(?:[.]\d{1,2}){0,2}"
_SPECIAL_LABELS = {
    "raid": "поддержка raid|уровни raid|типы raid|raid",
    "ingress": "класс защиты ip|степень защиты ip|класс защиты|степень защиты",
    "android": "операционная система|предустановленная операционная система|ос",
}
_RAID_QUERY = re.compile(_bounded(rf"raid[ -]?(?P<value>{_RAID_LEVEL})"))
_RAID_FEED = re.compile(_bounded(rf"(?:raid[ -]?)?(?P<value>{_RAID_LEVEL})"))
_INGRESS = re.compile(_bounded(rf"(?:(?P<op>{_OP})?ip[ -]?(?P<value>{_INGRESS_CODE}))"))
_ANDROID = re.compile(_bounded(
    rf"(?:(?P<before>{_OP})?android(?:[ -]+(?:версии?\s+)?(?P<after>{_OP})?(?P<value>{_ANDROID_VERSION}))?)"
))
_DDR_RATE = re.compile(
    rf"(?<![\w.-]){_DDR}[2-5]l?[ -]+(?P<value>\d{{3,5}})"
    r"(?:\s*(?:мгц|mhz|mt\s*/\s*s))?(?![\w-]|[.,]\d)"
)
_SCANNER_TITLE = re.compile(_bounded(r"сканер\w*|barcode\s+scanner\w*"))

_TYPE_FACETS = {
    **dict.fromkeys(_DISKS, ("disk_capacity", "disk_interface")),
    "nas": ("bay_count", "raid"),
    "monitor": ("diagonal", "panel", "monitor_port"),
    "notebook": ("diagonal", "panel", "net_weight", "installed_ram", "installed_ssd"),
    "ram": ("memory_rate", "memory_type", "module_capacity", "memory_buffer", "memory_ecc"),
    "motherboard": ("board_socket", "memory_type"),
    "switch": ("switch_poe", "switch_uplink"),
    "power_strip": ("strip_kind", "strip_outlet_count", "strip_usb_count"),
    "headset": ("headset_ear", "headset_connection", "headset_connector"),
    "printer": ("printer_kind", "print_color", "print_tech", "print_function", "printer_network"),
    "ups": ("ups_topology", "ups_power", "ups_va", "ups_outlet_count", "ups_output_type"),
    "scale": ("scale_max", "scale_min", "tare"),
    "phone": ("sip_count", "provisioning"),
    "terminal": ("android", "ingress"),
    "scanner": ("scanner_type", "barcode"),
    "recorder": ("channel_count", "codec"),
    "psu": ("psu_power", "psu_cert"),
}
_MULTI = frozenset((*[key for key, spec in _CHOICES.items() if spec.multiple], "raid"))
_ALL_LABELS = {**{key: spec.labels for key, spec in _NUMERIC.items()},
               **{key: spec.labels for key, spec in _CHOICES.items()}, **_SPECIAL_LABELS}
_FIELDS = {key: frozenset(map(_label, labels.split("|"))) for key, labels in _ALL_LABELS.items()}


def _numeric_patterns(spec):
    units = _QUERY_UNITS.get(spec.dimension)
    unit = rf"(?:\s*-?\s*{units})" if units else ""
    value = rf"{_QUANTITY_START}(?:{_OP})?{_NUMBER}(?:{unit})?{_QUANTITY_END}(?:{_POST})?"
    link = rf"{_OR}|(?=до\s+)|\b(?:и|and)\b(?=\s+{_OP})"
    series = rf"(?P<body>{value}(?:\s*(?:{link})\s*{value})*)"
    forms = []
    if spec.marker:
        marker = _bounded(spec.marker)
        forms.extend((re.compile(rf"{marker}\s*[:=]?\s*(?:на\s+)?{series}"),
                      re.compile(rf"{series}[\s-]+{marker}")))
    if spec.bare:
        forms.append(re.compile(series))
    part_unit = rf"(?:\s*-?\s*(?P<unit>{units}))?" if units else ""
    part = re.compile(rf"{_QUANTITY_START}(?P<op>{_OP})?(?P<value>{_NUMBER}){part_unit}{_QUANTITY_END}"
                      rf"(?:\s+(?:и|или)\s+(?P<post>{_POST_WORD}))?")
    return tuple(forms), part


_NUMERIC_PATTERNS = {key: _numeric_patterns(spec) for key, spec in _NUMERIC.items()}
_FEED_NUMBER = re.compile(rf"(?P<value>{_DIGITS})(?:\s*-?\s*(?P<unit>[^0-9].*))?")


def _measured(number, dimension, unit):
    if not dimension:
        return number if not unit else None
    for canonical_unit, pattern in _UNIT_LOOKUP[dimension]:
        if pattern.fullmatch(unit):
            return measurement(f"{number:f} {canonical_unit}")[1]
    return None


def _number(text):
    return Decimal(_WORDS[text]) if text in _WORDS else Decimal(text.replace(",", "."))


def _items(value):
    return value if isinstance(value, (list, tuple)) else (value,)


def _observed_number(value, unit, spec):
    match = _FEED_NUMBER.fullmatch(text_key(str(value)))
    if not match:
        return None
    amount = _number(match["value"])
    inline_unit = match["unit"]
    metadata = text_key(unit) if isinstance(unit, str) else ""
    observed = _measured(amount, spec.dimension, inline_unit or metadata or spec.default_unit)
    if inline_unit and metadata and observed != _measured(amount, spec.dimension, metadata):
        return None
    return observed


@dataclass(frozen=True, slots=True)
class _Hit:
    condition: Condition
    start: int
    end: int
    anchor: int
    priority: int = 0


def _operator(before, post=None):
    return _OPERATORS.get((before or "").strip(), _AFTER.get(post, "eq"))


def _polarity(text, start, end, operator):
    if operator == "eq":
        before, after = text[:start], text[end:]
        if (_NEGATIVE_FIRST.search(before) and not _REQUIRED.match(after)) or _NEGATIVE_LAST.match(after):
            return "ne"
    return operator


def _numeric_hits(text, key, *, bare_monitor=False):
    spec = _NUMERIC[key]
    forms, atom = _NUMERIC_PATTERNS[key]
    for i, form in enumerate(forms):
        qualified = bool(spec.marker and i < 2)
        for match in form.finditer(text):
            parts = list(atom.finditer(text, *match.span("body")))
            units = [p.groupdict().get("unit") for p in parts]
            shared_unit = next((u for u in reversed(units) if u), "")
            if spec.dimension and not shared_unit and not (qualified and spec.unit_optional):
                if not (bare_monitor and _bare_monitor_diagonal(text, parts)):
                    continue
            for j, (part, unit) in enumerate(zip(parts, units, strict=True)):
                if not unit and _ANY_UNIT.match(text, part.end("value")):
                    if not (bare_monitor and _VA_PANEL_AFTER.match(text, part.end("value"))):
                        continue
                amount = _measured(_number(part["value"]), spec.dimension, unit or shared_unit or spec.default_unit)
                if amount is None:
                    continue
                start = match.start() if j == 0 else part.start()
                end = match.end() if j == len(parts) - 1 else part.end()
                op = _operator(part["op"], part["post"])
                if j == 0 and len(parts) > 1 and (parts[1]["op"] or "").strip() == "до":
                    if not (part["op"] or part["post"] or _OR_LINK.fullmatch(text[part.end():parts[1].start()])):
                        op = "ge"
                yield _Hit(Condition(key, _polarity(text, start, end, op), amount),
                           start, end, part.start("value"), int(qualified))


def _ddr_rate_hits(text):
    for match in _DDR_RATE.finditer(text):
        anchor = match.start("value")
        op = _polarity(text, *match.span(), "eq")
        amount = _measured(Decimal(match["value"]), "frequency", "мгц")
        yield _Hit(Condition("memory_rate", op, amount), *match.span(), anchor)


def _rewrite_query(source, facets):
    text, positions = source, None
    if _NUMERIC.keys() & facets:
        text, positions = _rewrite(text, positions, _DASHED_RANGE, lambda match: match.expand(r"от \1 до \2"))
    for prefix, series, branch in _SHORT_CHOICES:
        text, positions = _rewrite(text, positions, series, lambda match: _expand_choice(match, branch, prefix))
    return text, positions


def _rewrite(text, positions, pattern, replacement):
    """Map each rewritten range or shared-prefix expression to its source span."""
    pieces, mapped = [], []
    cursor = 0
    for match in pattern.finditer(text):
        if positions is None:
            positions = [(i, i + 1) for i in range(len(text))]
        start, end = match.span()
        expanded = replacement(match)
        pieces.extend((text[cursor:start], expanded))
        mapped.extend(positions[cursor:start])
        mapped.extend([(positions[start][0], positions[end - 1][1])] * len(expanded))
        cursor = end
    if not pieces:
        return text, positions
    pieces.append(text[cursor:])
    mapped.extend(positions[cursor:])
    return "".join(pieces), mapped


def _expand_choice(match, branch, prefix):
    first = match[0][:match.start("rest") - match.start()]
    return first + branch.sub(rf"\g<1>{prefix} \g<2>", match["rest"])


def _short_choice_pattern(prefix, code):
    branch = rf"(\s*{_OR}\s*)({code})(?!\w|[.,]\d|\s*%|\s*(?:{_UNIT_PATTERNS['storage']})\b)"
    series = re.compile(_bounded(rf"{prefix}[ -]?(?:{code})(?P<rest>(?:{branch})+)"))
    return prefix, series, re.compile(branch)


_SHORT_CHOICES = tuple(
    _short_choice_pattern(prefix, code) for prefix, code in (
        ("ip", _INGRESS_CODE), ("raid", _RAID_LEVEL), ("android", _ANDROID_VERSION),
        ("ddr", r"[2-5]l?"), ("sata", r"iii|ii|i|[1-3]"),
    )
)


_PANEL_LINK = re.compile(r"[\s,]*(?:(?:c|с|матриц\w*|панел\w*)\s+)*")
_VA_PANEL_AFTER = re.compile(r"\s+va\b")
_MONITOR_PORT_WITH = re.compile(r"\b(?:с|со|через)\s+(?:(?:порт\w*|разъем\w*|интерфейс\w*)\s+)?$")
_COUNTED_PORT = re.compile(rf"{_QUANTITY_START}{_NUMBER}\s+(?:(?:порт\w*|разъем\w*|вход\w*)\s+)?$")
_PORT_VERSION = re.compile(r"\s+(?:от\s+)?[1-4]\.\d\b")
_SFP_REFERENCE = re.compile(
    r"\b(?:совместим\w*\s+(?:со?|with)|подход\w*\s+к|для|под)\s+"
    r"(?:(?:оптическ\w*|сменн\w*|модул\w*|трансивер\w*|адаптер\w*)\s+)*$"
)
_UPLINK_ATTACHMENT = re.compile(r"\b(?:uplink|[ау]плинк\w*|слот\w*|порт\w*)\s+(?:для|под)\s+$")
_INPUT_CONNECTOR = re.compile(r"\b(?:вход\w*|input)\s*(?:(?:питани\w*|разъем\w*|connector)\s+)?[:=]?\s*$")
_INPUT_AFTER = re.compile(r"\s+на\s+вход\w*\b")
_GENERIC_USB = re.compile(_bounded(_USB_OUTLET))
_OUTLET_LINK = re.compile(r"[\s-]*(?:(?:типа?|формат\w*)\s+)?")
_ROLE_FACETS = frozenset({"strip_kind", "printer_kind"})
_HEADSET_ROLE = re.compile(_bounded(_HEADSET_WORD))
_HEADSET_ROLE_FIELDS = frozenset({"тип", "типустройства", "типтовара"})
_SOCKET_WARNING = re.compile(r"сокет\w*\s+(?:указан\w*\s+)?(?:неверн\w*|некоррект\w*)")
_BOARD_MEMORY = {
    "am4": "ddr4", "am5": "ddr5", "lga1851": "ddr5", "lga2066": "ddr4",
    "lga4677": "ddr5", "lga4710": "ddr5", "sp5": "ddr5",
}


def _bare_monitor_diagonal(text, parts):
    if not all(part["value"][0].isdecimal() and 15 <= _number(part["value"]) <= 65 for part in parts):
        return False
    pattern = _CHOICES["panel"].pattern
    start, end = parts[0].start(), parts[-1].end()
    if (panel := pattern.search(text, end)) and _PANEL_LINK.fullmatch(text, end, panel.start()):
        return True
    return any(_PANEL_LINK.fullmatch(text, panel.end(), start) for panel in pattern.finditer(text, 0, start))


def _monitor_port_matches(text, spec):
    matches = tuple(spec.pattern.finditer(text))
    for i, match in enumerate(matches):
        if _COUNTED_PORT.search(text, 0, match.start()) or _PORT_VERSION.match(text, match.end()):
            continue
        has_alternative = (i > 0 and _OR_LINK.fullmatch(text, matches[i - 1].end(), match.start())
                           or i + 1 < len(matches) and _OR_LINK.fullmatch(text, match.end(), matches[i + 1].start()))
        # Preserve the usual explicit port demand for the existing offer checker.
        value = spec.values[int(match.lastgroup[1:])]
        if (value != "lan_rj45" and match[0] != "dp" and not has_alternative
                and _MONITOR_PORT_WITH.search(text, 0, match.start())):
            continue
        yield match


def _choice_hits(text, key):
    if key in _CHOICES:
        spec = _CHOICES[key]
        matches = _monitor_port_matches(text, spec) if key == "monitor_port" else spec.pattern.finditer(text)
        values = ((m, spec.values[int(m.lastgroup[1:])], "eq") for m in matches)
    elif key == "raid":
        values = ((m, m["value"], "eq") for m in _RAID_QUERY.finditer(text))
    elif key == "ingress":
        values = ((m, "ip" + m["value"].replace("х", "x"), _operator(m["op"]))
                  for m in _INGRESS.finditer(text))
    else:
        values = ((m, m["value"] or "android", _operator(m["before"] or m["after"]))
                  for m in _ANDROID.finditer(text))
    for match, value, op in values:
        if key == "ups_topology" and match[0] in {"online", "онлайн"}:
            if not (_ONLINE_SPEC_BEFORE.search(text[:match.start()]) or _ONLINE_SPEC_AFTER.match(text[match.end():])):
                continue
        if key == "switch_uplink" and _SFP_REFERENCE.search(text, 0, match.start()):
            if not _UPLINK_ATTACHMENT.search(text, 0, match.start()):
                continue
        if key == "ups_output_type" and (
            _INPUT_CONNECTOR.search(text, 0, match.start()) or _INPUT_AFTER.match(text, match.end())
        ):
            continue
        if key == "printer_kind" and value != "mfp" and _polarity(text, *match.span(), op) == "eq":
            continue
        yield _Hit(Condition(key, _polarity(text, *match.span(), op), value),
                   *match.span(), match.start())


def _product_type(text, category_name):
    known = _CATEGORY_TYPES.get(_label(category_name)) if category_name else None
    if category_name and not known:
        return None
    hits = sorted((m.start(), -m.end(), kind) for kind, pattern in _TYPES for m in pattern.finditer(text)
                  if not (_ATTACHMENT.search(text[:m.start()]) or _NEGATIVE_FIRST.search(text[:m.start()])))
    if not hits:
        return known
    _, first_end, typed = hits[0]
    for start, _, other in hits[1:]:
        if other != typed and start >= -first_end:
            gap = text[-first_end:start]
            if _OR_LINK.fullmatch(gap) or _AND_LINK.fullmatch(gap):
                return None
    return typed if not known or typed == known else None


def _clauses(text, hits):
    """Within a dimension alternatives share one clause. Adjacent clauses are required."""
    clauses = []
    consumed = []
    blocked = False
    previous = None
    for hit in hits:
        consumed.append(_consumed_hit(text, hit))
        condition = hit.condition
        gap = text[previous.end:hit.start] if previous else ""
        if previous and _OR_LINK.fullmatch(gap):
            consumed.append((previous.end, hit.start))
            if condition.key != previous.condition.key:
                # An explicitly unit-marked VA/W rating is a pair of specifications.
                blocked |= not (gap.strip() == "/" and {condition.key, previous.condition.key}
                                 == {"ups_power", "ups_va"})
            elif previous.condition.op != "ne":
                clauses[-1].append(condition)
                previous = hit
                continue
            else:
                condition = Condition(condition.key, "ne", condition.value)
        elif previous and previous.condition.op == "ne" and condition.key == previous.condition.key:
            if _AND_LINK.fullmatch(gap) and condition.op == "eq":
                condition = Condition(condition.key, "ne", condition.value)
        clauses.append([condition])
        previous = _Hit(condition, hit.start, hit.end, hit.anchor, hit.priority)
    return tuple(dict.fromkeys(tuple(dict.fromkeys(clause)) for clause in clauses)), blocked, consumed


def _consumed_hit(text, hit):
    start, end = hit.start, hit.end
    prefix = _NEGATIVE_FIRST.search(text, 0, start)
    if hit.condition.op == "ne":
        if prefix:
            start = prefix.start()
        if suffix := _NEGATIVE_LAST.match(text, end):
            end = suffix.end()
    elif prefix and (suffix := _REQUIRED.match(text, end)):
        start, end = prefix.start(), suffix.end()
    return start, end


def _remaining_query(source, positions, consumed):
    remaining = list(source)
    for start, end in consumed:
        if start == end:
            continue
        if positions is not None:
            start, end = positions[start][0], positions[end - 1][1]
        remaining[start:end] = " " * (end - start)
    return "".join(remaining)


def _add_usb_presence(text, hits):
    counts = [hit for hit in hits.values() if hit.condition.key == "strip_usb_count"]
    for match in _GENERIC_USB.finditer(text):
        start, end = match.span()
        if any(hit.start <= start < hit.end for hit in counts):
            continue
        excluded = _polarity(text, start, end, "eq") == "ne"
        condition = Condition("strip_usb_count", "eq" if excluded else "ge", Decimal(0 if excluded else 1))
        if excluded:
            start, end = _consumed_hit(text, _Hit(Condition("strip_usb_count", "ne", 0), start, end, start))
        hits.setdefault(match.start(), _Hit(condition, start, end, match.start()))


def _couple_schuko_count(text, hits):
    schuko = [hit for hit in hits.values() if hit.condition == Condition("ups_output_type", "eq", "schuko_f")]
    if not schuko:
        return
    outlets = sorted((hit for hit in hits.values() if hit.condition.key == "ups_outlet_count"),
                     key=lambda hit: hit.start)
    group = []
    for hit in outlets:
        if not group or not _OR_LINK.fullmatch(text, group[-1].end, hit.start):
            group = []
        group.append(hit)
        if any(_OUTLET_LINK.fullmatch(text, hit.end, connector.start)
               or _OUTLET_LINK.fullmatch(text, connector.end, hit.start) for connector in schuko):
            for member in group:
                hits[member.anchor] = replace(member, condition=replace(member.condition, key="ups_schuko_count"))


def _feed_choices(text, key):
    if key in _CHOICES:
        spec = _CHOICES[key]
        return (spec.values[int(m.lastgroup[1:])] for m in spec.pattern.finditer(text))
    if key == "raid":
        return (m["value"] for m in _RAID_FEED.finditer(text))
    if key == "ingress":
        return ("ip" + m["value"].replace("х", "x") for m in _INGRESS.finditer(text))
    if key == "android":
        return (m["value"] or "android" for m in _ANDROID.finditer(text))
    return ()


def _feed_values(fields, units, key):
    positive, negative = set(), set()
    if spec := _NUMERIC.get(key):
        for label, entries in fields:
            field_units = _items(units.get(label))
            for i, entry in enumerate(_items(entries)):
                unit = field_units[i] if i < len(field_units) else None
                if (value := _observed_number(entry, unit, spec)) is not None:
                    positive.add(value)
    else:
        for _, entries in fields:
            for entry in _items(entries):
                for part in _FEED_SEPARATOR.split(text_key(str(entry))):
                    text = part.strip()
                    if _UNKNOWN_VALUE.search(text) or _OPTIONAL_VALUE.search(text):
                        continue
                    if negation := _NEGATIVE_VALUE.search(text):
                        if negation.start() == 0 or negation.end() == len(text):
                            negative.update(_feed_choices(text, key))
                    else:
                        positive.update(_feed_choices(text, key))
    return positive, negative


def _fields(by_label, key):
    return [field for label in _FIELDS[key] for field in by_label.get(label, ())]


def _offer_values(by_label, units, title, key):
    fields = _fields(by_label, key)
    if key == "ups_schuko_count" and not fields:
        connectors = [value for _, entries in _fields(by_label, "ups_output_type") for value in _items(entries)]
        if connectors and all(_ONLY_SCHUKO.fullmatch(text_key(str(connector))) for connector in connectors):
            return _feed_values(_fields(by_label, "ups_outlet_count"), units, "ups_outlet_count")
    if key == "ups_output_type":
        positive, negative = _feed_values(fields, units, key)
        counts, _ = _feed_values(_fields(by_label, "ups_schuko_count"), units, "ups_schuko_count")
        if any(count > 0 for count in counts):
            positive.add("schuko_f")
        return positive, negative
    if not fields and title:
        return _title_values(title, key), set()
    return _feed_values(fields, units, key)


def _title_values(title, key):
    if (spec := _NUMERIC.get(key)) and spec.title_fallback:
        text = text_key(title)
        hits = list(_numeric_hits(text, key))
        if key == "memory_rate":
            hits.extend(_ddr_rate_hits(text))
        return {hit.condition.value for hit in hits if hit.condition.op == "eq"}
    if (choice := _CHOICES.get(key)) and choice.title_fallback:
        text = text_key(title)
        for match in reversed(list(choice.pattern.finditer(text))):
            if (match.start() and text[match.start() - 1] == "-") or (
                text[match.end():].startswith("-") and not _DDR_RATE.match(text, match.start())
            ):
                text = text[:match.start()] + (" " * len(match[0])) + text[match.end():]
        positive, negative = _feed_values((("", text),), {}, key)
        return positive - negative
    return set()


def _compare(key, op, actual, expected):
    if key == "disk_interface" and expected == "sata" and op == "eq":
        return actual in {"sata", "sata1", "sata2", "sata3"}
    if key == "switch_poe" and expected == "poe" and op == "eq":
        return actual in {"poe", "af", "at", "bt"}
    if key == "headset_connector" and expected == "usb" and op == "eq":
        return actual in {"usb", "usb_a", "usb_c"}
    if key == "monitor_port" and expected == "rj45" and op == "eq":
        return actual in {"rj45", "lan_rj45"}
    if key == "android":
        if expected == "android":
            return op == "eq"
        if actual == "android":
            return False
        versions = [tuple(int(part) for part in v.split(".")) for v in (actual, expected)]
        return _COMPARE[op](*(v + (0,) * (3 - len(v)) for v in versions))
    if key == "ingress" and op != "eq":
        expected_digits = [(a, e) for a, e in zip(actual[2:], expected[2:], strict=True) if e != "x"]
        if not expected_digits or any(a == "x" for a, _ in expected_digits):
            return False
        inclusive = {"gt": "ge", "lt": "le"}.get(op, op)
        return (all(_COMPARE[inclusive](a, e) for a, e in expected_digits)
                and (op == inclusive or any(_COMPARE[op](a, e) for a, e in expected_digits)))
    return _COMPARE[op](actual, expected)


def _proven(rule, positive, negative, *, multiple):
    def equal(actual):
        return _compare(rule.key, "eq", actual, rule.value)

    confirmed = positive
    if negative:
        confirmed = {actual for actual in positive
                     if not any(_compare(rule.key, "eq", actual, excluded) for excluded in negative)}
    if rule.op == "ne":
        return not any(equal(value) for value in positive) and (
            any(equal(value) for value in negative) or (bool(confirmed) and not multiple)
        )
    return any(_compare(rule.key, rule.op, value, rule.value) for value in confirmed)


_DISPLAY_FIELDS = {
    "disk_capacity": "Ёмкость диска", "disk_interface": "Интерфейс диска",
    "bay_count": "Количество отсеков", "raid": "Поддержка RAID",
    "diagonal": "Диагональ экрана", "panel": "Тип матрицы", "net_weight": "Вес нетто",
    "memory_rate": "Частота памяти", "memory_type": "Тип памяти",
    "module_capacity": "Ёмкость одного модуля", "installed_ram": "Объём установленной ОЗУ",
    "installed_ssd": "Объём установленного SSD", "ups_topology": "Тип ИБП",
    "ups_power": "Активная мощность", "ups_va": "Полная мощность",
    "scale_max": "Максимальный вес взвешивания", "scale_min": "Минимальный вес взвешивания",
    "tare": "Режим взвешивания", "sip_count": "Количество SIP-аккаунтов",
    "provisioning": "Формат настроек", "android": "Операционная система", "ingress": "Класс защиты IP",
    "scanner_type": "Вид сканера", "barcode": "Штрих-коды", "channel_count": "Количество каналов",
    "codec": "Формат сжатия", "psu_power": "Мощность", "psu_cert": "Сертификат",
    "monitor_port": "Интерфейс монитора", "board_socket": "Сокет", "switch_poe": "Стандарт PoE",
    "switch_uplink": "Интерфейс uplink", "strip_kind": "Тип устройства",
    "strip_outlet_count": "Количество сетевых розеток", "strip_usb_count": "Количество USB-портов",
    "ups_outlet_count": "Количество выходов", "ups_output_type": "Тип выходной розетки",
    "ups_schuko_count": "Количество розеток Schuko", "memory_buffer": "Буферизация", "memory_ecc": "Контроль ошибок",
    "headset_ear": "Количество наушников", "headset_connection": "Подключение",
    "headset_connector": "Разъём гарнитуры", "printer_kind": "Тип устройства", "print_color": "Цветность печати",
    "print_tech": "Технология печати", "print_function": "Функция МФУ", "printer_network": "Сетевой интерфейс",
}
_DISPLAY_VALUES = {
    "sata1": "SATA I", "sata2": "SATA II", "sata3": "SATA III", "nvme": "NVMe", "pcie": "PCI Express",
    "interactive": "Линейно-интерактивный", "online": "С двойным преобразованием", "offline": "Резервный",
    "tare": "Учёт веса тары", "stationary": "Стационарный", "handheld": "Ручной",
    "embedded": "Встраиваемый", "ring": "Сканер-кольцо", "datamatrix": "DataMatrix", "pdf417": "PDF417",
    "h264": "H.264", "h265": "H.265",
    "usb_c": "USB-C", "usb_a": "USB-A", "displayport": "DisplayPort", "rj45": "RJ-45", "lan_rj45": "Ethernet RJ-45",
    "sfp_plus": "SFP+", "qsfp_plus": "QSFP+", "poe": "PoE", "af": "IEEE 802.3af", "at": "IEEE 802.3at",
    "bt": "IEEE 802.3bt", "passive": "Passive PoE", "filter": "Сетевой фильтр", "extension": "Удлинитель",
    "schuko_f": "Schuko (тип F)", "hybrid_ef": "CEE 7/7", "iec_c13": "IEC C13", "iec_c19": "IEC C19",
    "registered": "Registered (RDIMM)", "unbuffered": "Unbuffered", "load_reduced": "LRDIMM",
    "on_die": "On-Die ECC", "non_ecc": "Non-ECC", "single_ear": "1", "two_ears": "2",
    "wired": "Проводное", "wireless": "Беспроводное", "jack35": "Mini-jack 3,5 мм", "rj9": "RJ-9",
    "mfp": "МФУ", "printer": "Принтер", "plotter": "Плоттер", "mono": "Чёрно-белая", "color": "Цветная",
    "laser": "Лазерная", "inkjet": "Струйная", "led": "Светодиодная", "fax": "Факс",
    "scan": "Сканирование", "copy": "Копирование", "gigabit": "Gigabit Ethernet",
}
_DISPLAY_OPERATORS = {"eq": "=", "ge": "≥", "gt": ">", "le": "≤", "lt": "<", "ne": "≠"}
_DISPLAY_UNITS = {"гб": "ГБ", "мгц": "МГц", "вт": "Вт", "ва": "В·А", "дюйм": "″", "кг": "кг", "г": "г"}
_DISPLAY_FACTORS = {key: _measured(Decimal(1), spec.dimension, spec.default_unit) for key, spec in _NUMERIC.items()}


def _display_value(rule):
    key, value = rule.key, rule.value
    if isinstance(value, Decimal):
        amount = format((value / _DISPLAY_FACTORS[key]).normalize(), "f").replace(".", ",")
        unit = _DISPLAY_UNITS.get(_NUMERIC[key].default_unit)
        return f"{amount} {unit}" if unit else amount
    if key == "android":
        return "Android" if value == "android" else f"Android {value}"
    if key == "psu_cert":
        return f"80 PLUS {value.title()}"
    return _DISPLAY_VALUES.get(value, value.upper())


def _display_clause(clause):
    same_operator = all(rule.op == clause[0].op for rule in clause)
    values = " или ".join(_display_value(rule) if same_operator else
                           f"{_DISPLAY_OPERATORS[rule.op]} {_display_value(rule)}" for rule in clause)
    name = _DISPLAY_FIELDS[clause[0].key]
    return f"{name} {_DISPLAY_OPERATORS[clause[0].op]} {values}" if same_operator else f"{name} {values}"


@dataclass(frozen=True, slots=True)
class NarrativeConstraints:
    """Typed clauses and the normalized query with their source spans masked."""

    product_type: str
    conditions: tuple[tuple[Condition, ...], ...]
    blocked: bool = False
    remaining_query: str = ""

    @property
    def category_names(self) -> tuple[str, ...]:
        """Catalog category names that may contain offers eligible for this plan."""
        return _CATEGORY_NAMES[self.product_type]

    @property
    def labels(self) -> tuple[str, ...]:
        """Human-readable clauses in query order, using the catalog's units."""
        return tuple(_display_clause(clause) for clause in self.conditions)

    @property
    def label(self) -> str:
        return ", ".join(self.labels)

    def matches(
        self,
        attributes: Mapping | None,
        *,
        category_name: str,
        attribute_units: Mapping | None = None,
        title: str | None = None,
    ) -> bool:
        """Check typed specifications on a single offer within the caller's inventory scope."""
        if self.blocked or _CATEGORY_TYPES.get(_label(category_name)) != self.product_type:
            return False
        attrs = attributes or {}
        by_label = defaultdict(list)
        for label, values in attrs.items():
            by_label[_label(label)].append((label, values))
        if self.product_type == "scanner":
            role_title = text_key(title)
            if not _SCANNER_TITLE.search(role_title) or _PRICE_CHECKER.search(role_title):
                return False
        if self.product_type == "phone" and (
            _PHONE_BASE.search(text_key(title))
            or any(_PHONE_BASE.search(text_key(str(value)))
                   for _, values in by_label.get("типустройства", ()) for value in _items(values))
        ):
            return False
        if self.product_type == "headset":
            kinds = [text_key(str(value)) for label in _HEADSET_ROLE_FIELDS
                     for _, values in by_label.get(label, ()) for value in _items(values)]
            if not any(_HEADSET_ROLE.search(kind) for kind in kinds or [text_key(title)]):
                return False

        units = attribute_units or {}
        evidence = {}
        for clause in self.conditions:
            key = clause[0].key
            if key not in evidence:
                positive, negative = _offer_values(by_label, units, title, key)
                if key not in _MULTI and len(positive) > 1:
                    return False
                evidence[key] = (positive, negative)
            if not any(_proven(rule, *evidence[key], multiple=key in _MULTI) for rule in clause):
                return False
        if self.product_type == "ups" and evidence.keys() & {"ups_power", "ups_va"}:
            active, _ = evidence.get("ups_power") or _offer_values(by_label, units, "", "ups_power")
            apparent, _ = evidence.get("ups_va") or _offer_values(by_label, units, "", "ups_va")
            if active and apparent and max(active) > max(apparent):
                return False
        if self.product_type == "motherboard" and "board_socket" in evidence:
            warnings = [value for label in ("warning", "предупреждение") for _, values in by_label.get(label, ())
                        for value in _items(values)]
            if any(_SOCKET_WARNING.search(text_key(str(value))) for value in warnings):
                return False
            sockets, _ = evidence["board_socket"]
            memory, _ = evidence.get("memory_type") or _offer_values(by_label, units, title, "memory_type")
            if any(socket in _BOARD_MEMORY and memory - {_BOARD_MEMORY[socket]} for socket in sockets):
                return False
        return True


def parse_narrative_constraints(query: str, *, category_name: str | None = None) -> NarrativeConstraints | None:
    """Bind narrative qualifiers to a stated product type or a caller-resolved category."""
    source = text_key(query)
    if not (product_type := _product_type(source, category_name)):
        return None
    facets = _TYPE_FACETS[product_type]
    text, positions = _rewrite_query(source, facets)
    hits = {}
    for key in facets:
        if key in _NUMERIC:
            found = _numeric_hits(text, key, bare_monitor=product_type == "monitor" and key == "diagonal")
        else:
            found = _choice_hits(text, key)
        for hit in found:
            # Prefer a named minimum/maximum or capacity field when units are shared.
            previous = hits.get(hit.anchor)
            if previous is None or (hit.priority, hit.end - hit.start) > (
                previous.priority, previous.end - previous.start
            ):
                hits[hit.anchor] = hit
    if product_type == "ram":
        for hit in _ddr_rate_hits(text):
            hits.setdefault(hit.anchor, hit)
    elif product_type == "power_strip":
        _add_usb_presence(text, hits)
    elif product_type == "ups":
        _couple_schuko_count(text, hits)
    if not any(hit.condition.key not in _ROLE_FACETS for hit in hits.values()):
        return None
    ordered = sorted(hits.values(), key=lambda hit: (hit.start, hit.anchor))
    conditions, blocked, consumed = _clauses(text, ordered)
    return NarrativeConstraints(product_type, conditions, blocked, _remaining_query(source, positions, consumed))
