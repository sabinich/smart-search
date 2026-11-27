"""Retrieve hardware subtypes from descriptions of the work being purchased."""

import json
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .hardware_topics import hardware_subject
from .normalize import tokens
from .task_match import _CHOICE, task_frames
from .topics import Topic, describes_task


_STOP = frozenset("""
а без ближе будет бы в вам весь во вот все где да для до его если еще уже за и из или им как
к какой какую кто ли мы на надо нам нас не нет нужно нужен нужна нужны ни но о от по под
подскажите подобрать приобрести при про с со там только то у через чем что чтоб чтобы это я
ищем ищу хочется хотим хотелось можно есть так одно один два нужен хотели перед после самый
вариант товар устройство штуку оборудование решение рабочий поставка купить отдел компания
""".split())
def task_subject(query):
    frame = task_frames(query)
    size = len(tokens(frame.goal))
    if size < 4 or (size < 6 and not describes_task(frame.goal)):
        return None
    # For alternatives keep both actions as evidence and force confirmation.
    subject = hardware_subject(_CHOICE.sub(" и ", frame.goal))
    if subject is None:
        return None
    return frame, bool(_CHOICE.search(frame.goal))


def select_task(candidates, *, disjunction=False, offer_index=None, demand=None, available=True, inventory=None):
    if offer_index and demand and demand.hard and not demand.compatibility and not disjunction:
        candidates = [item for item in candidates if offer_index.supports(item.profile.topic, demand, available, inventory)]
    if not candidates:
        return None, []
    first, *rest = candidates
    supported = (first.score >= 2.15 and first.neighbor >= 0.23 and first.facet >= 0.795
                 and (first.lexical >= 10 or (first.reference >= 0.86 and first.lexical >= 5)))
    if not supported:
        return None, []
    close = [candidate for candidate in rest if first.score - candidate.score < 0.23]
    if disjunction:
        close = rest[:2]
    if close or disjunction:
        return None, [candidate.profile.topic for candidate in [first, *close][:3]]
    return first.profile.topic, []


@dataclass(frozen=True, slots=True)
class TaskProfile:
    category_id: str
    label: str
    title_pattern: str
    capabilities: tuple[str, ...]
    examples: tuple[str, ...]

    @property
    def topic(self):
        return Topic(self.label, "", re.compile(""), self.title_pattern, "hardware", self.category_id)


@dataclass(frozen=True, slots=True)
class TaskCandidate:
    profile: TaskProfile
    score: float
    neighbor: float
    lexical: float
    facet: float
    reference: float

    def trace(self):
        return {"category_id": self.profile.category_id, "label": self.profile.label,
                "title_pattern": self.profile.title_pattern}


@lru_cache(maxsize=4)
def load_task_profiles(path=None):
    source = Path(path) if path else Path(__file__).with_suffix(".json")
    data = json.loads(source.read_text(encoding="utf-8"))
    profiles, identities = [], set()
    for row in data:
        category, pattern = row["category_id"], row["title_pattern"]
        key = category, pattern
        if not category.isascii() or not category.isdecimal() or key in identities:
            raise ValueError(f"Invalid or duplicate task profile {category}")
        examples = tuple(dict.fromkeys(row["examples"]))
        capabilities = tuple(dict.fromkeys(row["capabilities"]))
        if not row["label"] or not capabilities or not examples:
            raise ValueError(f"Task profile {category} has no functional evidence")
        identities.add(key)
        profiles.append(TaskProfile(category, row["label"], pattern, capabilities, examples))
    return tuple(profiles)


def _features(text):
    words = [word for word in tokens(text) if word not in _STOP and len(word) >= 3 and not word.isdecimal()]
    for word in words:
        yield "=" + word
        if len(word) >= 5:
            yield word[:5]
        if len(word) >= 8:
            yield "#" + word[:7]
    for left, right in zip(words, words[1:]):
        yield left[:5] + " " + right[:5]


class TaskCatalog:
    """Combine independent lexical, example, synopsis and classifier evidence."""

    def __init__(self, encoder, profiles, *, conn=None, reference=None):
        import numpy as np

        self.np = np
        self.profiles = tuple(profiles)
        if not self.profiles:
            raise ValueError("Task catalog is empty")
        self.coordinates = tuple(profile.category_id for profile in self.profiles)
        examples = [example for profile in self.profiles for example in profile.examples]
        lengths = np.array([len(profile.examples) for profile in self.profiles])
        self.starts = np.concatenate(([0], np.cumsum(lengths)[:-1]))
        example_vectors = self._encode(encoder, examples, query=True)
        self.center = example_vectors.mean(axis=0)
        self.examples = self._unit(example_vectors - self.center)
        self.facets = self._encode(encoder, [
            profile.label + ". " + ". ".join(profile.capabilities) for profile in self.profiles
        ], query=False)
        self.weights = self._classifier(lengths)
        self.postings = self._postings()
        self.reference = reference
        self.category_names = {}
        self.documents = None
        self.profile_documents = ()
        if conn is not None:
            self._load_documents(conn, encoder.model_id)

    def _encode(self, encoder, rows, *, query):
        vectors = []
        for start in range(0, len(rows), 32):
            vectors.extend(encoder.encode(rows[start:start + 32], query=query))
        return self._unit(self.np.asarray(vectors, dtype=self.np.float32))

    def _unit(self, vectors):
        norms = self.np.linalg.norm(vectors, axis=-1, keepdims=True)
        return vectors / self.np.maximum(norms, 1e-8)

    def _classifier(self, lengths):
        np = self.np
        # Avoid favoring subtypes with more paraphrases.
        labels = np.repeat(np.arange(len(lengths)), lengths)
        samples = self.examples / np.sqrt(lengths[labels]).astype(np.float32)[:, None]
        targets = np.eye(len(lengths), dtype=np.float32)[labels] / np.sqrt(lengths[labels]).astype(np.float32)[:, None]
        gram = samples.T @ samples + 0.45 * np.eye(samples.shape[1], dtype=np.float32)
        return np.linalg.solve(gram, samples.T @ targets)

    def _postings(self):
        postings = defaultdict(list)
        for index, profile in enumerate(self.profiles):
            variants = [*profile.capabilities, *profile.examples]
            counts = Counter(term for variant in variants for term in set(_features(variant)))
            for term in set(_features(profile.label)):
                counts[term] += 2
            for term, frequency in counts.items():
                postings[term].append((index, 0.8 + 0.2 * min(frequency, 4)))
        return postings

    def _load_documents(self, conn, model_id):
        np = self.np
        rows = conn.execute("""
            WITH shapes AS (
                SELECT category_id, pattern, ordinal - 1 AS profile_index
                FROM unnest(%s::text[], %s::text[]) WITH ORDINALITY AS t(category_id, pattern, ordinal)
            )
            SELECT d.category_id, c.name, v.embedding::text AS embedding, array_agg(s.profile_index) AS profiles
            FROM search_documents d
            JOIN catalog_categories c USING (category_id)
            JOIN catalog_offers o ON o.doc_key=d.doc_key AND o.available
            JOIN search_vectors v ON v.doc_key=d.doc_key AND v.text_hash=d.text_hash AND v.model_id=%s
            JOIN shapes s ON s.category_id=d.category_id AND (s.pattern='' OR o.title_norm ~* s.pattern)
            WHERE d.kind='hardware' AND d.has_available
            GROUP BY d.doc_key,d.category_id,c.name,v.embedding
            ORDER BY d.doc_key
        """, (list(self.coordinates), [p.title_pattern for p in self.profiles], model_id)).fetchall()
        if not rows:
            return
        members = [[] for _ in self.profiles]
        vectors = []
        for index, row in enumerate(rows):
            vectors.append(np.fromstring(row["embedding"][1:-1], dtype=np.float32, sep=","))
            self.category_names[row["category_id"]] = row["name"]
            for category_profile in row["profiles"]:
                members[category_profile].append(index)
        self.documents = np.asarray(vectors, dtype=np.float32)
        self.profile_documents = tuple(np.array(values, dtype=np.int32) for values in members)

    def lexical_scores(self, text):
        scores = self.np.zeros(len(self.profiles), dtype=self.np.float32)
        for key in set(_features(text)):
            postings = self.postings.get(key, ())
            if not postings:
                continue
            idf = math.log2(1 + len(self.profiles) / len(postings))
            weight = 0.60 if key.startswith("=") else 0.50 if key.startswith("#") else 1.35 if " " in key else 1.0
            for index, frequency in postings:
                scores[index] += idf * weight * frequency
        return scores

    def signals(self, text, embedding):
        np = self.np
        vector = self._unit(np.asarray(embedding, dtype=np.float32))
        projected = self._unit(vector - self.center)
        similarities = np.einsum("ij,j->i", self.examples, projected)
        return (np.maximum.reduceat(similarities, self.starts), self.lexical_scores(text),
                np.einsum("ij,j->i", self.facets, vector),
                np.einsum("ij,i->j", self.weights, projected))

    def _catalog_signals(self, embedding):
        np = self.np
        vector = np.asarray(embedding, dtype=np.float32)
        product = np.zeros(len(self.profiles), dtype=np.float32)
        if self.documents is not None:
            similarities = np.einsum("ij,j->i", self.documents, vector)
            product[:] = np.nan
            for i, ids in enumerate(self.profile_documents):
                if len(ids):
                    limit = min(len(ids), 3)
                    product[i] = np.partition(similarities[ids], -limit)[-limit:].mean()
            product = np.where(np.isnan(product), np.nanmedian(product), product)
        scores = self.reference.category_scores(vector) if self.reference else {}
        neutral = np.median(list(scores.values())) if scores else 0
        previous = np.asarray([scores.get(self.category_names.get(category), neutral) for category in self.coordinates])
        return product, previous

    def rank(self, text, embedding, *, category_scope=None, limit=10):
        np = self.np
        signals = (*self.signals(text, embedding), *self._catalog_signals(embedding))
        weights = ((0.20, 0.12, 0.05, 0.28, 0.26, 0.09) if self.documents is not None
                   else (0.34, 0.18, 0.18, 0.30, 0, 0))
        scores = sum(weight * (signal - np.mean(signal)) / max(np.std(signal), 1e-6)
                     for weight, signal in zip(weights, signals, strict=True))
        order = sorted(range(len(self.profiles)), key=lambda index: (-scores[index], self.coordinates[index], index))
        return [
            TaskCandidate(self.profiles[index], float(scores[index]),
                          *(float(signals[signal][index]) for signal in (0, 1, 2, 5)))
            for index in order if category_scope is None or self.coordinates[index] in category_scope
        ][:limit]
