"""Match hardware purchases described by function to actual catalog leaves."""

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .hardware_topics import hardware_subject
from .normalize import text_key, tokens
from .topics import _topic


@dataclass(frozen=True)
class Purpose:
    category: str
    name: str
    terms: tuple[tuple[str, ...], ...]
    title_pattern: str = ""
    examples: tuple[str, ...] = ()

    def topic(self):
        return _topic(self.name, f"^{re.escape(text_key(self.category))}$", "", self.title_pattern, kind="hardware")


@lru_cache(maxsize=1)
def catalog_purposes():
    data = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
    return tuple(Purpose(row["category"], row["name"], tuple(tuple(group) for group in row["terms"]),
                         row.get("title_pattern", ""), tuple(row["examples"])) for row in data)


def _word_matches(word, prefix):
    if len(prefix) <= 3 and prefix.isascii():
        return word == prefix
    return word.startswith(prefix)


def _group_indexes(words, alternatives):
    return {index for index, word in enumerate(words)
            if any(_word_matches(word, prefix) for prefix in alternatives)}


def _evidence(words, profile):
    return [indexes for terms in profile.terms if (indexes := _group_indexes(words, terms))]


def purpose_topics(query, profiles=None):
    """Use independent concept evidence and report ties as selectable classes."""
    subject = hardware_subject(query)
    if not subject:
        return []
    focused = tuple(dict.fromkeys(tokens(subject)))
    words = tuple(dict.fromkeys((*focused, *tokens(query))))
    focused_indexes = range(len(focused))
    weights = []
    for profile in catalog_purposes() if profiles is None else profiles:
        groups = _evidence(words, profile)
        if not groups or len(groups) != len(profile.terms) or len(set.union(*groups)) < len(groups):
            continue
        focal_groups = sum(any(index in focused_indexes for index in group) for group in groups)
        if focal_groups:
            weights.append((2 * len(groups) + focal_groups, profile))
    if not weights:
        return []
    highest = max(weight for weight, _ in weights)
    candidates = {}
    for weight, profile in sorted(weights, key=lambda row: (-row[0], row[1].name)):
        if weight < highest - 1:
            break
        candidates.setdefault((profile.category, profile.title_pattern), profile.topic())
    return list(candidates.values())[:3]


class PurposeIndex:
    """A few curated descriptions per category, embedded with the search encoder."""

    def __init__(self, encoder, profiles=None):
        import numpy as np

        self.np = np
        self.profiles = tuple(catalog_purposes() if profiles is None else profiles)
        passages = [f"{profile.name}. {example}" for profile in self.profiles for example in profile.examples]
        vectors = []
        for start in range(0, len(passages), 32):
            vectors.extend(encoder.encode(passages[start:start + 32]))
        self.vectors = np.asarray(vectors, dtype=np.float32)

    def category_scores(self, embedding):
        scores = self.np.einsum("ij,j->i", self.vectors, self.np.asarray(embedding, dtype=self.np.float32))
        best = {}
        offset = 0
        for profile in self.profiles:
            end = offset + len(profile.examples)
            best[profile.category] = max(best.get(profile.category, -1.0), max(scores[offset:end], default=-1.0))
            offset = end
        return best

    def classify(self, embedding, query=""):
        scores = self.np.einsum("ij,j->i", self.vectors, self.np.asarray(embedding, dtype=self.np.float32))
        by_category = {}
        words = tokens(query)
        offset = 0
        for profile in self.profiles:
            end = offset + len(profile.examples)
            score = max(scores[offset:end], default=-1.0)
            offset = end
            matches = _evidence(words, profile) if score >= 0.86 else []
            corroborated = (len(matches) >= 2 and len(matches) == len(profile.terms)
                            and len(set.union(*matches)) >= len(matches))
            combined = score + (0.008 if corroborated else 0)
            previous = by_category.get(profile.category)
            if previous is None or combined > previous[0]:
                by_category[profile.category] = combined, score, corroborated, profile
        ordered = sorted(by_category.values(), key=lambda row: -row[0])
        if not ordered or ordered[0][0] < 0.88:
            return None, []
        (best, score, corroborated, profile), *others = ordered
        margin = 0.007 if corroborated else 0.011
        if corroborated and score >= 0.874 and (not others or best - others[0][0] >= margin):
            return profile.topic(), []
        return None, [item.topic() for combined, _, _, item in ordered[:3] if best - combined < margin]
