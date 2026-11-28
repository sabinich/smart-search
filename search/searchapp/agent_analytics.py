"""P0 analytics MCP tools: zero_result_queries and query_analytics.

This module is self-contained: it defines Pydantic models and pure
implementation functions that accept an already-open sync psycopg
connection (row_factory=psycopg.rows.dict_row). No network or DB access
happens at import time.

Integrate with the parent MCP server by wiring:

    @mcp.tool()
    def zero_result_queries(days: int = 30, limit: int = 50) -> list[ZeroResultQuery]:
        ...

    @mcp.tool()
    def query_analytics(query: str, days: int = 30) -> QueryAnalytics:
        ...
"""

from __future__ import annotations

import json
from typing import Any, Sequence

from pydantic import BaseModel, ConfigDict, Field


# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------


class ZeroResultQuery(BaseModel):
    """A query that produced no matches, aggregated over a time window."""

    model_config = ConfigDict(frozen=True)

    query: str = Field(description="Raw query text as submitted by the user.")
    count: int = Field(description="Number of no-match occurrences in the window.")
    last_seen: str | None = Field(
        default=None,
        description="ISO-8601 timestamp of the most recent occurrence.",
    )


class QueryAnalytics(BaseModel):
    """Aggregated analytics for a single query text over a time window."""

    model_config = ConfigDict(frozen=True)

    total_searches: int = Field(description="Total search events for the query.")
    zero_match: int = Field(description="Searches with status='no_match'.")
    clarify: int = Field(description="Searches with status='clarify'.")
    avg_elapsed_ms: float | None = Field(
        default=None,
        description="Average elapsed_ms over matching searches (None if no data).",
    )
    top_offers: list[str] = Field(
        default_factory=list,
        description="Up to 10 most-served offer_ids for the query.",
    )
    sessions: int = Field(description="Count of distinct session_id values.")


# ---------------------------------------------------------------------------
# SQL
# ---------------------------------------------------------------------------

_ZERO_RESULT_SQL = """
SELECT
    query_text,
    count(*) AS n,
    max(submitted_at) AS last_seen
FROM public.analytics_searches
WHERE status = 'no_match'
  AND submitted_at > now() - make_interval(days => %(days)s)
  AND query_text IS NOT NULL
GROUP BY query_text
ORDER BY n DESC
LIMIT %(limit)s
"""


_QUERY_ANALYTICS_SQL = """
WITH matched AS (
    SELECT
        s.search_id,
        s.status,
        s.elapsed_ms,
        s.session_id,
        s.query_text
    FROM public.analytics_searches AS s
    WHERE s.query_text = %(query)s
      AND s.submitted_at > now() - make_interval(days => %(days)s)
),
totals AS (
    SELECT
        count(*) AS total_searches,
        count(*) FILTER (WHERE status = 'no_match') AS zero_match,
        count(*) FILTER (WHERE status = 'clarify') AS clarify,
        avg(elapsed_ms) AS avg_elapsed_ms,
        count(DISTINCT session_id) AS sessions
    FROM matched
)
SELECT
    t.total_searches,
    t.zero_match,
    t.clarify,
    t.avg_elapsed_ms,
    t.sessions
FROM totals AS t
"""

_TOP_OFFERS_SQL = """
SELECT offer_id
FROM (
    SELECT
        sr.offer_id,
        count(*) AS n
    FROM public.analytics_served_results AS sr
    JOIN public.analytics_searches AS s ON s.search_id = sr.search_id
    WHERE s.query_text = %(query)s
      AND s.submitted_at > now() - make_interval(days => %(days)s)
      AND sr.offer_id IS NOT NULL
    GROUP BY sr.offer_id
    ORDER BY n DESC, sr.offer_id ASC
    LIMIT 10
) AS top
"""


# ---------------------------------------------------------------------------
# Implementation
# ---------------------------------------------------------------------------


def zero_result_queries_impl(
    conn: Any,
    days: int = 30,
    limit: int = 50,
) -> list[ZeroResultQuery]:
    """Return the top zero-result queries over the last `days` days.

    Parameters
    ----------
    conn:
        An open sync psycopg connection with ``row_factory=dict_row``.
    days:
        Lookback window in days (positive integer).
    limit:
        Maximum number of rows to return.

    Returns
    -------
    list[ZeroResultQuery]
        Aggregated no-match queries, most frequent first.
    """
    if days <= 0:
        raise ValueError("days must be a positive integer")
    if limit <= 0:
        raise ValueError("limit must be a positive integer")

    with conn.cursor() as cur:
        cur.execute(_ZERO_RESULT_SQL, {"days": days, "limit": limit})
        rows: Sequence[dict[str, Any]] = cur.fetchall()

    results: list[ZeroResultQuery] = []
    for row in rows:
        last_seen_raw = row.get("last_seen")
        last_seen_iso: str | None
        if last_seen_raw is None:
            last_seen_iso = None
        elif isinstance(last_seen_raw, str):
            last_seen_iso = last_seen_raw
        else:
            # datetime.date / datetime.datetime -> ISO-8601
            last_seen_iso = last_seen_raw.isoformat()
        results.append(
            ZeroResultQuery(
                query=str(row["query_text"]),
                count=int(row["n"]),
                last_seen=last_seen_iso,
            )
        )
    return results


def query_analytics_impl(
    conn: Any,
    query: str,
    days: int = 30,
) -> QueryAnalytics:
    """Return aggregated analytics for a single query text.

    Parameters
    ----------
    conn:
        An open sync psycopg connection with ``row_factory=dict_row``.
    query:
        Exact query text to look up (case-sensitive match).
    days:
        Lookback window in days (positive integer).

    Returns
    -------
    QueryAnalytics
        Aggregated counts, average latency, top offers and session count.
        If the query has no searches in the window, counts are 0 and
        ``avg_elapsed_ms`` is None.
    """
    if days <= 0:
        raise ValueError("days must be a positive integer")
    if not query or not query.strip():
        raise ValueError("query must be a non-empty string")

    params = {"query": query, "days": days}

    with conn.cursor() as cur:
        cur.execute(_QUERY_ANALYTICS_SQL, params)
        totals_row: dict[str, Any] | None = cur.fetchone()

        cur.execute(_TOP_OFFERS_SQL, params)
        offer_rows: Sequence[dict[str, Any]] = cur.fetchall()

    if totals_row is None:
        totals_row = {
            "total_searches": 0,
            "zero_match": 0,
            "clarify": 0,
            "avg_elapsed_ms": None,
            "sessions": 0,
        }

    avg_raw = totals_row.get("avg_elapsed_ms")
    avg_elapsed: float | None
    if avg_raw is None:
        avg_elapsed = None
    else:
        avg_elapsed = float(avg_raw)

    top_offers = [str(r["offer_id"]) for r in offer_rows]

    return QueryAnalytics(
        total_searches=int(totals_row["total_searches"] or 0),
        zero_match=int(totals_row["zero_match"] or 0),
        clarify=int(totals_row["clarify"] or 0),
        avg_elapsed_ms=avg_elapsed,
        top_offers=top_offers,
        sessions=int(totals_row["sessions"] or 0),
    )


# ---------------------------------------------------------------------------
# Smoke test (in-memory fake connection)
# ---------------------------------------------------------------------------


if __name__ == "__main__":
    import datetime

    _FAKE_ZERO_ROWS = [
        {
            "query_text": "iphone 15 pro max",
            "n": 42,
            "last_seen": datetime.datetime(2026, 11, 27, 14, 3, 11),
        },
        {
            "query_text": "wireless earbuds noise cancelling",
            "n": 17,
            "last_seen": "2026-11-25T09:12:00+00:00",
        },
        {
            "query_text": "usb c hub 4k",
            "n": 5,
            "last_seen": None,
        },
    ]

    _FAKE_TOTALS_ROW = {
        "total_searches": 120,
        "zero_match": 17,
        "clarify": 8,
        "avg_elapsed_ms": 245.6,
        "sessions": 63,
    }

    _FAKE_OFFER_ROWS = [
        {"offer_id": "offer-001"},
        {"offer_id": "offer-002"},
        {"offer_id": "offer-003"},
    ]

    class _FakeCursor:
        """Mimics a psycopg cursor with dict_row rows for the smoke test."""

        def __init__(self, script: list[tuple[str, list[dict[str, Any]]]]):
            self._script = list(script)
            self._rows: list[dict[str, Any]] = []

        def execute(self, sql: str, params: dict[str, Any] | None = None) -> None:
            if not self._script:
                raise AssertionError("FakeCursor: no more scripted results")
            sql_norm = " ".join(sql.split()).lower()
            if "group by query_text" in sql_norm and "limit" in sql_norm:
                self._rows = self._script.pop(0)[1]
            elif "offer_id" in sql_norm and "limit 10" in sql_norm:
                self._rows = self._script.pop(0)[1]
            else:
                # totals CTE query
                rows = self._script.pop(0)[1]
                self._rows = rows
                self._fetchone_row = rows[0] if rows else None

        def fetchall(self) -> list[dict[str, Any]]:
            return list(self._rows)

        def fetchone(self) -> dict[str, Any] | None:
            return self._rows[0] if self._rows else None

        def __enter__(self) -> "_FakeCursor":
            return self

        def __exit__(self, *exc: object) -> None:
            return None

    class _FakeConn:
        def __init__(self, script: list[tuple[str, list[dict[str, Any]]]]):
            self._script = script

        def cursor(self) -> _FakeCursor:
            return _FakeCursor(self._script)

    # --- zero_result_queries smoke test ------------------------------------
    conn_a = _FakeConn([("", _FAKE_ZERO_ROWS)])
    zero_results = zero_result_queries_impl(conn_a, days=30, limit=50)

    # --- query_analytics smoke test -----------------------------------------
    # script order: totals query first, then top offers query
    conn_b = _FakeConn([("", [_FAKE_TOTALS_ROW]), ("", _FAKE_OFFER_ROWS)])
    analytics = query_analytics_impl(conn_b, query="iphone 15 pro max", days=30)

    print(
        json.dumps(
            {
                "zero_result_queries": [r.model_dump() for r in zero_results],
                "query_analytics": analytics.model_dump(),
            },
            ensure_ascii=False,
            indent=2,
        )
    )