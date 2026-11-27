"""Recognize explicit software replacement and price-comparison requests."""

import re
from dataclasses import dataclass

from .normalize import text_key


@dataclass(frozen=True, slots=True)
class SoftwareChoice:
    label: str
    category_pattern: str = ""
    title_pattern: str = ""
    question: str = ""
    seats: int | None = None


_COMPARE = re.compile(r"\b(?:аналоги?|замен\w*|вместо|альтернатив\w*|дешев\w*|бюджетн\w*)\b")
_CHEAPER = re.compile(r"\b(?:дешев\w*|бюджетн\w*)\b")
_SEATS = re.compile(r"\b(?:на|для)\s+([1-9][0-9]{0,4})\s+(?:комп\w*|пк|устройств\w*|человек|пользовател\w*|рабочи\w+\s+мест\w*)\b")
_ONE_C = r"(?:1[сc])"
_ANNUAL_WINDOWS = re.compile(r"\bне\s+(?:плати\w*|продлева\w*)\b.{0,60}\bwindows\b.{0,32}\b(?:год\w*|ежегодно)\b")
_PRICE_QUESTION = "Какую редакцию, срок и цену берём за ориентир? По снимку каталога можно подобрать варианты для сравнения."


def software_choice(query):
    query = text_key(query)
    comparison, cheaper = _COMPARE.search(query), _CHEAPER.search(query)
    seats = int(match[1]) if (match := _SEATS.search(query)) else None
    if re.search(r"\bwindows\s+(?:10|11)\b.{0,25}\b(?:для|на|под)\s+сервер\w*\b", query):
        return SoftwareChoice("Windows Server", r"^операционные системы windows$",
                              r"^(?:microsoft )?windows server [0-9]{4}\M(?!.*\m(?:cal|academic|upgrade|downgrade)\M)",
                              "Для серверной роли сравните Windows Server. Какой сценарий нужен и сколько ядер требуется лицензировать?")
    if (_ANNUAL_WINDOWS.search(query) or comparison) and re.search(r"\bwindows\b", query):
        if re.search(r"\b(?:server|сервер\w*)\b", query):
            return None
        period = r"(?=.*\mбессрочн)" if _ANNUAL_WINDOWS.search(query) else ""
        restricted = (r"(?:\mсервер\M|для серверн|техподдерж|лицензия на (?:продлени|обновлени)|инсталляционный комплект)"
                      + ("" if re.search(r"\b(?:учебн\w*|образовательн\w*|образовани\w*)\b", query)
                         else r"|для образовательн|для учебн"))
        question = ("Рассматриваете российскую ОС или нужна бессрочная Windows? "
                    "Какие программы должны работать после перехода?")
        return SoftwareChoice("Российские настольные ОС", r"^российские операционные системы",
                              rf"^{period}(?!.*(?:{restricted}))"
                              r"(?:astra linux|ред софт ред ос|ред ос|(?:basealt )?(?:альт|alt) (?:рабочая станция|workstation)|"
                              r"роса .*(?:хром|кобальт)|мсвсфера)", question)
    if comparison and re.search(r"\b(?:skype(?:\s+for\s+business)?|lync|скайп\w*)\b", query):
        return SoftwareChoice("Видеоконференции и командное общение",
                              r"^(?:программное обеспечение для онлайн общения|российская коммуникационная платформа|российское офисное по)",
                              r"^(?:trueconf server(?!.*\m(?:опци[яию]|плагин|модуль|продление)\M)|"
                              r"vk tech лицензи[яи] на по .*(?:vk work[ -]?space).*(?:команд|бизнес|корпоратив))",
                              "Нужны видеовстречи и чат? Уточните число участников и где будет работать сервис.")
    if re.search(rf"\b{_ONE_C}\b", query) and re.search(r"\bотчетност\w*\b", query) and re.search(r"\b(?:отдельно|без)\b", query):
        return SoftwareChoice("Отдельная сдача отчётности", question=
                              "Нужна сдача отчётности без платформы 1С:Предприятие или решение другого вендора? Укажите ведомства и число организаций.")
    if cheaper and re.search(rf"\b{_ONE_C}\b", query) and re.search(r"\bбухгалтер\w*\b", query):
        return SoftwareChoice("Лицензии для бухгалтерии", question=
                              "Укажите редакцию 1С, число рабочих мест и цену для сравнения. Тогда можно проверить стоимость подходящей лицензии.")
    if cheaper and re.search(r"\b(?:офис\w*|office)\b", query) and re.search(r"\b(?:microsoft|майкрософт)\b", query):
        return SoftwareChoice("Российские офисные пакеты", r"^российское офисное по",
                              r"^(?:мойофис (?:стандарт|настольн|профессион)|(?:ао .р7. )?.?р7[ -]офис.*профессион)",
                              _PRICE_QUESTION, seats)
    if cheaper and re.search(r"\bантивирус\w*\b", query) and re.search(r"\b(?:kaspersky|касперск\w*)\b", query):
        return SoftwareChoice("Антивирусы для компьютеров", r"^антивирусы для (?:дома|организаций)$",
                              r"^(?:доктор веб dr.web (?:security space|desktop security suite)|"
                              r"dr.web security space|pro32 (?:endpoint security|ultimate security|antivirus|total security))",
                              _PRICE_QUESTION, seats)
    return None
