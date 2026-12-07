"""Явное преобразование формата городского портала в модели приложения."""

from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any

from routes_analyze.errors import SchemaError
from routes_analyze.models import (
    Fetched,
    GeoPoint,
    RouteDetails,
    RouteStop,
    RouteSummary,
    RouteVariant,
    ScheduleBatch,
    ScheduledStopTime,
    Stop,
    StopArrival,
    TransportMode,
    TripAssignment,
    VehicleArrival,
    VehicleAssignment,
    parse_service_time,
)

MODES = {1: TransportMode.BUS, 2: TransportMode.TROLLEYBUS, 4: TransportMode.TRAM}
PROVIDER_TYPES = {"А": 1, "Т": 2, "Тб": 2, "Тр": 4, "Тм": 4}


def obj(value: Any, path: str) -> dict:
    if not isinstance(value, dict):
        raise SchemaError(f"{path}: ожидается объект")
    return value


def sequence(value: Any, path: str) -> list:
    if not isinstance(value, list):
        raise SchemaError(f"{path}: ожидается список")
    return value


def text(value: Any, path: str, *, empty: bool = False) -> str:
    if not isinstance(value, str) or (not empty and not value.strip()):
        raise SchemaError(f"{path}: ожидается строка")
    return value


def integer(value: Any, path: str, *, minimum: int = 1) -> int:
    if type(value) is not int or value < minimum:
        raise SchemaError(f"{path}: ожидается целое число >= {minimum}")
    return value


def boolean(value: Any, path: str) -> bool:
    if type(value) is not bool:
        raise SchemaError(f"{path}: ожидается логическое значение")
    return value


def point(value: Any, path: str) -> GeoPoint:
    data = obj(value, path)
    try:
        return GeoPoint(data.get("lat"), data.get("lng"))
    except ValueError as exc:
        raise SchemaError(f"{path}: некорректные координаты") from exc


def stop(value: Any, path: str) -> Stop:
    data = obj(value, path)
    coordinates = point(data, path)
    return Stop(
        integer(data.get("id"), path + ".id"),
        text(data.get("name"), path + ".name"),
        coordinates.latitude,
        coordinates.longitude,
        text(data.get("description", ""), path + ".description", empty=True),
    )


def route_summary(value: Any, path: str) -> RouteSummary:
    data = obj(value, path)
    if "routeTypeId" in data:
        type_id = integer(data["routeTypeId"], path + ".routeTypeId", minimum=0)
    else:
        type_id = PROVIDER_TYPES.get(text(data.get("type"), path + ".type"), 0)
    company = data.get("companyName")
    return RouteSummary(
        integer(data.get("id"), path + ".id"),
        text(data.get("number"), path + ".number"),
        text(data.get("name"), path + ".name"),
        MODES.get(type_id, TransportMode.UNKNOWN),
        type_id,
        None if company is None else text(company, path + ".companyName", empty=True),
    )


def route_details(value: Any) -> RouteDetails:
    data = obj(value, "data")
    summary = route_summary(data, "data")
    variants = []
    for i, item in enumerate(sequence(data.get("subroutes"), "data.subroutes")):
        path = f"data.subroutes[{i}]"
        item = obj(item, path)
        variants.append(
            RouteVariant(
                integer(item.get("id"), path + ".id"),
                summary.id,
                text(item.get("name"), path + ".name"),
                boolean(item.get("isMain"), path + ".isMain"),
                tuple(
                    RouteStop(j, stop(s, f"{path}.stations[{j}]"))
                    for j, s in enumerate(sequence(item.get("stations"), path + ".stations"))
                ),
                tuple(
                    point(p, f"{path}.points[{j}]")
                    for j, p in enumerate(sequence(item.get("points"), path + ".points"))
                ),
            )
        )
    return RouteDetails(summary, tuple(variants))


def stop_arrival(value: Any, path: str) -> StopArrival:
    item = obj(value, path)
    return StopArrival(
        integer(item.get("stationId"), path + ".stationId"),
        integer(item.get("routeId"), path + ".routeId"),
        integer(item.get("subrouteId"), path + ".subrouteId"),
        text(item.get("deviceCode"), path + ".deviceCode"),
        integer(item.get("arrivalTimeInSec"), path + ".arrivalTimeInSec", minimum=0),
        integer(item.get("typeId"), path + ".typeId", minimum=0),
        text(item.get("routeNumber"), path + ".routeNumber"),
        text(item.get("whereGo", ""), path + ".whereGo", empty=True),
    )


def vehicle_arrival(value: Any, path: str, device_code: str) -> VehicleArrival:
    item = obj(value, path)
    coordinates = point(item, path)
    return VehicleArrival(
        device_code,
        integer(item.get("stid"), path + ".stid"),
        text(item.get("stname"), path + ".stname"),
        coordinates.latitude,
        coordinates.longitude,
        integer(item.get("arrt"), path + ".arrt", minimum=0),
    )


def schedule(value: Any, params: dict) -> ScheduleBatch:
    data = obj(value, "data")
    points = []
    for i, item in enumerate(sequence(data.get("points"), "data.points")):
        path = f"data.points[{i}]"
        item = obj(item, path)
        subroute = obj(item.get("subroute"), path + ".subroute")
        try:
            seconds = parse_service_time(item.get("time"))
        except ValueError as exc:
            raise SchemaError(f"{path}.time: некорректное время обслуживания") from exc
        points.append(
            ScheduledStopTime(
                integer(item.get("stationId"), path + ".stationId"),
                date.fromisoformat(params["date"]),
                params["rnum"],
                MODES.get(PROVIDER_TYPES.get(params["rtype"]), TransportMode.UNKNOWN),
                integer(subroute.get("id"), path + ".subroute.id"),
                seconds,
                integer(item.get("id"), path + ".id"),
                integer(item.get("scheduleElementId"), path + ".scheduleElementId"),
                integer(item.get("ord"), path + ".ord", minimum=0),
            )
        )
    intervals = tuple(
        obj(item, f"data.intervals[{i}]")
        for i, item in enumerate(sequence(data.get("intervals"), "data.intervals"))
    )
    return ScheduleBatch(
        text(data.get("type"), "data.type"),
        tuple(sorted(points, key=lambda p: p.seconds_from_midnight)),
        intervals,
    )


def trip(value: Any, path: str) -> TripAssignment | None:
    if value is None:
        return None
    data = obj(value, path)
    subroute = obj(data.get("subroute"), path + ".subroute")
    route = obj(subroute.get("route"), path + ".subroute.route")
    stamp = data.get("startTimeUtc")
    try:
        starts = (
            None
            if stamp is None
            else datetime.fromtimestamp(integer(stamp, path + ".startTimeUtc"), UTC)
        )
    except (ValueError, OverflowError, OSError) as exc:
        raise SchemaError(f"{path}.startTimeUtc: некорректная дата") from exc
    return TripAssignment(
        integer(data.get("id"), path + ".id"),
        integer(subroute.get("id"), path + ".subroute.id"),
        integer(route.get("id"), path + ".subroute.route.id"),
        text(route.get("number"), path + ".subroute.route.number"),
        starts,
    )


def decode_data(command: str, value: Any, params: dict) -> Any:
    if command == "getRouteById.php":
        return route_details(value)
    if command == "getStationSchedulesFull.php":
        return schedule(value, params)
    if command == "getVehicleInfo.php":
        data = obj(value, "data")
        order = obj(data.get("order") or {}, "data.order")
        return VehicleAssignment(
            text(data.get("deviceCode"), "data.deviceCode"),
            trip(order.get("currentTrip"), "data.order.currentTrip"),
            trip(order.get("nextTrip"), "data.order.nextTrip"),
        )
    parsers = {
        "getStations.php": stop,
        "getRoutes.php": route_summary,
        "getStationForecasts.php": stop_arrival,
        "getVehicleForecasts.php": lambda v, p: vehicle_arrival(v, p, params["deviceCode"]),
    }
    if command not in parsers:
        raise SchemaError("Неизвестная команда данных")
    return tuple(
        parsers[command](item, f"data[{i}]")
        for i, item in enumerate(sequence(value, "data"))
    )


def decode_fetched(record: Fetched) -> Fetched:
    return replace(record, data=decode_data(record.command, record.raw.get("data"), record.params))
