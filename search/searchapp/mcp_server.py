"""Minimal MCP surface for the existing catalog search service.

The SDK is MCP Python SDK 2.x. The server is mounted into the same FastAPI
process as the HTTP API, so the local model, PostgreSQL pool and analytics
state are shared instead of duplicated.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Annotated, Any, Protocol

import anyio
from pydantic import BaseModel, Field

from .agent_analytics import QueryAnalytics, ZeroResultQuery, query_analytics_impl, zero_result_queries_impl
from .llms_store import STORE_LLMS_DIR, render_store_llms_full
from .normalize import interpret, text_key
from .search import effective_filters, search_parameters
from .suggestions import complete

try:
    from mcp.server import MCPServer
    from mcp.server.transport_security import TransportSecuritySettings
except ImportError as exc:  # pragma: no cover - depends on the installed SDK
    raise ImportError("MCP Python SDK 2.x is required: pip install 'mcp==2.3.0'") from exc

log = logging.getLogger(__name__)
LLMS_FULL = Path(__file__).resolve().parent / "llms-full.txt"
_QUERY = Annotated[str, Field(min_length=1, max_length=240)]
_LIMIT = Annotated[int, Field(ge=4, le=40)]


class RuntimeState(Protocol):
    pool: Any
    semantic: Any
    settings: Any
    offer_index: Any

    def search_for_agent(self, query, filters, limit, answer): ...


class OfferCard(BaseModel):
    offer_id: str
    title: str
    vendor: str | None = None
    category: str | None = None
    price: str | None = None
    currency: str | None = None
    available: bool | None = None
    license_type: str | None = None
    url: str | None = None
    score: float | None = None
    reason: str | None = None
    evidence_url: str | None = None


class RecommendedOffer(OfferCard):
    source_offer_id: str
    relation: str | None = None
    programmatically_verified: bool = False


class Guidance(BaseModel):
    question: str | None = None
    options: list[str] = Field(default_factory=list)
    follow_up: bool = False


class SearchAnswer(BaseModel):
    query: str
    status: str
    reason: str | None = None
    route: str | None = None
    dialog_complete: bool = False
    related_only: bool = False
    correction: dict[str, str] | None = None
    selection_note: str | None = None
    cards: list[OfferCard] = Field(default_factory=list)
    alternatives: list[OfferCard] = Field(default_factory=list)
    complements: list[RecommendedOffer] = Field(default_factory=list)
    bought_together: list[RecommendedOffer] = Field(default_factory=list)
    guidance: Guidance | None = None
    search_id: str | None = None


class OfferDetail(BaseModel):
    found: bool
    offer_id: str
    title: str | None = None
    vendor: str | None = None
    vendor_code: str | None = None
    category: str | None = None
    kind: str | None = None
    price: str | None = None
    currency: str | None = None
    available: bool | None = None
    license_type: str | None = None
    duration: str | None = None
    platform: str | None = None
    url: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)


class Suggestion(BaseModel):
    title: str
    query: str
    kind: str | None = None


def _filters(vendor, category_id, license_type, kind, available):
    filters: dict[str, Any] = {}
    for name, value in (("vendor", vendor), ("category_id", category_id),
                        ("license_type", license_type), ("kind", kind)):
        if value:
            filters[name] = text_key(value)
    if available is not None:
        filters["available"] = available
    return filters


def _card(row: dict[str, Any]) -> OfferCard:
    price = row.get("price")
    return OfferCard(
        offer_id=str(row["offer_id"]),
        title=str(row.get("title") or ""),
        vendor=row.get("vendor"),
        category=row.get("category"),
        price=None if price is None else str(price),
        currency=row.get("currency"),
        available=row.get("availability") if row.get("availability") is not None else row.get("available"),
        license_type=row.get("license_type"),
        url=row.get("url"),
        score=row.get("score"), reason=row.get("reason"), evidence_url=row.get("evidence_url"),
    )


def _recommendations(rows):
    return [
        RecommendedOffer(**_card(row).model_dump(), source_offer_id=str(row["source_offer_id"]),
                         relation=row.get("relation"), programmatically_verified=bool(row.get("programmatically_verified")))
        for row in rows or [] if row.get("source_offer_id")
    ]


def _guidance(value: dict[str, Any] | None) -> Guidance | None:
    if not value:
        return None
    options = [str(option.get("label") or option.get("query") or "")
               for option in value.get("options") or [] if isinstance(option, dict)]
    return Guidance(question=value.get("question"), options=[item for item in options if item],
                    follow_up=bool(value.get("follow_up")))


async def search_catalog_impl(
    state: RuntimeState,
    query: str,
    *,
    limit: int = 8,
    vendor: str | None = None,
    category_id: str | None = None,
    license_type: str | None = None,
    kind: str | None = None,
    available: bool | None = None,
    answer: str | None = None,
) -> SearchAnswer:
    filters = _filters(vendor, category_id, license_type, kind, available)

    result = await anyio.to_thread.run_sync(state.search_for_agent, query, filters, limit, answer)
    return SearchAnswer(
        query=str(result.get("query") or query),
        correction=result.get("correction"),
        selection_note=result.get("selection_note"),
        status=str(result.get("status") or "no_match"),
        reason=result.get("reason"),
        route=result.get("route"),
        cards=[_card(dict(row)) for row in result.get("primary") or []],
        alternatives=[_card(dict(row)) for row in result.get("alternatives") or []],
        complements=_recommendations(result.get("complements")),
        bought_together=_recommendations(result.get("bought_together")),
        guidance=_guidance(result.get("guidance")),
        related_only=bool(result.get("related_only")), dialog_complete=bool(result.get("dialog_complete")),
        search_id=result.get("search_id"),
    )


_OFFER_SQL = """
SELECT o.offer_id,o.title,o.vendor,o.vendor_code,o.kind,o.price,o.currency,
       o.available,o.license_type,o.duration,o.platform,o.url,o.attributes,
       c.name AS category
FROM catalog_offers o JOIN catalog_categories c USING (category_id)
WHERE o.offer_id = %s
"""


async def get_offer_impl(state: RuntimeState, offer_id: str) -> OfferDetail:
    def run():
        with state.pool.connection() as conn:
            conn.execute("SET TRANSACTION READ ONLY")
            return conn.execute(_OFFER_SQL, (offer_id,)).fetchone()

    row = await anyio.to_thread.run_sync(run)
    if row is None:
        return OfferDetail(found=False, offer_id=offer_id)
    price = row.get("price")
    return OfferDetail(
        found=True,
        offer_id=str(row["offer_id"]),
        title=row.get("title"),
        vendor=row.get("vendor"),
        vendor_code=row.get("vendor_code"),
        category=row.get("category"),
        kind=row.get("kind"),
        price=None if price is None else str(price),
        currency=row.get("currency"),
        available=row.get("available"),
        license_type=row.get("license_type"),
        duration=row.get("duration"),
        platform=row.get("platform"),
        url=row.get("url"),
        attributes=dict(row.get("attributes") or {}),
    )


async def offer_resource_impl(state: RuntimeState, offer_id: str) -> dict[str, Any]:
    detail = await get_offer_impl(state, offer_id)
    return detail.model_dump()


async def suggest_catalog_impl(state: RuntimeState, query: str, *, limit: int = 8) -> list[Suggestion]:
    def run():
        with state.pool.connection() as conn:
            intent = interpret(query)
            resolved = effective_filters(intent, {})
            if resolved is None:
                return []
            params = search_parameters(conn, intent, resolved)
            return complete(conn, query, intent, params)[:limit]

    rows = await anyio.to_thread.run_sync(run)
    return [Suggestion(title=str(row.get("title") or row.get("query") or ""),
                       query=str(row.get("query") or row.get("title") or ""),
                       kind=row.get("kind")) for row in rows]


async def llms_full_impl(state=None, limit: int = 50) -> str:
    daily = STORE_LLMS_DIR / "llms-full.txt"
    if daily.is_file():
        return daily.read_text(encoding="utf-8")
    if state is None:
        try:
            return LLMS_FULL.read_text(encoding="utf-8")
        except OSError:
            return "# llms-full.txt is not generated yet\n"

    def run():
        with state.pool.connection() as conn:
            conn.execute("SET TRANSACTION READ ONLY")
            return render_store_llms_full(conn)

    return await anyio.to_thread.run_sync(run)


def create_mcp_server(get_state):
    """Build an MCP server whose tools read state from the hosting FastAPI app."""
    server = MCPServer(
        name="softline-catalog",
        instructions="Search the Softline catalog with the local ranked index. "
                     "Use search_catalog first; use suggest_catalog for short drafts "
                     "and get_offer for one SKU by identifier. "
                     "Use zero_result_queries and query_analytics for demand data.",
    )

    @server.tool(name="search_catalog", description="Ranked catalog search with vendor, category, license and availability filters.")
    async def search_catalog(
        query: _QUERY,
        limit: _LIMIT = 8,
        vendor: Annotated[str | None, Field(max_length=96)] = None,
        category_id: Annotated[str | None, Field(max_length=64)] = None,
        license_type: Annotated[str | None, Field(max_length=96)] = None,
        kind: Annotated[str | None, Field(pattern=r"^(software|hardware)$")] = None,
        available: bool | None = None,
        answer: Annotated[str | None, Field(max_length=160)] = None,
    ) -> SearchAnswer:
        return await search_catalog_impl(get_state(), query, limit=limit, vendor=vendor,
                                         category_id=category_id, license_type=license_type,
                                         kind=kind, available=available, answer=answer)

    @server.tool(name="get_offer", description="Return published facts for one catalog offer by its identifier.")
    async def get_offer(offer_id: Annotated[str, Field(min_length=1, max_length=256)]) -> OfferDetail:
        return await get_offer_impl(get_state(), offer_id)

    @server.tool(name="suggest_catalog", description="Catalog autocomplete for a short query draft.")
    async def suggest_catalog(
        query: Annotated[str, Field(min_length=1, max_length=96)],
        limit: Annotated[int, Field(ge=1, le=6)] = 6,
    ) -> list[Suggestion]:
        return await suggest_catalog_impl(get_state(), query, limit=limit)

    @server.tool(name="zero_result_queries", description="Top queries with no matching offers over a time window.")
    async def zero_result_queries(
        days: Annotated[int, Field(ge=1, le=365)] = 30,
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
    ) -> list[ZeroResultQuery]:
        def run():
            with get_state().pool.connection() as conn:
                conn.execute("SET TRANSACTION READ ONLY")
                return zero_result_queries_impl(conn, days, limit)

        return await anyio.to_thread.run_sync(run)

    @server.tool(name="query_analytics", description="Search demand and CTR data for one exact query text.")
    async def query_analytics(
        query: Annotated[str, Field(min_length=1, max_length=240)],
        days: Annotated[int, Field(ge=1, le=365)] = 30,
    ) -> QueryAnalytics:
        def run():
            with get_state().pool.connection() as conn:
                conn.execute("SET TRANSACTION READ ONLY")
                return query_analytics_impl(conn, query, days)

        return await anyio.to_thread.run_sync(run)

    @server.resource("catalog://offer/{offer_id}", name="offer", title="Catalog offer",
                     description="Published facts for one offer by offer_id.",
                     mime_type="application/json")
    async def offer(offer_id: str) -> dict[str, Any]:
        return await offer_resource_impl(get_state(), offer_id)

    @server.resource("catalog://llms-full", name="llms-full", title="Markdown product cards",
                     description="Machine-readable catalog cards for agents.",
                     mime_type="text/markdown")
    async def llms_full() -> str:
        return await llms_full_impl(get_state())

    return server


def streamable_asgi(server, host=None):
    """Expose the endpoint at /mcp without session stickiness.

    The host forwards the exact /mcp path to the SDK router.
    """
    host = host or os.getenv("SOFTLINE_MCP_HOST", "127.0.0.1")
    hosts = [host, f"{host}:*", "localhost", "localhost:*", "127.0.0.1", "127.0.0.1:*"]
    origins = [f"{scheme}://{value}" for scheme in ("http", "https")
               for value in (host, "localhost", "127.0.0.1")]
    security = TransportSecuritySettings(enable_dns_rebinding_protection=True,
                                         allowed_hosts=list(dict.fromkeys(hosts)),
                                         allowed_origins=list(dict.fromkeys(origins)))
    return server.streamable_http_app(stateless_http=True, host=host, transport_security=security)
