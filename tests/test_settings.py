from datetime import date

import httpx
import pytest


@pytest.fixture(autouse=True)
def clear_settings(monkeypatch):
    for key in [
        "EKATRANS_API_URL",
        "EKATRANS_CONNECT_TIMEOUT_SECONDS",
        "EKATRANS_READ_TIMEOUT_SECONDS",
        "EKATRANS_REQUEST_INTERVAL_SECONDS",
    ]:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("EKATRANS_CLIENT_TOKEN", "test-token")


def test_settings_load_overrides_and_http_timeouts(monkeypatch):
    from routes_analyze.settings import Settings, create_http_client

    monkeypatch.setenv("EKATRANS_API_URL", "https://example.test/transport.php")
    monkeypatch.setenv("EKATRANS_CONNECT_TIMEOUT_SECONDS", "2.5")
    monkeypatch.setenv("EKATRANS_READ_TIMEOUT_SECONDS", "7.5")
    monkeypatch.setenv("EKATRANS_REQUEST_INTERVAL_SECONDS", "0")
    configuration = Settings.from_env()
    assert configuration.api_url == "https://example.test/transport.php"
    assert configuration.request_interval_seconds == 0
    with create_http_client(configuration) as client:
        assert client.timeout.connect == 2.5
        assert client.timeout.read == 7.5


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("EKATRANS_CONNECT_TIMEOUT_SECONDS", "0"),
        ("EKATRANS_CONNECT_TIMEOUT_SECONDS", "nan"),
        ("EKATRANS_READ_TIMEOUT_SECONDS", "-1"),
        ("EKATRANS_READ_TIMEOUT_SECONDS", "inf"),
        ("EKATRANS_READ_TIMEOUT_SECONDS", "invalid"),
        ("EKATRANS_REQUEST_INTERVAL_SECONDS", "-0.1"),
        ("EKATRANS_REQUEST_INTERVAL_SECONDS", "nan"),
        ("EKATRANS_API_URL", "http://example.test/api"),
        ("EKATRANS_API_URL", "https://secret:token@example.test/api"),
        ("EKATRANS_API_URL", "https://example.test/api?token=secret"),
        ("EKATRANS_API_URL", "https://example.test/api?"),
        ("EKATRANS_API_URL", "https://example.test/api#"),
    ],
)
def test_bad_configuration_is_rejected_without_values(monkeypatch, name, value):
    from routes_analyze.errors import ConfigurationError
    from routes_analyze.settings import Settings

    monkeypatch.setenv(name, value)
    with pytest.raises(ConfigurationError) as raised:
        Settings.from_env()
    assert "test-token" not in str(raised.value)
    assert "secret" not in str(raised.value)


def test_request_interval_is_applied_between_calls(tmp_path, monkeypatch, raw_response):
    import json

    from routes_analyze.collection import collect
    from routes_analyze.providers.ekaterinburg import EkaterinburgClient
    from routes_analyze.snapshots import SnapshotStore

    pauses = []
    monkeypatch.setattr("routes_analyze.collection.time.sleep", pauses.append)
    mapping = {
        "getStations.php": "getStations",
        "getRoutes.php": "getRoutes",
        "getRouteById.php": "getRouteById-2306",
        "getStationForecasts.php": "getStationForecasts-513",
        "getStationSchedulesFull.php": "getStationSchedulesFull-513-84",
    }

    def handler(request):
        command = json.loads(request.content)["cd"]
        return httpx.Response(200, json=raw_response(mapping[command]))

    store = SnapshotStore(tmp_path)
    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        collect(
            EkaterinburgClient(http, "token"),
            store,
            2306,
            513,
            date(2026, 12, 7),
            interval_seconds=0.25,
        )
    assert pauses == [0.25, 0.25, 0.25, 0.25]
    assert len(store.load().records) == 5
