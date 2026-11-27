"""Bind a described business function to a catalog section with independent evidence."""

import re
from dataclasses import replace
from functools import lru_cache

from .normalize import one_edit, text_key, tokens
from .structured_facets import Condition
from .topics import Topic


def _profile(label, section, *evidence, kind="software", offer_title=""):
    return Topic(label, section, re.compile(""), offer_title, kind), tuple(
        tuple(re.compile(r"\b(?:" + cue + r")") for cue in group.split(" / ")) for group in evidence
    )


_LABEL_PRINTER = _profile(
    "Принтеры этикеток", "^принтеры$",
    r"печат / напечат", r"этикет / накле / стикер", r"товар / коробк / штрих[ -]?код / маркиров / склад / упаков",
    kind="hardware",
    offer_title=r"^(?=.*(?:этикет|накле|label[ -]+printer|печ[.] *(?:этик|накл)))"
                r"(?:этикеточн[[:alpha:]]+ )?(?:(?:термо[ -]?)?принтер|printer)\M",
)
_PLOTTER_PAPER = Topic(
    "Бумага для плоттеров", "^расходные материалы$", re.compile(""),
    r"^(?:бумага|paper)\M.*(?:\mрулон|[0-9]+ *(?:мм|mm) *[-xх×] *[0-9]+(?:[.,][0-9]+)? *(?:м|m)\M)",
    "hardware",
)
_NO_RECOVERY = r"(?:возможност\w*|шанс\w*)\s+(?:дальнейш\w+\s+)?восстанов\w*"
_POINT_CLOUD = r"облак[а-я]*\s+точ(?:ек|к[а-я]*)|point[ -]+cloud"
_SERVICE_DESK_CUE = r"(?:help|service)[ -]?desk|(?:сервис|хелп)[ -]?деск|itsm|итсм"
_SERVICE_DESK = _profile(
    "Service Desk", "^системы автоматизации$|^программное обеспечение для управления бизнесом$",
    r"заявк / обращени / тикет / инцидент",
    r"прием / приним / регистр / отслеж / обработ / очеред / статус / истори / полом",
    r"техподдерж / служб[а-я]*\s+поддерж / (?:в|для)\s+(?:ит|it)\b / (?:ит|it)[ -]+(?:отдел|поддерж|служб) / полом",
    offer_title=(r"^(?!.*(?:\mintegration\M|\mинтеграц|[(,] *(?:техподдерж|продлен|обновлен)))"
                 r"[^(]*(?:" + _SERVICE_DESK_CUE + r")"),
)

# These functions need a more specific offer than the surrounding scene alone
# suggests. Their section and title must independently support that function.
_SUBJECT_PROFILES = (
    _profile("Удаление информации", "^программы для очистки диска$",
             r"затер / стира / стереть / сот(?:ри|рем) / уничтож / удал(?:ить|ени|ять) / очист / wipe / erase",
             r"диск / накопител / носител / ssd\b / hdd\b / файл / данны / содержим",
             r"окончательн / безвозврат / необрат / невозможн / навсегда / полност / стереть / затер / "
             r"перед\s+(?:списан|утилиз|передач|продаж) / без\s+" + _NO_RECOVERY,
             offer_title=r"eras(?:e|ur)|wip(?:e|ing)|стирани|безвозвратн[[:alpha:]]+ удалени"),
    _profile("Вводные электронные курсы", "^обучающие программы$",
             r"курс / модул / e[ -]?learning / scorm",
             r"вводн[а-я]*\s+(?:инструктаж|обучени|курс) / онбординг / onboarding / "
             r"(?:адаптаци|инструктаж|обучени)[а-я]*\s+нов[а-я]*\s+(?:работник|сотрудник)",
             offer_title=r"\mкурс[[:alpha:]]*.*(?:вводн[[:alpha:]]+ инструктаж|онбординг|onboarding|"
                         r"адаптаци[[:alpha:]]* (?:нов[[:alpha:]]+ )?сотрудник)"),
    _profile("Раскрой мебельных плит", "^программы для мебельного производства$",
             r"раскро / раскраив / nesting",
             r"плит / панел / л?дсп\b / мдф\b / mdf\b / мебел / листов[а-я]*\s+материал",
             offer_title=r"\mраскро|\mnesting\M|\mbcut\M"),
    _profile("Обработка облаков точек", "^лазерное сканирование$|^инфраструктура: изыскания, генплан, транспорт$",
             _POINT_CLOUD,
             r"обработ / фильтр / отфильтр / классифиц / сши / выравнив / редакт / сегмент / "
             r"софт / по\b / программ / лицензи",
             offer_title=_POINT_CLOUD),
    _SERVICE_DESK,
    _profile("Платформы для вебинаров", "^программное обеспечение для онлайн общения$|^по для ip-телефонии$",
             r"вебинар / webin[aа]r",
             r"сервис / платформ / модул / по\b / лицензи / организ / провод / провед / трансляц / зрител / тариф",
             offer_title=r"\m(?:вебинар|webin[aа]r)"),
    _profile("Инвентаризация с RFID", "^складские программы$",
             r"rfid\b / рфид\b / радиочастотн[а-я]*\s+(?:метк|идентифик)",
             r"инвентар / пересчет / пересчит / учет[а-я]*\s+(?:имуществ|товар|остатк|запас|актив)",
             offer_title=r"^(?=.*\m(?:rfid|рфид)\M).*\m(?:invent(?:ory)?\M|инвентар)"),
    _profile("Резервное копирование виртуальных машин", "^программное обеспечение для резервного копирования$",
             r"резервн[а-я]*\s+коп / б[эе]кап / backup",
             r"виртуальн[а-я]*\s+машин / виртуалк / вм\b / vms?\b / virtual[ -]+machine / vmware\b",
             offer_title=r"\m(?:вм|vms?|vmware)\M|\mвиртуальн[[:alpha:]]+ машин|\mvirtual[ -]+machine"),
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
             r"комплектаци / желез / установлен[а-я]*\s+по\b / состав / конфигураци / "
             r"где\s+(?:какой|какие|стоят|стоить|стоит) / (?:какой|какие)\s+компьютер\w*\s+(?:где|стоит)"),
    _profile("Удалённое управление компьютерами", "^российские решения удаленного доступа|^другие решения удаленного доступа",
             r"подключ / управл / показать / видеть / помощ",
             r"рабочи[а-я]*\s+стол / экран / компьюте / пк\b",
             r"удален / филиал / сотрудник / обращени / демонстрац"),
    _profile("ПО для видеонаблюдения", "^по для видеонаблюдения$",
             r"камер / видеопоток",
             r"смотреть / смотре / просмотр / видеть / отображ / трансляци",
             r"запис / архив / воспроизвод / предыдущ"),
    _profile("Резервное копирование", "^программное обеспечение для резервного копирования$",
             r"копи[рйия] / резервн / бэкап / бекап",
             r"данны / файл / документ / диск / станц",
             r"заранее / регулярно / по\s+расписанию / после\s+сбоя / востанов / восстанов",
             offer_title=r"резервн[[:alpha:]]+ копи|б[эе]кап|backup"),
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
    _profile("Видеосвязь для команд", "^программное обеспечение для онлайн общения$|^видеоконференцсвязь$",
             r"видеовстреч / видеоконференц / видеозвон / видео[ -]связ / созванив / видеосовещ",
             r"удален / офис / команд / сотрудн / коллег / переговор / участник / конференц"),
    _profile("Складской учёт", "^складские программы$",
             r"склад / запас / товарн",
             r"поступлен / приход / приемк / списан / движение",
             r"остат / перемещ / списан / отгруз / учет",
             offer_title=r"\mwms\M|\m(?:склад|складской|складские)\M"),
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
    _LABEL_PRINTER,
    _profile("ИБП для рабочего места", r"^ибп(?: |$)",
             r"электрич / питани / свет\b / напряжени",
             r"отключ / выруба / выключ / гасн / обесточ / пропада / пропадет",
             r"рабоч[а-я]*\s+пк / компьюте / системн[а-я]*\s+блок",
             r"сохран / заверш / корректн / приземл",
             kind="hardware", offer_title=r"^ибп|\mups\M"),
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
_OBJECT_START = (
    r"(?P<request>^|\b(?:нуж\w*|ищ\w*|хоч\w*|хотим|закаж\w*|заказать|подбер\w*|"
    r"подбир\w*|выбира\w*|куп(?:ить|им|лю)|покупа\w*|приобрести|возьм\w*|какую|какие)\b[\s:,-]+)"
)
_OBJECT_MODIFIERS = r"(?:[а-я]{3,}(?:ый|ий|ой|ая|яя|ое|ее|ую|юю|ые|ие|ых|их)\s+){0,3}"
_REQUESTED_DEVICE = re.compile(
    _OBJECT_START + r"(?P<subject>" + _OBJECT_MODIFIERS +
    r"(?:(?:rfid|рфид|3d|3д)[ -]+)?"
    r"(?:(?:ноутбук|компьютер|сервер|(?:термо[ -]?)?принтер|сканер|плоттер|шредер|"
    r"видеокарт|монитор|считывател|станок|станк)\w*|пил[ауые]|железо|пк|оборудовани[ея]|плата|мфу|mfp))\b"
)
_CURRENT_DEVICE = re.compile(
    r"^[^.!?;,]{0,80}\b(?:уже|стоит|стоят|работает|работают|размещен\w*|подключен\w*|"
    r"выруба\w*|выключа\w*|отключа\w*|сломал\w*)\b"
)
_LABEL_PRINTER_HEAD = re.compile(
    _OBJECT_MODIFIERS + r"(?:этикеточн\w+\s+(?:термо[ -]?)?принтер\w*|"
    r"(?:термо[ -]?)?принтер\w*\s+(?:для\s+)?(?:печати\s+)?(?:этикет\w*|накле\w*|стикер\w*))\b"
)
_REQUESTED_SUPPLY = re.compile(
    _OBJECT_START + _OBJECT_MODIFIERS +
    r"(?:(?P<paper>рулон[ы]?\s+бумаги|бумаг[ау])|рулон\w*|этикетк\w*|этикеток|накле(?:йк\w*|ек)|"
    r"картридж\w*|расходник\w*)\b"
)
_PAPER_SIZE = re.compile(r"\b[aа]([0-6])\b([+]?)")
_PLOTTER_CONTEXT = re.compile(r"\b(?:плоттер|широкоформат|инженерн\w*\s+чертеж)")
_SUBJECT_END = re.compile(r"[!?;,]|\.(?=\s|$)")
_EXPLICIT = re.compile(
    r"\b(?:без(?!\s+" + _NO_RECOVERY + r")|кроме|"
    r"вместо(?!\s+(?:склейк|ручн|перепис)[а-я]*\b)|исключ(?:ая|ить)|совместим\w*|"
    r"не\s+(?:нуж\w*|ищ\w*|хоч\w*|для|под))\b"
)
_BUYER_TASK = re.compile(
    r"\b(?:нуж\w*|надо|ищ\w*|хоч\w*|хотим|куп\w*|чем|как|подб\w*|выбр\w*|како\w*|треб\w*|должн\w*)\b"
)
_HANDHELD = re.compile(r"\b(?:ручн\w*|карманн\w*|переносн\w*)\s+(?:прибор\w*|терминал\w*|устройств\w*)")
_SOFTWARE = re.compile(r"\b(?:программ\w*|софт|приложени\w*|утилит\w*|по)\s+(?:для|котор\w*)")
_NAMED_SERVICE_DESK = re.compile(r"\b(?:" + _SERVICE_DESK_CUE + r")\b")
_TRUSTED_CUES = ("распознавать", "отсканировать", "документы", "согласование", "видеовстреча",
                 "видеоконференции", "маршрутизация", "координаты", "ретушировать", "оптоволокно",
                 "чертежи", "оборудование", "накопителя", "оптический", "саморезы", "штрихкоды",
                 "скачанные", "комплектация", "вредоносных", "отправлять", "сотрудники", "сотрудников",
                 "складе", "поступление", "выбрать", "видеовстрече", "фотографии", "ретушировать",
                 "оптоволокно", "сканированные", "переносном")


@lru_cache(maxsize=256)
def function_topic(query):
    text = text_key(query)
    size = len(tokens(text))
    if (not 3 <= size <= 43 or _EXPLICIT.search(text)
            or re.search(r"\d+(?:[.,]\d+)?\s*(?:гб|мб|ггц|мгц|вт|gb|tb|dpi|ppm)\b", text)):
        return None

    # Read the requested noun before using purpose words from the rest of the
    # conversation. Equipment in a later compatibility phrase is context.
    devices = [match for match in _REQUESTED_DEVICE.finditer(text)
               if match["request"] or not _CURRENT_DEVICE.match(text[match.end():])]
    supplies = list(_REQUESTED_SUPPLY.finditer(text))
    if devices:
        if not supplies and all(_LABEL_PRINTER_HEAD.match(text[match.start("subject"):]) for match in devices):
            return _LABEL_PRINTER[0]
        return None
    if supplies:
        if len(supplies) == 1 and supplies[0]["paper"]:
            return _paper_topic(text, supplies[0].end())
        return None

    spoken_goal = bool(_BUYER_TASK.search(text))
    if spoken_goal or _SOFTWARE.search(text):
        subjects = _matching_topics(text, profiles=_SUBJECT_PROFILES)
        if _NAMED_SERVICE_DESK.search(text):
            subjects.add(_SERVICE_DESK[0])
        if subjects:
            return subjects.pop() if len(subjects) == 1 else None

    if size < 5:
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
    if len(found) != 1:
        return None
    topic = next(iter(found))
    if topic.label == "Удалённое управление компьютерами" and re.search(r"\b(?:российск|отечествен|импортозамещ)", text):
        return Topic(topic.label, "^российские решения удаленного доступа", topic.cue, topic.title_pattern)
    return topic


def _matching_topics(text, *, profiles=_PROFILES, minimum_evidence=2):
    return {topic for topic, groups in profiles if len(groups) >= minimum_evidence
            and all(any(p.search(text) for p in cues) for cues in groups)}



def _paper_topic(text, subject_end):
    remainder = _SUBJECT_END.split(text[subject_end:], maxsplit=1)[0]
    formats = set(_PAPER_SIZE.findall(remainder) or _PAPER_SIZE.findall(text))
    if len(formats) > 1 or not (_PLOTTER_CONTEXT.search(text) or (formats and "рулон" in text)):
        return None
    if not formats:
        return _PLOTTER_PAPER
    size, plus = formats.pop()
    # A roll is sized exactly. A wider roll does not fit a narrower feeder.
    marker = r"[+]" if plus else r"(?![+])"
    return replace(_PLOTTER_PAPER,
                   title_pattern=rf"^(?=.*\m[aа]{size}\M{marker})" + _PLOTTER_PAPER.title_pattern[1:])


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
