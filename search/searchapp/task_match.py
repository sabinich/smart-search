"""Route requests by the requested operation and its object."""

import re
from dataclasses import dataclass

from .hardware_topics import hardware_request, hardware_subject
from .normalize import text_key
from .topics import Topic, _topic


_PARTS = re.compile(r"(?<=[.!?])\s+|(?:;|,(?!\d)|(?<!\d),)\s*|\s+(?=(?:а не|вместо того чтобы)\s+)")
_OWNED = re.compile(
    r"\b(?:уже\s+(?:есть|куп\w*|подключ\w*|смонтир\w*|работ\w*|сто\w*|пролож\w*)|"
    r"взяли|купили|закупили|поставили|развернули|подключили|имеется|имеются|имеющ\w*|"
    r"существующ\w*|на\s+руках)\b|^есть\s+"
)
_REQUEST = re.compile(
    r"\b(?:надо|нуж\w*|хот\w*|ищ\w*|требу\w*|подскаж\w*|"
    r"нужно|долж\w*|потребу\w*|планиру\w*|предсто\w*)\b"
)
_REJECTION = re.compile(
    r"^(?:а не|вместо того чтобы)\s|\b(?:не\s+(?:нуж\w*|надо|требу\w*|хот\w*|планиру\w*|подход\w*|"
    r"рассматрива\w*|будем)|нельзя|исключа\w*)\b"
)
_CHOICE = re.compile(r"\b(?:или|либо)\b(?!\s+(?:больше|меньше|выше|ниже)\b)")


def has_search_choices(query):
    return bool(_CHOICE.search(query))


@dataclass(frozen=True)
class TaskFrame:
    goal: str
    context: str
    rejected: str


def task_frames(query):
    requested, context, rejected = [], [], []
    for part in _PARTS.split(text_key(query)):
        part = part.strip(" .!?")
        if not part:
            continue
        if _REJECTION.search(part):
            rejected.append(part)
        elif not _REQUEST.search(part) and _OWNED.search(part):
            context.append(part)
        else:
            requested.append(part)
    return TaskFrame(" ".join(requested), " ".join(context), " ".join(rejected))


@dataclass(frozen=True)
class Function:
    topic: Topic
    operation: re.Pattern
    evidence: tuple[re.Pattern, ...]
    conflicts: re.Pattern | None


def _function(label, category, operation, *evidence, title="", conflicts=""):
    return Function(
        _topic(label, "^" + re.escape(text_key(category)) + "$", "", title, kind="hardware"),
        re.compile(operation), tuple(map(re.compile, evidence)), re.compile(conflicts) if conflicts else None,
    )


_NETWORK = r"\b(?:локал\w*|сет\w*|ethernet|lan|rj45|ip)\b"
_VOICE = r"\b(?:голос\w*|реч\w*|диктор\w*|диктант\w*|интервью|вокал\w*)\b"
_COMPUTER = r"\b(?:компьютер\w*|пк|ноут\w*|рабоч\w+\s+станц\w*)\b"
_PAPER = r"\b(?:бума\w*|лист\w*|распечат\w*|ведомост\w*|докумен\w*)\b"
_POWER = r"\b(?:питан\w*|электричеств\w*|электросет\w*|напряжен\w*|свет\w*)\b"
_PHONE = r"\b(?:телефон\w*|смартфон\w*|мобильн\w+\s+аппарат\w*)\b"
_OPTICS = r"\b(?:оптик\w*|волок\w*|светов\w+\s+сигнал\w*|данн\w*\s+светом)\b"
_MOBILE = r"\b(?:в\s+дорог\w*|в\s+поезд\w*|в\s+командиров\w*|на\s+выезд\w*|вне\s+офиса)\b"
_PERIPHERALS = (
    r"\b(?:клавиатур\w*|мыш\w*|перифери\w*|внешн\w+\s+диск\w*|принтер\w*)\b",
    r"\b(?:монитор\w*|экран\w*|диспле\w*|заряд\w*|питани\w*)\b",
)


# Each rule needs an affirmative operation and independent evidence about what
# it acts on. A title predicate narrows leaves with more than one product type.
_FUNCTIONS = (
    _function("Подключение периферии к ноутбуку одним кабелем", "Док-станции для ноутбуков",
              r"\b(?:подхват\w*|подключ\w*|присоедин\w*|соедин\w*|цепля\w*)\b",
              r"\b(?:ноут\w*|laptop\w*)\b",
              r"\b(?:одн\w+|единственн\w+)\s+(?:кабел\w*|провод\w*|шнур\w*|usb\w*)\b",
              *_PERIPHERALS,
              title=r"док[ -]?станц|docking station|dock station"),
    _function("Автономная подзарядка телефона", "Внешние аккумуляторы",
              r"\b(?:заряд\w*|подзаряд\w*|запита\w*|подкинуть\s+заряд)\b", _PHONE, _MOBILE,
              r"\b(?:без\s+розет\w*|розет\w+(?:\s+\w+){0,3}\s+нет|нет\s+розет\w*|внешн\w+\s+запас\w*)\b",
              title=r"\m(?:внешн[[:alpha:]]+ аккумулятор|powerbank|power bank|портативн[[:alpha:]]+ аккумулятор)"),
    _function("Проекция изображения на стену или экран", "Проекторы",
              r"\b(?:вывод\w*|вывест\w*|переда\w*|показ\w*|показы\w*|отправ\w*|проецир\w*)\b",
              r"\b(?:картин\w*|изображен\w*|презентаци\w*|слайд\w*)\b", _COMPUTER,
              r"\bна\s+(?:(?:бел\w*|проекционн\w*|пуст\w*)\s+)?(?:стен\w*|полотн\w*)\b"),
    _function("IP-телефоны", "IP-телефоны",
              r"\b(?:звон\w*|разговар\w*|номер\w*|вызов\w*)\b", _NETWORK,
              r"\b(?:аппарат\w*|трубк\w*|офис\w*|стол\w*|добавочн\w*|внутренн\w*)\b"),
    _function("Сетевые фильтры", "Сетевые фильтры и стабилизаторы",
              r"\b(?:защит\w*|убра\w*|погас\w*|гас\w*)\b",
              r"\b(?:розет\w*|гнезд\w*)\b",
              r"\b(?:импульс\w*|выброс\w*|всплеск\w*|скачк\w*|перенапряж\w*)\b",
              title=r"(сетев(ой|ые) фильтр|power (strip|surge)|surge protector)",
              conflicts=r"\b(?:поддерж\w*|сохран\w*)\s+питан\w*\s+(?:при|после)\b"),
    _function("Стабилизаторы напряжения", "Сетевые фильтры и стабилизаторы",
              r"\b(?:выравн\w*|стабилиз\w*|держ\w*|удерж\w*)\b",
              r"\b(?:напряж\w*|вольт\w*)\b", r"\b(?:просад\w*|постоян\w*|ровн\w*|отклон\w*)\b",
              title=r"стабилизатор"),
    _function("Резервное питание оборудования", "ИБП (Источники бесперебойного питания)",
              r"\b(?:сохран\w*|держ\w*|поддерж\w*|продолж\w*|переж\w*)\b", _POWER,
              r"\b(?:отключ\w*|пропада\w*|миган\w*|провал\w*|обесточ\w*)\b"),
    _function("Чехлы для смартфонов", "Чехлы для смартфонов",
              r"\b(?:закры\w*|защит\w*|предохран\w*|убереч\w*|защища\w*)\b", _PHONE,
              r"\b(?:пад\w*|паден\w*|урон\w*|удар\w*|царап\w*)\b",
              r"\b(?:угл\w*|угол\w*|корпус\w*|наклад\w*|бок\w*|задн\w*)\b",
              title=r"(чехол|клип-кейс|bumper|smartphone case)"),
    _function("Защитные стёкла для смартфонов", "Аксессуары для смартфонов",
              r"\b(?:защит\w*|закры\w*|накле\w*|предохран\w*)\b", _PHONE,
              r"\b(?:экран\w*|диспле\w*)\b", r"\b(?:царап\w*|стекл\w*|пленк\w*|трещин\w*)\b",
              title=r"(защитн.*(пленк|стекл)|screen protect)"),
    _function("Вставные оптические трансиверы", "Медиаконвертеры, трансиверы",
              r"\b(?:встав\w*|установ\w*|оснаст\w*|подключ\w*|передав\w*)\b", _OPTICS,
              r"\b(?:слот\w*|гнезд\w*|съемн\w*|сменн\w+\s+модул\w*|пуст\w+\s+порт\w*)\b",
              title=r"^(?!.*(DAC|AOC|кабель|RBFTC|медиаконвертер|media[ -]?converter)).*(\m(Q?SFP|XFP)|оптический модуль)"),
    _function("Преобразователи меди и оптоволокна", "Медиаконвертеры, трансиверы",
              r"\b(?:сое?дин\w*|перев\w*|преобраз\w*|состыков\w*)\b", _OPTICS,
              r"\b(?:мед[ни]\w*|вит\w+\s+пар\w*|rj45)\b",
              title=r"(медиаконвертер|media[ -]?converter|\mRBFTC|\mMC(110|111|112|220|221|222))"),
    _function("Микрофоны для записи речи", "Наушники и микрофоны",
              r"\b(?:запис\w*|запиш\w*|запечатл\w*|озвуч\w*)\b", _VOICE,
              rf"{_COMPUTER}|\b(?:аудио\w*|обучен\w*|ролик\w*|студ\w*|подкаст\w*)\b",
              title=r"^(?!.*(гарнитур|headset|наушник|камера)).*(\mмикрофон|\mmicrophone)",
              conflicts=r"\b(?:созвон\w*|разговор\w+\s+с\s+клиент\w*)\b"),
    _function("Садовые триммеры", "Триммеры садовые",
              r"\b(?:срез\w*|подрез\w*|скос\w*|покос\w*|кос\w*)\b",
              r"\b(?:трав\w*|газон\w*|поросл\w*)\b",
              r"\b(?:кра[йяюев]|бордюр\w*|забор\w*|вокруг|дерев\w*|угл\w*|столб\w*)\b"),
    _function("Подвесы для экранов", "Кронштейны",
              r"\b(?:повес\w*|подвес\w*|прикреп\w*|закреп\w*|монтир\w*)\b",
              r"\b(?:диспле\w*|экран\w*|телевиз\w*|монитор\w*)\b",
              r"\b(?:стен\w*|наклон\w*|vesa|потол\w*)\b"),
    _function("Сетевое хранилище общих файлов", "Сетевые хранилища (NAS)",
              r"\b(?:храни\w*|размест\w*|держ\w*|открыва\w*|складыва\w*)\b",
              r"\b(?:файл\w*|папк\w*|архив\w*)\b", _NETWORK,
              r"\b(?:общ\w*|совмест\w*|нескольк\w*|разн\w+\s+(?:кабинет\w*|компьютер\w*))\b",
              conflicts=r"\b(?:облач\w*|облако|онлайн[ -]сервис\w*)\b"),
    _function("Док-станции для рабочего места", "Док-станции для ноутбуков",
              r"\b(?:подключ\w*|соедин\w*|пере\w*ключ\w*)\b", r"\b(?:ноут\w*|лэптоп\w*)\b",
              r"\b(?:экран\w*|диспле\w*|монитор\w*)\b",
              r"\b(?:одним\s+(?:кабел\w*|движен\w*)|перифер\w*|клавиатур\w*)\b",
              title=r"(док[ -]?станц|\mdock\M)"),
    _function("Сетевое питание ноутбука", "Источники питания для ноутбуков",
              r"\b(?:подключ\w*|заря\w*|пита\w*)\b", r"\b(?:ноут\w*|лэптоп\w*)\b",
              r"\b(?:розет\w*|зарядн\w*|адаптер\w*|блок\w+\s+питан\w*)\b"),
    _function("Уничтожение бумажных документов", "Шредеры",
              r"\b(?:измельч\w*|уничтож\w*|разрез\w*|порез\w*)\b", _PAPER,
              r"\b(?:утилиз\w*|отход\w*|прочита\w*|конфиден\w*|крош\w*|списа\w*)\b"),
    _function("Оцифровка бумажных документов", "Сканеры",
              r"\b(?:оцифр\w*|преврат\w*|перевест\w*|сохран\w*|перенест\w*)\b", _PAPER,
              r"\b(?:файл\w*|цифр\w*|pdf|изображен\w*)\b"),
    _function("Термопечать на этикетках", "Принтеры",
              r"\b(?:печат\w*|напечат\w*|нанос\w*)\b",
              r"\b(?:этикет\w*|наклей\w*|стикер\w*)\b",
              r"\b(?:штрих\w*|терм\w*|рулон\w*|маркиров\w*)\b",
              title=r"^(?!.*(сканер|battery|printhead|ass[yw]|аксессуар|гайд)).*(принтер|printer|godex|iDPRT i|TSC )"),
    _function("Печать широкоформатных чертежей", "Плоттеры",
              r"\b(?:напечат\w*|печат\w*|вывест\w*|распечат\w*)\b",
              r"\b(?:чертеж\w*|схем\w*|плакат\w*|план\w*)\b",
              r"\b(?:формат\w*|рулон\w*|ширин\w*|шире|масштаб\w*|а[012])\b"),
    _function("Защитное покрытие бумаги", "Ламинаторы",
              r"\b(?:запечат\w*|покр\w*|нанест\w*|защит\w*|обкат\w*)\b", _PAPER,
              r"\b(?:пленк\w*|ламинир\w*)\b",
              r"\b(?:прозрач\w*|нагрев\w*|обе\w*\s+сторон\w*|влаг\w*|вод\w*)\b"),
    _function("Питание компонентов внутри ПК", "Блоки питания",
              r"\b(?:пит\w*|выда\w*|пода\w*|подав\w*|преобраз\w*)\b", _COMPUTER, _POWER,
              r"\b(?:плат\w*|процессор\w*|накопител\w*|диск\w*|корпус\w*)\b",
              conflicts=r"\b(?:ноут\w*|резервн\w+\s+питан\w*|сохран\w*\s+питан\w*)\b"),
    _function("Ускорение графики и рендера", "Видеокарты",
              r"\b(?:ускор\w*|обработ\w*|обрабаты\w*|вычисл\w*|отрис\w*|рендер\w*)\b",
              r"\b(?:график\w*|рендер\w*|3d|сцен\w*|изображен\w*)\b", _COMPUTER,
              r"\b(?:корпус\w*|модул\w*|детал\w*|постав\w*|встав\w*|элемент\w*)\b"),
    _function("Радиоохват на объекте", "Точки доступа",
              r"\b(?:расшир\w*|обеспеч\w*|улучш\w*|распростран\w*)\b",
              r"\b(?:сигнал\w*|покрыт\w*|охват\w*)\b",
              r"\b(?:wifi|wi-fi|вайфай|беспровод\w*)\b",
              r"\b(?:комнат\w*|зон\w*|этаж\w*|кабинет\w*|офис\w*)\b"),
    _function("Доступ в интернет через SIM", "3G/LTE-роутеры",
              r"\b(?:раздат\w*|разда\w*|подключ\w*|обеспеч\w*|выйти|выход\w*)\b",
              r"\b(?:интернет\w*|сет\w*)\b", r"\b(?:sim|сим|lte|4g|3g|сотов\w*)\b"),
    _function("Считывание кодов упаковки", "Сканеры штрихкодов",
              r"\b(?:счит\w*|распозн\w*|отскан\w*|скани\w*)\b",
              r"\b(?:этикет\w*|ценник\w*|упаков\w*|штрих\w*)\b",
              r"\b(?:код\w*|касс\w*|учет\w*|склад\w*|лазер\w*)\b"),
    _function("Электрическое закручивание крепежа", "Шуруповерты",
              r"\b(?:крут\w*|закруч\w*|заворачи\w*|заверну\w*)\b",
              r"\b(?:шуруп\w*|саморез\w*|винт\w*)\b"),
    _function("Осевой удар при сверлении бетона", "Перфораторы",
              r"\b(?:сверл\w*|пробур\w*|бур\w*|сдел\w*|дела\w*)\b",
              r"\b(?:бетон\w*|железобетон\w*|камен\w*|стен\w*)\b",
              r"\b(?:осев\w*|удар\w*|долб\w*|бур\w*)\b", r"\b(?:отверст\w*|крепеж\w*|дюбел\w*)\b"),
    _function("Подключение оптических дисков", "Оптические приводы",
              r"\b(?:читать|чита\w*|откры\w*|встав\w*|прочита\w*)\b",
              r"\b(?:диск\w*|носител\w*)\b", r"\b(?:оптич\w*|dvd|cd|blu-ray)\b"),
    _function("Резка листов по кривой", "Электролобзики",
              r"\b(?:вырез\w*|пили\w*|пропил\w*|рез\w*)\b",
              r"\b(?:фанер\w*|доск\w*|дерев\w*|панел\w*)\b",
              r"\b(?:крив\w*|фигур\w*|дуг\w*|окруж\w*|контур\w*)\b"),
    _function("Абразивная обработка поверхности", "Шлифовальные машинки",
              r"\b(?:сним\w*|сглад\w*|зачист\w*|обработ\w*|отшлиф\w*)\b",
              r"\b(?:абразив\w*|наждак\w*|наждач\w*)\b",
              r"\b(?:кромк\w*|поверхност\w*|дерев\w*|гладк\w*|слой\w*)\b"),
)


def task_matches(query):
    if not hardware_subject(query):
        return []
    frame = task_frames(query)
    search_text = f"{frame.goal} {frame.context}"
    matched = [rule for rule in _FUNCTIONS
               if rule.operation.search(frame.goal)
               and all(term.search(search_text) for term in rule.evidence)
               and not (rule.conflicts and rule.conflicts.search(frame.goal))]
    if not matched:
        return []
    most_specific = max(len(rule.evidence) for rule in matched)
    return [rule.topic for rule in matched if len(rule.evidence) == most_specific][:3]


def hardware_choice(query):
    if not has_search_choices(query):
        return ()
    parts = _CHOICE.split(task_frames(query).goal)
    if len(parts) != 2:
        return ()
    choices = []
    for item in parts:
        branch = item.strip()
        if not branch:
            return ()
        requested = f"подберите {branch}"
        matches = task_matches(requested)
        topic = matches[0] if len(matches) == 1 else hardware_request(requested)
        if not topic:
            return ()
        choices.append((topic, branch))
    return tuple(choices) if choices[0][0] != choices[1][0] else ()
