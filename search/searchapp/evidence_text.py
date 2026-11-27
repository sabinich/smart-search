"""Index compact product specifications and compare quantities with their local units."""

from collections import defaultdict
from functools import lru_cache
import re

# Canonical terms here have the same purchasing meaning on both sides of the
# comparison. Preserve a separate token for an optional item or a negated feature.
_VARIANTS = (
    (
        r"(?:отстегива\w*|отсоединя\w*|съемн\w*|модульн\w*) кабел\w*|модульн\w+ подключени\w* кабел\w*",
        "modularcabling",
    ),
    (r"переносн\w*|портативн\w*|portable", "portable"),
    (r"(?:регулировк\w*|регулируем\w*) (?:скорост\w*|(?:числ\w* )?оборот\w*)", "variablespeed"),
    (r"(?:настройк\w*|регулировк\w*) громкост\w*", "volumecontrol"),
    (r"веб[ -]?камер\w*|камер\w* для видеосвязи|web[ -]?cam(?:era)?", "webcam"),
    (
        r"пауэрбанк\w*|повербанк\w*|power[ -]?bank|мобильн\w+ аккумулятор\w*|внешн\w+ аккумулятор\w*",
        "powerbank",
    ),
    (r"беспров\.?зар\.?|wireless charg(?:e|ing)|wireless зарядк\w*", "wirelesscharge"),
    (r"4[кk]|3840\s*[×xх]\s*2160|ultra[ -]?hd|uhd", "uhd"),
    (r"1920\s*[×xх]\s*1080|1080p", "fullhd"),
    (r"2560\s*[×xх]\s*1440|1440p|wqhd", "qhd"),
    (r"[pр](-| )?([1-7])(?=\b)", lambda m: "pclass" + m[2]),
    (
        r"(pcie|pci-e)\s*(?:gen\s*)?(\d)(?:\.0)?|(?:pcie|pci-e) четверт\w+ поколени\w*",
        lambda m: "pcie pciegen" + (m[2] or "4"),
    ),
    (r"ноутбучн\w*|лэптоп\w*|laptops?|notebooks?", "ноутбук"),
    (r"(?:мфу|многофункциональн\w+ устройств\w*)", "мфу"),
    (r"светодиодн\w+ подсветк\w*|led[ -]?подсветк\w*", "ledbacklight"),
    (r"двусторонн\w+ печат\w*|дуплекс\w*|duplex", "duplex"),
    (r"радиоканал|wireless|беспроводн\w*", "wireless"),
    (r"лазерн\w*|laser", "лазерный"),
    (r"струйн\w*|inkjet", "струйный"),
    (r"(?:802\.3at|poeplus)", "poeplus"),
    (r"аналогов\w+ vga", "vga"),
    (r"копи(?:й|и|рование|ровать)|копир\w*|ксерокс\w*", "copier"),
    (r"печат(?:ать|и|ь)|printer", "печать"),
    (r"ip[ -]?(?:камер\w*)|ip[ -]?(?:регистратор\w*)|nvr", "ipvideo"),
    (r"rj[ -]?45", "rj45"),
    (r"rs[ -]?232|com[ -]?порт", "rs232"),
    (r"mini[ -]?tower|midi[ -]?tower|full[ -]?tower", lambda m: re.sub("[ -]", "", m[0])),
    (r"автопода\w*|автоматическ\w+ подач\w*|автоподат\w*|дапд|adf", "adf"),
    (r"термо(?:трансфер\w*|перенос\w*)|thermal transfer", "thermaltransfer"),
    (r"красящ\w+ лент\w*", "thermaltransfer"),
    (r"акб|аккумулятор\w*", "battery"),
    (r"юан\w*|cny|rmb", "cny"),
    (r"доллар\w*|usd", "usd"),
    (r"евро|eur", "eur"),
    (r"одно-?модов\w*|single[ -]?mode", "singlemode"),
    (r"много-?модов\w*|multi[ -]?mode", "multimode"),
    (r"влагозащи\w*|водозащи\w*|пролит\w+ вод\w*|spill[ -]?resistan\w*", "spillproof"),
    (r"водянк\w*|водян\w+ охлаждени\w*|жидкостн\w+ охлаждени\w*|сжо|aio", "liquidcooling"),
    (r"радиотелефон\w*|\bdect\b", "dect"),
    (r"автоответчи\w*|answering machine", "answerphone"),
    (r"тр[еи]х?диапазон\w*|(?:3|три) диапазон\w*|tri[ -]?band", "triband"),
    (r"двухдиапазон\w*|(?:2|два) диапазон\w*|dual[ -]?band", "dualband"),
    (
        r"usb\s*([23])(?:\.\d+)?",
        lambda m: (
            "usbgen" + m[1] + (" usbversion" + m[0].split(".")[-1] + "gen" + m[1] if "." in m[0] else "")
        ),
    ),
    (r"\b[аa]([0-6])\b", r"a\1"),
    (r"(?:сокет|socket)\s+(am|sp|lga)[ -]?(\d+)", r"\1\2"),
    (r"(?:usb[ -]?)?type[ -]?c|юсб[ -]?с", "usbc"),
    (r"чист\w+ синусоид\w*|правильн\w+ синусоид\w*", "puresine"),
    (r"(?:систем\w* |отдел\w* )?для сервер\w*|серверн\w*", "server"),
)
_VARIANTS = tuple((re.compile(r"(?<!\w)(?:" + p + r")(?!\w)"), v) for p, v in _VARIANTS)
_UNITS = {
    "gbps": r"(?:гбит(?:/с)?|gbps|gbit/s|gbe|g(?=\s*(?:ethernet|nic|sfp))|gigabit|гигабит\w*)",
    "meters": r"(?:метр\w*|[мm](?![а-яa-z]))",
    "km": r"км|километр\w*",
    "mm": r"мм|mm|миллиметр\w*",
    "kg": r"кг|kg|килограмм\w*",
    "pages": r"лист\w*|страниц\w*",
    "contacts": r"номер(?:а|ов)?|контакт\w*|запис\w*",
    "channels": r"канал\w*",
    "ports": r"порт\w*|ports?",
    "hz": r"гц|hz",
    "gb": r"гб|gb",
    "tb": r"тб|tb",
    "w": r"вт|w|ватт\w*",
    "mah": r"мач|mah",
    "inch": r'дюйм\w*|inch(?:es)?|["″]',
    "minutes": r"минут\w*|мин\b",
    "sheets_minute": r"(?:стр|лист)\.?\s*/\s*мин",
    "kw": r"квт|kw",
    "va": r"ва|va",
    "kva": r"ква|kva",
    "mhz": r"мгц|mhz",
    "ghz": r"ггц|ghz",
    "rpm": r"об/мин|rpm",
    "mbps": r"мбит/с|mbps",
    "dpi": r"dpi|тнд",
    "bits": r"бит|bits?",
    "buttons": r"кнопк\w*|клавиш\w*",
    "handsets": r"трубк\w*",
    "sockets": r"розетк\w*",
    "packs": r"упаковк\w*",
    "cores": r"ядер|ядра|ядро|ядерн\w*",
    "slots": r"слот\w*",
    "bays": r"отсек\w*",
    "mp": r"мп|мегапиксел\w*|mp",
    "lumens": r"лм|люмен\w*|lm",
    "db": r"дб|db",
    "nm": r"нм|nm",
    "ms": r"мс|ms",
    "volts": r"вольт\w*|v",
    "mb": r"мб|mb",
    "watthour": r"вт[-⋅ч]*ч|wh",
    "liters": r"литр\w*|л",
}
_MEASURE = re.compile(
    r"(?<![\w.])(?P<n>\d+(?:[.,]\d+)?)\s*[- ]?(?:"
    + "|".join(f"(?P<{k}>{v})" for k, v in _UNITS.items())
    + r")(?!\w)"
)
_EXCLUDED = re.compile(
    r"(?:опци\w*|дополнительн\w* приобр\w*|продается отдельно|не поддерж\w*|без поддержки)\s*$"
)
_NUMBERS = {
    "один": 1,
    "одну": 1,
    "два": 2,
    "две": 2,
    "двумя": 2,
    "три": 3,
    "четыре": 4,
    "пять": 5,
    "шестью": 6,
    "шести": 6,
    "пятью": 5,
    "пяти": 5,
    "восемью": 8,
    "восьмью": 8,
    "восьми": 8,
    "семью": 7,
    "десятью": 10,
    "двойной": 2,
    "четырьмя": 4,
    "шесть": 6,
    "семь": 7,
    "восемь": 8,
    "десять": 10,
    "двенадцать": 12,
}
_WORD_NUM = re.compile(r"\b(?:" + "|".join(_NUMBERS) + r")\b")


@lru_cache(maxsize=8192)
def equivalent(text):
    text = _WORD_NUM.sub(lambda m: str(_NUMBERS[m[0]]), text)
    for pat, sub in _VARIANTS:
        text = pat.sub(sub, text)
    return text


_CONVERSIONS = {
    "tb": ("gb", 1000),
    "kw": ("w", 1000),
    "kva": ("va", 1000),
    "ghz": ("mhz", 1000),
    "mbps": ("gbps", 0.001),
}


def measures(text):
    for m in _MEASURE.finditer(text):
        k = m.lastgroup
        if _EXCLUDED.search(text[max(0, m.start() - 35) : m.start()]):
            continue
        v = float(m["n"].replace(",", "."))
        if k in _CONVERSIONS:
            k, scale = _CONVERSIONS[k]
            v *= scale
        yield k, v, m.span()


def measurements(text, attrs):
    values = defaultdict(set)
    for k, n, _ in measures(text):
        values[k].add(n)
    for label, unit, scale in (
        ("длина кабеля", "meters", 0.01),
        ("дальность передачи", "km", 1),
        ("кол-во каналов", "channels", 1),
        ("допустимая нагрузка", "kg", 1),
        ("ограничение по весу", "kg", 1),
        ("частота памяти", "mhz", 1),
        ("частота процессора", "mhz", 1000),
        ("число ядер процессора", "cores", 1),
        ("к-во слотов памяти", "slots", 1),
        ("количество отсеков", "bays", 1),
        ("кол-во отсеков", "bays", 1),
        ("эффективная мощность", "w", 1),
        ("выходная мощность", "va", 1),
        ("емкость", "gb", 1),
        ("скорость вращения", "rpm", 1),
        ("ширина шины памяти", "bits", 1),
        ("яркость проектора", "lumens", 1),
        ("диагональ", "inch", 1),
        ("диагональ экрана", "inch", 1),
        ("время отклика", "ms", 1),
        ("максимальная диагональ", "inch", 1),
        ("общая мощность", "w", 1),
        ("количество клавиш мыши", "buttons", 1),
        ("количество трубок в комплекте", "handsets", 1),
        ("количество розеток", "sockets", 1),
        ("емкость диска", "gb", 1),
        ("количество портов", "ports", 1),
    ):
        for v in attrs.get(label, ()):
            if re.fullmatch(r"\d+(?:\.\d+)?", v):
                values[unit].add(float(v) * scale)
    return dict(values)
