from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Dict, List, Tuple
from batteries.models import (
    BatteryHealth,
    BatteryProviderMeta,
    BatteryTelemetry,
    DiscoveredBatteryDevice,
)


class BatteryProviderError(Exception):
    """Base domain exception raised by battery monitoring providers."""

    error_code: str = "battery_provider_error"


class BatteryConnectionError(BatteryProviderError):
    error_code: str = "battery_connection_failed"


class BatteryTimeoutError(BatteryProviderError):
    error_code: str = "battery_timeout"


class BatteryProtocolError(BatteryProviderError):
    error_code: str = "battery_protocol_error"


class BatteryConfigurationError(BatteryProviderError):
    error_code: str = "battery_configuration_error"


class BaseBatteryProvider(ABC):
    """
    Abstract contract for all read-only battery monitoring providers in TerraNode.

    Each vendor/protocol (Eco-Worthy BLE, HTTP/JSON, Victron, JK-BMS, MQTT, Mock)
    implements this interface and registers itself in BatteryProviderRegistry.
    """

    def __init__(self, battery_id: str, config: Dict[str, Any]):
        self.battery_id = battery_id
        self.config: Dict[str, Any] = dict(config or {})

    @classmethod
    @abstractmethod
    def metadata(cls) -> BatteryProviderMeta:
        """Return declarative metadata, capabilities, and UI config schema."""
        raise NotImplementedError

    @classmethod
    def validate_config(cls, config: Dict[str, Any]) -> List[Tuple[str, str, str]]:
        """
        Validate provider-specific configuration dictionary.

        Returns a list of tuples: (field_name, message, level) where level is
        'error', 'warning', or 'info'.
        """
        issues: List[Tuple[str, str, str]] = []
        meta = cls.metadata()
        cfg = config if isinstance(config, dict) else {}
        for field in meta.config_fields:
            val = cfg.get(field.id)
            if field.required and (val is None or str(val).strip() == ""):
                issues.append((field.id, f"Missing required field '{field.label}' ({field.id}).", "error"))
        return issues

    @classmethod
    async def discover(
        cls,
        timeout_s: float = 5.0,
        name_filter: str | None = None,
    ) -> List[DiscoveredBatteryDevice]:
        """Optional active discovery hook (e.g. BLE scan)."""
        raise NotImplementedError(
            f"Provider '{cls.metadata().id}' does not support active device discovery."
        )

    @property
    @abstractmethod
    def is_connected(self) -> bool:
        """Whether the underlying transport currently has an active connection."""
        raise NotImplementedError

    @abstractmethod
    async def connect(self) -> None:
        """Establish connection to the battery or data source."""
        raise NotImplementedError

    @abstractmethod
    async def disconnect(self) -> None:
        """Gracefully close transport resources."""
        raise NotImplementedError

    @abstractmethod
    async def read_telemetry(self) -> BatteryTelemetry:
        """Read and return a normalized BatteryTelemetry snapshot."""
        raise NotImplementedError

    @abstractmethod
    def health(self) -> BatteryHealth:
        """Return non-blocking operational health metrics for this provider."""
        raise NotImplementedError
