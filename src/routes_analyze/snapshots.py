"""Проверяемые снимки: исходные ответы, времена и атомарный latest."""

import hashlib
import json
import os
import re
import shutil
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.resources import as_file, files
from pathlib import Path
from typing import Any
from uuid import uuid4

from routes_analyze.errors import MissingDataError, SchemaError, SnapshotError
from routes_analyze.models import Fetched
from routes_analyze.providers.decoding import decode_fetched
from routes_analyze.providers.ekaterinburg import REGION_ID

SCHEMA_VERSION = 1
PRIVATE_KEYS = {"t", "token", "client_token", "wuid", "authorization"}


def _check_params(value: Any) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if not isinstance(key, str) or key.lower() in PRIVATE_KEYS:
                raise SnapshotError("Параметры снимка содержат служебные значения доступа")
            _check_params(child)
    elif isinstance(value, list):
        for child in value:
            _check_params(child)


def _relative_file(root: Path, name: str) -> Path:
    if not isinstance(name, str) or Path(name).is_absolute():
        raise SnapshotError("Некорректный путь в снимке")
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()) or path == root.resolve():
        raise SnapshotError("Путь выходит за каталог снимка")
    return path


def _stamp(value: Any) -> datetime:
    if not isinstance(value, str):
        raise SnapshotError("В снимке отсутствует временная отметка")
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise SnapshotError("Временная отметка снимка не содержит часовой пояс")
    return stamp.astimezone(UTC)


def _validate_coverage(coverage: dict, records: Sequence[Fetched]) -> None:
    requirements = [
        ("route_detail_ids", {"getRouteById.php"}, "id", int),
        ("station_ids", {"getStationForecasts.php"}, "sid", int),
        ("device_codes", {"getVehicleForecasts.php", "getVehicleInfo.php"}, "deviceCode", str),
        ("service_dates", {"getStationSchedulesFull.php"}, "date", str),
    ]
    for field, commands, parameter, value_type in requirements:
        declared = coverage.get(field, [])
        if not isinstance(declared, list) or any(
            type(value) is not value_type or not value or (value_type is int and value < 1)
            for value in declared
        ):
            raise SnapshotError(f"Некорректное покрытие: {field}")
        actual = {r.params.get(parameter) for r in records if r.command in commands}
        if not set(declared).issubset(actual):
            raise SnapshotError(f"Снимок не содержит ответов для заявленного покрытия: {field}")


@dataclass(frozen=True)
class Snapshot:
    path: Path
    manifest: dict
    records: tuple[Fetched, ...]

    def fetch(self, command: str, params: dict) -> Fetched:
        for record in self.records:
            if record.command == command and record.params == params:
                return record
        raise MissingDataError(
            f"В снимке нет данных {command} для выбранных параметров. "
            "Загрузите их явно командой data sync."
        )


def _read_snapshot(folder: Path) -> Snapshot:
    try:
        manifest = json.loads((folder / "manifest.json").read_bytes())
        if (
            not isinstance(manifest, dict)
            or type(manifest.get("schema_version")) is not int
            or manifest["schema_version"] != SCHEMA_VERSION
            or manifest.get("region_id") != REGION_ID
            or not isinstance(manifest.get("coverage"), dict)
            or not isinstance(manifest.get("records"), list)
            or not manifest["records"]
        ):
            raise SnapshotError("Неподдерживаемая структура, версия или регион снимка")
        records = []
        identities = set()
        for item in manifest["records"]:
            if not isinstance(item, dict) or not isinstance(item.get("params"), dict):
                raise SnapshotError("Некорректная запись manifest")
            _check_params(item["params"])
            content = _relative_file(folder, item["file"]).read_bytes()
            if (
                len(content) != item["bytes"]
                or hashlib.sha256(content).hexdigest() != item["sha256"]
            ):
                raise SnapshotError("Контрольная сумма или размер ответа не совпадает")
            envelope = json.loads(content)
            if not isinstance(envelope, dict) or envelope.get("r") != "ok":
                raise SnapshotError("Снимок содержит неуспешный ответ API")
            if item["time_basis"] not in {"http_response", "file_saved_approx"}:
                raise SnapshotError("Неизвестная временная основа снимка")
            identity = (item["command"], json.dumps(item["params"], sort_keys=True))
            if identity in identities:
                raise SnapshotError("Дублирующаяся команда с одинаковыми параметрами")
            identities.add(identity)
            fetched = Fetched(
                envelope.get("data"),
                item["command"],
                item["params"],
                _stamp(item["started_at"]),
                _stamp(item["received_at"]),
                item["source"],
                envelope,
                item["time_basis"],
            )
            decode_fetched(fetched)  # проверяем схему даже ещё не просмотренных записей
            records.append(fetched)
        _validate_coverage(manifest["coverage"], records)
        return Snapshot(folder, manifest, tuple(records))
    except (OSError, ValueError, OverflowError, KeyError, TypeError, SchemaError) as exc:
        raise SnapshotError("Снимок повреждён, неполон или не соответствует схеме данных") from exc


class SnapshotStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    def load(self) -> Snapshot:
        try:
            name = (self.root / "latest").read_text(encoding="utf-8").strip()
        except FileNotFoundError as exc:
            raise MissingDataError(
                "Нет снимка данных. Выполните data import-demo или data sync."
            ) from exc
        except (OSError, UnicodeError) as exc:
            raise SnapshotError("Не удалось прочитать указатель latest") from exc
        if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
            raise SnapshotError("Некорректный указатель latest")
        return _read_snapshot(_relative_file(self.root / "snapshots", name))

    def publish(self, records: Sequence[Fetched], coverage: dict) -> Path:
        pending = None
        pointer = None
        try:
            if not records:
                raise SnapshotError("Нельзя публиковать пустой набор ответов")
            for record in records:
                _check_params(record.params)
                if record.raw.get("r") != "ok":
                    raise SnapshotError("Нельзя сохранять неуспешный ответ API")
                decode_fetched(record)
            snapshots = self.root / "snapshots"
            snapshots.mkdir(parents=True, exist_ok=True)
            batch_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ_") + uuid4().hex
            pending = Path(tempfile.mkdtemp(prefix=".pending-", dir=snapshots))
            (pending / "responses").mkdir()
            metadata = []
            for i, record in enumerate(records):
                name = f"responses/{i:04d}.json"
                content = json.dumps(record.raw, ensure_ascii=False).encode()
                (pending / name).write_bytes(content)
                metadata.append(
                    {
                        "command": record.command,
                        "params": record.params,
                        "started_at": record.started_at.astimezone(UTC).isoformat(),
                        "received_at": record.received_at.astimezone(UTC).isoformat(),
                        "source": record.source,
                        "time_basis": record.time_basis,
                        "file": name,
                        "sha256": hashlib.sha256(content).hexdigest(),
                        "bytes": len(content),
                    }
                )
            manifest = {
                "schema_version": SCHEMA_VERSION,
                "region_id": REGION_ID,
                "batch_id": batch_id,
                "created_at": datetime.now(UTC).isoformat(),
                "coverage": coverage,
                "records": metadata,
            }
            (pending / "manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            _read_snapshot(pending)
            final = snapshots / batch_id
            pending.rename(final)
            pointer = self.root / (".latest-" + uuid4().hex)
            pointer.write_text(batch_id, encoding="utf-8")
            os.replace(pointer, self.root / "latest")
            return final
        except (OSError, ValueError, TypeError, SchemaError) as exc:
            raise SnapshotError(
                "Не удалось сохранить снимок; предыдущий latest не заменён"
            ) from exc
        finally:
            if pending is not None and pending.exists():
                shutil.rmtree(pending)
            if pointer is not None and pointer.exists():
                pointer.unlink()


def import_demo(store: SnapshotStore) -> Path:
    resource = files("routes_analyze").joinpath("demo_data")
    with as_file(resource) as folder:
        snapshot = _read_snapshot(folder)
        return store.publish(snapshot.records, snapshot.manifest["coverage"])
