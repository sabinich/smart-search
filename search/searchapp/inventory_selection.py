"""Compile product requests against the fields of individual hardware offers."""

import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache

from .hardware_vocabulary import reviewed_vocabulary
from .normalize import SPOKEN_NUMBERS, layout_candidates, one_edit, text_key
from .structured_facets import Condition, eligible_values


# Canonicalize both sides before tokenization. Keep revisions, connector direction
# and unit dimensions separate: e.g. VA is never compared with W.
_SPELLINGS = (
    (r"ч\s*/\s*б|черно[- ]бел\w*|монохром\w*", "mono"),
    (r"wi[ -]?fi|вай[ -]?фай", "wifi"),
    (r"гигабит\w*|gigabit(?: ethernet)?|1\s*(?:гбит/с|gbps)", "gigabit"),
    (r"двумя|двух", "2"),
    (r"четырьмя|четырех", "4"),
    (r"тремя|трех", "3"),
    (r"(?:socket\s+)?lga[ -]?(\d+)", r"lga\1"),
    (r"poe\s*(?:plus|\+)(?!\+)", "poeplus"),
    (r"(?:shuko|schuko|евророзет\w*)", "schuko"),
    (r"(?:full[ -]?hd|fhd)", "fullhd"),
    (r"usb[ -]?(?:type[ -]?)?c", "usbc"),
    (r"pci[ -]?express|pci-e", "pcie"),
    (r"дисплейпорт|display[ -]+port", "displayport"),
    (
        r"(?:операционн\w+ систем\w+|ос)\s+(?:поставим|установим)\s+сам\w*|без (?:предустановленной )?ос",
        "noos",
    ),
    (r"(?:жестк\w+\s+диск\w*|винчестер\w*)", "hdd"),
    (r"твердотельн\w+\s+накопител\w*|ссд", "ssd"),
    (r"штрих[ -]?код\w*", "штрихкод"),
    (r"бесперебойник\w*|источник\w+ бесперебойн\w+ питани\w*", "ибп"),
    (r"(?:сокет\s+|socket\s+)?am[ -]?([2-5])", r"am\1"),
    (r"sip[ -]?аккаунт\w*|sip[ -]?лини\w*", "sipaccount"),
    (r"беспроводн\w*", "wireless"),
    (r"проводн\w*", "wired"),
    (r"(?:wi[ -]?fi|wifi)[ -]+([4567]e?)", r"wifi\1"),
    (r"лини\w* sip", "sipaccount"),
    (r"подсветк\w* rgb|rgb[- ]подсветк\w*", "rgb"),
    (r"тип[ -]?с|type[ -]?c", "usbc"),
    (r"блюту[зс]", "bluetooth"),
    (r"оперативн\w+ памят\w*|оперативк\w*", "озу"),
)
_SPELLINGS = [(re.compile(r"(?<!\w)(?:" + pat + r")(?!\w)"), sub) for pat, sub in _SPELLINGS]


@lru_cache(maxsize=12000)
def canonical(text):
    text = re.sub(r"(?<=\d),(?=\d)", ".", text_key(text))
    for pat, sub in _SPELLINGS:
        text = pat.sub(sub, text)
    return text


_TOKEN = re.compile(r"[a-zа-я0-9]+(?:[./-][a-zа-я0-9]+)*\+*")
_ENDINGS = re.compile(
    r"(?:иями|ями|ами|ью|ией|ого|ему|ыми|ими|ий|ие|ей|ем|ом|ых|их|ов|ев|ам|ах|ом|ой|ый|ая|ое|ые|ую|ы|а|у|е|и|я|ь)$"
)


@lru_cache(maxsize=24000)
def stem(word):
    if len(word) >= 4 and word.isalpha() and not word.isascii():
        return _ENDINGS.sub("", word)
    return word


def terms(text):
    return frozenset(stem(w) for w in _TOKEN.findall(text))


# Class aliases identify the purchased object. A component named after "для"
# does not change the class. Further classes come directly from category names.
_CLASSES = (
    (r"сканер\w*", "сканеры|сканеры штрихкод", ""),
    (r"сканер\w*\s+штрихкод|штрихкод\s*сканер\w*", "сканеры штрихкод", ""),
    (r"тсд|терминал\w*\s+сбора\s+данных", "терминалы сбора данных", ""),
    (r"(?:сетев\w+\s+хранилищ\w*|nas)", "сетевые хранилища (nas)", ""),
    (r"кулер\w*|охлаждени\w+ процессор\w*", "системы охлаждения", "cooler"),
    (r"(?:ip[ -]?)?телефон\w*", "ip-телефоны|телефоны dect|проводные телефоны", ""),
    (r"ноут\w*|лэптоп\w*", "ноутбуки", ""),
    (r"материн\w*(?:\s+плат\w*)?", "материнские платы", ""),
    (r"шредд?ер\w*|уничтожител\w* документ\w*", "шредеры", ""),
    (r"мфу|многофункциональн\w+ устройств\w*", "принтеры и мфу", "мфу"),
    (r"карт\w+ памят\w*", "карты памяти", ""),
    (r"свитч\w*", "коммутаторы", ""),
    (r"роутер\w*|маршрутизатор\w*", "wifi роутеры|проводные роутеры|3g/lte-роутеры", ""),
    (r"внешн\w+\s+ssd", "внешние ssd", ""),
    (r"внешн\w+\s+hdd", "внешние hdd", ""),
    (r"сетев\w+ фильтр\w*", "сетевые фильтры и стабилизаторы", "filter"),
    (r"гарнитур\w*", "наушники и микрофоны", "headset"),
    (r"наушник\w*", "наушники и микрофоны", "headphones"),
    (r"(?:тонер[- ]?)?картридж\w*", "расходные материалы", "cartridge"),
    (r"точк\w+ доступ\w*", "точки доступа", ""),
    (r"сетев\w+ карт\w*", "сетевые карты", ""),
    (r"кресл\w*", "кресла и стулья", ""),
    (r"(?:внутренн\w+\s+)?ssd", "внутренние ssd (ssd)|hdd", "ssd"),
    (r"hdd", "hdd", "hdd"),
    (r"ибп|ups", "ибп (ибп)", ""),
    (r"принтер\w*", "принтеры и мфу|принтеры", "принтер"),
    (r"мыш(?:ь|и|ей|ку|к\w*)", "клавиатуры, мыши, комплекты", "мышь"),
    (r"клавиатур\w*", "клавиатуры, мыши, комплекты", "клавиатура"),
    (r"озу|модул\w+ памят\w*", "озу", ""),
    (r"(?:usb[- ]?)?(?:хаб\w*|концентратор\w*)", "usb-концентраторы", ""),
    (r"камер\w*", "ip-видеокамеры|аналоговые видеокамеры", ""),
    (r"фл[еэ]ш\w*", "флешки usb", ""),
    (r"блок\w* питани\w*|бп", "блоки питания", ""),
)
_CLASSES = [
    (re.compile(r"(?<!\w)(?:" + pat + r")(?!\w)"), names.split("|"), role) for pat, names, role in _CLASSES
]

# A quantity is bound to an owned field, using its unit and category. Entries
# without a unit require a nearby field name or its recognized shopping alias.
_UNITS = {
    "диагональ|диагональ экрана": (r'дюйм\w*|inch(?:es)?|["″”]', ""),
    "емкость диска|емкость одного модуля|объем памяти|объем установленной озу|емкость накопителя|емкость": (
        r"гб|gb|тб|tb",
        "",
    ),
    "эффективная мощность|мощность|общая мощность|нагрузка в ваттах|рассеиваемая мощность (tdp)": (
        r"вт|w|квт|kw",
        "",
    ),
    "выходная мощность": (r"ва|va|ква|kva", ""),
    "ограничение по весу": (r"кг|kg", ""),
    "яркость": (r"кд/м[²2]|нит\w*", ""),
    "время отклика": (r"мс|ms", ""),
    "объем установленного ssd": (r"гб|gb|тб|tb", r"ssd"),
    "к-воsip-аккаунтов": ("", "sipaccount"),
    "вентилятор": (r"мм|mm", r"вентилятор\w*|вентил\w*"),
    "число ядер процессора": ("", r"яд(?:ер|ра|рами|ро)"),
    "количество клавиш мыши|количество клавиш клавиатуры": ("", r"кноп\w*|клавиш\w*"),
    "количество розеток|количество выходов": ("", r"розет\w*|выход\w*"),
    "количество usb-портов": ("", r"usb[ -]?порт\w*"),
    "количество в комплекте": ("", r"модул(?:ей|я)|план(?:ки|ок)"),
    "количество батарей": ("", r"батаре[ийя]"),
    "количество конфорок": ("", r"конфор(?:ки|ок)"),
    "число каналов памяти": ("", r"канал\w* (?:памят\w*)"),
    "количество отсеков|кол-во отсеков": ("", r"отсек\w*"),
    "количество портов|количество сетевых портов": ("", r"порт(?:а|ов|ами|ы)?"),
    "дальность передачи": (r"км|km", ""),
    "длина волны лазера": (r"нм|nm", ""),
    "ширина шины памяти|разрядность шины памяти": (r"бит|bit", ""),
    "сопротивление": (r"ом|ohm", ""),
    "уровень шума": (r"дб|db", ""),
    "литография (техпроцесс)": (r"нм|nm", ""),
    "частота процессора|частота": (r"ггц|ghz", r"частот\w*"),
    "объем|объем воды": (r"литр\w*|л", ""),
    "частота памяти": (r"мгц|mhz", ""),
    "скорость вращения": (r"об/мин|rpm", ""),
    "к-во слотов памяти": ("", r"слот\w*(?: памят\w*)?"),
    "емкость аккумулятора": (r"мач|ма[·⋅]ч|mah", ""),
    "напряжение питания|номинальное выходное напряжение": (r"вольт\w*|в|v", ""),
}
_OP = {
    "хотя бы на": "ge",
    "хотя бы": "ge",
    "не меньше": "ge",
    "не менее": "ge",
    "не ниже": "ge",
    "как минимум": "ge",
    "минимум": "ge",
    "от": "ge",
    ">=": "ge",
    "≥": "ge",
    "не больше": "le",
    "не более": "le",
    "не выше": "le",
    "максимум": "le",
    "до": "le",
    "<=": "le",
    "≤": "le",
    "выше": "gt",
    "свыше": "gt",
    ">": "gt",
    "меньше": "lt",
    "ниже": "lt",
    "<": "lt",
}
_PRE = r"(?:(?P<op>" + "|".join(map(re.escape, _OP)) + r")\s*)?"
_NUM = r"(?P<n>\d+(?:\.\d+)?)"
_POST = r"(?:\s+(?:или|и)\s+(?P<post>больше|выше|меньше|ниже))?"
_SCALE = {"tb": 1000, "тб": 1000, "kw": 1000, "квт": 1000, "kva": 1000, "ква": 1000}
_RULES = []
for labels, (unit, cue) in _UNITS.items():
    quantity = _PRE + _NUM + (rf"\s*(?P<unit>{unit})" if unit else "")
    if cue:
        quantity = (
            rf"(?:(?:{cue})\s*(?:на\s+)?{quantity}|{quantity.replace('?P<', '?P<suffix_')}\s*(?:{cue}))"
        )
    _RULES.append((tuple(labels.split("|")), re.compile(r"(?<![\w.])" + quantity + _POST + r"(?![\w.])")))

_IGNORE_FIELDS = {"warning", "тип поставки", "тип продукта"}
_FIELD_WORDS = set(
    "тип вид свойства характеристики объем емкость поддержка модель формат число количество класс серия версия интерфейс интерфейсы".split()
)
_FILLER = terms(
    canonical(
        "пожалуйста хочу хотим нам мне ищем искал посмотреть покажите посоветуйте подобрать подберите нужен нужны нужно нужна хотелось ищу выбираю купить "
        "найти варианты вариант заказать цена закупка сам сама модель модели устройства устройство обязательно обязательный "
        "с обычный для под от до минимум максимум как менее больше выше меньше ниже чем хотя бы или "
        "и да на без но не в к у со из за ровно по желательно еще тоже есть будет именно только "
        "защита память памяти разъем порт подключение вентилятор socket сокет обычная розетка вход выход поддержкой поддержка памятью печатью код кодов "
        "новый офис офиса сотрудника рабочих мест для работы у нас отдел отдела склада выбираем нужна покупка который требуется нужны модели сравню сравнить наличия наличии интересует подскажите покажи каталоге какой какие какие-нибудь хочется посмотреть приобрести нашего бюджет закупаем закупки "
    )
)
_NEG = re.compile(r"\b(?:не нужны?|не нужен|не нужна|кроме|исключая|без|не)\s*$")
_ROLE_TITLE = {
    "cooler": re.compile(r"кулер|cooler|система охлаждения"),
    "filter": re.compile(r"сетев\w* фильтр"),
    "headset": re.compile(r"гарнитур|headset"),
    "headphones": re.compile(r"наушник|headphone"),
    "cartridge": re.compile(r"картридж|cartridge"),
}

_WARNING = re.compile(r"неверн|ошиб|некоррект|не соответств", re.I)
_RANGE = re.compile(
    r"\b(?:от\s+)?(\d+(?:\.\d+)?)\s*(?:до|[–—])\s*(\d+(?:\.\d+)?)\s*"
    r"(гб|gb|тб|tb|дюйм\w*|вт|va|ва|кг|мгц|мм)\b"
)


def _number(field, value):
    if field == "вентилятор":
        match = re.fullmatch(r"(\d+)\s*[xх×]\s*\1\s*(?:mm|мм)", value)
        return Decimal(match[1]) if match else None
    match = re.fullmatch(
        r"(\d+(?:\.\d+)?)\s*(гб|gb|тб|tb|kw|квт|w|вт|мм|mm|кг|kg|мгц|mhz|нм|nm|ом|ohm|л|дб|db|ггц|ghz|в|v|бит|bit)?",
        value,
    )
    return Decimal(match[1]) * _SCALE.get(match[2], 1) if match else None


def field_terms(label, value):
    words = set(terms(value))
    if value.startswith(("нет ", "без ", "не поддерж", "отсутств")):
        return set()
    if label == "поддерживаемые штрих-коды" and re.search(r"\bqr(?:-code)?\b", value):
        words.add("qr")
    if label == "протоколы wi-fi":
        words.add("wifi")
        for standard, generation in (("ac", "5"), ("ax", "6"), ("be", "7"), ("n", "4")):
            if re.search(rf"802\.11{standard}(?![a-z])", value):
                words.add("wifi" + generation)
    if re.search(r"\bsata(?:[1-3]|ii?i?)\b", value):
        words.add("sata")
    if label.startswith("разъемы ") and value.isdigit() and int(value) > 0:
        words.update(terms(label[8:]))
    if label == "форм-фактор" and (size := re.search(r'\b([23]\.5)(?:in|["″])', value)):
        words.add(size[1] + "in")
    if label in {"интерфейс", "подключение"} and re.search(r"радиоканал|bluetooth|wifi", value):
        words.add("wireless")
    return words


def warning_blocks(message, plan):
    if not message:
        return False
    if "сокет" in message:
        return bool(
            plan
            and (
                any("сокет" in fields for _, fields in plan.required)
                or any(re.fullmatch(r"(?:am|sp|lga)\d+", term) for term in plan.words)
            )
        )
    return True


@dataclass(frozen=True, slots=True)
class Item:
    oid: str
    category: str
    vendor: str
    title: frozenset
    fields: dict
    numbers: dict
    warning: str
    name: str


@dataclass(frozen=True, slots=True)
class Selection:
    scope: tuple
    vendor: str
    role: str
    numbers: tuple
    required: tuple
    excluded: tuple
    words: frozenset
    unresolved: tuple


class InventorySelection:
    def __init__(self, rows, metadata=None):
        self.items = defaultdict(list)
        self.model_families = {}
        self.categories = defaultdict(set)
        self.suppliers = set()
        self.vendors_by_category = defaultdict(set)
        self.field_vocab = defaultdict(lambda: defaultdict(set))
        self.cat_labels = defaultdict(set)
        numeric = {label for labels, _ in _RULES for label in labels}
        for row in rows:
            cat, vendor = row["category_id"], canonical(row["vendor"] or "")
            name = canonical(row["category_name"])
            self.categories[name].add(cat)
            self.suppliers.add(vendor)
            self.vendors_by_category[cat].add(vendor)
            field_map, numbers = {}, {}
            attrs = row["attributes"] or {}
            for label, entries in attrs.items():
                label = text_key(label)
                if label in _IGNORE_FIELDS or label == "быстрый выбор":
                    continue
                vals = [
                    canonical(str(x)) for x in (entries if isinstance(entries, (list, tuple)) else [entries])
                ]
                field_map[label] = frozenset(w for v in vals for w in field_terms(label, v))
                if label in numeric:
                    numbers[label] = tuple(n for v in vals if (n := _number(label, v)) is not None)
                for word in field_map[label]:
                    self.field_vocab[cat][word].add(label)
                self.cat_labels[cat].add(label)
            # Some feed entries have specifications only in their own title. Bind a
            # capacity to that object solely for single-purpose storage categories.
            if not row.get("quality_status") and canonical(row["category_name"]) in {
                "флешки usb",
                "карты памяти",
                "внутренние ssd (ssd)",
                "внешние ssd",
            }:
                label = "емкость" if "флеш" in name or "карт" in name else "емкость диска"
                title_sizes = re.findall(
                    r"(?<![\w.])(\d+(?:\.\d+)?)\s*(gb|гб|tb|тб)(?![\w/])", canonical(row["title"])
                )
                if not numbers.get(label) and len(set(title_sizes)) == 1:
                    value, unit = title_sizes[0]
                    numbers[label] = (Decimal(value) * _SCALE.get(unit, 1),)
                    self.cat_labels[cat].add(label)
            if metadata and (values := metadata.get(row["offer_id"])):
                # Preserve verified fallbacks extracted from offer-owned title and specs.
                for key, recovered in values.items():
                    if key == "shredder_security":
                        field_map.setdefault("уровень секретности", frozenset(recovered))
                    elif key == "screen_pixels":
                        field_map.setdefault("разрешение экрана", frozenset(recovered))
                for key in ("уровень секретности", "разрешение экрана"):
                    for term in field_map.get(key, ()):
                        self.field_vocab[cat][term].add(key)
                        self.cat_labels[cat].add(key)
            name = canonical(row["title"])
            if canonical(row["category_name"]) == "коммутаторы":
                match = re.search(r"^(?:коммутатор\s+)?(\d{1,3})[ -]*(?:порт(?:овый|а|ов|ы)?|ports?)\b", name)
                if match and "количество портов" not in numbers:
                    numbers["количество портов"] = (Decimal(match[1]),)
                self.cat_labels[cat].add("количество портов")
            identity = terms(name) | terms(canonical(row.get("vendor_code") or ""))
            # A notebook with a different CPU, RAM or colour can share a chassis
            # model. Only split at an explicit processor specification after the brand.
            if canonical(row["category_name"]) == "ноутбуки" and vendor and vendor in name:
                model = re.split(
                    r"\s+(?:intel|amd|qualcomm|apple\s+m\d)\b", name.split(vendor, 1)[1], maxsplit=1
                )
                if len(model) == 2 and re.search(r"\d", model[0]) and len(model[0].split()) >= 2:
                    self.model_families[row["offer_id"]] = vendor + ":" + model[0].strip()
            if canonical(row["category_name"]) == "принтеры и мфу":
                models = attrs.get("Модель принтера", [])
                if len(models) == 1 and re.search(r"\d", models[0]):
                    self.model_families[row["offer_id"]] = vendor + ":" + canonical(models[0])
            self.items[cat].append(
                Item(
                    row["offer_id"],
                    cat,
                    vendor,
                    identity,
                    field_map,
                    numbers,
                    " ".join(v for v in attrs.get("Warning", []) if _WARNING.search(v)).casefold(),
                    name,
                )
            )
        self.suppliers.discard("")
        self.category_phrases = [
            (tuple(stem(w) for w in _TOKEN.findall(name)), scope) for name, scope in self.categories.items()
        ]

        categories, _ = reviewed_vocabulary()
        for name, aliases in categories.items():
            scope = self.categories.get(canonical(name))
            if scope:
                self.category_phrases.extend(
                    (tuple(stem(w) for w in _TOKEN.findall(canonical(alias))), scope) for alias in aliases
                )

    def _class(self, text):
        # Strip only organizational scene-setting before identifying a purchased object.
        prefix = re.match(r"^(?:для|в)\s+(?:отдел\w*|склад\w*|офис\w*|компани\w*|организаци\w*)[,: ]+", text)
        offset = prefix.end() if prefix else 0
        head = re.split(r"\b(?:для|совместим\w* с|кроме|вместо)\b", text[offset:], maxsplit=1)[0]
        matches = []
        for pattern, names, role in _CLASSES:
            if match := pattern.search(head):
                scope = {cid for name in names for cid in self.categories.get(name, ())}
                if scope:
                    matches.append((match.start(), -len(match[0]), 0, match.span(), scope, role))
        query_tokens = list(_TOKEN.finditer(head))
        for phrase, scope in self.category_phrases:
            if not phrase or len(phrase) > len(query_tokens):
                continue
            for i in range(len(query_tokens) - len(phrase) + 1):
                group = query_tokens[i : i + len(phrase)]
                if tuple(stem(w[0]) for w in group) == phrase:
                    span = (group[0].start(), group[-1].end())
                    matches.append((span[0], span[0] - span[1], 1, span, scope, ""))
                    break
        if not matches:
            return None
        span, scope, role = min(matches, key=lambda m: m[:3])[3:]
        return (span[0] + offset, span[1] + offset), scope, role

    def plan(self, query, *, vendor_filter=None):
        text = canonical(query)
        category = self._class(text)
        if not category:
            return None
        span, scope, role = category
        # A mentioned component brand is not necessarily the manufacturer of the purchased item.
        vendors = set.union(*(self.vendors_by_category[c] for c in scope)) - {""}
        named = sorted(
            (v for v in vendors if re.search(r"(?<![\w-])" + re.escape(v) + r"(?![\w-])", text)),
            key=len,
            reverse=True,
        )
        if not named:
            # Correct only a unique catalogue brand in the already identified class.
            repairs = set()
            for token in _TOKEN.findall(text):
                if len(token) < 5 or not token.isalpha():
                    continue
                alternatives = {c.query for c in layout_candidates(token)}
                for v in vendors:
                    if v in alternatives or (v.isascii() and token.isascii() and one_edit(token, v)):
                        repairs.add((token, v))
            if len(repairs) == 1:
                typo, corrected = repairs.pop()
                return self.plan(re.sub(r"(?<!\w)" + re.escape(typo) + r"(?!\w)", corrected, text))
        if named and any(v not in named[0].split() for v in named[1:]):
            return None
        vendor = named[0] if named else ""
        if re.search(r"\b(?:аналог\w*|вместо|замен\w*)\b", text) or (
            vendor and _NEG.search(text[: text.index(vendor)])
        ):
            return None
        remainder = text[: span[0]] + " " + text[span[1] :]
        if vendor:
            remainder = re.sub(r"(?<![\w-])" + re.escape(vendor) + r"(?![\w-])", " ", remainder)
        elif isinstance(vendor_filter, str):
            vendor = canonical(vendor_filter)
        remainder = _RANGE.sub(r"от \1 \3 до \2 \3", remainder)
        remainder = re.sub(
            r"\b(?:" + "|".join(sorted(SPOKEN_NUMBERS, key=len, reverse=True)) + r")\b",
            lambda m: str(SPOKEN_NUMBERS[m[0]]),
            remainder,
        )
        labels = set.union(*(self.cat_labels[c] for c in scope))
        quantities, spans = [], []
        for keys, pattern in _RULES:
            fields = [key for key in keys if key in labels]
            for match in pattern.finditer(remainder):
                if not fields:
                    continue
                data = match.groupdict()
                val = data.get("n") or data.get("suffix_n")
                unit = data.get("unit") or data.get("suffix_unit")
                op = _OP.get(data.get("op") or data.get("suffix_op"), "eq")
                if post := data.get("post"):
                    op = "ge" if post in {"больше", "выше"} else "le"
                if op == "eq" and _NEG.search(remainder[: match.start()]):
                    op = "ne"
                quantities.append((tuple(fields), op, Decimal(val) * _SCALE.get(unit, 1), match.span()))
                spans.append(match.span())
        # A qualified SSD capacity owns its unit even if the laptop also has RAM.
        quantities = [
            q
            for q in quantities
            if not any(s < q[3][0] and e >= q[3][1] or s <= q[3][0] and e > q[3][1] for s, e in spans)
        ]
        chars = list(remainder)
        for start, end in spans:
            chars[start:end] = " " * (end - start)
        rest = "".join(chars)
        if role in {"ssd", "hdd"}:
            rest = re.sub(r'(?<![\w.])([23]\.5)(?:\s*(?:дюйм\w*|["″]|in))?(?![\w.])', r"\1in", rest)
        elif "диагональ" in labels:

            def diagonal(m):
                quantities.append((("диагональ",), "eq", Decimal(m[0]), m.span()))
                return " "

            rest = re.sub(r"(?<![\w.])\d{2}\.\d(?![\w.]|\s*(?:гц|мс|мгц))", diagonal, rest)
        # Simple commercial text is already interpreted and enforced by search_parameters.
        rest = re.sub(r"\b(?:до|от|дешевле|дороже)\s+\d[\d .,]*\s*(?:тыс\w*\.?\s*)?(?:руб\w*|₽)", " ", rest)
        required, excluded, unknown = [], [], []
        query_terms = terms(rest)
        if re.search(r"\b(?:или|либо)\b(?!\s+(?:выше|ниже|больше|меньше)\b)", rest):
            return None

        known_labels = {w for label in labels for w in terms(canonical(label))}
        for token in _TOKEN.finditer(rest):
            word = stem(token[0])
            fields = set().union(*(self.field_vocab[c].get(word, ()) for c in scope))
            if word == "windows" and _NEG.search(rest[: token.start()]):
                fields = {"операционная система"}
            if word == "schuko":
                fields = (
                    {"выходной разъем", "розетки"}
                    if not re.search(r"вход\w*\s*$", rest[: token.start()])
                    else {"вход питания"}
                )
            if word in {"2d-код", "2d-кодов", "1d-код", "1d-кодов"}:
                word = word[:2]
                fields = {"поддерживаемые штрих-коды"}
            if word in _FILLER or word in _FIELD_WORDS:
                continue
            if fields:
                negative = _NEG.search(rest[: token.start()]) or re.match(
                    r"\s+не (?:нуж\w*|требуется)\b", rest[token.end() :]
                )
                target = excluded if negative else required
                target.append((word, tuple(sorted(fields))))
            elif word not in known_labels:
                unknown.append(word)
        if not vendor and (unknown or not (required or excluded or quantities)):
            return None
        return Selection(
            tuple(sorted(scope)),
            vendor,
            role,
            tuple(q[:3] for q in quantities),
            tuple(required),
            tuple(excluded),
            query_terms,
            tuple(unknown),
        )

    def rank(self, plan, *, weights=(1, 0, 0)):
        found = []
        for cid in plan.scope:
            for item in self.items[cid]:
                if (plan.vendor and item.vendor != plan.vendor) or warning_blocks(item.warning, plan):
                    continue
                if plan.role in _ROLE_TITLE:
                    if not _ROLE_TITLE[plan.role].search(item.name):
                        continue
                elif plan.role and stem(plan.role) not in item.fields.get(
                    "тип устройства", item.fields.get("тип", ())
                ):
                    continue
                active = item.numbers.get("эффективная мощность")
                apparent = item.numbers.get("выходная мощность")
                if (
                    active
                    and apparent
                    and max(active) > max(apparent)
                    and any(
                        "эффективная мощность" in fields or "выходная мощность" in fields
                        for fields, _, _ in plan.numbers
                    )
                ):
                    continue
                if any(not self._quantity_matches(item, fields, op, n) for fields, op, n in plan.numbers):
                    continue
                if any(
                    not any(word in item.fields.get(k, ()) for k in fields) for word, fields in plan.required
                ):
                    continue
                if any(
                    not any(k in item.fields for k in fields)
                    or any(word in item.fields.get(k, ()) for k in fields)
                    for word, fields in plan.excluded
                ):
                    continue
                if any(word not in item.title for word in plan.unresolved):
                    continue
                overlap = plan.words & item.title
                score = (
                    weights[0] * len(overlap)
                    + weights[1] * sum(len(w) for w in overlap) / 12
                    + weights[2] * min(len(item.fields), 32)
                )
                found.append((-score, item.oid))
        return [oid for _, oid in sorted(found)]

    @staticmethod
    def _quantity_matches(item, fields, op, n):
        if op == "ne":
            values = [v for field in fields for v in item.numbers.get(field, ())]
            return bool(values) and n not in values
        return any(eligible_values(item.numbers, (Condition(key, op, n),)) for key in fields)
