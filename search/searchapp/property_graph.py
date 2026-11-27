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
from .narrative_facets import parse_narrative_constraints
from .normalize import one_edit, text_key
from .offers import ELIGIBLE, OFFER_COLUMNS


_TOKEN = re.compile(r"\d+(?:[.,]\d+)?|[^\W\d_]+|[%²³″/+-]", re.UNICODE)
_FILLER = set(
    "подберите подбери подбираю ищу ищем нужны нужен нужна нужно хотим хочу какой какая какие "
    "предложите покажите варианты у вас есть только оба обе условия требования со с и из "
    "мне нам должен должна должны быть параметр параметры характеристика характеристики "
    "значение значением равен равна равно по "
    "при этом товар устройства коллеги попросили подобрать закупка закупки закупку важен важна важны "
    "обязательные обязательны учитывать можете можно заказать купить беру берем беремся "
    "проверьте проверить в карточке еще также что какие подойдут наличию наличии "
    "на замену замена старому старой раздел раздела подбора "
    "если где продаже такими параметрами подходят доступны доступные критерии заказа".split()
)
_SKIP = set("тип продукта|тип поставки|артикул|быстрый выбор|примечания|комплект поставки|warning".split("|"))
_HEADINGS = ("условия", "требования", "параметры", "характеристики", "спецификация")
_HEADING = re.compile(r"(?:[.;]\s*|\n|,\s+)([а-я]{5,17})\s*[:—]\s*")
_CONJUNCTION = re.compile(r";|,\s+|\b(?:и|а также|при этом)\b")
_PURCHASE = ("нужны", "нужен", "нужна", "нужно", "ищу", "ищем", "купить", "подберите", "выбрать")
_IDENTIFIER_FIELD = re.compile(
    r"\b(?:интерфейс\w*|протокол\w*|стандарт\w*|раз[ъь]ем\w*|совместим\w*|"
    r"модел\w*|артикул\w*|партномер\w*|платформ\w*|сокет\w*)\b"
)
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
_NARRATIVE_CONTEXT = re.compile(
    r"\b(?:совместим\w*|подключ\w*|подходит)\s+(?:с|к|для)\b|"
    r"\b(?:для|под)\s+(?:стар\w+\s+|имеющ\w+\s+)?(?:принтер\w*|ноутбук\w*|сервер\w*|"
    r"компьютер\w*|пк|нас\b|диск\w*|плат\w*)"
)


def _tokens(s):
    return tuple(t.replace(",", ".") for t in _TOKEN.findall(text_key(str(s))))


def _words(seq):
    return tuple(stem(w) if len(w) > 3 else w for w in seq)


def _occurrences(words, phrase):
    if not phrase or len(phrase) > len(words):
        return []
    return [i for i in range(len(words) - len(phrase) + 1) if words[i : i + len(phrase)] == phrase]


def _single_word_typo(words, phrase):
    if len(words) != len(phrase):
        return False
    changes = [(actual, expected) for actual, expected in zip(words, phrase) if actual != expected]
    return len(changes) == 1 and all(
        actual.isalpha() and expected.isalpha() and len(expected) >= 4 and one_edit(actual, expected)
        for actual, expected in changes
    )


def _quantity(tokens):
    if not 1 <= len(tokens) <= 6 or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", tokens[0]):
        return None
    if len(tokens) == 1:
        return "", Decimal(tokens[0])
    return measurement(" ".join(tokens))


@dataclass(frozen=True)
class PropertyMatch:
    category_id: str
    vendor: str | None
    ids: tuple
    labels: tuple
    revision: str
    evidence: dict | None = None
    named_fields: bool = False
    category_name: str = ""
    remaining_query: str | None = None

    @property
    def label(self):
        if not self.labels:
            return f"Раздел каталога: {self.category_name}"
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
        self.category_members = defaultdict(list)
        self.brands = defaultdict(set)
        self.categories = {}
        self.category_names = {}
        self.offer_titles = {}
        self.model_scopes = defaultdict(set)
        self.category_vendors = defaultdict(dict)
        heads = defaultdict(Counter)
        for row in rows:
            vendor = text_key(row["vendor"] or "")
            cid = row["category_id"]
            if vendor:
                self.brands[_tokens(vendor)].add(vendor)
                self.category_vendors[cid][_tokens(vendor)] = vendor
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
            member = (row["offer_id"], row["attributes"] or {}, row.get("attribute_units") or {})
            self.offer_titles[row["offer_id"]] = row.get("title", "")
            if code := text_key(row.get("vendor_code")):
                self.model_scopes[code].add((cid, row["offer_id"]))
            if vendor:
                self.groups[vendor, cid].append(member)
            self.category_members[cid].append(member)
        self.heads = defaultdict(set)
        reviewed, _ = reviewed_vocabulary()
        for (vendor, cid), items in self.groups.items():
            aliases = {head for head, n in heads[vendor, cid].items() if n >= 2 and n >= 0.2 * len(items)}
            aliases.update(_words(_tokens(alias)) for alias in reviewed.get(self.category_names[cid], ()))
            for alias in aliases:
                self.heads[vendor, alias].add(cid)
        self.fields = lru_cache(maxsize=64)(self._fields)
        self.implicit = lru_cache(maxsize=64)(lambda vendor, cid: ScopedProperties(self.fields(vendor, cid)))
        self.narrative = lru_cache(maxsize=128)(self._narrative)

    def members(self, vendor, cid):
        return self.groups.get((vendor, cid), ()) if vendor else self.category_members.get(cid, ())

    def _narrative(self, query, model_code=None):
        codes = model_code if isinstance(model_code, tuple) else (model_code,) if model_code else ()
        model_scopes = {scope for code in codes for scope in self.model_scopes.get(text_key(code), ())}
        model_cids = {cid for cid, _ in model_scopes}
        category_name = self.category_names[next(iter(model_cids))] if len(model_cids) == 1 else None
        plan = parse_narrative_constraints(query, category_name=category_name)
        if plan is None or (not model_scopes and len(plan.conditions) < 2 and not plan.blocked):
            return None
        category_names = {text_key(name) for name in plan.category_names}
        scope = tuple(cid for cid, name in self.category_names.items()
                      if text_key(name) in category_names and (not model_cids or cid in model_cids))
        if not scope:
            return None
        owned = _tokens(_NARRATIVE_CONTEXT.split(text_key(query), maxsplit=1)[0])
        vendors = {phrase: name for cid in scope for phrase, name in self.category_vendors[cid].items()}
        found = {(offset, name) for offset in range(len(owned))
                 for width in range(1, 5) if (name := vendors.get(owned[offset:offset + width]))}
        names = sorted({name for _, name in found}, key=lambda name: (-len(name), name))
        vendor = names[0] if names and all(name in names[0].split() for name in names[1:]) else None
        if vendor and any(name == vendor and set(owned[max(0, offset - 2):offset]) & {"не", "без", "кроме"}
                          for offset, name in found):
            return None
        model_ids = {oid for _, oid in model_scopes}
        ids = tuple(sorted(
            oid for cid in scope for oid, attrs, units in self.members(vendor, cid)
            if (not model_ids or oid in model_ids)
            and plan.matches(attrs, category_name=self.category_names[cid], attribute_units=units,
                             title=self.offer_titles[oid])
        ))
        return PropertyMatch(scope[0], vendor, ids, plan.labels, self.revision, named_fields=True,
                             category_name=self.category_names[scope[0]], remaining_query=plan.remaining_query)

    def _fields(self, vendor, cid):
        postings = defaultdict(lambda: defaultdict(set))
        for oid, attributes, units in self.members(vendor, cid):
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
        heading = next((m for m in _HEADING.finditer(text_key(query))
                        if any(m[1] == word or one_edit(m[1], word) for word in _HEADINGS)), None)
        if heading:
            text = text_key(query)
            if explicit := self._explicit_match(_tokens(text[:heading.start()]), text[heading.end():]):
                return explicit
        words = _words(tokens)
        brands = [
            (i, phrase, v)
            for phrase, vendors in self.brands.items()
            if phrase and phrase[0] in tokens
            for i in _occurrences(tokens, phrase)
            for v in vendors
        ]
        if len({v for _, _, v in brands}) > 1:
            return None
        brand = brands[0][2] if brands else None
        categories = [
            (i, label, cid)
            for cid, label in self.categories.items()
            if self.members(brand, cid)
            for i in _occurrences(words, label)
        ]
        if not categories:
            for cid, name in self.category_names.items():
                if not self.members(brand, cid):
                    continue
                for part in re.split(r"[,;]| и ", text_key(name).split(" для ")[0]):
                    label = _words(_tokens(part))
                    if len(label) == 1 and len(label[0]) >= 4:
                        categories.extend((i, label, cid) for i in _occurrences(words, label))
        if not categories and brand:
            for i in range(len(words)):
                for width in (3, 2, 1):
                    alias = words[i : i + width]
                    ids = self.heads.get((brand, alias), ())
                    if len(ids) == 1:
                        categories.append((i, alias, next(iter(ids))))
        if not categories and (brand or "условия" in tokens or "характеристики" in tokens):
            # Only the opening purchase phrase can recover a category. Values later
            # in the query must never substitute for the product being purchased.
            recovered = [
                (i, label, cid)
                for cid, name in self.category_names.items()
                if self.members(brand, cid)
                for label in (_tokens(name),)
                if 1 <= len(label) <= 4
                for i in range(min(4, len(words)))
                if _single_word_typo(tokens[i:i+len(label)], label)
            ]
            if len({cid for _, _, cid in recovered}) == 1:
                categories = recovered
        if not categories:
            return None
        # A category mentioned inside a field name or its value is not a second purchase.
        # Try each plausible scope and accept it only if its field bindings consume the request.
        candidates = {}
        for at, label, cid in sorted(categories, key=lambda x: -len(x[1])):
            candidates.setdefault(cid, (at, label))
        if len(candidates) > 4:
            return None
        found = []
        for cid, (at, label) in candidates.items():
            bound = self._match_category(query, tokens, words, brands, brand, at, label, cid,
                                         allow_implicit=len(candidates) == 1)
            if bound is not None:
                found.append(bound)
        return found[0] if len(found) == 1 else None

    def _explicit_match(self, lead, body):
        """Bind fields in a labeled list without treating values as new fields or brands."""
        if not lead:
            return None
        if any(lead[0] == word or (len(lead[0]) >= 4 and one_edit(lead[0], word)) for word in _PURCHASE):
            lead = lead[1:]
        body_words = _tokens(body)
        if not lead or not body_words or not 1 <= len(lead) <= 8:
            return None
        lead_words = _words(lead)
        scopes = []
        for cid, label in self.categories.items():
            if len(label) > len(lead):
                continue
            for at in range(len(lead) - len(label) + 1):
                phrase = lead_words[at:at + len(label)]
                if phrase != label and not _single_word_typo(lead[at:at + len(label)], _tokens(self.category_names[cid])):
                    continue
                remainder = lead[:at] + lead[at + len(label):]
                vendors = self.brands.get(remainder) if remainder else (None,)
                for vendor in vendors or ():
                    if self.members(vendor, cid):
                        scopes.append((phrase == label, cid, vendor))
        exact = {(cid, vendor) for direct, cid, vendor in scopes if direct}
        choices = exact or {(cid, vendor) for _, cid, vendor in scopes}
        if len(choices) != 1:
            return None
        cid, vendor = next(iter(choices))
        fields = self.fields(vendor, cid)
        field_names = {key: _tokens(key) for key in fields}
        ends = [(sep.start(), sep.end()) for sep in _CONJUNCTION.finditer(body)][-20:]

        @lru_cache(maxsize=None)
        def read(position):
            prefix = _tokens(body[position:])
            exact_fields, repaired_fields = [], []
            for key, name in field_names.items():
                if len(prefix) <= len(name):
                    continue
                presented = prefix[:len(name)]
                if _words(presented) == _words(name):
                    exact_fields.append((key, len(name)))
                elif _single_word_typo(presented, name):
                    repaired_fields.append((key, len(name)))
            matches = exact_fields or repaired_fields
            if not matches:
                return ()
            width = max(size for _, size in matches)
            if sum(size == width for _, size in matches) != 1:
                return ()
            key = next(key for key, size in matches if size == width)
            readings = []
            for end, after in [*(pair for pair in ends if pair[0] > position), (len(body), None)]:
                value = _tokens(body[position:end])[width:]
                if not value:
                    continue
                bound = self._bind(value, fields[key], identifier=bool(_IDENTIFIER_FIELD.search(text_key(key))))
                if bound is None:
                    if set(value) & {"не", "без", "кроме"}:
                        continue
                    # The buyer provided a real field and an unseen value.
                    # Return an empty intersection instead of dropping the field.
                    bound = set(), range(len(value))
                ids, used = bound
                if any(w not in {"-", "/"} for i, w in enumerate(value) if i not in used):
                    continue
                for tail in read(after) if after is not None else ((),):
                    if not any(key == rest[0] for rest in tail):
                        readings.append(((key, frozenset(ids), " ".join(value)), *tail))
            if not readings:
                return ()
            most_fields = max(map(len, readings))
            return tuple(reading for reading in readings if len(reading) == most_fields)[:2]

        parses = read(0)
        if len(parses) != 1 or len(parses[0]) < 2:
            return None
        parsed = parses[0]
        offers = tuple(sorted(set.intersection(*(set(ids) for _, ids, _ in parsed))))
        labels = tuple(key for key, _, _ in parsed)
        return PropertyMatch(cid, vendor, offers, labels, self.revision,
                             named_fields=True, category_name=self.category_names[cid])

    def _match_category(self, query, tokens, words, brands, brand, ci, label, cid, *, allow_implicit):
        used = set(range(ci, ci + len(label)))
        for i, phrase, _ in brands:
            used.update(range(i, i + len(phrase)))
        fields = self.fields(brand, cid)
        anchors = []
        field_terms = {key: _tokens(key) for key in fields}
        for key, terms in field_terms.items():
            phrase = _words(terms)
            for i in _occurrences(words, phrase):
                if not used.intersection(range(i, i + len(phrase))):
                    anchors.append((i, len(phrase), key))
        chosen = []
        for i, length, key in sorted(anchors, key=lambda x: (x[0], -x[1])):
            if not used.intersection(range(i, i + length)):
                chosen.append((i, length, key))
                used.update(range(i, i + length))
        if chosen:
            # A field typo is considered only next to a known separator or after
            # the product/brand phrase. An exact field always wins at that position.
            fuzzy = defaultdict(list)
            for i in range(len(words)):
                if i in used or (i and i-1 not in used and tokens[i-1] not in _FILLER):
                    continue
                for key, phrase in field_terms.items():
                    span = range(i, i + len(phrase))
                    if (not used.intersection(span) and
                            _single_word_typo(tokens[i:i+len(phrase)], phrase)):
                        fuzzy[i].append((i, len(phrase), key))
            for options in fuzzy.values():
                if len(options) == 1:
                    at, width, key = options[0]
                    span = range(at, at + width)
                    if not used.intersection(span) and key not in {item[2] for item in chosen}:
                        chosen.append((at, width, key))
                        used.update(span)
            chosen.sort()
        if len(chosen) < 2:
            if not brand or not allow_implicit:
                return None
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
            bound = self._bind(segment, fields[key], identifier=bool(_IDENTIFIER_FIELD.search(text_key(key))))
            if bound is None:
                return None
            ids, consumed = bound
            used.update(at + length + i for i in consumed)
            matches = ids if matches is None else matches & ids
        if any(
            word not in _FILLER and word not in {"-", "/"}
            and not (word == "для" and tokens[i + 1 : i + 2] in {("закупки",), ("подбора",), ("заказа",)})
            for i, word in enumerate(tokens)
            if i not in used
        ):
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
    def _bind(segment, values, *, identifier=False):
        bare = tuple(w for w in segment if w != "-")
        # An observed literal value can express an absence (e.g. no mount).
        # Unseen negatives still fail closed below.
        first, last = 0, len(segment)
        while first < last and segment[first] in _FILLER:
            first += 1
        while last > first and segment[last-1] in _FILLER:
            last -= 1
        if segment[first:last] in values:
            return values[segment[first:last]], range(first, last)
        if identifier:
            if "не" in bare or "без" in bare:
                return None
            left, right = 0, len(segment)
            while left < right and segment[left] in _FILLER:
                left += 1
            while right > left and segment[right-1] in _FILLER:
                right -= 1
            return (values.get(segment[left:right], set()), range(left, right)) if 0 < right-left <= 18 else None
        # Read the comparator and value together. A bound on a neighbouring field cannot satisfy this field.
        for op, side in _OPERATORS.items():
            indices = _occurrences(segment, tuple(op.split()))
            if not indices:
                continue
            i = indices[0]
            start = i + len(op.split())
            for width in (5, 4, 3, 2, 1):
                seq = segment[start : start + width]
                value = _quantity(seq)
                if value is None or (len(seq) > 1 and seq[-1] in _FILLER):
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
        if "не" in bare or "без" in bare:
            return None
        if not found:
            value_tokens = tuple(word for word in segment if word not in _FILLER and word != "-")
            if not value_tokens:
                return None
            at = next(iter(_occurrences(segment, value_tokens)), None)
            if at is None:
                return None
            positions = range(at, at + len(value_tokens))
            quantity = _quantity(value_tokens)
            if quantity:
                comparable = [(known, ids) for terms, ids in values.items()
                              if (known := _quantity(terms)) and known[0] == quantity[0]]
                if comparable:
                    return set().union(*(ids for known, ids in comparable if known == quantity)), positions
            elif any(word.isalpha() and len(word) >= 4 for word in value_tokens):
                recovered = [ids for terms, ids in values.items() if _single_word_typo(value_tokens, terms)]
                if len(recovered) == 1:
                    return recovered[0], positions
            return None
        longest = max(n for n, _, _, _ in found)
        best = [(i, ts, ids) for n, i, ts, ids in found if n == longest]
        if len(best) != 1:
            return None
        i, terms, ids = best[0]
        return ids, range(i, i + len(terms))
