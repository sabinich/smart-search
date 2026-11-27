"""Typed offer values from the feed and explicit product requirements."""

import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from operator import eq, ge, gt, le, lt

from .normalize import text_key


_OPERATORS = {
    "не меньше": "ge", "не менее": "ge", "не ниже": "ge", "как минимум": "ge", "минимум": "ge", "хотя бы": "ge",
    "не больше": "le", "не более": "le", "не выше": "le", "максимум": "le",
    "от": "ge", "до": "le", "свыше": "gt", "больше": "gt", "менее": "lt", "меньше": "lt",
    "ровно": "eq", ">=": "ge", "<=": "le", "≥": "ge", "≤": "le", ">": "gt", "<": "lt",
}
_POST = {"или больше": "ge", "или выше": "ge", "и больше": "ge", "и выше": "ge",
         "или меньше": "le", "или ниже": "le", "и меньше": "le", "и ниже": "le"}
_WORD_STEMS = {
    "один": 1, "одна": 1, "дв(?:а|е|ух|ум)": 2, "тр[иеехёх]+": 3, "четыр(?:е|ех|ёх)": 4,
    "пят[ьи]": 5, "шест[ьи]": 6, "сем[ьи]": 7, "восемь|восьми": 8,
    "девят[ьи]": 9, "десят[ьи]": 10, "двенадцат[ьи]": 12, "шестнадцат[ьи]": 16,
}
_WORDS = tuple((re.compile(pattern), Decimal(value)) for pattern, value in _WORD_STEMS.items())
_DIGITS = r"[0-9]{1,7}(?:[.,][0-9]{1,5})?"
_NUMBER = rf"(?:{_DIGITS}|{'|'.join(_WORD_STEMS)})"
_PREFIX = rf"(?:(?P<op>{'|'.join(map(re.escape, _OPERATORS))})\s+)?"
_SUFFIX = rf"(?:\s+(?P<post>{'|'.join(_POST)}))?"
_DISJUNCTION = re.compile(r"\b(?:или|либо)\b(?!\s+(?:больше|меньше|выше|ниже)\b)")
_NEGATIVE = re.compile(r"\b(?:кроме|без|не\s+(?:нуж\w*|подход\w*|требу\w*))\s*$")
_COMPARE = {"eq": eq, "ge": ge, "gt": gt, "le": le, "lt": lt}
_VALUE_SCALES = {"тб": Decimal(1000), "tb": Decimal(1000), "квт": Decimal(1000), "kw": Decimal(1000)}


@dataclass(frozen=True, slots=True)
class Condition:
    key: str
    op: str
    value: Decimal | str


@dataclass(frozen=True, slots=True)
class NumericField:
    key: str
    names: str
    unit: str
    rules: tuple[re.Pattern, ...]
    context: re.Pattern | None


def _field_key(value):
    return re.sub(r"[^\w]", "", text_key(value))


def _bounded(value):
    return re.compile(rf"(?<![\w.])(?:{value})(?![\w.]|[-](?=\w))")


def _numeric(key, names, marker, units="", *, unit_is_qualified=False, context=""):
    unit = rf"\s*(?P<unit>{units})" if units else ""
    quantity = _PREFIX + rf"(?P<value>{_NUMBER})" + unit + _SUFFIX
    rules = [_bounded(rf"(?:{marker})\s*[:=]?\s*{quantity}"),
             _bounded(rf"{quantity}\s+(?:{marker})")]
    if unit_is_qualified:
        rules.append(_bounded(quantity))
    return NumericField(key, names, units, tuple(rules), re.compile(context) if context else None)


_CAPACITY = r"тб|tb|гб|gb"
_WATTS = r"квт|kw|вт|w"
_RAM = r"\b(?:ddr[3-5]|оперативн\w+\s+памят\w*|udimm|rdimm|so[ -]?dimm|dimm)\b"
_DISK = r"\b(?:ssd|hdd|накопител\w*|жестк\w+\s+диск\w*)\b"
_MATRIX = re.compile(r"(?<!\d)([1-9]\d{2,4})\s*(?:[xх×*]|на)\s*([1-9]\d{2,4})(?!\d)")
_SCREEN_FIELDS = frozenset(map(_field_key, ("разрешение экрана", "родное разрешение", "разрешение дисплея",
                                          "макс. разрешение", "разрешение матрицы", "разрешение")))
_IP_RATING = re.compile(r"\b(?:(?P<min>не\s+ниже|хотя\s+бы|как\s+минимум|от)\s+)?ip[ -]?(?P<solid>[0-6xх])(?P<water>[0-9xх])\b")
_SIMPLE_NAMES = {"hd ready": "1366x768", "fullhd": "1920x1080", "full hd": "1920x1080",
                 "wqhd": "2560x1440", "qhd": "2560x1440", "uhd": "3840x2160", "4k uhd": "3840x2160"}
_NO_INSTALLED_OS = re.compile(r"\bбез\s+(?:установленн\w+\s+|предустановленн\w+\s+)?(?:ос|операционн\w+\s+систем\w*)\b")
_INSTALLED_OS = re.compile(
    r"\b(?:установленн\w*|предустановленн\w*|заводск\w+\s+)\s+(?:операционн\w+\s+систем\w+\s+)?"
    r"(?:windows|linux|android|macos|ubuntu|astra linux)\b"
)


def incompatible_factory_os(query):
    query = text_key(query)
    return bool(_NO_INSTALLED_OS.search(query) and _INSTALLED_OS.search(query) and not _DISJUNCTION.search(query))


_NUMERIC = (
    _numeric("luminance", "яркость|яркость экрана|яркость дисплея",
             r"яркост\w*(?:\s+(?:экрана|дисплея))?", r"кд\s*/\s*м(?:²|2)|cd\s*/\s*m(?:²|2)|nit(?:s)?|нит\w*",
             unit_is_qualified=True),
    _numeric("noise_db", "уровень шума|шум|уровень шума при работе",
             r"(?:уров\w+\s+)?шум\w*", r"дб(?:\(а\))?|db(?:a)?", unit_is_qualified=True),
    _numeric("cpu_cores", "число ядер процессора|число ядер|количество ядер|количество ядер процессора|ядра процессора",
             r"(?:(?:физическ\w+|процессорн\w+)\s+)?яд(?:ра|ро|ер|рами|рам)", context=r"\b(?:процессор\w*|cpu|epyc|xeon|ryzen|ядер|ядрами)\b"),
    _numeric("cpu_tdp", "рассеиваемая мощность (tdp)|тепловыделение|рассеиваемая мощность|tdp",
             r"(?:tdp|теплов\w+\s+(?:профил\w*|пакет\w*)|тепловыделени\w*|рассеиваем\w+\s+мощност\w*)",
             _WATTS),
    _numeric("mouse_keys", "количество клавиш мыши|количество кнопок мыши",
             r"(?:клавиш\w*|кноп\w*)", context=r"\b(?:мыш[ьи]|мышк\w*|клавиш\w+\s+мыши)\b"),
    _numeric("sip_accounts", "к-воsip-аккаунтов|количество sip аккаунтов|sip аккаунты",
             r"sip[ -]?(?:аккаунт\w*|учет\w*(?:\s+запис\w*)?|учеток|счет\w*|лини\w*)"),
    _numeric("vram", "объем памяти|емкость дискретной видеопамяти|объем видеопамяти|объем видеопамяти gpu",
             r"(?:видеопамят\w*|vram|(?:графическ\w+|дискретн\w+)\s+памят\w*)", _CAPACITY),
    _numeric("installed_ssd", "объем установленного ssd|емкость установленного ssd|объем установленного ссд",
             r"(?:внутренн\w+\s+|установленн\w+\s+|встроенн\w+\s+)?(?:ssd|ссд)(?:\s+на)?", _CAPACITY,
             context=r"\b(?:внутренн\w*|установлен\w*|встроенн\w*|ноут\w*|моноблок\w*)\b"),
    _numeric("volume_l", "объем|объем камеры|полезный объем камеры|объем воды|объем чайника",
             r"(?:полезн\w+\s+)?объем\w*(?:\s+камеры)?", r"л|литр\w*|liters?", unit_is_qualified=True,
             context=r"\b(?:объем\w*|чайник\w*|шкаф\w*|камер\w*|емкост\w*)\b"),
    _numeric("sound_w", "общая мощность|общая номинальная мощность|суммарная мощность",
             r"(?:суммарн\w+\s+|общ\w+\s+)?мощност\w*", _WATTS,
             context=r"\b(?:акуст\w*|колон\w*|аудио\w*|громкоговор\w*)\b"),
    _numeric("ups_voltage", "номинальное выходное напряжение|выходное напряжение",
             r"(?:паспортн\w+\s+выход\w*|выходн\w+\s+напряжени\w*|напряжени\w+\s+на\s+выходе)", r"в|v|вольт\w*",
             context=r"\b(?:ибп|ups|бесперебой\w*)\b"),
    _numeric("screen_angle", "угол поворота|поворот|угол поворота экрана",
             r"(?:угол\s+)?поворот\w*(?:\s+на)?", r"градус\w*|°"),
    _numeric("flash_capacity", "емкость|объем накопителя|объем флеш-памяти",
             r"(?:емкост\w*|объем\w*|памят\w*|флеш\w*)(?:\s+на)?", _CAPACITY, unit_is_qualified=True,
             context=r"\b(?:флеш\w*|flash|usb[ -]накопител\w*)\b"),
    _numeric("heater_max", "макс. температура|максимальная температура нагрева|макс. температура нагрева",
             r"(?:верхн\w+\s+предел\w*\s+температур\w*|нагрев\w*|макс(?:имальн\w+)?\.?\s+температур\w*)",
             r"(?:градус\w*|°)\s*(?:[cс]\b)?",
             context=r"\b(?:духов\w*|печ\w*|нагрев\w*|шкаф\w*)\b"),
    _numeric("load_kg", "ограничение по весу|максимальная нагрузка|максимальный вес пользователя",
             r"(?:максимальн\w+\s+нагруз\w*|вес\w*\s+пользовател\w*)", r"кг|kg",
             context=r"\b(?:кресл\w*|стул\w*|сиден\w*)\b"),
    _numeric("bag_fit", "максимальная диагональ|диагональ ноутбука|макс. диагональ ноутбука",
             r"(?:ноутбук\w*|лэптоп\w*|диагонал\w*)", r'["″”]|дюйм\w*|inches|inch',
             context=r"\b(?:сумк\w*|портфел\w*|рюкзак\w*|чехол\w*)\b"),
    _numeric("bay_count", "количество отсеков|макс. кол-во накопителей|количество отсеков для дисков|количество накопителей",
             r"(?:отсек\w*|мест\w*\s+под\s+диск\w*|(?:внутренн\w+\s+)?накопител\w*)",
             context=r"\b(?:nas|сетев\w+\s+хранилищ\w*|регистратор\w*)\b"),
    _numeric("socket_count", "количество розеток|количество выходов|число выходных розеток",
             r"(?:выходн\w+\s+)?(?:розет\w*|выход(?:а|у|ов|ы)?)",
             context=r"\b(?:ибп|ups|бесперебойн\w*|сетев\w+\s+фильтр\w*|удлинител\w*)\b"),
    _numeric("module_gb", "емкость одного модуля|объем одного модуля|емкость модуля",
             r"(?:емкост\w*|объем\w*|планк\w*|модул\w*)(?:\s+на)?", _CAPACITY,
             unit_is_qualified=True, context=_RAM),
    _numeric("kit_count", "количество в комплекте|количество модулей|число модулей в комплекте",
             r"(?:комплект\w*\s+из|планок\s+в\s+комплекте|модул\w+\s+в\s+комплекте)", context=_RAM),
    _numeric("memory_mhz", "частота памяти|частота оперативной памяти|эффективная частота памяти",
             r"(?:ddr[3-5]\s*[-:]|частот\w*\s+(?:памят\w*|модул\w*))", context=_RAM),
    _numeric("disk_height_mm", "толщина|толщина накопителя|высота накопителя",
             r"(?:толщин\w*|высот\w*)(?:\s+(?:корпуса|накопителя))?", r"мм|mm", context=_DISK),
    _numeric("saw_blade_mm", "диаметр диска|макс. диаметр диска|максимальный диаметр диска",
             r"(?:максимальн\w+\s+)?диаметр\w*\s+диск\w*", r"мм|mm", context=r"\b(?:пил\w*|циркуляр\w*)\b"),
)
_ENUMS = (
    ("protocol:ipsec", "возможности|протоколы|функции vpn|поддерживаемые протоколы|соединение wan|vpn",
     r"\bip[ -]?sec\b", r"\bip[ -]?sec\b"),
    ("protocol:pppoe", "соединение wan|возможности|протоколы|поддерживаемые протоколы|типы подключения wan",
     r"\bpppoe\b", r"\bpppoe\b"),
    ("protocol:g722", "voip кодеки|аудиокодек|кодеки|кодеки голоса",
     r"\bg[ .-]?722\b", r"\bg[ .-]?722\b"),
    ("port:gigabit_lan", "интерфейс lan|интерфейсы client|интерфейсы lan|порты lan|скорость lan",
     r"(?<![\d.])(?:gigabit|1000\b|1\s*гбит|1\s*gbps)",
     r"(?:гигабит\w*|gigabit|1000\s*мбит|1\s*гбит)(?:\W+\w+){0,4}\W+(?:lan|локальн\w*|ethernet)|"
     r"(?:lan|локальн\w*)\s+(?:до\s+)?(?:гигабит\w*|gigabit|1\s*гбит)"),
    ("connection:wired", "подключение|тип подключения|способ подключения",
     r"\bпроводн\w*\b|\bwired\b",
     r"\bпроводн\w+\s+(?:наушник\w*|гарнитур\w*|мыш[ьи]|клавиатур\w*|колон\w*)\b"),
    ("sound:closed", "звуковое оформление|акустическое оформление|акустический тип",
     r"\bзакрыт\w*\b|\bclosed\b",
     r"\bзакрыт\w+\s+(?:акустическ\w*\s+(?:оформлени\w*|тип\w*)|наушник\w*|гарнитур\w*)\b"),
    ("sound:stereo", "звуковая схема|формат системы|конфигурация акустики|тип акустики|формат акустики|система",
     r"(?<![\d.])2\.0(?![\d.])", r"(?:акустическ\w+\s+(?:систем\w*|комплект\w*)|колон\w+)\s+2\.0\b"),
    ("memory:gddr7", "тип памяти|тип видеопамяти", r"\bgddr\s*7\b", r"\bgddr\s*7\b"),
    ("memory:gddr6", "тип памяти|тип видеопамяти", r"\bgddr\s*6\b", r"\bgddr\s*6\b"),
    ("video:fullhd", "разрешение видео|макс. разрешение видео|максимальное разрешение видео",
     r"1920\s*[xх×*]\s*1080|full\s*hd|\b1080p\b",
     r"(?:видео\w*\s+1920\s*(?:[xх×*]|на)\s*1080|видео\w*\s+(?:full[ -]?hd|1080p))\b"),
    ("storage:usb2", "интерфейс|интерфейс подключения|разъемы",
     r"\busb\s*2\.0\b", r"\busb\s*2\.0\b"),
    ("storage:usb3", "интерфейс|интерфейс подключения|разъемы|стандарт usb",
     r"\busb\s*3(?:\.[0-2])?\b|superspeed\s+usb", r"\busb\s*3(?:\.[xх0-2])?\b|superspeed\s+usb"),
    ("vacuum:container", "пылесборник|тип пылесборника",
     r"\bконтейнер\w*\b", r"\b(?:пылесос\w*|уборк\w*)\b.{0,100}\bконтейнер\w*\b"),
    ("vacuum:dry", "тип уборки", r"^сухая$", r"\bсух\w+\s+уборк\w*\b"),
    ("printer:standalone", "тип устройства", r"^(?:принтер|лазерный принтер|струйный принтер)$",
     r"\b(?:самостоятельн\w*|отдельн\w*|одиночн\w*)\s+(?:лазерн\w*\s+|струйн\w*\s+)?принтер\w*\b"),
    ("rack:server", "форм-фактор корпуса|форм-фактор|тип корпуса",
     r"\brackmount\b|\bстоечн\w*\b", r"\bсерверн\w+\s+платформ\w+\s+\d{1,2}\s*(?:u|юнит\w*)\b"),
    ("port:built_in_ethernet", "интерфейс lan|интерфейсы lan|разъемы rj45|интерфейс ethernet|разъем lan",
     r"\b(?:rj45|ethernet)\b|^[1-9]\d*$",
     r"\b(?:встроенн\w+\s+)?проводн\w+\s+сетев\w+\s+(?:порт\w*|разъем\w*|гнезд\w*)\b"),
    ("psu:modular", "отстегивающиеся кабели|модульное подключение кабелей|кабели|модульный",
     r"\b(?:да|съемн\w*|модульн\w*|modular|fully modular)\b",
     r"\b(?:съемн\w+\s+кабел\w*|модульн\w+\s+(?:блок\w*|подключени\w*))\b"),
    ("video:h265", "формат сжатия|формат видео|поддерживаемые кодеки", r"\bh\s*\.?\s*265\b|\bhevc\b",
     r"\bh\s*\.?\s*265\b|\bhevc\b"),
    ("power:schuko", "выходной разъем|розетки",
     r"\b(?:sh[uc]+ko|schuko|cee\s*7\s*/\s*[34]|евророзет\w*)\b",
     r"\b(?:schuko|cee\s*7\s*/\s*[34]|евророзет\w*|заземленн\w+\s+(?:евро)?вилк\w*)\b"),
    ("network:outdoor", "тип размещения|размещение|исполнение|тип установки",
     r"\b(?:уличн\w*|наружн\w*|outdoor|внешн\w*\s+установ\w*)\b",
     r"\b(?:уличн\w+\s+(?:размещени\w*|установ\w*|точк\w*|камер\w*)|наружн\w+\s+размещени\w*|outdoor)\b"),
    ("form:matx", "форм-фактор|фф мат.платы|форм-фактор материнской платы",
     r"\b(?:micro[ -]?atx|matx|m[ -]atx)\b", r"\b(?:micro[ -]?atx|matx|m[ -]atx)\b"),
    ("form:minitower", "форм-фактор|форм-фактор корпуса",
     r"\bmini[ -]?tower\b", r"\bmini[ -]?tower\b"),
    ("format:disk25", "форм-фактор|форм-фактор накопителя", r"\b2[.,]5\s*(?:in\b|[\"″]|дюйм\w*)",
     r"\b2[.,]5\s*(?:in\b|[\"″]|дюйм\w*)"),
    ("format:disk35", "форм-фактор|форм-фактор накопителя", r"\b3[.,]5\s*(?:in\b|[\"″]|дюйм\w*)",
     r"\b3[.,]5\s*(?:in\b|[\"″]|дюйм\w*)"),
    ("memory:udimm", "форм-фактор|форм-фактор модуля",
     r"^(?:u?dimm)(?:\s|$)", r"\b(?:udimm|полноразмерн\w+\s+(?:u?dimm|планк\w*))\b"),
    ("memory:rdimm", "форм-фактор|тип памяти|тип модуля",
     r"\b(?:rdimm|registered|регистровая)\b", r"\b(?:rdimm|регистров\w+)\b"),
    ("cutter:saber", "тип резака|тип ножа|тип резки",
     r"\bсабельн\w*\b", r"\b(?:сабельн\w+\s+(?:резак\w*|лезви\w*|нож\w*)|резак\w*\s+сабельн\w*)\b"),
    ("chair:mesh_back", "материал спинки|тип спинки",
     r"\bсет(?:чат\w*|к\w*)\b", r"\b(?:сетчат\w+\s+спинк\w*|спинк\w*\s+(?:был\w+\s+)?(?:из\s+сетк\w*|сетчат\w*))\b"),
    *((f"memory:ddr{generation}", "тип памяти",
       rf"\bddr\s*{generation}\b", rf"\bddr\s*{generation}\b") for generation in (3, 4, 5)),
    *((f"raid:{level}", "raid|уровни raid|типы raid|поддержка raid",
       rf"(?<!\d){level}(?!\d)", rf"\braid\s*{level}\b") for level in (0, 1, 5, 6, 10)),
    *((f"psu:80plus_{grade}", "сертификаты|сертификат 80 plus|сертификация",
       rf"\b80\s*plus\s+{grade}\b", rf"\b80\s*plus\s+{grade}\b")
      for grade in ("bronze", "silver", "gold", "platinum", "titanium")),
)
_BY_FIELD = defaultdict(list)
for field in _NUMERIC:
    for alias in field.names.split("|"):
        _BY_FIELD[_field_key(alias)].append(field)
_ENUM_FIELDS = defaultdict(list)
_ENUM_REQUESTS = []
for key, names, values, request in _ENUMS:
    for alias in names.split("|"):
        _ENUM_FIELDS[_field_key(alias)].append((key, re.compile(values)))
    _ENUM_REQUESTS.append((key, re.compile(request)))


def _decimal(value, unit=""):
    if re.fullmatch(_DIGITS, value):
        return Decimal(value.replace(",", ".")) * _VALUE_SCALES.get(unit or "", Decimal(1))
    return next((number for pattern, number in _WORDS if pattern.fullmatch(value)), None)


def catalog_values(attributes):
    found = defaultdict(set)
    for label, items in (attributes or {}).items():
        name = _field_key(label)
        if name not in _BY_FIELD and name not in _ENUM_FIELDS and name not in _SCREEN_FIELDS:
            continue
        values = items if isinstance(items, (list, tuple)) else (items,)
        for item in values:
            if not isinstance(item, (str, int, float)):
                continue
            raw = text_key(str(item))
            if name in _SCREEN_FIELDS:
                if matrix := _MATRIX.search(raw):
                    found["screen_pixels"].add("x".join(matrix.groups()))
                elif raw in _SIMPLE_NAMES:
                    found["screen_pixels"].add(_SIMPLE_NAMES[raw])
            for field in _BY_FIELD.get(name, ()):
                suffix = rf"\s*(?P<unit>{field.unit})" if field.unit else ""
                if match := re.fullmatch(rf"(?P<value>{_DIGITS})(?:{suffix})?", raw):
                    found[field.key].add(_decimal(match["value"], match.groupdict().get("unit")))
            for key, pattern in _ENUM_FIELDS.get(name, ()):
                if pattern.search(raw) and not re.search(r"\b(?:нет|отсутств\w*|no|without)\b", raw):
                    found[key].add("yes")
    return {key: tuple(sorted(values)) for key, values in found.items()}


def requested_values(text):
    query = text_key(text)
    query = re.sub(r"\b(?:на|от|до)\s+терабайт\b", lambda match: match[0].replace("терабайт", "1 тб"), query)
    if _DISJUNCTION.search(query):
        return ()
    conditions = []
    occupied = set()
    for rating in _IP_RATING.finditer(query):
        if _NEGATIVE.search(query[:rating.start()]):
            continue
        digits = (rating["solid"], rating["water"])
        if rating["min"]:
            conditions.extend(Condition(key, "ge", Decimal(value))
                              for key, value in zip(("ingress_solid", "ingress_water"), digits, strict=True)
                              if value.isdecimal())
        else:
            conditions.append(Condition("ingress_rating", "eq", "ip" + "".join(digits).replace("х", "x")))
    if re.search(r"\b(?:шредер\w*|уничтожител\w+\s+бумаг\w*|класс\w*\s+уничтожен\w*)\b", query):
        for match in re.finditer(r"(?<!\w)[pр][ -]([1-7])(?!\w)", query):
            if not _NEGATIVE.search(query[:match.start()]):
                conditions.append(Condition("shredder_security", "eq", f"p-{match[1]}"))
    if re.search(r"\b(?:экран\w*|матриц\w*|диспле\w*|монитор\w*)\b", query):
        conditions.extend(Condition("screen_pixels", "eq", "x".join(match.groups())) for match in _MATRIX.finditer(query))
    for field in _NUMERIC:
        if field.context and not field.context.search(query):
            continue
        for rule in field.rules:
            for match in rule.finditer(query):
                span = (field.key, *match.span("value"))
                if span in occupied or _NEGATIVE.search(query[:match.start()]):
                    continue
                operator = _OPERATORS.get(match["op"]) or _POST.get(match["post"], "eq")
                if ((field.key == "heater_max" and re.search(r"\bнагрев\w*\s+до\b", match[0]))
                        or (field.key in {"load_kg", "bag_fit"} and operator == "eq")):
                    operator = "ge"
                number = _decimal(match["value"], match.groupdict().get("unit"))
                if number is not None and number > 0:
                    conditions.append(Condition(field.key, operator, number))
                    occupied.add(span)
    for key, pattern in _ENUM_REQUESTS:
        if key.startswith("format:disk") and not re.search(_DISK, query):
            continue
        if key.startswith("memory:ddr") and not re.search(_RAM, query):
            continue
        if any(not _NEGATIVE.search(query[:match.start()]) for match in pattern.finditer(query)):
            conditions.append(Condition(key, "eq", "yes"))
    return tuple(dict.fromkeys(conditions))


def eligible_values(values, conditions):
    grouped = defaultdict(list)
    for rule in conditions:
        grouped[rule.key].append(rule)
    return all(any(all(_COMPARE[rule.op](value, rule.value) for rule in rules)
                   for value in values.get(key, ())) for key, rules in grouped.items())


def conflicting_values(conditions):
    numeric = defaultdict(list)
    for condition in conditions:
        if isinstance(condition.value, Decimal):
            numeric[condition.key].append(condition)
    for rules in numeric.values():
        lower = max(((rule.value, rule.op == "gt") for rule in rules if rule.op in {"ge", "gt", "eq"}),
                    default=None)
        upper = min(((rule.value, rule.op != "lt") for rule in rules if rule.op in {"le", "lt", "eq"}),
                    default=None)
        if lower and upper and (lower[0] > upper[0] or (lower[0] == upper[0] and (lower[1] or not upper[1]))):
            return True
    return False
