import json
from copy import deepcopy
from datetime import UTC, datetime

import httpx
import pytest

from routes_analyze.errors import ApplicationError
from routes_analyze.providers.ekaterinburg import EkaterinburgClient
from routes_analyze.snapshots import SnapshotStore, import_demo


def collect(client, store, **kwargs):
    from routes_analyze.collection import collect_predictions

    return collect_predictions(client, store, [2306], [513], pause=lambda: None, **kwargs)


def client_with_responses(
    raw_response,
    *,
    second_vehicle=False,
    failure=False,
    empty=False,
    grouped=False,
):
    calls = []

    def handler(request):
        payload = json.loads(request.content)
        command = payload["cd"]
        calls.append((command, payload["data"]))
        if failure and command == "getVehicleForecasts.php":
            return httpx.Response(200, json={"r": "fail", "reason": "not available"})
        fixture = {
            "getStations.php": "getStations",
            "getRoutes.php": "getRoutes",
            "getRouteById.php": "getRouteById-2306",
            "getStationForecasts.php": "getStationForecasts-513",
            "getVehicleForecasts.php": "getVehicleForecasts-sample-vehicle",
            "getVehicleInfo.php": "getVehicleInfo-sample-vehicle",
        }[command]
        raw = raw_response(fixture)
        if command == "getStationForecasts.php":
            if not grouped:
                raw["data"] = [d for d in raw["data"] if d["deviceCode"] == "4200442"]
            if second_vehicle:
                other = deepcopy(raw["data"][0])
                other["deviceCode"] = "other"
                raw["data"].append(other)
            if empty:
                raw["data"] = []
        return httpx.Response(200, json=raw)

    client = EkaterinburgClient(
        httpx.Client(transport=httpx.MockTransport(handler)),
        "token",
        clock=lambda: datetime(2026, 12, 7, 7, tzinfo=UTC),
    )
    return client, calls


def test_selected_predictions_are_saved_with_unique_vehicles(tmp_path, raw_response):
    from routes_analyze.routing.normalization import normalize_trips

    store = SnapshotStore(tmp_path)
    client, calls = client_with_responses(raw_response)
    path = collect(client, store)
    snapshot = store.load()
    assert snapshot.path == path
    assert snapshot.manifest["coverage"]["device_codes"] == ["4200442"]
    assert len(snapshot.records) == 6
    assert len(normalize_trips(snapshot).trips) == 1
    assert [c for c, _ in calls].count("getVehicleForecasts.php") == 1


@pytest.mark.parametrize("kind", ["failure", "limit"])
def test_failed_or_excessive_collection_keeps_previous_latest(tmp_path, raw_response, kind):
    store = SnapshotStore(tmp_path)
    previous = import_demo(store)
    client, calls = client_with_responses(
        raw_response, failure=kind == "failure", second_vehicle=kind == "limit"
    )
    with pytest.raises(ApplicationError):
        collect(client, store, max_vehicles=1)
    assert store.load().path == previous
    if kind == "limit":
        assert not any(c == "getVehicleForecasts.php" for c, _ in calls)


def test_empty_prediction_collection_has_explicit_empty_coverage(tmp_path, raw_response):
    from routes_analyze.routing.normalization import normalize_trips

    store = SnapshotStore(tmp_path)
    client, _ = client_with_responses(raw_response, empty=True)
    collect(client, store)
    snapshot = store.load()
    assert snapshot.manifest["coverage"]["device_codes"] == []
    assert normalize_trips(snapshot).trips == ()


def test_grouped_station_response_preserves_ids_and_collects_only_selected_route(
    tmp_path,
    raw_response,
):
    from routes_analyze.routing.normalization import normalize_trips

    store = SnapshotStore(tmp_path)
    client, _ = client_with_responses(raw_response, grouped=True)
    collect(client, store)
    snapshot = store.load()
    response = snapshot.fetch("getStationForecasts.php", {"sid": 513})
    assert {row["stationId"] for row in response.raw["data"]} == {513, 10513}
    assert snapshot.manifest["coverage"]["device_codes"] == ["4200442"]
    assert normalize_trips(snapshot).trips[0].visits[0].stop_id == 513


@pytest.mark.parametrize("explicit", [False, True])
def test_sync_prediction_cli_uses_environment_and_repeated_options(
    tmp_path,
    raw_response,
    monkeypatch,
    explicit,
):
    from typer.testing import CliRunner

    from routes_analyze import settings
    from routes_analyze.cli import app

    client, calls = client_with_responses(raw_response)
    monkeypatch.setattr(settings, "create_http_client", lambda *_: client.http)
    monkeypatch.setenv("EKATRANS_CLIENT_TOKEN", "token")
    monkeypatch.setenv("EKATRANS_REQUEST_INTERVAL_SECONDS", "0")
    monkeypatch.setenv("ROUTE_ID", "2306")
    monkeypatch.setenv("STATION_ID", "513")
    args = ["--route", "2306", "--route", "2306", "--station", "513"] if explicit else []
    result = CliRunner().invoke(
        app, ["--data-dir", str(tmp_path), "data", "sync-predictions", *args]
    )
    assert result.exit_code == 0, result.output
    assert len(SnapshotStore(tmp_path).load().records) == 6
    assert [c for c, _ in calls].count("getRouteById.php") == 1
