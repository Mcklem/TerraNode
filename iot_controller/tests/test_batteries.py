"""
Comprehensive test suite for TerraNode's multi-provider read-only Battery Monitoring subsystem:
- Pure JBD/Eco-Worthy binary protocol codec (checksums, MTU fragmentation, resync, 0x03/0x04/0x05)
- EcoWorthyBleProvider with injectable FakeBleTransport (persistent & on_demand modes)
- HttpJsonBatteryProvider with httpx.MockTransport + SSRF protection
- MockBatteryProvider (4S/8S/16S, charge modes, fault simulation)
- End-to-end BatteryManager -> EventBus -> RuleEngine (actuators, hysteresis, notifications) -> StorageManager
- ConfigManagerService, ConfigValidator, YAML round-trip (mac_address scalar safety), and .env secret externalization
- FastAPI REST API endpoints + strict read-only verification (no MOSFET write routes)
"""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
import unittest
from typing import Dict, List, Optional

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select

from api.app import create_app
from api.dependencies import system_container
from automation.rule_engine import RuleEngine
from batteries.manager import BatteryManager, ManagedBattery
from batteries.models import BatteryStatus, ChargeState
from batteries.providers.base import (
    BatteryConfigurationError,
    BatteryConnectionError,
    BatteryProtocolError,
    BatteryTimeoutError,
)
from batteries.providers.ecoworthy_0b_codec import (
    CMD_CELLS as OW0B_CMD_CELLS,
    CMD_MAIN as OW0B_CMD_MAIN,
    INIT_COMMANDS as OW0B_INIT_COMMANDS,
    EcoWorthy0BParser,
    build_telemetry as build_ow0b_telemetry,
    crc16_modbus,
    is_ecoworthy_0b_name,
    parse_cells_frame as parse_ow0b_cells,
    parse_main_frame as parse_ow0b_main,
)
from batteries.providers.ecoworthy_ble import BleakBleTransport, EcoWorthyBleProvider
from batteries.providers.http_json import HttpJsonBatteryProvider
from batteries.providers.jbd_codec import (
    CMD_BASIC_INFO,
    CMD_CELL_VOLTAGES,
    CMD_HARDWARE_NAME,
    JBD_START_BYTE,
    JBD_STOP_BYTE,
    REG_BASIC_INFO,
    REG_CELL_VOLTAGES,
    REG_HARDWARE_NAME,
    JbdFrameParser,
    build_read_command,
    calculate_jbd_checksum,
    normalize_mac_address,
    parse_basic_info,
    parse_cell_voltages,
    parse_hardware_name,
)
from batteries.providers.mock_battery import MockBatteryProvider
from batteries.registry import BATTERY_PROVIDER_REGISTRY
from config_manager.env_manager import EnvSecretManager
from config_manager.service import ConfigManagerService
from config_manager.yaml_parser import MASKED_SECRET_SENTINEL, parse_yaml, serialize_yaml
from core.device_manager import DeviceManager
from core.event_bus import EventBus
from core.node_manager import NodeManager
from core.pin_manager import PinManager
from devices.actuators.relay import RelayActuator
from storage.database import BatteryHistoryModel, Database, MeasurementModel
from storage.repositories import StorageManager


def _build_jbd_response_frame(register: int, payload: bytes, status: int = 0x00) -> bytes:
    """Helper: construct a valid JBD BMS response frame (0xDD <reg> <status> <len> <payload> <chk2> 0x77)."""
    body = bytes((status, len(payload))) + payload
    chk = calculate_jbd_checksum(body)
    return bytes((JBD_START_BYTE, register)) + body + chk.to_bytes(2, "big") + bytes((JBD_STOP_BYTE,))


def _build_basic_info_payload(
    *,
    voltage_v: float = 13.28,
    current_a: float = -12.50,
    remaining_ah: float = 75.0,
    nominal_ah: float = 100.0,
    cycles: int = 42,
    prod_year: int = 2024,
    prod_month: int = 8,
    prod_day: int = 15,
    balance_mask: int = 0x00000005,  # cells 1 & 3
    protection_mask: int = 0x0000,
    sw_ver: int = 0x25,
    soc: int = 75,
    fet_status: int = 0x03,  # charge + discharge ON
    cell_count: int = 4,
    ntc_temps_c: Optional[List[float]] = None,
    full_charge_ah: Optional[float] = 98.5,
) -> bytes:
    """Build a realistic JBD register 0x03 payload matching APK v2.5.7 byte offsets."""
    scale = 0.1 if (fet_status & 0x80) else 0.01
    v_raw = int(round(voltage_v / 0.01))
    i_raw = int(round(current_a / scale))
    rem_raw = int(round(remaining_ah / scale))
    nom_raw = int(round(nominal_ah / scale))
    prod_raw = ((prod_year - 2000) << 9) | (prod_month << 5) | prod_day
    bal_low = balance_mask & 0xFFFF
    bal_high = (balance_mask >> 16) & 0xFFFF

    temps = ntc_temps_c if ntc_temps_c is not None else [24.5, 26.2]

    buf = bytearray()
    buf += v_raw.to_bytes(2, "big")
    buf += i_raw.to_bytes(2, "big", signed=True)
    buf += rem_raw.to_bytes(2, "big")
    buf += nom_raw.to_bytes(2, "big")
    buf += cycles.to_bytes(2, "big")
    buf += prod_raw.to_bytes(2, "big")
    buf += bal_low.to_bytes(2, "big")
    buf += bal_high.to_bytes(2, "big")
    buf += protection_mask.to_bytes(2, "big")
    buf += bytes((sw_ver, soc, fet_status, cell_count, len(temps)))
    for t_c in temps:
        t_raw = int(round(t_c / 0.1 + 2731))
        buf += t_raw.to_bytes(2, "big")
    if full_charge_ah is not None:
        buf += b"\x00\x00\x00"  # 3-byte spacing before extended capacity
        buf += int(round(full_charge_ah / 0.01)).to_bytes(2, "big")
    return bytes(buf)


def _build_cell_voltages_payload(mv_list: List[int]) -> bytes:
    buf = bytearray()
    for mv in mv_list:
        buf += int(mv).to_bytes(2, "big")
    return bytes(buf)


class FakeBleTransport:
    """In-memory fake BLE transport supporting MTU chunk fragmentation and fault injection."""

    def __init__(
        self,
        responses: Dict[bytes, bytes],
        *,
        mtu_chunk_size: int = 20,
        drop_register: Optional[bytes] = None,
    ) -> None:
        self.responses = responses
        self.mtu_chunk_size = mtu_chunk_size
        self.drop_register = drop_register
        self._connected = False
        self._on_notification = None
        self._on_disconnect = None
        self.connect_count = 0
        self.disconnect_count = 0
        self.writes: List[bytes] = []

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def notify_char_uuid(self) -> Optional[str]:
        return "0000ff01-0000-1000-8000-00805f9b34fb" if self._connected else None

    @property
    def write_char_uuid(self) -> Optional[str]:
        return "0000ff02-0000-1000-8000-00805f9b34fb" if self._connected else None

    @property
    def write_without_response(self) -> Optional[bool]:
        return True if self._connected else None

    async def connect(self, *, on_notification, on_disconnect) -> None:
        self._connected = True
        self._on_notification = on_notification
        self._on_disconnect = on_disconnect
        self.connect_count += 1

    async def disconnect(self) -> None:
        if self._connected:
            self._connected = False
            self.disconnect_count += 1

    async def write(self, data: bytes) -> None:
        self.writes.append(data)
        if self.drop_register == data:
            return
        resp = self.responses.get(data)
        if resp and self._on_notification:
            loop = asyncio.get_running_loop()
            # Deliver response in MTU-fragmented chunks asynchronously
            for idx in range(0, len(resp), self.mtu_chunk_size):
                chunk = resp[idx : idx + self.mtu_chunk_size]
                loop.call_soon(self._on_notification, chunk)


class FakeNotificationService:
    """Captures notifications sent by RuleEngine for assertion."""

    def __init__(self) -> None:
        self.sent: List[tuple] = []

    async def send(self, payload, template_context=None):
        self.sent.append((payload, template_context))
        return []


class TestJbdCodec(unittest.TestCase):
    """Pure protocol unit tests for JBD / Eco-Worthy BMS codec."""

    def test_known_read_command_bytes(self):
        self.assertEqual(CMD_BASIC_INFO, bytes.fromhex("DD A5 03 00 FF FD 77"))
        self.assertEqual(CMD_CELL_VOLTAGES, bytes.fromhex("DD A5 04 00 FF FC 77"))
        self.assertEqual(CMD_HARDWARE_NAME, bytes.fromhex("DD A5 05 00 FF FB 77"))
        self.assertEqual(build_read_command(0x03), CMD_BASIC_INFO)

    def test_mac_normalization_and_validation(self):
        self.assertEqual(normalize_mac_address("c0:d1:1f:f0:7a:49"), "C0:D1:1F:F0:7A:49")
        self.assertEqual(normalize_mac_address("c0-d1-1f-f0-7a-49"), "C0:D1:1F:F0:7A:49")
        self.assertEqual(normalize_mac_address("c0d11ff07a49"), "C0:D1:1F:F0:7A:49")
        with self.assertRaises(BatteryConfigurationError):
            normalize_mac_address("NOT_A_MAC")

    def test_frame_parser_fragmentation_and_false_0xdd_resync(self):
        payload = _build_basic_info_payload()
        valid_frame = _build_jbd_response_frame(REG_BASIC_INFO, payload)

        # Prepend noise containing a false 0xDD byte and invalid length/stop
        corrupted_prefix = bytes((0x11, 0x22, 0xDD, 0x03, 0x00, 0x05, 0xAA, 0xBB))
        stream = corrupted_prefix + valid_frame

        parser = JbdFrameParser(strict_checksum=True)
        parsed_frames = []
        # Feed 7 bytes at a time to exercise arbitrary MTU chunking
        for i in range(0, len(stream), 7):
            parsed_frames.extend(parser.feed(stream[i : i + 7]))

        self.assertEqual(len(parsed_frames), 1)
        self.assertEqual(parsed_frames[0].register, REG_BASIC_INFO)
        self.assertTrue(parsed_frames[0].checksum_valid)
        self.assertEqual(parsed_frames[0].payload, payload)

    def test_frame_parser_rejects_bad_checksum(self):
        payload = _build_cell_voltages_payload([3310, 3315, 3320, 3318])
        bad_frame = bytearray(_build_jbd_response_frame(REG_CELL_VOLTAGES, payload))
        bad_frame[-2] ^= 0xFF  # corrupt checksum byte

        parser = JbdFrameParser(strict_checksum=True)
        frames = parser.feed(bytes(bad_frame))
        self.assertEqual(len(frames), 0)
        self.assertEqual(parser.checksum_errors, 1)

    def test_parse_basic_info_standard_and_10x_scale(self):
        cells = parse_cell_voltages(_build_cell_voltages_payload([3310, 3325, 3315, 3320]))
        payload = _build_basic_info_payload(
            voltage_v=13.27,
            current_a=-10.0,
            remaining_ah=75.0,
            nominal_ah=100.0,
            soc=75,
            fet_status=0x0B,  # charge + discharge + heating ON
            balance_mask=0x00000005,  # cells 1 & 3
            protection_mask=(1 << 12),  # software_locked_mos (is_fault=False)
            ntc_temps_c=[23.4, 25.1],
            full_charge_ah=98.0,
        )
        tel = parse_basic_info(payload, cells=cells, hardware_name="ECO-LFP12100")

        self.assertAlmostEqual(tel.soc_percent, 75.0)
        self.assertAlmostEqual(tel.voltage_v, 13.27)
        self.assertAlmostEqual(tel.current_a, -10.0)
        self.assertAlmostEqual(tel.power_w, -132.7)
        self.assertEqual(tel.charge_state, ChargeState.DISCHARGING)
        self.assertAlmostEqual(tel.estimated_remaining_hours, 7.5)
        self.assertAlmostEqual(tel.soh_percent, 98.0)
        self.assertEqual(tel.temperatures_c, [23.4, 25.1])
        self.assertEqual(tel.balancing_cells, [1, 3])
        self.assertTrue(tel.mosfet.charge_enabled)
        self.assertTrue(tel.mosfet.discharge_enabled)
        self.assertTrue(tel.mosfet.heating_enabled)
        self.assertFalse(tel.mosfet.high_current_scale_10x)
        # Bit 12 is informational (not a fault)
        self.assertFalse(tel.has_fault)
        self.assertEqual(tel.fault_count, 0)
        self.assertEqual(len(tel.active_protections), 1)
        self.assertEqual(tel.cells.delta_mv, 15)
        self.assertEqual(tel.cells.balancing_cells, [1, 3])
        self.assertEqual(tel.hardware_name, "ECO-LFP12100")
        self.assertEqual(tel.production_date, "2024-08-15")

        # Now test 10x high-current/capacity scale bit (0x80) + real critical fault (bit 4: charge over-temp)
        payload_10x = _build_basic_info_payload(
            voltage_v=52.8,
            current_a=120.5,
            remaining_ah=280.0,
            nominal_ah=300.0,
            fet_status=0x83,  # bit 7 set -> 0.1A / 0.1Ah scale
            protection_mask=(1 << 4),
            cell_count=16,
            full_charge_ah=None,
        )
        tel_10x = parse_basic_info(payload_10x)
        self.assertTrue(tel_10x.mosfet.high_current_scale_10x)
        self.assertAlmostEqual(tel_10x.current_a, 120.5)
        self.assertAlmostEqual(tel_10x.remaining_capacity_ah, 280.0)
        self.assertAlmostEqual(tel_10x.nominal_capacity_ah, 300.0)
        self.assertEqual(tel_10x.charge_state, ChargeState.CHARGING)
        self.assertTrue(tel_10x.has_fault)
        self.assertEqual(tel_10x.fault_count, 1)
        self.assertEqual(tel_10x.active_protections[0].code, "charge_over_temperature")

    def test_parse_hardware_name_sanitizes_control_bytes(self):
        self.assertEqual(parse_hardware_name(b"ECO-12V100Ah\x00\x01\xff  "), "ECO-12V100Ah")


class TestBatteryProviders(unittest.IsolatedAsyncioTestCase):
    """Tests for EcoWorthyBleProvider, HttpJsonBatteryProvider, and MockBatteryProvider."""

    async def test_ecoworthy_ble_persistent_and_on_demand_modes(self):
        responses = {
            CMD_HARDWARE_NAME: _build_jbd_response_frame(REG_HARDWARE_NAME, b"ECO-LFP12100"),
            CMD_BASIC_INFO: _build_jbd_response_frame(
                REG_BASIC_INFO,
                _build_basic_info_payload(soc=82, voltage_v=13.34, current_a=8.5),
            ),
            CMD_CELL_VOLTAGES: _build_jbd_response_frame(
                REG_CELL_VOLTAGES,
                _build_cell_voltages_payload([3332, 3336, 3334, 3338]),
            ),
        }

        # 1. Persistent mode stays connected after read
        transport_p = FakeBleTransport(responses, mtu_chunk_size=13)
        prov_p = EcoWorthyBleProvider(
            "eco_p",
            {"mac_address": "c0d11ff07a49", "connection_mode": "persistent", "command_spacing_s": 0},
            transport=transport_p,
        )
        tel_p = await prov_p.read_telemetry()
        self.assertTrue(prov_p.is_connected)
        self.assertEqual(transport_p.connect_count, 1)
        self.assertEqual(transport_p.disconnect_count, 0)
        self.assertAlmostEqual(tel_p.soc_percent, 82.0)
        self.assertEqual(tel_p.hardware_name, "ECO-LFP12100")
        self.assertEqual(tel_p.cells.delta_mv, 6)
        await prov_p.disconnect()
        self.assertFalse(prov_p.is_connected)

        # 2. On-demand mode connects, reads, and immediately disconnects to free BLE slot
        transport_od = FakeBleTransport(responses, mtu_chunk_size=15)
        prov_od = EcoWorthyBleProvider(
            "eco_od",
            {"mac_address": "C0:D1:1F:F0:7A:49", "connection_mode": "on_demand", "command_spacing_s": 0},
            transport=transport_od,
        )
        tel_od = await prov_od.read_telemetry()
        self.assertFalse(prov_od.is_connected)
        self.assertEqual(transport_od.connect_count, 1)
        self.assertEqual(transport_od.disconnect_count, 1)
        self.assertAlmostEqual(tel_od.soc_percent, 82.0)

    async def test_ecoworthy_ble_timeout_raises_battery_timeout_error(self):
        transport = FakeBleTransport(
            {CMD_HARDWARE_NAME: _build_jbd_response_frame(REG_HARDWARE_NAME, b"ECO")},
            drop_register=CMD_BASIC_INFO,
        )
        prov = EcoWorthyBleProvider(
            "eco_timeout",
            {
                "mac_address": "C0:D1:1F:F0:7A:49",
                "command_timeout_s": 0.1,
                "max_retries": 0,
                "command_spacing_s": 0,
            },
            transport=transport,
        )
        with self.assertRaises(BatteryTimeoutError):
            await prov.read_telemetry()
        self.assertGreaterEqual(prov.health().consecutive_errors, 1)

    async def test_http_json_provider_custom_mapping_and_auth_header(self):
        captured_headers = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured_headers.update(dict(request.headers))
            return httpx.Response(
                200,
                json={
                    "pack": {"soc_pct": 64.5, "volts": 26.4, "amps": -15.2, "temps": [28.4, 29.1]},
                    "capacity": {"rem": 129.0, "nom": 200.0},
                    "cells": [3.301, 3.298, 3.305, 3.302],  # Volts -> auto converted to mV
                },
            )

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        prov = HttpJsonBatteryProvider(
            "victron_01",
            {
                "url": "http://192.168.1.90/api/battery",
                "auth_token": "secret_bearer_xyz",
                "soc_path": "pack.soc_pct",
                "voltage_path": "pack.volts",
                "current_path": "pack.amps",
                "temperature_path": "pack.temps",
                "remaining_ah_path": "capacity.rem",
                "nominal_ah_path": "capacity.nom",
                "cells_mv_path": "cells",
            },
            http_client=client,
        )
        tel = await prov.read_telemetry()
        await client.aclose()

        self.assertEqual(captured_headers.get("authorization"), "Bearer secret_bearer_xyz")
        self.assertAlmostEqual(tel.soc_percent, 64.5)
        self.assertAlmostEqual(tel.voltage_v, 26.4)
        self.assertAlmostEqual(tel.current_a, -15.2)
        self.assertAlmostEqual(tel.power_w, round(26.4 * -15.2, 2))
        self.assertEqual(tel.charge_state, ChargeState.DISCHARGING)
        self.assertEqual(tel.temperatures_c, [28.4, 29.1])
        self.assertEqual(tel.cells.voltages_mv, [3301, 3298, 3305, 3302])
        self.assertEqual(tel.cells.delta_mv, 7)

    def test_http_json_ssrf_protection(self):
        for dangerous_url in (
            "file:///etc/passwd",
            "http://169.254.169.254/latest/meta-data/",
            "http://metadata.google.internal/computeMetadata/v1/",
            "http://0.0.0.0/status",
        ):
            issues = HttpJsonBatteryProvider.validate_config({"url": dangerous_url, "soc_path": "soc", "voltage_path": "voltage"})
            self.assertTrue(any(sev == "error" for _, _, sev in issues), f"Expected SSRF rejection for {dangerous_url}")
            with self.assertRaises(BatteryConfigurationError):
                HttpJsonBatteryProvider("bad", {"url": dangerous_url})

    async def test_mock_battery_provider_profiles_and_fault(self):
        prov = MockBatteryProvider(
            "sim_8s",
            {
                "cell_count": 8,
                "nominal_capacity_ah": 200,
                "initial_soc": 45,
                "mode": "discharging",
                "simulate_fault": True,
            },
        )
        await prov.connect()
        tel = await prov.read_telemetry()
        self.assertEqual(tel.cells.cell_count, 8)
        self.assertEqual(tel.charge_state, ChargeState.DISCHARGING)
        self.assertTrue(tel.has_fault)
        self.assertGreaterEqual(tel.fault_count, 1)
        await prov.disconnect()


class TestBatteryEndToEndAutomationAndStorage(unittest.IsolatedAsyncioTestCase):
    """End-to-end integration: BatteryManager -> EventBus -> RuleEngine (actuator + notification) + StorageManager."""

    async def asyncSetUp(self):
        self.bus = EventBus()
        self.nm = NodeManager()
        self.pm = PinManager()
        self.dm = DeviceManager(self.nm, self.pm)

        node = self.nm.create_node("n1", {"driver": "mock", "host": "127.0.0.1"})
        await node.connect()
        self.dm.initialize_devices({
            "non_critical_load": {"type": "relay", "node": "n1", "pin": "D5"},
        })
        await self.dm.start_all()

        # Turn load ON initially so low-SOC rule can shut it off
        load_relay: RelayActuator = self.dm.get_device("non_critical_load")
        await load_relay.turn_on()
        self.assertEqual(load_relay.current_state, "ON")

        self.notifier = FakeNotificationService()
        rules_cfg = {
            "battery_low_load_shed": {
                "enabled": True,
                "condition": {
                    "device": "solar_bank_01",
                    "property": "soc",
                    "operator": "<",
                    "value": 25.0,
                    "hysteresis": 5.0,
                },
                "actions": [
                    {"device": "non_critical_load", "command": "turn_off"},
                    {
                        "type": "notification",
                        "channel": "telegram",
                        "title": "Batería baja ({soc}%)",
                        "message": "Banco {device} en {soc}% ({voltage}V, {power}W)",
                    },
                ],
                "recovery_message": "Batería recuperada al {soc}% ({voltage}V)",
            }
        }
        self.engine = RuleEngine(
            rules_cfg,
            self.dm,
            self.bus,
            notification_service=self.notifier,
        )
        self.engine.start()

        self.db = Database("sqlite:///:memory:")
        await self.db.initialize()
        self.storage = StorageManager(self.db, self.bus, self.nm)
        self.storage.start()

        self.bat_mgr = BatteryManager(self.bus)

    async def asyncTearDown(self):
        await self.bat_mgr.stop_all()
        self.engine.stop()
        self.storage.stop()

    async def test_battery_rules_hysteresis_notifications_and_persistence(self):
        # Mutable fake provider driven by static SOC
        provider = MockBatteryProvider(
            "solar_bank_01",
            {"cell_count": 4, "nominal_capacity_ah": 100, "initial_soc": 20, "mode": "static", "simulate_fault": True},
        )
        managed = ManagedBattery("solar_bank_01", "Banco Solar", "mock", provider, enabled=True, poll_interval=30)
        self.bat_mgr.register_instance(managed)

        fault_events = []
        self.bus.subscribe("battery.fault_detected", lambda evt: fault_events.append(evt))

        # 1. Read at 20% (< 25%) -> triggers relay OFF + Telegram notification + fault_detected
        snap = await self.bat_mgr.read_once("solar_bank_01")
        self.assertEqual(snap.status, BatteryStatus.CONNECTED)
        self.assertAlmostEqual(snap.telemetry.soc_percent, 20.0)

        load_relay: RelayActuator = self.dm.get_device("non_critical_load")
        self.assertEqual(load_relay.current_state, "OFF")
        self.assertEqual(len(self.notifier.sent), 1)
        notif_payload, _ = self.notifier.sent[0]
        self.assertIn("20.0%", notif_payload.title)
        self.assertIn("solar_bank_01", notif_payload.message)
        self.assertIn("V,", notif_payload.message)
        self.assertEqual(len(fault_events), 1)

        # 2. Rise to 27% (inside hysteresis deadband < 25 + 5 = 30) -> stays triggered, no recovery yet
        provider.soc_percent = 27.0
        await self.bat_mgr.read_once("solar_bank_01")
        self.assertTrue(self.engine._rule_states["battery_low_load_shed"])
        self.assertEqual(len(self.notifier.sent), 1)

        # 3. Rise to 32% (>= 30%) -> resets rule & dispatches recovery_message
        provider.soc_percent = 32.0
        await self.bat_mgr.read_once("solar_bank_01")
        self.assertFalse(self.engine._rule_states["battery_low_load_shed"])
        self.assertEqual(len(self.notifier.sent), 2)
        rec_payload, _ = self.notifier.sent[1]
        self.assertIn("32.0%", rec_payload.message)

        # Give StorageManager async writer a brief tick to flush batch
        await asyncio.sleep(0.05)

        def _fetch_counts(session):
            bat_rows = session.scalars(select(BatteryHistoryModel)).all()
            meas_rows = session.scalars(
                select(MeasurementModel).where(MeasurementModel.device_id == "solar_bank_01")
            ).all()
            return bat_rows, meas_rows

        bat_rows, meas_rows = await self.db.run_in_session(_fetch_counts, read_only=True)
        self.assertEqual(len(bat_rows), 3)
        self.assertEqual(len(meas_rows), 3)
        self.assertAlmostEqual(bat_rows[-1].soc_percent, 32.0)


class TestBatteryConfigAndRestApi(unittest.TestCase):
    """Tests ConfigManager validation, YAML round-trip, secret externalization, and REST API routes."""

    def setUp(self):
        self._orig_env = os.environ.copy()
        self.test_dir = tempfile.mkdtemp()
        self.config_path = os.path.join(self.test_dir, "system.yaml")
        self.backups_dir = os.path.join(self.test_dir, "backups")

        self.sample_yaml = """system:
  name: battery_api_test
  version: "1.0"
  database: "sqlite:///:memory:"
  log_readings: false
  log_rule_evaluations: false

nodes:
  node_one:
    driver: mock
    host: 127.0.0.1
    port: 3030
    enabled: true
    devices:
      pump_01:
        type: relay
        pin: D5

batteries:
  eco_main:
    name: "Banco Eco-Worthy 12V"
    provider: ecoworthy_ble
    enabled: true
    poll_interval: 30
    config:
      mac_address: "C0:D1:1F:F0:7A:49"
      connection_mode: "on_demand"
      include_cells: true

  gw_http:
    name: "Pasarela HTTP"
    provider: http_json
    enabled: true
    poll_interval: 15
    config:
      url: "http://192.168.1.90/battery"
      auth_token: "my_super_secret_battery_token"
      soc_path: "soc"
      voltage_path: "voltage"

rules:
  low_bat_shutdown:
    enabled: true
    condition:
      device: eco_main
      property: soc
      operator: "<"
      value: 20
      hysteresis: 5
    actions:
      - device: pump_01
        command: turn_off
"""
        with open(self.config_path, "w", encoding="utf-8") as f:
            f.write(self.sample_yaml)

        self.config_mgr = ConfigManagerService(self.config_path, self.backups_dir)

        self.bus = EventBus()
        self.bat_mgr = BatteryManager(self.bus, use_mock=True)
        self.bat_mgr.initialize_batteries({
            "eco_main": {
                "name": "Banco Eco-Worthy 12V",
                "provider": "mock",
                "enabled": True,
                "poll_interval": 30,
                "config": {"cell_count": 4, "initial_soc": 80, "mode": "static"},
            }
        })

        db_file = os.path.join(self.test_dir, "battery_test.db")
        self.db = Database(db_file)
        asyncio.run(self.db.initialize())

        self._prev_db = system_container.db
        system_container.config_manager = self.config_mgr
        system_container.battery_manager = self.bat_mgr
        system_container.db = self.db
        system_container.system = None

        self.app = create_app()
        self.client = TestClient(self.app)

    def tearDown(self):
        system_container.battery_manager = None
        system_container.db = self._prev_db
        self.db.close()
        shutil.rmtree(self.test_dir)
        os.environ.clear()
        os.environ.update(self._orig_env)

    def test_config_validation_and_collision_checks(self):
        # 1. Valid batteries YAML passes
        res = self.config_mgr.validate(self.sample_yaml)
        self.assertTrue(res.valid, f"Unexpected validation errors: {res.errors}")

        # 2. Battery ID colliding with existing device ID fails
        colliding = self.sample_yaml.replace("eco_main:", "pump_01:", 1)
        res_col = self.config_mgr.validate(colliding)
        self.assertFalse(res_col.valid)
        self.assertTrue(any("collides" in e.message.lower() for e in res_col.errors))

        # 3. Battery used as actuator action target fails (strictly read-only!)
        write_action = self.sample_yaml.replace("device: pump_01", "device: eco_main")
        res_ro = self.config_mgr.validate(write_action)
        self.assertFalse(res_ro.valid)
        self.assertTrue(any("read-only" in e.message.lower() for e in res_ro.errors))

        # 4. Invalid MAC address fails
        bad_mac = self.sample_yaml.replace("C0:D1:1F:F0:7A:49", "ZZ:ZZ:ZZ")
        res_mac = self.config_mgr.validate(bad_mac)
        self.assertFalse(res_mac.valid)

    def test_yaml_roundtrip_preserves_mac_string_and_masks_auth_token(self):
        loaded_masked = self.config_mgr.load_active_config(mask=True)
        self.assertEqual(loaded_masked["batteries"]["eco_main"]["config"]["mac_address"], "C0:D1:1F:F0:7A:49")
        self.assertEqual(loaded_masked["batteries"]["gw_http"]["config"]["auth_token"], MASKED_SECRET_SENTINEL)

        # Convert visual model to YAML and verify MAC stays clean string (not HexInt) and auth_token is externalized
        loaded_masked["batteries"]["eco_main"]["poll_interval"] = 45
        raw_out = self.config_mgr.visual_model_to_yaml(loaded_masked)
        parsed_back, err, _ = parse_yaml(raw_out)
        self.assertIsNone(err)
        self.assertEqual(parsed_back["batteries"]["eco_main"]["config"]["mac_address"], "C0:D1:1F:F0:7A:49")
        self.assertNotIn("0x", str(parsed_back["batteries"]["eco_main"]["config"]["mac_address"]).lower())
        self.assertEqual(
            parsed_back["batteries"]["gw_http"]["config"]["auth_token"],
            "${BATTERY_GW_HTTP_AUTH_TOKEN}",
        )
        self.assertNotIn("my_super_secret_battery_token", raw_out)

        # Also test committing secret externalization to an isolated .env when operator sets a plaintext secret
        dotenv_path = os.path.join(self.test_dir, ".env")
        env_mgr = EnvSecretManager(dotenv_path=dotenv_path)
        unmasked_model = self.config_mgr.load_active_config(mask=False)
        unmasked_model["batteries"]["gw_http"]["config"]["auth_token"] = "new_battery_api_secret_999"
        clean_model, env_changes = env_mgr.extract_and_sync_secrets(
            visual_model=unmasked_model,
            current_raw_yaml=self.sample_yaml,
            commit=True,
        )
        self.assertTrue(
            any(item.get("variable") == "BATTERY_GW_HTTP_AUTH_TOKEN" for item in env_changes),
            f"Expected BATTERY_GW_HTTP_AUTH_TOKEN in {env_changes}",
        )
        self.assertEqual(
            clean_model["batteries"]["gw_http"]["config"]["auth_token"],
            "${BATTERY_GW_HTTP_AUTH_TOKEN}",
        )
        self.assertTrue(os.path.exists(dotenv_path))
        with open(dotenv_path, "r", encoding="utf-8") as ef:
            env_text = ef.read()
            self.assertIn("BATTERY_GW_HTTP_AUTH_TOKEN", env_text)
            self.assertIn("new_battery_api_secret_999", env_text)

    def test_rest_api_endpoints_and_read_only_enforcement(self):
        # 1. Providers catalog
        r_prov = self.client.get("/api/v1/batteries/providers")
        self.assertEqual(r_prov.status_code, 200)
        provider_ids = {p["id"] for p in r_prov.json()}
        self.assertTrue({"ecoworthy_ble", "http_json", "mock"}.issubset(provider_ids))
        for p in r_prov.json():
            self.assertTrue(p["capabilities"]["read_only"])

        # 2. List batteries & refresh single battery
        r_list = self.client.get("/api/v1/batteries")
        self.assertEqual(r_list.status_code, 200)
        self.assertEqual(len(r_list.json()), 1)

        r_ref = self.client.get("/api/v1/batteries/eco_main?refresh=true")
        self.assertEqual(r_ref.status_code, 200)
        snap = r_ref.json()
        self.assertEqual(snap["id"], "eco_main")
        self.assertEqual(snap["status"], "CONNECTED")
        self.assertAlmostEqual(snap["telemetry"]["soc_percent"], 80.0)

        # 3. Reconnect battery
        r_rec = self.client.post("/api/v1/batteries/eco_main/reconnect")
        self.assertEqual(r_rec.status_code, 200)
        self.assertEqual(r_rec.json()["status"], "CONNECTED")

        # 4. Battery history & global history/batteries
        r_hist = self.client.get("/api/v1/batteries/eco_main/history")
        self.assertEqual(r_hist.status_code, 200)
        self.assertIn("data", r_hist.json())

        r_ghist = self.client.get("/api/v1/history/batteries")
        self.assertEqual(r_ghist.status_code, 200)
        self.assertIn("data", r_ghist.json())

        # 5. Schema metadata exposes battery providers and rule properties
        r_schema = self.client.get("/api/v1/config/schema")
        self.assertEqual(r_schema.status_code, 200)
        schema_data = r_schema.json()
        self.assertIn("battery_providers", schema_data)
        self.assertIn("battery_properties", schema_data)
        self.assertIn("soc", schema_data["battery_properties"])

        # 6. Strict Read-Only security assertion: no MOSFET control endpoint exists
        for forbidden_path in (
            "/api/v1/batteries/eco_main/mosfet",
            "/api/v1/batteries/eco_main/command",
            "/api/v1/batteries/eco_main/control",
        ):
            r_forb = self.client.post(forbidden_path, json={"charge": False, "discharge": False})
            self.assertIn(r_forb.status_code, (404, 405))


# Real captured V2 frames from ECO-WORTHY 0B_7808 (C0:D1:1F:F0:7A:49, 12V 314Ah)
OW0B_REAL_A1 = bytes.fromhex(
    "c0d11ff07a49a100000803440008002a00640531fff400017aa8000100010000"
    "000000000000000100020000ffff00000000000000000000000300007aa80000"
    "00000000000000000000000000000000c490"
)
OW0B_REAL_A2 = bytes.fromhex(
    "c0d11ff07a49a2000008035600040cff0cf60d000cfdffffffffffffffffffff"
    "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff"
    "ffffffffffffffffffffffffffff00030053004e0050fc18fc18fc18fc18fc18"
    "fc188b6a"
)

# Real captured V2 frames from a second battery (ECO-WORTHY 0B_7AD5, C1:06:0D:2F:54:33)
OW0B_OTHER_A1 = bytes.fromhex(
    "c1060d2f5433a100000803440008001c00640526000000007aa8000100010000"
    "000000000000000000000000ffff00000000000000000000000300007aa80000"
    "000000000000000000000000000000003365"
)
OW0B_OTHER_A2 = bytes.fromhex(
    "c1060d2f5433a2000008035600040ce20ce00ce10ce3ffffffffffffffffffff"
    "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff"
    "ffffffffffffffffffffffffffff0003010101060106fc18fc18fc18fc18fc18"
    "fc183ec5"
)


def _build_ow0b_a1(
    *,
    prefix: bytes = b"",
    soc: int = 65,
    soh: int = 99,
    voltage_v: float = 26.40,
    current_a: float = 5.25,
    nominal_ah: float = 200.0,
    problem_code: int = 0,
) -> bytes:
    """Build a valid synthetic ECO-WORTHY 0B/02 0xA1 frame (V1 when prefix=b'', V2 when len=6)."""
    is_v2 = len(prefix) == 6
    s = bytearray(82)
    if is_v2:
        s[2:8] = prefix
        s[8] = OW0B_CMD_MAIN
    else:
        s[0] = OW0B_CMD_MAIN
    s[16:18] = int(soc).to_bytes(2, "big")
    s[18:20] = int(soh).to_bytes(2, "big")
    s[20:22] = int(round(voltage_v * 100)).to_bytes(2, "big")
    cur_scale = 10.0 if is_v2 else 100.0
    s[22:24] = int(round(current_a * cur_scale)).to_bytes(2, "big", signed=True)
    s[26:28] = int(round(nominal_ah * 100)).to_bytes(2, "big")
    s[51:53] = int(problem_code).to_bytes(2, "big")
    body = bytes(s[2:82] if is_v2 else s[0:80])
    return body + crc16_modbus(body).to_bytes(2, "little")


def _build_ow0b_a2(
    *,
    prefix: bytes = b"",
    cells_mv: List[int],
    temps_c: List[float],
) -> bytes:
    """Build a valid synthetic ECO-WORTHY 0B/02 0xA2 frame (V1 or V2)."""
    is_v2 = len(prefix) == 6
    s = bytearray(100)
    if is_v2:
        s[2:8] = prefix
        s[8] = OW0B_CMD_CELLS
    else:
        s[0] = OW0B_CMD_CELLS
    s[14:16] = len(cells_mv).to_bytes(2, "big")
    for idx in range(32):
        offset = 16 + idx * 2
        val = cells_mv[idx] if idx < len(cells_mv) else 0xFFFF
        s[offset : offset + 2] = int(val).to_bytes(2, "big")
    s[80:82] = len(temps_c).to_bytes(2, "big")
    for idx in range(9):
        offset = 82 + idx * 2
        raw_t = int(round(temps_c[idx] * 10)) if idx < len(temps_c) else -1000
        s[offset : offset + 2] = raw_t.to_bytes(2, "big", signed=True)
    body = bytes(s[2:100] if is_v2 else s[0:98])
    return body + crc16_modbus(body).to_bytes(2, "little")


class Fake0BBleTransport:
    """Fake BLE transport for ECO-WORTHY 0B/02 streaming, fallback write mode, and disconnect tests."""

    def __init__(
        self,
        stream_frames: List[bytes],
        *,
        device_name: Optional[str] = "ECO-WORTHY 0B_7808",
        mtu_chunk_size: int = 247,
        fail_write_with_response: bool = False,
        disconnect_on_write: bool = False,
    ) -> None:
        self.stream_frames = stream_frames
        self.device_name = device_name
        self.mtu_chunk_size = mtu_chunk_size
        self.fail_write_with_response = fail_write_with_response
        self.disconnect_on_write = disconnect_on_write
        self._connected = False
        self._on_notification = None
        self._on_disconnect = None
        self.write_calls: List[tuple] = []
        self.connect_count = 0
        self.disconnect_count = 0

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def notify_char_uuid(self) -> Optional[str]:
        return "0000fff1-0000-1000-8000-00805f9b34fb" if self._connected else None

    @property
    def write_char_uuid(self) -> Optional[str]:
        return "0000fff2-0000-1000-8000-00805f9b34fb" if self._connected else None

    @property
    def write_without_response(self) -> Optional[bool]:
        return True if self._connected else None

    async def connect(self, *, on_notification, on_disconnect) -> None:
        self._connected = True
        self._on_notification = on_notification
        self._on_disconnect = on_disconnect
        self.connect_count += 1

    async def disconnect(self) -> None:
        if self._connected:
            self._connected = False
            self.disconnect_count += 1

    async def write(self, data: bytes) -> None:
        await self.write_with_mode(data, response=False)

    async def write_with_mode(self, data: bytes, *, response: bool) -> None:
        self.write_calls.append((data, response))
        if self.disconnect_on_write:
            self._connected = False
            if self._on_disconnect:
                self._on_disconnect()
            raise BatteryConnectionError("Disconnected during write")
        if response and self.fail_write_with_response:
            raise BatteryConnectionError("Write with response rejected")
        if data in OW0B_INIT_COMMANDS and self._on_notification:
            loop = asyncio.get_running_loop()
            for frame in self.stream_frames:
                for idx in range(0, len(frame), self.mtu_chunk_size):
                    loop.call_soon(self._on_notification, frame[idx : idx + self.mtu_chunk_size])


class TestEcoWorthy0BCodec(unittest.TestCase):
    """Pure protocol tests for ECO-WORTHY / DCHOUSE 0B/02 (V1 & V2) frames."""

    def test_name_detection(self):
        self.assertTrue(is_ecoworthy_0b_name("ECO-WORTHY 0B_7808"))
        self.assertTrue(is_ecoworthy_0b_name("eco-worthy 02_1234"))
        self.assertTrue(is_ecoworthy_0b_name("DCHOUSE 12V300Ah"))
        self.assertFalse(is_ecoworthy_0b_name("ECO-LFP12100"))
        self.assertFalse(is_ecoworthy_0b_name("JBD-SP04S"))
        self.assertFalse(is_ecoworthy_0b_name(None))

    def test_decode_real_captured_0b_7808_v2_frames(self):
        parser = EcoWorthy0BParser(expected_mac="C0:D1:1F:F0:7A:49")
        f_a1 = parser.feed(OW0B_REAL_A1)
        f_a2 = parser.feed(OW0B_REAL_A2)
        self.assertEqual(len(f_a1), 1)
        self.assertEqual(len(f_a2), 1)
        self.assertEqual(f_a1[0].version, "v2")
        self.assertEqual(f_a2[0].version, "v2")
        self.assertTrue(f_a1[0].crc_valid)
        self.assertTrue(f_a2[0].crc_valid)

        tel = build_ow0b_telemetry(f_a1[0], f_a2[0], hardware_name="ECO-WORTHY 0B_7808")
        self.assertAlmostEqual(tel.soc_percent, 42.0)
        self.assertAlmostEqual(tel.soh_percent, 100.0)
        self.assertAlmostEqual(tel.voltage_v, 13.29)
        self.assertAlmostEqual(tel.current_a, -1.2)
        self.assertAlmostEqual(tel.power_w, round(13.29 * -1.2, 2))
        self.assertEqual(tel.charge_state, ChargeState.DISCHARGING)
        self.assertAlmostEqual(tel.nominal_capacity_ah, 314.0)
        self.assertAlmostEqual(tel.remaining_capacity_ah, 131.88)
        self.assertFalse(tel.has_fault)
        self.assertEqual(tel.fault_count, 0)
        self.assertEqual(tel.cells.cell_count, 4)
        self.assertEqual(tel.cells.voltages_mv, [3327, 3318, 3328, 3325])
        self.assertEqual(tel.cells.delta_mv, 10)
        self.assertEqual(tel.temperatures_c, [8.3, 7.8, 8.0])
        self.assertAlmostEqual(tel.min_temperature_c, 7.8)
        self.assertAlmostEqual(tel.max_temperature_c, 8.3)
        self.assertEqual(tel.hardware_name, "ECO-WORTHY 0B_7808")

    def test_decode_second_real_battery_and_non_mac_host(self):
        # expected_mac=None simulates hosts like macOS CoreBluetooth returning UUIDs
        parser = EcoWorthy0BParser(expected_mac=None)
        f_a1 = parser.feed(OW0B_OTHER_A1)[0]
        f_a2 = parser.feed(OW0B_OTHER_A2)[0]
        tel = build_ow0b_telemetry(f_a1, f_a2)
        self.assertAlmostEqual(tel.soc_percent, 28.0)
        self.assertAlmostEqual(tel.soh_percent, 100.0)
        self.assertAlmostEqual(tel.voltage_v, 13.18)
        self.assertAlmostEqual(tel.current_a, 0.0)
        self.assertEqual(tel.charge_state, ChargeState.IDLE)
        self.assertEqual(tel.cells.voltages_mv, [3298, 3296, 3297, 3299])
        self.assertEqual(tel.temperatures_c, [25.7, 26.2, 26.2])

    def test_decode_v1_8s_faults_and_negative_temps(self):
        a1_v1 = _build_ow0b_a1(
            prefix=b"",
            soc=85,
            soh=97,
            voltage_v=26.64,
            current_a=12.34,  # V1 uses 0.01 A units
            nominal_ah=200.0,
            problem_code=0x0005,  # bits 0 and 2 active
        )
        a2_v1 = _build_ow0b_a2(
            prefix=b"",
            cells_mv=[3330, 3331, 3329, 3332, 3330, 3328, 3331, 3330],
            temps_c=[-2.5, 1.0],
        )
        parser = EcoWorthy0BParser()
        f_a1 = parser.feed(a1_v1)[0]
        f_a2 = parser.feed(a2_v1)[0]
        self.assertEqual(f_a1.version, "v1")
        self.assertEqual(f_a2.version, "v1")

        tel = build_ow0b_telemetry(f_a1, f_a2)
        self.assertAlmostEqual(tel.current_a, 12.34)
        self.assertEqual(tel.charge_state, ChargeState.CHARGING)
        self.assertEqual(tel.cells.cell_count, 8)
        self.assertEqual(tel.cells.delta_mv, 4)
        self.assertEqual(tel.temperatures_c, [-2.5, 1.0])
        self.assertTrue(tel.has_fault)
        self.assertEqual(tel.fault_count, 2)
        self.assertEqual([p.bit for p in tel.active_protections], [0, 2])

    def test_mac_starting_with_0xa1_disambiguated_as_v2(self):
        mac = "A1:11:22:33:44:55"
        raw_a1 = _build_ow0b_a1(
            prefix=bytes.fromhex("a11122334455"),
            soc=55,
            soh=100,
            voltage_v=13.30,
            current_a=-3.5,
            nominal_ah=100.0,
        )
        parser = EcoWorthy0BParser(expected_mac=mac)
        frames = parser.feed(raw_a1)
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].version, "v2")
        main = parse_ow0b_main(frames[0])
        self.assertAlmostEqual(main["current_a"], -3.5)

    def test_mtu_fragmentation_and_bad_crc_rejection(self):
        parser = EcoWorthy0BParser(expected_mac="C0:D1:1F:F0:7A:49")
        parsed = []
        for idx in range(0, len(OW0B_REAL_A2), 20):
            parsed.extend(parser.feed(OW0B_REAL_A2[idx : idx + 20]))
        self.assertEqual(len(parsed), 1)
        cells, temps = parse_ow0b_cells(parsed[0])
        self.assertEqual(cells.cell_count, 4)
        self.assertEqual(temps, [8.3, 7.8, 8.0])

        corrupt = bytearray(OW0B_REAL_A1)
        corrupt[20] ^= 0xFF
        bad_frames = parser.feed(bytes(corrupt))
        self.assertEqual(bad_frames, [])
        self.assertEqual(parser.checksum_errors, 1)


class TestEcoWorthyBleMultiProtocolAndBlueZ(unittest.IsolatedAsyncioTestCase):
    """Tests for multi-protocol auto-detection, write fallback, validation, and BlueZ lookup."""

    async def test_auto_detect_by_name_skips_jbd_probe(self):
        transport = Fake0BBleTransport(
            [OW0B_REAL_A1, OW0B_REAL_A2],
            device_name="ECO-WORTHY 0B_7808",
            mtu_chunk_size=20,
        )
        prov = EcoWorthyBleProvider(
            "eco_0b",
            {
                "mac_address": "C0:D1:1F:F0:7A:49",
                "protocol": "auto",
                "init_wait_s": 0.05,
                "stream_timeout_s": 1.0,
                "command_spacing_s": 0,
            },
            transport=transport,
        )
        tel = await prov.read_telemetry()
        self.assertAlmostEqual(tel.soc_percent, 42.0)
        self.assertEqual(tel.cells.voltages_mv, [3327, 3318, 3328, 3325])
        self.assertEqual(prov.health().details["active_protocol"], "ecoworthy_0b")
        # Must NOT have sent JBD 0x05 or 0x03 frames
        for written, _resp in transport.write_calls:
            self.assertIn(written, OW0B_INIT_COMMANDS)

    async def test_auto_detect_fallback_without_device_name(self):
        transport = Fake0BBleTransport(
            [OW0B_OTHER_A1, OW0B_OTHER_A2],
            device_name=None,
            fail_write_with_response=True,  # forces fallback to write-without-response (0x52)
        )
        prov = EcoWorthyBleProvider(
            "eco_0b_noname",
            {
                "mac_address": "C1:06:0D:2F:54:33",
                "protocol": "auto",
                "command_timeout_s": 0.1,
                "max_retries": 0,
                "init_wait_s": 0.05,
                "stream_timeout_s": 1.0,
                "command_spacing_s": 0,
            },
            transport=transport,
        )
        tel = await prov.read_telemetry()
        self.assertAlmostEqual(tel.soc_percent, 28.0)
        self.assertEqual(tel.cells.delta_mv, 3)
        self.assertEqual(prov.health().details["active_protocol"], "ecoworthy_0b")
        # Verify write-with-response was tried and fell back to response=False
        self.assertTrue(any(resp is True for _, resp in transport.write_calls))
        self.assertTrue(any(resp is False for _, resp in transport.write_calls))

    async def test_explicit_0b_include_cells_false_and_disconnect_error(self):
        transport = Fake0BBleTransport([OW0B_REAL_A1], device_name=None)
        prov = EcoWorthyBleProvider(
            "eco_0b_nocells",
            {
                "mac_address": "C0:D1:1F:F0:7A:49",
                "protocol": "ecoworthy_0b",
                "include_cells": False,
                "init_wait_s": 0.05,
                "stream_timeout_s": 1.0,
            },
            transport=transport,
        )
        tel = await prov.read_telemetry()
        self.assertAlmostEqual(tel.voltage_v, 13.29)
        self.assertIsNone(tel.cells)

        # Disconnect during init write raises BatteryConnectionError promptly
        bad_transport = Fake0BBleTransport([], disconnect_on_write=True)
        prov_dc = EcoWorthyBleProvider(
            "eco_0b_dc",
            {
                "mac_address": "C0:D1:1F:F0:7A:49",
                "protocol": "ecoworthy_0b",
                "init_wait_s": 0.05,
                "stream_timeout_s": 1.0,
            },
            transport=bad_transport,
        )
        with self.assertRaises(BatteryConnectionError):
            await prov_dc.read_telemetry()

    async def test_explicit_0b_timeout_when_silent(self):
        transport = Fake0BBleTransport([], device_name="ECO-WORTHY 0B_7808")
        prov = EcoWorthyBleProvider(
            "eco_0b_silent",
            {
                "mac_address": "C0:D1:1F:F0:7A:49",
                "protocol": "ecoworthy_0b",
                "init_wait_s": 0.05,
                "stream_timeout_s": 0.15,
            },
            transport=transport,
        )
        with self.assertRaises(BatteryTimeoutError):
            await prov.read_telemetry()

    def test_validate_config_protocol_and_adapter(self):
        issues_ok = EcoWorthyBleProvider.validate_config(
            {
                "mac_address": "C0:D1:1F:F0:7A:49",
                "connection_mode": "persistent",
                "protocol": "ecoworthy_0b",
                "adapter": "hci1",
            }
        )
        self.assertEqual(issues_ok, [])

        issues_bad_proto = EcoWorthyBleProvider.validate_config(
            {"mac_address": "C0:D1:1F:F0:7A:49", "protocol": "unknown_proto"}
        )
        self.assertTrue(any(f == "protocol" and lvl == "error" for f, _, lvl in issues_bad_proto))

        issues_bad_adapter = EcoWorthyBleProvider.validate_config(
            {"mac_address": "C0:D1:1F:F0:7A:49", "adapter": "hci0; rm -rf /"}
        )
        self.assertTrue(any(f == "adapter" and lvl == "error" for f, _, lvl in issues_bad_adapter))

    async def test_bleak_transport_uses_scanner_and_adapter_with_fallback(self):
        import sys
        import types

        captured: Dict[str, object] = {}

        class FakeChar:
            def __init__(self, uuid: str, props: List[str]):
                self.uuid = uuid
                self.properties = props

        class FakeService:
            def __init__(self, uuid: str, chars: List[FakeChar]):
                self.uuid = uuid
                self.characteristics = chars

        class FakeServices:
            def __init__(self, services: List[FakeService]):
                self._services = services

            def get_service(self, uuid: str):
                for s in self._services:
                    if s.uuid.lower() == uuid.lower():
                        return s
                return None

            def __iter__(self):
                return iter(self._services)

        class FakeBleDevice:
            def __init__(self, address: str, name: str):
                self.address = address
                self.name = name

        class FakeBleakScanner:
            next_device = FakeBleDevice("C0:D1:1F:F0:7A:49", "ECO-WORTHY 0B_7808")

            @classmethod
            async def find_device_by_address(cls, address: str, timeout: float = 8.0, **kwargs):
                captured["scan_address"] = address
                captured["scan_kwargs"] = kwargs
                return cls.next_device

        class FakeBleakClient:
            def __init__(self, target, timeout=15.0, disconnected_callback=None, **kwargs):
                captured["client_target"] = target
                captured["client_kwargs"] = kwargs
                self.is_connected = False
                self.services = FakeServices(
                    [
                        FakeService(
                            "0000fff0-0000-1000-8000-00805f9b34fb",
                            [
                                FakeChar("0000fff1-0000-1000-8000-00805f9b34fb", ["read", "notify"]),
                                FakeChar(
                                    "0000fff2-0000-1000-8000-00805f9b34fb",
                                    ["read", "write", "write-without-response"],
                                ),
                            ],
                        )
                    ]
                )

            async def connect(self):
                self.is_connected = True

            async def disconnect(self):
                self.is_connected = False

            async def start_notify(self, char, cb):
                captured["notify_uuid"] = char.uuid

            async def stop_notify(self, char):
                pass

            async def write_gatt_char(self, char, data, response=True):
                captured["write_mode"] = (char.uuid, data, response)

        fake_bleak = types.ModuleType("bleak")
        fake_bleak.BleakClient = FakeBleakClient
        fake_bleak.BleakScanner = FakeBleakScanner

        prev = sys.modules.get("bleak")
        sys.modules["bleak"] = fake_bleak
        try:
            # 1. Found via scanner -> passes BLEDevice object + adapter="hci1"
            t1 = BleakBleTransport(
                "C0:D1:1F:F0:7A:49", adapter="hci1", post_connect_delay_s=0.0
            )
            await t1.connect(on_notification=lambda _b: None, on_disconnect=lambda: None)
            self.assertIsInstance(captured["client_target"], FakeBleDevice)
            self.assertEqual(t1.device_name, "ECO-WORTHY 0B_7808")
            self.assertEqual(captured["scan_kwargs"], {"adapter": "hci1"})
            self.assertEqual(captured["client_kwargs"], {"adapter": "hci1"})
            await t1.write_with_mode(OW0B_INIT_COMMANDS[0], response=True)
            self.assertEqual(captured["write_mode"][2], True)
            await t1.disconnect()

            # 2. Not found by scanner (no BlueZ cache either) -> falls back to MAC string
            FakeBleakScanner.next_device = None
            t2 = BleakBleTransport("C0:D1:1F:F0:7A:49", post_connect_delay_s=0.0)
            await t2.connect(on_notification=lambda _b: None, on_disconnect=lambda: None)
            self.assertEqual(captured["client_target"], "C0:D1:1F:F0:7A:49")
            self.assertEqual(captured["client_kwargs"], {})
            await t2.disconnect()

            # 3. Already connected in BlueZ D-Bus (e.g. via `mgmt add-device -a 2 -t 2`):
            #    skips BleakScanner entirely and passes BLEDevice with D-Bus path directly.
            class FakeBlueZManager:
                _properties = {
                    "/org/bluez/hci0/dev_C0_D1_1F_F0_7A_49": {
                        "org.bluez.Device1": {
                            "Address": "C0:D1:1F:F0:7A:49",
                            "Name": "ECO-WORTHY 0B_7808",
                            "Connected": True,
                            "RSSI": -76,
                        }
                    }
                }

            class FakeBleakDevice022:
                def __init__(self, address, name, details, rssi):
                    self.address = address
                    self.name = name
                    self.details = details
                    self.rssi = rssi

            async def _fake_get_mgr():
                return FakeBlueZManager()

            async def _fail_if_scanned(*_args, **_kwargs):
                raise AssertionError("Scanner must not be called when device is already connected in BlueZ")

            orig_find = FakeBleakScanner.find_device_by_address
            FakeBleakScanner.find_device_by_address = classmethod(_fail_if_scanned)

            mod_backends = types.ModuleType("bleak.backends")
            mod_bluez = types.ModuleType("bleak.backends.bluezdbus")
            mod_mgr = types.ModuleType("bleak.backends.bluezdbus.manager")
            mod_mgr.get_global_bluez_manager = _fake_get_mgr
            mod_dev = types.ModuleType("bleak.backends.device")
            mod_dev.BLEDevice = FakeBleakDevice022

            saved_mods = {
                k: sys.modules.get(k)
                for k in (
                    "bleak.backends",
                    "bleak.backends.bluezdbus",
                    "bleak.backends.bluezdbus.manager",
                    "bleak.backends.device",
                )
            }
            sys.modules["bleak.backends"] = mod_backends
            sys.modules["bleak.backends.bluezdbus"] = mod_bluez
            sys.modules["bleak.backends.bluezdbus.manager"] = mod_mgr
            sys.modules["bleak.backends.device"] = mod_dev
            try:
                t3 = BleakBleTransport("C0:D1:1F:F0:7A:49", adapter="hci0", post_connect_delay_s=0.0)
                await t3.connect(on_notification=lambda _b: None, on_disconnect=lambda: None)
                self.assertIsInstance(captured["client_target"], FakeBleakDevice022)
                self.assertEqual(
                    captured["client_target"].details["path"],
                    "/org/bluez/hci0/dev_C0_D1_1F_F0_7A_49",
                )
                self.assertEqual(t3.device_name, "ECO-WORTHY 0B_7808")
                await t3.disconnect()
            finally:
                FakeBleakScanner.find_device_by_address = orig_find
                for k, v in saved_mods.items():
                    if v is None:
                        sys.modules.pop(k, None)
                    else:
                        sys.modules[k] = v
        finally:
            if prev is None:
                sys.modules.pop("bleak", None)
            else:
                sys.modules["bleak"] = prev

    async def test_timeout_error_message_and_persistent_transport_reset(self):
        import sys
        import types

        # 1. TimeoutError with empty str() produces readable "TimeoutError" message
        class TimeoutBleakScanner:
            @classmethod
            async def find_device_by_address(cls, address: str, timeout: float = 8.0, **kwargs):
                return None

        class TimeoutBleakClient:
            def __init__(self, target, timeout=15.0, disconnected_callback=None, **kwargs):
                self.is_connected = False

            async def connect(self):
                raise asyncio.TimeoutError()

            async def disconnect(self):
                self.is_connected = False

        fake_bleak = types.ModuleType("bleak")
        fake_bleak.BleakClient = TimeoutBleakClient
        fake_bleak.BleakScanner = TimeoutBleakScanner
        prev = sys.modules.get("bleak")
        sys.modules["bleak"] = fake_bleak
        try:
            transport = BleakBleTransport("C0:D1:1F:F0:7A:49", post_connect_delay_s=0.0)
            with self.assertRaises(BatteryConnectionError) as ctx:
                await transport.connect(on_notification=lambda _b: None, on_disconnect=lambda: None)
            self.assertIn("TimeoutError", str(ctx.exception))
            self.assertFalse(str(ctx.exception).rstrip().endswith(":"))
        finally:
            if prev is None:
                sys.modules.pop("bleak", None)
            else:
                sys.modules["bleak"] = prev

        # 2. In persistent mode, a timeout/connection error tears down the transport
        #    so the next poll builds a fresh link instead of staying stuck on a zombie handle.
        silent_transport = Fake0BBleTransport([], device_name="ECO-WORTHY 0B_7808")
        prov = EcoWorthyBleProvider(
            "eco_zombie",
            {
                "mac_address": "C0:D1:1F:F0:7A:49",
                "protocol": "ecoworthy_0b",
                "connection_mode": "persistent",
                "init_wait_s": 0.03,
                "stream_timeout_s": 0.1,
            },
            transport=silent_transport,
        )
        with self.assertRaises(BatteryTimeoutError):
            await prov.read_telemetry()
        self.assertEqual(silent_transport.disconnect_count, 1)
        self.assertFalse(silent_transport.is_connected)

    async def test_manager_deduplicates_status_events_resets_and_tracks_downtime(self):
        class FlakyProvider:
            def __init__(self):
                self.fail_remaining = 2
                self.disconnect_calls = 0
                self.active_calls = 0
                self.max_concurrent = 0
                self.connected = False

            def metadata(self):
                return EcoWorthyBleProvider.metadata()

            def health(self):
                from batteries.models import BatteryHealth
                return BatteryHealth(connected=self.connected)

            async def disconnect(self):
                self.disconnect_calls += 1
                self.connected = False

            async def read_telemetry(self):
                self.active_calls += 1
                self.max_concurrent = max(self.max_concurrent, self.active_calls)
                try:
                    await asyncio.sleep(0.02)
                    if self.fail_remaining > 0:
                        self.fail_remaining -= 1
                        raise BatteryConnectionError("Simulated link drop")
                    self.connected = True
                    return build_ow0b_telemetry(
                        EcoWorthy0BParser(expected_mac="C0:D1:1F:F0:7A:49").feed(OW0B_REAL_A1)[0],
                        EcoWorthy0BParser(expected_mac="C0:D1:1F:F0:7A:49").feed(OW0B_REAL_A2)[0],
                    )
                finally:
                    self.active_calls -= 1

        bus = EventBus()
        status_events = []
        bus.subscribe("battery.status_changed", lambda evt: status_events.append(evt.payload))

        mgr = BatteryManager(bus)
        mgr.BACKOFF_STEPS_S = (0.02, 0.02)
        flaky = FlakyProvider()
        managed = ManagedBattery("flaky_01", "Flaky", "ecoworthy_ble", flaky, enabled=True, poll_interval=10)
        mgr.register_instance(managed)

        # Start background loop: 2 failures -> 1 recovery
        await mgr.start_all()
        await asyncio.sleep(0.5)
        await mgr.stop_all()

        # Exactly 2 status_changed events: one ERROR (no duplicate spam!), one CONNECTED with downtime_s
        self.assertEqual([e["status"] for e in status_events], ["ERROR", "CONNECTED"])
        self.assertIn("Simulated link drop", status_events[0]["error"])
        self.assertIn("downtime_s", status_events[1])
        self.assertGreaterEqual(status_events[1]["downtime_s"], 0.0)
        # Auto-recovery must have reset the transport after each failure
        self.assertGreaterEqual(flaky.disconnect_calls, 2)

        # Verify poll_lock prevents overlapping read_once() and reconnect_battery()
        flaky2 = FlakyProvider()
        flaky2.fail_remaining = 0
        managed2 = ManagedBattery("lock_01", "Lock", "ecoworthy_ble", flaky2, enabled=True, poll_interval=10)
        mgr2 = BatteryManager(bus)
        mgr2.register_instance(managed2)
        await asyncio.gather(
            mgr2.read_once("lock_01"),
            mgr2.reconnect_battery("lock_01"),
        )
        self.assertEqual(flaky2.max_concurrent, 1)


if __name__ == "__main__":
    unittest.main()
