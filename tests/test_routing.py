import random
from datetime import UTC, datetime, timedelta

import pytest

from routes_analyze.routing.models import JourneyTrip, SearchMode, TripVisit

BASE = datetime(2026, 12, 7, 23, 55, tzinfo=UTC)


def trip(key, *events):
    return JourneyTrip(
        str(key),
        10,
        100,
        "84",
        str(key),
        BASE,
        tuple(
            TripVisit(sid, i, BASE + timedelta(seconds=t), BASE + timedelta(seconds=t))
            for i, (sid, t) in enumerate(events)
        ),
    )


def search(trips, origin=1, destination=3, departure=BASE, **kwargs):
    from routes_analyze.routing.search import find_journey

    return find_journey(trips, origin, destination, departure, **kwargs)


def test_two_modes_choose_arrival_or_fewer_transfers_without_double_counting():
    trips = [
        trip("direct", (1, 60), (3, 900)),
        trip("first", (1, 10), (2, 100)),
        trip("second", (2, 230), (3, 300)),
    ]
    fast = search(trips)
    assert [leg.trip.key for leg in fast.legs] == ["first", "second"]
    assert fast.arrival == BASE + timedelta(seconds=300)
    assert fast.transfers == 1
    assert fast.ride_time == timedelta(seconds=160)
    assert fast.transfer_time == timedelta(seconds=120)
    assert fast.waiting_time == timedelta(seconds=20)
    assert fast.duration == fast.ride_time + fast.transfer_time + fast.waiting_time
    direct = search(trips, mode=SearchMode.MIN_TRANSFERS)
    assert [leg.trip.key for leg in direct.legs] == ["direct"]
    assert direct.duration == timedelta(seconds=900)
    assert direct.waiting_time == timedelta(seconds=60)
    assert direct.transfers == 0


@pytest.mark.parametrize("second_departure, expected", [(219, False), (220, True)])
def test_transfer_buffer_and_terminal_arrival(second_departure, expected):
    trips = [trip("one", (1, 10), (2, 100)), trip("two", (2, second_departure), (3, 300))]
    result = search(trips, horizon=timedelta(seconds=300))
    assert (result is not None) == expected
    if result:
        assert result.arrival == BASE + timedelta(seconds=300)


def test_staying_in_vehicle_does_not_require_transfer_buffer():
    result = search([trip("one", (1, 10), (2, 100), (3, 110))])
    assert result.transfers == 0
    assert len(result.legs) == 1
    assert result.duration == timedelta(seconds=110)


def test_missed_departure_horizon_and_direction_have_no_path():
    trips = [trip("one", (1, 10), (3, 300))]
    assert search(trips, departure=BASE + timedelta(seconds=11)) is None
    assert search(trips, horizon=timedelta(seconds=299)) is None
    assert search(trips, origin=3, destination=1) is None
    assert search([], origin=1, destination=1).duration == timedelta()


def test_repeated_stop_is_an_occurrence_and_midnight_is_not_truncated():
    result = search(
        [trip("loop", (1, 10), (2, 100), (1, 400), (3, 700))],
        departure=BASE + timedelta(seconds=200),
    )
    assert result.legs[0].origin.position == 2
    assert result.waiting_time == timedelta(seconds=200)
    assert result.arrival == datetime(2026, 12, 8, 0, 6, 40, tzinfo=UTC)


def test_fastest_tie_breaks_on_boardings_and_preserves_microseconds():
    trips = [
        trip("a", (1, 0), (2, 100)),
        trip("b", (2, 220), (3, 300)),
        trip("direct", (1, 20), (3, 300)),
    ]
    result = search(trips)
    assert [leg.trip.key for leg in result.legs] == ["direct"]
    micro = BASE + timedelta(microseconds=123456)
    result = search(
        [
            JourneyTrip(
                "micro",
                1,
                1,
                "1",
                "d",
                BASE,
                (
                    TripVisit(1, 0, micro, micro),
                    TripVisit(3, 1, micro + timedelta(seconds=1), micro + timedelta(seconds=1)),
                ),
            )
        ]
    )
    assert result.waiting_time == timedelta(microseconds=123456)
    assert result.duration == timedelta(seconds=1, microseconds=123456)


def enumerate_journeys(trips, origin, destination, start, buffer, horizon):
    """Independent enumeration of board/alight choices, no event graph or weights."""
    results = []

    def visit(stop, ready, arrival, boardings, used):
        if stop == destination:
            results.append((arrival, boardings))
            return
        for item in trips:
            if item.key in used:
                continue
            for i, first in enumerate(item.visits):
                if first.stop_id != stop or first.departs_at < ready:
                    continue
                for last in item.visits[i + 1 :]:
                    if last.arrives_at <= start + horizon:
                        visit(
                            last.stop_id,
                            last.arrives_at + buffer,
                            last.arrives_at,
                            boardings + 1,
                            used | {item.key},
                        )

    visit(origin, start, start, 0, set())
    return results


@pytest.mark.parametrize("mode", list(SearchMode))
def test_small_networks_agree_with_exhaustive_enumeration(mode):
    rng = random.Random(20261207)
    for _ in range(40):
        trips = []
        for key in range(6):
            first = rng.randrange(0, 400)
            stops = rng.sample([1, 2, 3, 4], 3)
            trips.append(trip(key, *zip(stops, [first, first + 100, first + 200], strict=True)))
        buffer = timedelta(seconds=30)
        horizon = timedelta(seconds=600)
        options = enumerate_journeys(trips, 1, 4, BASE, buffer, horizon)
        result = search(trips, destination=4, mode=mode, transfer_buffer=buffer, horizon=horizon)
        if not options:
            assert result is None
        else:
            key = (lambda x: x) if mode == SearchMode.FASTEST else (lambda x: (x[1], x[0]))
            expected = min(options, key=key)
            assert (result.arrival, len(result.legs)) == expected


def test_duplicate_trip_keys_cannot_silently_merge_vehicles():
    with pytest.raises(ValueError, match="ключ"):
        search([trip("same", (1, 10), (2, 100)), trip("same", (2, 200), (3, 300))])
