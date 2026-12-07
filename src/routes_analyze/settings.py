"""Конфигурация live-режима; для чтения снимка не требуется."""

import os
from dataclasses import dataclass

import httpx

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
    return httpx.Client(timeout=httpx.Timeout(30.0, connect=10.0), follow_redirects=False)
