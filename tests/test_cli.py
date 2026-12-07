import json
from dataclasses import replace
from datetime import date

import httpx
import pytest
from typer.testing import CliRunner


def invoke(root, *args):
    from routes_analyze.cli import app

    return CliRunner().invoke(app, ["--data-dir", str(root), *args])


def test_offline_demo_search_and_route_variants(tmp_path, monkeypatch):
    from routes_analyze import settings

    monkeypatch.setattr(settings, "create_http_client", lambda: pytest.fail("Unexpected network"))
    assert invoke(tmp_path, "data", "import-demo").exit_code == 0
    result = invoke(tmp_path, "stops", "search", "площадь 1905 года")
    assert result.exit_code == 0
    for stop_id in ["513", "512", "10513", "10511"]:
        assert stop_id in result.output
    route = invoke(tmp_path, "routes", "show", "10036")
    assert route.exit_code == 0
    assert "10042" in route.output and "10049" in route.output
    listing = invoke(tmp_path, "routes", "list", "--type", "bus")
    assert listing.exit_code == 0 and "043" in listing.output


def test_arrivals_show_historical_receipt_time(tmp_path):
    assert invoke(tmp_path, "data", "import-demo").exit_code == 0
    result = invoke(tmp_path, "arrivals", "513")
    assert result.exit_code == 0
    assert "2026-12-07" in result.output
    assert "Исторический" in result.output
    assert "Горбольница № 7" in result.output
    assert "приблизительное" in result.output


def test_missing_data_and_invalid_arguments(tmp_path, monkeypatch):
    monkeypatch.delenv("EKATRANS_CLIENT_TOKEN", raising=False)
    missing = invoke(tmp_path, "stops", "search", "Площадь")
    assert missing.exit_code == 1 and "import-demo" in missing.output
    assert invoke(tmp_path, "data", "import-demo").exit_code == 0
    uncovered = invoke(tmp_path, "routes", "show", "999999")
    assert uncovered.exit_code == 1 and "sync" in uncovered.output
    assert invoke(tmp_path, "data", "sync", "--route", "0", "--station", "513").exit_code == 2
    assert invoke(tmp_path, "routes", "list", "--type", "spaceship").exit_code == 2
    assert invoke(tmp_path, "data", "sync", "--route", "2306", "--station", "513").exit_code == 2


def test_empty_prediction_is_successful_not_service_cancellation(tmp_path):
    from routes_analyze.snapshots import SnapshotStore, import_demo

    store = SnapshotStore(tmp_path)
    import_demo(store)
    snapshot = store.load()
    records = [
        replace(r, raw={"r": "ok", "data": []}) if r.command == "getStationForecasts.php" else r
        for r in snapshot.records
    ]
    store.publish(records, snapshot.manifest["coverage"])
    result = invoke(tmp_path, "arrivals", "513")
    assert result.exit_code == 0 and "Прогнозов" in result.output


def test_provider_failure_has_no_traceback_or_token(tmp_path, monkeypatch):
    from routes_analyze import settings

    monkeypatch.setenv("EKATRANS_CLIENT_TOKEN", "private-value")
    monkeypatch.setattr(
        settings,
        "create_http_client",
        lambda *_: httpx.Client(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(200, json={"r": "fail", "reason": "private-value"})
            )
        ),
    )
    result = invoke(tmp_path, "data", "sync", "--route", "2306", "--station", "513")
    assert result.exit_code == 1
    assert "private-value" not in result.output and "Traceback" not in result.output


@pytest.mark.parametrize("day", ["20261207", "2026-W50-1", "", "2026-02-30"])
def test_sync_requires_exact_calendar_date_before_network(tmp_path, monkeypatch, day):
    from routes_analyze import settings

    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"r": "fail", "reason": "not requested"})

    monkeypatch.setenv("EKATRANS_CLIENT_TOKEN", "token")
    monkeypatch.setattr(
        settings,
        "create_http_client",
        lambda *_: httpx.Client(transport=httpx.MockTransport(handler)),
    )
    result = invoke(tmp_path, "data", "sync", "--route", "2306", "--station", "513", "--date", day)
    assert result.exit_code == 2
    assert not seen


def test_environment_defaults_and_explicit_data_directory(tmp_path, monkeypatch):
    from routes_analyze.cli import app

    monkeypatch.chdir(tmp_path)
    data = tmp_path / "data with spaces"
    env = {
        "DATA_DIR": str(data),
        "ROUTE_ID": "2306",
        "STATION_ID": "513",
        "STOP_QUERY": "Площадь 1905 года",
        "TRANSPORT_TYPE": "bus",
    }
    runner = CliRunner()
    assert runner.invoke(app, ["data", "import-demo"], env=env).exit_code == 0
    assert (data / "latest").exists()
    for args, expected in [
        (["stops", "search"], "Площадь 1905 года"),
        (["routes", "show"], "4105"),
        (["routes", "list"], "043"),
        (["arrivals"], "Исторический"),
    ]:
        result = runner.invoke(app, args, env=env)
        assert result.exit_code == 0, result.output
        assert expected in result.output
    explicit = tmp_path / "explicit"
    assert (
        runner.invoke(app, ["--data-dir", str(explicit), "data", "import-demo"], env=env).exit_code
        == 0
    )
    assert (explicit / "latest").exists()


def test_sync_passes_configured_endpoint(tmp_path, monkeypatch):
    from routes_analyze import settings

    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, json={"r": "fail", "reason": "unavailable"})

    monkeypatch.setenv("EKATRANS_CLIENT_TOKEN", "token")
    monkeypatch.setenv("EKATRANS_API_URL", "https://example.test/transport.php")
    monkeypatch.setattr(
        settings,
        "create_http_client",
        lambda *args: httpx.Client(transport=httpx.MockTransport(handler)),
    )
    result = invoke(tmp_path, "data", "sync", "--route", "2306", "--station", "513")
    assert result.exit_code == 1
    assert seen == ["https://example.test/transport.php?getStations.php"]


@pytest.mark.parametrize("outside_route", [False, True])
def test_collection_failure_does_not_replace_latest(tmp_path, raw_response, outside_route):
    from routes_analyze.collection import collect
    from routes_analyze.errors import ApplicationError
    from routes_analyze.providers.ekaterinburg import EkaterinburgClient
    from routes_analyze.snapshots import SnapshotStore, import_demo

    store = SnapshotStore(tmp_path)
    old = import_demo(store)
    seen = []

    def handler(request):
        payload = json.loads(request.content)
        command = payload["cd"]
        seen.append(command)
        fixture = {
            "getStations.php": "getStations",
            "getRoutes.php": "getRoutes",
            "getRouteById.php": "getRouteById-2306",
        }.get(command)
        if fixture:
            return httpx.Response(200, json=raw_response(fixture))
        return httpx.Response(200, json={"r": "fail", "reason": "unavailable"})

    client = EkaterinburgClient(httpx.Client(transport=httpx.MockTransport(handler)), "token")
    with pytest.raises(ApplicationError):
        collect(
            client,
            store,
            2306,
            1536 if outside_route else 513,
            date(2026, 12, 7),
            pause=lambda: None,
        )
    assert store.load().path == old
    assert "getStationSchedulesFull.php" not in seen
    if outside_route:
        assert "getStationForecasts.php" not in seen
