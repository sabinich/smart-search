import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

SPACE = re.compile(r"\s+")
SKU = re.compile(r"(?=[\w ./+#-]{2,100}$)(?=.*\d)[\w ./+#-]+", re.UNICODE)
TYPED_SKU = re.compile(
    r'\b(?:артикул(?:ом|у)?|sku|(?:каталожный\s+)?код(?:\s+(?:товара|позиции|модели|производителя))?)'
    r'\s*(?:[:№=]\s*)?[«“"\']?(?P<sku>[a-zа-я0-9][a-zа-я0-9._/+#-]{2,95})(?![\w/+#.-])'
)
QUOTED_SKU = re.compile(r'[«“"\'](?P<sku>[a-z0-9._/+#-]{6,96})[»”"\']')
SKU_REFERENCE = re.compile(r'\b(?:по\s+(?:точному\s+)?(?:артикулу|коду)|по\s+sku)\b')
REPLACEMENT_REQUEST = re.compile(r'\b(?:ищ\w*|подбер\w*|подбир\w*|предлож\w*|нуж\w*)\s+(?:подходящ\w+\s+)?(?:аналог\w*|замен\w*)\b')
WORDS = re.compile(r"[\w]+", re.UNICODE)
BITS = "‐‑‒–—−"
TRANSLATION = str.maketrans({item: "-" for item in BITS})
UNKNOWN = {"другое или отсутствует", "не определено", "-", "н/д", "нет данных", "не указано"}
ALIASES = (
    (r"\bантивирь\b", "антивирус"),
    (r"\bвинда\b", "windows"),
    (r"\bкрипто\s+про\b", "криптопро"),
    (r"\bмакс(?:\s*|-)патрол\b", "maxpatrol"),
    (r"\bmax\s+patrol\b", "maxpatrol"),
    (r"\bмдаемон\b", "mdaemon"),
    (r"\bастра\s+лин(?:у)?кс\b", "astra linux"),
    (r"\bк[аи]сперск(?:ий|й|ого)\b", "kaspersky"),
    (r"\bм[ао]йкрософт\b", "microsoft"),
    (r"\bвиндоус\b", "windows"),
    (r"\bвинрар\b", "winrar"),
    (r"\bсекьюрити спейс\b", "security space"),
    (r"\bкес(?=\s+cloud)|\bkes(?=\s+cloud)", "kaspersky endpoint security"),
    (r"\bкорел(?:\s+дро)?\b", "coreldraw"),
    (r"\bэссеншиалс\b", "essentials"),
    (r"\bайдеко\b", "ideco"),
    (r"\bкиосер[аоуы]\b", "kyocera"),
    (r"\bасус\b", "asus"),
    (r"\bленово\b", "lenovo"),
    (r"\bлогитек\b", "logitech"),
    (r"\bмикроти[кц]\b", "mikrotik"),
    (r"\bкингстон\b", "kingston"),
)
ALIAS_PATTERNS = [(re.compile(pattern), replacement) for pattern, replacement in ALIASES]
PLATFORM = re.compile(r"\b(?:для|под)\s+(linux|windows|macos|линукс|виндоус)\b")
SPOKEN_NUMBERS = {word: number for number, word in enumerate(
    ("один два три четыре пять шесть семь восемь девять десять одиннадцать двенадцать "
     "тринадцать четырнадцать пятнадцать шестнадцать семнадцать восемнадцать девятнадцать двадцать").split(), 1)}
SPOKEN_NUMBERS.update({"двадцать четыре": 24, "тридцать": 30, "тридцать шесть": 36, "сорок восемь": 48})
_NUMBER_WORD = "|".join(sorted(SPOKEN_NUMBERS, key=len, reverse=True))
MONTHS = re.compile(rf"\b(\d{{1,3}}|{_NUMBER_WORD})\s*(?:месяц(?:а|ев)?|мес|months?)\b\.?")
SOFTWARE_INTENT = re.compile(
    r"\biaas\b|\b(?:windows|linux|sql|exchange|ubuntu|почтовый|веб)\s+server\b|"
    r"\b(?:по|ос|операционн\w+\s+систем\w*|программ\w*|лицензи\w*|софта?|антивирус\w*|бэкап\w*)\b.*\bсервер\w*|"
    r"\b(?:под|на)\s+сервер\w*\b[^.?!]{0,60}\b(?:ос|операционн\w+\s+систем\w*)\b|"
    r"\bдля\s+сервер\w*|\bсерверн\w+\s+(?:ос|по)\b|\bтехническ\w+\s+поддержк\w*\s+(?:по|программ\w*)\b"
)
BACKUP_SOFTWARE = re.compile(
    r"^(?:(?:нам|мы)\s+)?(?:(?:ищ|нуж|подбер|подбир|хот|закаж|выбир)\w*\s+)?"
    r"(?:(?:аварийн|корпоративн|централизованн|автоматическ|систем|сервис|инструмент|софт|по)\w*\s+){0,3}"
    r"(?:б[эе]кап\w*|backup|резервн\w+\s+копировани\w*)\b"
)
HARDWARE_INTENT = re.compile(r"(?:\b(?:микро)?сервер(?:а|ы|ов|ом)?\b|\b(?:rack|tower|blade)[ -]?(?:сервер|server)\w*|\bсерверн\w+\s+(?:сто[йе]к\w*|опци\w*|оборудован\w*|шасси))")
FILLER = re.compile(r"\b(?:подберите|подобрать|нуж(ен|на|но|ны)|электронн\w*|физическ\w*|архивн\w*|линейки)\b")
# Conversational noise for compact_query. Negations stay: "не", "без", "нет"
# carry meaning. Purchase verbs are removed from the lexical term because this
# live path has no separate intent slot; leaving them in turns an AND tsquery
# into a phrase no catalogue title can match. Purchase intent is recognised
# elsewhere (catalog_intent.py, workload_selection.py) before this point.
CHATTER = re.compile(
    r"\b(?:здравствуйте|добрый|день|пожалуйста|подскажите|подскажи|спасибо|благодарю|"
    r"помогите|помоги|ребята|коллеги|где|можно|какой|какая|какое|какие|какую|каком|"
    r"что|чего|как|когда|сколько|почему|зачем|ли|же|бы|для|на|в|во|с|со|из|к|у|от|"
    r"до|про|о|об|по|при|за|а|но|и|или|да|хочу|хотел|ищу|посоветуйте|рекомендуйте|"
    r"выбрать|выберите|есть|это|этот|та|те|так|уже|еще|очень|просто|мне|мы|нам|вы|"
    r"вас|он|она|они|его|ее|их|однако|поэтому|итоге|купить|куплю|купим|покупать|покупаем)\b",
    re.IGNORECASE,
)
# Cut only build numbers: 8.3.27 -> 8.3. Years (Office 2021) and short
# versions (5.0) are part of a SKU and stay intact.
BUILD_VERSION = re.compile(r"\b(\d{1,4}\.\d{1,4})(?:\.\d{1,4})+\b")
LICENSE_FILLER = re.compile(r"\b(?:лицензи(?:я|и|ю|ей|й)|продлени(?:е|я|ем|ю)|с\s+постоянной|с\s+подпиской)\b")
_TERM_PREFIX = r"(?:на\s+|(?:срок|период)\s+(?:действия\s+)?(?:лицензии|подписки)\s*(?:[:–-]\s*)?)"
YEAR_DURATION = re.compile(
    rf"\b{_TERM_PREFIX}(?P<term>(?:(?P<number>\d{{1,2}}|{_NUMBER_WORD})\s+(?:года?|лет)|полтора\s+года|год|полгода))\b"
)
PERPETUAL_LICENSE = re.compile(
    r"\b(?:(?:бессрочн\w*|постоянн\w*)\s+лицензи\w*|"
    r"срок\s+(?:действия\s+)?(?:лицензии\s+)?бессрочн\w*|"
    r"лицензи\w*\s+бессрочн\w*|бессрочк\w*|бессрочн(?:ая|ый|ое|о|ую))\b"
)
_FULL_LICENSE = re.compile(
    r"\b(?:полн(?:ая|ую|ой|ые|ых|ыми)\s+(?:нов\w+\s+)?(?:лицензи\w*|верси\w*)|"
    r"полноценн\w+\s+(?:нов\w+\s+)?(?:поставк\w*|лицензи\w*)|"
    r"нов(?:ая|ую|ой|ые|ых)\s+лицензи\w*|"
    r"лицензи\w*\s+(?:с нуля|(?:нужна\s+)?полн(?:ая|ую|ой)))\b"
)
_RENEWAL = re.compile(r"\b(?:продлени\w*|продлить|продлеваем|переподписать)\b")
_EXCLUDED_LICENSE = re.compile(r"\b(?:не\s+(?:нуж\w*|подход\w*|рассматрива\w*|включа\w*|предлаг\w*)|исключ\w*)\b")
SEATS = re.compile(r"\bна\s+(?:не\s+менее\s+)?([1-9]\d{0,5})\s+(?:пользовател\w*|рабочи\w+\s+мест\w*|учетн\w+\s+запис\w*)\b")
_AUDIENCE = re.compile(
    r"\b(?:на\s+)?(?P<count>[1-9]\d{0,2}(?: \d{3}){1,2}|[1-9]\d{0,5})"
    r"(?P<thousands>\s+тыс(?:яч[аи]?)?\.?)?\s+(?:одновременн\w*\s+)?(?:зрител\w*|участник\w*)\b"
)
_PRICE_AMOUNT = r"(?P<amount>\d{1,3}(?: \d{3}){1,3}|\d{1,12})(?P<fraction>[.,]\d{1,2})?"
_PRICE = re.compile(
    rf"(?P<caution>\b(?:бюджет\s*(?:до|:)?|не\s+дороже|дешевле|не\s+дешевле|дороже|не\s+больше|"
    rf"не\s+меньше|не\s+выше|не\s+ниже|цена\s+до|(?:лимит|потолок)(?:\s+закупк\w*)?"
    rf"(?:\s+на\s+(?:одну\s+)?позици\w*)?(?:\s*[:=-])?|максимум|максимально|"
    rf"(?:цен\w+\s+)?(?:должн\w+\s+)?укладыва\w+\s+в|в\s+пределах|осталось)\s+|\b(?:до|от)\s+)"
    rf"{_PRICE_AMOUNT}\s*(?P<scale>тыс(?:яч\w*)?\.?|[kк]|млн\.?)?"
    r"(?:\s*(?P<currency>₽|руб(?:лей|ля|ль|\.)?|rub)(?!\w)|(?=\s|[,.;!?]|$))",
)
ORDINAL_VERSION = {"восьмой": "8", "девятый": "9", "десятый": "10", "одиннадцатый": "11", "двенадцатый": "12"}


def visible_text(value: str | None) -> str:
    normalized = unicodedata.normalize("NFKC", value or "").translate(TRANSLATION)
    normalized = "".join(char if (unicodedata.category(char)[0] != "C" or char.isspace()) else " " for char in normalized)
    return SPACE.sub(" ", normalized).strip()


def text_key(value: str | None) -> str:
    return visible_text(value).casefold().replace("ё", "е")


def sku_key(value: str | None) -> str:
    return visible_text(value).casefold()


def tokens(value: str) -> list[str]:
    return WORDS.findall(text_key(value))


def compact_query(query):
    source = SPACE.sub(" ", query).strip(" ,")
    query = FILLER.sub(" ", source)
    query = LICENSE_FILLER.sub(" ", query)
    query = CHATTER.sub(" ", query)
    query = BUILD_VERSION.sub(lambda match: match[1], query)
    query = re.sub(r"\bна\s+(?:один\s+пк|двенадцать\s+месяц\w*)\b", " ", query)
    query = re.sub(r"\b(" + "|".join(ORDINAL_VERSION) + r")\s+(?:релиз|выпуск)\b",
                   lambda match: ORDINAL_VERSION[match[1]], query)
    result = SPACE.sub(" ", query).strip(" ,")
    # Do not strip a short query down to a single token or nothing at all.
    return result if len(result.split()) >= 2 else source


def structured_code(value):
    return bool(value and re.fullmatch(r"[a-z0-9_./+#-]{6,100}", value) and re.search(r"[a-z]", value)
                and re.search(r"\d", value) and re.search(r"[-_./+#]", value))


def one_edit(left, right):
    if abs(len(left) - len(right)) > 1 or left == right:
        return False
    if len(left) != len(right):
        short, long = sorted((left, right), key=len)
        return any(short == long[:i] + long[i + 1:] for i in range(len(long)))
    diff = [index for index, (a, b) in enumerate(zip(left, right)) if a != b]
    return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1
                              and left[diff[0]] == right[diff[1]] and left[diff[1]] == right[diff[0]])


@dataclass(frozen=True)
class Recovery:
    query: str
    label: str
    method: str


# Recovery uses explicit names so nearby words in an unrelated query do not
# become spelling suggestions. Interpret's lexical aliases remain independent.
_RECOVERY_NAMES = {
    "Astra Linux": (
        "астра линукс", "астру линукс", "астра линкс", "astralinux", "астралинукс",
        "Astra Linuks", "Astra Линукс", "Астра Linux",
    ),
    "AnyDesk": ("энидеск", "эни деск", "анидеск"),
    "КриптоПро": ("крипто про",),
    "КриптоПро CSP": ("криптопро цсп", "крипто про цсп", "крипто про csp", "CryptoPro CSP"),
    "MaxPatrol": ("max patrol", "макс патрол", "макспатрол", "max патрол", "макс patrol"),
    "Сканер-ВС": ("сканер вс", "сканер vs", "skaner vs", "skaner вс"),
    "Альт Сервер": ("альт server", "alt server", "alt сервер"),
    "Windows Server": ("винда сервер", "виндоус сервер"),
    "Windows": ("винда", "виндоус", "виндовс"),
    "Microsoft": ("майкрософт", "мойкрософт"),
    "Microsoft Office": ("майкрософт офис", "microsoft офис", "мс офис", "мс office", "ms office", "ms офис"),
    "Kaspersky": ("касперский", "касперского", "касперскй", "кисперский"),
    "Kaspersky Small Office Security": (
        "касперский смол офис секьюрити", "касперский смол офис секурити",
        "kaspersky смол office security", "kaspersky смалл office security",
    ),
    "Kaspersky Endpoint Security Cloud": ("kes cloud", "кес cloud", "кес клауд", "kes клауд"),
    "CorelDRAW Essentials": ("корел эссеншиалс", "корел дро эссеншиалс", "corel draw essentials"),
    "CorelDRAW": ("корел", "корел дро", "corel draw"),
    "WinRAR": ("винрар", "win rar"),
    "MDaemon": ("мдаемон",),
    "Ideco": ("айдеко",),
    "Dr.Web Security Space": ("доктор веб секьюрити спейс", "dr web security space"),
    "Security Space": ("секьюрити спейс",),
    "антивирус": ("антивирь",),
}
_RECOVERY_FORMS = {
    tuple(text_key(name).split()): canonical
    for canonical, variants in _RECOVERY_NAMES.items()
    for name in (canonical, *variants)
}
_RECOVERY_WIDTH = max(map(len, _RECOVERY_FORMS)) + 2


def known_name_prefixes(value: str) -> tuple[str, ...]:
    """Match the start of a reviewed name without guessing spelling."""
    prefix = text_key(value)
    if sum(char.isalpha() for char in prefix) < 4:
        return ()
    return tuple(dict.fromkeys(canonical for form, canonical in _RECOVERY_FORMS.items()
                               if " ".join(form).startswith(prefix)))[:2]


_RECOVERY_SEPARATOR = re.compile(rf"[\s{BITS}-]+")
_RECOVERY_GAP = re.compile(rf"[\s/{BITS}-]+")
_RECOVERY_COMPONENT = re.compile(rf"\w+(?:[./{BITS}-]+\w+)*")
_MIXED_WORD = re.compile(r"(?=.*[a-z])(?=.*[а-яёіјѕ])\w+")
_LOOKALIKE_LETTERS = str.maketrans("аеорсухіјѕ", "aeopcyxijs")
_RECOVERY_JOINED = defaultdict(set)
_RECOVERY_LOOKALIKES = defaultdict(set, {
    # These forms apply only when a word contains both scripts.
    "astra": {"Astra Linux"},
    "actra": {"Astra Linux"},
    "actralinux": {"Astra Linux"},
})
for _form, _canonical in _RECOVERY_FORMS.items():
    _joined = "".join(_form)
    _RECOVERY_JOINED[_joined].add(_canonical)
    _RECOVERY_LOOKALIKES[_joined.translate(_LOOKALIKE_LETTERS)].add(_canonical)

_LATIN_KEYS = "qwertyuiop[]asdfghjkl;'zxcvbnm,.`"
_CYRILLIC_KEYS = "йцукенгшщзхъфывапролджэячсмитьбюё"
_LAYOUTS = (
    str.maketrans(_CYRILLIC_KEYS, _LATIN_KEYS),
    str.maketrans(_LATIN_KEYS, _CYRILLIC_KEYS),
)
_LAYOUT_PUNCTUATION = re.escape("".join(key for key in _LATIN_KEYS if not key.isalpha()))
_LAYOUT_COMPONENT = re.compile(rf"(?<!\w)[,.]?[A-Za-z0-9_а-яёА-ЯЁ]+(?:[{_LAYOUT_PUNCTUATION}/{BITS}-]+\w+)*")
_LAYOUT_WORD_PATTERNS = (
    re.compile(r"[А-Яа-яЁё]+"),
    re.compile(rf"[,.]?[A-Za-z]+(?:[{_LAYOUT_PUNCTUATION}][A-Za-z]+)?"),
)
_LAYOUT_CASED = tuple(
    layout | {ord(chr(key).upper()): ord(chr(value).upper())
              for key, value in layout.items() if chr(key).islower()}
    for layout in _LAYOUTS
)
_LAYOUT_NUMBER = re.compile(rf"\d+(?:[./{BITS}-]\d+)*")


def _one_edit_phrase(typed, known):
    differs = [(left, right) for left, right in zip(typed, known) if left != right]
    if len(differs) != 1:
        return False
    left, right = differs[0]
    shortest = min(len(left), len(right))
    if shortest < 2 or not (left.isalpha() and right.isalpha()):
        return False
    if shortest < 4 and not any(actual == expected and len(expected) >= 4 and expected.isalpha()
                               for actual, expected in zip(typed, known)):
        return False
    return one_edit(left, right)


def _two_edits(left, right):
    if abs(len(left) - len(right)) > 2:
        return False
    previous = list(range(len(right) + 1))
    two_rows_ago = None
    for i, char in enumerate(left, 1):
        current = [i]
        for j, other in enumerate(right, 1):
            cost = min(current[-1] + 1, previous[j] + 1, previous[j - 1] + (char != other))
            if i > 1 and j > 1 and char == right[j - 2] and left[i - 2] == other:
                cost = min(cost, two_rows_ago[j - 2] + 1)
            current.append(cost)
        if min(current) > 2:
            return False
        two_rows_ago, previous = previous, current
    return previous[-1] <= 2


def _two_edit_phrase(typed, known):
    differences = [(left, right) for left, right in zip(typed, known) if left != right]
    if not differences or any(not (left.isalpha() and right.isalpha()) or max(len(left), len(right)) > 24
                              for left, right in differences):
        return False
    if len(differences) == 1:
        left, right = differences[0]
        minimum = 7 if len(typed) == 1 else 5
        return min(len(left), len(right)) >= minimum and _two_edits(left, right)
    return (len(differences) == 2 and any(len(right) >= 5 for _, right in differences)
            and all(min(len(left), len(right)) >= 3 and one_edit(left, right) for left, right in differences))


def _typo_canonical(words):
    """Unique reviewed name within one or two edits of a phrase."""
    if len(words) > 1:
        corrections = {canonical for variant, canonical in _RECOVERY_FORMS.items()
                       if len(words) == len(variant) and _one_edit_phrase(words, variant)}
        if len(corrections) == 1:
            return corrections.pop()
        if corrections:
            return None
    corrections = {canonical for variant, canonical in _RECOVERY_FORMS.items()
                   if len(variant) == len(words) and _two_edit_phrase(words, variant)}
    return corrections.pop() if len(corrections) == 1 else None


def reviewed_target(word):
    """Catalog term for a reviewed name within two edits of a single word."""
    canonical = _typo_canonical((word,))
    return text_key(canonical).split()[0] if canonical else None


def _recover_phrase(original, words):
    canonical = _RECOVERY_FORMS.get(words)
    if "/" in original:
        return (canonical, "alias") if canonical == "КриптоПро CSP" and original.count("/") == 1 else None
    if canonical:
        before, after = text_key(original), text_key(canonical)
        if before == after:
            return None
        method = "separator" if _RECOVERY_SEPARATOR.sub("", before) == _RECOVERY_SEPARATOR.sub("", after) else "alias"
        return canonical, method

    joined = "".join(words)
    names = _RECOVERY_JOINED.get(joined, ())
    if names:
        return (next(iter(names)), "separator") if len(names) == 1 else None

    if any(_MIXED_WORD.fullmatch(word) for word in words):
        names = _RECOVERY_LOOKALIKES.get(joined.translate(_LOOKALIKE_LETTERS), ())
        return (next(iter(names)), "lookalike") if len(names) == 1 else None

    partial_layout = set()
    layout_typo = set()
    for layout in _LAYOUTS:
        mapped = tuple(word.translate(layout) for word in words)
        if mapped == words:
            continue
        if canonical := _RECOVERY_FORMS.get(mapped):
            return canonical, "keyboard_layout"
        # A wrong-layout word may still carry one extra typo: dbyljdc ->
        # виндовс -> виндоус -> Windows. Compose the two steps here instead
        # of requiring a hand-written alias for every misspelling.
        if canonical := _typo_canonical(mapped):
            layout_typo.add(canonical)
        if len(words) > 1:
            for i, word in enumerate(mapped):
                if word != words[i] and (canonical := _RECOVERY_FORMS.get(words[:i] + (word,) + words[i + 1:])):
                    partial_layout.add(canonical)
    if len(layout_typo) == 1 and not partial_layout:
        return layout_typo.pop(), "keyboard_layout_typo"
    if len(partial_layout) == 1:
        return partial_layout.pop(), "keyboard_layout"

    if canonical := _typo_canonical(words):
        return canonical, "alias_typo"
    return None


def recovery_candidates(query: str) -> list[Recovery]:
    """Propose full-query rewrites for recognized aliases without catalog lookup."""
    words = list(WORDS.finditer(query))
    # A rewrite can consume a whole hyphenated name, but it cannot edit a
    # fragment of a larger identifier or consume a digit-bearing component.
    components = [(part.start(), part.end(), any(char.isdigit() for char in part[0]))
                  for part in _RECOVERY_COMPONENT.finditer(query)]
    candidates = []
    start = 0
    while start < len(words):
        end = start + 1
        while end < min(start + _RECOVERY_WIDTH, len(words)) and _RECOVERY_GAP.fullmatch(
                query[words[end - 1].end():words[end].start()]):
            end += 1
        for stop in range(end, start, -1):
            left, right = words[start].start(), words[stop - 1].end()
            if any(left < b and a < right and (has_digit or a < left or right < b)
                   for a, b, has_digit in components):
                continue
            match = _recover_phrase(query[left:right], tuple(text_key(word[0]) for word in words[start:stop]))
            if match:
                canonical, method = match
                corrected = query[:left] + canonical + query[right:]
                candidates.append(Recovery(corrected, corrected, method))
                start = stop
                break
        else:
            start += 1
    return candidates


def _layout_word(word: str) -> tuple[int, str] | None:
    for script, pattern in enumerate(_LAYOUT_WORD_PATTERNS):
        if pattern.fullmatch(word):
            mapped = word.translate(_LAYOUT_CASED[script])
            if mapped.isalpha():
                return script, mapped
    return None


def layout_candidates(query: str) -> list[Recovery]:
    """Swap one alphabet run per candidate. Callers must validate catalog relevance."""
    runs = []
    previous_script = None
    for component in _LAYOUT_COMPONENT.finditer(query):
        word = component[0]
        if _LAYOUT_NUMBER.fullmatch(word):
            continue
        match = _layout_word(word)
        if match is None:
            previous_script = None
            continue
        script, mapped = match
        if script != previous_script:
            runs.append([])
        runs[-1].append((*component.span(), mapped))
        previous_script = script

    candidates = {}
    for run in runs:
        if sum(right - left for left, right, _ in run) < 3:
            continue
        parts = []
        cursor = 0
        for left, right, mapped in run:
            parts.extend((query[cursor:left], mapped))
            cursor = right
        parts.append(query[cursor:])
        corrected = "".join(parts)
        candidates.setdefault(text_key(corrected), Recovery(corrected, corrected, "keyboard_layout"))
    return list(candidates.values())


def layout_variant_terms(query: str, known_terms: frozenset[str] | set[str]) -> str:
    """Rebuild a phrase with layout-swapped words that exist in the catalogue.

    Only words absent from the catalogue vocabulary are repaired; if both the
    typed form and its swap are known, the typed form wins. This prevents a
    correct query from being broadened into unrelated products.
    """
    words = tokens(query)
    replacements = {}
    for word in words:
        if len(word) < 4 or not word.isalpha() or word in known_terms:
            continue
        for candidate in layout_candidates(word):
            mapped = candidate.query
            if mapped in known_terms and mapped != word:
                replacements[word] = mapped
                break
    if not replacements:
        return ""
    return " ".join(replacements.get(word, word) for word in words)


def composed_variant_terms(query, known_terms, doc_count=None, nearby=None):
    """Layout swap with catalog-anchored fuzzy fallback for unknown words.

    Exact layout swaps win first. A swapped word that is absent from the
    catalogue may still be one edit away from a catalogue term (the caller
    supplies those candidates from the pg_trgm/typo_keys index), or one/two
    edits away from a reviewed product name. No edit is accepted without a
    catalogue anchor, and ambiguous candidates are dropped.
    """
    known = {text_key(term) for term in known_terms}
    counts = doc_count or {}
    nearby = nearby or {}
    words = tokens(query)
    replacements = {}
    for word in words:
        if len(word) < 4 or not word.isalpha() or word in known:
            continue
        variants = [candidate.query for candidate in layout_candidates(word)]
        for mapped in variants:
            if mapped != word and mapped in known:
                replacements[word] = mapped
                break
        if word in replacements:
            continue

        near = [term for term in nearby.get(word, ())
                if term in known and any(one_edit(term, mapped) for mapped in variants)]
        if near:
            best = max(near, key=lambda term: (counts.get(term, 0), term))
            top = counts.get(best, 0)
            if sum(counts.get(term, 0) == top for term in near) == 1:
                replacements[word] = best
                continue

        ranked = []
        for mapped in variants:
            target = reviewed_target(mapped)
            if target and target in known:
                ranked.append((-counts.get(target, 0), target))
        if ranked:
            replacements[word] = min(ranked)[1]
    return " ".join(replacements.get(word, word) for word in words) if replacements else ""


@dataclass(frozen=True)
class Intent:
    literal: str
    lexical: str
    alternate: str | None
    kind: str | None
    filters: dict = field(default_factory=dict)
    exact_code: str | None = None
    navigation: str | None = None
    equipment_only: bool = False
    explicit_code: bool = False
    constraints_only: bool = False


def interpret(value: str) -> Intent:
    query = text_key(value)
    code = sku_key(value) if SKU.fullmatch(sku_key(value)) else None
    typed = TYPED_SKU.search(sku_key(value))
    explicit_code = bool(typed and any(char.isdigit() for char in typed["sku"]))
    if explicit_code:
        code = typed["sku"].rstrip(".")
    elif SKU_REFERENCE.search(query) and not REPLACEMENT_REQUEST.search(query):
        quoted_codes = {match["sku"] for match in QUOTED_SKU.finditer(query) if structured_code(match["sku"])}
        if len(quoted_codes) == 1:
            code, = quoted_codes
            explicit_code = True
    if query == "мтс":
        return Intent(query, query, None, None, navigation="https://store.softline.ru/webinar/")
    kind = ("software" if SOFTWARE_INTENT.search(query) or BACKUP_SOFTWARE.match(query)
            else "hardware" if HARDWARE_INTENT.search(query) else None)
    filters = {}
    lexical = query
    stocked = (re.search(r"\b(?:из\s+наличия|только\s+со\s+склада|(?:уже|сейчас|только)\s+есть\s+на\s+складе)\b", query)
               or re.search(r"\b(?:строго|только|нуж\w*|важно|требу\w*)\b[^.?!]{0,52}\bв\s+наличии\b", query))
    if stocked and not re.search(r"\b(?:не\s+(?:нуж\w*|важно)|если\s+появит\w*)\b[^.?!]{0,50}\bв\s+наличии\b", query):
        filters["available"] = True
        lexical = re.sub(r"\b(?:строго\s+|только\s+)?в\s+наличии\b", " ", lexical)
    def price_condition(match):
        bound = match["caution"].strip()
        tail = lexical[match.end():]
        if re.match(r"\s*(?:[$€]|usd\b|eur\b|доллар\w*|евро\b)", tail):
            return match[0]
        scale = (match["scale"] or "").rstrip(".")
        if not match["currency"] and bound in {"не больше", "не меньше", "не выше", "не ниже", "максимум", "максимально"}:
            if not re.search(r"\b(?:бюджет\w*|цен\w*|смет\w*)\b", lexical[max(0, match.start() - 36):match.start()]):
                return match[0]
        if bound == "осталось" and (not match["currency"] or not re.search(r"\b(?:смет\w*|бюджет\w*)\b", query[:match.start()])):
            return match[0]
        if not match["currency"] and bound in {"до", "от"} and not (scale and re.match(r"^\s*(?:[,.;!?]|$)", tail)):
            return match[0]
        amount = Decimal(match["amount"].replace(" ", "") + (match["fraction"] or "").replace(",", "."))
        amount *= 1_000_000 if scale == "млн" else 1000 if scale else 1
        if amount > 1_000_000_000_000:
            return match[0]
        name, combine = ("min_price", max) if bound in {
            "от", "дороже", "не дешевле", "не меньше", "не ниже",
        } else ("max_price", min)
        filters[name] = combine(filters.get(name, amount), amount)
        return " "
    lexical = _PRICE.sub(price_condition, lexical)
    if match := PLATFORM.search(lexical):
        platform = {"линукс": "linux", "виндоус": "windows"}.get(match[1], match[1])
        filters["platform"] = platform
        lexical = lexical[:match.start()] + " " + lexical[match.end():]
    term_qualifies = kind != "hardware" and not re.search(r"\bгаранти\w*\b", query)
    if term_qualifies and (match := MONTHS.search(lexical)):
        months = int(match[1]) if match[1].isdigit() else SPOKEN_NUMBERS[match[1]]
        filters["duration"] = f"{months} мес."
        lexical = re.sub(r"\bна\s*$", "", lexical[:match.start()]) + " " + lexical[match.end():]
    if term_qualifies and (match := YEAR_DURATION.search(lexical)):
        number = match["number"]
        years = (int(number) if number.isdigit() else SPOKEN_NUMBERS[number]) if number else 1
        months = {"полгода": 6, "полтора года": 18}.get(match["term"], years * 12)
        filters["duration"] = f"{months} мес."
        lexical = YEAR_DURATION.sub(" ", lexical)
    if kind != "hardware" and (match := SEATS.search(lexical)):
        filters["min_seats"] = int(match[1])
        lexical = lexical[:match.start()] + " " + lexical[match.end():]
    if kind != "hardware" and re.search(r"\b(?:вебинар|конференц|эфир|трансляци)\w*\b", query):
        if audience := _AUDIENCE.search(lexical):
            capacity = int(audience["count"].replace(" ", "")) * (1000 if audience["thousands"] else 1)
            filters["min_seats"] = max(filters.get("min_seats", 0), capacity)
    if PERPETUAL_LICENSE.search(lexical) and not re.search(r"\bне\s+" + PERPETUAL_LICENSE.pattern, lexical):
        filters["duration"] = "бессрочная"
        lexical = PERPETUAL_LICENSE.sub(" ", lexical)
    full = _FULL_LICENSE.search(lexical)
    if full and not re.search(r"\b(?:без|кроме|не)\s+$", lexical[:full.start()]):
        filters["license_type"] = "полная версия"
        lexical = lexical[:full.start()] + " " + lexical[full.end():]
    elif any(not re.search(r"\b(?:без|кроме|не)\s+(?:ежегодн\w*\s+|автоматическ\w*\s+)?$", query[:match.start()])
             and not _EXCLUDED_LICENSE.search(re.split(r"[.!?;]", query[match.end():], maxsplit=1)[0])
             for match in _RENEWAL.finditer(query)):
        filters["license_type"] = "продление"
        lexical = re.sub(r"\b(?:продлить|продлеваем|переподписать)(?:\s+(?:лицензи\w*|подписк\w*)\s+на)?\b", " ", lexical)
    if kind == "software" and re.search(r"\bос\b", query) and re.search(r"\bсервер\w*\b", query) and not re.search(r"\b(?:подписк|поддержк|обновлен)\w*", query):
        filters.setdefault("license_type", "полная версия")
    if query in {"сервер", "серверы", "купить сервер", "серверное оборудование"}:
        lexical = "сервер"
    content = SPACE.sub(" ", lexical).strip()
    constraints_only = bool(filters) and not tokens(content)
    lexical = content or query
    normalized = lexical
    for pattern, replacement in ALIAS_PATTERNS:
        normalized = pattern.sub(replacement, normalized)
    if normalized == "365":
        normalized = "microsoft 365"
    accessory = re.search(r"\b(?:опци\w*|шасси|адаптер\w*|платформ\w*)\b|\bсерверн\w+\s+стойк\w*|\bстойк\w*\s+для\s+сервер\w*", query)
    return Intent(query, lexical, normalized if normalized != lexical else None, kind, filters, code,
                  equipment_only=kind == "hardware" and not accessory, explicit_code=explicit_code, constraints_only=constraints_only)
