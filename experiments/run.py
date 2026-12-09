"""Reproduce routing experiments without network access or changes to user snapshots."""

import argparse
import hashlib
import json
import os
import platform
import statistics
import sys
from datetime import UTC, datetime, timedelta
from importlib.metadata import version
from importlib.resources import files
from pathlib import Path
from time import perf_counter_ns
from zoneinfo import ZoneInfo

from reporting import tables_markdown
from scenarios import INPUT, Scenario, load_scenarios

from routes_analyze.routing.models import Journey, SearchMode
from routes_analyze.routing.search import _event_graph, find_journey

ROOT = Path(__file__).resolve().parents[1]
CITY_TIME = ZoneInfo("Asia/Yekaterinburg")


def digest_paths(paths: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(path.relative_to(ROOT).as_posix().encode() + b"\0")
        digest.update(path.read_bytes() + b"\0")
    return digest.hexdigest()


def summarize(journey: Journey | None, stops: dict) -> dict:
    if journey is None:
        return {"found": False}
    if journey.duration != journey.ride_time + journey.waiting_time + journey.transfer_time:
        raise ValueError("Journey time does not reconcile")
    if journey.waiting_time < timedelta():
        raise ValueError("Negative waiting time")
    return {
        "found": True,
        "arrival": journey.arrival.astimezone(CITY_TIME).isoformat(),
        "duration_seconds": journey.duration.total_seconds(),
        "ride_seconds": journey.ride_time.total_seconds(),
        "waiting_seconds": journey.waiting_time.total_seconds(),
        "transfer_seconds": journey.transfer_time.total_seconds(),
        "transfers": journey.transfers,
        "legs": [
            {
                "trip_key": leg.trip.key,
                "device_code": leg.trip.device_code,
                "route_id": leg.trip.route_id,
                "route_number": leg.trip.route_number,
                "variant_id": leg.trip.variant_id,
                "from_stop_id": leg.origin.stop_id,
                "from_stop_name": stops[leg.origin.stop_id].name,
                "to_stop_id": leg.destination.stop_id,
                "to_stop_name": stops[leg.destination.stop_id].name,
                "departure": leg.origin.departs_at.astimezone(CITY_TIME).isoformat(),
                "arrival": leg.destination.arrives_at.astimezone(CITY_TIME).isoformat(),
                "forecast_received_at": leg.trip.received_at.isoformat(),
            }
            for leg in journey.legs
        ],
    }


def run_scenario(scenario: Scenario, stops: dict, repetitions: int, warmups: int) -> list[dict]:
    kwargs = {
        "transfer_buffer": timedelta(seconds=scenario.buffer_seconds),
        "horizon": timedelta(seconds=scenario.horizon_seconds),
    }

    def search(mode: SearchMode) -> Journey | None:
        return find_journey(
            scenario.trips,
            scenario.origin,
            scenario.destination,
            scenario.departure,
            mode=mode,
            **kwargs,
        )

    reference = {mode: search(mode) for mode in SearchMode}
    results = {mode: summarize(journey, stops) for mode, journey in reference.items()}
    for mode, metrics in results.items():
        for key, expected in scenario.expected[mode.value].items():
            if metrics.get(key) != expected:
                raise ValueError(f"{scenario.id}/{mode.value}: {key} != {expected}")
        for first, second in zip(reference[mode].legs, reference[mode].legs[1:], strict=False):
            if (
                first.destination.stop_id != second.origin.stop_id
                or second.origin.departs_at - first.destination.arrives_at
                < kwargs["transfer_buffer"]
            ):
                raise ValueError("Invalid transfer in experiment result")
    for _ in range(warmups):
        for mode in SearchMode:
            search(mode)
    timings = {mode: [] for mode in SearchMode}
    for i in range(repetitions):
        order = list(SearchMode)
        if i % 2:
            order.reverse()
        for mode in order:
            start = perf_counter_ns()
            journey = search(mode)
            elapsed = perf_counter_ns() - start
            if journey != reference[mode]:
                raise ValueError("Non-reproducible routing result")
            timings[mode].append(elapsed)
    graph = _event_graph(
        scenario.trips,
        scenario.origin,
        scenario.destination,
        scenario.departure,
        scenario.departure + kwargs["horizon"],
        kwargs["transfer_buffer"],
    )
    rows = []
    for mode in SearchMode:
        samples = timings[mode]
        quartiles = statistics.quantiles(samples, n=4, method="inclusive")
        rows.append(
            {
                "scenario_id": scenario.id,
                "scenario_title": scenario.title,
                "data_kind": scenario.data_kind,
                "mode": mode.value,
                "from_stop_id": scenario.origin,
                "from_stop_name": stops[scenario.origin].name,
                "to_stop_id": scenario.destination,
                "to_stop_name": stops[scenario.destination].name,
                "departure": scenario.departure.isoformat(),
                "source_times": [stamp.isoformat() for stamp in scenario.source_times],
                "approximate_source_time": scenario.approximate_time,
                "buffer_seconds": scenario.buffer_seconds,
                "horizon_seconds": scenario.horizon_seconds,
                "graph": {
                    "trips": len(scenario.trips),
                    "visits": sum(len(t.visits) for t in scenario.trips),
                    "vertices": len(graph),
                    "edges": graph.number_of_edges(),
                },
                **results[mode],
                "timing_ns": samples,
                "timing_summary_ms": {
                    "median": statistics.median(samples) / 1e6,
                    "q1": quartiles[0] / 1e6,
                    "q3": quartiles[2] / 1e6,
                },
            }
        )
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(os.environ.get("EXPERIMENT_OUTPUT_DIR", "experiments/results")),
    )
    parser.add_argument(
        "--repetitions", type=int, default=os.environ.get("EXPERIMENT_REPETITIONS", "31")
    )
    parser.add_argument("--warmups", type=int, default=os.environ.get("EXPERIMENT_WARMUPS", "3"))
    args = parser.parse_args()
    if args.repetitions < 3:
        parser.error("--repetitions must be >= 3")
    if args.warmups < 0:
        parser.error("--warmups must be >= 0")
    scenarios, stops, source_manifest = load_scenarios()
    document = {
        "schema_version": 1,
        "generated_at": datetime.now(UTC).isoformat(),
        "protocol": {
            "repetitions": args.repetitions,
            "warmups": args.warmups,
            "timing_scope": "find_journey: event graph construction + Dijkstra",
            "mode_order": "alternating",
            "network_access": False,
        },
        "environment": {
            "python": platform.python_version(),
            "platform": platform.system(),
            "machine": platform.machine(),
            "logical_cpus": os.cpu_count(),
            "networkx": version("networkx"),
            "routes_analyze": version("routes-analyze"),
        },
        "provenance": {
            "implementation_sha256": digest_paths(
                [*ROOT.glob("src/**/*.py"), ROOT / "pyproject.toml", ROOT / "uv.lock"]
            ),
            "experiment_code_sha256": digest_paths(list(Path(__file__).parent.glob("*.py"))),
            "controlled_input_sha256": hashlib.sha256(INPUT.read_bytes()).hexdigest(),
            "demo_manifest_sha256": hashlib.sha256(
                files("routes_analyze").joinpath("demo_data/manifest.json").read_bytes()
            ).hexdigest(),
            "source_records": source_manifest["records"],
        },
        "results": [
            row
            for scenario in scenarios
            for row in run_scenario(scenario, stops, args.repetitions, args.warmups)
        ],
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "results.json").write_text(
        json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (args.output_dir / "tables.md").write_text(tables_markdown(document), encoding="utf-8")
    print(f"Saved {len(document['results'])} results to {args.output_dir}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ValueError as exc:
        print(f"Experiment error: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
