"""Catalog facets whose values can establish a product capability."""

import re
from collections import defaultdict
from dataclasses import dataclass

from .normalize import text_key


@dataclass(frozen=True, slots=True)
class Facet:
    name: str
    fields: tuple[str, ...]
    evidence: re.Pattern
    request: re.Pattern
    context: re.Pattern


def _facet(name, fields, evidence, request, context):
    return Facet(name, tuple(fields.split("|")), re.compile(evidence), re.compile(request), re.compile(context))


_PRINT = r"\b(?:принтер\w*|мфу|печат\w*|цветопечат\w*)\b"
_POWER = r"\b(?:ибп|ups|бесперебой\w*|питан\w*|преобразовани\w*|напряжен\w*)\b"
_FIBER = r"\b(?:волок\w*|оптоволок\w*|трансивер\w*|медиаконвертер\w*|модул\w*|sfp\w*)\b"
_DISPLAY = r"\b(?:диспле\w*|монитор\w*|экран\w*|панел\w*|матриц\w*)\b"
_FACETS = (
    _facet("print:mono", "печать", r"черно-белая|монохромная",
           r"\b(?:ч[ /]?б|монохромн\w*|черно[ -]бел\w*|без цветн\w+ печат\w*)\b", _PRINT),
    _facet("print:color", "печать", r"цветная",
           r"\b(?:цветн\w+\s+(?:лазерн\w+\s+|струйн\w+\s+)?(?:печат\w*|распечат\w*|принтер\w*|мфу)|печат\w+\s+цветом)\b", _PRINT),
    _facet("print:laser", "тип принтера", r"лазерный",
           r"\bлазерн\w+\s+(?:(?:цветн\w+|монохромн\w+)\s+)?(?:принтер\w*|мфу|печат\w*)\b", _PRINT),
    _facet("print:ink", "тип принтера", r"струйный",
           r"\bструйн\w+\s+(?:принтер\w*|мфу|печат\w*)\b", _PRINT),
    _facet("ups:online", "тип ибп", r"с двойным преобразованием(?: \(online\))?|on[ -]?line",
           r"\b(?:двойн\w+\s+преобразовани\w*|online[ -]ибп|ибп\s+online)\b", _POWER),
    _facet("ups:interactive", "тип ибп", r"интерактивный(?: \(line-interactive\))?|line[ -]interactive",
           r"\b(?:линейно[ -]интерактивн\w*|line[ -]interactive)\b", _POWER),
    _facet("ups:pure_sine", "форма сигнала", r"(?:чистая|правильная|настоящая)?\s*синусоида",
           r"\b(?:чист\w+|правильн\w+|настоящ\w+)\s+синусоид\w*\b", _POWER),
    _facet("fiber:single", "тип опотволокна|тип оптоволокна|тип волокна", r"одномод[а-я]+(?: .+)?|single[ -]?mode(?: .+)?",
           r"\b(?:одномод\w*|single[ -]?mode)\b", _FIBER),
    _facet("fiber:multi", "тип опотволокна|тип оптоволокна|тип волокна", r"многомод[а-я]+(?: .+)?|multi[ -]?mode(?: .+)?",
           r"\b(?:многомод\w*|multi[ -]?mode)\b", _FIBER),
    _facet("display:ips", "тип матрицы", r"(?:tft )?(?:ips|ah-ips|nano ips)",
           r"\b(?:nano[ -])?ips\b", _DISPLAY),
    _facet("display:va", "тип матрицы", r"(?:tft )?(?:va|mva|pva)",
           r"\b(?:va|mva|pva)[ -]матриц\w*|\bматриц\w*\s+(?:va|mva|pva)\b", _DISPLAY),
    _facet("display:oled", "тип экрана|тип матрицы", r"(?:(?:qd|woled)[ -])?oled(?: .+)?",
           r"\b(?:qd[ -]?)?(?:oled|олед)\b", _DISPLAY),
    _facet("placement:rack", "размещение|способ установки", r"встраиваемый в стойку|стоечный|rack(?:mount)?",
           r"\b(?:монтир\w*|постав\w*|установ\w*|встраива\w*)\s+в\s+стойк\w*\b|\b(?:rackmount|rack[ -]mountable)\b",
           r"\b(?:ибп|ups|источник\w*\s+бесперебойн\w*\s+питани\w*)\b"),
)
_AND_CONTEXT = re.compile(r"[.!?;]")
_NEGATED = re.compile(r"\b(?:не|без|кроме|вместо)\s+(?:(?:нуж\w*|поддержк\w*|требу\w*)\s+)?$")
_POST_NEGATED = re.compile(r"\s+не\s+(?:нуж\w*|требу\w*|подход\w*)\b")

_BY_FIELD = defaultdict(list)
for _entry in _FACETS:
    for _field in _entry.fields:
        _BY_FIELD[_field].append(_entry)


def catalog_capabilities(attributes):
    found = set()
    for name, raw_values in (attributes or {}).items():
        facets = _BY_FIELD.get(text_key(name))
        if not facets:
            continue
        values = raw_values if isinstance(raw_values, (list, tuple)) else (raw_values,)
        for raw in values:
            if isinstance(raw, str):
                value = text_key(raw)
                found.update(facet.name for facet in facets if facet.evidence.fullmatch(value))
    return found


def requested_capabilities(text):
    found = set()
    for clause in _AND_CONTEXT.split(text_key(text)):
        for facet in _FACETS:
            if facet.context.search(clause):
                found.update(facet.name for match in facet.request.finditer(clause)
                             if not _NEGATED.search(clause[:match.start()])
                             and not _POST_NEGATED.match(clause, match.end()))
    return found
