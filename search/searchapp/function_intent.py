"""Bind a described business function to a catalog section with independent evidence."""

import re
from functools import lru_cache

from .normalize import one_edit, text_key, tokens
from .topics import Topic
from .structured_facets import Condition


def _profile(label, section, *evidence, kind="software", offer_title=""):
    return Topic(label, section, re.compile(""), offer_title, kind), tuple(
        tuple(re.compile(r"\b(?:" + cue + r")") for cue in group.split(" / ")) for group in evidence
    )


_PROFILES = (
    _profile("Распознавание текста", "^программы для распознавания текста и речи$",
             r"распозна / извлеч / преобраз / превра / вытащи / ocr\b",
             r"скан / отсканир / сканирован / оцифров",
             r"текст / редактир / копирова"),
    _profile("Антивирусная защита для организаций", "^антивирусы для организаций$",
             r"защит / блокир / ловить / обнаруж / удал / сканир",
             r"вирус / зловред / вредонос / троян",
             r"организац / офис / предприяти / корпоратив / администратор / парк / рабочи"),
    _profile("Восстановление удалённых данных", "^программное обеспечение для восстановления данных$",
             r"восстанов / вернуть / верну / вытащ / доста",
             r"удали / удален / исчез / пропал",
             r"данны / файл / документ / папк / диск"),
    _profile("Учёт компьютеров", "^программное обеспечение для учета компьютеров$",
             r"учет / инвентариз / парк / реестр",
             r"компьютер / рабочи[а-я]*\s+пк / машины",
             r"комплектаци / желез / установлен[а-я]*\s+по\b / состав / конфигураци"),
    _profile("Документооборот", "^программы для документооборота$",
             r"документ / заявк / входящ",
             r"согласов / визир / маршрутиз / маршрут / движен",
             r"отдел / сотрудн / подразделен / внутренн / утвержд / этап"),
    _profile("Схемы и диаграммы", "^схемы и диаграммы$",
             r"схем / диаграм / стрелк / блок",
             r"стрелк / блок / нотаци / стад",
             r"процесс / этап / заявк / workflow",
             r"рисова / начер / нагляд / разлож / изобраз / модел / постро"),
    _profile("Почтовые клиенты", "^почтовые клиенты$",
             r"писем / письм / почт",
             r"чита / отправ / получ / вед",
             r"почтов[а-я]*\s+ящик / учетн[а-я]*\s+запис / ящик / почтов[а-я]*\s+аккаунт",
             ),
    _profile("Видеомонтаж", "^видеоредакторы$",
             r"монтаж / скле[а-я]* / обрез / вырез",
             r"ролик / видео / клип / кадр",
             r"дорожк / звук / титр / фрагмент / вид"),
    _profile("Удаление информации", "^программы для удаления информации$",
             r"уничто / стерет / сотрем / удал",
             r"файл / диск / данны / содержим",
             r"окончательн / безвозврат / невозможн / навсегда / перед[а-я]*\s+продаж"),
    _profile("Видеосвязь для команд", "^программное обеспечение для онлайн общения$|^видеоконференцсвязь$",
             r"видеовстреч / видеоконференц / видеозвон / видео[ -]связ / созванив / видеосовещ",
             r"удален / офис / команд / сотрудн / коллег / переговор / участник / конференц"),
    _profile("Складской учёт", "^складские программы$",
             r"склад / запас / товарн",
             r"поступлен / приход / приемк / списан / движение",
             r"остат / перемещ / списан / отгруз / учет"),
    _profile("Геоинформационные системы", "^геоинформационные системы",
             r"геопривяз / координат / геодан / геометр",
             r"слоя / слои / слоев / слоем / картограф / картирован",
             r"карт / гео / пространств / территор"),
    _profile("Обработка фотографий", "^программы для обработки цифрового фото$",
             r"ретуш / покадров / цветокор / цвет[а-я]*\s+снимк / убир[а-я]*\s+шум",
             r"фотограф / фото / снимк / изображени"),
    _profile("Трёхмерная графика", "^программное обеспечение для 3d графики$",
             r"рендер / модел / визуализ",
             r"объем / трехмер / 3d\b / полигон",
             r"рендер / сцен / свет / материал / текстур"),
    _profile("Медиаконвертеры", "^медиаконвертеры, трансиверы$",
             r"перевес / преобраз / конвертир",
             r"оптоволок / оптик / оптическ",
             r"вит[а-я]*\s+пар / rj45\b / медн / ethernet\b",
             kind="hardware", offer_title=r"\mмедиаконвертер|media[ -]?converter|\mmc(110cs|111cs|112cs|200cm|210cs|211cs|212cs|220l)\M"),
    _profile("Терминалы сбора данных", "^терминалы сбора данных$",
             r"штрих[ -]?код / qr\b / чита[а-я]*\s+код",
             r"ручн / перенос / карман / прибор / терминал",
             r"остат / учет / инвентар / сохран / склад / приемк",
             r"экран / локаль / сохран / остат",
             kind="hardware", offer_title=r"\m(?:терминал|тсд)\M"),
    _profile("Точки доступа", "^точки доступа$",
             r"беспровод / вай[ -]?фай / wi[ -]?fi\b",
             r"сеть / сетев / доступ / сигнал",
             r"существующ / настроен / входящ / свободн / кабел / проложен / ethernet\b",
             r"комнат / помещение / этаж / коридор / помещени / офис",
             kind="hardware", offer_title=r"\mточка доступа|access point\M"),
    _profile("Плоттеры", "^плоттеры$",
             r"печат / вывод",
             r"рулон / лист[а-я]*\s+a[01]\b / широкоформ",
             r"чертеж / плакат / схем / план",
             kind="hardware"),
    _profile("Планшетные сканеры", "^сканеры$",
             r"оцифров / сканир / копиров",
             r"лист / страниц / документ / книг / альбом",
             r"стекл / планшетн / раскры",
             kind="hardware", offer_title=r"планшет|flatbed|\m(?:perfection|canoscan)\M"),
    _profile("Шуруповёрты", "^шуруповерты$",
             r"закручи / заверну / крепи / завора",
             r"саморез / шуруп",
             r"отвертк / сборк / мебель / монтаж",
             kind="hardware", offer_title=r"шуруповерт|шуруповёрт|screwdriver"),
)
_REQUESTED_DEVICE = re.compile(
    r"(?:^|\b(?:нуж[а-я]*|ищ[а-я]*|заказ[а-я]*|подбер[а-я]*|куп[а-я]*|возьм[а-я]*)\s+)"
    r"(?:(?:нов[а-я]*|мощн[а-я]*|дешев[а-я]*|портативн[а-я]*|правильн[а-я]*|цветн[а-я]*)\s+){0,2}"
    r"(?:ноутбук[а-я]*|компьютер[а-я]*|сервер[а-я]*|принтер[а-я]*|mfp|сканер[а-я]*|"
    r"видеокарт[а-я]*|монитор[а-я]*|железо|пк|оборудование|плата|мфу)\b"
    r"(?!\s+(?:уже|стоит|стоят|работает|работают|размещен|подключен)\w*\b)"
)
_EXPLICIT = re.compile(r"\b(?:без|кроме|вместо(?!\s+(?:склейк|ручн|перепис)[а-я]*\b)|исключ(?:ая|ить)|совместим\w*|не\s+(?:нуж\w*|ищ\w*|хоч\w*|для|под))\b")
_BUYER_TASK = re.compile(r"\b(?:нуж\w*|надо|ищ\w*|хоч\w*|чем|как|подб\w*|выбр\w*|како\w*|треб\w*|должн\w*)\b")
_HANDHELD = re.compile(r"\b(?:ручн\w*|карманн\w*|переносн\w*)\s+(?:прибор\w*|терминал\w*|устройств\w*)")
_SOFTWARE = re.compile(r"\b(?:программ\w*|софт|приложени\w*|утилит\w*|по)\s+(?:для|котор\w*)")
_TRUSTED_CUES = ("распознавать", "отсканировать", "документы", "согласование", "видеовстреча",
                 "видеоконференции", "маршрутизация", "координаты", "ретушировать", "оптоволокно",
                 "чертежи", "оборудование", "накопителя", "оптический", "саморезы", "штрихкоды",
                 "скачанные", "комплектация", "вредоносных", "отправлять", "сотрудники", "сотрудников",
                 "складе", "поступление", "выбрать", "видеовстрече", "фотографии", "ретушировать",
                 "оптоволокно", "сканированные", "переносном")


@lru_cache(maxsize=256)
def function_topic(query):
    text = text_key(query)
    if not 5 <= len(tokens(text)) <= 43 or _EXPLICIT.search(text) or _REQUESTED_DEVICE.search(text):
        return None
    spoken_goal = bool(_BUYER_TASK.search(text))
    if re.search(r"\d+(?:[.,]\d+)?\s*(?:гб|мб|ггц|мгц|вт|gb|tb|dpi|ppm)\b", text):
        return None
    found = _matching_topics(text, minimum_evidence=2 if spoken_goal else 4)
    if not found and spoken_goal:
        # Treat a typo as a hint only when the rest independently proves the
        # same function. Never touch SKU, numbers, operator or platform words.
        repairs = {}
        for word in set(tokens(text)):
            if len(word) >= 7 and word.isalpha() and not word.isascii() and word not in _TRUSTED_CUES:
                proposals = [known for known in _TRUSTED_CUES if one_edit(word, known)]
                if len(proposals) == 1:
                    repairs[word] = proposals[0]
        if repairs:
            corrected = [_matching_topics(re.sub(r"\b" + re.escape(word) + r"\b", replacement, text))
                         for word, replacement in repairs.items()]
            found = {topic for match in corrected for topic in match}
    if len(found) > 1:
        if _HANDHELD.search(text):
            found = {topic for topic in found if topic.kind == "hardware"}
        elif _SOFTWARE.search(text):
            found = {topic for topic in found if topic.kind == "software"}
    return next(iter(found)) if len(found) == 1 else None


def _matching_topics(text, *, minimum_evidence=2):
    return {topic for topic, groups in _PROFILES if len(groups) >= minimum_evidence
            and all(any(p.search(text) for p in cues) for cues in groups)}



def function_requirements(topic, query):
    if topic.label != "Плоттеры":
        return ()
    text = text_key(query)
    sizes = [int(size) for size in re.findall(r"(?<!\w)[aа]([0-6])(?!\w)", text)]
    if sizes:
        # The smaller ISO number is the larger sheet. A0 equipment can also
        # print A1, but A1 evidence cannot satisfy an A0 request.
        return (Condition("paper_max", "le", f"a{min(sizes)}"),)
    return ()
