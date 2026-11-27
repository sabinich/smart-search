
from scripts import catalog_load


def test_file_and_url_use_same_existing_source_in_upsert_mode(monkeypatch, tmp_path):
    received = []
    monkeypatch.setattr(catalog_load.runner, "refresh", lambda cfg, state, check: received.append((cfg, check)))
    sample = tmp_path / "products.jsonl.gz"
    sample.touch()
    assert catalog_load.main([str(sample), "--check"]) == 0
    assert catalog_load.main(["https://example.com/export?daily=1", "--format", "csv"]) == 0
    first, second = received
    assert first[0]["mode"] == second[0]["mode"] == "upsert"
    assert first[0]["source_key"] == second[0]["source_key"] == "softline"
    assert first[0]["source"] == {"file": str(sample)} and first[0]["format"] == "jsonl" and first[1]
    assert second[0]["format"] == "csv" and not second[1]


def test_snapshot_must_be_explicit_and_keeps_an_optional_source(monkeypatch):
    seen = []
    monkeypatch.setattr(catalog_load.runner, "refresh", lambda config, state, check: seen.append(config))
    assert catalog_load.main(["https://example.com/complete.xml.gz", "--mode", "snapshot", "--source-key", "partner"]) == 0
    assert (seen[0]["mode"], seen[0]["source_key"], seen[0]["format"]) == ("snapshot", "partner", "xml")
    assert catalog_load.main(["http://example.com/a.xml"]) == 1
    assert len(seen) == 1
