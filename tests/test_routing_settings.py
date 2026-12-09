from datetime import timedelta

import pytest

from routes_analyze.errors import ConfigurationError


@pytest.mark.parametrize(
    "name,value",
    [
        ("ROUTING_TRANSFER_BUFFER_SECONDS", "-1"),
        ("ROUTING_HORIZON_SECONDS", "0"),
        ("ROUTING_MAX_FORECAST_AGE_SECONDS", "nan"),
        ("ROUTING_MAX_CONTEXT_SKEW_SECONDS", "inf"),
        ("ROUTING_HORIZON_SECONDS", "1e30"),
        ("ROUTING_MAX_VEHICLES", "0"),
        ("ROUTING_MAX_VEHICLES", "51"),
        ("ROUTING_MAX_VEHICLES", "1.5"),
    ],
)
def test_invalid_routing_configuration_is_reported(name, value, monkeypatch):
    from routes_analyze.settings import RoutingSettings

    monkeypatch.setenv(name, value)
    with pytest.raises(ConfigurationError):
        RoutingSettings.from_env()


def test_routing_configuration_controls_limits(monkeypatch):
    from routes_analyze.settings import RoutingSettings

    monkeypatch.setenv("ROUTING_TRANSFER_BUFFER_SECONDS", "0")
    monkeypatch.setenv("ROUTING_HORIZON_SECONDS", "600")
    monkeypatch.setenv("ROUTING_MAX_VEHICLES", "2")
    result = RoutingSettings.from_env()
    assert result.transfer_buffer == timedelta()
    assert result.horizon == timedelta(seconds=600)
    assert result.max_vehicles == 2
