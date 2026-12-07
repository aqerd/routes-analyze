"""Синхронный клиент программного интерфейса городского портала."""

import json
import secrets
from collections.abc import Callable
from datetime import UTC, date, datetime

import httpx

from routes_analyze.errors import ConfigurationError, ProviderError, SchemaError, TransportError
from routes_analyze.models import Fetched, positive_id
from routes_analyze.providers.decoding import decode_fetched, obj, text

ENDPOINT = "https://xn--80axnakf7a.xn--80acgfbsl1azdqr.xn--p1ai/php/apiRequest.php"
REGION_ID = 66002


class EkaterinburgClient:
    def __init__(
        self,
        http: httpx.Client,
        token: str,
        *,
        endpoint: str = ENDPOINT,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if not token.strip():
            raise ConfigurationError("Для live-сбора задайте EKATRANS_CLIENT_TOKEN")
        self.http = http
        self._token = token
        self.endpoint = endpoint
        self.clock = clock
        self._uid = secrets.randbelow(900_000_000_000) + 100_000_000_000

    def _safe(self, value: object) -> str:
        return str(value).replace(self._token, "[скрыто]")[:180]

    def _request(self, command: str, params: dict) -> Fetched:
        payload = {
            "t": self._token,
            "ct": 26,
            "cd": command,
            "reg": REGION_ID,
            "w": -1,
            "data": {"wuid": self._uid, **params},
        }
        started = self.clock()
        try:
            response = self.http.post(
                self.endpoint + "?" + command,
                content=json.dumps(payload, ensure_ascii=False).encode(),
                headers={"Content-Type": "text/plain;charset=UTF-8"},
            )
        except httpx.RequestError as exc:
            raise TransportError(f"{command}: ошибка соединения или тайм-аут") from exc
        received = self.clock()
        if response.status_code == 429:
            retry_after = self._safe(response.headers.get("Retry-After", "не указан"))
            raise ProviderError(f"{command}: HTTP 429; Retry-After: {retry_after}")
        if not 200 <= response.status_code < 300:
            raise ProviderError(f"{command}: HTTP {response.status_code}")
        try:
            envelope = obj(response.json(), "response")
        except (ValueError, SchemaError) as exc:
            raise SchemaError(f"{command}: ответ не является объектом JSON") from exc
        if envelope.get("r") != "ok":
            reason = self._safe(envelope.get("reason") or "неизвестная ошибка")
            raise ProviderError(f"{command}: {reason}")
        try:
            return decode_fetched(
                Fetched(
                    envelope.get("data"),
                    command,
                    params,
                    started,
                    received,
                    self.endpoint,
                    envelope,
                )
            )
        except SchemaError as exc:
            raise SchemaError(f"{command}: {exc}") from exc

    def get_stops(self) -> Fetched:
        return self._request("getStations.php", {})

    def get_routes(self) -> Fetched:
        return self._request("getRoutes.php", {})

    def get_route(self, route_id: int) -> Fetched:
        positive_id(route_id)
        return self._request("getRouteById.php", {"id": route_id})

    def get_stop_arrivals(self, stop_id: int) -> Fetched:
        positive_id(stop_id)
        return self._request("getStationForecasts.php", {"sid": stop_id})

    def get_vehicle_arrivals(self, device_code: str) -> Fetched:
        text(device_code, "deviceCode")
        return self._request("getVehicleForecasts.php", {"deviceCode": device_code})

    def get_schedule(
        self, stop_id: int, route_number: str, provider_type_id: int, service_date: date
    ) -> Fetched:
        positive_id(stop_id)
        text(route_number, "routeNumber")
        types = {1: "А", 2: "Т", 4: "Тр"}
        if provider_type_id not in types:
            raise ConfigurationError("Расписание неизвестного вида транспорта не поддерживается")
        return self._request(
            "getStationSchedulesFull.php",
            {
                "sid": stop_id,
                "rnum": route_number,
                "rtype": types[provider_type_id],
                "date": service_date.isoformat(),
            },
        )

    def get_vehicle_assignment(self, device_code: str) -> Fetched:
        text(device_code, "deviceCode")
        return self._request("getVehicleInfo.php", {"deviceCode": device_code})
