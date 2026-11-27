"""Resolve short class names against the current catalog, with proof on the offered product."""
from collections import defaultdict
from dataclasses import dataclass
import re

from .inventory_selection import stem
from .normalize import layout_candidates, one_edit, text_key
from .offers import ELIGIBLE, OFFER_COLUMNS
from .procurement import alias_key
from .topics import Topic


_WORD = re.compile(r"[а-яa-z0-9]+")
_OS = re.compile(r"операционные системы\b")
_BASE = ("полная версия", "базовая", "full", "подписка", "oem", "дистрибутив")


def _words(text):
    return tuple(stem(w) for w in _WORD.findall(text_key(text)))


# English type names also occur in titles from international manufacturers.
_ENGLISH_TYPES = {
    "адаптер": "adapter", "монитор": "monitor", "проектор": "projector",
    "сканер": "scanner", "принтер": "printer", "конвертер": "converter",
}
# The retailer files this dedicated Unifying receiver in the Bluetooth section.
# https://www.logitech.com/en-us/shop/p/unifying-receiver-usb.910-005235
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
                  "excluded_products": list(_SECTION_EXCLUSIONS.get(_words(section), ()))}
        return conn.execute(f"""
            WITH representative AS (
                SELECT DISTINCT ON (o.doc_key) {OFFER_COLUMNS}
                FROM catalog_offers o JOIN catalog_categories c USING(category_id)
                WHERE {ELIGIBLE}
                  AND NOT (concat_ws('|', lower(o.vendor), o.vendor_code_norm) = ANY(%(excluded_products)s::text[]))
                  AND (o.title_norm ~* %(primary_pattern)s OR (
                    %(section_label)s <> '' AND o.kind='hardware'
                    AND o.title_norm !~* '^(аксессуар|опция|комплектующ|запчаст|чехол|ремкомплект|расходник)'
                    AND o.title_norm !~* '\\m(для|совместим[а-я]*|compatible|for)\\M'
                    AND to_tsvector('pg_catalog.russian', concat_ws(' ', o.title_norm,
                        o.attributes->>'Тип устройства', o.attributes->>'Тип товара',
                        (regexp_split_to_array(left(o.index_description,180), '[•;]| для | for | совместим'))[1]))
                        @@ (plainto_tsquery('pg_catalog.russian', %(section_label)s)
                            || plainto_tsquery('pg_catalog.russian', %(english_label)s))
                  ))
                  AND NOT coalesce(o.quality_details->'warnings','[]'::jsonb)
                          @> '[{{"code":"accessory_or_kit"}}]'::jsonb
                ORDER BY o.doc_key,
                    CASE WHEN o.license_type IN ('полная версия','full','базовая','oem') THEN 0
                         WHEN o.license_type = 'подписка' THEN 1 ELSE 2 END,
                    CASE WHEN o.kind='software' AND o.title_norm ~ 'академическ|для дошкольн' THEN 1 ELSE 0 END,
                    o.price ASC NULLS LAST, length(o.title), o.offer_id
            ), ordered AS (
                SELECT *, row_number() OVER (PARTITION BY vendor ORDER BY price NULLS LAST,doc_key) AS vendor_rank
                FROM representative
            )
            SELECT * FROM ordered ORDER BY vendor_rank, price NULLS LAST,doc_key LIMIT %(cap)s
        """, params).fetchall()


class CategoryOverview:
    def __init__(self, rows, topics):
        categories = {(r["category_id"], r["name"], r["kind"]) for r in rows}
        self.entries = defaultdict(set)
        systems = {cid: name for cid, name, kind in categories if kind == "software" and _OS.search(text_key(name))}
        for cid, name, kind in sorted(categories):
            if kind == "software":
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
                continue
            head = re.split(r"\bдля\b", text_key(name))[0]
            for part in re.split(r"[,;]| и ", head.split("(")[0]):
                words = _words(part)
                if not 1 <= len(words) <= 4 or any(len(w) < 2 for w in words):
                    continue
                item = (cid, name, kind, _prefix(part))
                self.entries[words].add(item)
                modifiers = _WORD.findall(part)[:-1]
                if all(w.isascii() or re.search(r"(?:ые|ие|ой|ый|ий|ая|ое)$", w) for w in modifiers):
                    self.entries[words[-1:]].add(item)
                for abbreviation in re.findall(r"\(([A-Za-zА-ЯЁ]{2,6})\)", name):
                    self.entries[_words(abbreviation)].add(item)
        names = {cid: name for cid, name, _ in categories}
        for topic in topics.values():
            label = _words(topic.label)
            if topic.kind == "hardware" and 1 <= len(label) <= 3 and topic.title_pattern.startswith("^"):
                self.entries[label].add((topic.category_id, names[topic.category_id], topic.kind, topic.title_pattern))

        self.keywords = {words[0]: alias_key(words[0]) for words in self.entries
                         if len(words) == 1 and words[0].isalpha() and len(words[0]) >= 4}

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

    def match(self, query):
        literal = text_key(query).strip(" .!?")
        if not re.fullmatch(r"[а-яa-z0-9]+(?:[- ][а-яa-z0-9]+){0,3}", literal):
            return None
        words = _words(literal)
        choices = self.entries.get(words)
        spelling = None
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
        if not choices or len({row[2] for row in choices}) != 1:
            return None
        kind = next(iter(choices))[2]
        ids = tuple(sorted({cid for cid, _, _, _ in choices}))
        sections = "|".join(sorted({re.escape(text_key(name)) for _, name, _, _ in choices}))
        patterns = "|".join(sorted({p for _, _, _, p in choices}))
        return Overview(literal, "^(?:" + sections + ")$", re.compile(""), "(?:" + patterns + ")", kind,
                        ids[0] if len(ids) == 1 else None, ids, _BASE if kind == "software" else (),
                        kind == "hardware" and len(ids) == 1 and all(_words(name) == words for _, name, _, _ in choices),
                        spelling)
