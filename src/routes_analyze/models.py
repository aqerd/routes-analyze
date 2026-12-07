"""Модели сети не зависят от HTTP, файлов и консольного интерфейса."""

import math
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import Any


class TransportMode(StrEnum):
    BUS = "bus"
    TROLLEYBUS = "trolleybus"
    TRAM = "tram"
    UNKNOWN = "unknown"


def positive_id(value: int) -> None:
    if type(value) is not int or value <= 0:
        raise ValueError("Идентификатор должен быть положительным целым числом")


def validate_coordinates(latitude: float, longitude: float) -> None:
    for value, limit in [(latitude, 90), (longitude, 180)]:
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or not -limit <= value <= limit
        ):
            raise ValueError("Некорректные координаты")


def parse_service_time(value: str) -> int:
    if not isinstance(value, str) or not re.fullmatch(r"\d+:\d{2}:\d{2}", value):
        raise ValueError("Время должно иметь формат HH:MM:SS")
    hours, minutes, seconds = map(int, value.split(":"))
    if minutes > 59 or seconds > 59:
        raise ValueError("Минуты и секунды должны быть в диапазоне 0..59")
    return hours * 3600 + minutes * 60 + seconds


def estimate_arrival(received_at: datetime, seconds: int) -> datetime:
    if received_at.tzinfo is None or received_at.utcoffset() is None:
        raise ValueError("Требуется временная отметка с часовым поясом")
    if type(seconds) is not int or seconds < 0:
        raise ValueError("Прогноз должен содержать неотрицательное число секунд")
    return received_at + timedelta(seconds=seconds)


@dataclass(frozen=True, slots=True)
class Stop:
    id: int
    name: str
    latitude: float
    longitude: float
    description: str = ""

    def __post_init__(self) -> None:
        positive_id(self.id)
        validate_coordinates(self.latitude, self.longitude)
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("Название остановки не может быть пустым")


@dataclass(frozen=True, slots=True)
class GeoPoint:
    latitude: float
    longitude: float

    def __post_init__(self) -> None:
        validate_coordinates(self.latitude, self.longitude)


@dataclass(frozen=True, slots=True)
class RouteSummary:
    id: int
    number: str
    name: str
    mode: TransportMode
    provider_type_id: int
    company: str | None = None


@dataclass(frozen=True, slots=True)
class RouteStop:
    position: int
    stop: Stop


@dataclass(frozen=True, slots=True)
class RouteVariant:
    id: int
    route_id: int
    name: str
    is_main: bool
    stops: tuple[RouteStop, ...]
    geometry: tuple[GeoPoint, ...]


@dataclass(frozen=True, slots=True)
class RouteDetails:
    route: RouteSummary
    variants: tuple[RouteVariant, ...]


@dataclass(frozen=True, slots=True)
class StopArrival:
    stop_id: int
    route_id: int
    variant_id: int
    device_code: str
    arrival_in_seconds: int
    provider_type_id: int
    route_number: str
    destination: str


@dataclass(frozen=True, slots=True)
class VehicleArrival:
    device_code: str
    stop_id: int
    stop_name: str
    latitude: float
    longitude: float
    arrival_in_seconds: int


@dataclass(frozen=True, slots=True)
class ScheduledStopTime:
    stop_id: int
    service_date: date
    route_number: str
    mode: TransportMode
    variant_id: int
    seconds_from_midnight: int
    point_id: int
    schedule_element_id: int
    order: int


@dataclass(frozen=True, slots=True)
class ScheduleBatch:
    schedule_type: str
    points: tuple[ScheduledStopTime, ...]
    intervals: tuple[dict[str, Any], ...]


@dataclass(frozen=True, slots=True)
class TripAssignment:
    id: int
    variant_id: int
    route_id: int
    route_number: str
    starts_at: datetime | None


@dataclass(frozen=True, slots=True)
class VehicleAssignment:
    device_code: str
    current: TripAssignment | None
    next_trip: TripAssignment | None


@dataclass(frozen=True, slots=True)
class Fetched[T]:
    data: T
    command: str
    params: dict[str, Any]
    started_at: datetime
    received_at: datetime
    source: str
    raw: dict[str, Any]
    time_basis: str = "http_response"

    def __post_init__(self) -> None:
        for value in (self.started_at, self.received_at):
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError("Временные отметки должны содержать часовой пояс")
