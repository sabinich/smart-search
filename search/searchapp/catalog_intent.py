"""Classify conversational searches against the current catalogue taxonomy."""
import re

from .normalize import text_key, tokens
from .topics import Topic


_CLAUSE = re.compile(r'[;!?\n]+|\.(?=\s)|,(?=\s+(?:а\s+|но\s+)?(?:нуж|ищ|хот|подбир|закуп|заказ|треб))')
_REQUEST = re.compile(r'(?<!\w)(?P<negative>(?:не|без)\s+)?(?:ищ\w*|нуж\w*|хот\w*|хоч\w*|подбер\w*|подбир\w*|подыск\w*|'
                      r'докупить|дозаказать|закуп\w*|заказ\w*|посовет\w*|покажи\w*|требу\w*|надо|подскаж\w*)\b')
_BACKGROUND = re.compile(r'\b(?:уже\s+(?:есть|постав\w*|куп\w*|запуст\w*|работ\w*|стоят)|не\s+нуж\w*|отказал\w*\s+от)\b')
_SOFTWARE_HEAD = re.compile(
    r'^(?:чтобы\s+)?(?:(?:отдельн\w*|настольн\w*|корпоративн\w*|облачн\w*|локальн\w*|готов\w*|отечественн\w*)\s+){0,3}'
    r'(?:программ(?:а|у|ы|ное\s+(?:средство|обеспечение))|софт|по\s+для|утилит[ауы]|приложени[ея])\b',
    re.IGNORECASE,
)
_SOFTWARE_OPERATION = re.compile(
    r"\b(?:(?:какое|какой)\s+(?:по\s+(?:постав\w*|установ\w*|для)|софт)|"
    r"(?:из|через|с помощью)\s+(?:администраторск\w+|программн\w+|настольн\w+)\s+приложени\w*|"
    r"(?:файл\w*\b.{0,40}\bархив\w*\b.{0,45}\bраспак\w*|"
    r"распак\w*\b.{0,38}\b(?:архив\w*|формат\w*)))\b"
)
_SPEC_REQUIREMENT = re.compile(r'\b(?:только|строго|допустим\w*|допуска\w*|разреш\w*|обязател\w*|'
                               r'поддерж\w*|требу\w*|минимум|максимум|не\s+(?:менее|более|меньше|больше))\b')
_STOP = ('программа программный программное обеспечение товар оборудование инструмент устройство решение комплект система '
         'выбирать ищем выбрать хотим нужен нужно хотеть подбор покупать купить приобрести фирма офис большой '
         'для рабочий компания отдел предприятие компьютерный настольный цифровой дополнительный новый электронный '
         'срок рубль цена бюджет наличие какой какие вариант использовать установка маленький другой прочий')

# Canonical terms are class labels or industry terms used in titles. The
# original query stays intact for exact identity and technical constraints.
_ALIASES = tuple((re.compile(r'\b(?:' + forms + r')\b'), canonical) for forms, canonical in (
    (r'sfp(?:28|\+)?|qsfp(?:28|\+)?|оптическ\w+\s+(?:модул\w*|трансивер\w*)', 'трансиверы'),
    (r'схд|nas\s+enterprise|san\s+(?:storage|хранилищ\w*)', 'сетевые системы хранения данных'),
    (r'нас\s+хранилищ\w*|nas', 'сетевые хранилища nas'),
    (r'свитч\w*|сетев\w+\s+switch(?:es)?', 'коммутаторы'),
    (r'(?:wi[ -]?fi|wifi)\s+ap|(?:беспроводн\w+|отдельн\w+|потолочн\w+)\s+ap|access points?|точк\w+\s+wi[ -]?fi', 'точки доступа'),
    (r'бесперебойни\w*|ups|ибп', 'источники бесперебойного питания'),
    (r'маршрутизатор\w*|вай[ -]?фай\s+роутер\w*', 'роутеры'),
    (r'лан[ -]?карт\w*|сетев\w+\s+(?:адаптер\w*|плат\w*)|ethernet\s+(?:card|adapter)s?', 'сетевые карты'),
    (r'материнк\w*|матплат\w*|motherboards?', 'материнские платы'),
    (r'оперативк\w*|ram\s+module\w*|озу\b(?!\s+для\s+по)', 'оперативная память'),
    (r'видюх\w*|видеоплат\w*|graphics cards?|gpu\s+card', 'видеокарты'),
    (r'ссд\w*|ssd(?:[ -]шк\w*)?|твердотельни\w*', 'внутренние твердотельные накопители'),
    (r'жестк\w+\s+дис(?:к|ков)\w*|жесткач\w*|винчестер\w*', 'жесткие диски'),
    (r'ноуты|ноут\w*\s+в\s+командировк\w*|лэптоп\w*|laptops?', 'ноутбуки'),
    (r'мини[ -]?(?:пк|pc|компьютер\w*)|nettops?', 'неттопы'),
    (r'спикерфон\w*|speakerphone\w*', 'спикерфоны'),
    (r'веб[ -]?кам\w*|webcams?', 'вебкамеры'),
    (r'сканер\w*\s+(?:для\s+)?штрих[ -]?код\w*|(?:считыв|сканир)\w*(?:\s+\w+){0,2}\s+штрих[ -]?код\w*|barcode scanners?', 'сканеры штрихкодов'),
    (r'тсд|терминал\w*\s+сбор\w*\s+данн\w*', 'терминалы сбора данных'),
    (r'этикеточн\w+\s+принтер\w*|принтер\w*\s+(?:для\s+)?этикет\w*', 'принтеры этикеток'),
    (r'мфуш\w*|мфу|многофункциональн\w+\s+устройств\w+', 'принтеры мфу'),
    (r'уничтожител\w*\s+(?:бумаг\w*|документ\w*)|шреддер\w*', 'шредеры'),
    (r'блок\w*\s+питан\w*\s+комп(?:а|ьютер\w*)|компьютерн\w+\s+бп', 'блоки питания'),
    (r'кулер\w*\s+(?:для\s+)?процессор\w*|охлаждени\w*\s+процессор\w*', 'системы охлаждения'),
    (r'флеш\w*|флэш\w*|usb\s+stick\w*', 'флешки usb'),
    (r'юсб\s+хаб\w*|usb[ -]?хаб\w*|usb[ -]?hub\w*', 'usb концентраторы'),
    (r'ip[ -]?камер\w*|сетев\w+\s+камер\w*|ip cameras?', 'ip видеокамеры'),
    (r'идентификатор\w*\s+контроля\s+доступ\w*|скуд', 'контроль доступа'),
    (r'проводн\w+\s+сетев\w+\s+порт\w*', 'сетевые карты'),
    (r'облачн\w+\s+сетев\w+\s+утилит\w*|сетев\w+\s+утилит\w*\s+как\s+saas', 'сетевые утилиты saas'),
    (r'служебн\w+\s+программ\w*|системн\w+\s+(?:утилит\w*|инструмент\w*)', 'системные утилиты'),
))


def requested_text(value):
    source = text_key(value)
    clauses = [clause.strip(' ,:-') for clause in _CLAUSE.split(source)]
    requested = []
    relevant = []
    for clause in clauses:
        cues = list(_REQUEST.finditer(clause))
        affirmative = [cue for cue in cues if not cue['negative']]
        if affirmative:
            # Keep the request noun phrase. Prior mentions may describe equipment already owned.
            tail = clause[affirmative[0].end():].strip(' ,:-')
            if len(tokens(tail)) >= 1:
                requested.append(tail)
        if not cues or affirmative:
            if clause and not _BACKGROUND.search(clause):
                relevant.append(clause)
    return ' '.join(requested or relevant) or source


def requested_spec_text(value):
    source = text_key(value)
    subject = requested_text(source)
    qualifications = [clause.strip() for clause in _CLAUSE.split(source)
                      if clause.strip() not in subject and _SPEC_REQUIREMENT.search(clause)
                      and not _BACKGROUND.search(clause) and not _REQUEST.search(clause)]
    return '; '.join((subject, *qualifications))


def requests_software(value):
    for clause in _CLAUSE.split(text_key(value)):
        if _BACKGROUND.search(clause):
            continue
        if _SOFTWARE_OPERATION.search(clause) and not re.search(
                r'\b(?:не|без)\s+(?:нуж\w*|хоч\w*|надо|распак\w*|устанав\w*)', clause):
            return True
        cues = list(_REQUEST.finditer(clause))
        if cues and any(not cue["negative"] and _SOFTWARE_HEAD.match(clause[cue.end():].lstrip(" ,:-"))
                        for cue in cues):
            return True
    return False


def focused_terms(value):
    subject = requested_text(value)
    for pattern, canonical in _ALIASES:
        subject = pattern.sub(canonical, subject)
    return subject


_CATEGORY_MATCH = """
WITH words AS (
    SELECT tsvector_to_array(to_tsvector('pg_catalog.russian', %(q)s)) AS query,
           tsvector_to_array(to_tsvector('pg_catalog.russian', %(stop)s)) AS filler
), labels AS (
    SELECT c.category_id,c.name,c.kind,c.label_norm,
        ARRAY(SELECT word FROM unnest(c.lexemes) word WHERE length(word)>=2 AND NOT word=ANY(words.filler)) AS terms,
        words.query,
        ARRAY(SELECT word FROM unnest(words.query) word
              WHERE length(word)>=2 AND NOT word=ANY(words.filler)) AS query_terms
    FROM catalog_query_categories c CROSS JOIN words
    WHERE c.lexemes && words.query AND (%(scope)s::text[] IS NULL OR c.category_id=ANY(%(scope)s))
      AND (%(kind)s::text IS NULL OR c.kind=%(kind)s)
      AND (%(available)s::boolean IS NULL OR CASE WHEN %(available)s THEN c.has_available ELSE c.has_unavailable END)
), evidence AS (
    SELECT labels.*, cardinality(terms) AS width,
           (SELECT count(*) FROM unnest(terms) w WHERE w=ANY(query)) AS overlap,
           strpos(%(q)s,regexp_replace(label_norm,'[()]','','g'))>0 AS literal
    FROM labels WHERE terms && query
), likely AS (
    SELECT *, (5*overlap + CASE WHEN overlap=width THEN 8 ELSE 0 END
                         + CASE WHEN literal THEN 4 ELSE 0 END - 3*(width-overlap))::int AS score
    FROM evidence
    WHERE ((overlap=width AND width>0) OR (overlap>=2 AND overlap>=width-1))
      AND (width>1 OR query_terms <@ terms)
      AND (%(named_class)s IS FALSE OR (overlap=width AND width>=2))
), dedup AS (
    SELECT DISTINCT ON (category_id,kind) * FROM likely ORDER BY category_id,kind,score DESC
)
SELECT category_id,name,score,kind FROM dedup
ORDER BY score DESC,width DESC,category_id LIMIT 8
"""


def topic_candidates(rows, subject=""):
    if not rows or rows[0]['score'] < 12:
        return []
    ceiling = rows[0]['score']
    preferred = [row for row in rows if row['score'] >= ceiling - 2][:3]
    topics = []
    for row in preferred:
        name = text_key(row["name"])
        title_pattern = ""
        if "медиаконвертеры" in name and "трансиверы" in name:
            if re.search(r"\bтрансивер\w*\b", subject):
                title_pattern = r"\mтрансивер[[:alpha:]]*|\mмодул[[:alpha:]]*[ ]+(?:qsfp|sfp)"
            elif re.search(r"\bмедиаконвертер\w*\b", subject):
                title_pattern = r"\mмедиаконвертер"
        topics.append(Topic(row['name'], '^' + re.escape(name) + '$', re.compile(''), title_pattern,
                            kind=row['kind'], category_id=row.get('category_id')))
    return topics


def catalogue_topics(conn, subject, params, *, named_class=False):
    if not subject:
        return []
    rows = conn.execute(_CATEGORY_MATCH, {'q': subject, 'stop': _STOP, 'available': params['available'],
                                          'kind': params['kind'], 'scope': params['category_scope'],
                                          'named_class': named_class}).fetchall()
    return topic_candidates(rows, subject)
