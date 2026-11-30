import asyncio
from collections import deque
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from pymata4.private_constants import PrivateConstants

from core.node_manager import NodeManager
from nodes.base_node import NodeStatus
from nodes.firmata_node import (
    FirmataNode,
    _create_tracked_board,
    _force_close_board,
    _safe_get_capability_report,
    _safe_get_firmware_version,
    _safe_reporter,
)
from nodes.secure_firmata_node import SecureFirmataNode


class TestSecureFirmataNode(unittest.TestCase):
    def test_node_manager_creates_secure_firmata_node(self):
        mgr = NodeManager()
        cfg = {
            "driver": "secure_standard_firmata_wifi",
            "host": "192.168.1.100",
            "port": 3030,
            "auth_key": "test_secret_key_123",
            "use_tls": False,
            "enabled": True,
        }
        node = mgr.create_node("secure_node_01", cfg)
        self.assertIsInstance(node, SecureFirmataNode)
        self.assertEqual(node.auth_key, "test_secret_key_123")
        self.assertFalse(node.use_tls)

    def test_secure_firmata_node_initialization(self):
        node = SecureFirmataNode(
            node_id="sec_01",
            driver="secure_standard_firmata_wifi",
            host="192.168.1.150",
            port=3030,
            auth_key="my_key",
        )
        self.assertEqual(node.id, "sec_01")
        self.assertEqual(node.auth_key, "my_key")
        self.assertFalse(node._authenticated)


class TestFirmataNodeResilience(unittest.IsolatedAsyncioTestCase):
    """Tests for socket leak prevention, heartbeat PONG auth-revocation detection, and timeout recovery."""

    async def test_failed_init_closes_socket_and_does_not_leak(self):
        closed_socks = []

        class FailingFakePymata4:
            def __init__(self, **kwargs):
                self.shutdown_flag = False
                self.sock = MagicMock()
                self.sock.close.side_effect = lambda: closed_socks.append(self.sock)
                raise RuntimeError("Firmata Sketch Firmware Version Not Found")

            def _stop_threads(self):
                pass

            def shutdown(self):
                self.shutdown_flag = True

        node = FirmataNode(
            node_id="n_leak",
            driver="standard_firmata_wifi",
            host="192.168.1.107",
            port=3030,
            max_retries=1,
            timeout=2,
        )
        with patch("nodes.firmata_node.pymata4.Pymata4", FailingFakePymata4):
            ok = await node.connect()

        self.assertFalse(ok)
        self.assertIsNone(node._board)
        self.assertEqual(len(closed_socks), 1)
        self.assertEqual(node.status, NodeStatus.DISCONNECTED)

    async def test_heartbeat_send_failure_marks_node_disconnected(self):
        node = FirmataNode(
            node_id="n_hb_err",
            driver="standard_firmata_wifi",
            host="192.168.1.107",
            port=3030,
        )
        fake_board = MagicMock()
        fake_board.shutdown_flag = False
        fake_board._send_sysex.side_effect = BrokenPipeError("Socket broken")
        node._board = fake_board
        node._mark_connected()

        await node._heartbeat_loop()

        self.assertFalse(node.is_connected())
        self.assertTrue(fake_board.shutdown_flag)

    async def test_heartbeat_pong_detects_mcu_auth_revocation_and_pong_timeout(self):
        node = SecureFirmataNode(
            node_id="sec_pong",
            driver="secure_standard_firmata_wifi",
            host="192.168.1.107",
            port=3030,
            auth_key="secret_key_123",
            heartbeat_timeout=5.0,
        )
        fake_board = MagicMock()
        fake_board.shutdown_flag = False
        fake_board.the_data_receive_thread.is_alive.return_value = True
        fake_board.the_reporter_thread.is_alive.return_value = True
        fake_board.sock.fileno.return_value = 10
        fake_board.sock.getsockopt.return_value = 0

        node._board = fake_board
        node._authenticated = True
        node._mark_connected()

        # 1. Valid authenticated PONG keeps probe healthy
        node._on_heartbeat_pong([1])
        self.assertTrue(await node.probe_connection())

        # 2. PONG timeout marks node disconnected
        node._last_pong_monotonic = time.monotonic() - 10.0
        self.assertFalse(await node.probe_connection())
        self.assertFalse(node.is_connected())

        # 3. MCU reporting unauthenticated PONG [0] while host thinks it's authenticated -> immediate disconnect
        node._mark_connected()
        node._authenticated = True
        node._last_pong_monotonic = time.monotonic()
        node._on_heartbeat_pong([0])
        self.assertTrue(node._mcu_auth_revoked)
        self.assertFalse(await node.probe_connection())
        self.assertFalse(node.is_connected())

    async def test_secure_firmware_template_has_zombie_socket_and_remote_recovery_guards(self):
        with open(
            "iot_hardware/firmware/templates/secure_firmata_wifi/SecureStandardFirmataWiFi.ino",
            "r",
            encoding="utf-8",
        ) as f:
            ino = f.read()

        self.assertIn("stream.stop();", ino)
        self.assertIn("WIFI_NONE_SLEEP", ino)
        self.assertIn("WiFi.setAutoReconnect(true)", ino)
        self.assertIn("WiFi.persistent(false)", ino)
        self.assertIn("SYSEX_HEARTBEAT_PING", ino)
        self.assertIn("SYSEX_HEARTBEAT_PONG", ino)
        self.assertIn("UNAUTH_CLIENT_TIMEOUT_MS", ino)
        self.assertIn("ISOLATION_REBOOT_TIMEOUT_MS", ino)
        self.assertIn("ESP.restart()", ino)
        self.assertIn("Wire.setClockStretchLimit(15000)", ino)

    def test_safe_reporter_exits_cleanly_on_partial_sysex_shutdown(self):
        """Regression test: truncated Sysex frame on socket disconnect must NOT trap _reporter at 100% CPU."""
        board = MagicMock()
        board.run_event = threading.Event()
        board.run_event.set()
        board._is_running.side_effect = lambda: board.run_event.is_set()
        board._stop_threads.side_effect = lambda: board.run_event.clear()
        board.shutdown_flag = False
        board.sleep_tune = 0.005
        board.the_deque = deque([PrivateConstants.START_SYSEX, 0x7B, 0x01])  # Missing END_SYSEX
        board.report_dispatch = {0x7B: [MagicMock(), 0]}
        board.sock = None

        t = threading.Thread(target=_safe_reporter, args=(board,), daemon=True)
        t.start()
        time.sleep(0.05)  # Allow reporter to consume START_SYSEX and wait mid-frame

        _force_close_board(board)
        t.join(timeout=1.0)
        self.assertFalse(t.is_alive(), "_safe_reporter leaked as a zombie thread after partial Sysex shutdown")

    def test_safe_reporter_exits_cleanly_on_partial_command_shutdown(self):
        """Regression test: truncated multi-byte command on disconnect must NOT trap _reporter."""
        board = MagicMock()
        board.run_event = threading.Event()
        board.run_event.set()
        board._is_running.side_effect = lambda: board.run_event.is_set()
        board._stop_threads.side_effect = lambda: board.run_event.clear()
        board.shutdown_flag = False
        board.sleep_tune = 0.005
        board.the_deque = deque([0xE0, 0x05])  # Analog message expects 2 args, only 1 arrived
        board.report_dispatch = {0xE0: [MagicMock(), 2]}
        board.sock = None

        t = threading.Thread(target=_safe_reporter, args=(board,), daemon=True)
        t.start()
        time.sleep(0.05)

        _force_close_board(board)
        t.join(timeout=1.0)
        self.assertFalse(t.is_alive(), "_safe_reporter leaked as a zombie thread after partial command shutdown")

    def test_safe_reporter_dispatches_valid_sysex_and_drains_unknown_sysex(self):
        """Verify valid frames still dispatch cleanly even after an unknown Sysex command."""
        received = []
        done = threading.Event()

        def _on_pong(data):
            received.append(list(data))
            done.set()

        board = MagicMock()
        board.run_event = threading.Event()
        board.run_event.set()
        board._is_running.side_effect = lambda: board.run_event.is_set()
        board._stop_threads.side_effect = lambda: board.run_event.clear()
        board.shutdown_flag = False
        board.sleep_tune = 0.005
        board.the_deque = deque([
            # Unknown Sysex command 0x6E should be drained cleanly up to END_SYSEX
            PrivateConstants.START_SYSEX, 0x6E, 0x01, 0x02, PrivateConstants.END_SYSEX,
            # Followed immediately by a valid Sysex PONG (0x7B)
            PrivateConstants.START_SYSEX, 0x7B, 0x01, PrivateConstants.END_SYSEX,
        ])
        board.report_dispatch = {0x7B: [_on_pong, 0]}
        board.sock = None

        t = threading.Thread(target=_safe_reporter, args=(board,), daemon=True)
        t.start()
        self.assertTrue(done.wait(timeout=1.0), "Valid Sysex frame was not dispatched after unknown Sysex")
        self.assertEqual(received, [[1]])

        _force_close_board(board)
        t.join(timeout=1.0)
        self.assertFalse(t.is_alive())

    def test_safe_query_methods_abort_immediately_on_shutdown(self):
        """Verify patched Pymata4 query loops abort promptly on shutdown_flag instead of hanging."""
        board = MagicMock()
        board.shutdown_flag = True
        board.sleep_tune = 0.005
        board.query_reply_data = {
            PrivateConstants.REPORT_FIRMWARE: "",
            PrivateConstants.CAPABILITY_RESPONSE: None,
        }

        t0 = time.monotonic()
        self.assertIsNone(_safe_get_firmware_version(board))
        self.assertIsNone(_safe_get_capability_report(board))
        self.assertLess(time.monotonic() - t0, 0.5)


if __name__ == "__main__":
    unittest.main()
