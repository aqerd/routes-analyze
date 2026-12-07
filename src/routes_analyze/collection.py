"""Сбор выбранного набора без частичной замены опубликованных данных."""

import time
from collections.abc import Callable
from datetime import date
from pathlib import Path

from routes_analyze.errors import ConfigurationError, SchemaError
from routes_analyze.models import Fetched, positive_id
from routes_analyze.providers.ekaterinburg import EkaterinburgClient
from routes_analyze.snapshots import SnapshotStore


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
    records: list[Fetched] = []

    def receive(operation: Callable[[], Fetched]) -> Fetched:
        if records:
            if pause is None:
                time.sleep(interval_seconds)
            else:
                pause()
        record = operation()
        records.append(record)
        return record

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
        records,
        {
            "route_detail_ids": [route_id],
            "station_ids": [stop_id],
            "device_codes": [],
            "service_dates": [service_date.isoformat()],
        },
    )
