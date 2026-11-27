from decimal import Decimal
import re


# Canonical dimensions and multipliers. VA, watts, transfer rates and storage capacity stay separate.
_SCALES = {
    "length": {"мм": "1", "см": "10", "м": "1000", "км": "1000000", "нм": ".000001"},
    "frequency": {"гц": "1", "кгц": "1000", "мгц": "1000000", "ггц": "1000000000"},
    "power": {"вт": "1", "квт": "1000"},
    "apparent_power": {"ва": "1", "ква": "1000"},
    "mass": {"г": "1", "кг": "1000"},
    "volume": {"мл": "1", "л": "1000"},
    "storage": {"мб": "1", "гб": "1000", "тб": "1000000"},
    "binary_storage": {"гиб": "1", "тиб": "1024"},
    "time": {"мс": "1", "сек": "1000"},
    "inches": {"дюйм": "1"},
    "brightness": {"кд/м²": "1"},
    "rate": {"мбит/с": "1", "гбит/с": "1000"},
    "charge": {"мач": "1"},
    "ratio": {"%": "1"},
}
_ALIASES = {
    "mm": "мм",
    "cm": "см",
    "сантиметров": "см",
    "сантиметра": "см",
    "метра": "м",
    "метров": "м",
    "миллиметров": "мм",
    "миллиметра": "мм",
    "m": "м",
    "km": "км",
    "nm": "нм",
    "hz": "гц",
    "khz": "кгц",
    "mhz": "мгц",
    "ghz": "ггц",
    "w": "вт",
    "ватт": "вт",
    "ватта": "вт",
    "ваттами": "вт",
    "kw": "квт",
    "va": "ва",
    "kva": "ква",
    "kg": "кг",
    "g": "г",
    "ml": "мл",
    "l": "л",
    "литра": "л",
    "литров": "л",
    "gb": "гб",
    "tb": "тб",
    "mb": "мб",
    "gib": "гиб",
    "tib": "тиб",
    "ms": "мс",
    "миллисекунды": "мс",
    "миллисекунд": "мс",
    "секунды": "сек",
    "дюйма": "дюйм",
    "дюймов": "дюйм",
    "inch": "дюйм",
    "″": "дюйм",
    "кд/м2": "кд/м²",
    "мбит/сек": "мбит/с",
    "гбит/сек": "гбит/с",
    "gbps": "гбит/с",
    "мaч": "мач",
    "ма·ч": "мач",
}
_UNITS = {u: (dim, Decimal(scale)) for dim, units in _SCALES.items() for u, scale in units.items()}
_UNITS.update({a: _UNITS[u] for a, u in _ALIASES.items()})
_OPERATOR = {
    "от": "min",
    "минимум": "min",
    "не менее": "min",
    "не ниже": "min",
    "не меньше": "min",
    "хотя бы с": "min",
    "хотя бы": "min",
    "до": "max",
    "максимум": "max",
    "не более": "max",
    "не выше": "max",
    "не больше": "max",
}
_PATTERN = re.compile(
    r"(?<![\w.−-])(?:(?P<op>" + "|".join(_OPERATOR) + r")\s+)?(?P<n>\d+(?:[.,]\d+)?)\s*"
    r"(?P<unit>" + "|".join(sorted(map(re.escape, _UNITS), key=len, reverse=True)) + r")(?!\w)",
    re.I,
)


def _value(match):
    dim, factor = _UNITS[match["unit"].lower()]
    return dim, Decimal(match["n"].replace(",", ".")) * factor


def measurement(text):
    # Spaces can appear between the components of a compound unit after tokenization.
    text = re.sub(r"\s*/\s*", "/", text.lower()).replace("м ²", "м²").replace("ма · ч", "ма·ч").strip()
    match = _PATTERN.fullmatch(text)
    return _value(match) if match else None


def unit_name(text):
    text = text.lower().strip()
    return _ALIASES.get(text, text)


def measurements(text):
    for match in _PATTERN.finditer(text):
        dim, amount = _value(match)
        yield match, dim, amount, _OPERATOR.get(match["op"], "eq")
