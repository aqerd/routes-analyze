"""Проверка контекста машины и привязка прогнозов к вхождениям остановок."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from routes_analyze.errors import ConfigurationError, MissingDataError, SchemaError
from routes_analyze.models import RouteDetails, RouteVariant, VehicleArrival, estimate_arrival
from routes_analyze.providers.decoding import decode_fetched
from routes_analyze.routing.models import JourneyTrip, TripVisit, aware
from routes_analyze.snapshots import Snapshot


@dataclass(frozen=True, slots=True)
class TripSet:
    trips: tuple[JourneyTrip, ...]
    notices: tuple[str, ...]
    forecast_times: tuple[datetime, ...]
    source_times: tuple[datetime, ...]
    approximate_time: bool

    def validate_time(
        self, departure: datetime, *, replay: bool, max_age: timedelta = timedelta(seconds=120)
    ) -> None:
        aware(departure)
        if any(stamp > departure for stamp in self.source_times):
            raise ConfigurationError(
                "Запрос предшествует получению использованных прогнозов или контекста машины. "
                "Для --at выберите время не раньше последнего ответа."
            )
        if not replay and any(departure - stamp > max_age for stamp in self.forecast_times):
            raise MissingDataError(
                "Прогноз устарел для now. Выполните data sync-predictions "
                "или задайте историческое время явно через --at."
            )


def route_details(snapshot: Snapshot) -> tuple[RouteDetails, ...]:
    return tuple(
        decode_fetched(r).data for r in snapshot.records if r.command == "getRouteById.php"
    )


def _positions(variant: RouteVariant, forecasts: Sequence[VehicleArrival]) -> tuple[int, ...]:
    # Держим не более двух путей до каждой позиции: нужен уникальный ответ, а не все варианты.
    paths = {-1: [()]}
    for forecast in forecasts:
        following: dict[int, list[tuple[int, ...]]] = {}
        for occurrence in variant.stops:
            if occurrence.stop.id != forecast.stop_id:
                continue
            options = []
            for previous, prefixes in paths.items():
                if previous < occurrence.position:
                    options.extend(prefix + (occurrence.position,) for prefix in prefixes)
                    if len(options) >= 2:
                        break
            if options:
                following[occurrence.position] = options[:2]
        paths = following
    answers = [path for alternatives in paths.values() for path in alternatives][:2]
    if not answers:
        raise SchemaError("Прогноз машины не соответствует порядку остановок варианта")
    if len(answers) != 1:
        raise SchemaError("Неоднозначное вхождение повторной остановки в прогнозе машины")
    return answers[0]


def normalize_trips(
    snapshot: Snapshot, *, max_context_skew: timedelta = timedelta(seconds=300)
) -> TripSet:
    records = tuple(decode_fetched(r) for r in snapshot.records)
    details = {r.data.route.id: r.data for r in records if r.command == "getRouteById.php"}
    forecasts = [r for r in records if r.command == "getVehicleForecasts.php"]
    if not forecasts:
        if snapshot.manifest.get("coverage", {}).get("prediction_collection") is True:
            station_records = [r for r in records if r.command == "getStationForecasts.php"]
            stamps = tuple(r.received_at for r in station_records)
            if stamps:
                return TripSet(
                    (),
                    ("Для выбранных маршрутов и остановок прогнозов машин нет",),
                    stamps,
                    stamps,
                    any(r.time_basis == "file_saved_approx" for r in station_records),
                )
        raise MissingDataError(
            "В снимке нет прогнозов машин. Выполните data sync-predictions "
            "с выбранными --route и --station или data import-demo."
        )
    trips = []
    notices = []
    source_times = []
    approximate = False
    for forecast in forecasts:
        device = forecast.params["deviceCode"]
        source_times.append(forecast.received_at)
        approximate |= forecast.time_basis == "file_saved_approx"
        if len(forecast.data) < 2:
            notices.append(
                f"Машина {device}: меньше двух прогнозируемых остановок, поездка пропущена"
            )
            continue
        contexts = []
        context_records = []
        context_stops = set()
        external_id = None
        for record in records:
            if record.command == "getVehicleInfo.php" and record.params["deviceCode"] == device:
                assignment = record.data
                if assignment.device_code != device:
                    raise SchemaError("Карточка рейса относится к другой машине")
                if assignment.current is not None:
                    current = assignment.current
                    contexts.append((current.route_id, current.variant_id, current.route_number))
                    context_records.append(record)
                    external_id = current.id
            elif record.command == "getStationForecasts.php":
                for arrival in record.data:
                    if arrival.device_code == device:
                        context_stops.add(arrival.stop_id)
                        contexts.append(
                            (arrival.route_id, arrival.variant_id, arrival.route_number)
                        )
                        context_records.append(record)
        if not contexts or len(set(contexts)) != 1:
            raise SchemaError(
                f"Машина {device}: отсутствует однозначный контекст маршрута и варианта"
            )
        if any(
            abs(r.received_at - forecast.received_at) > max_context_skew for r in context_records
        ):
            raise SchemaError(
                f"Машина {device}: время прогноза и контекста расходится; повторите сбор"
            )
        route_id, variant_id, number = contexts[0]
        if route_id not in details:
            raise MissingDataError(f"Для машины {device} не загружен маршрут ID {route_id}")
        if details[route_id].route.number != number:
            raise SchemaError(f"Машина {device}: номер маршрута не согласуется с его описанием")
        variants = [v for v in details[route_id].variants if v.id == variant_id]
        if len(variants) != 1:
            raise SchemaError(f"Машина {device}: не найден единственный вариант {variant_id}")
        if not context_stops.issubset({s.stop.id for s in variants[0].stops}):
            raise SchemaError(f"Машина {device}: остановка контекста не входит в вариант")
        positions = _positions(variants[0], forecast.data)
        try:
            visits = tuple(
                TripVisit(
                    arrival.stop_id,
                    position,
                    estimate_arrival(forecast.received_at, arrival.arrival_in_seconds),
                    estimate_arrival(forecast.received_at, arrival.arrival_in_seconds),
                )
                for position, arrival in zip(positions, forecast.data, strict=True)
            )
            stamps = tuple(sorted({r.received_at for r in context_records}))
            approximate_trip = forecast.time_basis == "file_saved_approx" or any(
                r.time_basis == "file_saved_approx" for r in context_records
            )
            trips.append(
                JourneyTrip(
                    f"{device}:{external_id or 'prediction'}:{forecast.received_at.isoformat()}",
                    route_id,
                    variant_id,
                    number,
                    device,
                    forecast.received_at,
                    visits,
                    stamps,
                    external_id,
                    approximate_trip,
                )
            )
        except (ValueError, OverflowError) as exc:
            raise SchemaError(f"Машина {device}: некорректное время поездки") from exc
        source_times.extend(stamps)
        approximate |= approximate_trip
    return TripSet(
        tuple(trips),
        tuple(notices),
        tuple(r.received_at for r in forecasts),
        tuple(sorted(set(source_times))),
        approximate,
    )
