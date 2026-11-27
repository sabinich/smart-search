"""Hardware buyer cues grounded in available leaves of the local catalog."""

import re
from dataclasses import replace

from .catalog_intent import requested_text
from .normalize import text_key, tokens
from .topics import _topic, describes_task


_RELATED = (
    r"по|софт|программ\w*|приложени\w*|антивирус\w*|драйвер\w*|прошивк\w*|лицензи\w*|"
    r"ремонт\w*|аксессуар\w*|батаре\w*|аккумулятор\w*|адаптер\w*|кабел\w*|"
    r"подставк\w*|сумк\w*|чех\w*|кронштейн\w*|блок\w*\s+питани\w*|корпус\w*|"
    r"картридж\w*|тонер\w*|док[ -]?станци\w*|монитор\w*|ибп|ssd|hdd"
)


def _cue(positive, *, exclude=""):
    concept = rf"\b(?:{positive})\b"
    negated = rf"\b(?:не|без|кроме|вместо)\s+(?:[\w-]+\s+){{0,2}}{concept}"
    reference = rf"\b(?:{_RELATED})\b(?:\s+[\w-]+){{0,2}}\s+(?:для|к|под|на)\s+(?:[\w-]+\s+){{0,2}}{concept}"
    excluded = f"|{exclude}" if exclude else ""
    return rf"\A(?!.*(?:{negated}|{reference}{excluded})).*(?P<focus>{concept})"


_EXTERNAL = r"\b(?:внешн\w+|портативн\w+|external|portable)\b"
_RACK_SERVER = (
    r"rack[ -]?(?:сервер\w*|servers?)|стоечн\w+\s+сервер\w*|"
    r"сервер\w*\s+(?:для\s+(?:серверн\w+\s+)?стойк\w*|в\s+стойк\w*)"
)
_SERVER_TITLE = r"^(?:(?:rack[ -])?сервер|rack[ -]?server)( |$)"


HARDWARE_TOPICS = (
    _topic("материнские платы", r"^материнские платы$", _cue(
        r"материнск\w+\s+плат\w*|матплат\w*|материнк\w*|"
        r"плат\w*[^.;!?]{0,42}(?:сокет\w*|разъем\w*)\s+(?:am[45]|lga[ -]?\d+|sp5)",
    ), kind="hardware"),
    _topic("оперативная память", r"^оперативная память$", _cue(
        r"оперативн\w+\s+памят\w*|озу|ram\s+modules?|планк\w+\s+(?:оперативн\w+\s+)?памят\w*",
    ), kind="hardware"),
    _topic("гарнитуры", r"^наушники и микрофоны$", _cue(
        r"гарнитур\w*|headsets?|наушник\w+\s+с\s+микрофон\w*",
    ), r"гарнитур|headset|наушники с микрофоном", kind="hardware"),
    _topic("ноутбуки", r"^ноутбуки$", _cue(
        r"ноутбук\w*|ноут(?:ы|ов|у|ами)?|лэптоп\w*|laptops?|портативн\w+\s+компьютер\w*\s+для\s+командиров\w*",
    ), kind="hardware"),
    _topic("док-станции для ноутбуков", r"^док-станции для ноутбуков$", _cue(
        r"док[ -]?станци\w*|docking stations?",
        exclude=r"\b(?:ssd|hdd|накопител\w*|игров\w+\s+консол\w*)\b",
    ), kind="hardware"),
    # The dedicated workstation leaf is empty. Available systems appear under
    # desktops and rack servers, where a title check distinguishes the devices.
    _topic("рабочие станции", r"^(?:рабочие станции|десктопы|rack-серверы)$", _cue(
        r"рабочи[ех]\s+станци\w*|рабоч\w+\s+станци\w*|workstations?",
        exclude=r"\b(?:ос|windows|linux|альт)\s+(?:для\s+)?рабоч\w+\s+станци\w*\b",
    ), r"^(?:рабочая станция|workstation)( |$)", kind="hardware"),
    _topic("сетевые коммутаторы", r"^коммутаторы$", _cue(
        r"коммутатор\w*|(?:сетев\w+|управляем\w+|неуправляем\w+|ethernet|network|managed|unmanaged|poe)\s+(?:свитч\w*|switch(?:es)?)|"
        r"(?:свитч\w*|switch(?:es)?)\s+(?:(?:на\s+)?\d+\s+порт\w*|poe|ethernet)|"
        r"(?:добав\w*|увелич\w*)\s+(?:число\s+)?(?:ethernet[ -]порт\w*|порт\w*\s+ethernet)",
        exclude=r"\b(?:kvm|квм|hdmi|nintendo|клавиатур\w*)\b",
    ), kind="hardware"),
    _topic("сетевые хранилища NAS", r"^сетевые хранилища \(nas\)$", _cue(
        r"nas|сетев\w+\s+(?:хранилищ\w*|накопител\w*)",
        exclude=r"\b(?:облачн\w+|виртуальн\w+)\s+(?:сетев\w+\s+)?хранилищ\w*\b",
    ), kind="hardware"),
    _topic("источники бесперебойного питания", r"^ибп \(источники бесперебойного питания\)$", _cue(
        r"ибп|бесперебойн\w+\s+питани\w*|бесперебойник\w*|"
        r"(?:rack|battery backup|uninterruptible power supply)\s+ups|uninterruptible power suppl(?:y|ies)|"
        r"(?:ups|упс)\s+(?:для\s+\w+|\d+\s*(?:ва|вт|va|w))|"
        r"упс(?=\s+[^.!?,;]{0,92}\b(?:пк|компьютер\w*|сервер\w*|питани\w*|электричеств\w*|аккумулятор\w*)\b)",
        exclude=r"\b(?:shipping|delivery|tracking|доставк\w*|посылк\w*)\b",
    ), kind="hardware"),
    _topic("мониторы", r"^мониторы$", _cue(
        r"монитор(?:ы|а|у|ом|е|ов|ам|ами|ах)?|(?:экран\w*|диспле[йия]\w*)\s+для\s+(?:пк|компьютер\w*)|"
        r"(?:computer|desktop)\s+monitors?",
        exclude=r"\bмонитор\w*\s+(?:ресурс\w*|событи\w*|активност\w*|сети)\b",
    ), kind="hardware"),
    _topic("внутренние SSD", r"^внутренние твердотельные накопители \(ssd\)$", _cue(
        r"ssd|ссд|твердотельн\w+\s+(?:диск\w*|накопител\w*)", exclude=_EXTERNAL,
    ), kind="hardware"),
    _topic("жесткие диски", r"^жесткие диски$", _cue(
        r"hdd|жестк\w+\s+диск\w*|hard drives?", exclude=_EXTERNAL,
    ), kind="hardware"),
    _topic("внешние HDD", r"^внешние hdd$", _cue(
        r"(?:внешн\w+|портативн\w+)\s+(?:hdd|жестк\w+\s+диск\w*)|"
        r"(?:external|portable)\s+(?:hdd|hard drives?)|hdd\s+внешн\w+",
    ), kind="hardware"),
    _topic("принтеры и МФУ", r"^принтеры и мфу$", _cue(
        r"(?:фото)?принтер\w*|мфу|многофункциональн\w+\s+устройств\w+|(?:office|laser|inkjet)\s+printers?",
        exclude=r"\b(?:3d|этикет\w*|чек\w*|термопринтер\w*)\b",
    ), kind="hardware"),
    _topic("сканеры документов", r"^сканеры$", _cue(
        r"(?:документн\w+|планшетн\w+|протяжн\w+|потоков\w+)\s+сканер\w*|"
        r"сканер\w*\s+(?:для\s+)?(?:бумажн\w+\s+)?документ\w*|document scanners?|"
        r"(?:оцифров\w+|оцифровать|сканир\w*|отсканир\w*)\s+бумажн\w+\s+(?:документ\w*|договор\w+|архив\w*)",
        exclude=r"\b(?:3d|штрих[ -]?код\w*|уязвимост\w*)\b",
    ), kind="hardware"),
    _topic("сканеры штрихкодов", r"^сканеры штрихкодов$", _cue(
        r"сканер\w*\s+(?:для\s+)?штрих[ -]?код\w*|штрих[ -]?код[ -]сканер\w*|barcode scanners?",
    ), r"^(?:(?:беспроводн\w*|проводн\w*|стационарн\w*|ручн\w*|[12]d) )*"
       r"(?:сканер\w* (?:для )?штрих[ -]?код|штрих[ -]?код[ -]сканер|barcode scanner)", kind="hardware"),
    _topic("оборудование для переговорных", r"^(?:конференц-связь|спикерфоны)$", _cue(
        r"конференц[ -]телефон\w*|оборудовани\w*\s+для\s+(?:\w+\s+){0,2}переговорн\w*|"
        r"оборудовани\w*\s+для\s+(?:вкс|видеоконференц\w*)|"
        r"оснаст\w*\s+переговорн\w*\s+для\s+видео(?:встреч\w*|звонк\w*|конференц\w*)",
    ), kind="hardware"),
    _topic("спикерфоны", r"^спикерфоны$", _cue(r"спикерфон\w*|speakerphones?"), kind="hardware"),
    _topic("вебкамеры", r"^вебкамеры$", _cue(r"веб[ -]?камер\w*|webcams?"), kind="hardware"),
    _topic("стоечные серверы", r"^rack-серверы$", _cue(_RACK_SERVER), _SERVER_TITLE, kind="hardware"),
    _topic("серверы", r"^(?:rack-серверы|микросерверы)$", _cue(
        r"(?:микро)?сервер(?:ы|а|у|ов|ам|ами|ах)?|microservers?",
        exclude=rf"\b(?:{_RACK_SERVER}|серверн\w+\s+(?:по|ос)|(?:почтов\w+|игров\w+|виртуальн\w+|облачн\w+)\s+сервер\w*|"
                r"(?:поднять|развернуть|арендовать)\s+сервер\w*|сервер\w*\s+(?:windows|linux))\b",
    ), r"^(?:микросервер|microserver|(?:rack[ -])?сервер|rack[ -]?server)( |$)", kind="hardware"),
    _topic("серверные стойки", r"^стойки серверные$", _cue(
        r"серверн\w+\s+(?:стойк\w*|шкаф\w*)|(?:стойк\w*|шкаф\w*)\s+для\s+сервер\w*|"
        r"телекоммуникационн\w+\s+шкаф\w*|(?:server|network)\s+rack(?:s| cabinets?)?",
    ), kind="hardware"),
)


# Several catalog leaves contain multiple devices. Title evidence keeps a part,
# a neighboring device, or a consumable from filling those result positions.
_REQUEST_TOPICS = (
    _topic("многофункциональные принтеры (МФУ)", r"^принтеры и мфу$", _cue(
        r"мфу(?:ш\w+)?|(?:печат\w*[^.;!?]{0,18}сканир\w*|сканир\w*[^.;!?]{0,18}печат\w*)[^.;!?]{0,35}(?:одном|одним)\s+устройств\w*",
    ), r"\mмфу\M|multi[ -]?function|4[ -]в[ -]1|3[ -]в[ -]1", kind="hardware"),
    _topic("комплекты клавиатуры и мыши", r"^клавиатуры, мыши, комплекты$", _cue(
        r"(?:комплект\w*|набор\w*|пар\w*)\s+(?:из\s+)?(?:клавиатур\w*\s+(?:и|с|плюс)\s+мыш\w*|мыш\w*\s+(?:и|с|плюс)\s+клавиатур\w*)",
    ), r"\mкомплект|\mнабор|\mcombo\M", kind="hardware"),
    _topic("компьютеры-моноблоки", r"^моноблоки$", _cue(
        r"моноблок\w*|all[ -]in[ -]one|(?:экран\w*|диспле[йия]\w*)[^.;!?]{0,50}(?:одном|едином)\s+корпус\w*",
        exclude=r"\b(?:холодильн\w*|кассов\w*|смартфон\w*)\b",
    ), r"^моноблок (?!newland)|\mall[ -]in[ -]one\M", kind="hardware"),
    _topic("шредеры", r"^шредеры$", _cue(
        r"шред[д]?ер\w*|(?:уничтожител\w*|измельчител\w*)\s+(?:для\s+)?(?:бумаг\w*|документ\w*)|"
        r"(?:(?:нареза\w*|измельча\w*|уничтожа\w*)\s+(?:\w+\s+){0,2}(?:бумаг\w*|бумажн\w+\s+документ\w*))",
    ), kind="hardware"),
    _topic("настольные IP-телефоны", r"^ip-телефоны$", _cue(
        r"(?:ip|sip|voip)[ -]?(?:телефон\w*|аппарат\w*)|(?:телефон\w*|аппарат\w*)\s+(?:для\s+)?ip[ -]?телефони\w*",
    ), kind="hardware"),
    _topic("радиотелефоны DECT", r"^телефоны dect$", _cue(
        r"dect[ -]?(?:телефон\w*|трубк\w*)|(?:радиотруб\w*|телефон\w*|трубк\w*)\s+dect|"
        r"(?:радиотелефон\w*|беспроводн\w+\s+стационарн\w+\s+телефон\w*)",
    ), kind="hardware"),
    _topic("USB-концентраторы", r"^usb-концентраторы$", _cue(
        r"(?:usb|ю[сэ]б)[ -]?(?:хаб\w*|hub\w*|концентратор\w*|разветвител\w*)|разветвител\w*\s+(?:usb|юсб)",
    ), kind="hardware"),
    _topic("флеш-накопители USB", r"^флешки usb$", _cue(
        r"(?:usb[ -]?)?(?:фл[еэ]ш[ -]?(?:к\w*|накопител\w*)|flash drives?)",
    ), kind="hardware"),
    _topic("IP-видеокамеры", r"^ip-видеокамеры$", _cue(
        r"ip[ -]?(?:видео)?камер\w*|сетев\w+\s+(?:видео)?камер\w*|(?:видео)?камер\w*[^.;!?]{0,55}(?:через|по)\s+локальн\w+\s+сет\w*",
    ), kind="hardware"),
    _topic("адаптеры Wi-Fi", r"^адаптеры wi-fi$", _cue(
        r"(?:wi[ -]?fi|вай[ -]?фай)[ -]?(?:адаптер\w*|донгл\w*)|(?:адаптер\w*|донгл\w*)\s+(?:wi[ -]?fi|вай[ -]?фай)",
    ), kind="hardware"),
    _topic("роутеры 4G/LTE", r"^3g/lte-роутеры$", _cue(
        r"(?:3g|4g|lte|сотов\w+)\s+(?:роутер\w*|маршрутизатор\w*)|(?:роутер\w*|маршрутизатор\w*)\s+(?:с\s+)?(?:3g|4g|lte)",
    ), kind="hardware"),
    _topic("роутеры Wi-Fi", r"^wi-fi роутеры$", _cue(
        r"(?:wi[ -]?fi|вай[ -]?фай|беспроводн\w+)[ -]?(?:роутер\w*|маршрутизатор\w*)|"
        r"(?:разда\w*|раздав\w*)\s+(?:\w+\s+){0,2}(?:беспроводн\w+\s+(?:сет\w*|интернет\w*)|wi[ -]?fi|вай[ -]?фай)|"
        r"роутер\w*|маршрутизатор\w*",
        exclude=r"\b(?:3g|4g|lte|сотов\w*|проводно[йем]|без\s+(?:wi[ -]?fi|вай[ -]?фай))\b",
    ), kind="hardware"),
    _topic("сетевые трансиверы", r"^медиаконвертеры, трансиверы$", _cue(
        r"трансивер\w*|(?:оптическ\w+\s+)?модул\w*\s+(?:qsfp|sfp)(?:28|56)?\+?",
    ), r"\mтрансивер|\mмодул[[:alpha:]]*[ ]+(?:qsfp|sfp)", kind="hardware"),
    _topic("сетевые патч-корды", r"^(?:кабели, переходники, разъемы|кабели)$", _cue(
        r"патч[ -]?корд\w*|patch[ -]?cords?|сетев\w+\s+(?:шнур\w*|кабел\w*)[^.;!?]{0,65}(?:обоих|двух)\s+конца\w*",
    ), r"патч[ -]?корд|patch[ -]?cord", kind="hardware"),
    _topic("сетевые фильтры", r"^сетевые фильтры и стабилизаторы$", _cue(
        r"сетев\w+\s+фильтр\w*|пилот\w*[^.;!?]{0,36}(?:сет\w*|розет\w*)",
    ), r"сетев[[:alpha:]]+ фильтр|\mpilot\M", kind="hardware"),
    _topic("компьютерные видеокарты", r"^видеокарты$", _cue(
        r"видеокарт\w*|видюх\w*|видеоплат\w*|graphics cards?|(?:дискретн\w+|отдельн\w+)\s+gpu",
    ), kind="hardware"),
    _topic("корпуса для компьютеров", r"^корпуса$", _cue(
        r"корпус\w*\s+(?:под\s+сборк\w*\s+|для\s+)?(?:пк|компьютер\w*|системн\w+\s+блок\w*)",
    ), kind="hardware"),
    _topic("блоки питания для компьютеров", r"^блоки питания$", _cue(
        r"(?:блок[аиуо]?\s+питани\w*|бп|psu)\s+(?:для\s+)?(?:системн\w+\s+блок\w*|компьютер\w*|пк)|"
        r"(?:внутренн\w+|компьютерн\w+)\s+(?:бп|блок\w*\s+питани\w*)",
    ), kind="hardware"),
    _topic("мини-ПК", r"^минипк$", _cue(
        r"мини[ -]?(?:пк|pc|компьютер\w*)|неттоп\w*|nettops?",
    ), kind="hardware"),
    _topic("сетевые хранилища для общих файлов", r"^сетевые хранилища \(nas\)$", _cue(
        r"(?:устройств\w*|хранилищ\w*)\s+в\s+локальн\w+\s+сет\w*[^.;!?]{0,90}(?:файл\w*|папк\w*)|"
        r"хранилищ\w*\s+(?:для\s+)?общ\w+\s+(?:файл\w*|пап\w*)",
        exclude=r"\b(?:облак\w*|облачн\w*|виртуальн\w*)\b",
    ), kind="hardware"),
)

_TECHNOLOGY_WORDS = frozenset("""
usb type hdmi displayport ethernet ddr sodimm dimm ram ssd hdd sata nvme nas san iii
wifi lte poe sip dect voip sfp qsfp gpu cpu ups rack desktop atx itx matx bluetooth sim
iec socket microsd sdhc sdxc dvd pdf lan smb nfs vga dvi rtsp mimo mhz ghz rj45
ips oled woled qled tft va tn mva pva
ipsec pppoe gigabit hd fullhd vram iec tdp dba nvme gddr
""".split())
_SOFTWARE_HEAD = re.compile(r"\A(?:по\b|(?:(?:\w+\s+){0,2})(?:софт\w*|программ\w*|драйвер\w*|лицензи\w*|прошивк\w*)\b)")
_ALTERNATIVE = re.compile(r"\b(?:или|либо|вместо)\b")
_MOUNT_REPLACEMENT = re.compile(
    r"\b(?:закреп\w*|повес\w*|подвес\w*|смонтир\w*)\b[^.?!]{0,35}\bна стен\w*"
    r"\b[^.?!]{0,25}\bвместо (?:ножек|подставк\w*|настольн\w+ опор\w*)\b"
)
_QUALIFIED_NAME = re.compile(r"\b(?:артикул\w*|совместим\w*|модел\w*|верс[иь]\w*|бренд\w*|вендор\w*)\b|[«»“”]")
_MODEL_TOKEN = re.compile(r"[a-z]+[0-9][a-z0-9]*")
_TECHNICAL_VALUE = re.compile(r"(?:g?ddr[3-7]|q?sfp(?:28|56)|sata[123]|usb[23]|wifi[4-7]|am[345]|lga[0-9]{3,4}|sp[35]|c1[349]|c20|a[0-6]|\d+p)")
_TRANSCEIVER_FORM = re.compile(r"\b(qsfp(?:28|56)?|sfp(?:28|56)?)(\+?)(?!\w)")
_CASE_CONTEXT = re.compile(r"\bкорпус\w*\s+(?:(?:под|для)\s+)?(?:сборк\w*\s+)?(?:пк|компьютер\w*)\b")

_TYPED_CLASSES = tuple(
    (re.compile(r"\b(?:" + expression + r")\b"), _topic(label, "^" + re.escape(text_key(category)) + "$",
                                                        "", pattern, kind="hardware"))
    for expression, label, category, pattern in (
        (r"ноутбук\w*|ноут(?:а|ы|ов)?|лэптоп\w*", "ноутбуки", "Ноутбуки", ""),
        (r"сумк\w*|портфел\w*", "сумки для ноутбуков", "Сумки и чехлы для ноутбуков", r"сумк|bag|briefcase"),
        (r"видеокарт\w*|видюх\w*|графическ\w+\s+адаптер\w*", "видеокарты", "Видеокарты", ""),
        (r"процессор\w*|(?:amd\s+)?epyc|(?:intel\s+)?xeon", "процессоры", "Процессоры", ""),
        (r"флеш\w*|флэш\w*|usb[ -]накопител\w*", "флешки USB", "Флешки USB", ""),
        (r"наушник\w*", "наушники", "Наушники и микрофоны",
         r"^(?!.*(?:гарнитур|headset|микрофон)).*(?:наушник|headphone)"),
        (r"мыш[ьиу]|мышк\w*", "мыши", "Клавиатуры, мыши, комплекты",
         r"^(?!.*(?:клавиатур|keyboard)).*(?:мыш|mouse)"),
        (r"монитор\w*", "мониторы", "Мониторы", ""),
        (r"коммутатор\w*|свитч\w*", "сетевые коммутаторы", "Коммутаторы", ""),
        (r"мфу", "МФУ", "Принтеры и МФУ", ""),
        (r"(?:лазерн\w+\s+|струйн\w+\s+)?принтер\w*", "принтеры", "Принтеры и МФУ", ""),
        (r"клавиатур\w*", "клавиатуры", "Клавиатуры, мыши, комплекты", r"\mклавиатур|\mkeyboard"),
        (r"материнск\w+\s+плат\w*|материнк\w*|матплат\w*", "материнские платы", "Материнские платы", ""),
        (r"(?:wi[ -]?fi\s+)?роутер\w*|маршрутизатор\w*", "Wi-Fi роутеры", "Wi-Fi роутеры", ""),
        (r"(?:внутренн\w+\s+)?(?:ssd|ссд|твердотельн\w+\s+накопител\w*)", "внутренние SSD",
         "Внутренние твердотельные накопители (SSD)", r"^(?!.*(?:скоб|винт|креплени|адаптер)).*"),
        (r"духов\w+\s+шкаф\w*", "духовые шкафы", "Духовые шкафы", ""),
        (r"чайник\w*", "чайники", "Чайники", ""),
        (r"посудомоечн\w+\s+машин\w*|посудомойк\w*", "посудомоечные машины", "Посудомоечные машины", ""),
        (r"пылесос\w*", "пылесосы", "Пылесосы", ""),
    )
)


def typed_purchase_topic(query, *, exact=False):
    """Read a literal purchase noun before its requested features."""
    subject = requested_text(query)
    head = re.split(r"\b(?:с|со|без|под|на|для|чтобы|котор\w*|от\s+\d|не\s+менее)\b", subject, maxsplit=1)[0]
    head = head.strip(" ,.:;!?-")
    matches = [topic for cue, topic in _TYPED_CLASSES if (cue.fullmatch(head) if exact else cue.search(head))]
    return matches[0] if len(matches) == 1 else None


def hardware_subject(query):
    """Only generic procurement text can take the category route."""
    if not describes_task(query) and len(tokens(query)) < 5:
        return None
    subject = requested_text(query)
    if re.fullmatch(r"(?:сами\s+)?кейсы?[.!]?", subject) and _CASE_CONTEXT.search(text_key(query)):
        subject = "корпуса для компьютеров"
    if (_SOFTWARE_HEAD.search(subject) or _ALTERNATIVE.search(_MOUNT_REPLACEMENT.sub("", subject))
            or _QUALIFIED_NAME.search(subject)
            or any((word.isascii() and word.isalpha() and len(word) >= 3 and word not in _TECHNOLOGY_WORDS)
                   or (_MODEL_TOKEN.fullmatch(word) and word not in _TECHNOLOGY_WORDS
                       and not _TECHNICAL_VALUE.fullmatch(word))
                   for word in tokens(subject))):
        return None
    return subject


def hardware_request(query):
    """Return one high-confidence hardware class for a procurement sentence."""
    if not (subject := hardware_subject(query)):
        return None
    # Prefer the requested object before its usage or surrounding equipment.
    # Intent-by-function patterns still see the full positive clause.
    head = re.split(r"\b(?:чтобы|чтоб|котор\w*|для\s+того)\b", subject, maxsplit=1)[0].strip(" ,")
    for text in dict.fromkeys((head, subject)):
        specialized = [topic for topic in _REQUEST_TOPICS if topic.cue.search(text)]
        if specialized:
            if len(specialized) != 1:
                return None
            topic = specialized[0]
            if topic.label == "сетевые трансиверы":
                forms = set(_TRANSCEIVER_FORM.findall(subject) or _TRANSCEIVER_FORM.findall(text_key(query)))
                if len(forms) == 1:
                    word, plus = next(iter(forms))
                    marker = rf"\m{word}" + (r"[+]" if plus else r"\M")
                    return replace(topic, title_pattern=marker)
            return topic
        generic = [topic for topic in HARDWARE_TOPICS if topic.cue.search(text)]
        if generic:
            return generic[0] if len(generic) == 1 else None
    return None
