"""Small, inventory-scoped completion queries for keyboard and widget clients."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from math import log1p
import re
import unicodedata

from .category_overview import CategoryOverview
from .inventory_selection import stem
from .topics import Topic
from .guidance import is_repeated_input
from .model_diversity import model_code_for_generic_title
from .normalize import one_edit, known_name_prefixes, layout_candidates, recovery_candidates, text_key
from .offers import CATALOG_FAMILY_TITLES, ELIGIBLE


def _categories(condition, order):
    return f"""
SELECT c.category_id, c.name, hit.kind
FROM catalog_categories c
JOIN LATERAL (
    SELECT o.kind FROM catalog_offers o WHERE o.category_id=c.category_id AND o.price > 0 AND {ELIGIBLE} LIMIT 1
) hit ON TRUE
WHERE cardinality(c.path) BETWEEN 2 AND 3 AND length(c.name)<96 AND {condition}
ORDER BY {order},c.category_id LIMIT 3
"""


_CATEGORY_PREFIX = _categories("replace(lower(c.name),'ё','е') LIKE %(prefix)s", "length(c.name),c.name")
_CATEGORY_DEFAULTS = _categories("c.name = ANY(%(defaults)s)", "array_position(%(defaults)s,c.name)")


def _offer_prefix(match):
    return f"""
    SELECT title,kind,doc_key FROM (
        SELECT DISTINCT ON (o.doc_key) o.title,o.kind,o.doc_key
        FROM catalog_offers o WHERE {match} AND {ELIGIBLE}
        ORDER BY o.doc_key,length(o.title),o.title,o.offer_id
    ) matched
    ORDER BY length(title),title,doc_key LIMIT 10
    """


_TITLE_PREFIX = _offer_prefix("""
    o.title_fts_simple @@ to_tsquery('pg_catalog.simple', %(first_word)s)
    AND o.title_norm LIKE %(prefix)s
""")
_WORD_PREFIX = _offer_prefix("o.title_fts_simple @@ to_tsquery('pg_catalog.simple', %(ts_prefix)s)")
_RECOVERY_DRAFT = re.compile(r"[\w ./'’+-]+")
_DEFAULTS = {
    'hardware': ('Ноутбуки', 'Коммутаторы', 'Мониторы', 'ИБП (Источники бесперебойного питания)'),
    'software': ('Антивирусы для организаций', 'Программное обеспечение для резервного копирования', 'Операционные системы'),
    None: ('Ноутбуки', 'Антивирусы для организаций', 'Коммутаторы', 'Мониторы',
           'Программное обеспечение для резервного копирования'),
}


def literal_prefix(value):
    return value.replace('\\', '\\\\').replace('%', r'\%').replace('_', r'\_') + '%'


def token_prefix(value):
    words = value.split()
    if not 1 <= len(words) <= 5 or len(words[-1]) < 3 or not all(word.isalnum() for word in words):
        return None
    return ' <-> '.join(words[:-1] + [words[-1] + ':*'])


def _title_rows(conn, prefix, params):
    # The leading lexeme uses the existing offer-title index before verifying the literal prefix.
    if first_word := re.search(r"[^\W_]+", prefix):
        return conn.execute(_TITLE_PREFIX, {**params, 'prefix': literal_prefix(prefix),
                                            'first_word': first_word[0] + ':*'}).fetchall()
    return []


def _category_choice(row):
    return {'title': row['name'], 'query': row['name'], 'kind': row['kind'], 'category_id': row['category_id']}


def complete(conn, original, intent, params, *, overview=None):
    if any(unicodedata.category(char).startswith("C") and not char.isspace() for char in original):
        return []
    prefix = intent.alternate or intent.literal
    if not prefix:
        if params['available'] is not True or params['category_scope'] == []:
            return []
        rows = conn.execute(_CATEGORY_DEFAULTS, {**params, 'defaults': list(_DEFAULTS[params['kind']])}).fetchall()
        return [_category_choice(row) for row in rows]
    if len(prefix) < 2 or not any(char.isalnum() for char in prefix) or is_repeated_input(prefix):
        return []
    # Selecting a suggestion replaces the draft. Keep conditions that are only present in the draft intact.
    if intent.filters or intent.explicit_code or params['hardware_specs'] or params['category_scope'] == []:
        return []
    rows = conn.execute(_CATEGORY_PREFIX, {**params, 'prefix': literal_prefix(prefix)}).fetchall()
    choices = {text_key(row['name']): _category_choice(row) for row in rows}

    def add(rows, matched_prefix):
        for row in rows:
            family_title = CATALOG_FAMILY_TITLES.get(row['doc_key'].removeprefix('family:'))
            title = family_title if family_title and text_key(family_title).startswith(matched_prefix) else row['title']
            if 1 <= len(title) <= 240:
                choices.setdefault(text_key(title), {'title': title, 'query': title, 'kind': row['kind']})

    title_rows = _title_rows(conn, prefix, params)
    add(title_rows, prefix)
    if len(choices) < 6 and (not title_rows or ' ' not in prefix) and (ts_prefix := token_prefix(prefix)):
        add(conn.execute(_WORD_PREFIX, {**params, 'ts_prefix': ts_prefix}).fetchall(), prefix)
    if not choices and _RECOVERY_DRAFT.fullmatch(prefix):
        repaired = recovery_candidates(original)[:2] or layout_candidates(original)[:1]
        variants = tuple(candidate.query for candidate in repaired) + known_name_prefixes(prefix)
        for candidate in dict.fromkeys(variants):
            normalized = text_key(candidate)
            if normalized == prefix:
                continue
            add(_title_rows(conn, normalized, params), normalized)
            if choices:
                break
    if not choices and overview and (topic := overview.match(original)):
        correction = topic.correction(original)
        if correction and params["kind"] in (None, topic.kind):
            scoped = topic.parameters({**params, "cap": 1})
            if scoped["category_scope"] and topic.rows(conn, scoped):
                return [{"title": correction, "query": correction, "kind": topic.kind}]
    return list(choices.values())[:6]


# Descriptive headings come from the first field of bullet-separated feed
# descriptions. Free-form prose and model numbers do not become class names.
_TYPE_LABEL = re.compile(r"[а-яa-z][а-яa-z -]{2,52}", re.I)
_BROWSE_STOP = set("""
а без будет бы в вам весь во вот все где да для до его если еще есть за и из или им как какие какой
к какую кто ли мне мы на надо нам не нет нужно нужен нужна нужны ни но о он от по под пожалуйста
подскажите подобрать подберите покажите приобрести при про с со там только то у через чем что чтобы
ищу ищем хочу хотим выбрать подбираем подбираю товар товары устройство оборудование решение продукт
работе работы офис офиса компьютере обычный модели именно требуется машинку машинка машина оборудовать""".split())


def _browse_terms(text):
    return {stem(w) for w in re.findall(r"[а-яa-z0-9]+", text_key(text))
            if len(w) > 1 and w not in _BROWSE_STOP}


@dataclass(frozen=True)
class BrowseMatch:
    topic: Topic
    score: float
    label_hits: int
    complete: bool


class BrowseCatalog:
    """Search catalog class names, inventory-derived synonyms and evidenced subtypes."""

    @classmethod
    def load(cls, conn, profiles):
        rows = conn.execute("""
            SELECT o.category_id,c.name,o.kind,o.vendor,o.title,
                   CASE WHEN strpos(left(o.description,120),'•')>0
                        THEN btrim(split_part(o.description,'•',1)) ELSE '' END AS heading,
                   coalesce(o.attributes->'Тип','[]') || coalesce(o.attributes->'Тип устройства','[]')
                   || coalesce(o.attributes->'Тип товара','[]') AS types
            FROM catalog_offers o JOIN catalog_categories c USING(category_id)
            WHERE o.kind='hardware' AND o.available AND o.price>0
            UNION ALL
            SELECT DISTINCT category_id,name,kind,'','','','[]'::jsonb FROM catalog_query_categories
            WHERE kind='software' AND (has_available OR name ~* '^операционные системы')
        """).fetchall()
        return cls(rows, profiles)

    def __init__(self, rows, profiles):
        self.topics = {}
        self.vendors = defaultdict(set)
        self.vendor_sections = defaultdict(Counter)
        self.labels = defaultdict(set)
        self.words = defaultdict(set)
        self.postings = defaultdict(set)
        self.label_vocab = set()
        self.vendor_leads = defaultdict(set)
        self.stem_neighbors = defaultdict(set)
        self.usage = defaultdict(set)
        categories, counts, aliases, prefix_hits = {}, Counter(), Counter(), Counter()
        class_prefixes = defaultdict(Counter)
        headings = Counter()
        for row in rows:
            cid, name, kind = row["category_id"], row["name"], row["kind"]
            categories[cid] = kind
            vendor = text_key(row["vendor"])
            self.vendors[cid].add(vendor)
            self.vendor_sections[vendor][cid, text_key(name)] += 1
            self._add(cid, name, kind, "")
            counts[cid] += 1
            title = text_key(row["title"])
            words = re.findall(r"[\w-]+", title)[:len(name.split())]
            if words and _browse_terms(" ".join(words)) == _browse_terms(name):
                class_prefixes[cid, name, kind][" ".join(words)] += 1
            headings[cid, text_key(row["heading"])] += 1
            for label in {row["heading"], *(row["types"] or [])}:
                label = text_key(label)
                if not _TYPE_LABEL.fullmatch(label) or len(label.split()) > 5:
                    continue
                aliases[cid, label] += 1
                if re.match(re.escape(label) + r"\b", title):
                    prefix_hits[cid, label] += 1
        for (cid, name, kind), prefixes in class_prefixes.items():
            if 2 * prefixes.total() >= counts[cid] and len(prefixes) <= 8:
                pattern = "^(?:" + "|".join(map(re.escape, sorted(prefixes))) + r")\M"
                self._add(cid, name, kind, pattern)
        for cid, label in sorted(aliases):
            if prefix_hits[cid, label]:
                self._add(cid, label.capitalize(), categories[cid], "^" + re.escape(label) + r"\M")
            elif 2*headings[cid, label] >= counts[cid]:
                self._add(cid, label.capitalize(), categories[cid], "")
        for p in profiles:
            if p.category_id in categories:
                self._add(p.category_id, p.label, categories[p.category_id], p.title_pattern,
                          " ".join((*p.capabilities, *p.examples)))
        self.overview = CategoryOverview(rows, self.topics)
        for name in self.vendor_sections:
            if name:
                self.vendor_leads[name.split()[0]].add(name)
        for label in self.labels.values():
            self.label_vocab.update(label)
        for key, words in self.words.items():
            for word in words:
                self.postings[word].add(key)
                if len(word) >= 7 and not word.isascii():
                    self.stem_neighbors[word[:6]].add(key)

    def _add(self, cid, label, kind, pattern, context=""):
        key = (cid, text_key(label))
        self.topics[key] = Topic(label, "", re.compile(""), pattern, kind, cid)
        self.labels[key] = _browse_terms(label)
        self.words[key].update(self.labels[key] | _browse_terms(context))
        self.usage[cid].update(self.words[key])

    def brand(self, text):
        text = text_key(text)
        words = set(re.findall(r"[а-яa-z0-9-]+", text))
        names = set()
        for lead in words & self.vendor_leads.keys():
            candidates = self.vendor_leads[lead]
            full = {name for name in candidates if re.search(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])", text)}
            if full - {lead}:
                names.update(full - {lead})
            elif len(lead) >= 3 and (len(candidates) == 1 or lead in candidates):
                names.update(candidates)
        if not names:
            return None
        names = sorted(set(names))
        return names[0] if len(names) == 1 else names

    def rank(self, text, *, vendor=None, scope=None, kind=None, semantic=None, answer=False, context=""):
        query = _browse_terms(text)
        if answer:
            purchase = re.split(r'\b(?:от|бренд\w*|производител\w*|артикул\w*|модел\w*|sku)\b|[«"]',
                                text_key(text), maxsplit=1)[0]
            purchase_words = _browse_terms(purchase)
            if not purchase_words:
                return []
            for word in purchase_words - self.postings.keys():
                if len(word) < 5 or not word.isalpha() or word.isascii() or word in self.vendor_sections:
                    continue
                near = [w for w in self.label_vocab if one_edit(word, w)]
                if len(near) == 1:
                    query.add(near[0])
        scores = Counter()
        for word in query:
            posting = self.postings.get(word, ())
            weight = log1p(len(self.topics) / (1 + len(posting)))
            if not posting and len(word) >= 7:
                for key in self.stem_neighbors.get(word[:6], ()):
                    scores[key] += 1
            for key in posting:
                scores[key] += weight * (2.8 if word in self.labels[key] else 0.5)
        if semantic and semantic.task_catalog and (embedding := semantic.encode(text, 0.15)) is not None:
            for candidate in semantic.task_catalog.rank(text, embedding, category_scope=scope, limit=8):
                key = (candidate.profile.category_id, text_key(candidate.profile.label))
                if key in self.topics:
                    # Semantic neighbors help describe the shopping scene. In
                    # an answer a named subtype (e.g. the material counted)
                    # takes precedence over a similar but differently named one.
                    weight = 0.45 if answer and not query.intersection(self.labels[key]) else 2
                    scores[key] += weight * max(0, candidate.score)
        matches = []
        scene = _browse_terms(context)
        head, *tail = re.split(r"\b(?:для|чтобы)\b", text, maxsplit=1)
        head_words = _browse_terms(head)
        purpose_words = _browse_terms(tail[0]) if tail and head_words else set()
        for key, score in scores.items():
            cid, _ = key
            topic = self.topics[key]
            if (scope is not None and cid not in scope or kind and kind != topic.kind
                    or vendor and not self.vendors[cid].intersection(vendor if isinstance(vendor,list) else [vendor])):
                continue
            label = self.labels[key]
            hits = len(query & label)
            complete = bool(label and label <= query)
            if answer and hits:
                # A compound product type named before "для" is stronger
                # evidence than a semantic neighbor or the class of its host.
                if len(label) >= 2 and label <= head_words:
                    score += 12
                score += 6 * len((scene - query) & label)
                if head_words & label:
                    for term in purpose_words & self.usage[cid]:
                        score += 2.5 * log1p(len(self.topics) / (1 + len(self.postings.get(term, ()))))
            if text_key(text).strip(" .!?") == text_key(topic.label):
                score += 20
            score += 8 * complete + 3 * hits / max(len(label), 1)
            matches.append(BrowseMatch(topic, score, hits, complete))
        return sorted(matches, key=lambda m: (-m.score, -bool(m.topic.title_pattern), m.topic.category_id, m.topic.label))

    def vendor_choices(self, vendors, scope, kind):
        counts = Counter()
        for name in vendors if isinstance(vendors, list) else [vendors]:
            counts.update(self.vendor_sections.get(name, {}))
        return [BrowseMatch(self.topics[key], n, 0, False) for key, n in counts.most_common()
                if (scope is None or key[0] in scope) and (kind is None or self.topics[key].kind == kind)]

    def simple_request(self, text, topic):
        text = re.sub(r"\b(?:в|на)\s+(?:комнат[уе] (?:ожидания|отдыха|переговоров)|"
                      r"(?:офис|мастерск|кабинет|приемн|склад)\w*)\b", "", text)
        head, *tail = re.split(r"\b(?:для|чтобы|хочу)\b|[,;!?]", text, maxsplit=1)
        if tail and (re.search(r"[a-z0-9]|\b(?:дет\w*|пожил\w*|инвалид\w*|аллерги\w*)\b", tail[0])
                     or any(supplier and re.search(r"(?<!\w)" + re.escape(supplier) + r"(?!\w)", tail[0])
                            for supplier in self.vendors[topic.category_id])):
            return False
        purpose = re.search(r"\bдля\s+(.+)", text)
        if purpose and not _browse_terms(purpose[1]) <= self.usage[topic.category_id]:
            return False
        label = self.labels[topic.category_id, text_key(topic.label)]
        return bool(label & _browse_terms(head) and _browse_terms(head) - {"комплект", "набор"} <= label)


_COLOR_SUFFIX = re.compile(r",\s*цвет\s+[а-яa-z]+(?:[ /-][а-яa-z]+){0,3}$")
_CAPACITY_SUFFIX = re.compile(r"\s+\d+(?:[.,]\d+)?\s*(?:gb|tb|гб|тб)$")
_COLOR_CODE = re.compile(r"\b([a-z]{1,10}-\d{3,})([cmyk])\b")


def diverse_browse_rows(rows, *, distinct=False):
    """Defer variants of a named model while keeping every offer reachable."""
    codes = defaultdict(set)
    for row in rows:
        for code in _COLOR_CODE.finditer(row["title_norm"]):
            codes[row["vendor"], row["category_id"], code[1]].add(code[2])

    models, first, variants = set(), [], []
    for row in rows:
        title = _CAPACITY_SUFFIX.sub("", _COLOR_SUFFIX.sub("", row["title_norm"]))
        # One letter can distinguish two real models. Require an observed
        # series of color separations on the same vendor's part number.
        code = _COLOR_CODE.search(title)
        if code and len(codes[row["vendor"], row["category_id"], code[1]]) >= 3:
            title = title[:code.start(2)] + title[code.end(2):]
        model = (row["vendor"], row["category_id"], model_code_for_generic_title(row) or title)
        if row["kind"] == "hardware" and model in models:
            variants.append(row)
        else:
            first.append(row)
        models.add(model)
    return first if distinct else first + variants
