"""Текстовое представление найденной поездки."""

from collections.abc import Iterator, Mapping
from datetime import tzinfo

from routes_analyze.models import Stop
from routes_analyze.routing.models import Journey


def journey_lines(journey: Journey, stops: Mapping[int, Stop], zone: tzinfo) -> Iterator[str]:
    for i, leg in enumerate(journey.legs, start=1):
        origin = stops[leg.origin.stop_id]
        destination = stops[leg.destination.stop_id]
        yield (
            f"{i}. Маршрут №{leg.trip.route_number}; машина {leg.trip.device_code}; "
            f"вариант {leg.trip.variant_id}"
        )
        yield (
            f"   {origin.id} {origin.name}: посадка "
            f"{leg.origin.departs_at.astimezone(zone).isoformat()}"
        )
        yield (
            f"   {destination.id} {destination.name}: высадка "
            f"{leg.destination.arrives_at.astimezone(zone).isoformat()}"
        )
        yield f"   Прогноз получен: {leg.trip.received_at.astimezone(zone).isoformat()}"
    yield f"Прибытие: {journey.arrival.astimezone(zone).isoformat()}"
    yield f"Пересадок: {journey.transfers}"
    yield f"Полное время: {journey.duration.total_seconds():.6f} с"
    yield f"В транспорте: {journey.ride_time.total_seconds():.6f} с"
    yield f"Ожидание: {journey.waiting_time.total_seconds():.6f} с"
    yield f"Операции пересадки: {journey.transfer_time.total_seconds():.6f} с"
