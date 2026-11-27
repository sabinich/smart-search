"""Ground measurements and technical identifiers in the scoped offer graph."""

from collections import defaultdict
import re

from .hardware_vocabulary import reviewed_vocabulary
from .normalize import text_key
from .property_graph_units import measurement, measurements, unit_name


_NEG = re.compile(r"\b(?:без|кроме|вместо|не нужен|не поддержива\w*)\b")
_STOP = {"usb", "usb c", "ethernet", "wi fi", "wifi", "lan", "пк"}
_IGNORED_FIELD = re.compile(r"комплект|опцион|совместим.*модел|для использования с|в упаковке|упаковки")
_WORD = re.compile(r"[a-zа-яё0-9]+")
_FILL = re.compile(
    r"\b(?:какие|какой|есть|нуж\w*|подб\w*|ищу|хочу|хотим|требуется|долж\w*|покаж\w*|"
    r"подойд\w*|выбер\w*|вариант\w*|поддерж\w*|работ\w*|сразу|обоих|обеих|чтобы|"
    r"характеристик\w*|допуска\w*|устройств\w*)\b"
)


def _terms(text):
    return {w[:5] for w in _WORD.findall(text_key(text)) if len(w) >= 3}


def _fold(text):
    name = re.sub(r"[^a-zа-яё0-9+./]+", "", text_key(text))
    return {"microatx": "matx", "microатх": "matx"}.get(name, name)


def _identifiers(text):
    # Use only self-contained values or segments of a delimited technical enumeration.
    parts = re.split(r"[,;|()]|\s+/\s+", text_key(text))
    return {
        _fold(p)
        for p in parts
        if 2 <= len(p.strip()) <= 30
        and re.fullmatch(r"[a-z0-9][a-z0-9. /+-]*", p.strip())
        and re.search("[a-z]", p)
        and p.strip() not in _STOP
    }


# Buyer-language glue never establishes a property. Keep all numbers, units, technical acronyms,
# negations, brand and catalog-derived feature words outside this vocabulary.
_GLUE = set(
    """
покажите куплю какие какой какая каком нужен нужна надо нужно нужны нам мне мой наша нашем наше для нашего
подходит подойдут подберите предложите подбираем ищем ищу хочу хотим хотелось требуются требуется
есть имеют имеется должно должен должна должны будет будем чтобы которая который которые которых
котором которого чтобы при это этим этом оно один сразу обе обоих оба обеих также другой новом
работать работает работали работа поддерживает поддержка должна быть будет нужна показаны пожалуйста
условия условиям задачу выбрать подыскать предпочтительно обязательно именно минимум максимум хотя
меньше больше менее более ровно передача характеристиках характеристике должно должна обязателен
варианты подобрать можно ли ищем выбираем самое у меня нас интересует подбери наличии сможет под формата
""".split()
)
_GLUE = {w[:5] for w in _GLUE}


def _morph(text):
    return {s[:6] if len(s) > 6 else s[:5] for s in _WORD.findall(text_key(text)) if len(s) >= 4}


class ScopedProperties:
    def __init__(self, postings):
        self.numeric = defaultdict(lambda: defaultdict(list))
        self.field_units = defaultdict(set)
        self.identifiers = defaultdict(lambda: defaultdict(set))
        self.enums = defaultdict(lambda: defaultdict(set))
        self.bool_phrases = {}
        self.phrases = defaultdict(lambda: defaultdict(set))
        _, reviewed = reviewed_vocabulary()
        aliases = {(field, _fold(value)): names for (field, value), names in reviewed.items()}
        for key, observations in postings.items():
            if _IGNORED_FIELD.search(text_key(key)):
                continue
            for terms, ids in observations.items():
                value = " ".join(terms)
                for phrase in aliases.get((text_key(key), _fold(value)), ()):
                    self.phrases[phrase][key].update(ids)
                measured = measurement(value)
                if measured:
                    dimension, number = measured
                    self.numeric[dimension][key].append((number, ids))
                    self.field_units[key].add(unit_name("".join(terms[1:])))
                    continue
                if value in {"да", "есть", "yes", "true"}:
                    self.bool_phrases[key] = self.bool_phrases.get(key, set()) | ids
                for name in _identifiers(value):
                    self.identifiers[name][key].update(ids)
                # A term must actually distinguish values. Numbers, units, negative
                # and optional descriptions cannot prove a category by themselves.
                if len(terms) > 10 or any(
                    t in {"не", "без", "нет", "кроме", "опция", "опционально", "для"} for t in terms
                ):
                    continue
                for token in terms:
                    if len(token) >= 5 and re.fullmatch(r"[а-я]+", token):
                        self.enums[next(iter(_morph(token)))][key].update(ids)

    def match(self, query, identity_terms):
        raw = text_key(query)
        if _NEG.search(raw) or " или " in raw:
            return None
        groups, consumed, bindings = [], [], []
        for match, dimension, value, op in measurements(raw):
            fields = self.numeric.get(dimension, {})
            if not fields:
                return None
            nearby = _terms(
                raw[max(0, match.start() - 40) : match.start()] + " " + raw[match.end() : match.end() + 15]
            )
            scores = {
                key: (
                    len(nearby & _terms(key)),
                    unit_name(match["unit"]) in self.field_units[key],
                )
                for key in fields
            }
            high = max(scores.values())
            best = [key for key, score in scores.items() if score == high]
            if len(best) != 1:
                return None
            key = best[0]
            accepted = set()
            for number, ids in fields[key]:
                if (
                    op == "min"
                    and number >= value
                    or op == "max"
                    and number <= value
                    or op == "eq"
                    and number == value
                ):
                    accepted.update(ids)
            groups.append(accepted)
            bindings.append(key)
            consumed.append(match.span())
        for phrase, fields in self.phrases.items():
            if len(fields) != 1:
                continue
            hit = re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", raw)
            if hit:
                field, ids = next(iter(fields.items()))
                groups.append(ids)
                bindings.append(field)
                consumed.append(hit.span())
        words = list(re.finditer(r"[a-z0-9]+", raw))
        for i, start in enumerate(words):
            if any(a <= start.start() < b for a, b in consumed):
                continue
            for last in reversed(words[i : i + 4]):
                phrase = raw[start.start() : last.end()]
                if not re.fullmatch(r"[a-z0-9. /+-]+", phrase):
                    continue
                fields = self.identifiers.get(_fold(phrase))
                if not fields or len(fields) != 1 or _terms(phrase) <= identity_terms:
                    continue
                key, ids = next(iter(fields.items()))
                bindings.append(key)
                groups.append(ids)
                consumed.append((start.start(), last.end()))
                break
        for word in re.finditer(r"[а-я]{5,}", raw):
            if _terms(word[0]) <= identity_terms or any(a <= word.start() < b for a, b in consumed):
                continue
            fields = self.enums.get(next(iter(_morph(word[0]))), {})
            if len(fields) == 1:
                key, ids = next(iter(fields.items()))
                groups.append(ids)
                bindings.append(key)
                consumed.append(word.span())
        raw_terms = _terms(raw)
        for label, ids in self.bool_phrases.items():
            field_terms = _terms(label)
            if len(field_terms) >= 2 and field_terms <= raw_terms:
                groups.append(ids)
                bindings.append(label)
        if len(groups) < 2 or len(set(bindings)) < 2 and len(set(consumed)) < 2:
            return None
        remaining = list(raw)
        for a, b in consumed:
            remaining[a:b] = " " * (b - a)
        tail = _FILL.sub(" ", "".join(remaining))
        if re.search(r"\d|\bне\b", tail):
            return None
        supported = identity_terms | set().union(*(_terms(x) for x in bindings))
        if _terms(tail) - supported - _GLUE:
            return None
        return set.intersection(*(set(g) for g in groups)), tuple(dict.fromkeys(bindings))
