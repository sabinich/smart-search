"""Bind a purchase to a named catalog family, then verify each sale variant independently."""

from collections import defaultdict
from dataclasses import dataclass
import re

from .normalize import layout_candidates, one_edit, text_key, tokens
from .procurement import alias_key

_RELEASE_MARKER = re.compile(
    r"(?<![\w./-])(?:(?:версия|version)\s+)?(?P<release>\d{1,4}(?:\.\d{1,4}){1,3}|20[12]\d)(?![\w./-])"
)
_REPAIR_PREFIX = re.compile(
    r"^(?:(?:ищу|ищем|купить|покажи(?:те)?|найди(?:те)?|нужен|нужна|нужно|нужны|лицензия на)\s+)+")
_REPAIR_PROTECTED = re.compile(r"\b(?:артикул\w*|sku|вместо|аналог\w*|кроме|не|без|или|либо)\b")
_CONSTRAINT_WORDS = {"только", "строго", "лицензия", "подписка", "обновление", "поддержка"}
_CONTEXT = re.compile(r"\b(?:аналог\w*|вместо|кроме|совместим\w*|сравн\w*|либо|или|альтернатив\w*)\b")
_GENERIC = set("программа программное обеспечение лицензия лицензии лицензий версия редакция комплект пакеты пакет "
               "система офис сервер рабочая станция офисный для на софт pro professional studio standard edition "
               "enterprise team single business software server office windows linux android macos desktop plus cloud backup".split())
_PERPETUAL = re.compile(r"\b(?:бессроч\w*|perpetual|без (?:подписки|ежегодного продления))\b")
_RENEW = re.compile(r"\b(?:продлен\w*|обновлен\w*|upgrade|renewal|техподдержк\w*)\b")
_NEW = re.compile(r"\b(?:впервые|(?:перв\w*|нов\w*|первоначальн\w*)\s+(?:покупк\w*|лицензи\w*))\b")
_EDITION = re.compile(r"\b(?:professional|pro|standard|ultimate|enterprise|business|premium|team|single|site|проф|стандарт|корп)\b")
_NUMBER_WORDS = dict.fromkeys("один одна одно одного одной одном".split(), "1")
_NUMBER_WORDS.update(dict(zip("два две двух три трех четыре четырех пять пяти шесть шести десять десяти".split(),
                              "2 2 2 3 3 4 4 5 5 6 6 10 10".split())))
_NUMBER = re.compile(r"\b(?:" + "|".join(_NUMBER_WORDS) + r")\b")
_TERM = re.compile(r"(?<![\d.,])(\d{1,4})\s*(дн(?:ей|я)?|день|месяц\w*|мес|год\w*|лет)\b")
_COUNT = re.compile(r"\b(\d{1,5})\s*[- ]?\s*(пк|компьютер\w*|проектор\w*|устройств\w*|рабоч\w* мест\w*|"
                    r"сотрудник\w*|разработчик\w*|человек\w*|пользовател\w*|user\w*|монтажер\w*)\b")
_EXPLICIT_RELEASE = re.compile(r"\b(?:верси\w*|version)\s+(\d+(?:\.\d+)*)\b")
_EDITION_WORD = {"профессиональная": "professional", "профессиональную": "professional", "профессиональной": "professional"}
_PLATFORMS = {"macos": r"\b(?:для|под|на)\s+(?:mac(?:os)?|мак|мас|os x)\b",
              "windows": r"\b(?:для|под|на)\s+windows\b",
              "linux": r"\b(?:для|под|на)\s+linux\b", "android": r"\b(?:для|под|на)\s+android\b"}


def numbers(text):
    return _NUMBER.sub(lambda m: _NUMBER_WORDS[m[0]], text_key(text))


def term_values(text):
    result = set()
    for n, unit in _TERM.findall(text):
        if unit.startswith("д") and unit != "да":
            result.add(f"{int(n)} дн.")
        else:
            result.add(f"{int(n) * (12 if unit.startswith('год') or unit == 'лет' else 1)} мес.")
    if re.search(r"\b(?:на год|годов\w*)\b", text):
        result.add("12 мес.")
    if re.search(r"\bполгода\b", text) and not any(s.endswith("дн.") for s in result):
        result.add("6 мес.")
    if _PERPETUAL.search(text):
        result.add("бессрочная")
    return result


def identity_words(title, vendor, *, omit_release=False, keep_subtitle=False):
    title = text_key(title)
    vendor = text_key(vendor)
    if vendor and title.startswith(vendor + " "):
        remainder = title[len(vendor):].strip()
        # An eponymous product can have a complete model name identical to
        # its publisher. Keep that name if the tail begins with license details.
        if not remainder.startswith(("(", ",")):
            title = remainder
    title = re.sub(r"^лицензи[ия]\w*\s*[,:-]\s*", "", title)
    punctuation = r"[,;(]" if keep_subtitle else r"[,;(]|\s+[-–]\s+"
    head = re.split(punctuation + r"|\s+(?:\d+\s+)?(?:лицензи\w*|подписка)\b", title, maxsplit=1)[0]
    if omit_release:
        releases = list(_RELEASE_MARKER.finditer(head))
        if len(releases) == 1 and re.search(r"[a-zа-я]", head[:releases[0].start()]):
            release = releases[0]
            head = head[:release.start()] + " " + head[release.end():]
    return tuple(tokens(head))


def _edit_keys(words):
    yield words
    for pos, word in enumerate(words):
        if not 4 <= len(word) <= 25 or not word.isalpha() or word in _CONSTRAINT_WORDS:
            continue
        for index in range(len(word)):
            yield words[:pos] + (word[:index] + word[index + 1:],) + words[pos + 1:]


def _one_name_edit(original, alias):
    if len(original) != len(alias):
        return False
    changes = [(a, b) for a, b in zip(original, alias) if a != b]
    return (len(changes) == 1 and all(word.isalpha() and word not in _CONSTRAINT_WORDS for word in changes[0])
            and len(changes[0][1]) >= (5 if len(alias) > 1 else 7) and one_edit(*changes[0]))


def contains(words, phrase):
    return any(words[i:i + len(phrase)] == phrase for i in range(len(words) - len(phrase) + 1))


def count_unit(word):
    if word.startswith("проектор"):
        return "projector"
    if word == "пк" or word.startswith(("компьютер", "устройств")):
        return "device"
    return "user"


def identity_releases(query, identity):
    text = text_key(query)
    prefix = _REPAIR_PREFIX.match(text)
    start = prefix.end() if prefix else 0
    return tuple(dict.fromkeys(
        match["release"] for match in _RELEASE_MARKER.finditer(text)
        if match.start() == start or contains(identity, tuple(tokens(match["release"])))
    ))


def conflicting_purchases(query, family=None):
    text = numbers(query)
    if _CONTEXT.search(text):
        return False
    releases = set(_EXPLICIT_RELEASE.findall(text))
    if family and releases:
        releases.update(identity_releases(query, family.identity))
    if len(releases) > 1:
        return True
    counts = defaultdict(set)
    for amount, unit in _COUNT.findall(text):
        counts[count_unit(unit)].add(amount)
    return any(len(amounts) > 1 for amounts in counts.values())


@dataclass(frozen=True)
class FamilyMatch:
    docs: tuple
    qualifiers: tuple
    duration: str | None
    academic: bool
    initial: bool
    subscription: bool
    business: bool = False
    identity: tuple = ()
    counts: tuple = ()
    release: str | None = None
    renewal: bool = False
    workstation: bool = False

    def accepts(self, row):
        title = numbers(row["title"])
        attrs = row.get("attributes") or {}
        # A family can also contain add-ons or editions of another product.
        head = identity_words(row["title"], row.get("vendor", ""))
        if self.identity and not contains((*tokens(row.get("vendor", "")), *head), self.identity):
            return False
        def values(key):
            return {text_key(v) for v in attrs.get(key, ()) if v}

        def field_words(key):
            return " ".join(values(key))

        terms = term_values(title)
        if self.duration:
            declared = set().union(*(term_values(v) for v in values("Срок действия")))
            if self.duration not in terms | declared or (terms and self.duration not in terms):
                return False
            if declared and self.duration not in declared and not self.duration.endswith("дн."):
                return False
        action = field_words("Тип лицензии")
        if self.renewal != bool(_RENEW.search(title + " " + action)):
            return False
        if self.initial and not re.search(r"\b(?:full|базов\w*|полн\w*|новая лицензия|initial)\b", action + " " + title):
            return False
        if self.subscription and not re.search(r"\b(?:подписк\w*|subscription)\b", action + " " + title):
            return False
        audience = field_words("Тип организации") + " " + title
        if self.academic and not re.search(r"\b(?:академическ\w*|education\w*)\b", audience):
            return False
        if self.business and not re.search(r"\b(?:коммерческ\w*|business)\b", audience):
            return False
        edition = title + " " + field_words("Версия")
        if self.release and not re.search(r"\b(?:верс\w*\s+|v\.?\s*)?" + re.escape(self.release) + r"(?![\w.])", edition):
            return False
        for word in self.qualifiers:
            if word in _PLATFORMS:
                if not re.search(_PLATFORMS[word], title + " " + field_words("Платформа") + " " + field_words("Совместимая архитектура/платформа")):
                    return False
            elif word == "персональная" or word == "физических":
                if not re.search(r"\b(?:персональн\w*|физлиц\w*|физическ\w* лиц\w*|personal)\b", title + " " + field_words("Пользователь")):
                    return False
            elif word not in tokens(edition):
                return False
        if self.workstation and not re.search(r"\b(?:рабоч\w* станци\w*|workstation)\b", title):
            return False
        offered = {(int(n), count_unit(unit)) for n, unit in _COUNT.findall(title)}
        if re.search(r"\bsingle\b", edition):
            offered.add((1, "user"))
        offered.update((int(v), "user") for v in values("К-во пользователей до") if v.isdecimal())
        return all(pair in offered for pair in self.counts)

    def variant_ids(self, conn):
        rows = conn.execute("""SELECT offer_id,title,vendor,attributes FROM catalog_offers
                               WHERE kind='software' AND doc_key=ANY(%s::text[])""", (list(self.docs),))
        return [row["offer_id"] for row in rows if self.accepts(row)]


class FamilyNames:
    def __init__(self, rows):
        self.by_term = defaultdict(list)
        self.surface_docs = defaultdict(set)
        self.spelling = defaultdict(set)
        self.folded = defaultdict(set)
        aliases_in_catalog = set()
        for row in rows:
            core = identity_words(row["title"], row["vendor"])
            complete = tuple(tokens(row["title"]))
            lead = tuple(tokens(row["vendor"]))
            if not core:
                continue
            aliases = [core, lead + core]
            unversioned = identity_words(row["title"], row["vendor"], omit_release=True)
            if unversioned != core and len(unversioned) >= 2:
                aliases.extend((unversioned, lead + unversioned))
            extended = identity_words(row["title"], row["vendor"], keep_subtitle=True)
            if 2 <= len(extended) <= 10 and extended != core:
                aliases.extend((extended, lead + extended))
            if len(core) > 1 and lead and core[0] in lead:
                aliases.append(core[1:])
            if len(core) >= 2 and len(complete) <= 25:
                self.surface_docs[complete].add(row["doc_key"])
            for alias in set(aliases):
                if not 1 <= len(alias) <= 12 or not set(alias) - _GENERIC:
                    continue
                if len(alias) == 1 and (len(alias[0]) < 4 or alias[0].isdigit()):
                    continue
                self.by_term[alias[-1]].append((alias, row["doc_key"]))
                if (len(alias) >= 2 or len(alias[0]) >= 7) and len(alias) <= 8:
                    aliases_in_catalog.add(alias)
        for alias in aliases_in_catalog:
            for key in set(_edit_keys(alias)):
                self.spelling[key].add(alias)
            self.folded[alias_key(" ".join(alias))].add(alias)

    def recover(self, query):
        """Resolve a damaged leading name only against identifiers in the catalog."""
        text = text_key(query)
        if _CONTEXT.search(text) or _REPAIR_PROTECTED.search(_PERPETUAL.sub("", text)):
            return None
        prefix = _REPAIR_PREFIX.match(text)
        start = prefix.end() if prefix else 0
        matches = list(re.finditer(r"\w+", text[start:]))
        if not 1 <= len(matches) <= 17:
            return None
        proposals = []
        for width in range(min(len(matches), 9), 0, -1):
            end = matches[width - 1].end() + start
            words = tuple(m.group() for m in matches[:width])
            surface = text[start:end]
            variants = set().union(*(self.spelling.get(key, ()) for key in _edit_keys(words)))
            matched = {alias for alias in variants if _one_name_edit(words, alias)}
            folded = self.folded.get(alias_key(surface), ()) if len(surface) >= 7 else ()
            matched.update(alias for alias in folded if alias != words and (
                not any(c.isdigit() for c in surface)
                or tuple(re.findall(r"\d+", surface)) == tuple(re.findall(r"\d+", " ".join(alias)))
            ))
            for candidate in layout_candidates(surface):
                layout_words = tuple(tokens(candidate.query))
                if layout_words != words and self.folded.get(alias_key(candidate.query)) and (
                    layout_words in self.folded[alias_key(candidate.query)]
                ):
                    matched.add(layout_words)
            for alias in sorted(matched):
                if len(alias) == width:
                    prefix_parts = []
                    cursor = start
                    for replacement, spelling in zip(alias, matches[:width]):
                        left, right = spelling.start() + start, spelling.end() + start
                        prefix_parts.extend((text[cursor:left], replacement))
                        cursor = right
                    replacement = "".join(prefix_parts)
                elif any(word.isdigit() for word in words):
                    continue
                else:
                    replacement = " ".join(alias)
                repaired = text[:start] + replacement + text[end:]
                if match := self.match(repaired):
                    proposals.append((repaired, match))
            if proposals:
                identities = {match.docs for _, match in proposals}
                return min(proposals, key=lambda pair: pair[0]) if len(identities) == 1 else None
        return None

    def match(self, query):
        text = text_key(query)
        if _CONTEXT.search(text) or re.search(r"\b(?:не|без)\b", _PERPETUAL.sub("", text)):
            return None
        words = tuple(tokens(text))
        exact = self.surface_docs.get(words)
        hits = [(alias, doc) for word in set(words) for alias, doc in self.by_term.get(word, ())
                if (not exact or doc in exact) and contains(words, alias)]
        if not hits:
            return None
        length = max(len(alias) for alias, _ in hits)
        best = [(a, d) for a, d in hits if len(a) == length]
        alias = best[0][0]
        if any(a != alias for a, _ in best):
            return None
        rest = re.sub(r"(?<!\w)" + r"\W+".join(map(re.escape, alias)) + r"(?!\w)", " ", text)
        rest = numbers(rest)
        release = _EXPLICIT_RELEASE.search(rest)
        qualifiers = [m[0] for m in _EDITION.finditer(text)]
        qualifiers.extend(_EDITION_WORD[t] for t in tokens(rest) if t in _EDITION_WORD)
        if m := re.search(r"\b(?:редакци\w*|edition)\s+([a-z][a-z0-9-]*)", rest):
            qualifiers.append(m[1])
        for proof, pattern in _PLATFORMS.items():
            if re.search(pattern, rest):
                qualifiers.append(proof)
        if re.search(r"\bфизлиц\w*\b", rest):
            qualifiers.append("физических")
        if re.search(r"\b(?:для дома|для себя|персональн\w* лицензи\w*)\b", rest):
            qualifiers.append("персональная")
        # Unexplained adjacent model names or version numbers cannot be discarded.
        trailing = words[words.index(alias[0]):]
        if contains(trailing, alias):
            end = next(i for i in range(len(trailing)) if trailing[i:i+length] == alias) + length
            after = trailing[end:end+1]
            if after and re.fullmatch(r"[a-z][a-z0-9-]*|\d+", after[0]) and after[0] not in qualifiers:
                return None
        durations = term_values(rest)
        if len(durations) > 1:
            return None
        counts = tuple((int(n), count_unit(u)) for n,u in _COUNT.findall(rest))
        return FamilyMatch(tuple(sorted({d for _, d in best})), tuple(dict.fromkeys(qualifiers)), next(iter(durations), None),
                           bool(re.search(r"\b(?:академическ\w*|для (?:вуза|университета))\b", rest)),
                           bool(_NEW.search(rest)), bool(re.search(r"\bподписк\w*", _PERPETUAL.sub("", rest))),
                           bool(re.search(r"\b(?:для офиса|для компани\w*|коммерческ\w*|рабочи\w+ компьютер\w*)", rest)),
                           alias, counts, release[1] if release else None, bool(_RENEW.search(_PERPETUAL.sub("", rest))),
                           bool(re.search(r"\b(?:для|на) рабоч\w* станци\w*",rest)))
