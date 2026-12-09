"""Событийный граф: ожидание, посадка, движение и готовность к пересадке."""

from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from itertools import pairwise

import networkx as nx

from routes_analyze.models import positive_id
from routes_analyze.routing.models import (
    Journey,
    JourneyLeg,
    JourneyTrip,
    SearchMode,
    aware,
)

MICROSECOND = timedelta(microseconds=1)
SOURCE = ("source",)
TARGET = ("target",)


def _event_graph(
    trips: Sequence[JourneyTrip],
    origin: int,
    destination: int,
    departure: datetime,
    end: datetime,
    transfer_buffer: timedelta,
) -> nx.DiGraph:
    graph = nx.DiGraph()
    graph.add_nodes_from([SOURCE, TARGET])
    times: dict[int, set[datetime]] = defaultdict(set)

    def offboard(stop_id: int, stamp: datetime) -> tuple:
        times[stop_id].add(stamp)
        return ("offboard", stop_id, stamp)

    def edge(
        first: tuple,
        second: tuple,
        kind: str,
        duration: timedelta = timedelta(),
        boardings: int = 0,
    ) -> None:
        graph.add_edge(
            first, second, kind=kind, duration_us=duration // MICROSECOND, boardings=boardings
        )

    edge(SOURCE, offboard(origin, departure), "start")
    for trip in trips:
        for i, visit in enumerate(trip.visits):
            arriving = ("arrival", trip.key, i)
            leaving = ("departure", trip.key, i)
            if departure <= visit.arrives_at <= end:
                graph.add_node(arriving, trip=trip, visit=visit)
                if visit.stop_id == destination:
                    edge(arriving, TARGET, "finish")
                ready = visit.arrives_at + transfer_buffer
                if ready <= end:
                    edge(arriving, offboard(visit.stop_id, ready), "alight", transfer_buffer)
            if departure <= visit.departs_at <= end:
                graph.add_node(leaving, trip=trip, visit=visit)
                edge(offboard(visit.stop_id, visit.departs_at), leaving, "board", boardings=1)
                if arriving in graph:
                    edge(arriving, leaving, "stay", visit.departs_at - visit.arrives_at)
            if i:
                previous = ("departure", trip.key, i - 1)
                if previous in graph and arriving in graph:
                    edge(
                        previous, arriving, "ride", visit.arrives_at - trip.visits[i - 1].departs_at
                    )
    for stop_id, stamps in times.items():
        ordered = sorted(stamps)
        for first, second in pairwise(ordered):
            edge(
                ("offboard", stop_id, first), ("offboard", stop_id, second), "wait", second - first
            )
    return graph


def find_journey(
    trips: Sequence[JourneyTrip],
    origin: int,
    destination: int,
    departure: datetime,
    *,
    mode: SearchMode = SearchMode.FASTEST,
    transfer_buffer: timedelta = timedelta(seconds=120),
    horizon: timedelta = timedelta(hours=3),
) -> Journey | None:
    """Лексикографический минимум в пределах горизонта; None означает нет пути в данных."""
    positive_id(origin)
    positive_id(destination)
    aware(departure)
    departure = departure.astimezone(UTC)
    mode = SearchMode(mode)
    if transfer_buffer < timedelta() or horizon <= timedelta():
        raise ValueError("Буфер должен быть >= 0, горизонт > 0")
    if len({trip.key for trip in trips}) != len(trips):
        raise ValueError("Поездки должны иметь уникальные ключи")
    if origin == destination:
        return Journey(departure, departure, ())
    graph = _event_graph(
        trips, origin, destination, departure, departure + horizon, transfer_buffer
    )
    # Целый коэффициент гарантирует строгий приоритет, без произвольного штрафа в минутах.
    primary = horizon // MICROSECOND + 1
    secondary = len(graph) + 1
    for _, _, data in graph.edges(data=True):
        data["weight"] = (
            data["boardings"] * primary + data["duration_us"]
            if mode == SearchMode.MIN_TRANSFERS
            else data["duration_us"] * secondary + data["boardings"]
        )
    try:
        path = nx.dijkstra_path(graph, SOURCE, TARGET, weight="weight")
    except nx.NetworkXNoPath:
        return None
    legs = []
    boarded = None
    transfer_us = 0
    for first, second in pairwise(path):
        data = graph[first][second]
        if data["kind"] == "board":
            boarded = graph.nodes[second]
        elif data["kind"] in {"alight", "finish"}:
            arrival = graph.nodes[first]["visit"]
            legs.append(JourneyLeg(boarded["trip"], boarded["visit"], arrival))
            transfer_us += data["duration_us"]
    return Journey(
        departure, legs[-1].destination.arrives_at, tuple(legs), timedelta(microseconds=transfer_us)
    )
