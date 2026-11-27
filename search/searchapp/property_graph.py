"""Intersect field/value observations on one SKU before selecting product families."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
import re

from .implicit_properties import ScopedProperties, _terms
from .property_graph_units import measurement
from .hardware_vocabulary import reviewed_vocabulary
from .inventory_selection import stem
from .normalize import text_key
from .offers import ELIGIBLE, OFFER_COLUMNS


_TOKEN = re.compile(r"\d+(?:[.,]\d+)?|[^\W\d_]+|[%²³″/+-]", re.UNICODE)
_FILLER = set(
    "подберите подбери подбираю ищу ищем нужны нужен нужна нужно хотим хочу какой какая какие "
    "предложите покажите варианты у вас есть только оба обе условия требования со с и из "
    "мне нам должен должна должны быть параметр параметры характеристика характеристики "
    "значение значением равен равна равно по "
    "при этом товар устройства".split()
)
_SKIP = set("тип продукта|тип поставки|артикул|быстрый выбор|примечания|комплект поставки".split("|"))
_OPERATORS = {
    "от": "min",
    "минимум": "min",
    "не менее": "min",
    "не ниже": "min",
    "не меньше": "min",
    "хотя бы": "min",
    "до": "max",
    "максимум": "max",
    "не более": "max",
    "не выше": "max",
    "не больше": "max",
}


def _tokens(s):
    return tuple(t.replace(",", ".") for t in _TOKEN.findall(text_key(str(s))))


def _words(seq):
    return tuple(stem(w) if len(w) > 3 else w for w in seq)


def _occurrences(words, phrase):
    if not phrase or len(phrase) > len(words):
        return []
    return [i for i in range(len(words) - len(phrase) + 1) if words[i : i + len(phrase)] == phrase]


def _quantity(tokens):
    if len(tokens) not in (1, 2) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", tokens[0]):
        return None
    if len(tokens) == 1:
        return "", Decimal(tokens[0])
    return measurement(" ".join(tokens))


@dataclass(frozen=True)
class PropertyMatch:
    category_id: str
    vendor: str
    ids: tuple
    labels: tuple
    revision: str
    evidence: dict | None = None
    named_fields: bool = False

    @property
    def label(self):
        return "Подтверждено в карточке: " + ", ".join(self.labels)

    def rows(self, conn, params):
        if not self.ids:
            return []
        return conn.execute(
            f"""
            SELECT {OFFER_COLUMNS} FROM catalog_offers o JOIN catalog_categories c USING(category_id)
            WHERE o.offer_id = ANY(%(matched)s::text[]) AND {ELIGIBLE}
              AND %(revision)s = (SELECT sha256 FROM catalog_snapshots ORDER BY imported_at DESC,sha256 DESC LIMIT 1)
            ORDER BY o.price NULLS LAST, o.doc_key, o.offer_id
        """,
            {**params, "matched": list(self.ids), "revision": self.revision},
        ).fetchall()


class PropertyGraph:
    """Catalog -> (brand, category) -> field -> (value, unit) -> offer IDs."""

    def __init__(self, rows, revision):
        self.revision = revision
        self.groups = defaultdict(list)
        self.brands = defaultdict(set)
        self.categories = {}
        self.category_names = {}
        heads = defaultdict(Counter)
        for row in rows:
            vendor = text_key(row["vendor"] or "")
            if not vendor:
                continue
            cid = row["category_id"]
            self.brands[_tokens(vendor)].add(vendor)
            self.category_names[cid] = row["category_name"]
            self.categories[cid] = _words(_tokens(row["category_name"]))
            title = _words(_tokens(row.get("title", "")))
            if (
                title
                and len(title[0]) >= 4
                and re.fullmatch("[а-я]+", title[0])
                and title[0] not in _words(_tokens(vendor))
            ):
                heads[vendor, cid][title[:1]] += 1
            self.groups[vendor, cid].append(
                (
                    row["offer_id"],
                    row["attributes"] or {},
                    row.get("attribute_units") or {},
                )
            )
        self.heads = defaultdict(set)
        reviewed, _ = reviewed_vocabulary()
        for (vendor, cid), items in self.groups.items():
            aliases = {head for head, n in heads[vendor, cid].items() if n >= 2 and n >= 0.2 * len(items)}
            aliases.update(_words(_tokens(alias)) for alias in reviewed.get(self.category_names[cid], ()))
            for alias in aliases:
                self.heads[vendor, alias].add(cid)
        self.fields = lru_cache(maxsize=64)(self._fields)
        self.implicit = lru_cache(maxsize=64)(lambda vendor, cid: ScopedProperties(self.fields(vendor, cid)))

    def _fields(self, vendor, cid):
        postings = defaultdict(lambda: defaultdict(set))
        for oid, attributes, units in self.groups[vendor, cid]:
            for key, values in attributes.items():
                if text_key(key) in _SKIP:
                    continue
                field_units = units.get(key, ())
                for i, value in enumerate(values):
                    unit = field_units[i] if i < len(field_units) else None
                    terms = _tokens(value)
                    if not terms or len(terms) > 18:
                        continue
                    if unit and len(terms) == 1 and _quantity(terms):
                        terms += _tokens(unit)
                    postings[key][terms].add(oid)
        return postings

    def named_brands(self, query):
        tokens = _tokens(query)
        return {
            v
            for phrase, vendors in self.brands.items()
            if phrase and phrase[0] in tokens and _occurrences(tokens, phrase)
            for v in vendors
        }

    def match(self, query):
        if re.search(r"[<>≤≥]|(?<!\w)[−-]\d", query):
            return None
        tokens = _tokens(query)
        # Short product names, single facets and disjunctions retain their usual search route.
        if len(tokens) < 6 or "или" in tokens or "кроме" in tokens or "вместо" in tokens:
            return None
        words = _words(tokens)
        brands = [
            (i, phrase, v)
            for phrase, vendors in self.brands.items()
            if phrase and phrase[0] in tokens
            for i in _occurrences(tokens, phrase)
            for v in vendors
        ]
        if len({v for _, _, v in brands}) != 1:
            return None
        brand = brands[0][2]
        categories = [
            (i, label, cid)
            for cid, label in self.categories.items()
            if (brand, cid) in self.groups
            for i in _occurrences(words, label)
        ]
        if not categories:
            for cid, name in self.category_names.items():
                if (brand, cid) not in self.groups:
                    continue
                for part in re.split(r"[,;]| и ", text_key(name).split(" для ")[0]):
                    label = _words(_tokens(part))
                    if len(label) == 1 and len(label[0]) >= 4:
                        categories.extend((i, label, cid) for i in _occurrences(words, label))
        if not categories:
            for i in range(len(words)):
                for width in (3, 2, 1):
                    alias = words[i : i + width]
                    ids = self.heads.get((brand, alias), ())
                    if len(ids) == 1:
                        categories.append((i, alias, next(iter(ids))))
        if not categories:
            return None
        # A purchased object can name another category inside a property, e.g.
        # "adapter, maximum display resolution". Compare against that vendor's schema.
        if len({cid for _, _, cid in categories}) > 1:
            adjacent = {
                cid
                for i, label, cid in categories
                for at, phrase, _ in brands
                if i + len(label) == at or at + len(phrase) == i
            }
            if len(adjacent) == 1:
                scope = next(iter(adjacent))
                embedded = set()
                for key in self.fields(brand, scope):
                    phrase = _words(_tokens(key))
                    if len(phrase) > 1:
                        for pos in _occurrences(words, phrase):
                            embedded.update(range(pos, pos + len(phrase)))
                categories = [
                    (pos, label, cid)
                    for pos, label, cid in categories
                    if cid == scope or not set(range(pos, pos + len(label))) <= embedded
                ]
        size = max(len(label) for _, label, _ in categories)
        categories = [x for x in categories if len(x[1]) == size]
        if len({cid for _, _, cid in categories}) != 1:
            return None
        ci, label, cid = categories[0]
        used = set(range(ci, ci + len(label)))
        for i, phrase, _ in brands:
            used.update(range(i, i + len(phrase)))
        fields = self.fields(brand, cid)
        anchors = []
        for key in fields:
            phrase = _words(_tokens(key))
            for i in _occurrences(words, phrase):
                if not used.intersection(range(i, i + len(phrase))):
                    anchors.append((i, len(phrase), key))
        chosen = []
        for i, length, key in sorted(anchors, key=lambda x: (x[0], -x[1])):
            if not used.intersection(range(i, i + length)):
                chosen.append((i, length, key))
                used.update(range(i, i + length))
        if len(chosen) < 2:
            grounded = self.implicit(brand, cid).match(
                query,
                _terms(brand + " " + self.category_names[cid] + " " + " ".join(tokens[ci : ci + len(label)])),
            )
            if grounded:
                ids, labels = grounded
                return PropertyMatch(cid, brand, tuple(sorted(ids)), labels, self.revision)
            return None
        matches = None
        for n, (at, length, key) in enumerate(chosen):
            end = chosen[n + 1][0] if n + 1 < len(chosen) else len(tokens)
            segment = tokens[at + length : end]
            bound = self._bind(segment, fields[key])
            if bound is None:
                return None
            ids, consumed = bound
            used.update(at + length + i for i in consumed)
            matches = ids if matches is None else matches & ids
        if any(w not in _FILLER and w not in {"-", "/"} for i, w in enumerate(tokens) if i not in used):
            return None
        return PropertyMatch(
            cid,
            brand,
            tuple(sorted(matches)),
            tuple(key for _, _, key in chosen),
            self.revision,
            named_fields=True,
        )

    @staticmethod
    def _bind(segment, values):
        bare = tuple(w for w in segment if w != "-")
        # Read the comparator and value together. A bound on a neighbouring field cannot satisfy this field.
        for op, side in _OPERATORS.items():
            indices = _occurrences(segment, tuple(op.split()))
            if not indices:
                continue
            i = indices[0]
            start = i + len(op.split())
            for width in (2, 1):
                seq = segment[start : start + width]
                value = _quantity(seq)
                if value is None or (len(seq) == 2 and seq[-1] in _FILLER):
                    continue
                comparable = [
                    (num[1], ids)
                    for terms, ids in values.items()
                    if (num := _quantity(terms)) and num[0] == value[0]
                ]
                if not comparable:
                    continue
                ids = set().union(
                    *(
                        ids
                        for num, ids in comparable
                        if (num >= value[1] if side == "min" else num <= value[1])
                    )
                )
                return ids, range(i, start + len(seq))
            return None
        found = [
            (len(terms), i, terms, ids) for terms, ids in values.items() for i in _occurrences(segment, terms)
        ]
        if not found or ("не" in bare or "без" in bare):
            return None
        longest = max(n for n, _, _, _ in found)
        best = [(i, ts, ids) for n, i, ts, ids in found if n == longest]
        if len(best) != 1:
            return None
        i, terms, ids = best[0]
        return ids, range(i, i + len(terms))
