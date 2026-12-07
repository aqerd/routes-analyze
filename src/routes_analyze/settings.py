"""Конфигурация live-режима; для чтения снимка не требуется."""

import os
import ssl
import sys
from dataclasses import dataclass
from importlib.resources import as_file, files

import httpx
import truststore

from routes_analyze.errors import ConfigurationError


@dataclass(frozen=True, slots=True)
class Settings:
    client_token: str

    @classmethod
    def from_env(cls) -> "Settings":
        token = os.environ.get("EKATRANS_CLIENT_TOKEN", "").strip()
        if not token:
            raise ConfigurationError("Для live-сбора задайте EKATRANS_CLIENT_TOKEN")
        return cls(token)


def create_http_client() -> httpx.Client:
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
        timeout=httpx.Timeout(30.0, connect=10.0),
        follow_redirects=False,
    )
