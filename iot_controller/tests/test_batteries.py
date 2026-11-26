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
    BatteryProtocolError,
    BatteryTimeoutError,
)
from batteries.providers.ecoworthy_ble import EcoWorthyBleProvider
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


if __name__ == "__main__":
    unittest.main()
