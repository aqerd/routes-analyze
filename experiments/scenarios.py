"""Fixed historical observation and explicitly controlled transport scenarios."""

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory

from routes_analyze.routing.models import JourneyTrip, TripVisit
from routes_analyze.routing.normalization import normalize_trips, route_details
from routes_analyze.snapshots import SnapshotStore, import_demo

INPUT = Path(__file__).parent / "inputs/controlled.json"


@dataclass(frozen=True)
class Scenario:
    id: str
    title: str
    data_kind: str
    origin: int
    destination: int
    departure: datetime
    trips: tuple[JourneyTrip, ...]
    buffer_seconds: int
    expected: dict
    source_times: tuple[datetime, ...]
    approximate_time: bool = False
    horizon_seconds: int = 10800


def load_scenarios() -> tuple[list[Scenario], dict, dict]:
    with TemporaryDirectory(prefix="routes-experiment-") as temporary:
        store = SnapshotStore(Path(temporary))
        import_demo(store)
        snapshot = store.load()
        data = normalize_trips(snapshot)
        details = route_details(snapshot)
        source_manifest = json.loads(
            files("routes_analyze").joinpath("demo_data/manifest.json").read_text(encoding="utf-8")
        )
    stops = {s.stop.id: s.stop for d in details for v in d.variants for s in v.stops}
    departure = datetime.fromisoformat("2026-12-07T12:36:07.942870+05:00")
    data.validate_time(departure, replay=True)
    scenarios = [
        Scenario(
            "api_direct",
            "API: прямая поездка",
            "api_historical",
            513,
            507,
            departure,
            data.trips,
            120,
            {
                mode: {"found": True, "duration_seconds": 120.801402, "transfers": 0}
                for mode in ["fastest", "min-transfers"]
            },
            data.source_times,
            data.approximate_time,
        )
    ]
    controlled = json.loads(INPUT.read_text())
    if controlled["data_kind"] != "controlled_model":
        raise ValueError("Controlled inputs must be explicitly labelled")
    departure = datetime.fromisoformat(controlled["departure"])
    received = datetime.fromisoformat(controlled["received_at"])
    if received > departure:
        raise ValueError("Model knowledge postdates the query")
    trips = {}
    for item in controlled["trips"]:
        matches = [
            (d, v)
            for d in details
            for v in d.variants
            if d.route.id == item["route_id"] and v.id == item["variant_id"]
        ]
        if len(matches) != 1:
            raise ValueError("Model route/variant is not uniquely present in API topology")
        detail, variant = matches[0]
        previous = -1
        visits = []
        for stop_id, offset in item["events"]:
            positions = [
                s.position for s in variant.stops if s.stop.id == stop_id and s.position > previous
            ]
            if len(positions) != 1:
                raise ValueError("Model stop sequence is inconsistent or ambiguous")
            stamp = departure + timedelta(seconds=offset)
            if stamp < received:
                raise ValueError("Model forecast visit precedes its source time")
            previous = positions[0]
            visits.append(TripVisit(stop_id, previous, stamp, stamp))
        trips[item["key"]] = JourneyTrip(
            item["key"],
            detail.route.id,
            variant.id,
            detail.route.number,
            item["key"],
            received,
            tuple(visits),
            (received,),
        )
    for item in controlled["scenarios"]:
        scenarios.append(
            Scenario(
                item["id"],
                item["title"],
                controlled["data_kind"],
                controlled["origin"],
                controlled["destination"],
                departure,
                tuple(trips[key] for key in item["trip_keys"]),
                item["transfer_buffer_seconds"],
                item["expected"],
                (received,),
            )
        )
    return scenarios, stops, source_manifest
