#!/usr/bin/env python3
"""Add a product batch to the running Forge catalog."""

import argparse
import json
from pathlib import Path
import sys
import tempfile
from urllib.parse import urlsplit

if __package__:
    from . import refresh_catalog_feed as runner
else:
    import refresh_catalog_feed as runner


def configuration(source, args):
    is_url = source.lower().startswith("https://")
    if not is_url and "://" in source:
        raise runner.RefreshError("use a local path or HTTPS URL")
    location = {"https": source} if is_url else {"file": str(Path(source).resolve())}
    filename = urlsplit(source).path.lower() if is_url else source.lower()
    suffix = Path(filename.removesuffix(".gz")).suffix
    fmt = args.format or {".csv": "csv", ".jsonl": "jsonl", ".ndjson": "jsonl"}.get(suffix, "xml")
    config = {"enabled": True, "source": location, "source_key": args.source_key, "mode": args.mode, "format": fmt}
    if args.rules:
        config["rules"] = str(args.rules.resolve())
    if args.min_snapshot_offers is not None:
        config["min_snapshot_offers"] = args.min_snapshot_offers
    return config


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", help="Local file or HTTPS feed URL")
    parser.add_argument("--format", choices=("xml", "csv", "jsonl"))
    parser.add_argument("--source-key", default="softline", help="Origin of the merchant identifiers")
    parser.add_argument("--mode", choices=("upsert", "snapshot"), default="upsert")
    parser.add_argument("--min-snapshot-offers", type=int)
    parser.add_argument("--rules", type=Path)
    parser.add_argument("--check", action="store_true", help="Validate transactionally and roll back")
    parser.add_argument("--state-dir", type=Path, default=Path("/var/lib/softline-catalog-refresh"))
    args = parser.parse_args(argv)
    try:
        with tempfile.TemporaryDirectory(prefix="softline-import-") as folder:
            path = Path(folder) / "batch.json"
            path.write_text(json.dumps(configuration(args.input, args)), encoding="utf-8")
            cfg = runner.config_for(path, args.check)
            runner.refresh(cfg, args.state_dir, args.check)
    except runner.RefreshError as error:
        print(str(error), file=sys.stderr)
        return 1
    except (OSError, ValueError):
        print("Unable to read the input or finish the import", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
