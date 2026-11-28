import hashlib
import hmac
import json
import logging
import re
from contextlib import asynccontextmanager
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from secrets import token_bytes
from time import perf_counter
from typing import Annotated, Literal, NamedTuple
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Path as PathParam, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from psycopg import DatabaseError
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout
from pydantic import BaseModel, ConfigDict, Field

from . import analytics, configurator
from .assistance import (Assistant, ExternalAssistant, auto_assistance_allowed, can_assist, clarified_query,
                         external_assistance_allowed, preserves_requirements, standalone_answer)
from .catalog_names import declared_software_identity
from .category_overview import Overview
from .cable_selection import CableSelection
from .property_graph import PropertyMatch
from .workload_selection import NotebookWorkload
from .property_planner import PropertyPlanner
from .purpose_recovery import PurposeRequest, model_purposes, select_purpose
from .model_diversity import diversify
from .catalog_intent import requested_text
from .family_identity import conflicting_purchases
from .function_intent import function_topic
from .config import Settings
from .database import MIGRATIONS
from .discovery import discover
from .fact_provenance import offer_claims
from .platform_choice import desktop_platform
from .related_catalog import nearby_models, nearby_software, solution_topic
from .encoder import Encoder
from .guidance import (answer_clauses, branch_query, branch_reply, catalog_question, positive_answer, has_unstructured_conditions, is_unspecified_product_request, opening_question, purchase_scene, reply_vendors,
                       scene_only, shopping_frame)
from .hardware_purposes import PurposeIndex, catalog_purposes
from .hardware_specs import parse_requested_specs
from .llms_full import render_llms_full
from .llms_store import STORE_LLMS_DIR, render_store_llms_full, render_store_llms_txt
from .mcp_rate_limit import MCPRateLimitMiddleware, MCPRateLimiter
from .mcp_server import create_mcp_server, streamable_asgi
from .normalize import interpret, structured_code, text_key
from .offer_retrieval import OfferTaskIndex
from .offers import OFFER_COLUMNS, category_scope, family_counts, family_offers, list_values
from .procurement import prepare_intent, supplier_candidates
from .product_lookup import requires_exact_part_number, stated_vendor
from .promotions import offer_promotion
from .search import (MAX_RESULTS, Semantic, _cards, _facet_values, _fact_offers, _primary_page, _topic_offers, add_supplements, effective_filters,
                     named_family_parameters, search, search_parameters, supplementary_groups, top_four)
from .showcase import catalog_showcase
from .suggestions import BrowseCatalog, complete, diverse_browse_rows
from .task_catalog import TaskCatalog, load_task_profiles
from .task_match import task_frames
from .topics import Topic

WEB = Path(__file__).resolve().parent / "web"
REQUIRED_MIGRATIONS = sorted(path.name for path in MIGRATIONS.glob("[0-9]*.sql"))
log = logging.getLogger(__name__)
BoundedText = Annotated[str, Field(min_length=1, max_length=96)]
CatalogId = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]
Values = BoundedText | Annotated[list[BoundedText], Field(max_length=24)]
Price = Annotated[Decimal, Field(ge=0, le=1_000_000_000_000)]


class SearchFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["software", "hardware"] | None = None
    vendor: Values | None = None
    license_type: Values | None = None
    platform: Values | None = None
    duration: Values | None = None
    edition: Values | None = None
    organization_type: Values | None = None
    category_id: CatalogId | Annotated[list[CatalogId], Field(max_length=24)] | None = None
    min_price: Price | None = None
    max_price: Price | None = None
    available: bool | None = None


TaskPreset = Literal["servers", "antivirus", "backup", "laptops", "switches", "astra-linux"]

# Catalog category IDs used by the storefront's task shortcuts.
_TASK_PRESETS = {
    "servers": ("сервер", "hardware", ("86563", "87093", "87268", "87276")),
    "antivirus": ("антивирус для организаций", "software", ("650",)),
    "backup": ("резервное копирование", "software", ("1033",)),
    "laptops": ("ноутбук", "hardware", ("70824",)),
    "switches": ("коммутатор", "hardware", ("85741",)),
    "astra-linux": ("Astra Linux", "software", ("222320",)),
}


def task_scope(conn, task, query, filters):
    if task is None:
        # A short request to display an item has the same identity as its noun
        # phrase. Keep the original text in the public response.
        short = re.sub(r"^\s*(?:покажи(?:те)?|найди(?:те)?)[,\s]+", "", query, count=1, flags=re.I)
        return (short if short and len(short.split()) <= 4 else query), filters
    default, kind, roots = _TASK_PRESETS[task]
    if filters.get("kind", kind) != kind:
        return query, None
    selected = list(roots)
    if host := list_values(filters.get("category_id")):
        host_scope = set(category_scope(conn, host))
        task_categories = set(category_scope(conn, selected))
        # Keep only roots of shared subtrees, whether the host chose an
        # ancestor of a task category or a more specific descendant.
        selected = sorted((set(selected) & host_scope) | (set(host) & task_categories))
        if not selected:
            return query, None
    query = query.strip()
    scoped = {**filters, "kind": kind, "category_id": selected}
    if task == "astra-linux":
        scoped["offer_family"] = "121231"
    intent = interpret(query)
    if not query or intent.constraints_only or is_unspecified_product_request(intent):
        return default, effective_filters(intent, scoped)
    return query, scoped


class SearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: Annotated[str, Field(max_length=500)]
    filters: SearchFilters = Field(default_factory=SearchFilters)
    limit: Annotated[int, Field(ge=4, le=MAX_RESULTS)] = 8
    mode: Literal["lexical", "hybrid", "adaptive"] | None = None
    previous_search_id: UUID | None = None
    session_id: UUID | None = None
    clarification_selected: bool = False
    assist: bool | None = None
    task: TaskPreset | None = None
    answer: Annotated[str, Field(max_length=160)] | None = None
    discovery_kind: Literal["software", "hardware"] | None = None
    discovery_categories: Annotated[list[CatalogId], Field(max_length=6)] = Field(default_factory=list)


class SuggestInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: Annotated[str, Field(max_length=96)] = ""
    filters: SearchFilters = Field(default_factory=SearchFilters)
    task: TaskPreset | None = None


OfferId = Annotated[str, Field(min_length=1, max_length=256, pattern=r"^[^\x00-\x1f\x7f]+$")]


class RecommendationsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    offer_ids: Annotated[list[OfferId], Field(min_length=1, max_length=12)]
    filters: SearchFilters = Field(default_factory=SearchFilters)
    limit: Annotated[int, Field(ge=1, le=8)] = 4


def recommend_selected(conn, offer_ids, filters, limit):
    """Resolve exact cart/PDP SKU anchors in the current catalog snapshot."""
    unique = list(dict.fromkeys(offer_ids))
    rows = conn.execute(f"""
        SELECT {OFFER_COLUMNS}
        FROM catalog_offers o JOIN catalog_categories c USING (category_id)
        WHERE o.offer_id = ANY(%(ids)s) AND o.available AND o.price > 0
        ORDER BY array_position(%(ids)s::text[], o.offer_id)
    """, {"ids": unique}).fetchall()
    selected = [row["offer_id"] for row in rows]
    groups = supplementary_groups(conn, rows, (), filters, limit=limit)
    return {**groups, "anchor_offer_ids": selected,
            "unresolved_offer_ids": [offer_id for offer_id in unique if offer_id not in selected]}


class VariantRefinements(BaseModel):
    model_config = ConfigDict(extra="forbid")
    license_type: BoundedText | None = None
    platform: BoundedText | None = None
    duration: BoundedText | None = None
    edition: BoundedText | None = None
    organization_type: BoundedText | None = None


class FamilyOfferInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: Annotated[str, Field(max_length=500)]
    filters: SearchFilters = Field(default_factory=SearchFilters)
    refinements: VariantRefinements = Field(default_factory=VariantRefinements)
    offset: Annotated[int, Field(ge=0, le=1_000_000)] = 0
    limit: Annotated[int, Field(ge=1, le=24)] = 6
    search_id: UUID | None = None
    task: TaskPreset | None = None
    answer: Annotated[str, Field(max_length=160)] | None = None
    inventory: Literal["quote"] | None = None


def normalized_filters(filters):
    normalized = {}
    for name, value in filters.model_dump(exclude_none=True).items():
        if name != "category_id" and isinstance(value, (str, list)):
            value = text_key(value) if isinstance(value, str) else list(dict.fromkeys(clean for item in value if (clean := text_key(item))))
        if value != "" and value != []:
            normalized[name] = value
    return normalized


def variant_scope(secret, query, filters, *, inventory=None):
    choices = {name: sorted(value) if isinstance(value, list) else value for name, value in filters.items()}
    scope = [text_key(query), choices]
    if inventory == "quote":
        scope.append(inventory)
    content = json.dumps(scope, sort_keys=True, default=str).encode()
    return hmac.new(secret, content, hashlib.sha256).hexdigest()


class SearchTurn(NamedTuple):
    query: str | None
    scope: dict
    prompt: dict | None = None
    topic: Topic | CableSelection | PropertyMatch | NotebookWorkload | None = None
    title_anchors: tuple[str, ...] = ()


def product_dialog(conn, query, answer, filters, state=None):
    """Rebuild the same buyer-selected scope for search, pagination and variants."""
    offer_index = getattr(state, "offer_index", None)
    models = getattr(offer_index, "models", None)
    if not answer and ((models and models.find(query)) or requires_exact_part_number(query)):
        return None
    intent = interpret(query)
    if not answer and (classified := explicit_overview(query, intent, state)):
        return catalog_turn(conn, query, None, filters, intent, state, topic=classified)
    names = getattr(offer_index, "catalog_names", None)
    if names and not answer and filters.get("kind") != "hardware" and (
        declared_software_identity(query) or names.find_in_sentence(query)
    ):
        return None
    subject = answer if answer and is_unspecified_product_request(interpret(query)) else query if not answer else ""
    if filters.get("kind") != "software" and (cable := CableSelection.match(subject)):
        scope = effective_filters(interpret(query), filters)
        if scope is not None:
            return SearchTurn(subject, {**scope, "kind": "hardware"}, topic=cable)
    if filters.get("kind") != "software":
        workload_intent = interpret(clarified_query(query, answer))
        scoped_notebooks = list_values(filters.get("category_id")) == ["70824"]
        if not workload_intent.explicit_code and (workload := NotebookWorkload.match(workload_intent.lexical, scoped=scoped_notebooks)):
            index = getattr(state, "browse_catalog", None)
            vendors = index.brand(workload.remainder) if index else None
            if not vendors and re.search(r"[a-z]", workload.remainder):
                vendors = stated_vendor(conn, workload.remainder)
            resolved = scoped_brands(effective_filters(workload_intent, filters), vendors)
            if resolved is None:
                return question_turn(filters, "Какие условия подбора ноутбука нужно применить?", [], True)
            if workload.unverified_terms(vendors):
                return question_turn(filters, "Какие параметры ноутбука обязательны для вашей задачи?", [])
            return SearchTurn(workload_intent.literal, {**resolved, "kind": "hardware"}, topic=workload)
    platform = desktop_platform(query, answer, filters)
    if platform:
        if platform.question:
            options = [{"label": label, "query": label, "action": "answer"} for label in platform.choices]
            return question_turn(filters, platform.question, options, platform.conflict)
        scope = {**filters, "kind": "software", "platform": list(platform.platforms)}
        return SearchTurn(platform.query, scope)
    if not answer and (known_task := function_topic(query)) and filters.get("kind", known_task.kind) == known_task.kind:
        return None
    opening = opening_question(conn, intent)
    if not opening:
        return catalog_turn(conn, query, answer, filters, intent, state)
    topic, vendor, conditions = opening
    selected, excluded, detail = branch_reply(topic, answer, conditions)
    wanted, excluded_vendors, detail = reply_vendors(conn, detail)
    if vendor:
        wanted.add(vendor)
    resolved = effective_filters(intent, filters)
    if len(wanted) > 1:
        resolved = None
    if resolved is not None:
        resolved = effective_filters(interpret(answer or ""), resolved, {"vendor": wanted.pop()} if wanted else None)
    scope = category_scope(conn, filters.get("category_id"))
    scoped = [b for b in topic.branches if filters.get("kind", b.kind) == b.kind
              and (scope is None or b.category in scope)]
    if not scoped and not selected:
        return None
    choices = [branch for branch in scoped if branch not in excluded]
    # A scope or a positive answer can resolve the question. A rejection alone
    # need not imply a purchase of the remaining product.
    matches = [branch for branch in choices if branch in selected]
    if not selected and not excluded and len(choices) == 1:
        matches = choices
    if resolved is not None and len(matches) == 1 and not selected.intersection(excluded):
        branch = matches[0]
        resolved["category_id"] = branch.category
        resolved = exclude_vendors(conn, resolved, excluded_vendors)
        if resolved is not None:
            return SearchTurn(branch_query(branch, detail), resolved)

    conflict = resolved is None or (selected and not matches) or not choices
    question = ("Указанные условия исключают предложенные варианты. Какие условия можно изменить?"
                if conflict else topic.question)
    options = [] if conflict else [{"label": b.label, "query": b.label, "action": "answer"} for b in choices]
    return question_turn(filters, question, options, conflict)


def exclude_vendors(conn, resolved, excluded):
    if not excluded:
        return resolved
    vendors = list_values(resolved.get("vendor"))
    if vendors is None:
        rows = conn.execute("""
            SELECT DISTINCT lower(vendor) AS vendor FROM catalog_offers
            WHERE category_id = %s AND vendor IS NOT NULL AND lower(vendor) <> ALL(%s)
        """, (resolved["category_id"], sorted(excluded)))
        vendors = [row["vendor"] for row in rows]
    allowed = [name for name in vendors if name not in excluded]
    return {**resolved, "vendor": allowed} if allowed else None


def question_turn(filters, question, options, conflict=False):
    guidance = {"question": question, "options": [*options, {"label": "Уточнить запрос", "action": "edit"}]}
    if conflict and filters:
        guidance["options"].append({"label": "Проверить условия витрины", "action": "filters"})
    reason = "conflicting_constraints" if conflict else "ambiguous_query"
    return SearchTurn(None, filters, {
        "status": "no_match" if conflict else "clarify", "route": "clarify", "reason": reason,
        "guidance": guidance, "primary": [], "complements": [], "alternatives": [], "bought_together": [],
        "top_four": [], "suggestions": [], "facets": {}, "minimum_products": 4, "minimum_met": False,
        "distinct_products": 0, "minimum_distinct_met": False, "next_limit": None, "timings_ms": {},
        "inventory": "unavailable" if filters.get("available") is False else "priced",
    })


def finish_search_turn(result, answered):
    """Only an unresolved first turn may ask a question."""
    if result.get("primary") or result.get("alternatives"):
        result["guidance"] = None
        if result.get("assist"):
            result["assist"]["available"] = False
        result.pop("discovery", None)
        if not result.get("primary"):
            result.update(related_only=True, status="no_match", suggestions=[])
        return
    if result["status"] not in {"clarify", "no_match"}:
        return
    if answered or result["reason"] in {"conflicting_constraints", "filters_excluded_all"}:
        result.update(status="no_match", dialog_complete=True, guidance=None, suggestions=[])
        if result["reason"] in {"conflicting_constraints", "filters_excluded_all"}:
            result.pop("discovery", None)
        result["assist"]["available"] = False
        return
    guidance = result.get("guidance") or {}
    choices = any(option.get("query") for option in guidance.get("options", ()))
    if (result["status"] == "no_match" and not choices and result["reason"] != "unspecified_product"
            and not guidance.get("browse_catalog")):
        result.update(dialog_complete=True, guidance=None, suggestions=[])
        result["assist"]["available"] = False


def scoped_brands(filters, brand):
    if not brand or filters is None:
        return filters
    choices = list_values(brand)
    host = list_values(filters.get("vendor"))
    allowed = [v for v in choices if host is None or v in host]
    if not allowed:
        return None
    return {**filters, "vendor": allowed[0] if len(allowed) == 1 else allowed}


def explicit_overview(query, intent, state):
    overview = getattr(getattr(state, "browse_catalog", None), "overview", None)
    if overview and not intent.explicit_code and not structured_code(intent.exact_code):
        return overview.explicit(query, license_conditions=bool(
            {"license_type", "duration"}.intersection(intent.filters)))
    return None


def catalog_turn(conn, original, answer, filters, intent, state, *, topic=None):
    index = getattr(state, "browse_catalog", None)
    overview = getattr(index, "overview", None)
    class_query = intent.lexical if intent.filters.keys() <= {"min_price", "max_price", "available"} else original
    if topic is None and overview and not answer and not intent.explicit_code and not structured_code(intent.exact_code):
        topic = overview.match(class_query) or explicit_overview(original, intent, state)
        if topic is None and filters.get("kind") != "software":
            specs = parse_requested_specs(class_query)
            if any(spec.field in {"native_resolution", "refresh_hz"} for spec in specs.constraints):
                topic = overview.match(specs.lexical)
    if topic:
        resolved = effective_filters(intent, filters)
        if resolved is None:
            return question_turn(filters, "В бюджете и условиях витрины указаны несовместимые ограничения.", [], True)
        scope = category_scope(conn, filters.get("category_id"))
        ids = [cid for cid in topic.category_ids if scope is None or cid in scope]
        if not ids and scope:
            descendants = set(category_scope(conn, list(topic.category_ids)))
            ids = sorted(set(scope) & descendants)
            if ids:
                topic = replace(topic, category_ids=tuple(ids))
        if filters.get("kind") == "software" and topic.kind == "hardware":
            names = getattr(getattr(state, "offer_index", None), "family_names", None)
            if names and names.match(original):
                return None
        if not ids or filters.get("kind", topic.kind) != topic.kind:
            return question_turn(filters, "В выбранном разделе нет товаров этого типа.", [], True)
        resolved.update(kind=topic.kind, category_id=ids)
        if topic.licenses:
            host = list_values(filters.get("license_type"))
            resolved["license_type"] = [v for v in topic.licenses if host is None or v in host]
            if not resolved["license_type"]:
                return question_turn(filters, "В выбранном типе лицензии нет предложений самой ОС.", [], True)
        return SearchTurn(original, resolved, topic=topic)
    advice = shopping_frame(intent)
    if index is None or advice is None:
        return None
    scene = purchase_scene(intent.alternate or intent.lexical)
    vendor = index.brand(scene) or stated_vendor(conn, scene)
    vendor_tokens = {w for v in list_values(vendor) or () for w in v.split()}
    conditions = " ".join(w for w in scene.split() if w.strip(".,;!?") not in vendor_tokens)
    if has_unstructured_conditions(conditions):
        return None
    source = scene if advice else requested_text(task_frames(scene).goal)
    resolved = scoped_brands(effective_filters(intent, filters), vendor)
    if resolved is None:
        return question_turn(filters, "Какие условия выбора производителя нужно применить?", [], True)
    scope = category_scope(conn, resolved.get("category_id"))
    kwargs = {"vendor": resolved.get("vendor"), "scope": scope, "kind": resolved.get("kind")}
    semantic = getattr(state, "semantic", None)
    openings = index.rank(source, **kwargs, semantic=semantic if advice else None)
    if not openings and advice and resolved.get("vendor"):
        openings = index.vendor_choices(resolved["vendor"], scope, resolved.get("kind"))
    if not openings:
        return None
    initial = openings[0]
    if answer:
        if not advice and not index.simple_request(source, initial.topic):
            return None
        response = interpret(answer)
        clauses = answer_clauses(response.lexical)
        goal = requested_text(positive_answer(clauses))
        wanted, excluded, _ = reply_vendors(conn, clauses)
        brand = index.brand(goal) or (sorted(wanted) if wanted else None)
        resolved = scoped_brands(effective_filters(response, resolved), brand)
        if resolved is None:
            return question_turn(filters, "Какие из указанных условий нужно применить?", [], True)
        # Elliptical replies describe the object from the opening ("для дисков").
        # An independently named purchase gets to choose a different category.
        if not scene_only(source) and (goal.startswith("для ") or task_frames(answer).context):
            related = {m.topic.category_id for m in openings[:8] if m.label_hits}
            if related:
                kwargs["scope"] = related
        kwargs["vendor"] = resolved.get("vendor")
        matches = index.rank(goal, **kwargs, semantic=semantic, answer=True, context=scene)
        if not matches:
            if excluded or not goal:
                return question_turn(filters, "Какой тип товара подходит с учётом исключений?", [])
            return SearchTurn(answer, resolved)
        chosen = matches[0]
        if chosen.label_hits or (advice and len(goal.split()) >= 3 and chosen.score >= 6):
            scoped = exclude_vendors(conn, {**resolved, "category_id": chosen.topic.category_id}, excluded)
            if scoped is None:
                return question_turn(filters, "Какие условия выбора производителя можно изменить?", [], True)
            retained = []
            for part in clauses:
                if part.startswith(("не ", "а не ")):
                    others = index.rank(part, kind=chosen.topic.kind)
                    if others and others[0].label_hits and others[0].topic.category_id != chosen.topic.category_id:
                        continue
                retained.append(part)
            purchase = ". ".join(retained)
            if has_unstructured_conditions(purchase, chosen.topic.label):
                return SearchTurn(answer, scoped)
            # A named standard or model in the answer must be present on the
            # returned offer, even when other sentences express indifference.
            brand_words = {w for name in list_values(scoped.get("vendor")) or () for w in name.split()}
            anchors = tuple(dict.fromkeys(w for w in re.findall(r"\b[a-z][a-z0-9]+\b", goal)
                                          if w not in brand_words and w not in {"pc"}))
            return SearchTurn(answer, scoped, topic=chosen.topic, title_anchors=anchors)
    elif advice:
        # Offer live catalog labels for an open purchase, including several
        # subtypes of a single mixed category. Suppress duplicate labels.
        choices = {}
        for match in openings[:10]:
            key = match.topic.category_id, match.topic.title_pattern
            choices.setdefault(key, match.topic.label)
        labels = list(dict.fromkeys(choices.values()))[:4]
        if len(labels) > 1 and (scene_only(source) or not initial.complete or
                               any(m.label_hits and m.topic.category_id != initial.topic.category_id for m in openings[1:4])):
            return question_turn(filters, catalog_question(scene),
                                 [{"label": label, "query": label, "action": "answer"} for label in labels])
    elif initial.complete or (initial.label_hits and any(w.isascii() and w.isalpha() for w in source.split())):
        # Only conversational class browsing is eligible. Named models,
        # specifications and additional required properties use the main search.
        if not index.simple_request(source, initial.topic):
            return None
        return SearchTurn(original, {**resolved, "category_id": initial.topic.category_id}, topic=initial.topic)
    return None


def browse_result(conn, turn, limit, settings, state=None, *, host_filters=None):
    started = perf_counter()
    inventory = "unavailable" if turn.scope.get("available") is False else "priced"
    # For fully bound named fields, the graph has already checked the meaning of
    # each dimension. A mount's supported screen size is not the size of the mount.
    parsed = interpret(turn.topic.remaining_query or "") if isinstance(turn.topic, PropertyMatch) and turn.topic.named_fields else interpret(turn.query)
    params = search_parameters(conn, parsed, turn.scope, inventory=inventory)
    params["title_anchors"] = list(turn.title_anchors)
    if isinstance(turn.topic, NotebookWorkload):
        result = browse_workload(conn, turn, params, state, limit, started)
        if result["primary"] and result["inventory"] == "priced":
            add_supplements(conn, result, host_filters or {}, turn.query)
            result["top_four"] = top_four(result)
            result["minimum_met"] = len(result["top_four"]) == 4
        return result
    if isinstance(turn.topic, (CableSelection, PropertyMatch)):
        rows = turn.topic.rows(conn, params)
        if isinstance(turn.topic, PropertyMatch) and not rows and inventory == "priced" and not (
            {"min_price", "max_price"} & turn.scope.keys()
        ):
            inventory = "quote"
            params = search_parameters(conn, parsed, turn.scope, inventory=inventory)
            rows = turn.topic.rows(conn, params)

    elif isinstance(turn.topic, Overview):
        params = turn.topic.parameters(params)
        rows = turn.topic.rows(conn, params)
        if not rows and inventory == "priced" and turn.topic.kind == "software" and not (
            {"min_price", "max_price"} & turn.scope.keys()
        ):
            quoted = {**params, "inventory": "quote", "available": turn.scope.get("available")}
            if rows := turn.topic.rows(conn, quoted):
                params, inventory = quoted, "quote"
    else:
        rows, _ = _topic_offers(conn, params, turn.topic, False, deadline=started + settings.query_budget_ms / 1000,
                                allow_outside_scope=False)
    result = {"status": "ok" if rows else "no_match", "reason": "catalog_match" if rows else "no_eligible_offers",
              "route": "catalog_capability", "primary": [], "alternatives": [], "complements": [], "bought_together": [],
              "inventory": inventory, "suggestions": [], "next_limit": None, "minimum_products": 4}
    if isinstance(turn.topic, Overview):
        document_total = rows[0].get("scope_count", len(rows)) if rows else 0
        complete_scope = len(rows) == document_total
        for row in rows:
            row.pop("scope_count", None)
    if isinstance(turn.topic, (Overview, PropertyMatch)):
        selector = getattr(getattr(state, "offer_index", None), "inventory_selection", None)
        families = getattr(selector, "model_families", {})
        unique = {}
        for row in diverse_browse_rows(rows, distinct=True):
            row.pop("vendor_rank", None)
            family = families.get(row["offer_id"]) or row["doc_key"]
            unique.setdefault(family, row)
        rows = list(unique.values())
        if len({row["vendor"] for row in rows}) == 1:
            rows = diversify(rows)
        if isinstance(turn.topic, Overview):
            rows.sort(key=lambda row: offer_promotion(row) is None)
            result["primary_total"] = len(_cards(rows, len(rows), "")) if complete_scope else document_total
            if not complete_scope:
                result["primary_total_kind"] = "catalog_documents"
        result["primary"] = _primary_page(result, rows, limit, turn.topic.label)
        if isinstance(turn.topic, Overview):
            family_counts(conn, result["primary"], params)
    else:
        result["primary"] = _primary_page(result, diverse_browse_rows(rows), limit, turn.topic.label)
    if isinstance(turn.topic, PropertyMatch) and turn.topic.evidence:
        for card in result["primary"]:
            facts = turn.topic.evidence.get(card["offer_id"], ())
            card["reason"] = "; ".join(f"{field} — {value}" for field, value in facts)
    if result["primary"] and inventory == "priced":
        add_supplements(conn, result, host_filters or {}, turn.query)
    if result["primary"] and isinstance(turn.topic, Overview) and (corrected := turn.topic.correction(turn.query)):
        result["correction"] = {"query": corrected, "label": corrected}
    result["facets"] = _facet_values(result["primary"])
    result["top_four"] = top_four(result)
    result["distinct_products"] = len({p["doc_key"] for p in result["primary"]})
    result["minimum_distinct_met"] = result["distinct_products"] >= 4
    result["minimum_met"] = len(result["top_four"]) == 4
    result["timings_ms"] = {"total": round((perf_counter() - started) * 1000, 2)}
    return result



def recover_purpose(conn, request, profile, vector, filters, state, limit, budget_ms):
    picked = profile.topic
    intent = interpret(request.query)
    resolved = effective_filters(intent, {**filters, "kind": "hardware"})
    if resolved is None:
        return None
    started = perf_counter()
    initial = "unavailable" if resolved.get("available") is False else "priced"
    tiers = [initial]
    if initial == "priced" and not {"min_price", "max_price"} & resolved.keys():
        tiers.append("quote")
    index = state.offer_index
    for inventory in tiers:
        params = search_parameters(conn, intent, resolved, equipment_request=picked, inventory=inventory)
        # Apply the facts before collapsing families and cutting the page.
        params.update(equipment=None, cap=None)
        rows, _ = _fact_offers(conn, params, picked, False, index, request.goal, vector, request.demand,
                              deadline=started + budget_ms / 1000)
        if rows:
            break
    else:
        return None
    families = index.inventory_selection.model_families
    unique = {}
    for row in diverse_browse_rows(rows, distinct=True):
        family = families.get(row["offer_id"]) or row["doc_key"]
        if family not in unique:
            row["hardware_family"] = family
            unique[family] = row
    result = {
        "status": "ok", "reason": "catalog_match", "route": "catalog_capability",
        "primary": [], "alternatives": [], "complements": [], "bought_together": [], "suggestions": [],
        "inventory": inventory, "minimum_products": 4, "next_limit": None,
        "selection_note": f"Подбор по задаче · {picked.label}",
    }
    result["primary"] = _primary_page(result, unique.values(), limit, picked.label)
    if inventory == "priced":
        add_supplements(conn, result, filters, request.query)
    result["facets"] = _facet_values(result["primary"])
    result["top_four"] = top_four(result)
    result["distinct_products"] = len(result["primary"])
    result["minimum_distinct_met"] = result["distinct_products"] >= 4
    result["minimum_met"] = len(result["top_four"]) == 4
    result["timings_ms"] = {"total": round((perf_counter() - started) * 1000, 2)}
    return result


def has_purpose_inventory(result, profile, index):
    topic = profile.topic
    cards = result["primary"]
    if not result.get("minimum_distinct_met"):
        return False
    members = index.memberships.get((topic.category_id, topic.title_pattern))
    if members is None:
        return all(card["category_id"] == topic.category_id for card in cards)
    member_ids = {index.records[i].offer_id for i in members}
    return all(card["offer_id"] in member_ids for card in cards)



def browse_workload(conn, turn, params, state, limit, started):
    workload = turn.topic
    ranked, basic = workload.rank(workload.rows(conn, params))
    selector = getattr(getattr(state, "offer_index", None), "inventory_selection", None)
    families = getattr(selector, "model_families", {})
    unique = {}
    for _, _, row, reason in ranked:
        unique.setdefault(families.get(row["offer_id"]) or row["doc_key"], (row, reason))
    result = {"status": "ok" if unique and not basic else "no_match", "route": "catalog_workload",
              "reason": "catalog_match" if unique and not basic else "no_eligible_offers",
              "primary": [], "alternatives": [], "complements": [], "bought_together": [], "suggestions": [],
              "inventory": params["inventory"], "minimum_products": 4, "next_limit": None}
    result["selection_note"] = (f"{workload.profile.label}. Доступны варианты для простых сцен. "
                                "Ускоренный рендер на видеокарте для них не подтверждён."
                                if basic else workload.note)
    if not unique:
        result["selection_note"] = ("По этим условиям нет ноутбуков с подтверждённым объёмом памяти "
                                    "и подходящей видеокартой для выбранной нагрузки.")
    cards = list(unique.values())
    reasons = {row["offer_id"]: reason for row, reason in cards}
    shown = _primary_page(result, [row for row, _ in cards], limit, "")
    for card in shown:
        card.update(reason=reasons[card["offer_id"]], evidence_url=workload.profile.source_url)
    if basic:
        result.update(alternatives=shown, related_only=True, next_limit=None)
    else:
        result["primary"] = shown
    result["top_four"] = top_four(result)
    result["facets"] = _facet_values(result["primary"])
    result["distinct_products"] = len(result["primary"])
    result["minimum_distinct_met"] = result["distinct_products"] >= 4
    result["minimum_met"] = len(result["top_four"]) == 4
    result["timings_ms"] = {"total": round((perf_counter() - started) * 1000, 2)}
    return result

def create_app(settings: Settings):
    assistant = (Assistant(settings.assistant_url, timeout=settings.assistant_timeout, token=settings.assistant_key)
                 if settings.assistant_url else None)
    external_url = getattr(settings, "external_assistant_url", None)
    external_assistant = (ExternalAssistant(external_url, model=settings.external_assistant_model,
                                            token=settings.external_assistant_token, timeout=settings.external_assistant_timeout)
                          if external_url else None)
    planner = (PropertyPlanner(settings.property_planner_url, model=settings.property_planner_model,
                               timeout=settings.property_planner_timeout)
               if getattr(settings, "property_planner_url", None) else None)
    mcp_server = create_mcp_server(lambda: app.state)
    mcp_asgi = streamable_asgi(mcp_server)

    @asynccontextmanager
    async def lifespan(app):
        pool = ConnectionPool(settings.dsn, min_size=1, max_size=settings.db_pool_size, timeout=0.65,
                              kwargs={"row_factory": dict_row, "options": "-c statement_timeout=600ms"}, open=False)
        with pool:
            pool.wait(timeout=10)
            profiles = catalog_purposes()
            semantic = None
            task_profiles = ()
            if settings.model_path:
                encoder = Encoder(settings.model_path, threads=settings.model_threads)
                purpose_index = None
                task_catalog = None
                try:
                    purpose_index = PurposeIndex(encoder, profiles)
                except (RuntimeError, MemoryError) as error:
                    log.warning("Hardware purpose index unavailable: %s", type(error).__name__)
                try:
                    task_profiles = load_task_profiles()
                    with pool.connection() as conn:
                        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                        conn.execute("SET LOCAL statement_timeout='4s'")
                        task_catalog = TaskCatalog(encoder, task_profiles, conn=conn, reference=purpose_index)
                except (DatabaseError, OSError, RuntimeError, ValueError, MemoryError) as error:
                    log.warning("Hardware task catalog unavailable: %s", type(error).__name__)
                semantic = Semantic(encoder, purpose_index, task_catalog)
            app.state.offer_index = None
            try:
                task_profiles = task_profiles or load_task_profiles()
                with pool.connection() as conn:
                    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                    conn.execute("SET LOCAL statement_timeout='4s'")
                    app.state.offer_index = OfferTaskIndex.load(
                        conn, semantic.encoder.model_id if semantic else None, task_profiles,
                    )
            except (DatabaseError, OSError, RuntimeError, ValueError, MemoryError) as error:
                log.warning("Offer evidence unavailable: %s", type(error).__name__)
            app.state.browse_catalog = None
            try:
                with pool.connection() as conn:
                    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                    conn.execute("SET LOCAL statement_timeout='4s'")
                    app.state.browse_catalog = BrowseCatalog.load(conn, task_profiles)
            except DatabaseError as error:
                log.warning("Catalog browsing unavailable db_error=%s", type(error).__name__)
            app.state.settings = settings
            app.state.pool = pool
            app.state.semantic = semantic
            app.state.variant_secret = settings.analytics_token.encode() if settings.analytics_token else token_bytes(32)
            try:
                async with mcp_server.session_manager.run():
                    yield
            finally:
                if semantic:
                    semantic.close()

    app = FastAPI(title="Softline catalog search", version="1.0.0", lifespan=lifespan)
    if settings.allowed_origins:
        app.add_middleware(CORSMiddleware, allow_origins=list(settings.allowed_origins),
                           allow_methods=["GET", "POST"], allow_headers=["content-type"])
    app.add_middleware(MCPRateLimitMiddleware, limiter=MCPRateLimiter.from_env())
    app.include_router(analytics.router)
    app.include_router(configurator.router)
    public_analytics = getattr(settings, "public_analytics", False)
    if public_analytics:
        app.include_router(analytics.public_router)
    app.mount("/static", StaticFiles(directory=WEB), name="static")

    @app.get("/", include_in_schema=False)
    def storefront():
        return FileResponse(WEB / "index.html")

    @app.get("/ai", include_in_schema=False)
    @app.get("/ai/", include_in_schema=False)
    def ai_page():
        return FileResponse(WEB / "ai.html", headers={"Cache-Control": "no-store"})

    @app.get("/llms.txt", include_in_schema=False)
    def llms_txt():
        path = STORE_LLMS_DIR / "llms.txt"
        text = path.read_text(encoding="utf-8") if path.is_file() else render_store_llms_txt()
        response = PlainTextResponse(text, media_type="text/plain; charset=utf-8")
        response.headers["Cache-Control"] = "public, max-age=3600"
        return response

    @app.get("/llms-full.txt", include_in_schema=False)
    def llms_full_text(request: Request):
        path = STORE_LLMS_DIR / "llms-full.txt"
        if path.is_file():
            response = PlainTextResponse(path.read_text(encoding="utf-8"),
                                         media_type="text/plain; charset=utf-8")
            response.headers["X-Source"] = "daily-file"
        else:
            started = perf_counter()
            with request.app.state.pool.connection() as conn, conn.transaction():
                conn.execute("SET TRANSACTION READ ONLY")
                text = render_store_llms_full(conn)
            response = PlainTextResponse(text, media_type="text/plain; charset=utf-8")
            response.headers["X-Source"] = "on-demand"
            response.headers["X-Generation-Ms"] = str(round((perf_counter() - started) * 1000, 1))
        response.headers["Cache-Control"] = "public, max-age=3600"
        return response

    @app.get("/analytics", include_in_schema=False)
    def dashboard():
        headers = {"Cache-Control": "no-store"}
        if public_analytics:
            return FileResponse(WEB / "public-analytics.html", headers=headers)
        return RedirectResponse("analytics/private", status_code=307, headers=headers)

    @app.get("/analytics/private", include_in_schema=False)
    def private_analytics_page():
        return FileResponse(WEB / "analytics.html", headers={"Cache-Control": "no-store"})

    @app.get("/health/live", include_in_schema=False)
    def live():
        return {"status": "ok"}

    @app.get("/health/ready", include_in_schema=False)
    def ready(request: Request):
        try:
            with request.app.state.pool.connection() as conn:
                semantic = request.app.state.semantic
                model_id = semantic.encoder.model_id if semantic else None
                installed = conn.execute("SELECT count(*) AS total FROM schema_migrations WHERE name=ANY(%s::text[])",
                                         (REQUIRED_MIGRATIONS,)).fetchone()["total"]
                if installed != len(REQUIRED_MIGRATIONS):
                    raise HTTPException(503, "Catalog schema requires migration")
                state = conn.execute("""
                    SELECT EXISTS(SELECT 1 FROM search_documents WHERE has_available) AS loaded,
                           EXISTS(SELECT 1 FROM search_vectors v JOIN search_documents d
                                  ON d.doc_key=v.doc_key AND d.text_hash=v.text_hash
                                  WHERE v.model_id=%s AND d.has_available) AS semantic
                """, (model_id,)).fetchone()
        except (DatabaseError, PoolTimeout):
            raise HTTPException(503, "Catalog unavailable") from None
        if not state["loaded"]:
            raise HTTPException(503, "Catalog is empty")
        return {"status": "ready", "semantic": state["semantic"],
                "task_profiles": bool(semantic and semantic.task_catalog),
                "offer_evidence": bool(request.app.state.offer_index and request.app.state.offer_index.revision)}

    def suggest(query, filters, request, response, *, task=None):
        response.headers["Cache-Control"] = "no-store"
        intent = interpret(query)
        resolved = effective_filters(intent, filters)
        if resolved is None:
            return {"suggestions": []}
        try:
            with request.app.state.pool.connection() as conn:
                _, scoped = task_scope(conn, task, query, resolved)
                if scoped is None:
                    return {"suggestions": []}
                params = search_parameters(conn, intent, scoped)
                overview = getattr(getattr(request.app.state, "browse_catalog", None), "overview", None)
                kwargs = {"overview": overview} if overview else {}
                return {"suggestions": complete(conn, query, intent, params, **kwargs)}
        except (DatabaseError, PoolTimeout):
            raise HTTPException(503, "Suggestions temporarily unavailable") from None

    @app.get("/api/v1/suggestions")
    def suggestions(request: Request, response: Response,
                    q: Annotated[str, Query(max_length=96)] = "",
                    kind: Literal["software", "hardware"] | None = None):
        return suggest(q, {"kind": kind} if kind else {}, request, response)

    @app.post("/api/v1/suggestions")
    def scoped_suggestions(payload: SuggestInput, request: Request, response: Response):
        return suggest(payload.query, normalized_filters(payload.filters), request, response, task=payload.task)

    def run_search(payload: SearchInput, state, *, track):
        started = perf_counter()
        if payload.mode and not settings.allow_eval_modes:
            raise HTTPException(400, "Evaluation modes are disabled")
        search_id = uuid4()
        filters = normalized_filters(payload.filters)
        combined = clarified_query(payload.query, payload.answer)
        original_topic = solution_topic(payload.query, inferred=False)
        if original_topic and payload.answer:
            filters.setdefault("kind", "software")

        def lookup(conn, query, scope):
            return search(conn, query, scope, payload.limit, payload.mode or "adaptive", state.semantic,
                          settings, trace=payload.mode is not None, offer_index=getattr(state, "offer_index", None))

        purpose, purpose_candidates, purpose_vector = None, (), None
        purpose_resolved = False
        graph_turn = None
        index = getattr(state, "offer_index", None)
        selection = getattr(index, "inventory_selection", None)
        properties = getattr(selection, "properties", None)
        models = getattr(index, "models", None)
        subject = payload.answer if payload.answer and is_unspecified_product_request(interpret(payload.query)) else (
            payload.query if not payload.answer else "")
        known = models.find(subject) if models and subject else None
        if (properties and subject and filters.get("kind") != "software" and not interpret(subject).explicit_code
                and (not known or known.kind == "hardware") and (known or not requires_exact_part_number(subject))):
            matched = properties.match(subject)
            if not matched or not matched.named_fields:
                matched = properties.narrative(subject, (known.variants or known.code) if known else None) or matched
                if matched and matched.ids and matched.remaining_query:
                    matched = replace(matched, ids=index.confirm(matched.ids, matched.remaining_query))
            if (not matched and planner and not payload.task and payload.assist is not False
                    and not payload.clarification_selected
                    and not NotebookWorkload.match(interpret(subject).lexical)):
                matched = planner.match(properties, subject)
            if matched:
                scope = effective_filters(interpret(subject), filters)
                if scope is not None:
                    graph_turn = SearchTurn(subject, {**scope, "kind": "hardware"}, topic=matched)
        try:
            with state.pool.connection() as conn:
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                requested, scoped = task_scope(conn, payload.task, payload.query, filters)
                if scoped is None:
                    dialog = question_turn(filters, "Подбор недоступен с текущими фильтрами.", [], True)
                else:
                    filters = scoped
                    combined = clarified_query(requested, payload.answer)
                    if graph_turn and payload.task:
                        scope = effective_filters(interpret(subject), filters)
                        graph_turn = (graph_turn._replace(scope={**scope, "kind": "hardware"})
                                      if scope is not None and filters["kind"] == "hardware" else None)
                    dialog = graph_turn or product_dialog(conn, requested, payload.answer, filters, state)
                turn = dialog or SearchTurn(combined, filters)
                prompt = turn.prompt
                result = (browse_result(conn, turn, payload.limit, settings, state, host_filters=filters) if turn.topic
                          else prompt or lookup(conn, turn.query, turn.scope))
                if (isinstance(turn.topic, Overview) and not result["primary"]
                        and (corrected := turn.topic.correction(turn.query))):
                    recovered = lookup(conn, corrected, turn.scope)
                    if recovered["primary"]:
                        result = recovered
                        result["correction"] = {"query": corrected, "label": corrected}
                if prompt and not payload.answer and prompt["reason"] == "ambiguous_query":
                    label = re.sub(r"^(?:купить|ищу|ищем|нужен|нужна|нужны|покажите)\s+", "", text_key(requested)).strip(" !?.")
                    overview = getattr(getattr(state, "browse_catalog", None), "overview", None)
                    if overview and overview.match(label):
                        direct = catalog_turn(conn, label, None, filters, interpret(label), state)
                        if direct and direct.topic:
                            cards = browse_result(conn, direct, payload.limit, settings, state)
                            if cards["primary"]:
                                result = cards
                if (dialog and not prompt and not result.get("selection_note") and not result["top_four"] and result["status"] in {"clarify", "no_match"}
                        and result["reason"] not in {"conflicting_constraints", "filters_excluded_all"}):
                    options = [{"label": "Изменить запрос", "action": "edit"}]
                    if filters:
                        options.append({"label": "Проверить условия витрины", "action": "filters"})
                    result.update(status="no_match", reason="no_eligible_offers", suggestions=[], guidance={
                        "question": "Не нашли предложений выбранного типа с указанными условиями.", "options": options,
                    })
                if (not turn.topic and not payload.answer and not payload.clarification_selected
                        and payload.mode in {None, "adaptive"}
                        and getattr(state, "offer_index", None) is not None
                        and result["route"] not in {"exact", "navigation"} and not result.get("correction")
                        and result.get("reason") not in {"conflicting_constraints", "filters_excluded_all"}
                        and (purpose := PurposeRequest.read(combined, filters))):
                    phase = perf_counter()
                    allowed = category_scope(conn, filters.get("category_id"))
                    allowed = None if allowed is None else set(allowed)
                    index = state.offer_index
                    available_only = filters.get("available", True)
                    inventory = result["inventory"]
                    profile = purpose.direct(index, allowed)
                    if profile is None:
                        candidates, purpose_vector = purpose.rank(state.semantic, allowed)
                        purpose_candidates = [item for item in candidates if index.supports(
                            item.profile.topic, purpose.demand, available_only, inventory)]
                        if picked := select_purpose(purpose_candidates):
                            profile = picked.profile
                    if profile:
                        if has_purpose_inventory(result, profile, index):
                            purpose_resolved = True
                        elif recovered := recover_purpose(conn, purpose, profile, purpose_vector, filters,
                                                          state, payload.limit, settings.query_budget_ms):
                            result = recovered
                            purpose_resolved = True
                    result["timings_ms"]["purpose"] = round((perf_counter() - phase) * 1000, 2)
                    if payload.mode:
                        result["intent_recovery"] = {"resolved": purpose_resolved,
                            "scope": profile.category_id if profile else None,
                            "candidates": [item.trace() for item in purpose_candidates[:5]]}
                if (dialog is None and payload.answer and not original_topic and result["status"] in {"no_match", "clarify"}
                        and result["reason"] != "conflicting_constraints" and standalone_answer(requested, payload.answer)
                        and not supplier_candidates(requested) and not stated_vendor(conn, text_key(requested))
                        and not any(word in {"не", "ни", "исключить"} for word in text_key(requested).split())):
                    from_answer = lookup(conn, payload.answer, filters)
                    if from_answer["status"] == "ok":
                        result = from_answer
        except (DatabaseError, PoolTimeout) as error:
            log.warning("Search unavailable db_error=%s", type(error).__name__)
            raise HTTPException(503, "Search temporarily unavailable") from None
        answered = payload.clarification_selected or bool((payload.answer or "").strip())
        can_refine_dialog = prompt and not (prompt.get("guidance") or {}).get("options")
        available = (assistant is not None and (dialog is None or can_refine_dialog)
                     and can_assist(combined, result, answered=answered))
        external_available = bool(external_assistant and (dialog is None or can_refine_dialog)
                                  and external_assistance_allowed(combined, result, requested=True, mode=payload.mode,
                                                                  automatic=False, answered=answered))
        assist = {"available": available or external_available, "status": "not_requested"}
        automatic = auto_assistance_allowed(enabled=settings.assistant_auto, requested=payload.assist,
                                            mode=payload.mode, available=available, result=result)

        def run_plan(service, *, external=False):
            nonlocal result
            plan, status = service.plan(combined)
            assist["status"] = status
            if not plan:
                return
            if plan.action == "outside":
                assist["status"] = "no_match" if not result["primary"] else "unchanged"
                return
            if plan.action == "clarify":
                if external and not all(text_key(quote) and text_key(quote) in text_key(combined)
                                        for quote in plan.evidence):
                    assist["status"] = "unchanged"
                    return
                assist["status"] = "unchanged" if result["primary"] else "clarify"
                if not result["primary"]:
                    result["status"] = "clarify"
                    # Use a catalog question if one has already been selected
                    # locally. Hosted text may only narrow otherwise empty guidance.
                    current = result.get("guidance") if external else None
                    if not current:
                        question = ("Какой результат нужен и какие условия обязательны?" if external else plan.question)
                        result["guidance"] = {"question": question, "options": [{"label": "Уточнить запрос", "action": "edit"}]}
                return
            assist["status"] = "unchanged" if result["primary"] else "no_match"
            if not preserves_requirements(combined, plan):
                return
            try:
                with state.pool.connection() as conn:
                    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                    planned = product_dialog(conn, plan.query, None, filters, state)
                    if planned and planned.topic:
                        candidate = browse_result(conn, planned, payload.limit, settings, state, host_filters=filters)
                    elif planned:
                        candidate = planned.prompt or lookup(conn, planned.query, planned.scope)
                    else:
                        candidate = lookup(conn, plan.query, filters)
            except (DatabaseError, PoolTimeout):
                assist["status"] = "unavailable"
                return
            if (candidate["status"] == "ok" and candidate["primary"] and candidate["route"] != "semantic"
                    and (candidate["minimum_distinct_met"] or not result["primary"])):
                result = {**candidate, "query": payload.query}
                assist.update(status="refined", query=plan.query)

        model_candidates = model_purposes(purpose_candidates) if purpose and not purpose_resolved else []
        model_requested = payload.assist is True or (
            settings.assistant_auto and payload.assist is None and payload.mode is None)
        classified = bool(assistant and model_candidates and model_requested)
        if classified:
            phase = perf_counter()
            picked, status = assistant.purpose(purpose, model_candidates)
            assist.update(status=status, available=True, automatic=payload.assist is None)
            if picked:
                try:
                    with state.pool.connection() as conn:
                        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                        recovered = recover_purpose(conn, purpose, picked.profile, purpose_vector, filters,
                                                    state, payload.limit, settings.query_budget_ms)
                    if recovered:
                        result = recovered
                        assist["status"] = "refined"
                    else:
                        assist["status"] = "unchanged"
                except (DatabaseError, PoolTimeout):
                    assist["status"] = "unavailable"
            result["timings_ms"]["assist"] = round((perf_counter() - phase) * 1000, 2)
        if not classified and (payload.assist is True or (automatic and not purpose)):
            if automatic:
                assist["automatic"] = True
            phase = perf_counter()
            if available:
                run_plan(assistant)
            else:
                assist["status"] = "unavailable" if assistant is None else "unchanged"
            result["timings_ms"]["assist"] = round((perf_counter() - phase) * 1000, 2)
        if (external_available and assist["status"] not in {"refined", "clarify"}
                and external_assistance_allowed(combined, result, requested=payload.assist, mode=payload.mode,
                                                automatic=settings.assistant_auto, answered=answered)):
            phase = perf_counter()
            prior_time = result["timings_ms"].get("assist", 0)
            run_plan(external_assistant, external=True)
            assist.update(provider="external", automatic=payload.assist is None)
            result["timings_ms"]["assist"] = round(prior_time + (perf_counter() - phase) * 1000, 2)
        result["assist"] = assist
        result["query"] = payload.query
        if payload.answer and payload.answer.strip():
            result["answer"] = payload.answer.strip()
        if ((dialog is None or prompt) and result.get("guidance") and not result["primary"] and result["route"] not in {"exact", "navigation"}
                and result["reason"] not in {"conflicting_constraints", "filters_excluded_all"}):
            result["guidance"]["follow_up"] = True
        if result["status"] in {"no_match", "clarify"} and not result["top_four"] and not result["primary"]:
            phase = perf_counter()
            platform = desktop_platform(payload.query, payload.answer, filters) if dialog else None
            topic = original_topic or (solution_topic(platform.query) if platform else solution_topic(combined) if not dialog else None)
            if result["reason"] not in {"conflicting_constraints", "filters_excluded_all", "too_short"} and (
                    topic or payload.mode is None):
                try:
                    with state.pool.connection() as conn, conn.transaction():
                        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                        if topic:
                            nearby = nearby_software(conn, platform.query if platform else combined, filters, topic,
                                                     platforms=platform.platforms if platform else ())
                            if nearby:
                                result.update(alternatives=nearby, related_only=True, suggestions=[],
                                              guidance=None, status="no_match")
                        elif (dialog is None and not payload.answer and not prompt
                              and (models := nearby_models(conn, payload.query, filters, getattr(state, "browse_catalog", None)))):
                            result.update(alternatives=models, related_only=True, suggestions=[], guidance=None, status="no_match")
                        elif (picks := discover(
                            conn, dialog.scope if dialog and isinstance(dialog.topic, Overview) else filters,
                            payload.discovery_kind, payload.discovery_categories,
                        )):
                            result["discovery"] = picks
                except (DatabaseError, PoolTimeout) as error:
                    log.warning("Catalog discovery unavailable db_error=%s", type(error).__name__)
                result["timings_ms"]["discovery"] = round((perf_counter() - phase) * 1000, 2)
        finish_search_turn(result, answered)
        result["search_id"] = str(search_id)
        result["event_tracking"] = False
        if track and payload.mode is None:
            try:
                with state.pool.connection() as conn:
                    analytics.record_search(conn, search_id, {"query": combined, "filters": filters,
                                            "previous_search_id": payload.previous_search_id,
                                            "session_id": payload.session_id,
                                            "variant_scope": variant_scope(state.variant_secret, combined, filters,
                                                                           inventory=result.get("inventory"))}, result,
                                            (perf_counter() - started) * 1000)
                result["event_tracking"] = True
            except (DatabaseError, PoolTimeout) as error:
                log.error("Search receipt not recorded db_error=%s", type(error).__name__)
        return result

    def search_for_agent(query, filters, limit, answer):
        return run_search(SearchInput(query=query, filters=filters, limit=limit, answer=answer), app.state, track=False)

    app.state.search_for_agent = search_for_agent

    @app.post("/api/v1/search")
    def search_catalog(payload: SearchInput, request: Request, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return run_search(payload, request.app.state, track=True)

    @app.get("/api/v1/showcase", summary="Browse selected in-stock catalog offers")
    def showcase(request: Request, response: Response):
        try:
            with request.app.state.pool.connection() as conn:
                conn.execute("SET TRANSACTION READ ONLY")
                result = catalog_showcase(conn)
        except (DatabaseError, PoolTimeout):
            raise HTTPException(503, "Catalog showcase temporarily unavailable") from None
        response.headers["Cache-Control"] = "public, max-age=90"
        return result

    @app.post("/api/v1/recommendations", summary="Get verified add-ons for selected offers")
    def product_recommendations(payload: RecommendationsInput, request: Request, response: Response):
        try:
            with request.app.state.pool.connection() as conn, conn.transaction():
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                result = recommend_selected(conn, payload.offer_ids, normalized_filters(payload.filters), payload.limit)
        except (DatabaseError, PoolTimeout) as error:
            log.warning("Product recommendations unavailable db_error=%s", type(error).__name__)
            raise HTTPException(503, "Recommendations temporarily unavailable") from None
        response.headers["Cache-Control"] = "no-store"
        return result

    @app.get("/api/v1/offers/{offer_id}/facts", summary="Inspect the source and published facts for one SKU")
    def catalog_offer_facts(offer_id: Annotated[str, PathParam(min_length=1, max_length=256, pattern=r"^[^\x00-\x1f\x7f]+$")],
                            request: Request, response: Response):
        """Source parameters retain XML order. Units line up with the corresponding raw values.
        The source description is the display excerpt. The snapshot digest identifies the full input.
        Nominal capacity is a decimal string in GB when established. Purchase tiers describe order quantities.
        """
        try:
            with request.app.state.pool.connection() as conn, conn.transaction():
                conn.execute("SET TRANSACTION READ ONLY")
                row = conn.execute("""
                    SELECT o.offer_id, o.family_id, o.title, o.vendor, o.vendor_code, o.kind,
                           o.category_id, c.name AS category_name, o.available, o.attributes,
                           o.license_type, o.platform, o.duration, o.price, o.currency, o.purchase_terms,
                           o.quality_status, o.quality_details,
                           jsonb_build_object(
                               'url', o.url, 'source_key', o.source_key, 'local_offer_id', coalesce(o.local_offer_id,o.offer_id),
                               'snapshot_sha256', s.sha256, 'source_date', s.source_date,
                               'description', o.description, 'raw_attributes', COALESCE(o.raw_attributes, o.attributes),
                               'attribute_units', o.attribute_units
                           ) AS source
                    FROM catalog_offers o JOIN catalog_categories c USING (category_id)
                    LEFT JOIN catalog_source_imports s ON s.import_id = o.origin_import_id
                    WHERE o.offer_id = %s
                """, (offer_id,)).fetchone()
        except (DatabaseError, PoolTimeout) as error:
            log.warning("Offer facts unavailable db_error=%s", type(error).__name__)
            raise HTTPException(503, "Offer facts temporarily unavailable") from None
        if row is None:
            raise HTTPException(404, "Offer not found")
        if row["quality_status"] is None:
            raise HTTPException(503, "Offer facts awaiting catalog import")
        details = row.pop("quality_details")
        response.headers["Cache-Control"] = "no-store"
        return {**row, "storage_class": details.get("storage_class"),
                "nominal_capacity_gb": details.get("nominal_capacity_gb"),
                "capacity_status": details.get("capacity_status", "not_applicable"),
                "claims": offer_claims(row, details), "warnings": details.get("warnings", []),
                "blocked_fields": details.get("blocked_fields", [])}

    @app.post("/api/v1/families/{family_id}/offers")
    def catalog_family(family_id: Annotated[str, PathParam(pattern=r"^[a-zA-Z0-9_-]{1,64}$")],
                       payload: FamilyOfferInput, request: Request, response: Response):
        state = request.app.state
        filters = normalized_filters(payload.filters)
        combined = clarified_query(payload.query, payload.answer)
        if payload.answer and solution_topic(payload.query, inferred=False):
            filters.setdefault("kind", "software")
        refinements = normalized_filters(payload.refinements)
        empty = {"offers": [], "total": 0, "next_offset": None, "options": {}, "event_tracking": False}
        response.headers["Cache-Control"] = "no-store"
        try:
            with state.pool.connection() as conn, conn.transaction():
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                requested, filters = task_scope(conn, payload.task, payload.query, filters)
                if filters is None:
                    return empty
                combined = clarified_query(requested, payload.answer)
                query, scope, prompt, topic, anchors = product_dialog(conn, requested, payload.answer, filters, state) or SearchTurn(combined, filters)
                if prompt or isinstance(topic, (CableSelection, NotebookWorkload, PropertyMatch)):
                    return empty
                intent, procurement = prepare_intent(conn, interpret(query))
                resolved = effective_filters(intent, scope, refinements)
                if resolved is None or procurement.get("unknown_supplier"):
                    return empty
                params = search_parameters(conn, intent, resolved, inventory=payload.inventory)
                if isinstance(topic, Overview):
                    params = topic.parameters(params)
                elif topic:
                    params.update(topic_title=topic.title_pattern, kind=topic.kind, title_anchors=list(anchors))
                names = getattr(getattr(state, "offer_index", None), "family_names", None)
                family = None
                if (names and not intent.explicit_code and not structured_code(intent.exact_code)
                        and resolved.get("kind") != "hardware"):
                    family = names.match(query)
                    if family is None and (repair := names.recover(query)):
                        _, family = repair
                if family:
                    if conflicting_purchases(query, family) or f"family:{family_id}" not in family.docs:
                        return empty
                    params = named_family_parameters(conn, intent, resolved, payload.inventory, family,
                                                     fixed_license="license_type" in scope or "license_type" in refinements)
                result = family_offers(conn, family_id, params, offset=payload.offset, limit=payload.limit)
        except (DatabaseError, PoolTimeout) as error:
            log.warning("Family offers unavailable db_error=%s", type(error).__name__)
            raise HTTPException(503, "Family offers temporarily unavailable") from None
        result["event_tracking"] = False
        if payload.search_id and result["offers"]:
            try:
                with state.pool.connection() as conn:
                    positions = analytics.register_variant_placements(
                        conn, payload.search_id, family_id,
                        variant_scope(state.variant_secret, combined, filters, inventory=payload.inventory), result["offers"],
                    )
                for offer in result["offers"]:
                    if position := positions.get(offer["offer_id"]):
                        offer["event_position"] = position
                result["event_tracking"] = bool(positions)
            except (DatabaseError, PoolTimeout) as error:
                log.error("Family placements not recorded db_error=%s", type(error).__name__)
        return result

    app.add_route("/mcp", mcp_asgi, methods=["GET", "POST", "DELETE"], name="mcp")

    return app


def app_factory():
    return create_app(Settings.from_env())
