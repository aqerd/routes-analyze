from datetime import UTC, datetime

import pytest


def test_stop_rejects_invalid_identity_and_coordinates():
    from routes_analyze.models import Stop

    for stop_id, lat, lng in [
        (True, 56.0, 60.0),
        (0, 56.0, 60.0),
        (1, float("nan"), 60),
        (1, 91, 60),
        (1, 56, 181),
    ]:
        with pytest.raises(ValueError):
            Stop(stop_id, "Остановка", lat, lng)


def test_route_number_and_repeated_stop_occurrences_are_preserved():
    from routes_analyze.models import RouteStop, RouteSummary, Stop, TransportMode

    route = RouteSummary(1492, "043", "Вокзал — Северка", TransportMode.BUS, 1)
    stop = Stop(513, "Площадь 1905 года", 56.837274, 60.595761)
    assert route.number == "043"
    assert [s.stop.id for s in (RouteStop(0, stop), RouteStop(2, stop))] == [513, 513]


def test_prediction_is_anchored_to_receipt_not_current_time():
    from routes_analyze.models import estimate_arrival

    assert estimate_arrival(datetime(2026, 12, 7, 7, tzinfo=UTC), 172) == datetime(
        2026, 12, 7, 7, 2, 52, tzinfo=UTC
    )
    with pytest.raises(ValueError):
        estimate_arrival(datetime(2026, 12, 7), 172)
    with pytest.raises(ValueError):
        estimate_arrival(datetime(2026, 12, 7, tzinfo=UTC), -1)


def test_service_time_supports_next_service_day():
    from routes_analyze.models import parse_service_time

    assert parse_service_time("25:10:00") == 90600
    assert parse_service_time("00:00:00") == 0
    for value in ["12:60:00", "-1:00:00", "12:00", "oops"]:
        with pytest.raises(ValueError):
            parse_service_time(value)
