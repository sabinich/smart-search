"""Typer CLI for the MCP-enabled catalog service."""
from __future__ import annotations

import json
import re
from pathlib import Path

import typer

from .config import Settings
from .mcp_server import LLMS_FULL, create_mcp_server, streamable_asgi

app = typer.Typer(help="Local catalog search service with an MCP endpoint")


@app.command()
def check():
    """Print the MCP endpoint configuration without connecting to PostgreSQL."""
    settings = Settings.from_env()
    server = create_mcp_server(lambda: None)
    streamable_asgi(server)
    print(json.dumps({
        "endpoint": "/mcp",
        "transport": "streamable-http",
        "stateless": True,
        "llms_full": str(LLMS_FULL),
        "llms_full_exists": LLMS_FULL.is_file(),
        "dsn_configured": bool(settings.dsn),
    }, ensure_ascii=False))


@app.command()
def serve(host: str = "127.0.0.1", port: int = 8955):
    """Run the API with the MCP endpoint mounted."""
    import uvicorn

    uvicorn.run("searchapp.api:app_factory", factory=True, host=host, port=port, no_access_log=True)


@app.command()
def llms(expected: int = typer.Argument(50)):
    """Check the number of cards in searchapp/llms-full.txt."""
    text = LLMS_FULL.read_text(encoding="utf-8")
    count = len(re.findall(r"(?m)^## \d+\. ", text))
    print(json.dumps({"path": str(LLMS_FULL), "cards": count, "expected": expected,
                      "ok": count == expected}, ensure_ascii=False))
    raise typer.Exit(code=0 if count == expected else 1)


@app.command("llms-store")
def llms_store(out: Path = typer.Argument(..., help="Directory for llms.txt and llms-full.txt")):
    """Regenerate the Softline Store agent files from PostgreSQL."""
    from psycopg import connect
    from psycopg.rows import dict_row

    from .config import Settings
    from .llms_store import write_files

    settings = Settings.from_env()
    with connect(settings.dsn, row_factory=dict_row) as conn:
        stats = write_files(conn, out)
    print(json.dumps(stats, ensure_ascii=False))


if __name__ == "__main__":
    app()
