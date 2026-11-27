import argparse
import json
import logging
import time
from dataclasses import asdict
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from .basket import (
    DEFAULT_MIN_LIFT, DEFAULT_MIN_SUPPORT, catalog_offer_ids, evaluate_holdout, mine_pairs,
    publish_basket_report, read_baskets, validate_thresholds,
)
from .config import Settings, secret
from .database import import_catalog, migrate
from .encoder import Encoder, refresh_vectors
from .graph import review_candidates
from .graph_import import import_reviewed_edges, parse_reviewed_edges


def main():
    parser = argparse.ArgumentParser(prog="python -m searchapp.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate")
    importer = commands.add_parser("import")
    importer.add_argument("feed", type=Path)
    importer.add_argument("--mode", choices=("snapshot", "upsert"), default="snapshot",
                          help="Snapshot replaces missing offers from this source; upsert keeps them")
    importer.add_argument("--source-key", default="softline")
    embed = commands.add_parser("embed")
    embed.add_argument("--device", choices=["cpu", "cuda"], default="cpu")
    embed.add_argument("--batch-size", type=int, default=64)
    embed.add_argument("--limit", type=int)
    commands.add_parser("status")
    mcp_serve = commands.add_parser("mcp-serve", help="Run the API with /mcp mounted")
    mcp_serve.add_argument("--host", default="127.0.0.1")
    mcp_serve.add_argument("--port", type=int, default=8955)
    graph_import = commands.add_parser("graph-import", help="Import a manually verified edge JSON array")
    graph_import.add_argument("file", type=Path)
    graph_import.add_argument("--check", action="store_true", help="Validate and report changes without writing edges")
    graph_review = commands.add_parser("graph-review", help="Score a shortlist for manual review")
    graph_review.add_argument("source_offer_id")
    graph_review.add_argument("candidate_offer_ids", nargs="+")
    graph_review.add_argument("--limit", type=int, default=20)
    basket = commands.add_parser("basket-import", help="Evaluate normalized paid-order lines from a local CSV")
    basket.add_argument("file", type=Path)
    basket.add_argument("--source", required=True, help="Stable namespace for the authoritative order system")
    basket.add_argument("--min-support", type=int, default=DEFAULT_MIN_SUPPORT)
    basket.add_argument("--min-lift", type=float, default=DEFAULT_MIN_LIFT)
    basket.add_argument("--holdout", type=Path, help="Optional disjoint CSV export for offline evaluation")
    basket.add_argument("--holdout-k", type=int, default=4)
    basket.add_argument("--publish", action="store_true", help="Replace the active aggregate pair snapshot")
    args = parser.parse_args()
    if args.command == "mcp-serve":
        import uvicorn
        uvicorn.run("searchapp.api:app_factory", factory=True, host=args.host, port=args.port, no_access_log=True)
        return
    if args.command == "graph-import":
        try:
            reviewed = parse_reviewed_edges(json.loads(args.file.read_text(encoding="utf-8")))
        except (OSError, ValueError) as error:
            graph_import.error(str(error))
    if args.command == "graph-review" and args.limit < 1:
        graph_review.error("Use a positive limit")
    if args.command == "basket-import":
        try:
            validate_thresholds(args.min_support, args.min_lift)
            if args.holdout_k < 1:
                raise ValueError("Use a positive holdout k")
            basket_key = (secret("SOFTLINE_BASKET_SECRET") or "").encode()
            with args.file.open(encoding="utf-8-sig", newline="") as stream:
                training = read_baskets(stream, source=args.source, secret=basket_key)
            holdout = None
            if args.holdout:
                with args.holdout.open(encoding="utf-8-sig", newline="") as stream:
                    holdout = read_baskets(stream, source=args.source, secret=basket_key)
        except (OSError, ValueError) as error:
            basket.error(str(error))
    settings = Settings.from_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    started = time.monotonic()
    with psycopg.connect(settings.dsn, row_factory=dict_row) as conn:
        if args.command == "migrate":
            migrate(conn)
            output = {"status": "migrated"}
        elif args.command == "import":
            output = import_catalog(conn, args.feed, source_key=args.source_key, mode=args.mode)
        elif args.command == "embed":
            if not settings.model_path or args.batch_size < 1 or (args.limit is not None and args.limit < 1):
                parser.error("Configure SOFTLINE_MODEL_PATH and use positive batch sizes and limits")
            encoder = Encoder(settings.model_path, args.device, settings.model_threads)
            def report_batch(attempted, written):
                if attempted % (args.batch_size * 10) == 0:
                    logging.info("Wrote %d vectors after %d attempts", written, attempted)

            progress = refresh_vectors(conn, encoder, batch_size=args.batch_size, limit=args.limit, on_batch=report_batch)
            output = {"model_id": encoder.model_id, "device": args.device, **progress}
        elif args.command == "graph-import":
            try:
                output = import_reviewed_edges(conn, reviewed, check=args.check)
            except ValueError as error:
                graph_import.error(str(error))
        elif args.command == "graph-review":
            output = {"source_offer_id": args.source_offer_id, "review_status": "needs_review",
                      "candidates": review_candidates(conn, args.source_offer_id, args.candidate_offer_ids,
                                                      limit=args.limit)}
        elif args.command == "basket-import":
            if not args.publish:
                conn.execute("SET TRANSACTION READ ONLY")
            offer_ids = training.offer_ids | (holdout.offer_ids if holdout else set())
            known = catalog_offer_ids(conn, offer_ids)
            report = mine_pairs(training, known, min_support=args.min_support, min_lift=args.min_lift)
            output = {"status": "evaluated", **asdict(report)}
            if holdout:
                try:
                    output["holdout"] = evaluate_holdout(training, report, holdout, known, k=args.holdout_k)
                except ValueError as error:
                    basket.error(str(error))
            if args.publish:
                output["status"] = "published" if publish_basket_report(conn, report) else "unchanged"
        else:
            output = {"snapshot": conn.execute("SELECT * FROM catalog_snapshots ORDER BY imported_at DESC LIMIT 1").fetchone(),
                      "sources": conn.execute("""
                          SELECT s.source_key, i.mode, i.sha256, i.source_date,
                            (SELECT count(*) FROM catalog_offers o WHERE o.source_key=s.source_key) AS catalog_offers
                          FROM catalog_sources s LEFT JOIN catalog_source_imports i ON s.current_import_id=i.import_id
                          ORDER BY s.source_key
                      """).fetchall(),
                      "vectors": conn.execute("""
                          SELECT model_id,count(*) FILTER (WHERE d.has_available AND v.text_hash=d.text_hash) AS current,
                              count(*) AS stored FROM search_vectors v JOIN search_documents d USING (doc_key)
                          GROUP BY model_id ORDER BY model_id
                      """).fetchall()}
    output["elapsed_seconds"] = round(time.monotonic() - started, 3)
    print(json.dumps(output, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
