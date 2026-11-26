from __future__ import annotations

from typing import Dict, List, Type
from batteries.models import BatteryProviderMeta
from batteries.providers.base import BaseBatteryProvider
from batteries.providers.ecoworthy_ble import EcoWorthyBleProvider
from batteries.providers.http_json import HttpJsonBatteryProvider
from batteries.providers.mock_battery import MockBatteryProvider


class BatteryProviderRegistry:
    """Extensible registry mapping provider IDs to BaseBatteryProvider implementations."""

    def __init__(self) -> None:
        self._providers: Dict[str, Type[BaseBatteryProvider]] = {
            "ecoworthy_ble": EcoWorthyBleProvider,
            "http_json": HttpJsonBatteryProvider,
            "mock": MockBatteryProvider,
        }

    def register(self, provider_id: str, cls: Type[BaseBatteryProvider]) -> None:
        """Register a custom or third-party battery monitoring provider."""
        self._providers[provider_id.lower().strip()] = cls

    def get(self, provider_id: str) -> Type[BaseBatteryProvider]:
        key = provider_id.lower().strip()
        if key not in self._providers:
            raise KeyError(
                f"Unknown battery provider '{provider_id}'. Registered providers: {sorted(self._providers.keys())}"
            )
        return self._providers[key]

    def has(self, provider_id: str) -> bool:
        return provider_id.lower().strip() in self._providers

    def list_ids(self) -> List[str]:
        return sorted(self._providers.keys())

    def list_metadata(self) -> List[BatteryProviderMeta]:
        return [self._providers[pid].metadata() for pid in self.list_ids()]

    def metadata_map(self) -> Dict[str, dict]:
        return {pid: self._providers[pid].metadata().model_dump() for pid in self.list_ids()}


BATTERY_PROVIDER_REGISTRY = BatteryProviderRegistry()
