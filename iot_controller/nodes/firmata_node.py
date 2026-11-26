import asyncio
import socket
import threading
import time
from typing import Any, Optional, Union
from pymata4 import pymata4

from utils.logging import get_logger
from .base_node import BaseNode, NodeStatus, parse_pin

SYSEX_HEARTBEAT_PING = 0x7A
SYSEX_HEARTBEAT_PONG = 0x7B

# Safe monkey-patch for Pymata4 to prevent IndexError on early ESP8266 analog packets
_orig_analog_message = pymata4.Pymata4._analog_message


def _safe_analog_message(self, data):
    if data and hasattr(self, "analog_pins"):
        pin = data[0]
        if pin < len(self.analog_pins):
            try:
                _orig_analog_message(self, data)
            except (IndexError, AttributeError):
                pass


pymata4.Pymata4._analog_message = _safe_analog_message


# Safe monkey-patch for Pymata4 _tcp_receiver to handle remote socket FIN (b"") and periodic timeouts cleanly
def _safe_tcp_receiver(self):
    self.run_event.wait()
    while self._is_running() and not self.shutdown_flag:
        try:
            sock = getattr(self, "sock", None)
            if not sock:
                break
            chunk = sock.recv(128)
            if not chunk:
                # Socket closed by remote host (0 bytes returned)
                self.shutdown_flag = True
                break
            self.the_deque.extend(chunk)
        except socket.timeout:
            # Periodic wakeup so shutdown_flag is checked promptly without deadlocking the thread
            continue
        except Exception:
            self.shutdown_flag = True
            break


pymata4.Pymata4._tcp_receiver = _safe_tcp_receiver


# Safe monkey-patch for Pymata4 _reporter to prevent thread crash on unknown sysex or unhandled bytes
_orig_reporter = pymata4.Pymata4._reporter


def _safe_reporter(self):
    self.run_event.wait()
    while self._is_running() and not self.shutdown_flag:
        if len(self.the_deque):
            try:
                _orig_reporter(self)
            except Exception:
                time.sleep(0.01)
        else:
            time.sleep(self.sleep_tune)


pymata4.Pymata4._reporter = _safe_reporter


def _force_close_board(board: Any) -> None:
    """Force-close a Pymata4 instance's socket and stop its threads, even after partial __init__ failure."""
    if board is None:
        return
    try:
        board.shutdown_flag = True
        if hasattr(board, "_stop_threads"):
            board._stop_threads()
    except Exception:
        pass
    sock = getattr(board, "sock", None)
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
        try:
            sock.close()
        except Exception:
            pass
        try:
            board.sock = None
        except Exception:
            pass
    try:
        board.shutdown()
    except Exception:
        pass


def _create_tracked_board(holder: list, cancelled: threading.Event, **kwargs) -> Any:
    """
    Instantiate Pymata4 while capturing the object reference immediately in `holder`.
    Guarantees socket & thread cleanup on both init exceptions and external timeout cancellation.
    """
    base_cls = pymata4.Pymata4
    if not isinstance(base_cls, type):
        # Support unit tests where pymata4.Pymata4 is patched with a mock callable
        board = base_cls(**kwargs)
        holder.append(board)
        if cancelled.is_set():
            _force_close_board(board)
            raise TimeoutError("Connection attempt cancelled before completion")
        return board

    class _TrackedPymata4(base_cls):
        def __init__(self, *a, **kw):
            holder.append(self)
            try:
                super().__init__(*a, **kw)
            except Exception:
                _force_close_board(self)
                raise

    board = _TrackedPymata4(**kwargs)
    if cancelled.is_set():
        _force_close_board(board)
        raise TimeoutError("Connection attempt cancelled after completion")
    return board


class FirmataNode(BaseNode):
    """Pymata4 / StandardFirmataWiFi node implementation."""

    _start_heartbeat_on_base_connect: bool = True

    def __init__(self, node_id: str, driver: str, host: str, port: int = 3030, enabled: bool = True, **kwargs):
        heartbeat_timeout = float(kwargs.pop("heartbeat_timeout", 12.0))
        super().__init__(node_id, driver, host, port, enabled, **kwargs)
        self._board: Optional[pymata4.Pymata4] = None
        self._logger = get_logger("FirmataNode", node_id=self.id)
        self._i2c_initialized = False
        self._heartbeat_task: Optional[asyncio.Task] = None
        self._connect_lock = asyncio.Lock()
        self._heartbeat_timeout_s: float = heartbeat_timeout
        self._last_pong_monotonic: Optional[float] = None
        self._pong_received: bool = False
        self._mcu_auth_revoked: bool = False

    def _on_heartbeat_pong(self, data) -> None:
        """Handle SYSEX_HEARTBEAT_PONG (0x7B) returned by resilient TerraNode firmware."""
        self._last_pong_monotonic = time.monotonic()
        self._pong_received = True
        if data and len(data) >= 1 and int(data[0]) == 0:
            if getattr(self, "_authenticated", False):
                self._mcu_auth_revoked = True

    async def connect(self) -> bool:
        if not self.enabled:
            self._logger.info(f"Node {self.id} is disabled. Skipping connection.")
            return False

        async with self._connect_lock:
            # Close any stale board before opening a new TCP session
            if self._board is not None:
                _force_close_board(self._board)
                self._board = None

            self._last_pong_monotonic = None
            self._pong_received = False
            self._mcu_auth_revoked = False

            max_retries = self.max_retries
            for attempt in range(1, max_retries + 1):
                self._logger.info(f"Connecting to NodeMCU at {self.host}:{self.port} (attempt {attempt}/{max_retries})...")
                start_time = time.time()
                holder: list = []
                cancelled = threading.Event()

                def _init_board():
                    return _create_tracked_board(
                        holder,
                        cancelled,
                        ip_address=self.host,
                        ip_port=self.port,
                        arduino_wait=self.arduino_wait,
                        shutdown_on_exception=True,
                    )

                try:
                    loop = asyncio.get_running_loop()
                    board = await asyncio.wait_for(
                        loop.run_in_executor(None, _init_board),
                        timeout=self.timeout
                    )
                    self._board = board
                    self._latency_ms = (time.time() - start_time) * 1000

                    # Register bidirectional heartbeat PONG (0x7B) handler immediately
                    if hasattr(board, "report_dispatch"):
                        board.report_dispatch[SYSEX_HEARTBEAT_PONG] = [self._on_heartbeat_pong, 0]

                    # Configure balanced TCP keepalive, TCP_NODELAY, and 2s socket timeout for clean thread exit
                    if hasattr(board, "sock") and board.sock:
                        try:
                            board.sock.settimeout(2.0)
                            board.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                            board.sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                            if hasattr(socket, "SIO_KEEPALIVE_VALS"):
                                # Windows: (on_off, keepalive_time_ms, keepalive_interval_ms) -> 5s idle, 1.5s interval
                                board.sock.ioctl(socket.SIO_KEEPALIVE_VALS, (1, 5000, 1500))
                            else:
                                if hasattr(socket, "TCP_KEEPIDLE"):
                                    board.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 5)
                                if hasattr(socket, "TCP_KEEPINTVL"):
                                    board.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 2)
                                if hasattr(socket, "TCP_KEEPCNT"):
                                    board.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 3)
                        except Exception as ke:
                            self._logger.debug(f"Could not apply socket keepalive: {ke}")

                    self._mark_connected()
                    self._logger.info(f"Successfully connected to Node {self.id} (latency: {self._latency_ms:.1f}ms).")

                    # Start active MCU watchdog heartbeat ping loop (SecureFirmataNode defers until post-auth)
                    if self._start_heartbeat_on_base_connect:
                        self._start_heartbeat()
                    return True
                except Exception as e:
                    cancelled.set()
                    err_str = str(e)
                    err_msg = f"Connection attempt {attempt} failed for {self.id} ({self.host}:{self.port}): {e}"
                    self._logger.warning(err_msg)
                    if "Sketch Firmware Version Not Found" in err_str:
                        self._logger.error(
                            f"[DIAGNOSTIC HINT] Node '{self.id}' ({self.host}:{self.port}) did not respond to Firmata query. "
                            "1) Ensure StandardFirmataWiFi/ConfigurableFirmata is flashed on NodeMCU. "
                            "2) Check IP and port in system.yaml. "
                            "3) Run with '--mock' / MOCK_NODES=true if testing without physical hardware."
                        )
                    # Force-close both any in-flight tracked board and self._board so no zombie socket leaks
                    for leaked in holder:
                        _force_close_board(leaked)
                    if self._board:
                        _force_close_board(self._board)
                        self._board = None

                    if attempt < max_retries:
                        await asyncio.sleep(1.5)
                    else:
                        self._mark_disconnected(reason=err_msg)
                        return False
            return False

    def _start_heartbeat(self) -> None:
        self._stop_heartbeat()
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())

    def _stop_heartbeat(self) -> None:
        if self._heartbeat_task:
            self._heartbeat_task.cancel()
            self._heartbeat_task = None

    async def _heartbeat_loop(self) -> None:
        """Periodic background heartbeat sending Sysex 0x7A every 2.0s and checking liveness/PONG."""
        while self.is_connected() and self._board:
            board = self._board
            try:
                if getattr(board, "shutdown_flag", False):
                    self._mark_disconnected(reason="Board shutdown flag detected during heartbeat")
                    break

                if self._mcu_auth_revoked:
                    self._logger.warning(
                        f"Node '{self.id}' reported unauthenticated session via heartbeat PONG (MCU watchdog reset). Reconnecting..."
                    )
                    board.shutdown_flag = True
                    self._mark_disconnected(reason="MCU revoked session authentication")
                    break

                if (
                    self._pong_received
                    and self._last_pong_monotonic is not None
                    and (time.monotonic() - self._last_pong_monotonic) > self._heartbeat_timeout_s
                ):
                    self._logger.warning(
                        f"Node '{self.id}' heartbeat PONG timeout (>{self._heartbeat_timeout_s:.0f}s). Marking disconnected."
                    )
                    board.shutdown_flag = True
                    self._mark_disconnected(reason="Heartbeat PONG timeout")
                    break

                if board and hasattr(board, "_send_sysex"):
                    board._send_sysex(SYSEX_HEARTBEAT_PING, [200 & 0x7F, (200 >> 7) & 0x7F])
            except Exception as exc:
                self._logger.warning(
                    f"Heartbeat send failed for Node '{self.id}': {exc}. Marking disconnected."
                )
                try:
                    board.shutdown_flag = True
                except Exception:
                    pass
                self._mark_disconnected(reason=f"Heartbeat send error: {exc}")
                break

            try:
                await asyncio.sleep(2.0)
            except asyncio.CancelledError:
                break

    async def disconnect(self) -> None:
        self._stop_heartbeat()
        self._last_pong_monotonic = None
        self._pong_received = False
        self._mcu_auth_revoked = False
        if self._board:
            self._logger.info(f"Disconnecting Node {self.id}...")
            board = self._board
            self._board = None
            self._i2c_initialized = False
            try:
                loop = asyncio.get_running_loop()
                await loop.run_in_executor(None, _force_close_board, board)
            except Exception as e:
                self._logger.warning(f"Error shutting down board for {self.id}: {e}")
        self._mark_disconnected(reason="Explicit disconnect")

    async def reconnect(self) -> bool:
        self._reconnect_count += 1
        self._status = NodeStatus.RECONNECTING
        self._logger.info(f"Attempting reconnection {self._reconnect_count} for Node {self.id}...")
        await self.disconnect()
        # Pause 2.5s to allow microcontrollers (ESP8266/MKR1000) WiFiServerStream to clear old socket state
        await asyncio.sleep(2.5)
        return await self.connect()

    async def probe_connection(self) -> bool:
        """Non-disruptive, thread-safe health check for FirmataNode."""
        if not self.enabled or not self._board:
            if self.is_connected():
                self._mark_disconnected("Board missing or disabled")
            return False

        board = self._board

        # 0. Check bidirectional heartbeat health (MCU auth revocation or PONG timeout)
        if self._mcu_auth_revoked:
            self._mark_disconnected("MCU revoked session authentication")
            return False
        if (
            self._pong_received
            and self._last_pong_monotonic is not None
            and (time.monotonic() - self._last_pong_monotonic) > self._heartbeat_timeout_s
        ):
            self._mark_disconnected("Heartbeat PONG timeout")
            return False

        # 1. Check if Pymata4 flagged shutdown
        if getattr(board, "shutdown_flag", False):
            self._mark_disconnected("Pymata4 board shutdown flag is set")
            return False

        # 2. Check if Pymata4 background threads are running
        rx_thread = getattr(board, "the_data_receive_thread", None)
        rep_thread = getattr(board, "the_reporter_thread", None)
        if rx_thread and not rx_thread.is_alive():
            self._mark_disconnected("Pymata4 receive thread died")
            return False
        if rep_thread and not rep_thread.is_alive():
            self._mark_disconnected("Pymata4 reporter thread died")
            return False

        # 3. Check underlying OS socket file descriptor validity
        sock = getattr(board, "sock", None)
        if not sock or getattr(sock, "fileno", lambda: -1)() == -1:
            self._mark_disconnected("Underlying TCP socket is closed")
            return False

        # 4. Check socket error option from OS without invoking recv/select
        try:
            err = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
            if err != 0:
                self._mark_disconnected(f"Socket OS error: {err}")
                return False
        except Exception as e:
            self._mark_disconnected(f"Socket check error: {e}")
            return False

        return True

    def set_pin_mode_digital_output(self, pin: Union[str, int]) -> None:
        pin_num = parse_pin(pin)
        if self._board:
            self._board.set_pin_mode_digital_output(pin_num)

    def set_pin_mode_digital_input(self, pin: Union[str, int], callback=None) -> None:
        pin_num = parse_pin(pin)
        if self._board:
            self._board.set_pin_mode_digital_input(pin_num, callback=callback)

    def set_pin_mode_analog_input(self, pin: Union[str, int], callback=None) -> None:
        pin_num = parse_pin(pin)
        if self._board:
            self._board.set_pin_mode_analog_input(pin_num, callback=callback)

    def set_pin_mode_servo(self, pin: Union[str, int], min_pulse: int = 544, max_pulse: int = 2400) -> None:
        pin_num = parse_pin(pin)
        if self._board:
            self._board.set_pin_mode_servo(pin_num, min_pulse=min_pulse, max_pulse=max_pulse)

    def set_pin_mode_i2c(self) -> None:
        if self._board and not self._i2c_initialized:
            self._board.set_pin_mode_i2c()
            self._i2c_initialized = True

    def digital_write(self, pin: Union[str, int], value: int) -> None:
        pin_num = parse_pin(pin)
        if self._board:
            self._board.digital_write(pin_num, 1 if value else 0)

    def digital_read(self, pin: Union[str, int]) -> int:
        pin_num = parse_pin(pin)
        if self._board:
            res = self._board.digital_read(pin_num)
            return res[0] if res else 0
        return 0

    def analog_read(self, pin: Union[str, int]) -> int:
        pin_num = parse_pin(pin)
        if self._board:
            res = self._board.analog_read(pin_num)
            return res[0] if res else 0
        return 0

    def analog_write(self, pin: Union[str, int], value: int) -> None:
        pin_num = parse_pin(pin)
        if self._board:
            try:
                self._board.set_pin_mode_pwm(pin_num)
            except Exception:
                pass
            if hasattr(self._board, "pwm_write"):
                self._board.pwm_write(pin_num, value)
            elif hasattr(self._board, "analog_write"):
                self._board.analog_write(pin_num, value)

    def servo_write(self, pin: Union[str, int], angle: int) -> None:
        pin_num = parse_pin(pin)
        if self._board:
            self._board.servo_write(pin_num, angle)

    async def i2c_write(self, address: int, data: list) -> None:
        if self._board:
            self.set_pin_mode_i2c()
            loop = asyncio.get_running_loop()
            await loop.run_in_executor(None, self._board.i2c_write, address, data)

    async def i2c_read(self, address: int, register: int, num_bytes: int, timeout: float = 2.0) -> list:
        if not self._board:
            raise RuntimeError(f"Node {self.id} board is not connected.")

        self.set_pin_mode_i2c()

        event = asyncio.Event()
        result_raw = []
        loop = asyncio.get_running_loop()

        def _i2c_cb(data):
            nonlocal result_raw
            # pymata4 callback format: [pin_type(6), address, register, raw_byte0, raw_byte1, ..., timestamp]
            if len(data) >= 4 and data[1] == address and data[2] == register:
                raw_bytes = data[3:-1] if isinstance(data[-1], float) else data[3:]
                if len(raw_bytes) == num_bytes:
                    result_raw = list(raw_bytes)
                    if not loop.is_closed():
                        loop.call_soon_threadsafe(event.set)

        # Ensure pymata4 updates callback for this address in its internal map before sending request
        if hasattr(self._board, "i2c_map") and address in self._board.i2c_map:
            with self._board.the_i2c_map_lock:
                self._board.i2c_map[address]["callback"] = _i2c_cb

        self._board.i2c_read(address, register, num_bytes, callback=_i2c_cb)

        try:
            await asyncio.wait_for(event.wait(), timeout=timeout)
            return result_raw
        except asyncio.TimeoutError:
            raise RuntimeError(
                f"Node {self.id}: Timeout reading I2C address 0x{address:02X} register 0x{register:02X}"
            )
        finally:
            if self._board and hasattr(self._board, "i2c_map") and address in self._board.i2c_map:
                try:
                    with self._board.the_i2c_map_lock:
                        if self._board.i2c_map[address].get("callback") == _i2c_cb:
                            self._board.i2c_map[address]["callback"] = None
                except Exception:
                    pass
