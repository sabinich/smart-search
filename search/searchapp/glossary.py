"""Exact-term retrieval candidates from the optional local PM glossary."""

import csv
import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Literal

from .normalize import BITS, text_key


_HEADERS = {"kind", "group_id", "src", "dst", "weight"}
_LITERAL_PUNCTUATION = frozenset(" -./:+%&№→,()'’" + BITS)
_GROUP_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_WEIGHT = re.compile(r"[0-9]+(?:\.[0-9]+)?")
_MAX_EXPANSIONS = 32
_WORD = re.compile(r"[^\W_]+")
_EXCLUDED = re.compile(r"\b(?:без|кроме|не|вместо|под|для)\s+(?:(?:нуж\w*|ищ\w*|работ\w+\s+с)\s+)?$")
_EXCLUDED_QUALIFIER = re.compile(
    r"\b(?:без|кроме|вместо|не\s+(?:нуж\w*|ищ\w*))\s+"
    r"(?:[а-я]+(?:ого|ему|ому|ой|ых|ым|ую|ый|ая|ое)\s+){1,2}$"
)


@dataclass(frozen=True)
class Expansion:
    query: str
    kind: Literal["one_way", "group"]
    matched_source: str
    group_id: str | None
    weight: float


def _literal(value: str) -> str | None:
    if not isinstance(value, str) or len(value) > 240 or not value.isprintable():
        return None
    label = value.strip()
    if not label or not label[0].isalnum() or "://" in label or label.casefold().startswith("www."):
        return None
    if not all(char.isalnum() or char in _LITERAL_PUNCTUATION for char in label):
        return None
    return label


class Glossary:
    def __init__(self, directions, groups, weight: float | None, row_count: int):
        self.weight = weight
        self.row_count = row_count
        self._directions = directions
        self._groups = groups
        self._memberships = defaultdict(set)
        for group_id, members in groups.items():
            for key in members:
                self._memberships[key].add(group_id)

    @classmethod
    def from_csv(cls, path: Path) -> "Glossary":
        """Load a reviewed CSV. A missing optional file yields an empty glossary."""
        try:
            handle = path.open(encoding="utf-8-sig", newline="")
        except FileNotFoundError:
            return cls({}, {}, None, 0)

        directions = defaultdict(dict)
        groups = defaultdict(dict)
        weight = None
        row_count = 0
        with handle:
            reader = csv.reader(handle, strict=True)
            try:
                header = next(reader, [])
                if len(header) != len(_HEADERS) or set(header) != _HEADERS:
                    raise ValueError("Invalid glossary CSV headers")
                for cells in reader:
                    if not cells:
                        continue
                    if len(cells) != len(header):
                        raise ValueError(f"Glossary row {reader.line_num} has an invalid column count")
                    row = dict(zip(header, cells, strict=True))
                    where = f"Glossary row {reader.line_num}"
                    raw_weight = row["weight"].strip()
                    if len(raw_weight) > 64 or not _WEIGHT.fullmatch(raw_weight):
                        raise ValueError(f"{where} has an invalid weight")
                    current_weight = Decimal(raw_weight)
                    if not 0 < current_weight <= 1:
                        raise ValueError(f"{where} has a weight outside (0, 1]")
                    if weight is not None and current_weight != weight:
                        raise ValueError(f"{where} violates the uniform glossary weight")
                    weight = current_weight
                    row_count += 1

                    source = _literal(row["src"])
                    if source is None:
                        raise ValueError(f"{where} has an invalid source literal")
                    source_key = text_key(source)
                    group_id = row["group_id"].strip()
                    if row["kind"] == "one_way":
                        destination = _literal(row["dst"])
                        if group_id or destination is None or source_key == text_key(destination):
                            raise ValueError(f"{where} has an invalid one-way pair")
                        destination_key = text_key(destination)
                        pair = (source, destination)
                        edges = directions[source_key]
                        edges[destination_key] = min(pair, edges.get(destination_key, pair))
                    elif row["kind"] == "group":
                        if row["dst"].strip() or not _GROUP_ID.fullmatch(group_id):
                            raise ValueError(f"{where} has an invalid group member")
                        members = groups[group_id]
                        members[source_key] = min(source, members.get(source_key, source))
                    else:
                        raise ValueError(f"{where} has an unrecognized kind")
            except (csv.Error, UnicodeError):
                raise ValueError(f"Invalid UTF-8 CSV near glossary row {reader.line_num}") from None
        if any(len(members) < 2 for members in groups.values()):
            raise ValueError("Glossary groups require at least two distinct normalized members")
        return cls(directions, groups, float(weight) if weight is not None else None, row_count)

    def expansions(self, term: str, limit: int = 8) -> list[Expansion]:
        """Return one-hop lookup terms. Callers must verify catalog relevance."""
        weight = self.weight
        literal = _literal(term)
        if limit <= 0 or literal is None or weight is None:
            return []
        limit = min(limit, _MAX_EXPANSIONS)
        key = text_key(literal)
        directions = self._directions.get(key, {})
        candidates = [Expansion(target, "one_way", source, None, weight)
                      for _, (source, target) in sorted(directions.items())[:limit]]

        memberships = self._memberships.get(key, ())
        if len(candidates) == limit or len(memberships) != 1:
            return candidates
        group_id = next(iter(memberships))
        members = self._groups[group_id]
        for target_key, target in sorted(members.items()):
            if target_key == key or target_key in directions:
                continue
            if key in self._directions.get(target_key, {}):
                continue  # Group membership cannot reverse an explicit one-way pair.
            candidates.append(Expansion(target, "group", members[key], group_id, weight))
            if len(candidates) == limit:
                break
        return candidates

    def contextual_sources(self, text: str) -> list[str]:
        """Reviewed literal terms in prose, longest at each word boundary."""
        value = text_key(text)
        words = list(_WORD.finditer(value))
        found = []
        end = -1
        for index, left in enumerate(words):
            prefix = value[:left.start()]
            if (left.start() < end or prefix.endswith(("-", ".", "/"))
                    or _EXCLUDED.search(prefix) or _EXCLUDED_QUALIFIER.search(prefix)):
                continue
            for right in reversed(words[index:index + 4]):
                if value[right.end():right.end() + 1] in {"-", "/"} or (
                    value[right.end():right.end() + 1] == "." and value[right.end() + 1:right.end() + 2].isalnum()
                ):
                    continue
                source = value[left.start():right.end()]
                if not (len(source) >= 5 or (len(source) >= 3 and source.isascii() and source.isalpha())):
                    continue
                if source in self._directions or len(self._memberships.get(source, ())) == 1:
                    if source not in found:
                        found.append(source)
                    end = right.end()
                    break
        return found
