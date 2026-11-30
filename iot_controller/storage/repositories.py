import asyncio
import json
import time
from typing import Any, Dict, List, Optional
from sqlalchemy import delete, text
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
