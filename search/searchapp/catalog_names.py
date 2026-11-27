"""Recover pasted or dictated product titles from the catalog's own text."""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from .normalize import layout_candidates, one_edit, text_key
from .procurement import alias_key, same_alias


_WORD = re.compile(r"[^\W_]+(?:[.,]\d+)*")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_OPENING = re.compile(r"^(?:купить|заказать|найти|ищу|ищем|нужен|нужна|нужно|нужны|покажи(?:те)?)[ ,]+")
_RELEASE = re.compile(
    r"(?<![\w.])(?:v\.?\s*\d{1,4}(?:[.]\d+)*|(?:версия|version)\s+\d{1,4}(?:[.]\d+)*"
    r"|20[0-3]\d|\d{1,4}(?:[.]\d{1,4}){1,2})(?![\w.])"
)
_RELATIONAL = re.compile(r"\b(?:артикул\w*|sku|аналог\w*|вместо|кроме|без|не|или|либо|сравн\w*)\b")
_ANCHOR_STOP = frozenset(
    "цена лицензия лицензии лицензию подписка версия месяц месяцев год года лет срок активные"
    " активация бессрочная для новое продукт решение необходимы стандартная редакция лицензий".split()
)


def _words(text):
    return tuple(_WORD.findall(text))


def _anchor(text):
    return len(text) >= 3 and any(c.isalpha() for c in text) and text not in _ANCHOR_STOP


def _numbers(text):
    return tuple(n.replace(",", ".") for n in _NUMBER.findall(text))


@dataclass(frozen=True, slots=True)
class CatalogName:
    doc_key: str
    title: str
    corrected: bool


class CatalogNames:
    def __init__(self, rows):
        self.entries = []
        self.literal = defaultdict(set)
        self.folded = defaultdict(set)
        self.postings = defaultdict(set)
        for row in rows:
            title = row["title"]
            literal = text_key(title)
            words = _words(literal)
            if len(words) < 3 or not any(_anchor(w) for w in words):
                continue
            original = (row["doc_key"], title)
            self._add(words, original)
            # An unmentioned release can resolve a family if there is only
            # one catalog answer. An explicit version must always match.
            reduced = _words(_RELEASE.sub(" ", literal))
            if reduced != words and len(reduced) >= 3:
                self._add(reduced, original, omitted=True)

    def _add(self, words, original, *, omitted=False):
        index = len(self.entries)
        doc, title = original
        self.entries.append((words, doc, title, omitted))
        self.literal[words].add(index)
        if len(words) >= 4:
            self.folded[alias_key(" ".join(words))].add(index)
            for word in set(words):
                if _anchor(word):
                    self.postings[word].add(index)

    def _pick(self, indices, *, corrected):
        found = [self.entries[i] for i in indices]
        if len({data[1] for data in found}) != 1:
            return None
        _, doc, title, omitted = min(found, key=lambda data: (data[3], len(data[2]), data[2]))
        return CatalogName(doc, title, corrected and not omitted)

    def find(self, query):
        text = _OPENING.sub("", text_key(query).strip(" .!?"))
        words = _words(text)
        if not 3 <= len(words) <= 30 or _RELATIONAL.search(text):
            return None
        exact = self.literal.get(words, ())
        # Multiple offers with precisely the same input cannot select one SKU.
        if exact:
            original = {i for i in exact if not self.entries[i][3]}
            return self._pick(original or exact, corrected=False)
        if len(words) < 4:
            return None

        same_text = {i for i in self.folded.get(alias_key(" ".join(words)), ())
                     if _numbers(" ".join(self.entries[i][0])) == _numbers(text)}
        if same_text:
            return self._pick(same_text, corrected=True)
        layouts = set()
        for repair in layout_candidates(text):
            if _numbers(repair.query) == _numbers(text):
                layouts.update(self.literal.get(_words(text_key(repair.query)), ()))
        if layouts:
            return self._pick(layouts, corrected=True)

        # Match at most one damaged word. Independent catalog words have to
        # constrain the shortlist before comparing spellings.
        postings = sorted((self.postings[w] for w in set(words)
                           if _anchor(w) and 0 < len(self.postings.get(w, ())) <= 650), key=len)
        if len(postings) < 2:
            return None
        overlap = Counter(i for matches in postings[:8] for i in matches)
        candidates = set()
        for i, count in overlap.items():
            if count < 2:
                continue
            option = self.entries[i][0]
            if len(option) != len(words):
                continue
            changes = [(a, b) for a, b in zip(words, option) if a != b]
            if len(changes) != 1:
                continue
            a, b = changes[0]
            if not (len(a) >= 3 and len(b) >= 4 and a.isalpha() and b.isalpha()):
                continue
            if one_edit(a, b) or same_alias(a, b) or (
                a.isascii() != b.isascii() and one_edit(alias_key(a), alias_key(b))
            ):
                candidates.add(i)
        return self._pick(candidates, corrected=True) if candidates else None
