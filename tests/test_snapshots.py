import json
from datetime import UTC, datetime

import pytest


def record(raw_response):
    from routes_analyze.models import Fetched

    stamp = datetime(2026, 12, 7, 7, tzinfo=UTC)
    raw = raw_response("getStations")
    return Fetched(raw["data"], "getStations.php", {}, stamp, stamp, "city-api", raw)


def test_snapshot_round_trip_preserves_time_and_detects_changes(tmp_path, raw_response):
    from routes_analyze.errors import SnapshotError
    from routes_analyze.snapshots import SnapshotStore

    store = SnapshotStore(tmp_path)
    folder = store.publish([record(raw_response)], {"route_detail_ids": []})
    saved = store.load().fetch("getStations.php", {})
    assert saved.received_at == datetime(2026, 12, 7, 7, tzinfo=UTC)
    assert len(saved.raw["data"]) == 1596
    response_file = next((folder / "responses").glob("*.json"))
    response_file.write_text("{}")
    with pytest.raises(SnapshotError):
        store.load()


@pytest.mark.parametrize("mutation", ["version", "traversal", "missing", "malformed_manifest"])
def test_invalid_snapshots_fail_without_network(tmp_path, raw_response, mutation):
    from routes_analyze.errors import SnapshotError
    from routes_analyze.snapshots import SnapshotStore

    store = SnapshotStore(tmp_path)
    folder = store.publish([record(raw_response)], {})
    path = folder / "manifest.json"
    manifest = json.loads(path.read_text())
    if mutation == "version":
        manifest["schema_version"] = 999
    elif mutation == "traversal":
        manifest["records"][0]["file"] = "../../outside.json"
    elif mutation == "missing":
        (folder / manifest["records"][0]["file"]).unlink()
    if mutation == "malformed_manifest":
        path.write_text("[]")
    else:
        path.write_text(json.dumps(manifest))
    with pytest.raises(SnapshotError):
        store.load()


def test_failed_publish_preserves_previous_latest(tmp_path, raw_response):
    from dataclasses import replace

    from routes_analyze.errors import SnapshotError
    from routes_analyze.snapshots import SnapshotStore

    store = SnapshotStore(tmp_path)
    previous = store.publish([record(raw_response)], {})
    bad = replace(record(raw_response), params={"token": "must-not-save"})
    with pytest.raises(SnapshotError):
        store.publish([bad], {})
    assert store.load().path == previous


def test_packaged_demo_import_has_explicit_coverage(tmp_path):
    from routes_analyze.snapshots import SnapshotStore, import_demo

    store = SnapshotStore(tmp_path)
    first = import_demo(store)
    second = import_demo(store)
    assert first != second
    snapshot = store.load()
    assert snapshot.manifest["coverage"]["route_detail_ids"] == [1492, 2306, 2161, 10036]
    result = snapshot.fetch("getStationForecasts.php", {"sid": 513})
    assert len(result.raw["data"]) == 22
    assert result.time_basis == "file_saved_approx"
    assert result.received_at.year == 2026


@pytest.mark.parametrize("remove_all", [False, True])
def test_coverage_requires_its_declared_responses(tmp_path, remove_all):
    from routes_analyze.errors import SnapshotError
    from routes_analyze.snapshots import SnapshotStore, import_demo

    store = SnapshotStore(tmp_path)
    folder = import_demo(store)
    path = folder / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest["records"] = (
        []
        if remove_all
        else [r for r in manifest["records"] if r["command"] != "getStationForecasts.php"]
    )
    path.write_text(json.dumps(manifest))
    with pytest.raises(SnapshotError):
        store.load()


@pytest.mark.parametrize("bad_metadata", ["latest_encoding", "timestamp_overflow"])
def test_corrupt_metadata_is_a_typed_error(tmp_path, raw_response, bad_metadata):
    from routes_analyze.errors import SnapshotError
    from routes_analyze.snapshots import SnapshotStore

    store = SnapshotStore(tmp_path)
    folder = store.publish([record(raw_response)], {})
    if bad_metadata == "latest_encoding":
        (tmp_path / "latest").write_bytes(b"\xff")
    else:
        path = folder / "manifest.json"
        manifest = json.loads(path.read_text())
        manifest["records"][0]["started_at"] = "0001-01-01T00:00:00+01:00"
        path.write_text(json.dumps(manifest))
    with pytest.raises(SnapshotError):
        store.load()
