from datetime import UTC, datetime, timedelta

import pytest

from routes_analyze.models import (
    RouteDetails,
    RouteStop,
    RouteSummary,
    RouteVariant,
    Stop,
    TransportMode,
)


def test_topology_preserves_direction_parallel_variants_and_repeated_stops():
    from routes_analyze.routing.topology import build_topology

    stops = {i: Stop(i, f"Stop {i}", 56.8, 60.6) for i in [1, 2, 3]}
    route = RouteSummary(10, "043", "Test", TransportMode.BUS, 1)
    variants = tuple(
        RouteVariant(
            variant_id,
            10,
            "Direction",
            True,
            tuple(RouteStop(i, stops[sid]) for i, sid in enumerate(ids)),
            (),
        )
        for variant_id, ids in [(100, [1, 2, 1, 3]), (101, [1, 3])]
    )
    graph = build_topology([RouteDetails(route, variants)])
    assert set(graph) == {1, 2, 3}
    assert graph.number_of_edges() == 4
    assert graph.number_of_edges(1, 3) == 2
    assert not graph.has_edge(3, 1)
    assert {edge["variant_id"] for edge in graph[1][3].values()} == {100, 101}
    assert graph[2][1][(10, 100, 1, 2)]["route_number"] == "043"


@pytest.mark.parametrize("kind", ["naive", "backwards", "positions"])
def test_trip_rejects_invalid_time_and_occurrence_order(kind):
    from routes_analyze.routing.models import JourneyTrip, TripVisit

    stamp = datetime(2026, 12, 7, tzinfo=UTC)
    with pytest.raises(ValueError):
        if kind == "naive":
            TripVisit(1, 0, stamp.replace(tzinfo=None), stamp)
        else:
            second = stamp - timedelta(seconds=1) if kind == "backwards" else stamp
            JourneyTrip(
                "trip",
                10,
                100,
                "043",
                "device",
                stamp,
                (
                    TripVisit(1, 0, stamp, stamp),
                    TripVisit(2, 1 if kind == "backwards" else 0, second, second),
                ),
            )
