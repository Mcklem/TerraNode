"""
BatteryManager: orchestrates configured read-only battery monitoring providers,
independent non-blocking polling loops with progressive backoff, EventBus telemetry
bridging for RuleEngine/StorageManager, and health diagnostics.
"""

from __future__ import annotations

import asyncio
import time
from contextlib import suppress
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from batteries.models import (
    BatteryHealth,
    BatterySnapshot,
    BatteryStatus,
    BatteryTelemetry,
    DiscoveredBatteryDevice,
)
from batteries.providers.base import (
    BaseBatteryProvider,
    BatteryConfigurationError,
    BatteryProviderError,
)
from batteries.registry import BATTERY_PROVIDER_REGISTRY, BatteryProviderRegistry
from core.event_bus import EventBus
from utils.logging import get_logger


def telemetry_to_rule_payload(
    battery_id: str,
    provider_id: str,
    telemetry: BatteryTelemetry,
    timestamp: float,
) -> Dict[str, Any]:
    """
    Build a flat RuleEngine- and StorageManager-compatible payload for `device.value_changed`.
    """
    payload: Dict[str, Any] = {
        "id": battery_id,
        "device": battery_id,
        "type": "battery",
        "provider": provider_id,
        "status": "OK",
        "value": telemetry.soc_percent,
        "unit": "%",
        "soc": telemetry.soc_percent,
        "voltage": telemetry.voltage_v,
        "current": telemetry.current_a,
        "power": telemetry.power_w,
        "charge_state": telemetry.charge_state.value,
        "remaining_ah": telemetry.remaining_capacity_ah,
        "nominal_ah": telemetry.nominal_capacity_ah,
        "soh": telemetry.soh_percent,
        "estimated_hours": telemetry.estimated_remaining_hours,
        "cycle_count": telemetry.cycle_count,
        "temperature": telemetry.max_temperature_c,
        "max_temperature": telemetry.max_temperature_c,
        "min_temperature": telemetry.min_temperature_c,
        "cell_min_mv": telemetry.cells.min_mv if telemetry.cells else None,
        "cell_max_mv": telemetry.cells.max_mv if telemetry.cells else None,
        "cell_delta_mv": telemetry.cells.delta_mv if telemetry.cells else None,
        "has_fault": 1 if telemetry.has_fault else 0,
        "fault_count": telemetry.fault_count,
        "charge_mos": (1 if telemetry.mosfet.charge_enabled else 0) if telemetry.mosfet else None,
        "discharge_mos": (1 if telemetry.mosfet.discharge_enabled else 0) if telemetry.mosfet else None,
        "timestamp": timestamp,
    }
    return payload


class ManagedBattery:
    """Runtime wrapper pairing a BaseBatteryProvider with its metadata, state, and cache."""

    def __init__(
        self,
        battery_id: str,
        name: str,
        provider_id: str,
        provider: BaseBatteryProvider,
        enabled: bool = True,
        poll_interval: int = 30,
    ) -> None:
        self.id = battery_id
        self.name = name
        self.provider_id = provider_id
        self.provider = provider
        self.enabled = enabled
        self.poll_interval = max(2, int(poll_interval))

        self.status: BatteryStatus = BatteryStatus.DISABLED if not enabled else BatteryStatus.DISCONNECTED
        self.last_telemetry: Optional[BatteryTelemetry] = None
        self.last_timestamp: Optional[float] = None
        self.last_timestamp_utc: Optional[datetime] = None
        self.last_fault_state: bool = False
        self.poll_task: Optional[asyncio.Task[None]] = None
        self.poll_lock: asyncio.Lock = asyncio.Lock()
        self.disconnected_since: Optional[float] = None
        self.last_published_status: Optional[BatteryStatus] = None

    def snapshot(self) -> BatterySnapshot:
        return BatterySnapshot(
            id=self.id,
            name=self.name,
            provider=self.provider_id,
            status=self.status,
            enabled=self.enabled,
            poll_interval=self.poll_interval,
            timestamp=self.last_timestamp,
            timestamp_utc=self.last_timestamp_utc,
            telemetry=self.last_telemetry,
            health=self.provider.health(),
            capabilities=self.provider.metadata().capabilities,
        )


class BatteryManager:
    """Manages lifecycle, polling, EventBus telemetry publishing, and discovery for all batteries."""

    BACKOFF_STEPS_S = (2.0, 5.0, 10.0, 30.0)

    def __init__(
        self,
        event_bus: EventBus,
        registry: BatteryProviderRegistry = BATTERY_PROVIDER_REGISTRY,
        use_mock: bool = False,
        log_readings: bool = False,
    ) -> None:
        self.event_bus = event_bus
        self.registry = registry
        self.use_mock = use_mock
        self.log_readings = log_readings
        self._batteries: Dict[str, ManagedBattery] = {}
        self._running: bool = False
        self._logger = get_logger("BatteryManager")

    def initialize_batteries(self, batteries_cfg: Optional[Dict[str, dict]]) -> None:
        """Instantiate configured battery providers from system.yaml `batteries:` section."""
        self._batteries.clear()
        if not isinstance(batteries_cfg, dict):
            return

        for bat_id, cfg in batteries_cfg.items():
            if not isinstance(cfg, dict):
                continue

            provider_id = str(cfg.get("provider", "mock")).lower().strip()
            provider_cfg = dict(cfg.get("config") or {})
            if self.use_mock and provider_id != "mock":
                provider_id = "mock"
                provider_cfg = {"cell_count": 4, "nominal_capacity_ah": 100, "initial_soc": 78, "mode": "cycle"}

            provider_cls = self.registry.get(provider_id)
            provider = provider_cls(battery_id=bat_id, config=provider_cfg)
            managed = ManagedBattery(
                battery_id=bat_id,
                name=str(cfg.get("name") or bat_id),
                provider_id=provider_id,
                provider=provider,
                enabled=bool(cfg.get("enabled", True)),
                poll_interval=int(cfg.get("poll_interval", 30)),
            )
            self._batteries[bat_id] = managed
            self._logger.info(
                f"Initialized battery '{bat_id}' (provider={provider_id}, enabled={managed.enabled}, poll={managed.poll_interval}s)"
            )

    def register_instance(self, managed: ManagedBattery) -> None:
        """Register an already-constructed ManagedBattery (useful for unit tests with fake transports)."""
        self._batteries[managed.id] = managed

    async def start_all(self) -> None:
        """Start non-blocking background polling loops for all enabled batteries."""
        if self._running:
            return
        self._running = True
        for bat in self._batteries.values():
            if bat.enabled:
                bat.poll_task = asyncio.create_task(
                    self._poll_loop(bat),
                    name=f"battery-poll-{bat.id}",
                )
        if self._batteries:
            self._logger.info(f"BatteryManager started with {len(self._batteries)} battery monitor(s).")

    async def stop_all(self) -> None:
        """Cancel polling tasks and disconnect all battery transports gracefully."""
        self._running = False
        tasks = []
        for bat in self._batteries.values():
            if bat.poll_task is not None:
                bat.poll_task.cancel()
                tasks.append(bat.poll_task)
                bat.poll_task = None

        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        disconnects = [bat.provider.disconnect() for bat in self._batteries.values()]
        if disconnects:
            await asyncio.gather(*disconnects, return_exceptions=True)

        for bat in self._batteries.values():
            if bat.enabled:
                bat.status = BatteryStatus.DISCONNECTED
        self._logger.info("BatteryManager stopped.")

    def get_battery(self, battery_id: str) -> Optional[ManagedBattery]:
        return self._batteries.get(battery_id)

    def get_all_snapshots(self) -> List[BatterySnapshot]:
        return [bat.snapshot() for bat in self._batteries.values()]

    async def read_once(self, battery_id: str) -> BatterySnapshot:
        """Perform an immediate read on a specific battery and publish events."""
        bat = self._batteries.get(battery_id)
        if not bat:
            raise KeyError(f"Battery '{battery_id}' not found")
        async with bat.poll_lock:
            await self._poll_once(bat)
        return bat.snapshot()

    async def reconnect_battery(self, battery_id: str) -> BatterySnapshot:
        """Force transport reset and immediate reconnection attempt."""
        bat = self._batteries.get(battery_id)
        if not bat:
            raise KeyError(f"Battery '{battery_id}' not found")
        async with bat.poll_lock:
            with suppress(Exception):
                await bat.provider.disconnect()
            bat.status = BatteryStatus.RECONNECTING
            await self._poll_once(bat)
        return bat.snapshot()

    async def discover(
        self,
        provider_id: str,
        *,
        timeout_s: float = 5.0,
        name_filter: Optional[str] = None,
    ) -> List[DiscoveredBatteryDevice]:
        provider_cls = self.registry.get(provider_id)
        return await provider_cls.discover(timeout_s=timeout_s, name_filter=name_filter)

    def health_summary(self) -> Dict[str, Any]:
        total = len(self._batteries)
        enabled_bats = [b for b in self._batteries.values() if b.enabled]
        connected = sum(1 for b in enabled_bats if b.status == BatteryStatus.CONNECTED)
        with_faults = sum(
            1 for b in enabled_bats if b.last_telemetry and b.last_telemetry.has_fault
        )
        socs = [
            b.last_telemetry.soc_percent
            for b in enabled_bats
            if b.last_telemetry is not None
        ]
        return {
            "total_batteries": total,
            "connected_batteries": connected,
            "batteries_with_faults": with_faults,
            "lowest_soc_percent": min(socs) if socs else None,
            "batteries": {
                bat.id: {
                    "provider": bat.provider_id,
                    "status": bat.status.value,
                    "enabled": bat.enabled,
                    "soc_percent": bat.last_telemetry.soc_percent if bat.last_telemetry else None,
                    "has_fault": bat.last_telemetry.has_fault if bat.last_telemetry else False,
                    "last_error": bat.provider.health().last_error,
                }
                for bat in self._batteries.values()
            },
        }

    async def _poll_once(self, bat: ManagedBattery) -> None:
        try:
            telemetry = await bat.provider.read_telemetry()
            now_ts = time.time()
            now_utc = datetime.now(timezone.utc)

            bat.last_telemetry = telemetry
            bat.last_timestamp = now_ts
            bat.last_timestamp_utc = now_utc
            bat.status = BatteryStatus.CONNECTED

            if bat.last_published_status != BatteryStatus.CONNECTED:
                payload: Dict[str, Any] = {
                    "battery_id": bat.id,
                    "status": bat.status.value,
                    "provider": bat.provider_id,
                }
                if bat.disconnected_since is not None:
                    payload["downtime_s"] = round(max(0.0, now_ts - bat.disconnected_since), 1)
                bat.disconnected_since = None
                bat.last_published_status = BatteryStatus.CONNECTED
                await self.event_bus.publish(
                    topic="battery.status_changed",
                    sender=bat.id,
                    payload=payload,
                )

            if self.log_readings:
                self._logger.info(
                    f"[battery:{bat.id}] SOC={telemetry.soc_percent}% | {telemetry.voltage_v}V | "
                    f"{telemetry.current_a:+.2f}A ({telemetry.power_w:+.1f}W)"
                )

            # 1. Publish flat RuleEngine- and measurements-compatible telemetry event
            rule_payload = telemetry_to_rule_payload(bat.id, bat.provider_id, telemetry, now_ts)
            await self.event_bus.publish(
                topic="device.value_changed",
                sender=bat.id,
                payload=rule_payload,
            )

            # 2. Publish rich battery telemetry event for dedicated battery_history persistence & SSE
            await self.event_bus.publish(
                topic="battery.updated",
                sender=bat.id,
                payload={
                    "battery_id": bat.id,
                    "provider": bat.provider_id,
                    "timestamp": now_ts,
                    "telemetry": telemetry.model_dump(),
                },
            )

            # 3. Publish dedicated edge-triggered fault alert event
            if telemetry.has_fault and not bat.last_fault_state:
                bat.last_fault_state = True
                await self.event_bus.publish(
                    topic="battery.fault_detected",
                    sender=bat.id,
                    payload={
                        "battery_id": bat.id,
                        "provider": bat.provider_id,
                        "fault_count": telemetry.fault_count,
                        "protections": [p.model_dump() for p in telemetry.active_protections if p.is_fault],
                    },
                )
            elif not telemetry.has_fault and bat.last_fault_state:
                bat.last_fault_state = False

        except asyncio.CancelledError:
            raise
        except Exception as exc:
            error_msg = str(exc).strip() or type(exc).__name__
            bat.status = BatteryStatus.ERROR if isinstance(exc, BatteryProviderError) else BatteryStatus.DISCONNECTED
            if bat.last_published_status != bat.status:
                if bat.disconnected_since is None:
                    bat.disconnected_since = time.time()
                bat.last_published_status = bat.status
                await self.event_bus.publish(
                    topic="battery.status_changed",
                    sender=bat.id,
                    payload={
                        "battery_id": bat.id,
                        "status": bat.status.value,
                        "provider": bat.provider_id,
                        "error": error_msg,
                    },
                )
            raise

    async def _poll_loop(self, bat: ManagedBattery) -> None:
        """Background periodic polling with progressive reconnect backoff."""
        await asyncio.sleep(0.2)
        attempt = 0

        while self._running and bat.enabled:
            loop_start = time.monotonic()
            try:
                async with bat.poll_lock:
                    try:
                        await self._poll_once(bat)
                    except Exception as exc:
                        # Reset transport atomically under the same lock so a concurrent
                        # reconnect_battery() cannot be disconnected right after succeeding.
                        if not isinstance(exc, (asyncio.CancelledError, BatteryConfigurationError)):
                            with suppress(Exception):
                                await bat.provider.disconnect()
                        raise
                attempt = 0
                elapsed = time.monotonic() - loop_start
                sleep_s = max(0.5, bat.poll_interval - elapsed)
                await asyncio.sleep(sleep_s)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                error_msg = str(exc).strip() or type(exc).__name__
                delay = self.BACKOFF_STEPS_S[min(attempt, len(self.BACKOFF_STEPS_S) - 1)]
                attempt += 1
                bat.status = BatteryStatus.RECONNECTING
                self._logger.warning(
                    f"Battery '{bat.id}' poll failed ({error_msg}). Retrying in {delay:.1f}s..."
                )
                try:
                    await asyncio.sleep(delay)
                except asyncio.CancelledError:
                    break
