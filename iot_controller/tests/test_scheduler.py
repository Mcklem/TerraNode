import asyncio
import unittest
from core.device_manager import DeviceManager
from core.event_bus import EventBus
from core.node_manager import NodeManager
from core.pin_manager import PinManager
from core.scheduler import Scheduler


class TestScheduler(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self):
        self.nm = NodeManager()
        self.pm = PinManager()
        self.dm = DeviceManager(self.nm, self.pm)
        self.bus = EventBus()

        node = self.nm.create_node("n1", {"driver": "mock", "host": "127.0.0.1"})
        await node.connect()

        self.dm.initialize_devices({
            "s1": {"type": "ldr", "node": "n1", "pin": "A0", "poll_interval": 1}
        })
        await self.dm.start_all()
        self.scheduler = Scheduler(self.dm, self.bus)

    async def test_scheduler_polling(self):
        events = []

        def _on_event(event):
            events.append(event)

        self.bus.subscribe("device.value_changed", _on_event)

        await self.scheduler.start()
        await asyncio.sleep(1.2)
        await self.scheduler.stop()

        self.assertGreaterEqual(len(events), 1)
        self.assertEqual(events[0].sender, "s1")

    async def test_scheduler_deduplicates_repeated_error_status_events(self):
        """Persistent sensor errors must not flood device.status_changed every poll cycle."""
        status_events = []
        self.bus.subscribe("device.status_changed", lambda e: status_events.append(e))

        sensor = self.dm.get_device("s1")
        call_count = 0

        async def _flaky_read():
            nonlocal call_count
            call_count += 1
            if call_count <= 2:
                return {"id": "s1", "status": "ERROR", "value": None, "unit": "raw"}
            return {"id": "s1", "status": "OK", "value": 420.0, "unit": "raw"}

        sensor.read = _flaky_read
        sensor.poll_interval = 1

        await self.scheduler.start()
        await asyncio.sleep(2.4)
        await self.scheduler.stop()

        # Expect at most 1 ERROR transition + 1 OK recovery transition (never duplicate ERROR spam)
        statuses = [e.payload.get("status") for e in status_events]
        self.assertGreaterEqual(call_count, 2)
        self.assertEqual(statuses.count("ERROR"), 1)
        if call_count >= 3:
            self.assertEqual(statuses, ["ERROR", "OK"])


if __name__ == "__main__":
    unittest.main()
