"""Неизменяемые поездки и результат поиска, без зависимости от NetworkX."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from itertools import pairwise

from routes_analyze.models import positive_id


def aware(stamp: datetime) -> None:
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError("Время поездки должно содержать часовой пояс")


class SearchMode(StrEnum):
    FASTEST = "fastest"
    MIN_TRANSFERS = "min-transfers"


@dataclass(frozen=True, slots=True)
class TripVisit:
    stop_id: int
    position: int
    arrives_at: datetime
    departs_at: datetime

    def __post_init__(self) -> None:
        positive_id(self.stop_id)
        if type(self.position) is not int or self.position < 0:
            raise ValueError("Позиция остановки должна быть неотрицательным целым числом")
        aware(self.arrives_at)
        aware(self.departs_at)
        if self.departs_at < self.arrives_at:
            raise ValueError("Отправление предшествует прибытию")


@dataclass(frozen=True, slots=True)
class JourneyTrip:
    key: str
    route_id: int
    variant_id: int
    route_number: str
    device_code: str
    received_at: datetime
    visits: tuple[TripVisit, ...]
    context_times: tuple[datetime, ...] = ()
    external_trip_id: int | None = None
    approximate_time: bool = False

    def __post_init__(self) -> None:
        positive_id(self.route_id)
        positive_id(self.variant_id)
        if not all(
            isinstance(s, str) and s.strip()
            for s in (
                self.key,
                self.route_number,
                self.device_code,
            )
        ):
            raise ValueError("Поездка должна содержать ключ, номер маршрута и ID машины")
        aware(self.received_at)
        for stamp in self.context_times:
            aware(stamp)
        for first, second in pairwise(self.visits):
            if second.position <= first.position:
                raise ValueError("Позиции остановок поездки должны возрастать")
            if second.arrives_at < first.departs_at:
                raise ValueError("Время поездки движется назад")


@dataclass(frozen=True, slots=True)
class JourneyLeg:
    trip: JourneyTrip
    origin: TripVisit
    destination: TripVisit

    @property
    def duration(self) -> timedelta:
        return self.destination.arrives_at - self.origin.departs_at


@dataclass(frozen=True, slots=True)
class Journey:
    departure: datetime
    arrival: datetime
    legs: tuple[JourneyLeg, ...]
    transfer_time: timedelta = timedelta()

    @property
    def transfers(self) -> int:
        return max(len(self.legs) - 1, 0)

    @property
    def duration(self) -> timedelta:
        return self.arrival - self.departure

    @property
    def ride_time(self) -> timedelta:
        return sum((leg.duration for leg in self.legs), timedelta())

    @property
    def waiting_time(self) -> timedelta:
        return self.duration - self.ride_time - self.transfer_time
