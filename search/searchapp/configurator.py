"""Paste-text server configuration with current catalog validation and stateless share links."""

import base64
import binascii
import logging
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from psycopg import DatabaseError
from psycopg_pool import PoolTimeout
from pydantic import Field, StringConstraints, ValidationError

from .configurator_catalog import candidates, exact_offers, graph_evidence, host_reference_matches
from .configurator_requirements import ConfiguratorInput, Requirements, Selection, extract_requirements
from .configurator_validation import SLOT_LABELS, validate_configuration, variant_rank


logger = logging.getLogger(__name__)
router = APIRouter()
_WEB = Path(__file__).with_name("web")
TEXT_LIMIT = 10_000
TOKEN_LIMIT = 4096


class ExtractInput(ConfiguratorInput):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=TEXT_LIMIT)]


class ConfigureInput(ConfiguratorInput):
    requirements: Requirements
    selection: Selection = Field(default_factory=Selection)


class ResolveInput(ConfiguratorInput):
    token: Annotated[str, StringConstraints(min_length=1, max_length=TOKEN_LIMIT)]


class SharedRequirements(Requirements):
    host_ref: None = None


class SharedConfiguration(ConfiguratorInput):
    requirements: SharedRequirements
    selection: Selection


@contextmanager
def _catalog(request):
    state = request.app.state
    try:
        with state.pool.connection() as conn, conn.transaction():
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            timeout = max(1000, 3 * state.settings.query_budget_ms)
            conn.execute("SELECT set_config('statement_timeout', %s, true)", (f"{timeout}ms",))
            yield conn
    except (DatabaseError, PoolTimeout) as error:
        logger.warning("Configurator catalog unavailable db_error=%s", type(error).__name__)
        raise HTTPException(503, "Каталог временно недоступен. Повторите проверку.") from None


def _ids(selection):
    return {identifier for _, identifier in selection if identifier}


def selected_catalog(request, selection):
    with _catalog(request) as conn:
        offers = exact_offers(conn, _ids(selection))
        return offers, graph_evidence(conn, offers)


def _candidate_catalog(request, requirements, selection):
    with _catalog(request) as conn:
        pools = candidates(conn, requirements)
        offers = {offer.offer_id: offer for pool in pools.values() for offer in pool}
        offers.update(exact_offers(conn, _ids(selection) - offers.keys()))
        return pools, offers, graph_evidence(conn, offers)


def _ranked(slot, pool, requirements, selection, offers, edges):
    def rank(offer):
        candidate = selection.model_copy(update={slot: offer.offer_id})
        result = validate_configuration(requirements, candidate, offers, edges)
        return variant_rank(result)

    return sorted(pool, key=rank)


def _os_for_variant(requirements, pool):
    return [offer for offer in pool if offer.available
            and (not requirements.os_release or offer.os[1] in (None, requirements.os_release))
            and (not requirements.os_edition or offer.os[2] in (None, requirements.os_edition))]


def _propose(requirements, pinned, pools, offers, edges):
    host_pool = pools.get("host", [])
    if requirements.host_ref and not pinned.host:
        matching = host_reference_matches(host_pool, requirements.host_ref)
        host_pool = matching if len(matching) == 1 else []
    hosts = [pinned.host] if pinned.host else [
        offer.offer_id for offer in _ranked("host", host_pool, requirements, pinned, offers, edges)[:6]
    ]
    results = []
    for host in hosts or [None]:
        host_selection = pinned.model_copy(update={"host": host})
        os_pool = _os_for_variant(requirements, pools.get("os", []))
        operating_systems = [pinned.os] if pinned.os else [
            offer.offer_id for offer in _ranked("os", os_pool, requirements, host_selection, offers, edges)[:3]
        ]
        for os in operating_systems or [None]:
            selection = host_selection.model_copy(update={"os": os})
            for slot in ("backup", "access", "support"):
                if getattr(selection, slot):
                    continue
                pool = [offer for offer in pools.get(slot, []) if offer.available]
                if pool:
                    best = _ranked(slot, pool, requirements, selection, offers, edges)[0]
                    selection = selection.model_copy(update={slot: best.offer_id})
            results.append(validate_configuration(requirements, selection, offers, edges))
    ranked = sorted(results, key=variant_rank)
    # Give the first choices different hosts when the request leaves the host open.
    distinct_hosts = {}
    for variant in ranked:
        distinct_hosts.setdefault(variant["selection"].get("host"), variant)
    if len(distinct_hosts) <= 1:
        return ranked[:3]
    best_rank = ranked[0]["status"]
    same_status = [row for row in distinct_hosts.values() if row["status"] == best_rank]
    return (same_status + [row for row in ranked if row not in same_status])[:3]


def _alternatives(requirements, selection, pools, offers, edges):
    result = {}
    for slot in SLOT_LABELS:
        options = _ranked(slot, pools.get(slot, []), requirements, selection, offers, edges)[:10]
        if options:
            result[slot] = [offer.public() for offer in options]
    return result


def _encode(shared):
    saved = shared.model_dump_json(exclude_none=True, exclude_defaults=True).encode("utf-8")
    return "v1." + base64.urlsafe_b64encode(saved).rstrip(b"=").decode("ascii")


def _decode(token):
    version, _, value = token.partition(".")
    if version != "v1" or not value or not value.isascii() or not all(
        char.isalnum() or char in "-_" for char in value
    ):
        raise HTTPException(400, "Ссылка повреждена или имеет неподдерживаемую версию.")
    try:
        raw = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
        shared = SharedConfiguration.model_validate_json(raw, strict=True)
        if not _ids(shared.selection) or _encode(shared) != token:
            raise ValueError("invalid saved configuration")
    except (binascii.Error, ValueError, ValidationError):
        raise HTTPException(400, "Ссылка повреждена или имеет неподдерживаемую версию.") from None
    return shared


def _private(response: Response):
    response.headers["Cache-Control"] = "no-store"


_PRIVATE = [Depends(_private)]


@router.get("/configure", include_in_schema=False)
def configure_page():
    return FileResponse(_WEB / "configurator.html", headers={
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
    })


@router.post("/api/configurator/extract", dependencies=_PRIVATE)
def extract(payload: ExtractInput):
    return extract_requirements(payload.text)


@router.post("/api/configurator/variants", dependencies=_PRIVATE)
def variants(payload: ConfigureInput, request: Request):
    req, selection = payload.requirements, payload.selection
    pools, offers, edges = _candidate_catalog(request, req, selection)
    found = _propose(req, selection, pools, offers, edges)
    primary = Selection(**found[0]["selection"])
    return {"variants": found, "options": _alternatives(req, primary, pools, offers, edges)}


@router.post("/api/configurator/validate", dependencies=_PRIVATE)
def validate(payload: ConfigureInput, request: Request):
    offers, edges = selected_catalog(request, payload.selection)
    return {"variant": validate_configuration(payload.requirements, payload.selection, offers, edges)}


@router.post("/api/configurator/share", dependencies=_PRIVATE)
def share(payload: ConfigureInput, request: Request):
    offers, _ = selected_catalog(request, payload.selection)
    if not offers or any(identifier not in offers or offers[identifier].role != slot
                         for slot, identifier in payload.selection if identifier):
        raise HTTPException(422, "Для ссылки выберите позиции из текущего каталога.")
    req = payload.requirements
    safe_requirements = SharedRequirements(**req.model_dump(exclude={"host_ref"}))
    if req.host_ref and not host_reference_matches(offers.values(), req.host_ref):
        safe_requirements.review_required = True
    token = _encode(SharedConfiguration(requirements=safe_requirements, selection=payload.selection))
    return {"token": token, "path": f"/configure#share={token}"}


@router.post("/api/configurator/resolve", dependencies=_PRIVATE)
def resolve(payload: ResolveInput, request: Request):
    shared = _decode(payload.token)
    req, selection = shared.requirements, shared.selection
    pools, offers, edges = _candidate_catalog(request, req, selection)
    return {"requirements": req, "variant": validate_configuration(req, selection, offers, edges),
            "options": _alternatives(req, selection, pools, offers, edges)}
