from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from typer.testing import CliRunner

from routes_analyze.snapshots import SnapshotStore, import_demo

AT = "2026-12-07T12:36:07.942870+05:00"


def invoke(root, *args):
    from routes_analyze.cli import app

    return CliRunner().invoke(app, ["--data-dir", str(root), *args])


@pytest.mark.parametrize("mode", ["fastest", "min-transfers"])
def test_real_historical_trip_is_found_without_network(tmp_path, monkeypatch, mode):
    from routes_analyze import settings

    monkeypatch.setattr(
        settings, "create_http_client", lambda *_: pytest.fail("Unexpected network")
    )
    import_demo(SnapshotStore(tmp_path))
    result = invoke(tmp_path, "plan", "513", "507", "--mode", mode, "--at", AT)
    assert result.exit_code == 0, result.output
    assert "84" in result.output and "4200442" in result.output
    assert "Пересадок: 0" in result.output
    assert "97.000000" in result.output  # seconds in vehicle
    assert "23.801402" in result.output  # initial waiting
    assert "120.801402" in result.output  # total, no extra final buffer
    assert "приблизительное" in result.output
    assert "Колледж им. Ползунова" in result.output


def test_graph_reports_loaded_topology_without_requiring_predictions(tmp_path):
    import_demo(SnapshotStore(tmp_path))
    result = invoke(tmp_path, "graph", "stats")
    assert result.exit_code == 0, result.output
    assert "Загружено маршрутов: 4" in result.output
    assert "Направленных сегментов:" in result.output
    assert "покрытие" in result.output.lower()


def test_now_rejects_old_predictions(tmp_path, monkeypatch):
    from routes_analyze import cli

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 8, tzinfo=UTC)

    monkeypatch.setattr(cli, "datetime", FrozenDateTime)
    import_demo(SnapshotStore(tmp_path))
    result = invoke(tmp_path, "plan", "513", "507")
    assert result.exit_code == 1, result.output
    assert "устарел" in result.output and "--at" in result.output


@pytest.mark.parametrize("at", ["2026-12-07T12:36:08", "invalid", "2026-12-07T12:35:10+05:00"])
def test_bad_or_future_knowledge_time_is_reported(tmp_path, at):
    import_demo(SnapshotStore(tmp_path))
    result = invoke(tmp_path, "plan", "513", "507", "--at", at)
    assert result.exit_code == 2, result.output
    assert "Ошибка:" in result.output
    assert "Traceback" not in result.output


def test_no_path_is_limited_to_snapshot_and_same_stop_is_zero(tmp_path):
    import_demo(SnapshotStore(tmp_path))
    missing = invoke(tmp_path, "plan", "507", "513", "--at", AT)
    assert missing.exit_code == 0, missing.output
    assert "не найден" in missing.output and "покрыти" in missing.output
    same = invoke(tmp_path, "plan", "513", "513", "--at", AT)
    assert same.exit_code == 0 and "Пересадок: 0" in same.output
    unknown = invoke(tmp_path, "plan", "999999", "513", "--at", AT)
    assert unknown.exit_code == 2


def test_environment_stop_defaults_and_explicit_override(tmp_path, monkeypatch):
    monkeypatch.setenv("FROM_STOP_ID", "513")
    monkeypatch.setenv("TO_STOP_ID", "507")
    monkeypatch.setenv("ROUTING_MODE", "min-transfers")
    import_demo(SnapshotStore(tmp_path))
    default = invoke(tmp_path, "plan", "--at", AT)
    assert default.exit_code == 0, default.output
    explicit = invoke(tmp_path, "plan", "507", "513", "--at", AT)
    assert explicit.exit_code == 0 and "не найден" in explicit.output


def test_transfer_name_can_come_from_route_details_when_catalog_is_incomplete(tmp_path):
    store = SnapshotStore(tmp_path)
    import_demo(store)
    snapshot = store.load()
    records = []
    for record in snapshot.records:
        raw = deepcopy(record.raw)
        if record.command == "getStations.php":
            raw["data"] = [s for s in raw["data"] if s["id"] != 507]
        elif record.command == "getStationForecasts.php":
            context = next(row for row in raw["data"] if row["deviceCode"] == "4200442")
            raw["data"] = [dict(context, deviceCode=device) for device in ["a", "b"]]
        elif record.command == "getVehicleForecasts.php":
            for device, start, times in [("a", 0, [90, 160]), ("b", 1, [290, 460])]:
                prediction = deepcopy(record.raw)
                prediction["data"] = prediction["data"][start : start + 2]
                for row, seconds in zip(prediction["data"], times, strict=True):
                    row["arrt"] = seconds
                records.append(replace(record, raw=prediction, params={"deviceCode": device}))
            continue
        elif record.command == "getVehicleInfo.php":
            continue
        records.append(replace(record, raw=raw))
    coverage = dict(snapshot.manifest["coverage"], device_codes=["a", "b"])
    store.publish(records, coverage)
    result = invoke(tmp_path, "plan", "513", "503", "--at", AT)
    assert result.exit_code == 0, (result.output, result.exception)
    assert "Пересадок: 1" in result.output
    assert "507 Колледж им. Ползунова" in result.output
