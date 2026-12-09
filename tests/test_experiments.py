import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]


def test_experiment_runner_records_real_and_controlled_results(tmp_path):
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "experiments/run.py"),
            "--output-dir",
            str(tmp_path),
            "--repetitions",
            "3",
            "--warmups",
            "1",
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    saved = json.loads((tmp_path / "results.json").read_text())
    rows = {(r["scenario_id"], r["mode"]): r for r in saved["results"]}
    assert len(rows) == 8
    direct = rows["api_direct", "fastest"]
    assert direct["data_kind"] == "api_historical"
    assert direct["duration_seconds"] == 120.801402
    assert direct["waiting_seconds"] == 23.801402
    assert direct["ride_seconds"] == 97
    fast = rows["controlled_tradeoff", "fastest"]
    fewer = rows["controlled_tradeoff", "min-transfers"]
    assert fast["data_kind"] == "controlled_model"
    assert (fast["duration_seconds"], fast["transfers"]) == (900, 1)
    assert (fewer["duration_seconds"], fewer["transfers"]) == (1500, 0)
    assert [leg["route_number"] for leg in fast["legs"]] == ["84", "043"]
    assert fast["legs"][0]["to_stop_id"] == fast["legs"][1]["from_stop_id"] == 513
    assert fast["waiting_seconds"] + fast["ride_seconds"] + fast["transfer_seconds"] == 900
    assert rows["controlled_transfer", "min-transfers"]["transfers"] == 1
    assert rows["controlled_buffer_240", "fastest"]["transfers"] == 0
    assert len(fast["timing_ns"]) == 3
    assert all(value > 0 for value in fast["timing_ns"])
    assert len(saved["provenance"]["implementation_sha256"]) == 64
    assert "controlled_model" in (tmp_path / "tables.md").read_text()


def test_bad_benchmark_options_do_not_replace_results(tmp_path):
    path = tmp_path / "results.json"
    path.write_text("existing")
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "experiments/run.py"),
            "--output-dir",
            str(tmp_path),
            "--repetitions",
            "0",
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2
    assert "--repetitions" in result.stderr
    assert path.read_text() == "existing"
