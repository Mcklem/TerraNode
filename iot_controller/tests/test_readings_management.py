import csv
import io
import json
import os
import tempfile
import time
import unittest
from fastapi.testclient import TestClient

from api.app import create_app
from api.dependencies import system_container
from batteries.manager import BatteryManager
from core.device_manager import DeviceManager
from core.event_bus import EventBus
from core.node_manager import NodeManager
from core.pin_manager import PinManager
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


class TestReadingsManagement(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self):
        self._orig_env = settings.environment
        self._orig_key = settings.api_secret_key
        self._orig_enforce = os.environ.get("ENFORCE_DEV_AUTH")
        settings.environment = "development"
        os.environ["ENFORCE_DEV_AUTH"] = "false"

        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = os.path.join(self.temp_dir.name, "readings_test.db")
        self.db = Database(database_url=self.db_path)
        await self.db.initialize()

        self.nm = NodeManager()
        self.pm = PinManager()
        self.dm = DeviceManager(self.nm, self.pm)
        self.bus = EventBus()
        self.bm = BatteryManager(self.bus, use_mock=True)

        n1 = self.nm.create_node("n1", {"driver": "mock", "host": "127.0.0.1"})
        n2 = self.nm.create_node("n2", {"driver": "mock", "host": "127.0.0.2"})
        await n1.connect()
        await n2.connect()

        self.dm.initialize_devices(
            {
                "soil_01": {"type": "soil_moisture", "node": "n1", "pin": "A0"},
                "ldr_02": {"type": "ldr", "node": "n2", "pin": "A0"},
                "pump_01": {"type": "relay", "node": "n1", "pin": "D5"},
            }
        )
        self.bm.initialize_batteries(
            {
                "bat_01": {"provider": "mock", "name": "Banco Solar", "poll_interval": 60},
            }
        )

        system_container.db = self.db
        system_container.node_manager = self.nm
        system_container.pin_manager = self.pm
        system_container.device_manager = self.dm
        system_container.battery_manager = self.bm

        self.client = TestClient(create_app())

    async def asyncTearDown(self):
        self.db.close()
        self.temp_dir.cleanup()
        settings.environment = self._orig_env
        settings.api_secret_key = self._orig_key
        if self._orig_enforce is None:
            os.environ.pop("ENFORCE_DEV_AUTH", None)
        else:
            os.environ["ENFORCE_DEV_AUTH"] = self._orig_enforce

    async def _seed_rich_dataset(self):
        now = time.time()
        self.base_ts = now - 3600.0  # 1 hour ago

        def _seed(session):
            # Active sensor soil_01: normal values + 1 outlier spike + 1 ERROR
            session.add_all(
                [
                    MeasurementModel(timestamp=self.base_ts + 10, device_id="soil_01", value=40.0, unit="%", status="OK"),
                    MeasurementModel(timestamp=self.base_ts + 20, device_id="soil_01", value=44.0, unit="%", status="OK"),
                    MeasurementModel(timestamp=self.base_ts + 30, device_id="soil_01", value=48.0, unit="%", status="OK"),
                    MeasurementModel(timestamp=self.base_ts + 40, device_id="soil_01", value=999.0, unit="%", status="OK"),
                    MeasurementModel(timestamp=self.base_ts + 50, device_id="soil_01", value=None, unit="%", status="ERROR"),
                    # Sensor on node n2
                    MeasurementModel(timestamp=self.base_ts + 25, device_id="ldr_02", value=520.0, unit="raw", status="OK"),
                    # Orphan sensor (not in DeviceManager)
                    MeasurementModel(timestamp=self.base_ts - 7200, device_id="legacy_temp_old", value=22.5, unit="°C", status="OK"),
                    MeasurementModel(timestamp=self.base_ts - 7100, device_id="legacy_temp_old", value=23.5, unit="°C", status="OK"),
                ]
            )

            # Batteries: normal + 1 BMS fault + 1 orphan battery
            session.add_all(
                [
                    BatteryHistoryModel(
                        timestamp=self.base_ts + 15,
                        battery_id="bat_01",
                        provider="mock",
                        soc_percent=82.0,
                        voltage_v=13.2,
                        current_a=4.5,
                        power_w=59.4,
                        temperature_c=24.0,
                        cell_min_mv=3295,
                        cell_max_mv=3305,
                        cell_delta_mv=10,
                        charge_state="charging",
                        has_fault=0,
                        protection_mask=0,
                    ),
                    BatteryHistoryModel(
                        timestamp=self.base_ts + 45,
                        battery_id="bat_01",
                        provider="mock",
                        soc_percent=14.0,
                        voltage_v=11.4,
                        current_a=-12.0,
                        power_w=-136.8,
                        temperature_c=42.0,
                        cell_min_mv=2790,
                        cell_max_mv=2910,
                        cell_delta_mv=120,
                        charge_state="discharging",
                        has_fault=1,
                        protection_mask=4,
                    ),
                    BatteryHistoryModel(
                        timestamp=self.base_ts - 5000,
                        battery_id="bat_orphan",
                        provider="http_json",
                        soc_percent=50.0,
                        voltage_v=12.8,
                        current_a=0.0,
                        power_w=0.0,
                        charge_state="idle",
                        has_fault=0,
                        protection_mask=0,
                    ),
                ]
            )

            session.add(
                ActuatorHistoryModel(
                    timestamp=self.base_ts + 35,
                    device_id="pump_01",
                    state="turn_on",
                    source="LIVE_MANUAL",
                    user_id="operador_ana",
                )
            )
            session.add(
                NodeHistoryModel(
                    timestamp=self.base_ts + 5,
                    node_id="n1",
                    host="127.0.0.1",
                    port=3030,
                    driver="mock",
                    event="CONNECTED",
                )
            )
            session.add(
                ScheduleHistoryModel(
                    timestamp=self.base_ts + 60,
                    schedule_id="riego_noche",
                    device_id="pump_01",
                    action="turn_on",
                    event_type="TRIGGERED",
                    duration=300.0,
                    status="SUCCESS",
                )
            )
            session.add(
                EventModel(
                    timestamp=self.base_ts + 70,
                    topic="rule.triggered",
                    sender="RuleEngine",
                    payload=json.dumps({"rule_id": "sequia_critica", "detail": "soil < 25"}),
                )
            )

        await self.db.run_in_session(_seed)

    async def test_storage_stats_and_orphan_detection(self):
        await self._seed_rich_dataset()

        resp = self.client.get("/api/v1/history/storage-stats")
        self.assertEqual(resp.status_code, 200)
        stats = resp.json()

        self.assertGreater(stats["disk"]["db_bytes"], 0)
        self.assertEqual(stats["tables"]["measurements"]["count"], 8)
        self.assertEqual(stats["tables"]["batteries"]["count"], 3)
        self.assertEqual(stats["anomaly_counts"]["measurement_errors"], 1)
        self.assertEqual(stats["anomaly_counts"]["battery_faults"], 1)
        self.assertEqual(stats["anomaly_counts"]["orphan_sensors"], 1)
        self.assertEqual(stats["anomaly_counts"]["orphan_batteries"], 1)

        orphan_sensors = [s for s in stats["sensors"] if s["is_orphan"]]
        self.assertEqual(len(orphan_sensors), 1)
        self.assertEqual(orphan_sensors[0]["id"], "legacy_temp_old")

    async def test_advanced_search_filters_stats_and_validation(self):
        await self._seed_rich_dataset()

        # 1. Multi-device + date range + stats
        r1 = self.client.get(
            f"/api/v1/history/measurements?device_id=soil_01,ldr_02"
            f"&from_ts={self.base_ts}&to_ts={self.base_ts + 100}&include_stats=true"
        )
        self.assertEqual(r1.status_code, 200)
        body1 = r1.json()
        self.assertEqual(body1["total"], 6)
        self.assertEqual(body1["stats"]["count"], 6)
        self.assertEqual(body1["stats"]["error_count"], 1)
        self.assertEqual(body1["stats"]["max_value"], 999.0)

        # 2. Outlier hunting (outside_range=true for [0, 100] on soil_01)
        r_out = self.client.get(
            "/api/v1/history/measurements?device_id=soil_01&min_value=0&max_value=100&outside_range=true"
        )
        self.assertEqual(r_out.status_code, 200)
        self.assertEqual(r_out.json()["total"], 1)
        self.assertEqual(r_out.json()["data"][0]["value"], 999.0)

        # 3. Only errors / NULL readings
        r_err = self.client.get("/api/v1/history/measurements?only_errors=true")
        self.assertEqual(r_err.status_code, 200)
        self.assertEqual(r_err.json()["total"], 1)
        self.assertEqual(r_err.json()["data"][0]["status"], "ERROR")

        # 4. Node filter resolves node n2 -> ldr_02
        r_node = self.client.get("/api/v1/history/measurements?node_id=n2")
        self.assertEqual(r_node.status_code, 200)
        self.assertEqual(r_node.json()["total"], 1)
        self.assertEqual(r_node.json()["data"][0]["device_id"], "ldr_02")

        # 5. Battery fault & delta filter
        r_bat = self.client.get("/api/v1/history/batteries?only_faults=true&min_delta_mv=50&include_stats=true")
        self.assertEqual(r_bat.status_code, 200)
        self.assertEqual(r_bat.json()["total"], 1)
        self.assertEqual(r_bat.json()["data"][0]["soc_percent"], 14.0)
        self.assertEqual(r_bat.json()["stats"]["error_count"], 1)

        # 6. Event payload substring search
        r_evt = self.client.get("/api/v1/history/events?q=sequia_critica")
        self.assertEqual(r_evt.status_code, 200)
        self.assertEqual(r_evt.json()["total"], 1)

        # 7. Invalid range from_ts > to_ts -> 422
        r_bad = self.client.get("/api/v1/history/measurements?from_ts=500&to_ts=100")
        self.assertEqual(r_bad.status_code, 422)

    async def test_measurements_aggregated_series(self):
        # Seed 20 readings across two 5-minute buckets
        b0 = 1700000100.0  # multiple of 300

        def _seed(session):
            for i in range(10):
                session.add(
                    MeasurementModel(timestamp=b0 + i * 10, device_id="soil_01", value=30.0 + i, unit="%", status="OK")
                )
            for i in range(10):
                session.add(
                    MeasurementModel(timestamp=b0 + 300 + i * 10, device_id="soil_01", value=50.0 + i, unit="%", status="OK")
                )

        await self.db.run_in_session(_seed)

        resp = self.client.get(
            f"/api/v1/history/measurements/series?device_id=soil_01&from_ts={b0}&to_ts={b0 + 700}&bucket_seconds=300"
        )
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()
        self.assertEqual(payload["bucket_seconds"], 300)
        self.assertEqual(payload["total_raw_points"], 20)
        self.assertEqual(len(payload["series"]), 1)
        pts = payload["series"][0]["points"]
        self.assertEqual(len(pts), 2)
        self.assertEqual(pts[0]["count"], 10)
        self.assertEqual(pts[0]["min"], 30.0)
        self.assertEqual(pts[0]["max"], 39.0)
        self.assertAlmostEqual(pts[0]["avg"], 34.5, places=2)

    async def test_delete_preview_execution_safety_and_audit(self):
        await self._seed_rich_dataset()

        # 1. Safety rail: reject unfiltered delete without confirm_delete_all
        unsafe = self.client.post("/api/v1/history/delete", json={"table": "measurements", "dry_run": False})
        self.assertEqual(unsafe.status_code, 422)

        # 2. Dry-run period delete on soil_01
        dry_resp = self.client.post(
            "/api/v1/history/delete",
            json={
                "tables": ["measurements"],
                "device_ids": ["soil_01"],
                "from_ts": self.base_ts + 35,
                "to_ts": self.base_ts + 60,
                "dry_run": True,
            },
        )
        self.assertEqual(dry_resp.status_code, 200)
        dry_data = dry_resp.json()
        self.assertTrue(dry_data["dry_run"])
        self.assertEqual(dry_data["total_matched"], 2)  # spike (999.0) + ERROR
        self.assertEqual(dry_data["total_deleted"], 0)

        # Verify nothing deleted yet
        still_all = self.client.get("/api/v1/history/measurements?device_id=soil_01").json()
        self.assertEqual(still_all["total"], 5)

        # 3. Execute actual delete
        exec_resp = self.client.post(
            "/api/v1/history/delete",
            json={
                "tables": ["measurements"],
                "device_ids": ["soil_01"],
                "from_ts": self.base_ts + 35,
                "to_ts": self.base_ts + 60,
                "dry_run": False,
            },
        )
        self.assertEqual(exec_resp.status_code, 200)
        self.assertEqual(exec_resp.json()["total_deleted"], 2)

        after = self.client.get("/api/v1/history/measurements?device_id=soil_01").json()
        self.assertEqual(after["total"], 3)

        # 4. Single record delete + 404 on repeat
        first_id = after["data"][0]["id"]
        del_one = self.client.delete(f"/api/v1/history/measurements/{first_id}")
        self.assertEqual(del_one.status_code, 200)
        self.assertEqual(del_one.json()["deleted_id"], first_id)

        del_missing = self.client.delete(f"/api/v1/history/measurements/{first_id}")
        self.assertEqual(del_missing.status_code, 404)

        # 5. Verify audit log entries recorded in events table
        audit = self.client.get("/api/v1/history/events?topic=storage.data_modified").json()
        self.assertGreaterEqual(audit["total"], 2)

    async def test_rename_orphan_entity(self):
        await self._seed_rich_dataset()

        preview = self.client.post(
            "/api/v1/history/rename-device",
            json={
                "table": "measurements",
                "old_id": "legacy_temp_old",
                "new_id": "soil_01",
                "dry_run": True,
            },
        )
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.json()["matched_count"], 2)
        self.assertEqual(preview.json()["updated_count"], 0)

        applied = self.client.post(
            "/api/v1/history/rename-device",
            json={
                "table": "measurements",
                "old_id": "legacy_temp_old",
                "new_id": "soil_01",
                "dry_run": False,
            },
        )
        self.assertEqual(applied.status_code, 200)
        self.assertEqual(applied.json()["updated_count"], 2)

        old_left = self.client.get("/api/v1/history/measurements?device_id=legacy_temp_old").json()
        self.assertEqual(old_left["total"], 0)
        merged = self.client.get("/api/v1/history/measurements?device_id=soil_01").json()
        self.assertEqual(merged["total"], 7)

    async def test_historical_compaction_idempotency_and_fault_preservation(self):
        old_anchor = time.time() - (20 * 86400)
        old_bucket = int(old_anchor // 900) * 900
        recent_ts = time.time() - 600

        def _seed(session):
            # 12 old measurements in the same 15-min bucket + 2 recent measurements
            for i in range(12):
                session.add(
                    MeasurementModel(
                        timestamp=old_bucket + i * 30,
                        device_id="soil_01",
                        value=40.0 + (i % 2) * 2.0,  # avg = 41.0
                        unit="%",
                        status="OK",
                    )
                )
            session.add(MeasurementModel(timestamp=recent_ts, device_id="soil_01", value=55.0, unit="%", status="OK"))

            # 6 old normal battery snapshots + 1 old FAULT snapshot
            for i in range(6):
                session.add(
                    BatteryHistoryModel(
                        timestamp=old_bucket + i * 30,
                        battery_id="bat_01",
                        provider="mock",
                        soc_percent=70.0,
                        voltage_v=13.0,
                        current_a=1.0,
                        power_w=13.0,
                        cell_min_mv=3240,
                        cell_max_mv=3260,
                        cell_delta_mv=20,
                        charge_state="charging",
                        has_fault=0,
                        protection_mask=0,
                    )
                )
            session.add(
                BatteryHistoryModel(
                    timestamp=old_bucket + 200,
                    battery_id="bat_01",
                    provider="mock",
                    soc_percent=10.0,
                    voltage_v=11.0,
                    current_a=-20.0,
                    power_w=-220.0,
                    charge_state="discharging",
                    has_fault=1,
                    protection_mask=2,
                )
            )

        await self.db.run_in_session(_seed)

        # 1. Dry-run measurements compaction
        dry_c = self.client.post(
            "/api/v1/history/compact",
            json={"table": "measurements", "older_than_days": 14, "bucket_seconds": 900, "dry_run": True},
        )
        self.assertEqual(dry_c.status_code, 200)
        self.assertEqual(dry_c.json()["rows_before"], 12)
        self.assertEqual(dry_c.json()["rows_after"], 1)
        self.assertEqual(dry_c.json()["rows_saved"], 11)

        # 2. Apply measurements compaction
        run_c = self.client.post(
            "/api/v1/history/compact",
            json={"table": "measurements", "older_than_days": 14, "bucket_seconds": 900, "dry_run": False},
        )
        self.assertEqual(run_c.status_code, 200)
        self.assertEqual(run_c.json()["rows_saved"], 11)

        # Total measurements should now be 2 (1 compacted old + 1 untouched recent)
        meas_now = self.client.get("/api/v1/history/measurements?device_id=soil_01").json()
        self.assertEqual(meas_now["total"], 2)

        # 3. Idempotency: running compaction again saves 0 rows
        rerun_c = self.client.post(
            "/api/v1/history/compact",
            json={"table": "measurements", "older_than_days": 14, "bucket_seconds": 900, "dry_run": False},
        )
        self.assertEqual(rerun_c.json()["rows_saved"], 0)

        # 4. Apply battery compaction -> 6 normal rows become 1, while fault row is preserved untouched!
        bat_c = self.client.post(
            "/api/v1/history/compact",
            json={"table": "batteries", "older_than_days": 14, "bucket_seconds": 900, "dry_run": False},
        )
        self.assertEqual(bat_c.status_code, 200)
        self.assertEqual(bat_c.json()["rows_saved"], 5)

        bat_now = self.client.get("/api/v1/history/batteries?battery_id=bat_01").json()
        self.assertEqual(bat_now["total"], 2)
        faults_now = self.client.get("/api/v1/history/batteries?only_faults=true").json()
        self.assertEqual(faults_now["total"], 1)

    async def test_streaming_export_csv_and_json_and_sqlite_maintenance(self):
        await self._seed_rich_dataset()

        # CSV export
        csv_resp = self.client.get("/api/v1/history/export?table=measurements&format=csv&device_id=soil_01")
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn("text/csv", csv_resp.headers.get("content-type", ""))
        self.assertIn("attachment", csv_resp.headers.get("content-disposition", ""))

        reader = list(csv.DictReader(io.StringIO(csv_resp.text)))
        self.assertEqual(len(reader), 5)
        self.assertIn("iso_utc", reader[0])

        # JSON export
        json_resp = self.client.get("/api/v1/history/export?table=batteries&format=json&only_errors=true")
        self.assertEqual(json_resp.status_code, 200)
        exported_json = json_resp.json()
        self.assertEqual(len(exported_json), 1)
        self.assertEqual(exported_json[0]["battery_id"], "bat_01")

        # SQLite maintenance (checkpoint & vacuum)
        cp_resp = self.client.post("/api/v1/history/maintenance", json={"action": "checkpoint"})
        self.assertEqual(cp_resp.status_code, 200)
        self.assertTrue(cp_resp.json()["success"])

        vac_resp = self.client.post("/api/v1/history/maintenance", json={"action": "vacuum"})
        self.assertEqual(vac_resp.status_code, 200)
        self.assertTrue(vac_resp.json()["success"])

    async def test_production_auth_and_mcp_destructive_exclusion(self):
        await self._seed_rich_dataset()

        # 1. Production auth enforcement on new endpoints
        settings.environment = "production"
        settings.api_secret_key = "readings-secret-key"
        prod_client = TestClient(create_app())

        for method, url, payload in [
            ("GET", "/api/v1/history/storage-stats", None),
            ("GET", "/api/v1/history/export?table=measurements", None),
            ("POST", "/api/v1/history/delete", {"table": "measurements", "only_errors": True, "dry_run": True}),
            ("POST", "/api/v1/history/compact", {"table": "measurements", "dry_run": True}),
            ("POST", "/api/v1/history/maintenance", {"action": "checkpoint"}),
        ]:
            unauth = prod_client.request(method, url, json=payload)
            self.assertEqual(unauth.status_code, 401)
            auth = prod_client.request(
                method,
                url,
                json=payload,
                headers={"X-API-Key": "readings-secret-key"},
            )
            self.assertEqual(auth.status_code, 200)

        # 2. Verify MCP Server does NOT expose any destructive history/storage tool to AI agents
        from mcp_server.server import create_mcp_server

        mcp = create_mcp_server()
        tool_mgr = getattr(mcp, "_tool_manager", None)
        registered_tools = set()
        if tool_mgr is not None and hasattr(tool_mgr, "_tools"):
            registered_tools = set(tool_mgr._tools.keys())

        forbidden_mcp_keywords = ("delete_history", "purge_history", "compact_history", "vacuum", "rename_history")
        for tool_name in registered_tools:
            for kw in forbidden_mcp_keywords:
                self.assertNotIn(kw, tool_name.lower())


if __name__ == "__main__":
    unittest.main()
