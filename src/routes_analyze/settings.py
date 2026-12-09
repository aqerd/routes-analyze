"""Конфигурация live-режима; для чтения снимка не требуется."""

import math
import os
import ssl
import sys
from dataclasses import dataclass
from datetime import timedelta
from importlib.resources import as_file, files
from urllib.parse import urlsplit

import httpx
import truststore

from routes_analyze.errors import ConfigurationError
from routes_analyze.providers.ekaterinburg import ENDPOINT


def _number(name: str, default: float, *, allow_zero: bool = False) -> float:
    try:
        value = float(os.environ.get(name, str(default)))
    except ValueError:
        raise ConfigurationError(f"{name}: требуется число секунд") from None
    if not math.isfinite(value) or value < 0 or (value == 0 and not allow_zero):
        condition = ">= 0" if allow_zero else "> 0"
        raise ConfigurationError(f"{name}: требуется конечное число секунд {condition}")
    return value


@dataclass(frozen=True, slots=True)
class Settings:
    client_token: str
    api_url: str = ENDPOINT
    connect_timeout_seconds: float = 10.0
    read_timeout_seconds: float = 30.0
    request_interval_seconds: float = 1.0

    @classmethod
    def from_env(cls, *, require_token: bool = True) -> "Settings":
        token = os.environ.get("EKATRANS_CLIENT_TOKEN", "").strip()
        if require_token and not token:
            raise ConfigurationError("Для live-сбора задайте EKATRANS_CLIENT_TOKEN")
        endpoint = os.environ.get("EKATRANS_API_URL", ENDPOINT).strip()
        try:
            parsed = urlsplit(endpoint)
            valid = (
                parsed.scheme == "https"
                and parsed.hostname
                and not parsed.username
                and not parsed.password
                and not parsed.query
                and not parsed.fragment
                and "?" not in endpoint
                and "#" not in endpoint
            )
            _ = parsed.port  # проверяем корректность порта, не выводя адрес
        except ValueError:
            valid = False
        if not valid:
            raise ConfigurationError(
                "EKATRANS_API_URL: требуется HTTPS-адрес без логина, пароля и query/fragment"
            )
        return cls(
            token,
            endpoint,
            _number("EKATRANS_CONNECT_TIMEOUT_SECONDS", 10.0),
            _number("EKATRANS_READ_TIMEOUT_SECONDS", 30.0),
            _number("EKATRANS_REQUEST_INTERVAL_SECONDS", 1.0, allow_zero=True),
        )


def create_http_client(configuration: Settings | None = None) -> httpx.Client:
    configuration = configuration or Settings.from_env(require_token=False)
    context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    # Native trust на macOS/Windows достраивает цепочку самостоятельно.
    # В OpenSSL добавляем intermediate, требуя цепочку до системного корня.
    if sys.platform not in {"darwin", "win32"}:
        context.verify_flags &= ~ssl.VERIFY_X509_PARTIAL_CHAIN
        issuer = files("routes_analyze").joinpath(
            "providers/certs/globalsign-gcc-r46-dv-tls-ca-2025.pem"
        )
        with as_file(issuer) as path:
            context.load_verify_locations(cafile=str(path))
    if ca_file := os.environ.get("SSL_CERT_FILE"):
        context.load_verify_locations(cafile=ca_file)
    return httpx.Client(
        verify=context,
        timeout=httpx.Timeout(
            configuration.read_timeout_seconds,
            connect=configuration.connect_timeout_seconds,
        ),
        follow_redirects=False,
    )


def _duration(name: str, seconds: int, *, allow_zero: bool = False) -> timedelta:
    value = _number(name, seconds, allow_zero=allow_zero)
    try:
        result = timedelta(seconds=value)
    except OverflowError:
        raise ConfigurationError(f"{name}: слишком большое число секунд") from None
    if not allow_zero and result <= timedelta():
        raise ConfigurationError(f"{name}: длительность должна быть не меньше микросекунды")
    return result


@dataclass(frozen=True, slots=True)
class RoutingSettings:
    transfer_buffer: timedelta
    horizon: timedelta
    max_forecast_age: timedelta
    max_context_skew: timedelta
    max_vehicles: int

    @classmethod
    def from_env(cls) -> "RoutingSettings":
        try:
            max_vehicles = int(os.environ.get("ROUTING_MAX_VEHICLES", "50"))
        except ValueError:
            raise ConfigurationError("ROUTING_MAX_VEHICLES: требуется целое число 1..50") from None
        if not 1 <= max_vehicles <= 50:
            raise ConfigurationError("ROUTING_MAX_VEHICLES: требуется целое число 1..50")
        return cls(
            _duration("ROUTING_TRANSFER_BUFFER_SECONDS", 120, allow_zero=True),
            _duration("ROUTING_HORIZON_SECONDS", 10800),
            _duration("ROUTING_MAX_FORECAST_AGE_SECONDS", 120),
            _duration("ROUTING_MAX_CONTEXT_SKEW_SECONDS", 300, allow_zero=True),
            max_vehicles,
        )
