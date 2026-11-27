"""Recover an intended product class from a buying scene."""

import re
from dataclasses import dataclass

from .catalog_intent import requested_text, requests_software
from .hardware_specs import parse_requested_specs
from .hardware_topics import hardware_subject, typed_purchase_topic
from .normalize import interpret, structured_code, tokens
from .offer_retrieval import OfferDemand, offer_demand
from .task_catalog import TaskProfile
from .task_match import has_search_choices, task_frames, task_matches
from .topics import describes_task

_REQUIRES_PROOF = re.compile(
    r"\d|\b(?:совместим\w*|конкретн\w*|строго|обязательн\w*|модел\w*|артикул\w*|"
    r"исключ\w*|без|только)\b"
)
_ENVIRONMENT = re.compile(r"\bбез\s+(?:выхода\s+в\s+интернет|розетк\w*)\b")
_PURCHASE = re.compile(r"\b(?:планиру\w*|требу\w*|понадоб\w*|потребу\w*|приобр\w*|что\s+взять)\b")


@dataclass(frozen=True, slots=True)
class PurposeRequest:
    query: str
    goal: str
    context: str
    demand: OfferDemand

    @classmethod
    def read(cls, query, filters):
        intent = interpret(query)
        if (intent.navigation or intent.explicit_code or structured_code(intent.exact_code)
                or intent.kind == "software" or filters.get("kind") == "software"
                or (filters.get("kind") != "hardware" and requests_software(intent.literal))
                or len(tokens(intent.lexical)) < 7
                or not (describes_task(intent.lexical) or _PURCHASE.search(intent.lexical))
                or has_search_choices(intent.lexical)):
            return None
        frame = task_frames(intent.lexical)
        if len(tokens(frame.goal)) < 4 or (frame.rejected and describes_task(frame.rejected)):
            return None
        requested = requested_text(frame.goal)
        specs = parse_requested_specs(frame.goal).constraints
        if (hardware_subject(requested) is None and hardware_subject(frame.goal) is None
                or typed_purchase_topic(requested, exact=True)
                or _REQUIRES_PROOF.search(_ENVIRONMENT.sub("", requested))
                or any((spec.field, spec.operator, spec.value) != ("wifi", "has", "any") for spec in specs)):
            return None
        demand = offer_demand(frame.goal, rejected=frame.rejected)
        if demand.conflicting or demand.compatibility or demand.absent:
            return None
        return cls(query, frame.goal, " ".join(part for part in (frame.context, frame.rejected) if part), demand)

    def direct(self, inventory, scope):
        topics = task_matches(self.query, hardware_checked=True)
        if len(topics) != 1:
            return None
        topic = topics[0]
        ids = [cid for cid, name in inventory.categories.items()
               if (scope is None or cid in scope)
               and re.fullmatch(topic.category_pattern, name, re.IGNORECASE)]
        if len(ids) != 1:
            return None
        return TaskProfile(ids[0], topic.label, topic.title_pattern, (), ())

    def rank(self, semantic, scope):
        if _ENVIRONMENT.search(self.goal) or not semantic or not semantic.task_catalog:
            return (), None
        vector = semantic.encode(self.goal, 0.12, wait=0.02)
        if vector is None:
            return (), None
        index = semantic.task_catalog
        focused = index.rank(self.goal, vector, category_scope=scope, limit=10)
        if not self.context or select_purpose(focused):
            return focused, vector
        # Use context to resolve a missing object, while retaining candidates
        # from the actual request when a nearby object is already owned.
        scene = f"{self.goal}. Контекст: {self.context}"
        if (context_vector := semantic.encode(scene, 0.10)) is None:
            return focused, vector
        recalled = index.rank(scene, context_vector, category_scope=scope, limit=8)
        return sorted({item.profile: item for item in [*recalled, *focused]}.values(),
                      key=lambda item: -item.score)[:10], vector


def select_purpose(candidates):
    if not candidates:
        return None
    best, *rest = candidates
    # The retrieval score is relative to the taxonomy. Require evidence in
    # addition to the margin, so an arbitrary winner cannot open a section.
    if best.score < 2.9 or best.neighbor < 0.30 or best.lexical < 12 or best.facet < 0.79:
        return None
    other = next((item for item in rest if item.profile.topic != best.profile.topic), None)
    if other and best.score - other.score < 0.36:
        return None
    return best


def model_purposes(candidates):
    # Relative ranking always returns something. Require absolute similarity
    # and a lexical connection before sending a class to the optional model.
    return [item for item in candidates if item.neighbor >= 0.32 and item.facet >= 0.80
            and item.lexical >= 12 and item.score >= 1.45][:8]
