"""Сбор выбранного набора без частичной замены опубликованных данных."""

import time
from collections.abc import Callable, Sequence
from datetime import date, timedelta
from pathlib import Path

from routes_analyze.errors import ConfigurationError, SchemaError
from routes_analyze.models import Fetched, positive_id
from routes_analyze.providers.ekaterinburg import EkaterinburgClient
from routes_analyze.routing.normalization import normalize_trips
from routes_analyze.snapshots import Snapshot, SnapshotStore


class _Batch:
    def __init__(self, pause: Callable[[], None] | None, interval_seconds: float) -> None:
        self.records: list[Fetched] = []
        self.pause = pause if pause is not None else lambda: time.sleep(interval_seconds)

    def receive(self, operation: Callable[[], Fetched]) -> Fetched:
        if self.records:
            self.pause()
        record = operation()
        self.records.append(record)
        return record


def collect(
    client: EkaterinburgClient,
    store: SnapshotStore,
    route_id: int,
    stop_id: int,
    service_date: date,
    *,
    pause: Callable[[], None] | None = None,
    interval_seconds: float = 1.0,
) -> Path:
    positive_id(route_id)
    positive_id(stop_id)
    batch = _Batch(pause, interval_seconds)
    receive = batch.receive

    stops = receive(client.get_stops).data
    routes = receive(client.get_routes).data
    if not any(stop.id == stop_id for stop in stops):
        raise ConfigurationError("Остановки с этим ID нет в каталоге сервиса")
    if not any(route.id == route_id for route in routes):
        raise ConfigurationError("Маршрута с этим ID нет в каталоге сервиса")
    details = receive(lambda: client.get_route(route_id)).data
    if details.route.id != route_id:
        raise SchemaError("Сервис вернул описание другого маршрута")
    if not any(s.stop.id == stop_id for v in details.variants for s in v.stops):
        raise ConfigurationError("Выбранная остановка не входит в варианты этого маршрута")
    receive(lambda: client.get_stop_arrivals(stop_id))
    receive(
        lambda: client.get_schedule(
            stop_id, details.route.number, details.route.provider_type_id, service_date
        )
    )
    return store.publish(
        batch.records,
        {
            "route_detail_ids": [route_id],
            "station_ids": [stop_id],
            "device_codes": [],
            "service_dates": [service_date.isoformat()],
        },
    )


def collect_predictions(
    client: EkaterinburgClient,
    store: SnapshotStore,
    route_ids: Sequence[int],
    stop_ids: Sequence[int],
    *,
    max_vehicles: int = 50,
    interval_seconds: float = 1.0,
    pause: Callable[[], None] | None = None,
    max_context_skew: timedelta = timedelta(seconds=300),
) -> Path:
    """Явный ограниченный сбор; обязательная ошибка не меняет опубликованный latest."""
    if not route_ids or not stop_ids:
        raise ConfigurationError("Укажите хотя бы один --route и --station")
    if type(max_vehicles) is not int or not 1 <= max_vehicles <= 50:
        raise ConfigurationError("Предел машин должен быть целым числом 1..50")
    for identifier in [*route_ids, *stop_ids]:
        try:
            positive_id(identifier)
        except ValueError as exc:
            raise ConfigurationError(str(exc)) from exc
    route_ids = sorted(set(route_ids))
    stop_ids = sorted(set(stop_ids))
    batch = _Batch(pause, interval_seconds)
    stops = batch.receive(client.get_stops).data
    routes = batch.receive(client.get_routes).data
    if not set(route_ids).issubset({r.id for r in routes}):
        raise ConfigurationError("Выбранного ID маршрута нет в каталоге сервиса")
    if not set(stop_ids).issubset({s.id for s in stops}):
        raise ConfigurationError("Выбранного ID остановки нет в каталоге сервиса")
    served_stops = set()
    for route_id in route_ids:
        details = batch.receive(lambda rid=route_id: client.get_route(rid)).data
        if details.route.id != route_id:
            raise SchemaError("Сервис вернул описание другого маршрута")
        served_stops.update(s.stop.id for v in details.variants for s in v.stops)
    if not set(stop_ids).issubset(served_stops):
        raise ConfigurationError("Выбранная остановка не входит в загружаемые маршруты")
    devices = set()
    for stop_id in stop_ids:
        arrivals = batch.receive(lambda sid=stop_id: client.get_stop_arrivals(sid)).data
        # Портал может вернуть группу площадок (например, 513 и 10513).
        # Фактический stationId сохраняется; query sid не подменяет его.
        devices.update(a.device_code for a in arrivals if a.route_id in route_ids)
    if len(devices) > max_vehicles:
        raise ConfigurationError(
            f"Найдено {len(devices)} машин, предел {max_vehicles}. "
            "Сузьте список --route и --station; снимок не опубликован."
        )
    for device in sorted(devices):
        batch.receive(lambda code=device: client.get_vehicle_arrivals(code))
        batch.receive(lambda code=device: client.get_vehicle_assignment(code))
    coverage = {
        "route_detail_ids": route_ids,
        "station_ids": stop_ids,
        "device_codes": sorted(devices),
        "service_dates": [],
        "prediction_collection": True,
    }
    normalize_trips(
        Snapshot(Path(), {"coverage": coverage}, tuple(batch.records)),
        max_context_skew=max_context_skew,
    )
    return store.publish(batch.records, coverage)
