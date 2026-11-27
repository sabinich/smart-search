"""Clarification and catalog navigation for searches with no eligible result."""
import re
from dataclasses import dataclass

from .hardware_specs import parse_requested_specs
from .normalize import interpret, structured_code, text_key, tokens
from .offer_retrieval import offer_demand
from .product_lookup import stated_vendor
from .task_match import hardware_choice, task_frames


_UNSPECIFIED = re.compile(
    r"(?:(?:мне|нам)\s+)?(?:(?:нужен|нужна|нужно|нужны|ищу|ищем|подберите|"
    r"посоветуйте|покажите|выбрать|хочу купить|хотим купить)\s+)?"
    r"(?:что[ -]нибудь|кое[ -]что|товар|товары|продукт|продукты|оборудование|электроника|"
    r"программа|программы|программное обеспечение)"
)
_VAGUE_OBJECT = re.compile(
    r"(?:(?:покаж\w*|выбер\w*|подбер\w*|посовет\w*)\s+)?"
    r"(?:для\s+\w+\s+)?(?:хорош\w+|лучш\w+|идеальн\w+|подходящ\w+)\s+"
    r"(?:вещь|предмет|товар|штук\w+)\s+(?:котор\w+\s+)?(?:всем\s+помож\w*|помож\w*\s+всем)"
)
_KEYBOARD_NOISE = re.compile(r"(?:asdf|qwer|фыва|йцук)[a-zа-я]*")
_CONSONANT_NOISE = re.compile(r"[bcdfghjklmnpqrstvwxyz]{4,}")
_PRICE_BOUNDS = {"min_price": "от", "max_price": "до"}
_OTHER_BRANCH_CONDITION = re.compile(
    r"\d|\b(?:без|не|кроме|исключая|только|обязательн\w*|совместим\w*|windows|linux|android|macos)\b"
)


def is_repeated_input(value):
    return len(value) >= 5 and value.isalpha() and len(set(value)) == 1


def is_unspecified_product_request(intent):
    """Detect an undeclared product before generic catalog terms can rank offers."""
    if intent.explicit_code or structured_code(intent.exact_code):
        return False
    text = intent.lexical.strip(" .,!?:…")
    return bool(_UNSPECIFIED.fullmatch(text) or _VAGUE_OBJECT.fullmatch(re.sub(r"[,;]", "", text)) or text in {"не знаю что выбрать", "не знаю что подобрать"})


def _can_browse(intent, result):
    if (intent.filters or intent.explicit_code or structured_code(intent.exact_code)
            or result["route"] in {"exact", "navigation"}):
        return False
    if is_unspecified_product_request(intent):
        return True
    text = intent.literal
    words = tokens(text)
    return (is_repeated_input(text) or bool(_KEYBOARD_NOISE.fullmatch(text))
            or bool(words and all(_CONSONANT_NOISE.fullmatch(word) for word in words)))


def _budgeted_branches(intent, directions):
    if (not intent.filters or set(intent.filters) - _PRICE_BOUNDS.keys() or intent.explicit_code
            or _OTHER_BRANCH_CONDITION.search(intent.lexical) or offer_demand(intent.lexical).hard
            or parse_requested_specs(intent.lexical).constraints):
        return {}
    branches = {phrase for _, phrase in hardware_choice(intent.literal)}
    if not branches or branches != {option.get("query") for option in directions}:
        return {}

    # The store has already checked both branches in the original price scope.
    # Preserve that scope while removing the competing product from the next query.
    chosen = {}
    for branch in branches:
        bounds = interpret(branch).filters
        additions = [f"{prefix} {intent.filters[key]:f} рублей" for key, prefix in _PRICE_BOUNDS.items()
                     if key in intent.filters and bounds.get(key) != intent.filters[key]]
        query = ", ".join([branch, *additions])
        if len(query) <= 240 and interpret(query).filters == intent.filters:
            chosen[branch] = query
    return chosen


def dead_end_guidance(intent, filters, result):
    reason = result.get("reason")
    if result["status"] == "clarify" and reason == "ambiguous_query" and result.get("directions"):
        directions = result["directions"]
        budgeted = _budgeted_branches(intent, directions)
        options = []
        for option in directions:
            detail = option.get("query")
            if detail in budgeted:
                option = dict(option, query=budgeted[detail], action="select")
            elif isinstance(detail, str) and 0 < len(detail) <= 160:
                option = dict(option, action="answer")
            options.append(option)
        return {"question": "Что именно вы хотите подобрать?",
                "options": [*options, {"label": "Уточнить задачу", "action": "edit"}]}
    unspecified = result["status"] == "clarify" and reason == "unspecified_product"
    if result["status"] != "no_match" and not unspecified:
        return None

    edit = "Уточнить запрос"
    if unspecified:
        question = "Что нужно подобрать? Укажите тип товара, название или задачу."
    elif reason == "conflicting_constraints":
        question = "В запросе и фильтрах указаны несовместимые условия. Какие условия нужно применить?"
    elif reason == "filters_excluded_all":
        question = "Выбранные разделы не найдены в каталоге. Проверьте разделы в фильтрах витрины."
    elif result["route"] == "exact" or intent.explicit_code or structured_code(intent.exact_code):
        edit = "Проверить артикул"
        if reason == "no_eligible_offers" or filters or intent.filters:
            question = "По этому артикулу нет предложений с заданными условиями. Проверьте артикул и условия поиска."
        else:
            question = "Предложение по этому артикулу не найдено. Проверьте артикул или укажите производителя и модель."
    elif reason == "no_named_offer":
        question = "Указанное предложение не найдено. Проверьте название модели, производителя или артикул."
    elif filters or intent.filters or reason == "no_eligible_offers":
        question = "По заданным условиям нет подходящих предложений. Проверьте условия или уточните модель."
    else:
        question = "Не нашли подходящих предложений. Укажите название, производителя, артикул или задачу для подбора."

    options = [{"label": edit, "action": "edit"}]
    if filters:
        options.append({"label": "Проверить условия витрины", "action": "filters"})
    guidance = {"question": question, "options": options}
    if (unspecified or reason == "no_candidates") and _can_browse(intent, result):
        guidance["browse_catalog"] = True
    return guidance


@dataclass(frozen=True)
class ProductBranch:
    category: str
    kind: str
    label: str
    query: str
    cue: re.Pattern


def _branch(category, label, query, cue, kind="hardware"):
    return ProductBranch(category, kind, label, query, re.compile(r"\b(?:" + cue + r")\b"))


@dataclass(frozen=True)
class ProductQuestion:
    subject: re.Pattern
    question: str
    branches: tuple[ProductBranch, ...]


# A broad object or task alone can name several different purchases. Match the
# whole opening after removing shopping language, so accessories and named
# models that mention the same noun go through normal retrieval.
_PRODUCT_QUESTIONS = (
    ProductQuestion(re.compile(r"сканер(?:а|ы|ов)?"), "Что будете сканировать — штрихкоды или документы?", (
        _branch("91872", "Штрихкоды", "сканер штрихкодов", r"штрих[ -]?код\w*|баркод\w*|касс\w*|barcode"),
        _branch("94641", "Бумажные документы", "сканер документов", r"бума[гж]\w*|документ\w*|лист\w*"),
    )),
    ProductQuestion(re.compile(r"сетев\w+\s+адаптер\w*|адаптер\w*\s+(?:для\s+)?(?:подключени\w*\s+)?(?:к\s+)?сети"),
                    "Как будете подключаться к сети — по Ethernet или по Wi-Fi?", (
        _branch("86247", "Проводная карта Ethernet", "сетевые карты", r"ethernet|проводн\w*|сетев\w+\s+карт\w*|rj[ -]?45"),
        _branch("85588", "Адаптер Wi-Fi", "адаптеры Wi-Fi", r"wi[ -]?fi|беспроводн\w*|вай[ -]?фай"),
    )),
    ProductQuestion(re.compile(r"(?:делать|создавать|сделать|настроить|организовать)?\s*(?:резервн\w+\s+копи\w*|б[эе]кап\w*)"),
                    "Для резервных копий нужна программа или сетевое хранилище?", (
        _branch("1033", "Программа резервного копирования", "программное обеспечение для резервного копирования",
                r"программ\w*|софт\w*|лицензи\w*|^по$|по для резервн\w*", "software"),
        _branch("98190", "Сетевое хранилище NAS", "сетевые хранилища NAS", r"хранилищ\w*|nas"),
    )),
    ProductQuestion(re.compile(r"(?:уничтож\w*|удал\w*|стереть)\s+(?:стар\w+\s+)?архив\w*"),
                    "Архив на бумаге или нужно удалить файлы с цифрового носителя?", (
        _branch("97732", "Бумажный архив", "шредеры", r"бума[гж]\w*|шредд?ер\w*|лист\w*"),
        _branch("33460", "Файлы на носителе", "программы для удаления информации",
                r"файл\w*|цифров\w*|электронн\w*|диск\w*|носител\w*", "software"),
    )),
    ProductQuestion(re.compile(r"колон(?:к[аиуы]|ок)"),
                    "Для чего нужны колонки — выводить звук с компьютера или вести переговоры с микрофоном?", (
        _branch("93761", "Колонки для компьютера", "колонки", r"акуст\w*|компьютер\w*|пк|музык\w*"),
        _branch("85126", "Спикерфон для переговоров", "спикерфоны", r"спикерфон\w*|переговор\w*|созвон\w*"),
    )),
)
_SHOPPING_WORDS = re.compile(
    r"\b(?:что|каки[еех]|какой|как|есть|из|нам|мне|мы|я|нуж(?:ен|на|но|ны)|надо|хочу|хотим|"
    r"ищу|ищем|купить|подобрать|подберите|подбираем|покажите|посоветуйте|пожалуйста|"
    r"(?:для|в|на)\s+(?:офис\w*|кабинет\w*|работ[уеы]|стойк\w*(?:\s+регистрации)?))\b"
)
_PUNCT = " \t\n.,!?;:"
# These clauses express indifference or describe the purchase process. Other
# qualifications, including unknown model names and specifications, stay intact.
_INDIFFERENT = re.compile(r"\bбез требований к (?:бренду|марке|проводам)(?: и (?:бренду|марке|проводам))?\b")
_DEFERRED = re.compile(r"(?:[а-я -]{1,36}\s+)?(?:пока\s+)?не (?:принципиал\w*|важ\w*|имеет значения)|"
                       r"[а-я -]{1,45}\s+(?:определим|подберем|уточним) (?:позже|потом)")
_CLAUSES = re.compile(r"(?<!\d),|,(?!\d)|[;!?]|\.(?:\s+|$)|\s+(?:но|а)\s+|\s+(?=(?:без|кроме|исключая|не для)\s)")
_NEGATED = re.compile(r"\b(?:не(?!\s+(?:дороже|дешевле|больше|меньше|выше|ниже|менее|более)\b)|ни|без|кроме|исключая)\b")
_REPLY_FILLER = re.compile(
    r"\b(?:для|к|на|в|с|из|и|офисн\w*|обычн\w*|колонк\w*|сканер\w*|архив\w*|"
    r"сетев\w*|адаптер\w*|карт[ауы]|связь|резервн\w*|копировани\w*|"
    r"сравн(?:ю|им) модели)\b"
)


def _dialog_vendor(conn, text, *, whole=False):
    if vendor := stated_vendor(conn, text):
        return vendor
    # stated_vendor handles Latin-script model/title tokens. For a Cyrillic
    # name, confirm the entire supplied brand against the same catalog index.
    marker = re.search(r"\b(?:от|бренда|производителя|кроме|без|исключая|не)\s+(?:бренда\s+)?", text)
    candidate = text[marker.end():] if marker else text if whole else ""
    if re.fullmatch(r"[а-я][а-я -]{1,95}", candidate):
        rows = conn.execute("""
            SELECT candidate.name FROM unnest(%s::text[]) AS candidate(name)
            WHERE EXISTS (SELECT 1 FROM catalog_offers WHERE lower(vendor)=candidate.name)
        """, ([candidate],)).fetchall()
        if rows:
            return rows[0]["name"]
    return None


def opening_question(conn, intent):
    if intent.explicit_code or structured_code(intent.exact_code):
        return None
    source = intent.alternate or intent.lexical
    # Keep separately stated exclusions as part of the answer on every turn.
    opening, *conditions = _CLAUSES.split(source)
    conditions = [part.strip() for part in conditions if part.strip()]
    if conditions and all(_NEGATED.search(part) for part in conditions):
        source = opening
    else:
        conditions = []
    for topic in _PRODUCT_QUESTIONS:
        if not (match := topic.subject.search(source)):
            continue
        remainder = _SHOPPING_WORDS.sub(" ", source[:match.start()] + " " + source[match.end():]).strip(_PUNCT)
        # Literal catalog section names are ordinary browse requests.
        if source in ("колонки", "сканеры", "резервное копирование"):
            return None
        if not remainder:
            return topic, None, conditions
        # The same purpose that answers a question may already follow the
        # product in the opening ("сканер для кассы"). Only consume it when
        # every remaining word describes that branch.
        if remainder.startswith(("для ", "к ")):
            for branch in topic.branches:
                if branch.cue.search(remainder) and not _REPLY_FILLER.sub(" ", branch.cue.sub(" ", remainder)).strip(_PUNCT):
                    return topic, None, [remainder, *conditions]
        vendor = _dialog_vendor(conn, remainder, whole=True)
        if vendor and re.fullmatch(r"(?:от\s+|бренда\s+)?" + re.escape(vendor), remainder):
            return topic, vendor, conditions
    return None


def answer_clauses(answer):
    return [clause.strip(_PUNCT) for clause in _CLAUSES.split(_INDIFFERENT.sub(" ", text_key(answer)))
            if clause.strip(_PUNCT) and not task_frames(clause).context and not _DEFERRED.fullmatch(clause.strip(_PUNCT))]


def positive_answer(clauses):
    return " ".join(part for part in clauses if not _NEGATED.search(part))


def branch_reply(topic, answer, conditions):
    """Classify the requested object separately from rejected and already-owned objects."""
    selected, excluded, detail = set(), set(), []
    for clause in [*conditions, *answer_clauses(answer)]:
        matches = {b for b in topic.branches if b.cue.search(clause) or text_key(b.label) == clause}
        if _NEGATED.search(clause):
            excluded.update(matches)
            detail.append(clause)
        else:
            selected.update(matches)
            detail.append(clause)
    return selected, excluded, detail


def branch_query(branch, detail):
    """Compact class-only replies. Keep every unrecognised qualifier for retrieval."""
    retained = []
    for clause in detail:
        lexical = interpret(clause).lexical
        remainder = _REPLY_FILLER.sub(" ", _SHOPPING_WORDS.sub(" ", branch.cue.sub(" ", lexical)))
        if remainder.strip(_PUNCT) and text_key(branch.label) != lexical:
            retained.append(clause)
    return ". ".join([branch.query, *retained])


def reply_vendors(conn, detail):
    """Carry explicit brand choices into catalog filters on every page of the dialog."""
    wanted, excluded, remaining = set(), set(), []
    for clause in detail:
        if _NEGATED.search(clause):
            parts = re.split(r"\s+(?:и|или|ни)\s+", clause)
            residual = []
            for part in parts:
                vendor = _dialog_vendor(conn, part, whole=True)
                if vendor:
                    excluded.add(vendor)
                    part = part.replace(vendor, " ")
                residual.append(part)
            if not re.sub(r"\b(?:кроме|без|не|ни|исключая|бренда|брендов)\b", "", " ".join(residual)).strip():
                continue
        elif vendor := _dialog_vendor(conn, clause):
            wanted.add(vendor)
            clause = re.sub(r"(?<![\w-])" + re.escape(vendor) + r"(?![\w-])", " ", clause)
        remaining.append(clause)
    return wanted, excluded, remaining


# A shopper can ask for an object directly, or describe a purchase scene and
# ask for help choosing the object. Only the latter opens a catalog dialog.
_BROWSE = re.compile(r"\b(?:каки[еех]|что есть|покажите|подберите|подобрать|подбира\w*|ищ\w*|хочу|нуж\w*)\b")
_ADVICE = re.compile(r"\b(?:подар\w*|что (?:посоветуете|взять|выбрать|нужно уточнить)|"
                     r"с чего начать|помож\w* выбрать|подбер[её]те|оборудование для)\b")
_SCENE_ONLY = re.compile(r"\b(?:подар\w*|оборудование|машинк\w*|что взять|с чего начать)\b")
_PROTECTED = re.compile(r"\d|\b(?:без|кроме|исключ\w*|не|строго|обязательн\w*|только|совместим\w*)\b")


_ASK_DETAIL = re.compile(r"\b(?:что (?:\w+ ){0,2}уточнит[ьеи]|уточните[, ]+(?:пожалуйста[, ]+)?что|"
                         r"помо[гж]\w* (?:разобраться|определиться))\b")
_META_CLAUSE = re.compile(r"(?:^|[.,;!?]\s*)(?:что (?:\w+ ){0,2}(?:уточнит[ье]|взять|выбрать)|"
                          r"уточните[, ]+что|какие (?:модели|варианты) (?:есть|продаются|представлены)|(?:помо[гж]\w*|подберете)\b)[^.!?;]*[.!?;]?", re.I)


def purchase_scene(text):
    return _META_CLAUSE.sub(" ", text).strip(_PUNCT) or text


def shopping_frame(intent):
    lexical = intent.alternate or intent.lexical
    if intent.explicit_code or structured_code(intent.exact_code):
        return None
    if _ADVICE.search(lexical) or _ASK_DETAIL.search(lexical):
        return True
    return False if _BROWSE.search(lexical) else None


def catalog_question(scene):
    if re.search(r"\b(?:замен\w*|ремонт\w*|запчаст\w*|комплектующ\w*|часть)\b", scene):
        return "Какую деталь нужно заменить и для какой модели оборудования?"
    return "Какой тип устройства нужен для вашей задачи?"


def has_unstructured_conditions(text, topic_label=""):
    # A toner cartridge supplies a laser printer. Do not require a printer
    # mechanism on the consumable itself. Keep any host brand, model or spec.
    if re.fullmatch(r"тонер[ -]картридж", text_key(topic_label)):
        text = re.sub(r"\s+для лазерн\w+ принтер\w*(?=\s*[.!?;]|$)", "", text)

    text = re.sub(r"\b(?:указан\w* |пока )?только (?:марк\w*|бренд\w*)\b", "", text)
    return bool(_PROTECTED.search(text) or offer_demand(text).hard or parse_requested_specs(text).constraints)


def scene_only(text):
    return bool(_SCENE_ONLY.search(text))
