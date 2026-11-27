from contextlib import contextmanager
import gzip
import hashlib
import http.client
import io
import json
from pathlib import Path
from subprocess import CompletedProcess

import pytest

from scripts import refresh_catalog_feed as refresh


XML = b'<?xml version="1.0"?><!DOCTYPE yml_catalog SYSTEM "shops.dtd"><yml_catalog><shop><offers><offer/></offers></shop></yml_catalog>'
DIGEST = hashlib.sha256(XML).hexdigest()


def receipt_bytes(result):
    payload = {
        "changes": {"previous": 3, "added": 1, "updated": 2, "removed": 0},
        "vectors": {"processed": 1},
        "unapproved_detail": "fixture-secret",
        **result,
    }
    return json.dumps(payload).encode()


@contextmanager
def stub(body, headers, status=200):
    raw = (
        f"HTTP/1.1 {status} Test response\r\n"
        + "".join(f"{name}: {value}\r\n" for name, value in headers)
        + "Connection: close\r\n\r\n"
    ).encode("ascii") + body

    class Transport:
        def request(self, method, path, *, headers):
            assert method == "GET"
            requests.append((path, headers))

        def makefile(self, mode):
            assert mode == "rb"
            return io.BytesIO(raw)

        def getresponse(self):
            response = http.client.HTTPResponse(self)
            response.begin()
            return response

        def close(self):
            pass

    requests = []

    def connect(host, port, timeout):
        assert (host, port) == ("source.example.test", None)
        return Transport()

    yield connect, requests


def config(path, **changes):
    return {
        "source": {"file": str(path)}, "enabled": True, "max_removal": 0.15, "rules": None,
        "source_key": "softline", "mode": "upsert", "format": "xml",
        "max_wire_bytes": 2048, "max_xml_bytes": 2048, "download_seconds": 3, **changes,
    }


@pytest.mark.parametrize(("body", "encoding", "chunked"), [
    (XML, None, False), (gzip.compress(XML), None, False),
    (gzip.compress(XML), "GZIP", False), (XML, None, True),
])
def test_http_full_fetch_and_atomic_normalization(tmp_path, body, encoding, chunked):
    headers = [("Transfer-Encoding", "chunked")] if chunked else [("Content-Length", str(len(body)))]
    if encoding:
        headers.append(("Content-Encoding", encoding))
    if chunked:
        body = f"{len(body):x}\r\n".encode() + body + b"\r\n0\r\n\r\n"
    cfg = config(tmp_path, source={"https": "https://source.example.test/Mindbox.yml.gz.xml?id=fixture"}, sha256=DIGEST)
    with stub(body, headers) as (connect, requests):
        assert refresh.stage(cfg, tmp_path, connect) == DIGEST
    assert (tmp_path / "feed.xml").read_bytes() == XML
    assert sorted(f.name for f in tmp_path.iterdir()) == ["feed.xml"]
    path, sent = requests[0]
    assert path == "/Mindbox.yml.gz.xml?id=fixture"
    assert not {"Range", "If-None-Match", "If-Modified-Since"} & sent.keys()


@pytest.mark.parametrize(("body", "headers", "status", "error"), [
    (XML, [], 206, "HTTP 206"), (XML, [], 304, "HTTP 304"),
    (b"", [("Location", "https://elsewhere.invalid")], 302, "HTTP 302"),
    (XML, [("Content-Length", str(len(XML) + 10))], 200, "length mismatch"),
    (XML, [("Content-Range", "bytes 0-1/50")], 200, "complete body"),
    (XML, [("Content-Length", "4000")], 200, "wire size limit"),
    (b"x" * 3000, [], 200, "wire size limit"),
    (XML, [("Content-Encoding", "gzip")], 200, "does not match"),
    (gzip.compress(XML)[:-6], [], 200, "integrity check failed"),
    (gzip.compress(XML)[:-8] + b"\0" * 8, [], 200, "integrity check failed"),
    (b"<html>Please sign in</html>", [], 200, "expected a YML"),
    (XML[:-10], [], 200, "integrity check failed"),
    (XML + b"<junk/>", [], 200, "integrity check failed"),
    (b'<!DOCTYPE yml_catalog [<!ENTITY test "a">]><yml_catalog/>', [], 200, "internal DTD"),
    (gzip.compress(XML + b" " * 2500), [], 200, "expanded XML size"),
])
def test_http_rejects_integrity_and_limit_failures(tmp_path, body, headers, status, error):
    cfg = config(tmp_path, source={"https": "https://source.example.test/feed?key=fixture"})
    with stub(body, headers, status) as (connect, _):
        with pytest.raises(refresh.RefreshError, match=error):
            refresh.stage(cfg, tmp_path, connect)
    assert not (tmp_path / "feed.xml").exists()


def test_local_file_limit_and_checksum(tmp_path):
    source = tmp_path / "catalog.unknown"
    source.write_bytes(gzip.compress(XML))
    cfg = config(source, sha256="b" * 64)
    work = tmp_path / "stage"
    work.mkdir()
    with pytest.raises(refresh.RefreshError, match="checksum mismatch"):
        refresh.stage(cfg, work)
    assert not (work / "feed.xml").exists()
    assert not list(work.iterdir())
    assert refresh.stage({**cfg, "sha256": DIGEST}, work) == DIGEST


@pytest.mark.parametrize("url", [
    "http://example.test/feed", "https://name:secret@example.test/feed",
    "https://example.test/feed#part", "https://example.test\n/feed",
])
def test_only_https_without_user_info_or_fragment(url):
    with pytest.raises(refresh.RefreshError, match="HTTPS URL"):
        refresh.https_target(url)


@pytest.fixture
def run_config(tmp_path):
    infra = tmp_path / "infra"
    release = infra / "releases" / "preview"
    revision, checksum = "a" * 40, "b" * 64
    script = release / "updates" / revision / "roll-storefront.sh"
    script.parent.mkdir(parents=True)
    script.touch()
    (release / "storefront-revision").write_text(f"{revision} {checksum}\n")
    (release / "active").touch()
    source = tmp_path / "input.xml"
    source.write_bytes(XML)
    return config(source), tmp_path / "state", release, ["/bin/bash", str(script), revision, checksum, "--refresh"]


def test_missing_or_disabled_config_does_not_run_worker(tmp_path, monkeypatch, capsys):
    cfg = tmp_path / "config.json"
    state = tmp_path / "state"
    monkeypatch.setattr(refresh.sys, "argv", ["refresh", "--config", str(cfg), "--state-dir", str(state)])
    assert refresh.main() == 0
    cfg.write_text('{"enabled": false}')
    assert refresh.main() == 0
    assert not state.exists()
    assert capsys.readouterr().out.splitlines() == ["catalog refresh disabled"] * 2


def test_failed_reload_retries_without_source_or_reimport(run_config, monkeypatch, capsys):
    cfg, state, release, roll = run_config
    outcomes = iter([1, 0])
    calls = []

    def run(command, *, stdout, **_):
        calls.append(command)
        if command[0] == "docker":
            assert (source_state(state) / "pending").read_text() == "publishing"
            stdout.write(receipt_bytes(dict(source_key="softline", mode="upsert", status="published", reload_required=True, sha256=DIGEST, offers=1)))
            return CompletedProcess(command, 0)
        assert command == roll and (source_state(state) / "pending").read_text() == "reload"
        return CompletedProcess(command, next(outcomes))

    monkeypatch.setattr(refresh.subprocess, "run", run)
    with pytest.raises(refresh.RefreshError, match="reload remains pending"):
        refresh.refresh(cfg, state, False, release)
    Path(cfg["source"]["file"]).unlink()
    refresh.refresh(cfg, state, False, release)
    assert calls[1:] == [roll, roll]
    assert not (source_state(state) / "pending").exists()
    assert not list(source_state(state).glob(refresh.JOB_PREFIX + "*"))
    summary, *messages = capsys.readouterr().out.splitlines()
    assert json.loads(summary) == dict(previous=3, added=1, updated=2, removed=0, status="published", offers=1,
                                       vectors_processed=1, reload_required=True)
    assert messages == ["storefront reloaded", "waiting for local catalog handoff"]


def test_ambiguous_publish_retries_then_reloads_after_success(run_config, monkeypatch):
    cfg, state, release, roll = run_config
    calls = []

    def run(command, *, stdout, **_):
        calls.append(command)
        if command == roll:
            return CompletedProcess(command, 0)
        if len(calls) == 1:
            return CompletedProcess(command, 7)
        stdout.write(receipt_bytes(dict(source_key="softline", mode="upsert", status="published", reload_required=False, sha256=DIGEST, offers=1)))
        return CompletedProcess(command, 0)

    monkeypatch.setattr(refresh.subprocess, "run", run)
    with pytest.raises(refresh.RefreshError, match="worker exited with status 7"):
        refresh.refresh(cfg, state, False, release)
    assert (source_state(state) / "pending").read_text() == "publishing"
    refresh.refresh(cfg, state, False, release)
    assert len(calls) == 3 and calls[-1] == roll
    assert not (source_state(state) / "pending").exists()


@pytest.mark.parametrize("check", [False, True])
def test_compose_uses_approved_service_and_check_never_rolls(run_config, monkeypatch, tmp_path, check):
    cfg, state, release, _ = run_config
    rules = tmp_path / "private-rules"
    rules.write_bytes(b'{"version":1,"fields":["title"]}')
    cfg = {**cfg, "rules": str(rules)}
    if check:
        source_state(state).mkdir(mode=0o700, parents=True)
        state.chmod(0o700)
        source_state(state).parent.chmod(0o700)
        refresh.set_phase(source_state(state), "reload")
    calls = []

    def run(command, *, stdout, cwd, **_):
        assert command[:len(refresh.COMPOSE)] == refresh.COMPOSE
        assert cwd == release.parents[1]
        assert "--no-deps" in command and "--rm" in command and command[command.index("--pull") + 1] == "never"
        assert command[command.index("softline-preview")+1:] == ["-m", "searchapp.refresh_catalog",
            "/catalog-refresh-feed.xml", "--max-removal", "0.15", "--source-key", "softline", "--mode", "upsert", "--rules", "/catalog-refresh-rules.json"] + (["--check"] if check else [])
        mounts = [command[i+1].split(":") for i, arg in enumerate(command) if arg == "--volume"]
        assert [(Path(host).read_bytes(), mode) for host, _, mode in mounts] == [(XML, "ro"), (rules.read_bytes(), "ro")]
        if check:
            assert (source_state(state) / "pending").read_text() == "reload"
        result = dict(source_key="softline", mode="upsert", status="checked" if check else "published", sha256=DIGEST, offers=1)
        if not check:
            result["reload_required"] = False
        stdout.write(receipt_bytes(result))
        calls.append(command)
        return CompletedProcess(command, 0)

    monkeypatch.setattr(refresh.subprocess, "run", run)
    refresh.refresh(cfg, state, check, release)
    assert len(calls) == 1 and (source_state(state) / "pending").exists() == check


def test_download_deadline_applies_before_worker(tmp_path):
    import time

    def slow_connect(*_, **__):
        time.sleep(5)

    cfg = config(tmp_path, source={"https": "https://source.example.test/catalog"}, download_seconds=1)
    with pytest.raises(refresh.RefreshError, match="deadline exceeded"):
        refresh.stage(cfg, tmp_path, slow_connect)
    assert not list(tmp_path.iterdir())


def test_worker_bad_receipt_never_echoes_details_or_calls_roll(run_config, monkeypatch, capsys):
    cfg, state, release, _ = run_config

    def run(command, *, stdout, stderr, **_):
        assert command[0] == "docker"
        assert stderr == refresh.subprocess.DEVNULL
        stdout.write(b'fixture secret: not a valid receipt')
        return CompletedProcess(command, 0)

    monkeypatch.setattr(refresh.subprocess, "run", run)
    with pytest.raises(refresh.RefreshError, match="^invalid refresh worker receipt$"):
        refresh.refresh(cfg, state, False, release)
    assert (source_state(state) / "pending").read_text() == "publishing"
    assert "fixture secret" not in capsys.readouterr().out


def test_parallel_run_skips_before_download(run_config, capsys):
    cfg, state, release, _ = run_config
    state.mkdir(mode=0o700)
    # A second process opening the same lock must not touch its source or journal.
    with (state / "lock").open("ab") as lock:
        refresh.fcntl.flock(lock, refresh.fcntl.LOCK_EX | refresh.fcntl.LOCK_NB)
        Path(cfg["source"]["file"]).unlink()
        with pytest.raises(refresh.RefreshError, match="already running"):
            refresh.refresh(cfg, state, False, release)
    assert not (source_state(state) / "pending").exists()


def test_packaged_drive_config_runs_only_with_check(tmp_path, monkeypatch):
    examples = Path(__file__).resolve().parents[1] / "deploy/forge/catalog-refresh"
    drive = examples / "catalog-refresh.drive-check.json"
    state = tmp_path / "state"
    calls = []
    monkeypatch.setattr(refresh, "refresh", lambda cfg, state, check, **_: calls.append((cfg, check)))
    args = ["refresh", "--config", str(drive), "--state-dir", str(state)]
    monkeypatch.setattr(refresh.sys, "argv", args)
    assert refresh.main() == 0
    assert calls == []

    monkeypatch.setattr(refresh.sys, "argv", [*args, "--check"])
    assert refresh.main() == 0
    assert len(calls) == 1 and calls[0][1] is True
    assert refresh.https_target(calls[0][0]["source"]["https"])[0] == "drive.usercontent.google.com"

    misconfigured = tmp_path / "catalog-refresh.json"
    misconfigured.write_text(json.dumps({**calls[0][0], "enabled": True}))
    monkeypatch.setattr(refresh.sys, "argv", ["refresh", "--config", str(misconfigured), "--state-dir", str(state)])
    assert refresh.main() == 1
    assert len(calls) == 1


def test_packaged_schedule_uses_a_local_softline_snapshot():
    template = Path(__file__).resolve().parents[1] / "deploy/forge/catalog-refresh/catalog-refresh.example.json"
    assert refresh.config_for(template, check=False) is None
    data = refresh.config_for(template, check=True)
    assert data["source_key"] == "softline" and data["mode"] == "snapshot"
    assert data["sha256_file"] == data["source"]["file"] + ".sha256"


def source_state(root, key="softline"):
    return root / "sources" / key


def test_scheduled_waits_for_both_files_without_touching_the_worker(run_config, monkeypatch, tmp_path, capsys):
    cfg, state, release, _ = run_config
    cfg["sha256_file"] = str(tmp_path / "missing.sha256")
    monkeypatch.setattr(refresh.subprocess, "run", lambda *_, **__: pytest.fail("must wait for local handoff"))
    refresh.refresh(cfg, state, False, release, scheduled=True)
    assert "waiting for local catalog handoff" in capsys.readouterr().out
    assert not (source_state(state) / "pending").exists()


def test_recover_reload_then_process_new_manual_file(run_config, monkeypatch, tmp_path):
    cfg, state, release, roll = run_config
    other = tmp_path / "new.xml"
    updated = XML.replace(b"<offer/>", b'<offer id="2"/>')
    other.write_bytes(updated)
    next_digest = hashlib.sha256(updated).hexdigest()
    calls = []

    def run(command, *, stdout, **_):
        calls.append(command)
        if command == roll:
            return CompletedProcess(command, 1 if len(calls) == 2 else 0)
        digest = DIGEST if len(calls) == 1 else next_digest
        receipt = dict(source_key="softline", mode="upsert", status="published", reload_required=True,
                       sha256=digest, offers=1)
        stdout.write(receipt_bytes(receipt))
        return CompletedProcess(command, 0)

    monkeypatch.setattr(refresh.subprocess, "run", run)
    with pytest.raises(refresh.RefreshError, match="reload remains pending"):
        refresh.refresh(cfg, state, False, release)
    refresh.refresh({**cfg, "source": {"file": str(other)}}, state, False, release)
    assert [c == roll for c in calls] == [False, True, True, False, True]
    assert not (source_state(state) / "pending").exists()


def test_checksum_dedup_and_mode_are_source_scoped(run_config, monkeypatch, tmp_path):
    cfg, state, release, _ = run_config
    source = Path(cfg["source"]["file"])
    data = gzip.compress(XML)
    source.write_bytes(data)
    checksum = tmp_path / "feed.sha256"
    checksum.write_text(hashlib.sha256(data).hexdigest() + "\n")
    cfg["sha256_file"] = str(checksum)
    calls = []

    def run(command, *, stdout, **_):
        assert command[0] == "docker"
        key = command[command.index("--source-key") + 1]
        mode = command[command.index("--mode") + 1]
        receipt = dict(source_key=key, mode=mode, status="published", reload_required=False,
                       sha256=DIGEST, offers=1)
        stdout.write(receipt_bytes(receipt))
        calls.append((key, mode))
        return CompletedProcess(command, 0)

    monkeypatch.setattr(refresh.subprocess, "run", run)
    for config in (cfg, cfg, {**cfg, "mode": "snapshot"}, {**cfg, "source_key": "parts"}, cfg):
        refresh.refresh(config, state, False, release, scheduled=True)
    assert calls == [("softline", "upsert"), ("softline", "snapshot"), ("parts", "upsert")]
    # An explicit replay reconciles PostgreSQL even if this input was already scheduled.
    refresh.refresh(cfg, state, False, release)
    assert calls[-1] == ("softline", "upsert")
    checksum.write_text("0" * 64 + "\n")
    with pytest.raises(refresh.RefreshError, match="incoming file SHA-256 mismatch"):
        refresh.refresh(cfg, state, False, release)
    assert len(calls) == 4


def test_scheduled_https_reuses_only_the_current_publication(run_config, monkeypatch):
    cfg, state, release, _ = run_config
    cfg = {**cfg, "source": {"https": "https://source.example.test/feed"}, "mode": "snapshot"}
    monkeypatch.setattr(refresh, "stage", lambda *args: DIGEST)
    calls = []

    def worker(_work, config, *_):
        calls.append(config.get("min_snapshot_offers"))
        return json.loads(receipt_bytes(dict(status="published", offers=10, reload_required=False)))

    monkeypatch.setattr(refresh, "worker", worker)
    for config in (cfg, cfg, {**cfg, "min_snapshot_offers": 10}):
        refresh.refresh(config, state, False, release, scheduled=True)
    assert calls == [None, 10]


def test_minimum_snapshot_size_reaches_worker_and_requires_snapshot(run_config, monkeypatch, tmp_path):
    cfg, state, release, _ = run_config
    path = tmp_path / "config.json"
    path.write_text(json.dumps({**cfg, "min_snapshot_offers": 9}))
    with pytest.raises(refresh.RefreshError, match="min_snapshot_offers"):
        refresh.config_for(path, True)
    path.write_text(json.dumps({**cfg, "mode": "snapshot", "min_snapshot_offers": 9}))
    checked = refresh.config_for(path, True)

    def run(command, *, stdout, **_):
        idx = command.index("--min-snapshot-offers")
        assert command[idx + 1] == "9"
        stdout.write(receipt_bytes(dict(source_key="softline", mode="snapshot", status="checked",
                                       sha256=DIGEST, offers=9)))
        return CompletedProcess(command, 0)

    monkeypatch.setattr(refresh.subprocess, "run", run)
    refresh.refresh(checked, state, True, release)


@pytest.mark.parametrize("fmt", ["csv", "jsonl"])
def test_host_converts_tabular_input_before_xml_integrity_stage(tmp_path, fmt):
    fields = dict(offer_id="001", title="Монитор", url="https://store.softline.ru/item/001",
                  category_id="10", category_name="Мониторы", kind="hardware", available=True, currency="RUB")
    if fmt == "csv":
        data = (",".join(fields) + "\n" + ",".join(str(v).lower() if isinstance(v, bool) else v
                                                    for v in fields.values()) + "\n").encode()
    else:
        data = json.dumps(fields).encode() + b"\n"
    source = tmp_path / "tabular"
    source.write_bytes(gzip.compress(data))
    checksum = tmp_path / "sha"
    checksum.write_text(hashlib.sha256(source.read_bytes()).hexdigest())
    cfg = config(source, format=fmt, sha256_file=str(checksum), source_date="2026-11-26 14:00")
    work = tmp_path / "work"
    work.mkdir()
    digest = refresh.stage(cfg, work)
    xml = (work / "feed.xml").read_bytes()
    assert digest == hashlib.sha256(xml).hexdigest()
    assert b'<offer id="001"' in xml and b'date="2026-11-26 14:00"' in xml


def test_check_diff_logs_only_allowlisted_fields(capsys):
    data = json.loads(receipt_bytes(dict(status="checked", offers=5, reload_required=True, url="secret")))
    refresh.log_receipt(data, check=True)
    assert json.loads(capsys.readouterr().out) == dict(previous=3, added=1, updated=2, removed=0, status="checked", offers=5)
    fields = {key: 1 for key in refresh.FIELD_CHANGES}
    refresh.log_receipt({**data, "field_changes": {**fields, "details": "fixture secret"}}, check=True)
    assert json.loads(capsys.readouterr().out)["field_changes"] == fields


def test_new_manual_file_missing_checksum_fails_after_reload(run_config, monkeypatch, tmp_path):
    cfg, state, release, roll = run_config
    for path in (state, state / "sources", source_state(state)):
        path.mkdir(mode=0o700)
    refresh.set_phase(source_state(state), "reload")
    cfg["sha256_file"] = str(tmp_path / "missing.sha256")
    calls = []

    def run(command, **_):
        calls.append(command)
        return CompletedProcess(command, 0)

    monkeypatch.setattr(refresh.subprocess, "run", run)
    with pytest.raises(FileNotFoundError):
        refresh.refresh(cfg, state, False, release)
    assert calls == [roll]
