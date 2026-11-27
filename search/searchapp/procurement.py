"""Conservative extraction of product names and capabilities from procurement queries."""
import re
from dataclasses import dataclass, replace
from itertools import islice

from .normalize import Intent, compact_query, interpret, one_edit, structured_code, text_key, tokens


_SUPPLIER_ROLE = r'(?:вендора|производителя|производства|разработчика)'
_NAMED_VENDOR = (
    r'(?:(?:только|строго|обязательно)\s+(?:вендор|производитель|изготовитель|бренд|марк[ау])|'
    r'(?:вендор|производитель|изготовитель|бренд|марк\w*)\s*(?:[:–-]|обязательно|строго|только)|'
    r'(?:марку|бренд|производителя)\s+согласова\w*\s*[:–-]\s*(?:строго|только)?)'
)
_SUPPLIER = re.compile(rf'\b(?:от(?:\s+(?:{_SUPPLIER_ROLE}|компании))?|у|{_SUPPLIER_ROLE}|{_NAMED_VENDOR})\s+')
_QUOTED = re.compile(r'[«“"]([^»”"]{2,100})[»”"]')
_PURCHASE = re.compile(
    r'(?:\A|[.,:;?!]\s*|\s+)'
    r'(?:интересу(?:ет|ют|емся)|смотрим|рассматриваем|уточняем\s+(?:стоимость|цену)|'
    r'подскажите(?:,?\s+пожалуйста)?|ищ(?:у|ем)|нуж(?:ен|на|но|ны)|'
    r'требу(?:ется|ются)|подбираем|подыскиваем|хотим\s+(?:взять|купить|заказать)|закупаем|возьмем|подойдет)\s+',
)
_PREFIX = re.compile(r'^(?:(?:полную|новую|обычную|электронную|первичную)\s+)?(?:лицензи\w*|лицух\w*|поставк\w*|цен\w*|стоимость)(?:\s+на|\s+для)?\s+')
_TAIL = re.compile(r'\s+для\s+(?:договора\s+на\s+поставку\b.*|закупки\b.*|оформления\s+заказа\b.*)$')
_TYPE = {
    'техподдержка': r'\b(?:техподдержк\w*|техническ\w+\s+поддержк\w*)\b',
    'обновление': r'\bобновлени\w*\b',
    'подписка': r'\bподписк\w*\b',
}
_IDENTITY_EXTRA = re.compile(r'\s*(?:\(\s*(?:лицензи|техподдержк|обновлени|подписк)\w*[^()]{0,34}|(?:лицензи|техподдержк|обновлени|подписк)\w*)\)?\s*$')
_CONCEPTS = {
    'резервное копирование': r'\b(?:б[эе]кап\w*|резервк\w*|бэ\s+кап\w*|резервн\w+\s+(?:копи\w*|бэкап\w*)|backup)\b',
    'антивирус': r'\b(?:антивирь|антивирус\w*|(?:защит\w*|оборон\w*)\s+от\s+(?:вирус\w*|вредонос\w*)|ловить\s+вирусы)\b',
    'межсетевой экран': r'\b(?:фа[йе]рвол[л]?\w*|firewall|межсетев\w+\s+экран\w*|нгфв|ngfw)\b',
    'удаленный доступ': r'\b(?:удаленк\w*|удаленн\w+\s+(?:доступ\w*|управлен\w*)|подключ\w*\s+к\s+(?:чужим|рабочим)\s+(?:пк|компьютер\w*))\b',
    'виртуализация': r'\b(?:гипервизор\w*|поднять\s+виртуал\w*|платформ\w+\s+виртуализац\w*)\b',
    'электронная подпись': r'\b(?:эцп|кэп|укэп|электронн\w+\s+подпис\w*|подписыват\w*\s+(?:отчет\w*|документ\w*))\b',
    'система проектирования': r'\b(?:сапр|система\s+автоматизированного\s+проектирования)\b',
    'система управления базами данных': r'\b(?:субд|систем\w+\s+управлени\w+\s+баз\w+(?:\s+данных)?)\b',
}
_TASK_MARKER = re.compile(r'\b(?:нуж\w+|ищ\w+|хот\w+|средство|чтобы|чтоб|для|задач\w+|надо|подберите|подбира\w+)\b')
_NEGATIVE = re.compile(r'\b(?:не|без)\s+(?:(?:нуж\w+|хотим|надо)\s+)?$')
_TRAILING_ORG = re.compile(r'[\s,;:!?]+$')
_TRANSLITERATION = str.maketrans(dict(zip('абвгдежзийклмнопрстуфхцчшщъыьэюя', (
    'a','b','v','g','d','e','zh','z','i','y','k','l','m','n','o','p','r','s','t','u','f','kh','ts','ch','sh','sch','','y','','e','yu','ya',
), strict=True)))


@dataclass(frozen=True)
class SupplierCandidate:
    name: str
    identity: str


def supplier_candidates(query):
    """Generate possible literal vendor names; the catalog resolves their meaning."""
    query = text_key(query)
    candidates = {}
    for match in reversed(list(_SUPPLIER.finditer(query))[-4:]):
        if match.start() == 0 and match[0].strip() == 'у':
            request = next(_PURCHASE.finditer(query, match.end()), None)
            if request:
                name = query[match.end():request.start()].strip(' ,.!?')
                candidates.setdefault(name, SupplierCandidate(name, query[request.start():].strip(' ,')))
            continue
        tail = list(islice(re.finditer(r'\S+', query[match.end():]), 12))
        for word in reversed(tail):
            candidate = _TRAILING_ORG.sub('', query[match.end():match.end() + word.end()])
            for variant in (candidate, candidate.removesuffix('.'), candidate.rstrip('.'), candidate.strip('«»"')):
                if len(variant) >= 2:
                    candidates.setdefault(variant, SupplierCandidate(variant, query[:match.start()].strip(' ,')))
    return list(candidates.values())


def product_text(lexical, *, scoped=False):
    """Take a quoted or requested identity while preserving constraints outside it."""
    quoted = list(_QUOTED.finditer(lexical))
    if len(quoted) == 1:
        core = _IDENTITY_EXTRA.sub('', quoted[0][1])
        return core.strip(' ,.;:«»"()') or lexical, True
    words = list(_PURCHASE.finditer(lexical))
    if not words:
        return (_TAIL.sub('', lexical), scoped)
    # A later request clause usually names the product after describing the job.
    core = _IDENTITY_EXTRA.sub('', _PREFIX.sub('', _TAIL.sub('', lexical[words[-1].end():])))
    core = re.sub(r'[«»“”"]', ' ', core).strip(' ,.;:()')
    return (core, scoped) if len(tokens(core)) else (lexical, False)


def prepare_intent(conn, intent: Intent) -> tuple[Intent, dict]:
    if (structured_code(intent.exact_code) and not intent.explicit_code) or intent.navigation:
        return intent, {}
    candidates = supplier_candidates(intent.lexical)
    if intent.alternate:
        candidates += supplier_candidates(intent.alternate)
    if candidates:
        rows = conn.execute('''
            SELECT name FROM unnest(%s::text[]) AS candidate(name)
            WHERE EXISTS (SELECT 1 FROM catalog_offers o WHERE lower(o.vendor)=candidate.name)
        ''', ([item.name for item in candidates],)).fetchall()
        vendors = {row['name'] for row in rows}
        supplier = next((item for item in candidates if item.name in vendors), None)
    else:
        supplier = None
    source = supplier.identity if supplier else intent.lexical
    core, named = product_text(source, scoped=supplier is not None)
    unknown_supplier = bool(candidates and not supplier and re.search(
        rf'[»”"]\s+(?:от|{_SUPPLIER_ROLE})\s+|\b(?:от\s+{_SUPPLIER_ROLE}|{_NAMED_VENDOR})\s+', intent.lexical,
    ))
    if not supplier and not named and not unknown_supplier:
        return intent, {}
    constraints = dict(intent.filters)
    if supplier:
        constraints['vendor'] = supplier.name
    for license_type, pattern in _TYPE.items():
        condition = re.search(pattern, core if not named else intent.literal)
        if condition and not re.search(r'\b(?:без|не)\s+' + pattern, intent.literal):
            constraints.setdefault('license_type', license_type)
    parsed = interpret(core)
    # A descriptive lead-in can mention a server even when the named product is not hardware.
    scoped_intent = replace(intent, lexical=parsed.lexical, alternate=parsed.alternate,
                            kind=parsed.kind, equipment_only=parsed.equipment_only, filters=constraints)
    return scoped_intent, {'named': named, 'source': compact_query(core), 'supplier': bool(supplier),
                           'quoted': bool(_QUOTED.search(source)),
                           'unknown_supplier': unknown_supplier,
                           'acronym': 3 <= len(core) <= 6 and core.isalpha(),
                           'context': commerce_context(intent.literal)}


def commerce_context(query):
    """A positive signal on the offer title or its category, never a substitute for identity."""
    if re.search(r'\b(?:виртуальн\w+\s+инфраструктур\w*|платформ\w+\s+виртуализац\w*)\b', query):
        return r'виртуал|virtual|\minfrastructure\M'
    if re.search(r'\b(?:рабочи\w*\s+(?:компьютер\w*|станци\w*)|десктоп\w*)\b', query):
        return r'десктоп|desktop|рабочи[[:alpha:]]+ (компьютер|станци)'
    if re.search(r'\b(?:операционн\w+\s+систем\w*|ос)\s+для\s+сервер\w*\b', query):
        return r'серверн|\mсервер\M|\mserver\M'
    return ''


def capability(query):
    query = text_key(query)
    matches = []
    for concept, pattern in _CONCEPTS.items():
        found = re.search(pattern, query)
        if found:
            if _NEGATIVE.search(query[:found.start()]):
                return None
            matches.append((concept, found))
    if len(matches) != 1:
        return None
    concept, found = matches[0]
    return concept if found[0] == query.strip(' ,.?!') or len(tokens(query)) <= 2 or _TASK_MARKER.search(query) else None


def _fold(word):
    word = word.translate(_TRANSLITERATION)
    for old, new in (('ph', 'f'), ('ck', 'k'), ('qu', 'kv'), ('x', 'ks'), ('ee', 'i'), ('c', 'k')):
        word = word.replace(old, new)
    return word


def alias_key(text):
    return "".join(map(_fold, tokens(text)))


def same_alias(source, target):
    left = alias_key(source)
    return bool(left and left == alias_key(target))


def title_evidence(identity, title, vendor):
    """Score a name, transliterated phrase, or initials against an actual offer title."""
    words = tokens(identity)
    if not 1 <= len(words) <= 9:
        return 0
    label = tokens(title)
    brand = tokens(vendor)
    if brand and label[:len(brand)] == brand:
        label = label[len(brand):]
    if not label:
        return 0
    folded = [_fold(word) for word in words]
    if not all(folded):
        return 0
    expected_length = len(words)
    result = 0
    for start in range(min(5, len(label))):
        candidate = label[start:start + expected_length]
        if len(candidate) == expected_length:
            observed = [_fold(word) for word in candidate]
            if candidate == words:
                result = max(result, 100 - start * 4)
            elif observed == folded:
                result = max(result, 88 - start * 4)
            elif expected_length >= 2 and sum(a != b for a, b in zip(observed, folded, strict=True)) == 1:
                if any(len(a) >= 5 and len(b) >= 5 and a.isalpha() and b.isalpha() and one_edit(a, b)
                       for a, b in zip(observed, folded, strict=True) if a != b):
                    result = max(result, 72 - start * 4)
        if expected_length == 1 and 3 <= len(words[0]) <= 6 and words[0].isalpha():
            initials = ''.join(word[0] for word in label[start:start + len(words[0])])
            if _fold(initials) == folded[0]:
                result = max(result, 75 - start * 4)
    return result
