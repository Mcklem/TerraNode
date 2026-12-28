import asyncio
import csv
import io
import json
import os
import time
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple
from sqlalchemy import Integer, and_, case, delete, func, insert, or_, select, text, update
from core.event_bus import Event, EventBus
from core.node_manager import NodeManager
from core.settings import settings
from storage.database import (
    ActuatorHistoryModel,
    BatteryHistoryModel,
    Database,
    EventModel,
    MeasurementModel,
    NodeHistoryModel,
    ScheduleHistoryModel,
)
from utils.logging import get_logger


class StorageManager:
    """Subscribes to EventBus and manages queued persistent historical audit storage via SQLAlchemy ORM."""

    def __init__(self, db: Database, event_bus: EventBus, node_manager: Optional[NodeManager] = None):
        self.db = db
        self.event_bus = event_bus
        self.node_manager = node_manager
        self._running: bool = False
        self._queue: asyncio.Queue = asyncio.Queue(maxsize=1000)
        self._writer_task: Optional[asyncio.Task] = None
        self._retention_task: Optional[asyncio.Task] = None
        self._dropped_items: int = 0
        self._last_drop_log_ts: float = 0.0
        self._logger = get_logger("StorageManager")

    def _enqueue(self, item: Any) -> None:
        """Non-blocking enqueue so slow DB writes never stall EventBus publishers."""
        try:
            self._queue.put_nowait(item)
        except asyncio.QueueFull:
            self._dropped_items += 1
            now = time.monotonic()
            if now - self._last_drop_log_ts >= 30.0:
                self._last_drop_log_ts = now
                self._logger.warning(
                    f"StorageManager write queue is full (maxsize={self._queue.maxsize}); "
                    f"dropped {self._dropped_items} item(s) to protect EventBus responsiveness."
                )

    def start(self) -> None:
        """Subscribe to event bus topics and launch batch write worker."""
        if self._running:
            return
        self._running = True
        self._writer_task = asyncio.create_task(self._writer_loop())

        if settings.db_auto_purge:
            self._retention_task = asyncio.create_task(self._retention_loop())

        self.event_bus.subscribe("device.value_changed", self._on_measurement)
        self.event_bus.subscribe("battery.updated", self._on_battery_updated)
        self.event_bus.subscribe("command.executed", self._on_command_executed)
        self.event_bus.subscribe("node.status_changed", self._on_node_status_changed)
        self.event_bus.subscribe("schedule.triggered", self._on_schedule_event)
        self.event_bus.subscribe("schedule.completed", self._on_schedule_event)
        self.event_bus.subscribe("override.set", self._on_override_event)
        self.event_bus.subscribe("override.restored", self._on_override_event)
        self.event_bus.subscribe("override.expired", self._on_override_event)
        self.event_bus.subscribe("*", self._on_any_event)

        self._logger.info("StorageManager started with queued historical SQLAlchemy ORM persistence.")

    def stop(self) -> None:
        """Stop subscriptions, drain write queue, and close database."""
        if not self._running:
            return
        self._running = False

        self.event_bus.unsubscribe("device.value_changed", self._on_measurement)
        self.event_bus.unsubscribe("battery.updated", self._on_battery_updated)
        self.event_bus.unsubscribe("command.executed", self._on_command_executed)
        self.event_bus.unsubscribe("node.status_changed", self._on_node_status_changed)
        self.event_bus.unsubscribe("schedule.triggered", self._on_schedule_event)
        self.event_bus.unsubscribe("schedule.completed", self._on_schedule_event)
        self.event_bus.unsubscribe("override.set", self._on_override_event)
        self.event_bus.unsubscribe("override.restored", self._on_override_event)
        self.event_bus.unsubscribe("override.expired", self._on_override_event)
        self.event_bus.unsubscribe("*", self._on_any_event)

        if self._writer_task:
            self._writer_task.cancel()
            self._writer_task = None

        if self._retention_task:
            self._retention_task.cancel()
            self._retention_task = None

        # Final synchronous flush of leftover items in queue
        self._flush_queue_sync()
        self.db.close()
        self._logger.info("StorageManager stopped.")

    async def _on_measurement(self, event: Event) -> None:
        """Queue sensor reading for batch storage in measurements table."""
        payload = event.payload
        device_id = payload.get("id", event.sender)
        val = payload.get("value")
        unit = payload.get("unit", "")
        status = payload.get("status", "OK")
        ts = event.timestamp

        if val is not None:
            try:
                numeric_val = float(val)
            except (ValueError, TypeError):
                numeric_val = None

            measurement = MeasurementModel(
                timestamp=ts,
                device_id=device_id,
                value=numeric_val,
                unit=unit,
                status=status,
            )
            self._enqueue(measurement)

    async def _on_command_executed(self, event: Event) -> None:
        """Queue actuator state change for batch storage in actuator_history table."""
        payload = event.payload
        device_id = payload.get("device_id", event.sender)
        action = payload.get("action", payload.get("state", "UNKNOWN"))
        source = payload.get("source", "SYSTEM")
        user_id = payload.get("user_id") or source

        act_history = ActuatorHistoryModel(
            timestamp=event.timestamp,
            device_id=device_id,
            state=str(action),
            source=str(source),
            user_id=str(user_id),
        )
        self._enqueue(act_history)

    async def _on_override_event(self, event: Event) -> None:
        """Queue override state changes (set, restored, expired) for batch storage in actuator_history."""
        payload = event.payload
        device_id = payload.get("device_id", event.sender)
        mode = payload.get("mode", event.topic.split(".")[-1].upper())
        source = payload.get("source", "OVERRIDE_REGISTRY")
        user_id = payload.get("user_id") or source

        act_history = ActuatorHistoryModel(
            timestamp=event.timestamp,
            device_id=device_id,
            state=f"OVERRIDE_{mode}",
            source=str(source),
            user_id=str(user_id),
        )
        self._enqueue(act_history)

    async def _on_node_status_changed(self, event: Event) -> None:
        """Queue node connection event for batch storage in node_history table."""
        node_id = event.sender
        status_val = event.payload.get("status") or event.payload.get("event") or "UNKNOWN"
        host, port, driver = "127.0.0.1", 3030, "unknown"

        if self.node_manager:
            node = self.node_manager.get_node(node_id)
            if node:
                host = node.host
                port = node.port
                driver = node.driver

        node_hist = NodeHistoryModel(
            timestamp=event.timestamp,
            node_id=node_id,
            host=host,
            port=port,
            driver=driver,
            event=str(status_val),
        )
        self._enqueue(node_hist)

    async def _on_schedule_event(self, event: Event) -> None:
        """Queue schedule execution event for batch storage in schedule_history table."""
        payload = event.payload
        schedule_id = payload.get("schedule_id", event.sender)
        device_id = payload.get("device_id", "unknown")
        action = payload.get("action") or payload.get("stop_action") or "UNKNOWN"
        event_type = "TRIGGERED" if event.topic == "schedule.triggered" else "COMPLETED"
        duration = payload.get("duration")
        status_str = payload.get("status", "SUCCESS" if payload.get("success", True) else "BLOCKED")

        sched_hist = ScheduleHistoryModel(
            timestamp=event.timestamp,
            schedule_id=schedule_id,
            device_id=device_id,
            action=str(action),
            event_type=event_type,
            duration=float(duration) if duration is not None else None,
            status=str(status_str),
        )
        self._enqueue(sched_hist)

    async def _on_battery_updated(self, event: Event) -> None:
        """Queue rich battery telemetry snapshot for batch storage in battery_history table."""
        payload = event.payload or {}
        telemetry = payload.get("telemetry")
        if not isinstance(telemetry, dict):
            return

        cells = telemetry.get("cells") if isinstance(telemetry.get("cells"), dict) else None
        bat_hist = BatteryHistoryModel(
            timestamp=float(payload.get("timestamp") or event.timestamp),
            battery_id=str(payload.get("battery_id") or event.sender),
            provider=str(payload.get("provider") or "unknown"),
            soc_percent=float(telemetry.get("soc_percent", 0.0)),
            voltage_v=float(telemetry.get("voltage_v", 0.0)),
            current_a=float(telemetry.get("current_a", 0.0)),
            power_w=float(telemetry.get("power_w", 0.0)),
            remaining_ah=telemetry.get("remaining_capacity_ah"),
            temperature_c=telemetry.get("max_temperature_c"),
            cell_min_mv=cells.get("min_mv") if cells else None,
            cell_max_mv=cells.get("max_mv") if cells else None,
            cell_delta_mv=cells.get("delta_mv") if cells else None,
            charge_state=str(telemetry.get("charge_state") or "idle"),
            has_fault=1 if telemetry.get("has_fault") else 0,
            protection_mask=int(telemetry.get("protection_mask", 0) or 0),
        )
        self._enqueue(bat_hist)

    async def _on_any_event(self, event: Event) -> None:
        """Queue event for batch storage in events table (skipping structured dedicated topics)."""
        if event.topic in (
            "device.value_changed",
            "battery.updated",
            "command.executed",
            "node.status_changed",
            "schedule.triggered",
            "schedule.completed",
        ):
            return

        payload_str = json.dumps(event.payload, default=str)
        evt = EventModel(
            timestamp=event.timestamp,
            topic=event.topic,
            sender=event.sender,
            payload=payload_str,
        )
        self._enqueue(evt)

    async def _writer_loop(self) -> None:
        """Background worker loop that processes queued database models in batches."""
        while self._running:
            try:
                batch = []
                # Block until at least one item arrives
                item = await self._queue.get()
                batch.append(item)
                self._queue.task_done()

                # Drain any additional pending items up to 50
                while len(batch) < 50 and not self._queue.empty():
                    item = self._queue.get_nowait()
                    batch.append(item)
                    self._queue.task_done()

                if batch:
                    await self._save_batch(batch)

            except asyncio.CancelledError:
                break
            except Exception as e:
                self._logger.error(f"Error in StorageManager batch writer: {e}")

    async def _save_batch(self, batch: List[Any]) -> None:
        """Save a batch of ORM models inside a single session transaction."""
        def _commit_batch(session):
            session.add_all(batch)

        try:
            await self.db.run_in_session(_commit_batch)
        except Exception as e:
            self._logger.error(f"Failed to commit batch of {len(batch)} items: {e}")

    def _flush_queue_sync(self) -> None:
        """Synchronously flush remaining queued items during shutdown."""
        items = []
        while not self._queue.empty():
            items.append(self._queue.get_nowait())

        if items and self.db.SessionFactory:
            try:
                with self.db.get_session() as session:
                    session.add_all(items)
                    session.commit()
                self._logger.debug(f"Flushed {len(items)} items to database during shutdown.")
            except Exception as e:
                self._logger.warning(f"Error flushing queue during shutdown: {e}")

    async def _retention_loop(self) -> None:
        """Periodic background retention worker running every 24 hours."""
        try:
            # Wait 60 seconds after startup before initial retention check
            await asyncio.sleep(60.0)
        except asyncio.CancelledError:
            return

        while self._running:
            try:
                retention_days = settings.data_retention_days
                if retention_days > 0:
                    await self.purge_old_data(retention_days)
            except asyncio.CancelledError:
                break
            except Exception as e:
                self._logger.error(f"Error in automatic retention worker: {e}")

            try:
                await asyncio.sleep(86400.0)  # 24 hours
            except asyncio.CancelledError:
                break

    async def purge_old_data(self, retention_days: int = 30) -> int:
        """Delete historical measurements, events, actuator logs, node logs, and schedule logs older than retention_days."""
        cutoff = time.time() - (retention_days * 86400)

        def _purge(session):
            session.execute(delete(MeasurementModel).where(MeasurementModel.timestamp < cutoff))
            session.execute(delete(BatteryHistoryModel).where(BatteryHistoryModel.timestamp < cutoff))
            session.execute(delete(EventModel).where(EventModel.timestamp < cutoff))
            session.execute(delete(ActuatorHistoryModel).where(ActuatorHistoryModel.timestamp < cutoff))
            session.execute(delete(NodeHistoryModel).where(NodeHistoryModel.timestamp < cutoff))
            session.execute(delete(ScheduleHistoryModel).where(ScheduleHistoryModel.timestamp < cutoff))

        await self.db.run_in_session(_purge)

        # Truncate WAL file if using SQLite
        if self.db.database_url.startswith("sqlite") and not self.db.database_url.startswith("sqlite:///:memory:"):
            try:
                def _checkpoint():
                    with self.db.engine.connect() as conn:
                        conn.execute(text("PRAGMA wal_checkpoint(TRUNCATE);"))
                        conn.commit()
                loop = asyncio.get_running_loop()
                await loop.run_in_executor(None, _checkpoint)
                self._logger.debug("SQLite PRAGMA wal_checkpoint(TRUNCATE) executed successfully.")
            except Exception as e:
                self._logger.warning(f"Could not execute SQLite wal_checkpoint: {e}")

        self._logger.info(f"Purged historical data older than {retention_days} days via SQLAlchemy ORM.")
        return retention_days


ALLOWED_HISTORY_TABLES = (
    "measurements",
    "batteries",
    "actuators",
    "nodes",
    "schedules",
    "events",
)

NUMERIC_FILTER_TABLES = {"measurements", "batteries"}

NICE_BUCKETS_SECONDS = (
    10,
    30,
    60,
    300,
    600,
    900,
    1800,
    3600,
    7200,
    14400,
    21600,
    43200,
    86400,
)


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _iso_utc(ts: Optional[float]) -> str:
    if ts is None:
        return ""
    try:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat()
    except Exception:
        return ""


class HistoryRepository:
    """Unified repository for advanced historical queries, aggregations, exports, compaction, and safe deletions."""

    TABLE_MODELS = {
        "measurements": MeasurementModel,
        "batteries": BatteryHistoryModel,
        "actuators": ActuatorHistoryModel,
        "nodes": NodeHistoryModel,
        "schedules": ScheduleHistoryModel,
        "events": EventModel,
    }

    ENTITY_COLUMNS = {
        "measurements": "device_id",
        "batteries": "battery_id",
        "actuators": "device_id",
        "nodes": "node_id",
        "schedules": "schedule_id",
        "events": "topic",
    }

    EXPORT_COLUMNS = {
        "measurements": ["id", "timestamp", "iso_utc", "device_id", "value", "unit", "status"],
        "batteries": [
            "id",
            "timestamp",
            "iso_utc",
            "battery_id",
            "provider",
            "soc_percent",
            "voltage_v",
            "current_a",
            "power_w",
            "remaining_ah",
            "temperature_c",
            "cell_min_mv",
            "cell_max_mv",
            "cell_delta_mv",
            "charge_state",
            "has_fault",
            "protection_mask",
        ],
        "actuators": ["id", "timestamp", "iso_utc", "device_id", "state", "source", "user_id"],
        "nodes": ["id", "timestamp", "iso_utc", "node_id", "host", "port", "driver", "event"],
        "schedules": [
            "id",
            "timestamp",
            "iso_utc",
            "schedule_id",
            "device_id",
            "action",
            "event_type",
            "duration",
            "status",
        ],
        "events": ["id", "timestamp", "iso_utc", "topic", "sender", "payload"],
    }

    def __init__(self, db: Database):
        self.db = db
        self._logger = get_logger("HistoryRepository")

    def _get_maint_lock(self) -> asyncio.Lock:
        """Return a per-Database asyncio.Lock created lazily inside the active loop."""
        loop = asyncio.get_running_loop()
        cached = getattr(self.db, "_history_maint_lock", None)
        cached_loop = getattr(self.db, "_history_maint_lock_loop", None)
        if cached is None or cached_loop is not loop:
            cached = asyncio.Lock()
            setattr(self.db, "_history_maint_lock", cached)
            setattr(self.db, "_history_maint_lock_loop", loop)
        return cached

    @staticmethod
    def _resolve_time_bounds(
        from_ts: Optional[float] = None,
        to_ts: Optional[float] = None,
        hours: Optional[float] = None,
    ) -> Tuple[Optional[float], Optional[float]]:
        eff_from = from_ts
        if eff_from is None and hours is not None:
            eff_from = time.time() - (float(hours) * 3600.0)
        eff_to = to_ts
        if eff_from is not None and eff_to is not None and eff_from > eff_to:
            raise ValueError("El límite 'from_ts' no puede ser posterior a 'to_ts'.")
        return eff_from, eff_to

    @staticmethod
    def _normalize_id_list(
        single: Optional[str] = None,
        multiple: Optional[List[str]] = None,
    ) -> List[str]:
        items: List[str] = []
        if single:
            for part in single.split(","):
                cleaned = part.strip()
                if cleaned and cleaned not in items:
                    items.append(cleaned)
        if multiple:
            for raw in multiple:
                if not raw:
                    continue
                for part in str(raw).split(","):
                    cleaned = part.strip()
                    if cleaned and cleaned not in items:
                        items.append(cleaned)
        return items

    def _sqlite_file_paths(self) -> Optional[Tuple[str, str, str]]:
        url = self.db.database_url or ""
        if not url.startswith("sqlite:///") or url.startswith("sqlite:///:memory:"):
            return None
        db_path = url.replace("sqlite:///", "")
        return db_path, f"{db_path}-wal", f"{db_path}-shm"

    def _get_disk_usage_sync(self) -> Dict[str, int]:
        paths = self._sqlite_file_paths()
        if not paths:
            return {"db_bytes": 0, "wal_bytes": 0, "shm_bytes": 0, "total_bytes": 0}
        db_p, wal_p, shm_p = paths
        db_b = os.path.getsize(db_p) if os.path.exists(db_p) else 0
        wal_b = os.path.getsize(wal_p) if os.path.exists(wal_p) else 0
        shm_b = os.path.getsize(shm_p) if os.path.exists(shm_p) else 0
        return {
            "db_bytes": db_b,
            "wal_bytes": wal_b,
            "shm_bytes": shm_b,
            "total_bytes": db_b + wal_b + shm_b,
        }

    async def _checkpoint_sqlite(self, mode: str = "PASSIVE") -> None:
        if not self._sqlite_file_paths() or not self.db.engine:
            return
        safe_mode = "TRUNCATE" if mode.upper() == "TRUNCATE" else "PASSIVE"

        def _cp():
            with self.db.engine.connect() as conn:
                conn.execute(text(f"PRAGMA wal_checkpoint({safe_mode});"))
                conn.commit()

        try:
            loop = asyncio.get_running_loop()
            await loop.run_in_executor(None, _cp)
        except Exception as exc:
            self._logger.debug(f"SQLite wal_checkpoint({safe_mode}) skipped: {exc}")

    # ------------------------------------------------------------------
    # Filter Condition Builders
    # ------------------------------------------------------------------

    def _build_measurement_conditions(
        self,
        *,
        device_ids: Optional[List[str]] = None,
        allowed_node_devices: Optional[Set[str]] = None,
        from_ts: Optional[float] = None,
        to_ts: Optional[float] = None,
        status: Optional[str] = None,
        only_errors: bool = False,
        unit: Optional[str] = None,
        min_value: Optional[float] = None,
        max_value: Optional[float] = None,
        outside_range: bool = False,
        ids: Optional[List[int]] = None,
    ) -> List[Any]:
        conds: List[Any] = []
        if ids is not None:
            if not ids:
                conds.append(MeasurementModel.id == -1)
                return conds
            conds.append(MeasurementModel.id.in_(ids))

        eff_devices: Optional[List[str]] = list(device_ids) if device_ids else None
        if allowed_node_devices is not None:
            if eff_devices is not None:
                eff_devices = [d for d in eff_devices if d in allowed_node_devices]
            else:
                eff_devices = sorted(allowed_node_devices)
            if not eff_devices:
                conds.append(MeasurementModel.id == -1)
                return conds

        if eff_devices:
            if len(eff_devices) == 1:
                conds.append(MeasurementModel.device_id == eff_devices[0])
            else:
                conds.append(MeasurementModel.device_id.in_(eff_devices))

        if from_ts is not None:
            conds.append(MeasurementModel.timestamp >= from_ts)
        if to_ts is not None:
            conds.append(MeasurementModel.timestamp <= to_ts)
        if unit:
            conds.append(MeasurementModel.unit == unit)

        if only_errors or status == "NON_OK":
            conds.append(
                or_(
                    MeasurementModel.status != "OK",
                    MeasurementModel.value.is_(None),
                )
            )
        elif status == "NULL_VALUE":
            conds.append(MeasurementModel.value.is_(None))
        elif status:
            conds.append(MeasurementModel.status == status)

        if outside_range:
            out_parts = []
            if min_value is not None:
                out_parts.append(MeasurementModel.value < min_value)
            if max_value is not None:
                out_parts.append(MeasurementModel.value > max_value)
            if out_parts:
                conds.append(and_(MeasurementModel.value.is_not(None), or_(*out_parts)))
        else:
            if min_value is not None:
                conds.append(MeasurementModel.value >= min_value)
            if max_value is not None:
                conds.append(MeasurementModel.value <= max_value)

        return conds

    def _build_battery_conditions(
        self,
        *,
        battery_ids: Optional[List[str]] = None,
        provider: Optional[str] = None,
        from_ts: Optional[float] = None,
        to_ts: Optional[float] = None,
        charge_state: Optional[str] = None,
        only_faults: bool = False,
        min_soc: Optional[float] = None,
        max_soc: Optional[float] = None,
        min_voltage: Optional[float] = None,
        max_voltage: Optional[float] = None,
        min_delta_mv: Optional[int] = None,
        outside_range: bool = False,
        ids: Optional[List[int]] = None,
    ) -> List[Any]:
        conds: List[Any] = []
        if ids is not None:
            if not ids:
                conds.append(BatteryHistoryModel.id == -1)
                return conds
            conds.append(BatteryHistoryModel.id.in_(ids))

        if battery_ids:
            if len(battery_ids) == 1:
                conds.append(BatteryHistoryModel.battery_id == battery_ids[0])
            else:
                conds.append(BatteryHistoryModel.battery_id.in_(battery_ids))

        if provider:
            conds.append(BatteryHistoryModel.provider == provider)
        if from_ts is not None:
            conds.append(BatteryHistoryModel.timestamp >= from_ts)
        if to_ts is not None:
            conds.append(BatteryHistoryModel.timestamp <= to_ts)
        if charge_state:
            conds.append(BatteryHistoryModel.charge_state == charge_state)
        if only_faults:
            conds.append(BatteryHistoryModel.has_fault != 0)
        if min_delta_mv is not None:
            conds.append(BatteryHistoryModel.cell_delta_mv >= min_delta_mv)

        if outside_range:
            out_parts = []
            if min_soc is not None:
                out_parts.append(BatteryHistoryModel.soc_percent < min_soc)
            if max_soc is not None:
                out_parts.append(BatteryHistoryModel.soc_percent > max_soc)
            if min_voltage is not None:
                out_parts.append(BatteryHistoryModel.voltage_v < min_voltage)
            if max_voltage is not None:
                out_parts.append(BatteryHistoryModel.voltage_v > max_voltage)
            if out_parts:
                conds.append(or_(*out_parts))
        else:
            if min_soc is not None:
                conds.append(BatteryHistoryModel.soc_percent >= min_soc)
            if max_soc is not None:
                conds.append(BatteryHistoryModel.soc_percent <= max_soc)
            if min_voltage is not None:
                conds.append(BatteryHistoryModel.voltage_v >= min_voltage)
            if max_voltage is not None:
                conds.append(BatteryHistoryModel.voltage_v <= max_voltage)

        return conds

    def _build_actuator_conditions(
        self,
        *,
        device_ids: Optional[List[str]] = None,
        source: Optional[str] = None,
        state: Optional[str] = None,
        user_id: Optional[str] = None,
        q: Optional[str] = None,
        from_ts: Optional[float] = None,
        to_ts: Optional[float] = None,
        ids: Optional[List[int]] = None,
    ) -> List[Any]:
        conds: List[Any] = []
        if ids is not None:
            if not ids:
                conds.append(ActuatorHistoryModel.id == -1)
                return conds
            conds.append(ActuatorHistoryModel.id.in_(ids))
        if device_ids:
            if len(device_ids) == 1:
                conds.append(ActuatorHistoryModel.device_id == device_ids[0])
            else:
                conds.append(ActuatorHistoryModel.device_id.in_(device_ids))
        if source:
            conds.append(ActuatorHistoryModel.source == source)
        if state:
            conds.append(ActuatorHistoryModel.state == state)
        if user_id:
            conds.append(ActuatorHistoryModel.user_id == user_id)
        if from_ts is not None:
            conds.append(ActuatorHistoryModel.timestamp >= from_ts)
        if to_ts is not None:
            conds.append(ActuatorHistoryModel.timestamp <= to_ts)
        if q and q.strip():
            pat = f"%{_escape_like(q.strip())}%"
            conds.append(
                or_(
                    ActuatorHistoryModel.device_id.ilike(pat, escape="\\"),
                    ActuatorHistoryModel.state.ilike(pat, escape="\\"),
                    ActuatorHistoryModel.source.ilike(pat, escape="\\"),
                    ActuatorHistoryModel.user_id.ilike(pat, escape="\\"),
                )
            )
        return conds

    def _build_node_conditions(
        self,
        *,
        node_ids: Optional[List[str]] = None,
        event: Optional[str] = None,
        driver: Optional[str] = None,
        only_errors: bool = False,
        from_ts: Optional[float] = None,
        to_ts: Optional[float] = None,
        ids: Optional[List[int]] = None,
    ) -> List[Any]:
        conds: List[Any] = []
        if ids is not None:
            if not ids:
                conds.append(NodeHistoryModel.id == -1)
                return conds
            conds.append(NodeHistoryModel.id.in_(ids))
        if node_ids:
            if len(node_ids) == 1:
                conds.append(NodeHistoryModel.node_id == node_ids[0])
            else:
                conds.append(NodeHistoryModel.node_id.in_(node_ids))
        if event:
            conds.append(NodeHistoryModel.event == event)
        elif only_errors:
            conds.append(NodeHistoryModel.event != "CONNECTED")
        if driver:
            conds.append(NodeHistoryModel.driver == driver)
        if from_ts is not None:
            conds.append(NodeHistoryModel.timestamp >= from_ts)
        if to_ts is not None:
            conds.append(NodeHistoryModel.timestamp <= to_ts)
        return conds

    def _build_schedule_conditions(
        self,
        *,
        schedule_id: Optional[str] = None,
        device_ids: Optional[List[str]] = None,
        event_type: Optional[str] = None,
        status: Optional[str] = None,
        only_errors: bool = False,
        from_ts: Optional[float] = None,
        to_ts: Optional[float] = None,
        ids: Optional[List[int]] = None,
    ) -> List[Any]:
        conds: List[Any] = []
        if ids is not None:
            if not ids:
                conds.append(ScheduleHistoryModel.id == -1)
                return conds
            conds.append(ScheduleHistoryModel.id.in_(ids))
        if schedule_id:
            conds.append(ScheduleHistoryModel.schedule_id == schedule_id)
        if device_ids:
            if len(device_ids) == 1:
                conds.append(ScheduleHistoryModel.device_id == device_ids[0])
            else:
                conds.append(ScheduleHistoryModel.device_id.in_(device_ids))
        if event_type:
            conds.append(ScheduleHistoryModel.event_type == event_type)
        if status:
            conds.append(ScheduleHistoryModel.status == status)
        elif only_errors:
            conds.append(ScheduleHistoryModel.status != "SUCCESS")
        if from_ts is not None:
            conds.append(ScheduleHistoryModel.timestamp >= from_ts)
        if to_ts is not None:
            conds.append(ScheduleHistoryModel.timestamp <= to_ts)
        return conds

    def _build_event_conditions(
        self,
        *,
        topic: Optional[str] = None,
        sender: Optional[str] = None,
        q: Optional[str] = None,
        from_ts: Optional[float] = None,
        to_ts: Optional[float] = None,
        ids: Optional[List[int]] = None,
    ) -> List[Any]:
        conds: List[Any] = []
        if ids is not None:
            if not ids:
                conds.append(EventModel.id == -1)
                return conds
            conds.append(EventModel.id.in_(ids))
        if topic:
            conds.append(EventModel.topic == topic)
        if sender:
            conds.append(EventModel.sender == sender)
        if from_ts is not None:
            conds.append(EventModel.timestamp >= from_ts)
        if to_ts is not None:
            conds.append(EventModel.timestamp <= to_ts)
        if q and q.strip():
            pat = f"%{_escape_like(q.strip())}%"
            conds.append(
                or_(
                    EventModel.topic.ilike(pat, escape="\\"),
                    EventModel.sender.ilike(pat, escape="\\"),
                    EventModel.payload.ilike(pat, escape="\\"),
                )
            )
        return conds

    # ------------------------------------------------------------------
    # Summary & Storage Diagnostics
    # ------------------------------------------------------------------

    async def get_summary(self) -> Dict[str, int]:
        def _query(session):
            return {
                "measurements": session.scalar(select(func.count(MeasurementModel.id))) or 0,
                "batteries": session.scalar(select(func.count(BatteryHistoryModel.id))) or 0,
                "actuators": session.scalar(select(func.count(ActuatorHistoryModel.id))) or 0,
                "nodes": session.scalar(select(func.count(NodeHistoryModel.id))) or 0,
                "schedules": session.scalar(select(func.count(ScheduleHistoryModel.id))) or 0,
                "events": session.scalar(select(func.count(EventModel.id))) or 0,
            }

        return await self.db.run_in_session(_query, read_only=True)

    async def get_storage_stats(
        self,
        *,
        active_sensor_ids: Optional[Set[str]] = None,
        active_actuator_ids: Optional[Set[str]] = None,
        active_battery_ids: Optional[Set[str]] = None,
        active_node_ids: Optional[Set[str]] = None,
    ) -> Dict[str, Any]:
        now = time.time()
        cutoff_24h = now - 86400.0

        def _query(session):
            disk = self._get_disk_usage_sync()

            tables_info: Dict[str, Dict[str, Any]] = {}
            for name, model in self.TABLE_MODELS.items():
                row = session.execute(
                    select(
                        func.count(model.id).label("cnt"),
                        func.min(model.timestamp).label("first_ts"),
                        func.max(model.timestamp).label("last_ts"),
                        func.sum(case((model.timestamp >= cutoff_24h, 1), else_=0)).label("last_24h"),
                    )
                ).mappings().one()
                tables_info[name] = {
                    "count": int(row["cnt"] or 0),
                    "first_timestamp": float(row["first_ts"]) if row["first_ts"] is not None else None,
                    "last_timestamp": float(row["last_ts"]) if row["last_ts"] is not None else None,
                    "last_24h_count": int(row["last_24h"] or 0),
                }

            meas_err_cnt = session.scalar(
                select(func.count(MeasurementModel.id)).where(
                    or_(MeasurementModel.status != "OK", MeasurementModel.value.is_(None))
                )
            ) or 0
            bat_fault_cnt = session.scalar(
                select(func.count(BatteryHistoryModel.id)).where(BatteryHistoryModel.has_fault != 0)
            ) or 0

            # Per-sensor breakdown
            sensor_rows = session.execute(
                select(
                    MeasurementModel.device_id,
                    func.count(MeasurementModel.id).label("cnt"),
                    func.sum(
                        case(
                            (or_(MeasurementModel.status != "OK", MeasurementModel.value.is_(None)), 1),
                            else_=0,
                        )
                    ).label("err_cnt"),
                    func.max(MeasurementModel.unit).label("unit"),
                    func.min(MeasurementModel.value).label("min_val"),
                    func.max(MeasurementModel.value).label("max_val"),
                    func.min(MeasurementModel.timestamp).label("first_ts"),
                    func.max(MeasurementModel.timestamp).label("last_ts"),
                )
                .group_by(MeasurementModel.device_id)
                .order_by(func.count(MeasurementModel.id).desc())
            ).mappings().all()

            sensors_inventory = []
            for r in sensor_rows:
                dev_id = r["device_id"]
                is_orphan = (
                    (dev_id not in active_sensor_ids)
                    if active_sensor_ids is not None
                    else False
                )
                sensors_inventory.append(
                    {
                        "id": dev_id,
                        "count": int(r["cnt"] or 0),
                        "error_count": int(r["err_cnt"] or 0),
                        "unit": r["unit"] or "",
                        "min_value": float(r["min_val"]) if r["min_val"] is not None else None,
                        "max_value": float(r["max_val"]) if r["max_val"] is not None else None,
                        "first_timestamp": float(r["first_ts"]) if r["first_ts"] is not None else None,
                        "last_timestamp": float(r["last_ts"]) if r["last_ts"] is not None else None,
                        "is_orphan": is_orphan,
                    }
                )

            # Per-battery breakdown
            bat_rows = session.execute(
                select(
                    BatteryHistoryModel.battery_id,
                    func.max(BatteryHistoryModel.provider).label("provider"),
                    func.count(BatteryHistoryModel.id).label("cnt"),
                    func.sum(case((BatteryHistoryModel.has_fault != 0, 1), else_=0)).label("fault_cnt"),
                    func.min(BatteryHistoryModel.timestamp).label("first_ts"),
                    func.max(BatteryHistoryModel.timestamp).label("last_ts"),
                )
                .group_by(BatteryHistoryModel.battery_id)
                .order_by(func.count(BatteryHistoryModel.id).desc())
            ).mappings().all()

            batteries_inventory = []
            for r in bat_rows:
                bat_id = r["battery_id"]
                is_orphan = (
                    (bat_id not in active_battery_ids)
                    if active_battery_ids is not None
                    else False
                )
                batteries_inventory.append(
                    {
                        "id": bat_id,
                        "provider": r["provider"] or "unknown",
                        "count": int(r["cnt"] or 0),
                        "fault_count": int(r["fault_cnt"] or 0),
                        "first_timestamp": float(r["first_ts"]) if r["first_ts"] is not None else None,
                        "last_timestamp": float(r["last_ts"]) if r["last_ts"] is not None else None,
                        "is_orphan": is_orphan,
                    }
                )

            # Per-actuator breakdown
            act_rows = session.execute(
                select(
                    ActuatorHistoryModel.device_id,
                    func.count(ActuatorHistoryModel.id).label("cnt"),
                    func.min(ActuatorHistoryModel.timestamp).label("first_ts"),
                    func.max(ActuatorHistoryModel.timestamp).label("last_ts"),
                )
                .group_by(ActuatorHistoryModel.device_id)
                .order_by(func.count(ActuatorHistoryModel.id).desc())
            ).mappings().all()

            actuators_inventory = []
            for r in act_rows:
                dev_id = r["device_id"]
                is_orphan = (
                    (dev_id not in active_actuator_ids)
                    if active_actuator_ids is not None
                    else False
                )
                actuators_inventory.append(
                    {
                        "id": dev_id,
                        "count": int(r["cnt"] or 0),
                        "first_timestamp": float(r["first_ts"]) if r["first_ts"] is not None else None,
                        "last_timestamp": float(r["last_ts"]) if r["last_ts"] is not None else None,
                        "is_orphan": is_orphan,
                    }
                )

            node_rows = session.execute(
                select(
                    NodeHistoryModel.node_id,
                    func.count(NodeHistoryModel.id).label("cnt"),
                    func.min(NodeHistoryModel.timestamp).label("first_ts"),
                    func.max(NodeHistoryModel.timestamp).label("last_ts"),
                )
                .group_by(NodeHistoryModel.node_id)
                .order_by(func.count(NodeHistoryModel.id).desc())
            ).mappings().all()

            nodes_inventory = [
                {
                    "id": r["node_id"],
                    "count": int(r["cnt"] or 0),
                    "first_timestamp": float(r["first_ts"]) if r["first_ts"] is not None else None,
                    "last_timestamp": float(r["last_ts"]) if r["last_ts"] is not None else None,
                    "is_orphan": (r["node_id"] not in active_node_ids) if active_node_ids is not None else False,
                }
                for r in node_rows
            ]

            total_records = sum(t["count"] for t in tables_info.values())
            last_24h_total = sum(t["last_24h_count"] for t in tables_info.values())

            return {
                "disk": disk,
                "total_records": total_records,
                "last_24h_records": last_24h_total,
                "anomaly_counts": {
                    "measurement_errors": int(meas_err_cnt),
                    "battery_faults": int(bat_fault_cnt),
                    "orphan_sensors": sum(1 for s in sensors_inventory if s["is_orphan"]),
                    "orphan_batteries": sum(1 for b in batteries_inventory if b["is_orphan"]),
                    "orphan_actuators": sum(1 for a in actuators_inventory if a["is_orphan"]),
                },
                "retention": {
                    "data_retention_days": settings.data_retention_days,
                    "db_auto_purge": settings.db_auto_purge,
                },
                "tables": tables_info,
                "sensors": sensors_inventory,
                "batteries": batteries_inventory,
                "actuators": actuators_inventory,
                "nodes": nodes_inventory,
            }

        return await self.db.run_in_session(_query, read_only=True)

    # ------------------------------------------------------------------
    # Advanced Paginated Queries & Aggregated Series
    # ------------------------------------------------------------------

    async def query_measurements(
        self,
        *,
        device_id: Optional[str] = None,
        device_ids: Optional[List[str]] = None,
        allowed_node_devices: Optional[Set[str]] = None,
        hours: Optional[float] = None,
        from_ts: Optional[float] = None,
        to_ts: Optional[float] = None,
        status: Optional[str] = None,
        only_errors: bool = False,
        unit: Optional[str] = None,
        min_value: Optional[float] = None,
        max_value: Optional[float] = None,
        outside_range: bool = False,
        sort_by: str = "timestamp",
        order: str = "desc",
        limit: int = 50,
        offset: int = 0,
        include_stats: bool = False,
    ) -> Dict[str, Any]:
        eff_from, eff_to = self._resolve_time_bounds(from_ts, to_ts, hours)
        merged_devices = self._normalize_id_list(device_id, device_ids)
        conds = self._build_measurement_conditions(
            device_ids=merged_devices or None,
            allowed_node_devices=allowed_node_devices,
            from_ts=eff_from,
            to_ts=eff_to,
            status=status,
            only_errors=only_errors,
            unit=unit,
            min_value=min_value,
            max_value=max_value,
            outside_range=outside_range,
        )

        sort_col_map = {
            "timestamp": MeasurementModel.timestamp,
            "value": MeasurementModel.value,
            "device_id": MeasurementModel.device_id,
            "id": MeasurementModel.id,
        }
        sort_col = sort_col_map.get(sort_by, MeasurementModel.timestamp)
        order_clause = sort_col.asc() if order == "asc" else sort_col.desc()

        def _query(session):
            stmt_count = select(func.count(MeasurementModel.id))
            stmt_data = select(
                MeasurementModel.id,
                MeasurementModel.timestamp,
                MeasurementModel.device_id,
                MeasurementModel.value,
                MeasurementModel.unit,
                MeasurementModel.status,
            ).order_by(order_clause, MeasurementModel.id.desc())

            if conds:
                stmt_count = stmt_count.where(*conds)
                stmt_data = stmt_data.where(*conds)

            total = int(session.scalar(stmt_count) or 0)
            rows = session.execute(stmt_data.limit(limit).offset(offset)).mappings().all()

            stats = None
            if include_stats:
                stmt_stats = select(
                    func.count(MeasurementModel.id).label("cnt"),
                    func.min(MeasurementModel.value).label("min_val"),
                    func.max(MeasurementModel.value).label("max_val"),
                    func.avg(MeasurementModel.value).label("avg_val"),
                    func.min(MeasurementModel.timestamp).label("first_ts"),
                    func.max(MeasurementModel.timestamp).label("last_ts"),
                    func.sum(
                        case(
                            (or_(MeasurementModel.status != "OK", MeasurementModel.value.is_(None)), 1),
                            else_=0,
                        )
                    ).label("err_cnt"),
                )
                if conds:
                    stmt_stats = stmt_stats.where(*conds)
                st = session.execute(stmt_stats).mappings().one()
                stats = {
                    "count": int(st["cnt"] or 0),
                    "min_value": float(st["min_val"]) if st["min_val"] is not None else None,
                    "max_value": float(st["max_val"]) if st["max_val"] is not None else None,
                    "avg_value": round(float(st["avg_val"]), 4) if st["avg_val"] is not None else None,
                    "first_timestamp": float(st["first_ts"]) if st["first_ts"] is not None else None,
                    "last_timestamp": float(st["last_ts"]) if st["last_ts"] is not None else None,
                    "error_count": int(st["err_cnt"] or 0),
                }

            return total, [dict(r) for r in rows], stats

        total, records, stats = await self.db.run_in_session(_query, read_only=True)
        res: Dict[str, Any] = {
            "total": total,
            "limit": limit,
            "offset": offset,
            "data": records,
        }
        if include_stats:
            res["stats"] = stats
        return res

    async def query_measurement_series(
        self,
        *,
        device_id: Optional[str] = None,
        device_ids: Optional[List[str]] = None,
        hours: Optional[float] = None,
        from_ts: Optional[float] = None,
        to_ts: Optional[float] = None,
        bucket_seconds: Optional[int] = None,
        max_points: int = 320,
    ) -> Dict[str, Any]:
        eff_from, eff_to = self._resolve_time_bounds(from_ts, to_ts, hours)
        merged_devices = self._normalize_id_list(device_id, device_ids)
        conds = self._build_measurement_conditions(
            device_ids=merged_devices or None,
            from_ts=eff_from,
            to_ts=eff_to,
            status="OK",
        )
        conds.append(MeasurementModel.value.is_not(None))

        def _query(session):
            meta = session.execute(
                select(
                    func.count(MeasurementModel.id).label("cnt"),
                    func.min(MeasurementModel.timestamp).label("min_ts"),
                    func.max(MeasurementModel.timestamp).label("max_ts"),
                    func.count(func.distinct(MeasurementModel.device_id)).label("dev_cnt"),
                ).where(*conds)
            ).mappings().one()

            total_cnt = int(meta["cnt"] or 0)
            if total_cnt == 0:
                return {"bucket_seconds": bucket_seconds or 0, "total_raw_points": 0, "series": []}

            min_ts = float(meta["min_ts"])
            max_ts = float(meta["max_ts"])
            dev_cnt = max(1, int(meta["dev_cnt"] or 1))
            span = max(1.0, max_ts - min_ts)

            resolved_bucket = bucket_seconds
            if resolved_bucket is None or resolved_bucket == 0:
                if total_cnt <= max_points * dev_cnt:
                    resolved_bucket = 1  # Raw points
                else:
                    raw_step = span / float(max_points)
                    resolved_bucket = NICE_BUCKETS_SECONDS[-1]
                    for candidate in NICE_BUCKETS_SECONDS:
                        if candidate >= raw_step:
                            resolved_bucket = candidate
                            break

            series_map: Dict[str, Dict[str, Any]] = {}

            if resolved_bucket <= 1:
                raw_limit = min(5000, max_points * dev_cnt * 4)
                rows = session.execute(
                    select(
                        MeasurementModel.device_id,
                        MeasurementModel.unit,
                        MeasurementModel.timestamp,
                        MeasurementModel.value,
                    )
                    .where(*conds)
                    .order_by(MeasurementModel.timestamp.asc())
                    .limit(raw_limit)
                ).mappings().all()

                for r in rows:
                    d_id = r["device_id"]
                    val = float(r["value"])
                    entry = series_map.setdefault(
                        d_id,
                        {"device_id": d_id, "unit": r["unit"] or "", "points": []},
                    )
                    if not entry["unit"] and r["unit"]:
                        entry["unit"] = r["unit"]
                    entry["points"].append(
                        {
                            "timestamp": float(r["timestamp"]),
                            "avg": val,
                            "min": val,
                            "max": val,
                            "count": 1,
                        }
                    )
            else:
                step = int(resolved_bucket)
                bucket_expr = (func.cast(MeasurementModel.timestamp / float(step), Integer) * step).label("b_ts")
                rows = session.execute(
                    select(
                        MeasurementModel.device_id,
                        func.max(MeasurementModel.unit).label("unit"),
                        bucket_expr,
                        func.avg(MeasurementModel.value).label("avg_val"),
                        func.min(MeasurementModel.value).label("min_val"),
                        func.max(MeasurementModel.value).label("max_val"),
                        func.count(MeasurementModel.id).label("cnt"),
                    )
                    .where(*conds)
                    .group_by(MeasurementModel.device_id, bucket_expr)
                    .order_by(bucket_expr.asc())
                ).mappings().all()

                for r in rows:
                    d_id = r["device_id"]
                    entry = series_map.setdefault(
                        d_id,
                        {"device_id": d_id, "unit": r["unit"] or "", "points": []},
                    )
                    if not entry["unit"] and r["unit"]:
                        entry["unit"] = r["unit"]
                    entry["points"].append(
                        {
                            "timestamp": float(r["b_ts"]),
                            "avg": round(float(r["avg_val"]), 4),
                            "min": round(float(r["min_val"]), 4),
                            "max": round(float(r["max_val"]), 4),
                            "count": int(r["cnt"]),
                        }
                    )

            return {
                "bucket_seconds": int(resolved_bucket),
                "total_raw_points": total_cnt,
                "series": list(series_map.values()),
            }

        return await self.db.run_in_session(_query, read_only=True)

    async def query_batteries(
        self,
        *,
        battery_id: Optional[str] = None,
        battery_ids: Optional[List[str]] = None,
        provider: Optional[str] = None,
        hours: Optional[float] = None,
        from_ts: Optional[float] = None,
        to_ts: Optional[float] = None,
        charge_state: Optional[str] = None,
        only_faults: bool = False,
        min_soc: Optional[float] = None,
        max_soc: Optional[float] = None,
        min_voltage: Optional[float] = None,
        max_voltage: Optional[float] = None,
        min_delta_mv: Optional[int] = None,
        outside_range: bool = False,
        sort_by: str = "timestamp",
        order: str = "desc",
        limit: int = 50,
        offset: int = 0,
        include_stats: bool = False,
    ) -> Dict[str, Any]:
        eff_from, eff_to = self._resolve_time_bounds(from_ts, to_ts, hours)
        merged_ids = self._normalize_id_list(battery_id, battery_ids)
        conds = self._build_battery_conditions(
            battery_ids=merged_ids or None,
            provider=provider,
            from_ts=eff_from,
            to_ts=eff_to,
            charge_state=charge_state,
            only_faults=only_faults,
            min_soc=min_soc,
            max_soc=max_soc,
            min_voltage=min_voltage,
            max_voltage=max_voltage,
            min_delta_mv=min_delta_mv,
            outside_range=outside_range,
        )

        sort_col_map = {
            "timestamp": BatteryHistoryModel.timestamp,
            "soc_percent": BatteryHistoryModel.soc_percent,
            "voltage_v": BatteryHistoryModel.voltage_v,
            "power_w": BatteryHistoryModel.power_w,
            "temperature_c": BatteryHistoryModel.temperature_c,
            "cell_delta_mv": BatteryHistoryModel.cell_delta_mv,
            "battery_id": BatteryHistoryModel.battery_id,
            "id": BatteryHistoryModel.id,
        }
        sort_col = sort_col_map.get(sort_by, BatteryHistoryModel.timestamp)
        order_clause = sort_col.asc() if order == "asc" else sort_col.desc()

        def _query(session):
            stmt_count = select(func.count(BatteryHistoryModel.id))
            stmt_data = select(
                BatteryHistoryModel.id,
                BatteryHistoryModel.timestamp,
                BatteryHistoryModel.battery_id,
                BatteryHistoryModel.provider,
                BatteryHistoryModel.soc_percent,
                BatteryHistoryModel.voltage_v,
                BatteryHistoryModel.current_a,
                BatteryHistoryModel.power_w,
                BatteryHistoryModel.remaining_ah,
                BatteryHistoryModel.temperature_c,
                BatteryHistoryModel.cell_min_mv,
                BatteryHistoryModel.cell_max_mv,
                BatteryHistoryModel.cell_delta_mv,
                BatteryHistoryModel.charge_state,
                BatteryHistoryModel.has_fault,
                BatteryHistoryModel.protection_mask,
            ).order_by(order_clause, BatteryHistoryModel.id.desc())

            if conds:
                stmt_count = stmt_count.where(*conds)
                stmt_data = stmt_data.where(*conds)

            total = int(session.scalar(stmt_count) or 0)
            rows = session.execute(stmt_data.limit(limit).offset(offset)).mappings().all()

            stats = None
            if include_stats:
                st = session.execute(
                    select(
                        func.count(BatteryHistoryModel.id).label("cnt"),
                        func.min(BatteryHistoryModel.soc_percent).label("min_soc"),
                        func.max(BatteryHistoryModel.soc_percent).label("max_soc"),
                        func.avg(BatteryHistoryModel.soc_percent).label("avg_soc"),
                        func.min(BatteryHistoryModel.voltage_v).label("min_v"),
                        func.max(BatteryHistoryModel.voltage_v).label("max_v"),
                        func.max(BatteryHistoryModel.cell_delta_mv).label("max_delta"),
                        func.min(BatteryHistoryModel.timestamp).label("first_ts"),
                        func.max(BatteryHistoryModel.timestamp).label("last_ts"),
                        func.sum(case((BatteryHistoryModel.has_fault != 0, 1), else_=0)).label("fault_cnt"),
                    ).where(*conds)
                ).mappings().one()
                stats = {
                    "count": int(st["cnt"] or 0),
                    "min_value": float(st["min_soc"]) if st["min_soc"] is not None else None,
                    "max_value": float(st["max_soc"]) if st["max_soc"] is not None else None,
                    "avg_value": round(float(st["avg_soc"]), 2) if st["avg_soc"] is not None else None,
                    "min_voltage": float(st["min_v"]) if st["min_v"] is not None else None,
                    "max_voltage": float(st["max_v"]) if st["max_v"] is not None else None,
                    "max_delta_mv": int(st["max_delta"]) if st["max_delta"] is not None else None,
                    "first_timestamp": float(st["first_ts"]) if st["first_ts"] is not None else None,
                    "last_timestamp": float(st["last_ts"]) if st["last_ts"] is not None else None,
                    "error_count": int(st["fault_cnt"] or 0),
                }

            return total, [dict(r) for r in rows], stats

        total, records, stats = await self.db.run_in_session(_query, read_only=True)
        res: Dict[str, Any] = {
            "total": total,
            "limit": limit,
            "offset": offset,
            "data": records,
        }
        if include_stats:
            res["stats"] = stats
        return res

    async def query_actuators(
        self,
        *,
        device_id: Optional[str] = None,
        device_ids: Optional[List[str]] = None,
        source: Optional[str] = None,
        state: Optional[str] = None,
        user_id: Optional[str] = None,
        q: Optional[str] = None,
        hours: Optional[float] = None,
        from_ts: Optional[float] = None,
        to_ts: Optional[float] = None,
        order: str = "desc",
        limit: int = 50,
        offset: int = 0,
        include_stats: bool = False,
    ) -> Dict[str, Any]:
        eff_from, eff_to = self._resolve_time_bounds(from_ts, to_ts, hours)
        merged_devices = self._normalize_id_list(device_id, device_ids)
        conds = self._build_actuator_conditions(
            device_ids=merged_devices or None,
            source=source,
            state=state,
            user_id=user_id,
            q=q,
            from_ts=eff_from,
            to_ts=eff_to,
        )
        order_clause = ActuatorHistoryModel.timestamp.asc() if order == "asc" else ActuatorHistoryModel.timestamp.desc()

        def _query(session):
            stmt_count = select(func.count(ActuatorHistoryModel.id))
            stmt_data = select(
                ActuatorHistoryModel.id,
                ActuatorHistoryModel.timestamp,
                ActuatorHistoryModel.device_id,
                ActuatorHistoryModel.state,
                ActuatorHistoryModel.source,
                ActuatorHistoryModel.user_id,
            ).order_by(order_clause, ActuatorHistoryModel.id.desc())

            if conds:
                stmt_count = stmt_count.where(*conds)
                stmt_data = stmt_data.where(*conds)

            total = int(session.scalar(stmt_count) or 0)
            rows = session.execute(stmt_data.limit(limit).offset(offset)).mappings().all()

            stats = None
            if include_stats:
                st = session.execute(
                    select(
                        func.count(ActuatorHistoryModel.id).label("cnt"),
                        func.min(ActuatorHistoryModel.timestamp).label("first_ts"),
                        func.max(ActuatorHistoryModel.timestamp).label("last_ts"),
                    ).where(*conds)
                ).mappings().one()
                stats = {
                    "count": int(st["cnt"] or 0),
                    "first_timestamp": float(st["first_ts"]) if st["first_ts"] is not None else None,
                    "last_timestamp": float(st["last_ts"]) if st["last_ts"] is not None else None,
                }
            return total, [dict(r) for r in rows], stats

        total, records, stats = await self.db.run_in_session(_query, read_only=True)
        res: Dict[str, Any] = {"total": total, "limit": limit, "offset": offset, "data": records}
        if include_stats:
            res["stats"] = stats
        return res

    async def query_nodes(
        self,
        *,
        node_id: Optional[str] = None,
        node_ids: Optional[List[str]] = None,
        event: Optional[str] = None,
        driver: Optional[str] = None,
        hours: Optional[float] = None,
        from_ts: Optional[float] = None,
        to_ts: Optional[float] = None,
        order: str = "desc",
        limit: int = 50,
        offset: int = 0,
        include_stats: bool = False,
    ) -> Dict[str, Any]:
        eff_from, eff_to = self._resolve_time_bounds(from_ts, to_ts, hours)
        merged_nodes = self._normalize_id_list(node_id, node_ids)
        conds = self._build_node_conditions(
            node_ids=merged_nodes or None,
            event=event,
            driver=driver,
            from_ts=eff_from,
            to_ts=eff_to,
        )
        order_clause = NodeHistoryModel.timestamp.asc() if order == "asc" else NodeHistoryModel.timestamp.desc()

        def _query(session):
            stmt_count = select(func.count(NodeHistoryModel.id))
            stmt_data = select(
                NodeHistoryModel.id,
                NodeHistoryModel.timestamp,
                NodeHistoryModel.node_id,
                NodeHistoryModel.host,
                NodeHistoryModel.port,
                NodeHistoryModel.driver,
                NodeHistoryModel.event,
            ).order_by(order_clause, NodeHistoryModel.id.desc())

            if conds:
                stmt_count = stmt_count.where(*conds)
                stmt_data = stmt_data.where(*conds)

            total = int(session.scalar(stmt_count) or 0)
            rows = session.execute(stmt_data.limit(limit).offset(offset)).mappings().all()

            stats = None
            if include_stats:
                st = session.execute(
                    select(
                        func.count(NodeHistoryModel.id).label("cnt"),
                        func.min(NodeHistoryModel.timestamp).label("first_ts"),
                        func.max(NodeHistoryModel.timestamp).label("last_ts"),
                    ).where(*conds)
                ).mappings().one()
                stats = {
                    "count": int(st["cnt"] or 0),
                    "first_timestamp": float(st["first_ts"]) if st["first_ts"] is not None else None,
                    "last_timestamp": float(st["last_ts"]) if st["last_ts"] is not None else None,
                }
            return total, [dict(r) for r in rows], stats

        total, records, stats = await self.db.run_in_session(_query, read_only=True)
        res: Dict[str, Any] = {"total": total, "limit": limit, "offset": offset, "data": records}
        if include_stats:
            res["stats"] = stats
        return res

    async def query_schedules(
        self,
        *,
        schedule_id: Optional[str] = None,
        device_id: Optional[str] = None,
        device_ids: Optional[List[str]] = None,
        event_type: Optional[str] = None,
        status: Optional[str] = None,
        hours: Optional[float] = None,
        from_ts: Optional[float] = None,
        to_ts: Optional[float] = None,
        order: str = "desc",
        limit: int = 50,
        offset: int = 0,
        include_stats: bool = False,
    ) -> Dict[str, Any]:
        eff_from, eff_to = self._resolve_time_bounds(from_ts, to_ts, hours)
        merged_devices = self._normalize_id_list(device_id, device_ids)
        conds = self._build_schedule_conditions(
            schedule_id=schedule_id,
            device_ids=merged_devices or None,
            event_type=event_type,
            status=status,
            from_ts=eff_from,
            to_ts=eff_to,
        )
        order_clause = ScheduleHistoryModel.timestamp.asc() if order == "asc" else ScheduleHistoryModel.timestamp.desc()

        def _query(session):
            stmt_count = select(func.count(ScheduleHistoryModel.id))
            stmt_data = select(
                ScheduleHistoryModel.id,
                ScheduleHistoryModel.timestamp,
                ScheduleHistoryModel.schedule_id,
                ScheduleHistoryModel.device_id,
                ScheduleHistoryModel.action,
                ScheduleHistoryModel.event_type,
                ScheduleHistoryModel.duration,
                ScheduleHistoryModel.status,
            ).order_by(order_clause, ScheduleHistoryModel.id.desc())

            if conds:
                stmt_count = stmt_count.where(*conds)
                stmt_data = stmt_data.where(*conds)

            total = int(session.scalar(stmt_count) or 0)
            rows = session.execute(stmt_data.limit(limit).offset(offset)).mappings().all()

            stats = None
            if include_stats:
                st = session.execute(
                    select(
                        func.count(ScheduleHistoryModel.id).label("cnt"),
                        func.min(ScheduleHistoryModel.timestamp).label("first_ts"),
                        func.max(ScheduleHistoryModel.timestamp).label("last_ts"),
                    ).where(*conds)
                ).mappings().one()
                stats = {
                    "count": int(st["cnt"] or 0),
                    "first_timestamp": float(st["first_ts"]) if st["first_ts"] is not None else None,
                    "last_timestamp": float(st["last_ts"]) if st["last_ts"] is not None else None,
                }
            return total, [dict(r) for r in rows], stats

        total, records, stats = await self.db.run_in_session(_query, read_only=True)
        res: Dict[str, Any] = {"total": total, "limit": limit, "offset": offset, "data": records}
        if include_stats:
            res["stats"] = stats
        return res

    async def query_events(
        self,
        *,
        topic: Optional[str] = None,
        sender: Optional[str] = None,
        q: Optional[str] = None,
        hours: Optional[float] = None,
        from_ts: Optional[float] = None,
        to_ts: Optional[float] = None,
        order: str = "desc",
        limit: int = 50,
        offset: int = 0,
        include_stats: bool = False,
    ) -> Dict[str, Any]:
        eff_from, eff_to = self._resolve_time_bounds(from_ts, to_ts, hours)
        conds = self._build_event_conditions(
            topic=topic,
            sender=sender,
            q=q,
            from_ts=eff_from,
            to_ts=eff_to,
        )
        order_clause = EventModel.timestamp.asc() if order == "asc" else EventModel.timestamp.desc()

        def _query(session):
            stmt_count = select(func.count(EventModel.id))
            stmt_data = select(
                EventModel.id,
                EventModel.timestamp,
                EventModel.topic,
                EventModel.sender,
                EventModel.payload,
            ).order_by(order_clause, EventModel.id.desc())

            if conds:
                stmt_count = stmt_count.where(*conds)
                stmt_data = stmt_data.where(*conds)

            total = int(session.scalar(stmt_count) or 0)
            rows = session.execute(stmt_data.limit(limit).offset(offset)).mappings().all()

            stats = None
            if include_stats:
                st = session.execute(
                    select(
                        func.count(EventModel.id).label("cnt"),
                        func.min(EventModel.timestamp).label("first_ts"),
                        func.max(EventModel.timestamp).label("last_ts"),
                    ).where(*conds)
                ).mappings().one()
                stats = {
                    "count": int(st["cnt"] or 0),
                    "first_timestamp": float(st["first_ts"]) if st["first_ts"] is not None else None,
                    "last_timestamp": float(st["last_ts"]) if st["last_ts"] is not None else None,
                }
            return total, [dict(r) for r in rows], stats

        total, records, stats = await self.db.run_in_session(_query, read_only=True)
        res: Dict[str, Any] = {"total": total, "limit": limit, "offset": offset, "data": records}
        if include_stats:
            res["stats"] = stats
        return res

    # ------------------------------------------------------------------
    # Destructive & Lifecycle Operations (Delete, Rename, Compact, Vacuum)
    # ------------------------------------------------------------------

    def _conditions_for_table(
        self,
        table: str,
        *,
        ids: Optional[List[int]] = None,
        from_ts: Optional[float] = None,
        to_ts: Optional[float] = None,
        device_ids: Optional[List[str]] = None,
        battery_ids: Optional[List[str]] = None,
        node_ids: Optional[List[str]] = None,
        schedule_id: Optional[str] = None,
        topic: Optional[str] = None,
        sender: Optional[str] = None,
        source: Optional[str] = None,
        status: Optional[str] = None,
        unit: Optional[str] = None,
        charge_state: Optional[str] = None,
        event: Optional[str] = None,
        event_type: Optional[str] = None,
        q: Optional[str] = None,
        only_errors: bool = False,
        min_value: Optional[float] = None,
        max_value: Optional[float] = None,
        outside_range: bool = False,
    ) -> List[Any]:
        if table == "measurements":
            return self._build_measurement_conditions(
                ids=ids,
                device_ids=device_ids,
                from_ts=from_ts,
                to_ts=to_ts,
                status=status,
                only_errors=only_errors,
                unit=unit,
                min_value=min_value,
                max_value=max_value,
                outside_range=outside_range,
            )
        if table == "batteries":
            return self._build_battery_conditions(
                ids=ids,
                battery_ids=battery_ids or device_ids,
                from_ts=from_ts,
                to_ts=to_ts,
                charge_state=charge_state,
                only_faults=only_errors,
                min_soc=min_value,
                max_soc=max_value,
                outside_range=outside_range,
            )
        if table == "actuators":
            return self._build_actuator_conditions(
                ids=ids,
                device_ids=device_ids,
                source=source,
                state=status,
                q=q,
                from_ts=from_ts,
                to_ts=to_ts,
            )
        if table == "nodes":
            return self._build_node_conditions(
                ids=ids,
                node_ids=node_ids or device_ids,
                event=event or status,
                only_errors=only_errors,
                from_ts=from_ts,
                to_ts=to_ts,
            )
        if table == "schedules":
            return self._build_schedule_conditions(
                ids=ids,
                schedule_id=schedule_id,
                device_ids=device_ids,
                event_type=event_type,
                status=status,
                only_errors=only_errors,
                from_ts=from_ts,
                to_ts=to_ts,
            )
        if table == "events":
            return self._build_event_conditions(
                ids=ids,
                topic=topic,
                sender=sender,
                q=q,
                from_ts=from_ts,
                to_ts=to_ts,
            )
        raise ValueError(f"Tabla histórica no soportada: '{table}'.")

    def _record_audit_in_session(self, session, operation: str, details: Dict[str, Any]) -> None:
        payload = {"operation": operation, **details}
        session.add(
            EventModel(
                timestamp=time.time(),
                topic="storage.data_modified",
                sender="HistoryRepository",
                payload=json.dumps(payload, default=str),
            )
        )

    async def delete_single_record(self, table: str, record_id: int) -> Dict[str, Any]:
        if table not in self.TABLE_MODELS:
            raise ValueError(f"Tabla histórica no permitida: '{table}'.")
        model = self.TABLE_MODELS[table]

        async with self._get_maint_lock():
            def _delete(session):
                existing = session.scalar(select(model.id).where(model.id == record_id))
                if existing is None:
                    return False
                session.execute(delete(model).where(model.id == record_id))
                self._record_audit_in_session(
                    session,
                    "delete_single",
                    {"table": table, "record_id": record_id, "deleted_count": 1},
                )
                return True

            found = await self.db.run_in_session(_delete, read_only=False)
            if not found:
                raise KeyError(f"Registro #{record_id} no encontrado en '{table}'.")
            return {
                "success": True,
                "table": table,
                "deleted_id": record_id,
                "deleted_count": 1,
            }

    async def delete_records(
        self,
        *,
        tables: List[str],
        ids: Optional[List[int]] = None,
        from_ts: Optional[float] = None,
        to_ts: Optional[float] = None,
        device_ids: Optional[List[str]] = None,
        battery_ids: Optional[List[str]] = None,
        node_ids: Optional[List[str]] = None,
        schedule_id: Optional[str] = None,
        topic: Optional[str] = None,
        sender: Optional[str] = None,
        source: Optional[str] = None,
        status: Optional[str] = None,
        unit: Optional[str] = None,
        charge_state: Optional[str] = None,
        event: Optional[str] = None,
        event_type: Optional[str] = None,
        q: Optional[str] = None,
        only_errors: bool = False,
        min_value: Optional[float] = None,
        max_value: Optional[float] = None,
        outside_range: bool = False,
        confirm_delete_all: bool = False,
        dry_run: bool = True,
    ) -> Dict[str, Any]:
        if not tables:
            raise ValueError("Debe seleccionar al menos una tabla histórica.")
        dedup_tables = []
        for t in tables:
            if t not in self.TABLE_MODELS:
                raise ValueError(f"Tabla histórica no permitida: '{t}'.")
            if t not in dedup_tables:
                dedup_tables.append(t)

        if ids is not None:
            if len(dedup_tables) != 1:
                raise ValueError("El borrado por lista de IDs requiere especificar una única tabla.")
            if len(ids) == 0:
                raise ValueError("La lista de IDs a borrar no puede estar vacía.")
            if len(ids) > 5000:
                raise ValueError("Máximo 5000 IDs por lote de borrado.")

        if (min_value is not None or max_value is not None) and any(
            t not in NUMERIC_FILTER_TABLES for t in dedup_tables
        ):
            raise ValueError(
                "Los filtros de valor numérico (min_value / max_value) solo son aplicables a 'measurements' y 'batteries'."
            )

        eff_from, eff_to = self._resolve_time_bounds(from_ts, to_ts, None)

        has_any_filter = bool(
            ids
            or eff_from is not None
            or eff_to is not None
            or device_ids
            or battery_ids
            or node_ids
            or schedule_id
            or topic
            or sender
            or source
            or status
            or unit
            or charge_state
            or event
            or event_type
            or (q and q.strip())
            or only_errors
            or min_value is not None
            or max_value is not None
        )
        if not has_any_filter and not confirm_delete_all:
            raise ValueError(
                "Por seguridad, indica al menos un criterio de filtrado (periodo, dispositivo, IDs o anomalías) "
                "o confirma explícitamente el vaciado completo (confirm_delete_all=true)."
            )

        def _compute_preview(session) -> Tuple[int, List[Dict[str, Any]], Dict[str, List[Any]]]:
            total_matched = 0
            breakdown: List[Dict[str, Any]] = []
            conds_by_table: Dict[str, List[Any]] = {}

            for tbl in dedup_tables:
                model = self.TABLE_MODELS[tbl]
                entity_col_name = self.ENTITY_COLUMNS[tbl]
                entity_col = getattr(model, entity_col_name)
                conds = self._conditions_for_table(
                    tbl,
                    ids=ids,
                    from_ts=eff_from,
                    to_ts=eff_to,
                    device_ids=device_ids,
                    battery_ids=battery_ids,
                    node_ids=node_ids,
                    schedule_id=schedule_id,
                    topic=topic,
                    sender=sender,
                    source=source,
                    status=status,
                    unit=unit,
                    charge_state=charge_state,
                    event=event,
                    event_type=event_type,
                    q=q,
                    only_errors=only_errors,
                    min_value=min_value,
                    max_value=max_value,
                    outside_range=outside_range,
                )
                conds_by_table[tbl] = conds

                agg = session.execute(
                    select(
                        func.count(model.id).label("cnt"),
                        func.min(model.timestamp).label("first_ts"),
                        func.max(model.timestamp).label("last_ts"),
                    ).where(*conds)
                ).mappings().one()

                cnt = int(agg["cnt"] or 0)
                total_matched += cnt

                ent_rows = []
                if cnt > 0:
                    raw_ents = session.execute(
                        select(entity_col.label("entity"), func.count(model.id).label("ecnt"))
                        .where(*conds)
                        .group_by(entity_col)
                        .order_by(func.count(model.id).desc())
                        .limit(20)
                    ).mappings().all()
                    ent_rows = [{"entity": str(er["entity"]), "count": int(er["ecnt"])} for er in raw_ents]

                breakdown.append(
                    {
                        "table": tbl,
                        "matched_count": cnt,
                        "first_timestamp": float(agg["first_ts"]) if agg["first_ts"] is not None else None,
                        "last_timestamp": float(agg["last_ts"]) if agg["last_ts"] is not None else None,
                        "entities": ent_rows,
                    }
                )

            return total_matched, breakdown, conds_by_table

        if dry_run:
            total_matched, breakdown, _ = await self.db.run_in_session(
                lambda s: _compute_preview(s),
                read_only=True,
            )
            return {
                "dry_run": True,
                "total_matched": total_matched,
                "total_deleted": 0,
                "breakdown": breakdown,
            }

        async with self._get_maint_lock():
            def _execute_delete(session):
                total_matched, breakdown, conds_by_table = _compute_preview(session)
                total_deleted = 0
                for item in breakdown:
                    tbl = item["table"]
                    if item["matched_count"] <= 0:
                        item["deleted_count"] = 0
                        continue
                    model = self.TABLE_MODELS[tbl]
                    conds = conds_by_table[tbl]
                    res = session.execute(delete(model).where(*conds))
                    del_cnt = int(res.rowcount if res.rowcount is not None and res.rowcount >= 0 else item["matched_count"])
                    item["deleted_count"] = del_cnt
                    total_deleted += del_cnt

                if total_deleted > 0:
                    self._record_audit_in_session(
                        session,
                        "delete_records",
                        {
                            "tables": dedup_tables,
                            "total_deleted": total_deleted,
                            "from_ts": eff_from,
                            "to_ts": eff_to,
                            "device_ids": device_ids,
                            "battery_ids": battery_ids,
                            "only_errors": only_errors,
                            "ids_count": len(ids) if ids else None,
                        },
                    )
                return total_matched, total_deleted, breakdown

            total_matched, total_deleted, breakdown = await self.db.run_in_session(
                _execute_delete,
                read_only=False,
            )
            if total_deleted > 0:
                await self._checkpoint_sqlite("PASSIVE")

            return {
                "dry_run": False,
                "total_matched": total_matched,
                "total_deleted": total_deleted,
                "breakdown": breakdown,
            }

    async def rename_entity(
        self,
        *,
        table: str,
        old_id: str,
        new_id: str,
        dry_run: bool = True,
    ) -> Dict[str, Any]:
        allowed_rename = {"measurements", "batteries", "actuators", "schedules", "nodes"}
        if table not in allowed_rename:
            raise ValueError(f"La migración de ID solo está permitida en {sorted(allowed_rename)}.")

        src = (old_id or "").strip()
        dst = (new_id or "").strip()
        if not src or not dst:
            raise ValueError("Tanto 'old_id' como 'new_id' son obligatorios.")
        if src == dst:
            raise ValueError("'old_id' y 'new_id' deben ser diferentes.")
        if len(dst) > 64:
            raise ValueError("El nuevo identificador no puede superar 64 caracteres.")

        model = self.TABLE_MODELS[table]
        col_name = self.ENTITY_COLUMNS[table]
        col = getattr(model, col_name)

        if dry_run:
            def _preview(session):
                agg = session.execute(
                    select(
                        func.count(model.id).label("cnt"),
                        func.min(model.timestamp).label("first_ts"),
                        func.max(model.timestamp).label("last_ts"),
                    ).where(col == src)
                ).mappings().one()
                return {
                    "dry_run": True,
                    "table": table,
                    "old_id": src,
                    "new_id": dst,
                    "matched_count": int(agg["cnt"] or 0),
                    "updated_count": 0,
                    "first_timestamp": float(agg["first_ts"]) if agg["first_ts"] is not None else None,
                    "last_timestamp": float(agg["last_ts"]) if agg["last_ts"] is not None else None,
                }

            return await self.db.run_in_session(_preview, read_only=True)

        async with self._get_maint_lock():
            def _apply(session):
                agg = session.execute(
                    select(
                        func.count(model.id).label("cnt"),
                        func.min(model.timestamp).label("first_ts"),
                        func.max(model.timestamp).label("last_ts"),
                    ).where(col == src)
                ).mappings().one()
                matched = int(agg["cnt"] or 0)
                updated = 0
                if matched > 0:
                    res = session.execute(update(model).where(col == src).values({col_name: dst}))
                    updated = int(res.rowcount if res.rowcount is not None and res.rowcount >= 0 else matched)
                    self._record_audit_in_session(
                        session,
                        "rename_entity",
                        {"table": table, "old_id": src, "new_id": dst, "updated_count": updated},
                    )
                return {
                    "dry_run": False,
                    "table": table,
                    "old_id": src,
                    "new_id": dst,
                    "matched_count": matched,
                    "updated_count": updated,
                    "first_timestamp": float(agg["first_ts"]) if agg["first_ts"] is not None else None,
                    "last_timestamp": float(agg["last_ts"]) if agg["last_ts"] is not None else None,
                }

            return await self.db.run_in_session(_apply, read_only=False)

    async def compact_history(
        self,
        *,
        table: str = "measurements",
        older_than_days: Optional[float] = 14.0,
        before_ts: Optional[float] = None,
        bucket_seconds: int = 900,
        entity_ids: Optional[List[str]] = None,
        dry_run: bool = True,
    ) -> Dict[str, Any]:
        if table not in ("measurements", "batteries"):
            raise ValueError("La compactación por downsampling solo es aplicable a 'measurements' y 'batteries'.")
        if bucket_seconds < 60 or bucket_seconds > 86400:
            raise ValueError("'bucket_seconds' debe estar entre 60 (1 min) y 86400 (24 h).")

        if before_ts is not None:
            cutoff_ts = float(before_ts)
        elif older_than_days is not None and older_than_days >= 0:
            cutoff_ts = time.time() - (float(older_than_days) * 86400.0)
        else:
            raise ValueError("Debe especificar 'older_than_days' o 'before_ts'.")

        cleaned_ids = self._normalize_id_list(None, entity_ids)
        step = int(bucket_seconds)

        if table == "measurements":
            conds = [
                MeasurementModel.timestamp < cutoff_ts,
                MeasurementModel.status == "OK",
                MeasurementModel.value.is_not(None),
            ]
            if cleaned_ids:
                conds.append(MeasurementModel.device_id.in_(cleaned_ids))

            bucket_expr = (func.cast(MeasurementModel.timestamp / float(step), Integer) * step).label("b_ts")

            def _preview_meas(session):
                before_cnt = int(
                    session.scalar(select(func.count(MeasurementModel.id)).where(*conds)) or 0
                )
                if before_cnt == 0:
                    return 0, 0
                subq = (
                    select(
                        MeasurementModel.device_id,
                        MeasurementModel.unit,
                        bucket_expr,
                    )
                    .where(*conds)
                    .group_by(MeasurementModel.device_id, MeasurementModel.unit, bucket_expr)
                    .subquery()
                )
                after_cnt = int(session.scalar(select(func.count()).select_from(subq)) or 0)
                return before_cnt, after_cnt

            if dry_run:
                before_cnt, after_cnt = await self.db.run_in_session(_preview_meas, read_only=True)
                return {
                    "dry_run": True,
                    "table": table,
                    "cutoff_timestamp": cutoff_ts,
                    "bucket_seconds": step,
                    "rows_before": before_cnt,
                    "rows_after": after_cnt,
                    "rows_saved": max(0, before_cnt - after_cnt),
                }

            async with self._get_maint_lock():
                def _apply_meas(session):
                    before_cnt, after_cnt = _preview_meas(session)
                    saved = max(0, before_cnt - after_cnt)
                    if saved == 0:
                        return before_cnt, after_cnt, 0

                    agg_rows = session.execute(
                        select(
                            MeasurementModel.device_id,
                            MeasurementModel.unit,
                            bucket_expr,
                            func.avg(MeasurementModel.value).label("avg_val"),
                        )
                        .where(*conds)
                        .group_by(MeasurementModel.device_id, MeasurementModel.unit, bucket_expr)
                        .order_by(bucket_expr.asc())
                    ).mappings().all()

                    session.execute(delete(MeasurementModel).where(*conds))

                    payloads = [
                        {
                            "timestamp": float(r["b_ts"]),
                            "device_id": r["device_id"],
                            "value": round(float(r["avg_val"]), 4),
                            "unit": r["unit"],
                            "status": "OK",
                        }
                        for r in agg_rows
                    ]
                    for idx in range(0, len(payloads), 1000):
                        session.execute(insert(MeasurementModel), payloads[idx : idx + 1000])

                    self._record_audit_in_session(
                        session,
                        "compact_history",
                        {
                            "table": table,
                            "cutoff_ts": cutoff_ts,
                            "bucket_seconds": step,
                            "rows_before": before_cnt,
                            "rows_after": len(payloads),
                            "rows_saved": before_cnt - len(payloads),
                        },
                    )
                    return before_cnt, len(payloads), before_cnt - len(payloads)

                before_cnt, after_cnt, saved = await self.db.run_in_session(_apply_meas, read_only=False)
                if saved > 0:
                    await self._checkpoint_sqlite("PASSIVE")
                return {
                    "dry_run": False,
                    "table": table,
                    "cutoff_timestamp": cutoff_ts,
                    "bucket_seconds": step,
                    "rows_before": before_cnt,
                    "rows_after": after_cnt,
                    "rows_saved": saved,
                }

        # BatteryHistoryModel compaction (preserves has_fault != 0 rows untouched!)
        bat_conds = [
            BatteryHistoryModel.timestamp < cutoff_ts,
            BatteryHistoryModel.has_fault == 0,
        ]
        if cleaned_ids:
            bat_conds.append(BatteryHistoryModel.battery_id.in_(cleaned_ids))

        bat_bucket_expr = (func.cast(BatteryHistoryModel.timestamp / float(step), Integer) * step).label("b_ts")

        def _preview_bat(session):
            before_cnt = int(
                session.scalar(select(func.count(BatteryHistoryModel.id)).where(*bat_conds)) or 0
            )
            if before_cnt == 0:
                return 0, 0
            subq = (
                select(
                    BatteryHistoryModel.battery_id,
                    BatteryHistoryModel.provider,
                    bat_bucket_expr,
                )
                .where(*bat_conds)
                .group_by(BatteryHistoryModel.battery_id, BatteryHistoryModel.provider, bat_bucket_expr)
                .subquery()
            )
            after_cnt = int(session.scalar(select(func.count()).select_from(subq)) or 0)
            return before_cnt, after_cnt

        if dry_run:
            before_cnt, after_cnt = await self.db.run_in_session(_preview_bat, read_only=True)
            return {
                "dry_run": True,
                "table": table,
                "cutoff_timestamp": cutoff_ts,
                "bucket_seconds": step,
                "rows_before": before_cnt,
                "rows_after": after_cnt,
                "rows_saved": max(0, before_cnt - after_cnt),
            }

        async with self._get_maint_lock():
            def _apply_bat(session):
                before_cnt, after_cnt = _preview_bat(session)
                saved = max(0, before_cnt - after_cnt)
                if saved == 0:
                    return before_cnt, after_cnt, 0

                agg_rows = session.execute(
                    select(
                        BatteryHistoryModel.battery_id,
                        BatteryHistoryModel.provider,
                        bat_bucket_expr,
                        func.avg(BatteryHistoryModel.soc_percent).label("soc"),
                        func.avg(BatteryHistoryModel.voltage_v).label("volt"),
                        func.avg(BatteryHistoryModel.current_a).label("curr"),
                        func.avg(BatteryHistoryModel.power_w).label("pwr"),
                        func.avg(BatteryHistoryModel.remaining_ah).label("rem_ah"),
                        func.avg(BatteryHistoryModel.temperature_c).label("temp"),
                        func.min(BatteryHistoryModel.cell_min_mv).label("c_min"),
                        func.max(BatteryHistoryModel.cell_max_mv).label("c_max"),
                        func.max(BatteryHistoryModel.cell_delta_mv).label("c_delta"),
                        func.max(BatteryHistoryModel.charge_state).label("c_state"),
                    )
                    .where(*bat_conds)
                    .group_by(BatteryHistoryModel.battery_id, BatteryHistoryModel.provider, bat_bucket_expr)
                    .order_by(bat_bucket_expr.asc())
                ).mappings().all()

                session.execute(delete(BatteryHistoryModel).where(*bat_conds))

                payloads = [
                    {
                        "timestamp": float(r["b_ts"]),
                        "battery_id": r["battery_id"],
                        "provider": r["provider"] or "unknown",
                        "soc_percent": round(float(r["soc"]), 2),
                        "voltage_v": round(float(r["volt"]), 3),
                        "current_a": round(float(r["curr"] or 0.0), 3),
                        "power_w": round(float(r["pwr"] or 0.0), 2),
                        "remaining_ah": round(float(r["rem_ah"]), 2) if r["rem_ah"] is not None else None,
                        "temperature_c": round(float(r["temp"]), 2) if r["temp"] is not None else None,
                        "cell_min_mv": int(r["c_min"]) if r["c_min"] is not None else None,
                        "cell_max_mv": int(r["c_max"]) if r["c_max"] is not None else None,
                        "cell_delta_mv": int(r["c_delta"]) if r["c_delta"] is not None else None,
                        "charge_state": str(r["c_state"] or "idle"),
                        "has_fault": 0,
                        "protection_mask": 0,
                    }
                    for r in agg_rows
                ]
                for idx in range(0, len(payloads), 1000):
                    session.execute(insert(BatteryHistoryModel), payloads[idx : idx + 1000])

                self._record_audit_in_session(
                    session,
                    "compact_history",
                    {
                        "table": table,
                        "cutoff_ts": cutoff_ts,
                        "bucket_seconds": step,
                        "rows_before": before_cnt,
                        "rows_after": len(payloads),
                        "rows_saved": before_cnt - len(payloads),
                    },
                )
                return before_cnt, len(payloads), before_cnt - len(payloads)

            before_cnt, after_cnt, saved = await self.db.run_in_session(_apply_bat, read_only=False)
            if saved > 0:
                await self._checkpoint_sqlite("PASSIVE")
            return {
                "dry_run": False,
                "table": table,
                "cutoff_timestamp": cutoff_ts,
                "bucket_seconds": step,
                "rows_before": before_cnt,
                "rows_after": after_cnt,
                "rows_saved": saved,
            }

    async def purge_by_retention(
        self,
        *,
        retention_days: int = 30,
        tables: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        target_tables = tables or list(ALLOWED_HISTORY_TABLES)
        for t in target_tables:
            if t not in self.TABLE_MODELS:
                raise ValueError(f"Tabla histórica no permitida: '{t}'.")

        cutoff = time.time() - (int(retention_days) * 86400.0)
        async with self._get_maint_lock():
            def _purge(session):
                deleted_by_table: Dict[str, int] = {}
                total_deleted = 0
                for tbl in target_tables:
                    model = self.TABLE_MODELS[tbl]
                    res = session.execute(delete(model).where(model.timestamp < cutoff))
                    cnt = int(res.rowcount if res.rowcount is not None and res.rowcount >= 0 else 0)
                    deleted_by_table[tbl] = cnt
                    total_deleted += cnt
                if total_deleted > 0:
                    self._record_audit_in_session(
                        session,
                        "purge_retention",
                        {
                            "retention_days": retention_days,
                            "tables": target_tables,
                            "total_deleted": total_deleted,
                        },
                    )
                return total_deleted, deleted_by_table

            total_deleted, deleted_by_table = await self.db.run_in_session(_purge, read_only=False)
            await self._checkpoint_sqlite("TRUNCATE")
            return {
                "success": True,
                "retention_days": retention_days,
                "tables": target_tables,
                "total_deleted": total_deleted,
                "deleted_by_table": deleted_by_table,
                "message": f"Registros históricos anteriores a {retention_days} días purgados exitosamente ({total_deleted} eliminados).",
            }

    async def run_maintenance(self, action: str = "checkpoint") -> Dict[str, Any]:
        if action not in ("checkpoint", "vacuum"):
            raise ValueError("La acción de mantenimiento debe ser 'checkpoint' o 'vacuum'.")

        async with self._get_maint_lock():
            before_disk = self._get_disk_usage_sync()

            if self._sqlite_file_paths() and self.db.engine:
                def _exec_maint():
                    with self.db.engine.connect() as conn:
                        conn.execute(text("PRAGMA wal_checkpoint(TRUNCATE);"))
                        conn.commit()
                    if action == "vacuum":
                        with self.db.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as vconn:
                            vconn.execute(text("VACUUM;"))

                loop = asyncio.get_running_loop()
                await loop.run_in_executor(None, _exec_maint)

            after_disk = self._get_disk_usage_sync()
            reclaimed = max(0, before_disk["total_bytes"] - after_disk["total_bytes"])

            def _audit(session):
                self._record_audit_in_session(
                    session,
                    f"sqlite_{action}",
                    {
                        "bytes_before": before_disk["total_bytes"],
                        "bytes_after": after_disk["total_bytes"],
                        "reclaimed_bytes": reclaimed,
                    },
                )

            await self.db.run_in_session(_audit, read_only=False)

            return {
                "success": True,
                "action": action,
                "disk_before": before_disk,
                "disk_after": after_disk,
                "reclaimed_bytes": reclaimed,
                "message": (
                    "Compactación física SQLite (VACUUM + WAL Checkpoint) completada."
                    if action == "vacuum"
                    else "Sincronización y truncado de registro WAL completado."
                ),
            }

    # ------------------------------------------------------------------
    # Streaming Export (CSV & JSON)
    # ------------------------------------------------------------------

    async def fetch_export_batch(
        self,
        *,
        table: str,
        conds: List[Any],
        order: str,
        batch_size: int,
        offset: int,
    ) -> List[Dict[str, Any]]:
        model = self.TABLE_MODELS[table]
        order_clause = model.timestamp.asc() if order == "asc" else model.timestamp.desc()
        cols = [getattr(model, c) for c in self.EXPORT_COLUMNS[table] if c != "iso_utc"]

        def _fetch(session):
            stmt = select(*cols).order_by(order_clause, model.id.desc())
            if conds:
                stmt = stmt.where(*conds)
            rows = session.execute(stmt.limit(batch_size).offset(offset)).mappings().all()
            return [dict(r) for r in rows]

        return await self.db.run_in_session(_fetch, read_only=True)

    async def stream_export(
        self,
        *,
        table: str,
        fmt: str = "csv",
        ids: Optional[List[int]] = None,
        hours: Optional[float] = None,
        from_ts: Optional[float] = None,
        to_ts: Optional[float] = None,
        device_ids: Optional[List[str]] = None,
        battery_ids: Optional[List[str]] = None,
        node_ids: Optional[List[str]] = None,
        schedule_id: Optional[str] = None,
        topic: Optional[str] = None,
        sender: Optional[str] = None,
        source: Optional[str] = None,
        status: Optional[str] = None,
        unit: Optional[str] = None,
        charge_state: Optional[str] = None,
        event: Optional[str] = None,
        event_type: Optional[str] = None,
        q: Optional[str] = None,
        only_errors: bool = False,
        min_value: Optional[float] = None,
        max_value: Optional[float] = None,
        outside_range: bool = False,
        order: str = "desc",
        max_rows: int = 250000,
    ):
        if table not in self.TABLE_MODELS:
            raise ValueError(f"Tabla histórica no permitida: '{table}'.")
        if fmt not in ("csv", "json"):
            raise ValueError("Formato de exportación no soportado (use 'csv' o 'json').")

        eff_from, eff_to = self._resolve_time_bounds(from_ts, to_ts, hours)
        conds = self._conditions_for_table(
            table,
            ids=ids,
            from_ts=eff_from,
            to_ts=eff_to,
            device_ids=device_ids,
            battery_ids=battery_ids,
            node_ids=node_ids,
            schedule_id=schedule_id,
            topic=topic,
            sender=sender,
            source=source,
            status=status,
            unit=unit,
            charge_state=charge_state,
            event=event,
            event_type=event_type,
            q=q,
            only_errors=only_errors,
            min_value=min_value,
            max_value=max_value,
            outside_range=outside_range,
        )

        headers = self.EXPORT_COLUMNS[table]
        batch_size = 2000

        async def _csv_gen():
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(headers)
            yield buf.getvalue()
            buf.seek(0)
            buf.truncate(0)

            emitted = 0
            offset = 0
            while emitted < max_rows:
                take = min(batch_size, max_rows - emitted)
                batch = await self.fetch_export_batch(
                    table=table,
                    conds=conds,
                    order=order,
                    batch_size=take,
                    offset=offset,
                )
                if not batch:
                    break
                for row in batch:
                    row["iso_utc"] = _iso_utc(row.get("timestamp"))
                    writer.writerow([row.get(h, "") if row.get(h) is not None else "" for h in headers])
                yield buf.getvalue()
                buf.seek(0)
                buf.truncate(0)
                emitted += len(batch)
                offset += len(batch)
                if len(batch) < take:
                    break

        async def _json_gen():
            yield "[\n"
            first = True
            emitted = 0
            offset = 0
            while emitted < max_rows:
                take = min(batch_size, max_rows - emitted)
                batch = await self.fetch_export_batch(
                    table=table,
                    conds=conds,
                    order=order,
                    batch_size=take,
                    offset=offset,
                )
                if not batch:
                    break
                chunks: List[str] = []
                for row in batch:
                    row["iso_utc"] = _iso_utc(row.get("timestamp"))
                    prefix = "  " if first else ",\n  "
                    first = False
                    chunks.append(prefix + json.dumps(row, ensure_ascii=False, default=str))
                yield "".join(chunks)
                emitted += len(batch)
                offset += len(batch)
                if len(batch) < take:
                    break
            yield "\n]\n"

        return _csv_gen() if fmt == "csv" else _json_gen()

