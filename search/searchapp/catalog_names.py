"""Recover pasted or dictated product titles from the catalog's own text."""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache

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
_BUYING = re.compile(r"\b(?:нуж\w*|ищ\w*|покажи\w*|закуп\w*|заказ\w*|куп\w*|есть|позици\w*)\b")
_ASIDE = re.compile(r"\((?:лицензи\w*|верси\w*|подписка)\b[^()]*\)")
_NAME_CLAUSE = re.compile(r"[;!?]|\.(?=\s|$)")
_NEGATIVE_OR_REFERENCE = re.compile(r"\b(?:совместим\w*|против|замена|поддержк\w*)\b")
_MENTION_STOP = _ANCHOR_STOP | frozenset(
    "серверная серверный server компании программный комплекс продукт программа системы "
    "пакет комплект программное обеспечение плюс бессрочные бессрочная программ лицензия физлиц годовая "
    "сетевой версия полнофункциональная базовая полная рабочем месте лицензии активации стандартный "
    "office cloud desktop windows linux macos android mobile для при приеме использование право pro".split()
)
_LICENSE_ROLE = {
    "server": (re.compile(r"\b(?:для сервер\w*|серверн\w+\s+(?:лицензи\w*|редакци\w*|позици\w*))\b"),
               re.compile(r"\bсерверн\w+\s+(?:лицензи\w*|редакци\w*)\b")),
    "workstation": (re.compile(r"\b(?:для рабоч\w+ станци\w*|на рабоч\w+ мест\w*)\b"),
                    re.compile(r"\b(?:рабоч\w+ (?:станци\w*|мест\w*)|workstation)\b")),
}
_MIXED_VISUAL = str.maketrans("abekmhopctyx", "авекмнорстух")


def _words(text):
    return tuple(_WORD.findall(text))


def _anchor(text):
    return len(text) >= 3 and any(c.isalpha() for c in text) and text not in _ANCHOR_STOP


def _numbers(text):
    return tuple(n.replace(",", ".") for n in _NUMBER.findall(text))


def _name_keys(word):
    if re.search(r"[а-я]", word) and re.search(r"[a-z]", word):
        word = word.translate(_MIXED_VISUAL)
    alias = alias_key(word)
    if (len(alias) >= 5 and alias.isalpha()):
        sound = re.sub(r"([a-z])\1+", r"\1", re.sub(r"[aeiouy]", "", alias))
        if len(sound) >= 4:
            return ("literal:" + alias, "sound:" + sound)
    return ("literal:" + alias,)


def _mention_anchor(word):
    return _anchor(word) and word not in _MENTION_STOP and not re.fullmatch(r"(?:v\d+|\d+[a-zа-я])", word)


@dataclass(frozen=True, slots=True)
class CatalogName:
    doc_key: str
    title: str
    corrected: bool


@dataclass(frozen=True, slots=True)
class CatalogMention:
    doc_key: str
    title: str
    anchors: tuple[str, ...]
    role: str | None
    correction: str | None


class CatalogNames:
    def __init__(self, rows):
        self.entries = []
        self.literal = defaultdict(set)
        self.folded = defaultdict(set)
        self.postings = defaultdict(set)
        self.mention_words = {}
        self.mention_terms = defaultdict(set)
        for row in rows:
            title = row["title"]
            literal = text_key(title)
            doc = row["doc_key"]
            brief = _words(_ASIDE.sub(" ", literal))[:14]
            if len(brief) >= 2:
                self.mention_words[doc] = (title, brief)
                for word in set(brief):
                    if _mention_anchor(word):
                        for key in _name_keys(word):
                            self.mention_terms[key].add(doc)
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

    @lru_cache(maxsize=256)
    def find_in_sentence(self, query):
        text = text_key(query)
        if len(text) > 300 or not _BUYING.search(text) or _RELATIONAL.search(text):
            return None
        first = _NAME_CLAUSE.split(text, maxsplit=1)[0]
        spans = list(_WORD.finditer(first))
        words = tuple(m[0] for m in spans)
        if len(words) < 2 or _NEGATIVE_OR_REFERENCE.search(first):
            return None
        forms = []
        hits = Counter()
        for word in words:
            keys = set(_name_keys(word))
            if len(word) >= 4 and word.isalpha():
                keys.update(key for repair in layout_candidates(word) for key in _name_keys(repair.query))
            forms.append(keys)
            if _mention_anchor(word):
                docs_for_word = set()
                for key in keys:
                    docs = self.mention_terms.get(key, ())
                    if 0 < len(docs) <= 125:
                        docs_for_word.update(docs)
                hits.update(docs_for_word)
        candidates = [doc for doc, count in hits.most_common(100) if count >= 2]
        if not candidates:
            return None

        roles = [name for name, (wanted, _) in _LICENSE_ROLE.items() if wanted.search(text)]
        if len(roles) > 1:
            return None
        role = roles[0] if roles else None
        matches = []
        for doc in candidates:
            title, label = self.mention_words[doc]
            if role and not _LICENSE_ROLE[role][1].search(text_key(title)):
                continue
            normalized = [set(_name_keys(word)) for word in label]
            for i in range(len(words) - 1):
                for j in range(len(label) - 1):
                    if words[i] != label[j] and not forms[i].intersection(normalized[j]):
                        continue
                    width = 1
                    while i + width < len(words) and j + width < len(label) and width < 8:
                        typed, expected = words[i + width], label[j + width]
                        if typed != expected and (any(c.isdigit() for c in typed + expected)
                                                  or not forms[i + width].intersection(normalized[j + width])):
                            break
                        width += 1
                    phrase = label[j:j + width]
                    anchors = sum(_mention_anchor(word) for word in phrase)
                    if width < 2 or not anchors or len("".join(phrase)) < 7:
                        continue
                    if anchors == 1 and width == 2 and not any(any(c.isdigit() for c in word) for word in phrase):
                        continue
                    if i + width < len(words) and re.fullmatch(r"v?\d[\d.,]*", words[i + width]):
                        continue
                    original = words[i:i + width]
                    if any(a != b and (any(c.isdigit() for c in a + b)) for a, b in zip(original, phrase)):
                        continue
                    exact = sum(a == b for a, b in zip(original, phrase))
                    correction = (text[:spans[i].start()] + " ".join(phrase) + text[spans[i+width-1].end():]
                                  if exact != width else None)
                    match = CatalogMention(doc, title, phrase, role, correction)
                    matches.append(((width, anchors, exact), match))
        if not matches:
            return None
        best = max(ranking for ranking, _ in matches)
        distinct = {match.doc_key: match for ranking, match in matches if ranking == best}
        return next(iter(distinct.values())) if len(distinct) == 1 else None
