from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from routes_analyze.errors import ApplicationError, SchemaError
from routes_analyze.snapshots import SnapshotStore, import_demo


@pytest.fixture
def snapshot(tmp_path):
    store = SnapshotStore(tmp_path)
    import_demo(store)
    return store.load()


def normalize(snapshot, **kwargs):
    from routes_analyze.routing.normalization import normalize_trips

    return normalize_trips(snapshot, **kwargs)


def mutate(snapshot, command, change):
    records = []
    for record in snapshot.records:
        raw = deepcopy(record.raw)
        if record.command == command:
            change(raw["data"])
        records.append(replace(record, raw=raw))
    return replace(snapshot, records=tuple(records))


def test_real_prediction_uses_vehicle_response_time_and_current_trip(snapshot):
    result = normalize(snapshot)
    assert len(result.trips) == 1
    trip = result.trips[0]
    assert (trip.route_id, trip.variant_id, trip.external_trip_id) == (2306, 4105, 4404923)
    assert trip.route_number == "84"
    assert len(trip.visits) == 16
    assert [v.stop_id for v in trip.visits[:3]] == [513, 507, 503]
    assert trip.visits[0].arrives_at == datetime(2026, 12, 7, 7, 36, 31, 744272, UTC)
    assert trip.visits[1].arrives_at - trip.visits[0].departs_at == timedelta(seconds=97)
    assert result.approximate_time


@pytest.mark.parametrize("remove", ["getStationForecasts.php", "getVehicleInfo.php"])
def test_one_unambiguous_context_source_is_sufficient(snapshot, remove):
    snapshot = replace(snapshot, records=tuple(r for r in snapshot.records if r.command != remove))
    assert len(normalize(snapshot).trips) == 1


@pytest.mark.parametrize("kind", ["conflict", "device", "backwards", "unknown_stop", "ambiguous"])
def test_inconsistent_prediction_is_rejected_instead_of_guessing(snapshot, kind):
    if kind == "conflict":

        def change(data):
            for item in data:
                if item["deviceCode"] == "4200442":
                    item["subrouteId"] = 4108

        snapshot = mutate(snapshot, "getStationForecasts.php", change)
    elif kind == "device":
        snapshot = mutate(snapshot, "getVehicleInfo.php", lambda d: d.update(deviceCode="other"))
    elif kind == "backwards":
        snapshot = mutate(snapshot, "getVehicleForecasts.php", lambda d: d[1].update(arrt=1))
    elif kind == "unknown_stop":
        snapshot = mutate(snapshot, "getVehicleForecasts.php", lambda d: d[0].update(stid=999999))
    else:

        def change(data):
            if data["id"] == 2306:
                for variant in data["subroutes"]:
                    if variant["id"] == 4105:
                        variant["stations"] *= 2

        snapshot = mutate(snapshot, "getRouteById.php", change)
    with pytest.raises(SchemaError):
        normalize(snapshot)


def test_missing_route_and_skewed_context_are_explained(snapshot):
    missing = replace(
        snapshot,
        records=tuple(
            r
            for r in snapshot.records
            if not (r.command == "getRouteById.php" and r.params["id"] == 2306)
        ),
    )
    with pytest.raises(ApplicationError):
        normalize(missing)
    with pytest.raises(ApplicationError):
        normalize(snapshot, max_context_skew=timedelta(seconds=30))


def test_historical_replay_rejects_future_context_and_now_rejects_old_forecast(snapshot):
    result = normalize(snapshot)
    result.validate_time(datetime(2026, 12, 7, 7, 36, 8, tzinfo=UTC), replay=True)
    with pytest.raises(ApplicationError):
        result.validate_time(datetime(2026, 12, 7, 7, 35, 10, tzinfo=UTC), replay=True)
    with pytest.raises(ApplicationError):
        result.validate_time(datetime(2026, 12, 8, tzinfo=UTC), replay=False)
    result.validate_time(datetime(2026, 12, 7, 7, 36, 8, tzinfo=UTC), replay=False)


def test_empty_vehicle_forecast_does_not_invent_trip(snapshot):
    snapshot = mutate(snapshot, "getVehicleForecasts.php", lambda d: d.clear())
    result = normalize(snapshot)
    assert result.trips == ()
    assert result.notices


def test_grouped_station_context_keeps_actual_stop_id(snapshot):
    def change(data):
        for item in data:
            if item["deviceCode"] == "4200442":
                item["stationId"] = 507

    snapshot = mutate(snapshot, "getStationForecasts.php", change)
    result = normalize(snapshot)
    assert [v.stop_id for v in result.trips[0].visits[:2]] == [513, 507]
