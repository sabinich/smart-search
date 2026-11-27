#!/usr/bin/env python3
"""Fetch a complete catalog on the host, publish it through Compose and reconcile its reload."""

import argparse
from contextlib import contextmanager, nullcontext
import fcntl
import gzip
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
from xml.parsers import expat
import zlib


CHUNK = 128 * 1024
MAX_CONFIG = 64 * 1024
DEFAULT_LIMIT = 512 * 1024 * 1024
JOB_PREFIX = ".softline-refresh-job-"
CONFIG = Path("/opt/forge-infra/catalog-refresh/catalog-refresh.json")
RELEASE = Path("/opt/forge-infra/releases/softline-preview-20261127")
COMPOSE = ["docker", "--host", "unix:///var/run/docker.sock", "compose", "-f", "docker-compose.yml"]
FIELD_CHANGES = ("price", "availability", "url", "image", "description")


class RefreshError(Exception):
    """Only fixed, operator-safe messages belong in this exception."""


def read_json(path):
    with path.open("rb") as stream:
        data = stream.read(MAX_CONFIG + 1)
    if len(data) > MAX_CONFIG:
        raise RefreshError("configuration or worker receipt is too large")
    return json.loads(data)


def digest_matches(value, length=64):
    return isinstance(value, str) and re.fullmatch(f"[0-9a-f]{{{length}}}", value) is not None


def config_for(path, check):
    try:
        cfg = read_json(path)
    except FileNotFoundError:
        if not check:
            return None
        raise RefreshError("configuration missing") from None
    if not isinstance(cfg, dict) or type(cfg.get("enabled")) is not bool:
        raise RefreshError("configuration requires an explicit enabled boolean")
    if not cfg["enabled"] and not check:
        return None
    allowed = {"enabled", "source", "rules", "max_removal", "max_wire_bytes", "max_xml_bytes",
               "download_seconds", "sha256", "sha256_file", "source_key", "mode", "format", "source_date",
               "min_snapshot_offers"}
    if cfg.keys() - allowed:
        raise RefreshError("unknown configuration key")
    source_key = cfg.setdefault("source_key", "softline")
    if not isinstance(source_key, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", source_key):
        raise RefreshError("invalid source_key")
    if cfg.setdefault("mode", "upsert") not in ("snapshot", "upsert"):
        raise RefreshError("mode must be snapshot or upsert")
    if "min_snapshot_offers" in cfg:
        minimum = cfg["min_snapshot_offers"]
        if cfg["mode"] != "snapshot" or type(minimum) is not int or minimum < 1:
            raise RefreshError("min_snapshot_offers requires snapshot mode and a positive integer")
    if cfg.setdefault("format", "xml") not in ("xml", "csv", "jsonl"):
        raise RefreshError("format must be xml, csv or jsonl")
    if cfg.get("source_date") is not None and (
        cfg["format"] == "xml" or not isinstance(cfg["source_date"], str) or len(cfg["source_date"]) > 32
    ):
        raise RefreshError("source_date is only supported for CSV or JSONL")
    source = cfg.get("source")
    if not isinstance(source, dict) or len(source) != 1 or source.keys() - {"https", "file"}:
        raise RefreshError("configure exactly one HTTPS URL or local file")
    kind, value = next(iter(source.items()))
    if not isinstance(value, str) or not value:
        raise RefreshError("invalid source")
    if kind == "file" and not Path(value).is_absolute():
        raise RefreshError("local feed path must be absolute")
    if kind == "https":
        host, _, _ = https_target(value)
        if not check and host.rstrip(".") in {"drive.google.com", "drive.usercontent.google.com"}:
            raise RefreshError("Google Drive snapshots require --check")
    sidecar = cfg.get("sha256_file")
    if sidecar is not None and (kind != "file" or not isinstance(sidecar, str) or not Path(sidecar).is_absolute()):
        raise RefreshError("sha256_file requires a local feed and an absolute path")
    cfg.setdefault("rules", None)
    if cfg["rules"] is not None and (not isinstance(cfg["rules"], str) or not Path(cfg["rules"]).is_absolute()):
        raise RefreshError("rules path must be absolute")
    cfg.setdefault("max_removal", 0.15)
    removal = cfg["max_removal"]
    if type(removal) not in (int, float) or not 0 <= removal <= 1:
        raise RefreshError("max_removal must be between 0 and 1")
    for key, default, maximum in (("max_wire_bytes", DEFAULT_LIMIT, 4 * DEFAULT_LIMIT),
                                  ("max_xml_bytes", DEFAULT_LIMIT, 4 * DEFAULT_LIMIT),
                                  ("download_seconds", 300, 1800)):
        number = cfg.setdefault(key, default)
        if type(number) is not int or not 1 <= number <= maximum:
            raise RefreshError("configured download limit is outside the supported range")
    if cfg.get("sha256") is not None and not digest_matches(cfg["sha256"]):
        raise RefreshError("sha256 must be the lowercase digest of the expanded XML")
    return cfg


def https_target(url):
    try:
        if any(not 33 <= ord(char) <= 126 for char in url) or "\\" in url:
            raise ValueError
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None or "#" in url:
            raise ValueError
        host, port = parsed.hostname, parsed.port
    except ValueError:
        raise RefreshError("source must be an HTTPS URL without user info or a fragment") from None
    return host, port, (parsed.path or "/") + ("?" + parsed.query if parsed.query else "")


@contextmanager
def deadline(seconds):
    def elapsed(_signum, _frame):
        raise RefreshError("download deadline exceeded")

    previous = signal.signal(signal.SIGALRM, elapsed)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def copy_bytes(source, output, limit):
    total = 0
    while block := source.read(CHUNK):
        total += len(block)
        if total > limit:
            raise RefreshError("wire size limit exceeded")
        output.write(block)
    return total


@contextmanager
def regular_file(path):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise RefreshError("input must be a regular file")
        yield stream


def get_wire(cfg, output, connection_factory=http.client.HTTPSConnection):
    kind, value = next(iter(cfg["source"].items()))
    limit = cfg["max_wire_bytes"]
    if kind == "file":
        with regular_file(value) as source:
            before = os.fstat(source.fileno())
            if before.st_size > limit:
                raise RefreshError("wire size limit exceeded")
            count = copy_bytes(source, output, limit)
            after = os.fstat(source.fileno())
            if count != before.st_size or after.st_mtime_ns != before.st_mtime_ns or after.st_size != before.st_size:
                raise RefreshError("local feed changed during copy")
        return False

    host, port, target = https_target(value)
    http = connection_factory(host, port=port, timeout=min(20, cfg["download_seconds"]))
    try:
        http.request("GET", target, headers={"Accept-Encoding": "gzip, identity"})
        with http.getresponse() as response:
            if response.status != 200:
                raise RefreshError(f"source returned HTTP {response.status}")
            if response.headers.get("Content-Range") is not None:
                raise RefreshError("source must return a complete body")
            encoding = [value.lower() for value in response.headers.get_all("Content-Encoding", [])]
            if encoding not in ([], ["identity"], ["gzip"]):
                raise RefreshError("unsupported content encoding")
            lengths = response.headers.get_all("Content-Length", [])
            transfer = [value.lower() for value in response.headers.get_all("Transfer-Encoding", [])]
            if transfer not in ([], ["chunked"]) or (transfer and lengths):
                raise RefreshError("invalid HTTP transfer framing")
            expected = None
            if lengths:
                if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,19}", lengths[0]):
                    raise RefreshError("invalid HTTP Content-Length")
                expected = int(lengths[0])
                if expected > limit:
                    raise RefreshError("wire size limit exceeded")
            count = copy_bytes(response, output, limit)
            if expected is not None and count != expected:
                raise RefreshError("HTTP body length mismatch")
            return encoding == ["gzip"]
    finally:
        http.close()


def unpack_xml(wire, output, limit, gzip_required):
    gzipped = wire.peek(2)[:2] == b"\x1f\x8b"
    if gzip_required and not gzipped:
        raise RefreshError("gzip content encoding does not match the body")
    parser = expat.ParserCreate()
    path = []
    offers = 0

    def start(name, _attrs):
        nonlocal offers
        path.append(name)
        if len(path) > 64:
            raise RefreshError("XML nesting limit exceeded")
        if len(path) == 1 and name != "yml_catalog":
            raise RefreshError("expected a YML catalog")
        if path == ["yml_catalog", "shop", "offers", "offer"]:
            offers += 1

    def doctype(_name, _system_id, _public_id, has_internal_subset):
        if has_internal_subset:
            raise RefreshError("XML internal DTD is unsupported")

    parser.StartElementHandler = start
    parser.EndElementHandler = lambda _: path.pop()
    parser.StartDoctypeDeclHandler = doctype
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    checksum = hashlib.sha256()
    size = 0
    stream = gzip.GzipFile(fileobj=wire) if gzipped else nullcontext(wire)
    with stream as source:
        while block := source.read(CHUNK):
            size += len(block)
            if size > limit:
                raise RefreshError("expanded XML size limit exceeded")
            parser.Parse(block, False)
            checksum.update(block)
            output.write(block)
        parser.Parse(b"", True)
    if not offers:
        raise RefreshError("YML catalog contains no offers")
    return checksum.hexdigest()


def verify_wire_sha(wire, sidecar):
    with regular_file(sidecar) as source:
        data = source.read(67)
    digest = data.rstrip(b"\r\n")
    if len(data) > 66 or not re.fullmatch(rb"[0-9a-f]{64}", digest):
        raise RefreshError("checksum file must contain one lowercase SHA-256 digest")
    if hashlib.file_digest(wire, "sha256").hexdigest().encode("ascii") != digest:
        raise RefreshError("incoming file SHA-256 mismatch")
    wire.seek(0)


@contextmanager
def xml_input(cfg, work, wire, gzip_required):
    if cfg.get("format", "xml") == "xml":
        yield wire, gzip_required
        return
    if gzip_required and wire.peek(2)[:2] != b"\x1f\x8b":
        raise RefreshError("gzip content encoding does not match the body")
    try:
        if __package__:
            from . import catalog_formats
        else:
            import catalog_formats
    except ImportError:
        raise RefreshError("catalog format converter is unavailable") from None
    with tempfile.TemporaryFile(dir=work) as xml:
        try:
            catalog_formats.convert(
                wire, xml, input_format=cfg["format"], max_wire_bytes=cfg["max_wire_bytes"],
                max_input_bytes=cfg["max_xml_bytes"], max_xml_bytes=cfg["max_xml_bytes"],
                date=cfg.get("source_date"), work_dir=work,
            )
        except catalog_formats.FormatError:
            raise RefreshError("tabular catalog conversion failed") from None
        xml.seek(0)
        yield xml, False


def stage(cfg, work, connection_factory=http.client.HTTPSConnection):
    with deadline(cfg["download_seconds"]):
        with tempfile.TemporaryFile(dir=work) as wire:
            try:
                compressed = get_wire(cfg, wire, connection_factory)
            except (OSError, http.client.HTTPException, ValueError):
                raise RefreshError("source transfer failed") from None
            wire.seek(0)
            if cfg.get("sha256_file"):
                verify_wire_sha(wire, cfg["sha256_file"])
            output = tempfile.NamedTemporaryFile(dir=work, prefix="feed.", delete=False)
            partial = Path(output.name)
            try:
                with output, xml_input(cfg, work, wire, compressed) as (source, gzip_required):
                    digest = unpack_xml(source, output, cfg["max_xml_bytes"], gzip_required)
                if cfg.get("sha256") and cfg["sha256"] != digest:
                    raise RefreshError("expanded XML checksum mismatch")
                # The parent directory is private. The container reads only this bind mount.
                partial.chmod(0o444)
                partial.replace(work / "feed.xml")
            except (OSError, EOFError, expat.ExpatError, zlib.error):
                raise RefreshError("gzip or XML integrity check failed") from None
            finally:
                partial.unlink(missing_ok=True)
    return digest


def roller(release):
    try:
        rev, checksum = (release / "storefront-revision").read_text(encoding="ascii").split()
    except (OSError, ValueError):
        raise RefreshError("cannot read active storefront revision") from None
    if not digest_matches(rev, 40) or not digest_matches(checksum) or not (release / "active").is_file():
        raise RefreshError("active storefront revision is invalid")
    script = release / "updates" / rev / "roll-storefront.sh"
    if not script.is_file():
        raise RefreshError("active storefront reload script is missing")
    return ["/bin/bash", str(script), rev, checksum, "--refresh"]


def write_state(state, name, value):
    target = state / name
    if value is None:
        target.unlink(missing_ok=True)
    else:
        with tempfile.NamedTemporaryFile(dir=state, prefix=f".{name}.", delete=False) as stream:
            temp = Path(stream.name)
            try:
                stream.write(value.encode("ascii"))
                stream.flush()
                os.fsync(stream.fileno())
                temp.replace(target)
            finally:
                temp.unlink(missing_ok=True)
    fd = os.open(state, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def set_phase(state, phase):
    write_state(state, "pending", phase)


def stage_rules(path, work):
    if path is None:
        return None
    with regular_file(path) as source:
        data = source.read(MAX_CONFIG + 1)
    if len(data) > MAX_CONFIG:
        raise RefreshError("rules file is too large")
    rules = work / "rules.json"
    rules.write_bytes(data)
    rules.chmod(0o444)
    return hashlib.sha256(data).hexdigest()


def worker(work, cfg, digest, check, infra):
    def bind(name):
        return f"{work / name}:/catalog-refresh-{name}:ro"

    command = [*COMPOSE, "run", "--rm", "--no-deps", "--pull", "never", "-T",
               "--name", "softline-catalog-refresh", "--volume", bind("feed.xml")]
    args = ["/catalog-refresh-feed.xml", "--max-removal", str(cfg["max_removal"]),
            "--source-key", cfg["source_key"], "--mode", cfg["mode"]]
    if "min_snapshot_offers" in cfg:
        args.extend(["--min-snapshot-offers", str(cfg["min_snapshot_offers"])])
    if (work / "rules.json").is_file():
        command.extend(["--volume", bind("rules.json")])
        args.extend(["--rules", "/catalog-refresh-rules.json"])
    if check:
        args.append("--check")
    command.extend(["--entrypoint", "python", "softline-preview", "-m", "searchapp.refresh_catalog", *args])
    receipt = work / "receipt.json"
    with receipt.open("xb") as output:
        result = subprocess.run(command, cwd=infra, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.DEVNULL)
    if result.returncode != 0:
        raise RefreshError(f"Compose refresh worker exited with status {result.returncode}")
    try:
        data = read_json(receipt)
    except ValueError:
        raise RefreshError("invalid refresh worker receipt") from None
    if (not isinstance(data, dict) or data.get("status") != ("checked" if check else "published")
            or data.get("sha256") != digest or data.get("source_key") != cfg["source_key"]
            or data.get("mode") != cfg["mode"] or type(data.get("offers")) is not int or data["offers"] < 1
            or (not check and type(data.get("reload_required")) is not bool)):
        raise RefreshError("invalid refresh worker receipt")
    for key in ("previous", "added", "updated", "removed"):
        if not isinstance(data.get("changes"), dict) or not nonnegative_int(data["changes"].get(key)):
            raise RefreshError("invalid refresh worker diff")
    if "field_changes" in data:
        details = data["field_changes"]
        if (not isinstance(details, dict) or any(
            not nonnegative_int(details.get(key)) or details[key] > data["changes"]["updated"]
            for key in FIELD_CHANGES
        )):
            raise RefreshError("invalid refresh worker field diff")
    if not check and (not isinstance(data.get("vectors"), dict) or not nonnegative_int(data["vectors"].get("processed"))):
        raise RefreshError("invalid refresh worker vector count")
    return data


def nonnegative_int(value):
    return type(value) is int and value >= 0


def log_receipt(data, check):
    report = {key: data["changes"][key] for key in ("previous", "added", "updated", "removed")}
    report.update(status=data["status"], offers=data["offers"])
    if "field_changes" in data:
        report["field_changes"] = {key: data["field_changes"][key] for key in FIELD_CHANGES}
    if not check:
        report.update(vectors_processed=data["vectors"]["processed"], reload_required=data["reload_required"])
    print(json.dumps(report, separators=(",", ":")), flush=True)


def reload_storefront(state, release):
    result = subprocess.run(roller(release), cwd=release.parents[1], stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if result.returncode != 0:
        raise RefreshError(f"storefront reload exited with status {result.returncode}; reload remains pending")
    set_phase(state, None)
    print("storefront reloaded", flush=True)


def refresh(cfg, state, check, release=RELEASE, *, scheduled=False):
    if ":" in str(state) or not state.is_absolute():
        raise RefreshError("invalid state directory for Compose bind mounts")
    ensure_private_directory(state)
    with (state / "lock").open("ab") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RefreshError("catalog refresh already running") from None
        scope = state / "sources" / cfg["source_key"]
        ensure_private_directory(scope.parent)
        ensure_private_directory(scope)
        if cfg["source_key"] == "softline" and not check and (state / "pending").exists():
            if (scope / "pending").exists():
                raise RefreshError("conflicting catalog refresh journals")
            # Keep a reload owed by the earlier single-source runner.
            write_state(scope, "pending", (state / "pending").read_text(encoding="ascii"))
            write_state(state, "pending", None)
        run_for_source(cfg, scope, check, release, scheduled)


def ensure_private_directory(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    owner = path.lstat()
    if not stat.S_ISDIR(owner.st_mode) or owner.st_uid != os.geteuid() or owner.st_mode & 0o077:
        raise RefreshError("state directory must be private and owned by the runner")


def run_for_source(cfg, state, check, release, scheduled):
    for old in state.glob(JOB_PREFIX + "*"):
        if old.is_dir() and not old.is_symlink():
            shutil.rmtree(old)
    pending = state / "pending"
    phase = pending.read_text(encoding="ascii") if pending.exists() else None
    if phase not in (None, "publishing", "reload"):
        raise RefreshError("invalid catalog refresh journal")
    if not check:
        recovered = phase == "reload"
        if recovered:
            reload_storefront(state, release)
            phase = None
        if "file" in cfg["source"]:
            source_ready = Path(cfg["source"]["file"]).is_file()
            checksum = cfg.get("sha256_file")
            if ((recovered or scheduled) and not source_ready
                    or scheduled and checksum and not Path(checksum).is_file()):
                print("waiting for local catalog handoff")
                return
        rollover = roller(release)  # Verify that a restart can be requested before a write.
    with tempfile.TemporaryDirectory(dir=state, prefix=JOB_PREFIX) as name:
        work = Path(name)
        digest = stage(cfg, work)
        rules_digest = stage_rules(cfg["rules"], work)
        if not check:
            identity = [cfg["source_key"], cfg["mode"], digest, rules_digest, cfg["max_removal"],
                        cfg.get("min_snapshot_offers")]
            publication = hashlib.sha256(json.dumps(identity).encode("ascii")).hexdigest()
            receipt_name = "last-published-" + cfg["mode"]
            last = state / receipt_name
            accepted = {publication}
            if cfg.get("min_snapshot_offers") is None:
                legacy = [cfg["source_key"], cfg["mode"], digest, rules_digest, *rollover[2:4]]
                accepted.add(hashlib.sha256(json.dumps(legacy).encode("ascii")).hexdigest())
            if (scheduled and phase is None
                    and last.exists() and last.read_text(encoding="ascii") in accepted):
                print("catalog unchanged")
                return
            # Written before invoking the worker so a lost receipt cannot lose a reload.
            set_phase(state, "publishing")
        result = worker(work, cfg, digest, check, release.parents[1])
    log_receipt(result, check)
    if not check:
        write_state(state, receipt_name, publication)
        if result["reload_required"] or phase == "publishing":
            set_phase(state, "reload")
            reload_storefront(state, release)
        else:
            set_phase(state, None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=CONFIG)
    parser.add_argument("--state-dir", type=Path, default=Path("/var/lib/softline-catalog-refresh"))
    parser.add_argument("--check", action="store_true", help="Fetch and run a rollback-only import")
    parser.add_argument("--scheduled", action="store_true", help="Allow the timer to wait for a local handoff")
    args = parser.parse_args()
    try:
        cfg = config_for(args.config, args.check)
        if cfg is None:
            print("catalog refresh disabled")
        else:
            refresh(cfg, args.state_dir, args.check, scheduled=args.scheduled)
    except RefreshError as error:
        print(f"catalog refresh failed: {error}", file=sys.stderr)
        return 1
    except (OSError, ValueError, LookupError, RecursionError):
        # Details from parser, filesystem and subprocess errors can include credentials.
        print("catalog refresh failed: configuration or host I/O error", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
