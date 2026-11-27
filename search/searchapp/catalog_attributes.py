"""Offer-local proofs for a bounded hardware query language. No ranking across variants."""

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
import re

from .inventory_selection import canonical, stem
from .normalize import SPOKEN_NUMBERS, UNKNOWN, text_key


def _pattern(choices):
    return re.compile(r"(?<![\w-])(?:" + choices + r")(?![\w-])")


# These denote the item on sale. A host after "для" is never its head.
_TYPES = {
    "board": r"материн\w* плат\w*|материнк\w*",
    "router": r"(?:wi-?fi[- ])?роутер\w*|маршрутизатор\w*",
    "switch": r"коммутатор\w*|свитч\w*",
    "adapter": r"(?:wi-?fi[- ])?адаптер\w*",
    "monitor": r"монитор\w*",
    "mouse": r"мыш(?:ь|и|ей|ью|ку|ка|кой|ек)",
    "keyboard": r"клавиатур\w*",
    "kit": r"комплект\w*|набор\w*",
    "ups": r"ибп|ups|бесперебойник\w*|источник\w* бесперебойн\w* питани\w*",
    "battery": r"(?:сменн\w* )?(?:батаре[яиейю]\w*|аккумулятор\w*|акб)",
    "psu": r"блок\w* питани\w*|бп",
    "strip": r"сетев\w* фильтр\w*|удлинител\w*",
    "case": r"корпус(?:а|е|ом|ов|ы)?",
    "chassis": r"шасси",
    "server": r"(?:rack-)?сервер(?:а|ы|ов|е|ом)?",
    "aio": r"моноблок\w*",
    "laptop": r"ноутбук\w*|ноут(?:а|ов|ы)?|лэптоп\w*",
    "nas": r"сетев\w* хранилищ\w*|nas",
    "hub": r"usb[- ](?:хаб\w*|концентратор\w*)|хаб\w*",
    "phone": r"ip[- ]телефон\w*|sip[- ]телефон\w*",
    "dect": r"радиотелефон\w*|dect[- ]телефон\w*",
    "camera": r"ip[- ](?:видео)?камер\w*",
    "webcam": r"веб[- ]?камер\w*|webcam|камер\w* для видеосвязи",
    "headset": r"гарнитур\w*",
    "storage": r"ssd|hdd|твердотельн\w* накопител\w*|жестк\w* диск\w*|флешк\w*|карта памяти|карт[ыу] памяти",
    "sfp": r"трансивер\w*",
    "printer": r"принтер\w*",
    "mfp": r"мфу",
    "ram": r"оперативн\w* памят\w*|озу|модул\w* памяти",
}
_TYPES_RE = re.compile(r"(?<![\w-])(?:" + "|".join(f"(?P<{k}>{v})" for k, v in _TYPES.items()) + r")(?![\w-])")
_ACCESSORY = re.compile(r"^(?:чехол|кабель|переходник|кронштейн|крепление|адаптер|зарядн\w* станци\w*)\b")
_RELATION = re.compile(r"\s+(?:для|for|под|кроме|совместим\w* с|опционально|в комплекте с)\s+")
_OWNED = re.compile(r"\b(?:у (?:меня|нас) (?:уже )?есть|уже (?:есть|куплен\w*|купил\w*|имеет\w*)|на руках|имеется)\b")
_BUY = re.compile(r"\b(?:ищу|ищем|нуж(?:ен|н[аыо])|подбира\w*|хочу|хотим|купить|покупа\w*|требуется)\b")
_CLAUSE = re.compile(r"[;!?]|\.(?!\d)|,(?!\d)")
_UNCERTAIN = re.compile(r"\b(?:опци\w*|возможн\w*|отдельно|совместим\w*|например|опциональн\w*|приобрета\w*)\b")
_NO = {"нет", "без", "отсутствует", "отсутствуют", "не поддерживается", "no", "false"}
_YES = {"да", "есть", "имеется", "поддерживается", "yes", "true"}
_AMOUNT = r"\d+(?:[.,]\d+)?"
_BOUND = r"(?:(?P<op>не менее|не меньше|не ниже|хотя бы|минимум|от|не более|не больше|не выше|максимум|до|ровно)\s+)?"
_LOWER = {"не менее", "не меньше", "не ниже", "хотя бы", "минимум", "от"}
_UPPER = {"не более", "не больше", "не выше", "максимум", "до"}
_NUMWORDS = {**SPOKEN_NUMBERS, "одну": 1, "двумя": 2, "две": 2, "двух": 2, "тремя": 3, "трех": 3,
             "четырех": 4, "четырьмя": 4, "пятью": 5, "шестью": 6, "семью": 7, "восемью": 8}
_NUMWORD = _pattern("|".join(map(re.escape, sorted(_NUMWORDS, key=len, reverse=True))))


@lru_cache(maxsize=8192)
def _normal(text):
    s = text_key(text).replace("–", "-").replace("‑", "-").replace("—", " — ")
    s = re.sub(r"(?<=\d),(?=\d)", ".", s)
    return _NUMWORD.sub(lambda m: str(_NUMWORDS[m[0]]), s)


@dataclass(frozen=True, slots=True)
class Scale:
    key: str
    fields: re.Pattern
    unit: re.Pattern
    query: re.Pattern
    subjects: frozenset
    bare_spec: bool


def _scale(key, fields, units, subjects="", marker="", bare=False):
    # Only a matched schema label can give a unitless XML value a dimension.
    amount = _BOUND + rf"(?P<n>{_AMOUNT})\s*(?P<unit>{units})"
    return Scale(key, re.compile(fields), re.compile(units), _pattern(marker + amount),
                 frozenset(subjects.split()), bare)


_SCALES = (
    _scale("rack_u", r"высота rackmount|высота в юнитах|высота корпуса \(u\)", r"u|юнит\w*", "server chassis ups", bare=True),
    _scale("cpu_count", r"установлено cpu|количество установленных процессоров", r"установленн\w* процессор\w*"),
    _scale("ram_gb", r"оперативная память|объем оперативной памяти|объем озу", r"гб|gb|тб|tb",
           marker=r"(?:оперативн\w* памят\w*|озу|ram)\s*(?:объемом\s*)?"),
    _scale("capacity", r"емкость диска|емкость|емкость накопителя|объем памяти", r"гб|gb|тб|tb", "storage"),
    _scale("volts", r"напряжение батареи|напряжение аккумулятора|номинальное напряжение|напряжение",
           r"вольт\w*|[вv]", "battery", bare=True),
    _scale("output_v", r"(?:номинальное )?выходное напряжение|напряжение на выходе", r"вольт\w*|[вv]",
           "psu ups", marker=r"(?:выход\w*|выходн\w* напряжени\w*)\s*(?:на\s*)?"),
    _scale("power", r"мощность|мощность нагрузки|максимальная мощность нагрузки|эффективная мощность|общая мощность",
           r"киловатт\w*|квт|kw|ватт\w*|вт|w", "psu ups strip", bare=True),
    _scale("va", r"полная мощность|выходная мощность", r"ква|kva|ва|va", "ups", bare=True),
    _scale("speed", r"скорость передачи данных|скорость передачи|скорость интерфейса", r"гбит/с|gbps|мбит/с|mbps", "sfp"),
    _scale("radio", r"диапазоны частот|частотный диапазон wi-?fi", r"ггц|ghz|мгц|mhz", "router adapter"),
    _scale("buttons", r"количество клавиш мыши|количество кнопок", r"кноп\w*|клавиш\w*", "mouse"),
    _scale("handsets", r"количество трубок(?: в комплекте)?", r"трубк\w*|трубок", "dect"),
    _scale("ports", r"количество (?:портов(?: usb)?|выходов usb)", r"порт\w*|выход\w*", "hub"),
    _scale("shelves", r"количество полок|число полок", r"полк\w*|полок"),
    _scale("bays", r"количество отсеков|кол-во отсеков", r"отсек\w*", "nas"),
    _scale("refresh", r"(?:максимальная )?частота (?:обновления|развертки)(?: экрана)?", r"гц|hz", "monitor"),
    _scale("screen", r"диагональ(?: экрана)?", r'дюйм\w*|inch(?:es)?|["″]', "monitor laptop aio"),
)


def _quantity(n, unit):
    factor = {"tb": 1000, "тб": 1000, "kw": 1000, "квт": 1000, "ква": 1000, "kva": 1000,
              "ггц": 1000, "ghz": 1000, "мбит/с": Decimal(".001"), "mbps": Decimal(".001")}.get(unit, 1)
    if unit.startswith("киловатт"):
        factor = 1000
    return Decimal(n.replace(",", ".")) * factor


@dataclass(frozen=True, slots=True)
class Feature:
    query: re.Pattern
    fields: re.Pattern
    value: re.Pattern
    key: str


def _feature(key, query, fields, value=None):
    return Feature(_pattern(query), re.compile(fields), _pattern(value or query), key)


# Enum values are bound to their property, so a socket, an input or the colour of
# the packaging cannot stand in for another property of the purchased device.
_FEATURES = (
    _feature("wifi", r"wi[- ]?fi|вай[- ]?фай", r"wi-?fi|протоколы wi-?fi|беспроводные интерфейсы|интерфейсы|подключение",
             r"wi[- ]?fi|802\.11[a-z0-9]+"),
    _feature("wireless", r"беспроводн\w*|wireless", r"тип подключения|подключение|интерфейс подключения",
             r"беспроводн\w*|wireless|bluetooth|радиоканал"),
    _feature("wired", r"проводн\w*|wired", r"тип подключения|подключение|интерфейс подключения"),
    _feature("mechanical", r"механическ\w*", r"тип (?:клавиатуры|клавиш|переключателей)|конструкция клавиатуры"),
    _feature("rack", r"стоечн\w*|в стойку|rackmount", r"размещение|способ установки|форм-фактор(?: корпуса)?",
             r"стоечн\w*|(?:встраиваемый )?в стойку|rackmount"),
    _feature("online", r"двойн\w* преобразовани\w*(?: напряжения)?|on-?line", r"тип ибп"),
    _feature("sine", r"(?:чист\w*|правильн\w*) синусоид\w*", r"форма сигнала", r"^(?:чистая |правильная )?синусоида$"),
    _feature("laser", r"лазерн\w*|laser", r"тип принтера|технология печати"),
    _feature("inkjet", r"струйн\w*|inkjet", r"тип принтера|технология печати"),
)
_FAMILIES = (
    ("connector", r"usb[- ]?(?:type[- ]?)?c|type[- ]?c|vga|hdmi|displayport|dvi[- ]d|rj[- ]45|rs[- ]232|sfp\+?|sfp28",
     r"интерфейсы?|разъемы?|видеоинтерфейс|интерфейсы подключения|порты|интерфейс подключения"),
    ("socket", r"am[2-5]|sp[3-6]|lga[- ]?\d+", r"сокет|разъем процессора"),
    ("memory_type", r"ddr[2-5]|lpddr[34]x?|lpddr5x?", r"тип памяти|тип оперативной памяти"),
    ("chipset", r"[abhqxz]\d{3}[a-z]?", r"чипсет|чипсет материнской платы"),
    ("matrix", r"ips|oled|va|tn", r"тип матрицы|тип экрана"),
    ("form", r"mini[- ]?itx|micro[- ]?atx|matx|atx|(?:mini|midi|full)[- ]?tower",
     r"фф мат\.платы|форм-фактор материнской платы|форм-фактор(?: корпуса)?"),
)
for _kind, _expr, _fields in _FAMILIES:
    _FEATURES += (_feature(_kind, _expr, _fields),)
_COLOR = r"бел(?:ый|ая|ое|ые|ого|ую|ом)?|черн(?:ый|ая|ое|ые|ого|ую|ом)|сер(?:ый|ая|ое|ые|ого|ую|ом)|красн(?:ый|ая|ое|ые|ого|ую|ом)|син(?:ий|яя|его|юю|ее)"
_FEATURES += (_feature("color", _COLOR, r"цвет(?: корпуса| товара| устройства)?"),)
_FAMILY = {name for name, _, _ in _FAMILIES} | {"color"}


def _key(feature, value):
    if feature.key not in _FAMILY:
        return feature.key
    token = stem(value) if feature.key == "color" else re.sub(r"[- ]", "", value)
    token = {"typec": "usbc", "usbtypec": "usbc", "microatx": "matx"}.get(token, token)
    return feature.key + ":" + token
