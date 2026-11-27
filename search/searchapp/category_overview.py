"""Resolve short class names against the current catalog, with proof on the offered product."""
from collections import defaultdict
from dataclasses import dataclass
import re

from .inventory_selection import stem
from .normalize import layout_candidates, one_edit, recovery_candidates, text_key
from .offers import ELIGIBLE, OFFER_COLUMNS
from .procurement import alias_key
from .topics import Topic


_WORD = re.compile(r"[а-яa-z0-9]+")
_CLASS_QUERY = re.compile(r"[а-яa-z0-9]+(?:[- ][а-яa-z0-9]+){0,7}")
_OS = re.compile(r"операционные системы\b")
_OS_RELEASE_SECTION = re.compile(r"^([a-z]{3,}) (\d{1,4}(?:\.\d+)?):\s*лицензи[ия]")
_BASE = ("полная версия", "базовая", "full", "подписка", "oem", "esd", "дистрибутив")
_GENERIC_HEADS = re.compile(r"^(?:аксессуар|систем|устройств|оборудован|комплект|расходн|проч|набор|товар|материал|средств)")
_MIXED_ASSORTMENT = re.compile(
    r"^(?:прочие аксессуары|аксессуары(?: |$)|расходные материалы|сумки и чехлы|"
    r"опции к |серверные опции|шасси и платформы|источники питания для ноутбуков|"
    r"3d расходники|чехлы для смартфонов|аккумуляторы и батареи для компьютерной техники)")
_ADJECTIVE = re.compile(r"(?:ые|ие|ой|ый|ий|ая|ое)$")

_WORKSTATION_HOST = re.compile(r"\s+(?P<context>(?:для|на|под)\s+(?:пк|ноутбук(?:а)?|компьютер(?:а)?|рабоче[йю] станци[ию]))$")
_PURCHASE_HEADS = ("нужна", "нужен", "нужно", "нужны", "хочу", "купить", "ищу", "подберите")


def _words(text):
    return tuple(stem(w) for w in _WORD.findall(text_key(text)))


# English type names also occur in titles from international manufacturers.
_ENGLISH_TYPES = {
    "адаптер": "adapter", "монитор": "monitor", "проектор": "projector",
    "сканер": "scanner", "принтер": "printer", "конвертер": "converter",
}
# The retailer files this dedicated Unifying receiver in the Bluetooth section.
# https://www.logitech.com/en-us/shop/p/unifying-receiver-usb.910-005235
_SECTION_PRODUCTS = {
    _words("Холодильники"): r"^(?:встраиваем[а-я]*|отдельностоящ[а-я]*) холодильник\M",
    _words("Внешние аккумуляторы"): r"^(?:внешн[а-я]*|мобильн[а-я]*|портативн[а-я]*) аккумулятор|^power bank",
    _words("Электропилы"): r"^(?:электропила|(?:цепная|циркулярная|сабельная|торцовочная) пила)\M",
}
_SECTION_EXCLUSIONS = {
    _words("Адаптеры Bluetooth"): ("logitech|910-005933",),
}


def _english_label(label):
    words = _words(label)
    return " ".join(_ENGLISH_TYPES.get(word, word) for word in words) if any(
        word in _ENGLISH_TYPES for word in words) else ""


def _prefix(label):
    words = _words(label)
    return "^" + r"[^[:alnum:]]+".join(re.escape(w) + ("[а-яё]*" if not w.isascii() else "") for w in words) + r"\M"


@dataclass(frozen=True)
class Overview(Topic):
    category_ids: tuple = ()
    licenses: tuple = ()
    exact_section: bool = False
    spelling: tuple[str, str] | None = None

    def correction(self, query):
        if self.spelling:
            typed, proposed = self.spelling
            pattern = r"(?<!\w)" + re.escape(typed).replace("е", "[её]") + r"(?!\w)"
            if match := re.search(pattern, query, re.IGNORECASE):
                return query[:match.start()] + proposed + query[match.end():]
        return None

    def parameters(self, params):
        scope = params["category_scope"]
        return {**params, "kind": self.kind, "topic_title": self.title_pattern,
                "category_scope": [cid for cid in self.category_ids if scope is None or cid in scope]}

    def rows(self, conn, params):
        # Pick a purchasable edition first, then a reasonably priced SKU of that
        # edition. Family size and the length of the seller's title are not prices.
        # A dedicated section and an independent mention of its product type
        # also identify models with a leading brand or descriptive adjective.
        section = self.label if self.exact_section else ""
        params = {**params, "primary_pattern": params["topic_title"], "section_label": section,
                  "english_label": _english_label(section), "topic_title": "",
                  "mixed_assortment": bool(_MIXED_ASSORTMENT.search(text_key(section))),
                  "excluded_products": list(_SECTION_EXCLUSIONS.get(_words(section), ()))}
        return conn.execute(f"""
            WITH representative AS (
                SELECT DISTINCT ON (o.doc_key) {OFFER_COLUMNS}
                FROM catalog_offers o JOIN catalog_categories c USING(category_id)
                WHERE {ELIGIBLE}
                  AND NOT (concat_ws('|', lower(o.vendor), o.vendor_code_norm) = ANY(%(excluded_products)s::text[]))
                  AND (o.title_norm ~* %(primary_pattern)s OR %(mixed_assortment)s OR (
                    %(section_label)s <> '' AND o.kind='hardware'
                    AND o.title_norm !~* '^(аксессуар|опция|комплектующ|запчаст|чехол|ремкомплект|расходник)'
                    AND o.title_norm !~* '\\m(для|совместим[а-я]*|compatible|for)\\M'
                    AND (to_tsvector('pg_catalog.russian', concat_ws(' ', o.title_norm,
                        o.attributes->>'Тип устройства', o.attributes->>'Тип товара',
                        (regexp_split_to_array(left(o.index_description,180), '[•;]| для | for | совместим'))[1]))
                        @@ (plainto_tsquery('pg_catalog.russian', %(section_label)s)
                            || plainto_tsquery('pg_catalog.russian', %(english_label)s))
                       OR (o.vendor_code_norm ~ '[0-9]'
                           AND length(o.title_norm) <= 65
                           AND position(split_part(o.vendor_code_norm,'/',1) in o.title_norm) > 0
                           AND NOT o.title_norm ~* '\\m(?:чехол|корпус|сумка|кронштейн|запчасть|адаптер)\\M'))
                  ))
                  AND (%(mixed_assortment)s OR NOT coalesce(o.quality_details->'warnings','[]'::jsonb)
                          @> '[{{"code":"accessory_or_kit"}}]'::jsonb)
                ORDER BY o.doc_key,
                    CASE WHEN o.license_type IN ('полная версия','full','базовая','oem') THEN 0
                         WHEN o.license_type = 'подписка' THEN 1 ELSE 2 END,
                    CASE WHEN o.kind='software' AND o.title_norm ~ 'академическ|для дошкольн' THEN 1 ELSE 0 END,
                    o.price ASC NULLS LAST, length(o.title), o.offer_id
            ), ordered AS (
                SELECT *, row_number() OVER (PARTITION BY vendor ORDER BY price NULLS LAST,doc_key) AS vendor_rank
                FROM representative
            )
            SELECT *, count(*) OVER () AS scope_count FROM ordered
            ORDER BY vendor_rank, price NULLS LAST,doc_key LIMIT %(cap)s
        """, params).fetchall()


class CategoryOverview:
    def __init__(self, rows, topics):
        categories = {(r["category_id"], r["name"], r["kind"]) for r in rows}
        self.entries = defaultdict(set)
        systems = {cid: name for cid, name, kind in categories if kind == "software"
                   and (_OS.search(text_key(name)) or _OS_RELEASE_SECTION.match(text_key(name)))}
        for cid, name, kind in sorted(categories):
            if kind == "software":
                if release := _OS_RELEASE_SECTION.match(text_key(name)):
                    platform, version = release.groups()
                    product = (platform, version)
                    title = _prefix(" ".join(product)).removeprefix("^")
                    pattern = r"^(?!(?:[^ (,]+ ){0,2}(?:для|под|на|for) )(?:[[:alnum:].«»-]+ ){0,2}" + title
                    self.entries[product].add((cid, name, kind, pattern))
                    continue
                os_name = _OS.search(text_key(name))
                if not os_name:
                    continue
                for platform in re.findall(r"[a-z]{3,}", text_key(name)[os_name.end():].split("(")[0]):
                    # Match the name of an OS (including compounds such as UBLinux)
                    # before license details or any reference to a host platform.
                    prefix = r"^(?!(?:[^ (,]+ ){0,3}(?:для|под|на|for|сертификат|продление) )"
                    pattern = prefix + r"(?:[[:alnum:].«»-]+ ){0,3}[[:alpha:]]*" + platform + r"\M"
                    for sid, section in systems.items():
                        self.entries[(platform,)].add((sid, section, kind, pattern))
                    if platform == "windows":
                        server = prefix + r"(?:[[:alnum:].«»-]+ ){0,2}windows\s+server\M"
                        self.entries[("windows", "server")].add((cid, name, kind, server))
                continue
            head = re.split(r"\bдля\b", text_key(name))[0]
            for part in re.split(r"[,;]| и ", head.split("(")[0]):
                words = _words(part)
                if not 1 <= len(words) <= 8 or any(len(w) < 2 and w != "и" for w in words):
                    continue
                item = (cid, name, kind, _prefix(part))
                self.entries[words].add(item)
                modifiers = _WORD.findall(part)[:-1]
                if all(w.isascii() or _ADJECTIVE.search(w) for w in modifiers):
                    self.entries[words[-1:]].add(item)
                for abbreviation in re.findall(r"\(([A-Za-zА-ЯЁ]{2,6})\)", name):
                    self.entries[_words(abbreviation)].add(item)
            label = text_key(name).split("(")[0].strip()
            full, short = _words(label), _words(head)
            if 2 <= len(full) <= 8 and short and _CLASS_QUERY.fullmatch(label):
                self.entries[full].add((cid, name, kind, _prefix(head)))
                if pattern := _SECTION_PRODUCTS.get(full):
                    self.entries[full].add((cid, name, kind, pattern))
        names = {cid: name for cid, name, _ in categories}
        for topic in topics.values():
            label = _words(topic.label)
            if topic.kind == "hardware" and 1 <= len(label) <= 3 and topic.title_pattern.startswith("^"):
                self.entries[label].add((topic.category_id, names[topic.category_id], topic.kind, topic.title_pattern))

        self.keywords = {words[0]: alias_key(words[0]) for words in self.entries
                         if len(words) == 1 and words[0].isalpha() and len(words[0]) >= 4}
        self.folded = defaultdict(set)
        self.class_neighbors = defaultdict(set)
        for words, choices in self.entries.items():
            if len(words) > 1 or all(len(word) >= 4 for word in words):
                surfaces = {words}
                surfaces.update(tuple(_WORD.findall(text_key(name))) for _, name, _, _ in choices
                                if _words(name) == words)
                for surface in surfaces:
                    self.folded[alias_key(" ".join(surface))].add(words)
                    for i, word in enumerate(surface):
                        if len(word) >= 4 and word.isalpha():
                            self.class_neighbors[i, surface[:i], surface[i+1:]].add((word, words))

    def _recover_keyword(self, word):
        folded = alias_key(word)
        aliases = [key for key, form in self.keywords.items() if form == folded]
        if aliases:
            return (aliases[0], False) if len(aliases) == 1 else (None, False)

        for candidate in layout_candidates(word):
            mapped = text_key(candidate.query)
            key = _words(mapped)
            if key in self.entries:
                return key[0], True
            aliases = [key for key, form in self.keywords.items() if form == alias_key(mapped)]
            if len(aliases) == 1:
                return aliases[0], True

        if len(word) >= 5:
            nearby = [key for key, form in self.keywords.items()
                      if len(key) >= 5 and (one_edit(word, key)
                          or (word.isascii() != key.isascii() and one_edit(folded, form)))]
            if len(nearby) == 1:
                return nearby[0], True
        return None, False

    def _recover_class(self, literal, words):
        options = {_words(proposal.query) for proposal in layout_candidates(literal)
                   if _CLASS_QUERY.fullmatch(text_key(proposal.query))}
        surface = tuple(_WORD.findall(literal)) if words else ()
        if 2 <= len(surface) <= 8:
            for i, word in enumerate(surface):
                options.update(_words(" ".join((*surface[:i], suggestion.query, *surface[i+1:])))
                               for suggestion in layout_candidates(word))
        folded = alias_key(literal)
        if len(folded) >= 5 and _CLASS_QUERY.fullmatch(literal):
            options.update(self.folded.get(folded, ()))
            options.update(self.folded.get(alias_key(" ".join(words)), ()))
        if 2 <= len(surface) <= 8:
            for form in {surface, words}:
                for i, word in enumerate(form):
                    if len(word) >= 3 and word.isalpha():
                        nearby = self.class_neighbors.get((i, form[:i], form[i+1:]), ())
                        options.update(canonical for expected, canonical in nearby if one_edit(word, expected))
        matches = options.intersection(self.entries)
        return next(iter(matches)) if len(matches) == 1 else None

    def _workstation_scope(self, literal):
        match = _WORKSTATION_HOST.search(literal)
        if not match:
            return None
        subject = literal[:match.start()]
        first, _, rest = subject.partition(" ")
        forms = [head for head in _PURCHASE_HEADS if head == first or
                 (len(first) >= 4 and one_edit(first, head))]
        opener = first if first in forms else forms[0] if len(forms) == 1 else ""
        if opener and rest:
            subject = rest
        candidates = [subject, *(item.query for item in recovery_candidates(subject))]
        for candidate in candidates:
            choices = self.entries.get(_words(candidate))
            if choices and all(choice[2] == "software" for choice in choices):
                corrected = " ".join(part for part in (opener, candidate, match["context"]) if part)
                return _words(candidate), choices, corrected
        return None

    def match(self, query):
        literal = text_key(query).strip(" .!?")
        if not literal or len(literal) > 72 or re.search(r"\b(?:не|без|или|либо)\b", literal):
            return None
        words = _words(literal) if _CLASS_QUERY.fullmatch(literal) else ()
        choices = self.entries.get(words)
        spelling = None
        workstation = None if choices else self._workstation_scope(literal)
        if workstation:
            words, choices, corrected = workstation
            if text_key(corrected) != literal:
                spelling = literal, corrected
        if not choices and words:
            candidates = [(candidate, self.entries.get(_words(candidate.query)))
                          for candidate in recovery_candidates(literal)]
            matches = [(candidate, entries) for candidate, entries in candidates if entries]
            if len(matches) == 1:
                candidate, choices = matches[0]
                words = _words(candidate.query)
                spelling = literal, candidate.label
        if not choices and len(words) == 1 and words[0].isalpha() and len(words[0]) >= 4:
            recovered, show = self._recover_keyword(words[0])
            if recovered:
                words = (recovered,)
                choices = self.entries.get(words)
                if choices and show:
                    # Use a catalog label where Russian stemming removed an ending.
                    label = recovered.capitalize() if recovered.isascii() else min(
                        (name for _, name, _, _ in choices), key=lambda name: (len(name), name)
                    ).lower()
                    spelling = literal, label
        if not choices and (recovered_class := self._recover_class(literal, words)):
            words = recovered_class
            choices = self.entries[words]
            labels = [name for _, name, _, _ in choices if _words(name) == words]
            if labels:
                label = min(labels, key=lambda name: (len(name), name))
            else:
                label = " ".join(words)
                if len(words) == 1 and label.isascii():
                    label = label.capitalize()
            spelling = literal, label
        if not choices or len({row[2] for row in choices}) != 1:
            return None
        kind = next(iter(choices))[2]
        ids = tuple(sorted({cid for cid, _, _, _ in choices}))
        sections = "|".join(sorted({re.escape(text_key(name)) for _, name, _, _ in choices}))
        exact_section = kind == "hardware" and len(ids) == 1 and all(_words(name) == words for _, name, _, _ in choices)
        patterns = {p for _, _, _, p in choices}
        if exact_section and len(words) > 1:
            label = next(iter(choices))[1]
            head, *modifiers = _WORD.findall(text_key(label))
            if (len(head) >= 4 and not _GENERIC_HEADS.search(head) and not _ADJECTIVE.search(head)
                    and all(modifier.isascii() or _ADJECTIVE.search(modifier) for modifier in modifiers)):
                patterns.add(_prefix(head))
        title_pattern = "(?:" + "|".join(sorted(patterns)) + ")"
        if workstation:
            title_pattern = r"^(?!.*\m(?:server|сервер[[:alpha:]]*)\M)" + title_pattern
        return Overview(literal, "^(?:" + sections + ")$", re.compile(""), title_pattern, kind,
                        ids[0] if len(ids) == 1 else None, ids, _BASE if kind == "software" else (), exact_section, spelling)
