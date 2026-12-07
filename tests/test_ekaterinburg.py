import copy
import json
from datetime import UTC, date, datetime

import httpx
import pytest

NOW = datetime(2026, 12, 7, 7, tzinfo=UTC)


def make_client(handler):
    from routes_analyze.providers.ekaterinburg import EkaterinburgClient

    return EkaterinburgClient(
        httpx.Client(transport=httpx.MockTransport(handler)), "test-token", clock=lambda: NOW
    )


@pytest.mark.parametrize(
    ("method", "args", "fixture", "size"),
    [
        ("get_stops", (), "getStations", 1596),
        ("get_routes", (), "getRoutes", 102),
        ("get_stop_arrivals", (513,), "getStationForecasts-513", 22),
        ("get_vehicle_arrivals", ("4200442",), "getVehicleForecasts-sample-vehicle", 16),
    ],
)
def test_real_catalogs_and_predictions(raw_response, method, args, fixture, size):
    client = make_client(lambda _: httpx.Response(200, json=raw_response(fixture)))
    result = getattr(client, method)(*args)
    assert len(result.data) == size
    assert result.received_at == NOW
    assert "test-token" not in json.dumps(result.params)


def test_route_variants_and_repeated_stops_are_preserved(raw_response):
    payload = copy.deepcopy(raw_response("getRouteById-10036"))
    first = payload["data"]["subroutes"][0]
    first["stations"].append(first["stations"][0])
    client = make_client(lambda _: httpx.Response(200, json=payload))
    route = client.get_route(10036).data
    assert len(route.variants) == 16
    assert route.variants[0].stops[-1].stop.id == route.variants[0].stops[0].stop.id
    assert route.variants[0].stops[-1].position == 8


def test_protocol_and_cyrillic_schedule_type(raw_response):
    def handler(request):
        payload = json.loads(request.content)
        assert payload["ct"] == 26 and payload["reg"] == 66002
        assert payload["t"] == "test-token"
        assert len(str(payload["data"].pop("wuid"))) == 12
        assert payload["data"] == {"sid": 513, "rnum": "84", "rtype": "А", "date": "2026-12-07"}
        assert request.url.query == b"getStationSchedulesFull.php"
        assert request.headers["content-type"] == "text/plain;charset=UTF-8"
        return httpx.Response(200, json=raw_response("getStationSchedulesFull-513-84"))

    result = make_client(handler).get_schedule(513, "84", 1, date(2026, 12, 7))
    assert len(result.data.points) == 54
    assert result.data.points[0].seconds_from_midnight == 20820  # 05:47


def test_unknown_transport_and_leading_zero(raw_response):
    payload = copy.deepcopy(raw_response("getRoutes"))
    payload["data"][0]["routeTypeId"] = 999
    result = make_client(lambda _: httpx.Response(200, json=payload)).get_routes()
    assert result.data[0].number == "043"
    assert result.data[0].mode.value == "unknown"
    assert result.data[0].provider_type_id == 999


def test_vehicle_assignment_uses_trip_identity(raw_response):
    client = make_client(
        lambda _: httpx.Response(200, json=raw_response("getVehicleInfo-sample-vehicle"))
    )
    assignment = client.get_vehicle_assignment("4200442").data
    assert assignment.current.id == 4404923
    assert assignment.current.variant_id == 4105
    assert assignment.next_trip.id == 4404924


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (httpx.Response(200, json={"r": "fail", "reason": "test-token rejected"}), "ProviderError"),
        (httpx.Response(429, headers={"Retry-After": "60"}), "ProviderError"),
        (httpx.Response(200, text="bad JSON test-token"), "SchemaError"),
        (httpx.Response(200, json={"r": "ok", "data": [{"id": True}]}), "SchemaError"),
    ],
)
def test_failed_or_malformed_responses_are_safe(response, expected):
    from routes_analyze import errors

    with pytest.raises(getattr(errors, expected)) as raised:
        make_client(lambda _: response).get_stops()
    assert "test-token" not in str(raised.value)
    if response.status_code == 429:
        assert "60" in str(raised.value)


def test_timeout_and_empty_forecast():
    from routes_analyze.errors import TransportError

    def timeout(request):
        raise httpx.ReadTimeout("test-token", request=request)

    with pytest.raises(TransportError) as raised:
        make_client(timeout).get_stops()
    assert "test-token" not in str(raised.value)
    assert (
        make_client(lambda _: httpx.Response(200, json={"r": "ok", "data": []}))
        .get_stop_arrivals(513)
        .data
        == ()
    )
