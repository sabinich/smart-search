"""Conservative fallback for typed offer values missing from the feed."""

import re
from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from html import unescape

from .normalize import UNKNOWN, text_key
from .offer_attributes import catalog_capabilities
from .offer_facts import _title_parts
from .structured_facets import catalog_values


MetadataValue = Decimal | str


@dataclass(frozen=True, slots=True)
class MetadataEvidence:
    """A recovered value and its normalized excerpt from the named source."""

    value: MetadataValue
    source: str
    excerpt: str


@dataclass(frozen=True, slots=True)
class OfferMetadata:
    values: dict[str, tuple[MetadataValue, ...]]
    capabilities: frozenset[str]
    provenance: dict[str, tuple[MetadataEvidence, ...]]


# Category names let a compact catalog specification establish its subject
# even when the seller's title starts with a brand or model.
_ROLES = (
    ("monitor", "мониторы", r"монитор\b|computer monitor\b"),
    ("webcam", "вебкамеры|веб-камеры", r"веб[ -]?камера\b|webcam\b"),
    ("disk", "жесткие диски|внешние hdd|внутренние твердотельные накопители (ssd)|внешние ssd",
     r"(?:(?:внешний|внутренний)\s+)?(?:ssd|hdd|жесткий диск|твердотельный накопитель)\b"),
    ("flash", "флешки usb|usb-флеш-накопители", r"(?:usb[ -])?(?:флеш\w*|flash drive)\b"),
    ("hub", "usb-концентраторы", r"(?:usb[ -])?(?:концентратор|хаб|hub)\b"),
    ("phone", "ip-телефоны", r"(?:ip|sip)[ -]?(?:телефон|phone)\b"),
    ("video", "видеорегистраторы|ip-видеокамеры|аналоговые видеокамеры",
     r"(?:видеорегистратор|(?:ip[ -])?видеокамера|network camera)\b"),
    ("terminal", "терминалы сбора данных", r"терминал\w* сбора данных\b|тсд\b"),
    ("entry", "домофоны", r"(?:вызывная панель|видеодомофон)\b"),
    ("access_point", "точки доступа", r"(?:уличная\s+)?точка доступа\b|access point\b"),
    ("router", "wi-fi роутеры|проводные роутеры|3g/lte-роутеры",
     r"(?:(?:проводной|wi[ -]?fi)\s+)?(?:маршрутизатор|роутер|router)\b"),
    ("mount", "кронштейны", r"(?:настенный\s+)?(?:кронштейн|tv mount)\b"),
    ("laminator", "ламинаторы", r"ламинатор\b|laminator\b"),
    ("scanner", "сканеры", r"сканер\b|document scanner\b"),
    ("plotter", "плоттеры", r"плоттер\b|plotter\b"),
    ("shredder", "шредеры", r"шредер\b|уничтожитель документов\b|shredder\b"),
    ("cutter", "резаки", r"(?:сабельный\s+|роликовый\s+)?резак\b|paper cutter\b"),
    ("saw", "", r"(?:(?:ручная|дисковая|циркулярная)\s+){1,2}пила\b|circular saw\b"),
    ("chair", "кресла и стулья", r"(?:офисное\s+)?кресло\b|office chair\b"),
    ("board", "материнские платы", r"материнская плата\b|motherboard\b"),
    ("case", "корпуса", r"корпус\b|computer case\b"),
    ("gpu", "видеокарты", r"видеокарта\b|graphics card\b"),
)
_ROLE_NAMES = {name: role for role, names, _ in _ROLES for name in names.split("|") if name}
_ROLE_TITLES = tuple((role, re.compile(pattern)) for role, _, pattern in _ROLES)
_ACCESSORY = re.compile(
    r"^(?:внешн\w+\s+)?(?:корпус\w*\s+(?:для|for)|адаптер\w*|переходник\w*|"
    r"запчаст\w*|чехол\w*|сумк\w*|кабель\w*|пленк\w*|расходник\w*|картридж\w*|"
    r"док[ -]станци\w*|модул\w+\s+расширени\w*|сменн\w+\s+(?:нож\w*|лезви\w*|диск\w*))\b"
)
_FOREIGN = re.compile(
    r"\b(?:совместим\w*|compatible|подключаем\w*|сторонн\w*|"
    r"друг\w+\s+(?:модел\w*|устройств\w*)|сравнени\w*|сравниваем\w*|"
    r"по\s+сравнению|в\s+отличие|в\s+комплект\w*|входн\w+\s+сигнал\w*|чем|"
    r"(?:для|for)\s+(?:подключаем\w*|внешн\w*|монитор\w*|экран\w*|"
    r"ноутбук\w*|камер\w*|телефон\w*|адаптер\w*)|"
    r"внешн\w+\s+(?:экран\w*|диспле\w*|монитор\w*)|"
    r"(?:через|с\s+помощью)\s+(?:внешн\w+\s+)?(?:адаптер\w*|переходник\w*|модул\w*)|"
    r"имитаци\w*|эмуляци\w*)\b"
)
_REFERENCE_START = re.compile(r"^(?:для|for)\s+")
_MARKETING_TAIL = re.compile(r",\s*(?:котор\w*|что)\b|\s+(?:идеален|идеальна|предназначен\w*)\s+для\b")
_POSITIVE_CONTRAST = re.compile(r",?\s+но\s+(?=(?:оснащен\w*|оборудован\w*|имеет)\b)")
_PRODUCT_HEADER = re.compile(r"^(.{3,100}?)\s+-\s+(.+)$")
_PART_OF_OFFER = re.compile(r"(?:его|ее|данная|эта)\s+конструкция")
_UNCERTAIN = re.compile(
    r"\b(?:без|without|нет|не|not|опциональн\w*|optional|опция|"
    r"продается отдельно|приобретается отдельно|либо|или|or)\b"
)
_OWNED_VERB = re.compile(
    r"\b(?:оснащен\w*|оборудован\w*|имеет|поддерживает|обеспечивает|"
    r"составляет|features|provides|supports|is equipped with)\b"
)
_SELF = re.compile(
    r"(?:(?:это|данное|данная)\s+)?(?:устройство|модель|изделие|продукт)|"
    r"(?:the|this)\s+(?:device|model|product|unit)"
)
_SECTIONS = re.compile(r"[;•\r\n!?]+|\.(?=\s+(?!\d)|$|[а-яё])", re.I)
_FRAGMENTS = re.compile(r",(?=\s|[^\d]|$)|\s+\|\s+")
_NEXT_FIELD = re.compile(r",\s*[а-яa-z][\w /.-]{0,30}\s*[:=]", re.I)
_NUM_UNIT = r"(?!\s*(?:мм|см|mm|cm|мкм|hz|гц)\b)"
_PIXEL_PAIR = r"[1-9]\d{2,4}\s*[xх×*]\s*[1-9]\d{2,4}"
_SCREEN_NAMES = {
    "hd ready": "1366x768", "fullhd": "1920x1080", "full hd": "1920x1080",
    "full-hd": "1920x1080", "1080p": "1920x1080", "720p": "1280x720",
    "qhd": "2560x1440", "wqhd": "2560x1440", "uwqhd": "3440x1440",
    "uhd": "3840x2160", "4k uhd": "3840x2160",
}
_SCREEN_VALUE = rf"(?:{_PIXEL_PAIR}{_NUM_UNIT}|{'|'.join(map(re.escape, _SCREEN_NAMES))})"
_DIMENSION_TRIPLE = re.compile(r"\b\d+\s*[xх×*]\s*\d+\s*[xх×*]\s*\d+\b")
_BARE_PIXELS = frozenset("""
    640x480 800x600 1024x768 1280x720 1280x800 1280x1024 1366x768 1440x900
    1600x900 1600x1200 1920x1080 1920x1200 2560x1080 2560x1440 2560x1600
    2880x1800 3000x2000 3200x1800 3440x1440 3840x1080 3840x1600 3840x2160
    4096x2160 5120x1440 5120x2160 5120x2880 6016x3384 7680x2160 7680x4320
""".split())
_IP = r"ip[ -]?[0-6xх][0-9xх]"
_NUMBER = r"\d{1,5}(?:[.,]\d{1,3})?"
_UNKNOWN_VALUES = UNKNOWN | {"", "—", "n/a", "unknown", "неизвестно", "не заполнено"}
_PEAK_LUMINANCE = re.compile(r"\b(?:пиков\w*|peak|hdr)\b")
_COMPOUND_DISK_FORM = re.compile(
    r"2[.,]5\s*(?:in(?:ch)?|[\"″]|дюйм\w*)(?:\s+|\s*\(\s*)"
    r"(?P<height>\d{1,2}(?:[.,]\d)?\s*(?:мм|mm))\s*\)?"
)
_HUB_SPEC = re.compile(r"^(?:\d{1,2}-портов\w+\s+)?(?:концентратор|разветвитель|хаб)\s+")
_PAPER_RANGE = re.compile(r"^формат\w*\s+от\s+[aа](?P<start>[0-6])\s+до\s+(?P<max>[aа](?P<end>[0-6]))\b")
_SECURITY_AFTER_CODE = re.compile(r"(?P<rating>[pр][ -][1-7])\s+(?:уровн\w+|класс\w+)\s+секретности\b")


def _token(pattern):
    return rf"(?<![\w.-])(?:{pattern})(?!\w|[.-](?=\w))"


def _pixels(value):
    if value in _SCREEN_NAMES:
        return _SCREEN_NAMES[value]
    return "x".join(re.findall(r"\d+", value))


def _number(value):
    return Decimal(re.search(_NUMBER, value)[0].replace(",", "."))


def _capacity(value):
    return _number(value) * (1000 if value.endswith(("tb", "тб")) else 1)


def _ip(value):
    return re.sub(r"[ -]", "", value).replace("х", "x")


def _paper(value):
    return value.replace("а", "a")


def _security(value):
    return f"p-{value[-1]}"


def _disk_form(value):
    if value.startswith("m"):
        return "m2"
    return "25" if value.startswith("2") else "35"


def _panel(value):
    if "ips" in value:
        return "ips"
    if value.endswith("oled"):
        return "oled"
    if value in {"va", "mva", "pva"}:
        return "va"
    return "tn"


def _usb(value):
    return "2" if re.search(r"2\.0", value) else "3"


@dataclass(frozen=True, slots=True)
class _Rule:
    family: str
    value: re.Pattern
    label: re.Pattern | None
    inline_label: re.Pattern | None
    fields: tuple[str, ...]
    decode: Callable[[str], MetadataValue]
    title: bool
    flat: bool
    positive_claim: bool


def _rule(family, value, *, label="", fields="", decode=str, title=True, flat=False, positive_claim=False,
          model_suffix=False):
    pattern = rf"(?<![\w.])(?:{value})(?!\w|[.-](?=\w))" if model_suffix else _token(value)
    return _Rule(
        family, re.compile(pattern),
        re.compile(rf"(?:^|,\s*)(?:{label})\s*[:=]?\s*") if label else None,
        re.compile(rf"\b(?:{label})\s*[:=]?\s*") if label else None,
        tuple(fields.split("|")) if fields else (), decode, title, flat, positive_claim,
    )


_SCREEN = _rule(
    "screen_pixels", _SCREEN_VALUE, label=r"(?:родное\s+)?разрешение(?:\s+(?:экрана|матрицы|дисплея))?",
    fields="разрешение экрана|родное разрешение|разрешение дисплея|разрешение матрицы|макс. разрешение|разрешение",
    decode=_pixels, flat=True,
)
_VIDEO = _rule(
    "video_pixels", _SCREEN_VALUE,
    label=r"разрешение\s+(?:видео|видеозаписи)|(?:нативное\s+)?видео(?:запись)?",
    fields="разрешение видео|макс. разрешение видео|максимальное разрешение видео",
    decode=_pixels, flat=True,
)
_PANEL = _rule(
    "display", r"(?:ah[ -]?|nano[ -]?)?ips(?:-матриц\w*)?|(?<!\d\s)(?:va|pva|mva)|tn|(?:qd[ -]?|w)?oled",
    label=r"(?:тип\s+|технология\s+)?(?:матриц[аы]|панел[ьи])",
    fields="тип матрицы|технология матрицы|матрица|тип панели", decode=_panel, positive_claim=True,
)
_BRIGHTNESS = _rule(
    "luminance", rf"{_NUMBER}\s*(?:кд\s*/\s*м[²2]|cd\s*/\s*m[²2]|нит\w*|nits?)",
    label=r"яркость(?:\s+(?:экрана|дисплея))?", fields="яркость|яркость экрана|яркость дисплея",
    decode=_number, flat=True,
)
_DISK = _rule(
    "disk_form", r"(?:[23][.,]5\s*(?:in(?:ch)?|[\"″]|дюйм\w*)|m\.2)",
    label=r"форм[ -]?фактор(?:\s+накопителя)?", fields="форм-фактор|форм-фактор накопителя",
    decode=_disk_form, flat=True,
)
_DISK_HEIGHT = _rule(
    "disk_height_mm", r"\d{1,2}(?:[.,]\d)?\s*(?:мм|mm)",
    label=r"(?:толщина|высота)(?:\s+(?:корпуса|накопителя))?",
    fields="толщина|высота накопителя|толщина накопителя", decode=_number, title=False,
)
_RATING = _rule(
    "ingress_rating", _IP, label=r"(?:класс|степень|уровень)\s+(?:ip[ -]?)?защиты(?:\s+корпуса)?",
    fields="класс защиты ip|степень защиты ip|класс защиты|степень защиты|ip rating",
    decode=_ip, flat=True,
)
_G722 = _rule(
    "protocol:g722", r"g[ .-]?722", label=r"(?:voip\s+|аудио\s*)?кодеки(?:\s+голоса)?",
    fields="voip кодеки|аудиокодек|кодеки|кодеки голоса", decode=lambda _: "yes", positive_claim=True,
)
_H265 = _rule(
    "video:h265", r"h\s*\.?\s*265(?!\+)|hevc", label=r"формат\s+(?:сжатия|видео)|(?:видео)?кодеки",
    fields="формат сжатия|формат видео|поддерживаемые кодеки|видеокодеки",
    decode=lambda _: "yes", flat=True, positive_claim=True,
)
_USB = _rule(
    "usb", r"usb\s*(?:2\.0|3(?:\.[0-2])?)|superspeed\s+usb",
    label=r"(?:интерфейс(?:\s+подключения)?|разъемы?|стандарт\s+usb|"
          r"(?:входящ|выходящ)(?:ие|ий)\s*\d{1,3}\s*[xх×]\s*)",
    fields="интерфейс|интерфейс подключения|разъемы|стандарт usb", decode=_usb, flat=True,
)
_FLASH = _rule(
    "flash_capacity", rf"{_NUMBER}\s*(?:тб|tb|гб|gb)",
    label=r"(?:объем|емкость)(?:\s+(?:накопителя|флеш[ -]памяти))?",
    fields="емкость|объем накопителя|объем флеш-памяти", decode=_capacity, flat=True,
)
_ANGLE = _rule(
    "screen_angle", r"(?:до\s+)?(?:[1-9]\d{0,2})\s*(?:°|градус\w*)",
    label=r"(?:угол\s+)?поворот(?:\s+по\s+горизонтали)?",
    fields="угол поворота|поворот|угол поворота экрана", decode=_number, title=False,
)
_OUTDOOR = _rule(
    "network:outdoor", r"outdoor|уличн\w*|наружн\w*",
    label=r"исполнение|(?:тип\s+)?размещение|тип установки",
    fields="тип размещения|размещение|исполнение|тип установки",
    decode=lambda _: "yes", model_suffix=True,
)
_PAPER = _rule(
    "paper_max", r"[aа][0-6]", label=r"(?:максимальный\s+)?формат(?:\s+(?:бумаги|ламинирования|сканирования))?(?:\s+до)?",
    fields="максимальный формат|максимальный формат бумаги|формат ламинирования|формат сканирования",
    decode=_paper, flat=True,
)
_SECURITY = _rule(
    "shredder_security", r"[pр][ -][1-7]", label=r"(?:уров(?:ень|нем)|класс(?:ом)?)\s+секретности|секр\.",
    fields="уровень секретности|класс секретности", decode=_security, flat=True,
)
_CUTTER = _rule(
    "cutter:saber", r"сабельн\w+\s+резак\w*|резак\w*\s+сабельн\w*",
    label=r"(?:тип|механизм)\s+резак\w*", fields="тип резака|тип ножа|тип резки",
    decode=lambda _: "yes", positive_claim=True,
)
_BLADE = _rule(
    "saw_blade_mm", r"\d{2,3}\s*(?:мм|mm)", label=r"(?:максимальный\s+)?диаметр\s+диска",
    fields="диаметр диска|макс. диаметр диска|максимальный диаметр диска", decode=_number, title=False,
)
_MESH = _rule(
    "chair:mesh_back", r"сетчат\w+\s+спинк\w*|спинк\w*\s+(?:из\s+)?сетк\w*",
    label=r"(?:материал|тип)\s+спинки", fields="материал спинки|тип спинки",
    decode=lambda _: "yes", positive_claim=True,
)
_MATX = _rule(
    "form:matx", r"(?:micro[ -]?atx|m[ -]?atx)",
    label=r"форм[ -]?фактор(?:\s+материнской платы)?",
    fields="форм-фактор|форм-фактор материнской платы|фф мат.платы",
    decode=lambda _: "yes", flat=True,
)
_CASE_MATX = _rule(
    "form:matx", r"(?:micro[ -]?atx|m[ -]?atx)",
    label=r"(?:поддерживаемый\s+)?форм[ -]?фактор\s+(?:материнской платы|мп)",
    fields="форм-фактор материнской платы|фф мат.платы", decode=lambda _: "yes", title=False,
)
_MINITOWER = _rule(
    "form:minitower", r"mini[ -]?tower", label=r"форм[ -]?фактор(?:\s+корпуса)?",
    fields="форм-фактор|форм-фактор корпуса", decode=lambda _: "yes", flat=True,
)
_GDDR = _rule(
    "gddr", r"gddr\s*[67]", label=r"тип\s+(?:видео)?памяти", fields="тип памяти|тип видеопамяти",
    decode=lambda value: value[-1], flat=True,
)
_VRAM = _rule(
    "vram", rf"{_NUMBER}\s*(?:гб|gb)", label=r"(?:объем\s+)?(?:видеопамят[ьи]|vram)",
    fields="объем памяти|емкость дискретной видеопамяти|объем видеопамяти|объем видеопамяти gpu",
    decode=_capacity, title=False,
)
_PROTOCOLS = (
    _rule("protocol:ipsec", r"ip[ -]?sec", label=r"vpn(?:[ -]протоколы)?|соединение\s+wan",
          fields="возможности|протоколы|функции vpn|поддерживаемые протоколы|соединение wan|vpn",
          decode=lambda _: "yes", positive_claim=True),
    _rule("protocol:pppoe", r"pppoe", label=r"(?:соединение|подключение)\s+wan|протоколы\s+wan",
          fields="соединение wan|возможности|протоколы|поддерживаемые протоколы|типы подключения wan",
          decode=lambda _: "yes", positive_claim=True),
)
_RULES = {
    "monitor": (_SCREEN, _PANEL, _BRIGHTNESS),
    "webcam": (_VIDEO,),
    "disk": (_DISK, _DISK_HEIGHT),
    "flash": (_USB, _FLASH),
    "hub": (_USB,),
    "phone": (_G722,),
    "video": (_H265, _RATING),
    "terminal": (_RATING,),
    "entry": (_RATING,),
    "access_point": (_OUTDOOR, _RATING),
    "router": _PROTOCOLS,
    "mount": (_ANGLE,),
    "laminator": (_PAPER,),
    "scanner": (_PAPER,),
    "plotter": (_PAPER,),
    "shredder": (_SECURITY,),
    "cutter": (_CUTTER,),
    "saw": (_BLADE,),
    "chair": (_MESH,),
    "board": (_MATX,),
    "case": (_CASE_MATX, _MINITOWER),
    "gpu": (_GDDR, _VRAM),
}
_FAMILY_KEYS = {
    "disk_form": frozenset({"format:disk25", "format:disk35", "format:disk_m2"}),
    "ingress_rating": frozenset({"ingress_rating", "ingress_solid", "ingress_water"}),
    "usb": frozenset({"storage:usb2", "storage:usb3"}),
    "gddr": frozenset({"memory:gddr6", "memory:gddr7"}),
    "video_pixels": frozenset({"video:fullhd"}),
}
_TYPED_EXTENSIONS = frozenset({
    "disk_form", "disk_height_mm", "ingress_rating", "usb", "paper_max", "shredder_security", "saw_blade_mm",
})
_TITLE_LABELED = frozenset({
    "disk_height_mm", "screen_angle", "saw_blade_mm", "vram", "form:matx", "shredder_security",
    "protocol:g722", "video:h265",
})
_PHRASE = frozenset({"cutter:saber", "chair:mesh_back"})
_VERSIONS = frozenset({"video:h265", "protocol:g722", "protocol:pppoe", "protocol:ipsec"})
_SIZE_LIMITS = {"screen_angle": (1, 360), "disk_height_mm": (3, 30), "saw_blade_mm": (50, 600)}


@lru_cache(maxsize=512)
def _field_key(label):
    return re.sub(r"[^\w]", "", text_key(label))


def _normalize(text):
    return text_key(unescape(text) if "&" in text else text)


def _role(title, identity, category):
    if _ACCESSORY.match(title):
        return None
    listed = _ROLE_NAMES.get(text_key(category))
    for role, pattern in _ROLE_TITLES:
        if pattern.match(title) or (identity and pattern.match(identity)):
            return role if not listed or listed == role else None
    return listed


def _raw_fields(attributes, wanted):
    fields = defaultdict(list)
    for label, items in (attributes or {}).items():
        key = _field_key(label)
        if key not in wanted:
            continue
        values = items if isinstance(items, (list, tuple)) else (items,)
        for value in values:
            if isinstance(value, (str, int, float)) and (normalized := _normalize(str(value))) not in _UNKNOWN_VALUES:
                fields[key].append(normalized)
    return fields


def _safe(value):
    return not (_FOREIGN.search(value) or _REFERENCE_START.match(value) or _UNCERTAIN.search(value))


def _own_subject(subject, title, identity):
    return bool(subject) and (_SELF.fullmatch(subject) or any(
        name == subject or name.startswith(subject + " ") for name in (title, identity)
    ))


def _owned_claim(clause, title, identity, *, foreign):
    if header := _PRODUCT_HEADER.match(clause):
        subject, rest = header.groups()
        if any(f" {subject} " in f" {name} " for name in (title, identity)):
            return rest
    match = _OWNED_VERB.search(clause)
    if not match:
        return None
    subject = clause[:match.start()].strip(" -,:")
    if _own_subject(subject, title, identity) or (not foreign and _PART_OF_OFFER.fullmatch(subject)):
        return clause[match.end():].strip(" :")
    return None


def _description_units(description, title, identity):
    # A bare property after a reference can still describe the previously
    # mentioned equipment. A fresh assertion with our subject restores scope.
    foreign = False
    raw = unescape(description) if "&" in description else description
    for section in _SECTIONS.split(raw):
        text = _MARKETING_TAIL.split(text_key(section), maxsplit=1)[0]
        if not text:
            continue
        if _FOREIGN.search(text) or _ACCESSORY.match(text) or _REFERENCE_START.match(text):
            foreign = True
            continue
        if (contrast := _POSITIVE_CONTRAST.search(text)) and (verb := _OWNED_VERB.search(text[:contrast.start()])):
            subject = text[:verb.start()].strip().removesuffix(" не")
            if _own_subject(subject, title, identity):
                text = f"{subject} {text[contrast.end():]}"
        owned = _owned_claim(text, title, identity, foreign=foreign)
        if owned is not None:
            foreign = False
        if not foreign and not _UNCERTAIN.search(text):
            yield text, owned


def _labeled(rule, text, *, inline=False):
    label = rule.inline_label if inline else rule.label
    if not label:
        return
    for match in label.finditer(text):
        right = _NEXT_FIELD.search(text, match.end())
        content = text[match.end():right.start() if right else len(text)]
        if rule.family not in _VERSIONS and rule.family != "form:matx":
            content = _FRAGMENTS.split(content, maxsplit=1)[0]
        for value in rule.value.finditer(content) if rule.family in _VERSIONS | {"form:matx"} else (
            (candidate,) if (candidate := rule.value.match(content)) else ()
        ):
            # Ranges and units from the next property do not support equality.
            tail = content[value.end():]
            if re.match(r"\s*(?:/|[-…]|\.\.\.)\s*[+−-]?\d", tail):
                continue
            yield value[0], text[match.start() + (1 if text[match.start():].startswith(",") else 0):
                                 match.end() + value.end()].strip()


def _text_evidence(rule, titles, units):
    pixels = rule.family in {"screen_pixels", "video_pixels"}
    for source, title in titles:
        for span in _SECTIONS.split(title):
            if (not _safe(span) or (rule.family == "luminance" and _PEAK_LUMINANCE.search(span))
                    or (pixels and _DIMENSION_TRIPLE.search(span))):
                continue
            if rule.title:
                for match in rule.value.finditer(span):
                    if rule.family in {"protocol:g722", "video:h265"} and match[0] in {"g722", "h265"}:
                        continue
                    if not pixels or _pixels(match[0]) in _BARE_PIXELS:
                        yield match[0], source, match[0]
            if rule.family in _TITLE_LABELED:
                for value, excerpt in _labeled(rule, span, inline=True):
                    yield value, source, excerpt
    for text, owned in units:
        if ((rule.family == "luminance" and _PEAK_LUMINANCE.search(text))
                or (pixels and _DIMENSION_TRIPLE.search(text))):
            continue
        for clause in (text, owned) if owned else (text,):
            for value, excerpt in _labeled(rule, clause, inline=rule.family == "shredder_security"):
                yield value, "description", excerpt
        if rule.flat:
            for fragment in _FRAGMENTS.split(text):
                match = rule.value.fullmatch(fragment.strip())
                if match and (not pixels or _pixels(match[0]) in _BARE_PIXELS):
                    yield match[0], "description", match[0]
        if rule.family in _PHRASE:
            match = rule.value.match(text)
            if match:
                yield match[0], "description", match[0]
        if owned is not None and rule.positive_claim:
            # An owned codec/protocol list, or a claim about the named part.
            # Scope stops at the first unrelated field header.
            bound = _NEXT_FIELD.split(owned, maxsplit=1)[0]
            for match in rule.value.finditer(bound):
                yield match[0], "description", match[0]
        if rule.family == "usb" and owned and (lead := _HUB_SPEC.match(owned)):
            if match := rule.value.match(owned, lead.end()):
                yield match[0], "description", owned[:match.end()]
        if rule.family == "paper_max" and owned and (match := _PAPER_RANGE.match(owned)):
            if int(match["start"]) >= int(match["end"]):
                yield match["max"], "description", match[0]
        if rule.family == "shredder_security" and (match := _SECURITY_AFTER_CODE.search(text)):
            yield match["rating"], "description", match[0]


def _keys(family, value):
    if family == "display":
        return {f"display:{value}": "yes"} if value != "tn" else {}
    if family == "disk_form":
        return {f"format:disk{'_m2' if value == 'm2' else value}": "yes"}
    if family == "video_pixels":
        return {"video:fullhd": "yes"} if value == "1920x1080" else {}
    if family == "usb":
        return {f"storage:usb{value}": "yes"}
    if family == "gddr":
        return {f"memory:gddr{value}": "yes"}
    if family == "ingress_rating":
        return {"ingress_rating": value} | {
            key: Decimal(digit) for key, digit in zip(("ingress_solid", "ingress_water"), value[2:])
            if digit.isdecimal()
        }
    return {family: value}


def _typed_extension(rule, declared):
    if rule.family not in _TYPED_EXTENSIONS:
        return set()
    values = set()
    for entry in declared:
        if not _safe(entry):
            continue
        if rule.family == "ingress_rating" and re.fullmatch(r"[0-6xх][0-9xх]", entry):
            values.add(_ip("ip" + entry))
            continue
        if rule.family == "disk_form":
            matches = (match,) if (match := rule.value.match(entry)) else ()
        else:
            matches = (match,) if (match := rule.value.fullmatch(entry)) else ()
        values.update(rule.decode(match[0]) for match in matches)
    return values


def extract_offer_metadata(
    title: str | None,
    attributes: Mapping[str, object] | None,
    description: str | None,
    *,
    identity: str | None = None,
    category: str | None = None,
    typed_values: Mapping[str, tuple[MetadataValue, ...]] | None = None,
) -> OfferMetadata:
    """Overlay missing values on catalog_values and record only text provenance.

    The category is the catalog leaf name. Pass the existing offer identity as
    an ownership hint. The result's capabilities are additional evidence for
    the existing capability set, and values use structured_facets conventions.
    """
    values = dict(catalog_values(attributes) if typed_values is None else typed_values)
    raw_title = _normalize(title or "")
    own_identity = text_key(identity)
    role = _role(raw_title, own_identity, category)
    if role is None:
        return OfferMetadata(values, frozenset(), {})

    primary, _, _ = _title_parts(raw_title, "")
    titles = [("title", primary)]
    if own_identity and own_identity != primary:
        own_identity, _, _ = _title_parts(own_identity, "")
        if own_identity != primary:
            titles.append(("identity", own_identity))
    wanted = {_field_key(name) for rule in _RULES[role] for name in rule.fields}
    if role == "monitor":
        wanted.add("типэкрана")
    fields = _raw_fields(attributes, wanted)
    typed_caps = catalog_capabilities(attributes) if role == "monitor" else ()
    units = None
    caps = set()
    provenance = {}
    for rule in _RULES[role]:
        keys = _FAMILY_KEYS.get(rule.family, (rule.family,))
        declared = [item for name in rule.fields for item in fields.get(_field_key(name), ())]
        typed_panel = rule.family == "display" and (any(cap.startswith("display:") for cap in typed_caps) or any(
            rule.value.search(item) for item in fields.get("типэкрана", ())
        ))
        if any(key in values for key in keys) or typed_panel:
            continue
        if declared:
            extensions = _typed_extension(rule, declared)
            if len(extensions) == 1:
                for key, value in _keys(rule.family, extensions.pop()).items():
                    values[key] = (value,)
            continue
        if rule.family == "disk_height_mm":
            embedded = {_number(match["height"]) for field in _DISK.fields
                        for value in fields.get(_field_key(field), ())
                        if (match := _COMPOUND_DISK_FORM.fullmatch(value))}
            if embedded:
                if len(embedded) == 1:
                    values[rule.family] = (embedded.pop(),)
                continue
        if units is None:
            units = tuple(_description_units(description or "", primary, own_identity))
        found = defaultdict(list)
        for raw, source, excerpt in _text_evidence(rule, titles, units):
            value = rule.decode(raw)
            if rule.family in _SIZE_LIMITS:
                low, high = _SIZE_LIMITS[rule.family]
                if not low <= value <= high:
                    continue
            found[value].append((source, excerpt))
        if len(found) != 1:
            continue
        raw, evidence = next(iter(found.items()))
        for key, value in _keys(rule.family, raw).items():
            if key.startswith("display:"):
                caps.add(key)
            else:
                values[key] = (value,)
            provenance[key] = tuple(MetadataEvidence(value, source, excerpt) for source, excerpt in dict.fromkeys(evidence))
    return OfferMetadata(values, frozenset(caps), provenance)
