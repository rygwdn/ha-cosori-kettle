"""DataUpdateCoordinator for Cosori Kettle BLE."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta
import logging
from typing import Any

from bleak.backends.device import BLEDevice
from bleak.exc import BleakError

from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.device_registry import (
    CONNECTION_BLUETOOTH,
    DeviceInfo,
    format_mac,
)
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from homeassistant.helpers.storage import Store

from .const import (
    ACK_TIMEOUT_RETRY_DELAY,
    DOMAIN,
    MAX_RECONNECT_ATTEMPTS,
    PROTOCOL_VERSION_V1,
    UPDATE_INTERVAL,
    MAX_TEMP_F,
    MIN_TEMP_F,
    MODE_BOIL,
    MODE_COFFEE,
    MODE_GREEN_TEA,
    MODE_MY_TEMP,
    MODE_OOLONG,
)
from .cosori_kettle.client import CosoriKettleBLEClient
from .cosori_kettle.exceptions import (
    InvalidRegistrationKeyError,
    ProtocolError,
)
from .cosori_kettle.protocol import (
    CMD_CTRL,
    CMD_POLL,
    CompactStatus,
    ExtendedStatus,
    Frame,
    parse_compact_status,
    parse_extended_status,
)

_LOGGER = logging.getLogger(__name__)

# Temperature for each fixed mode (in Fahrenheit)
MODE_TEMPS = {
    MODE_BOIL: 212,
    MODE_GREEN_TEA: 180,
    MODE_OOLONG: 195,
    MODE_COFFEE: 205,
}


class CosoriKettleCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinator for Cosori Kettle BLE communication."""

    def __init__(
        self,
        hass: HomeAssistant,
        ble_device: BLEDevice,
        registration_key: bytes,
    ) -> None:
        """Initialize the coordinator.

        Args:
            hass: Home Assistant instance
            ble_device: BLE device object
            registration_key: 16-byte registration key for authentication
        """
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{ble_device.address}",
            update_interval=timedelta(seconds=UPDATE_INTERVAL),
        )
        self._ble_device = ble_device
        self._protocol_version = PROTOCOL_VERSION_V1
        self._registration_key = registration_key
        self._lock = asyncio.Lock()

        self._store = Store(
            hass, 1, f"{DOMAIN}.{ble_device.address}.preferences"
        )
        self._preferences: dict[str, Any] = {
            "always_hold_duration": 1800,
        }

        # Device information
        self._hw_version: str | None = None
        self._sw_version: str | None = None
        self._model_number: str | None = None
        self._manufacturer: str | None = None

        # BLE client (will be initialized in async_start)
        self._client: CosoriKettleBLEClient | None = None

    @property
    def device_info(self) -> DeviceInfo:
        """Entity device info."""
        return DeviceInfo(
            identifiers={(DOMAIN, format_mac(self._ble_device.address))},
            name="Cosori Kettle",
            manufacturer=self.manufacturer or "Cosori",
            model=self.model_number or "Smart Kettle",
            hw_version=self.hardware_version,
            sw_version=self.software_version,
            suggested_area="Kitchen",
            connections={(CONNECTION_BLUETOOTH, self._ble_device.address)},
        )

    @property
    def formatted_address(self) -> str | None:
        """Return the mac address of the kettle."""
        return format_mac(self._ble_device.address)

    @property
    def hardware_version(self) -> str | None:
        """Return the hardware version."""
        return self._hw_version

    @property
    def software_version(self) -> str | None:
        """Return the software version."""
        return self._sw_version

    @property
    def model_number(self) -> str | None:
        """Return the model number."""
        return self._model_number

    @property
    def manufacturer(self) -> str | None:
        """Return the manufacturer."""
        return self._manufacturer

    @property
    def protocol_version(self) -> int:
        """Return the detected protocol version."""
        return self._protocol_version

    def supports_setting(self, field: str) -> bool:
        """Whether the latest extended status reports a V1 setting."""
        return (
            self._protocol_version == PROTOCOL_VERSION_V1
            and type((self.data or {}).get(field)) is bool
        )

    async def _require_setting(self, field: str, name: str) -> ExtendedStatus:
        """Check current capability before writing a new V1 setting.

        Caller holds the coordinator lock. Never send an unverified setting
        command to legacy or unknown firmware.
        """
        if self._protocol_version != PROTOCOL_VERSION_V1:
            raise UpdateFailed(f"{name} requires protocol V1")
        status = await self._read_setting_status()
        if type(getattr(status, field)) is not bool:
            raise UpdateFailed(f"{name} is not reported by this kettle")
        return status

    async def async_start(self) -> None:
        """Start the coordinator."""
        stored = await self._store.async_load()
        if isinstance(stored, dict):
            self._preferences.update(stored)

        duration = self._preferences.get("always_hold_duration")
        if type(duration) is not int or not 300 <= duration <= 3600:
            self._preferences["always_hold_duration"] = 1800

        try:
            await self._connect()
            # Do initial update
            await self.async_config_entry_first_refresh()
        except Exception as err:
            _LOGGER.error("Failed to start coordinator: %s", err)
            raise

    async def async_stop(self) -> None:
        """Disconnect and persist preferences before an entry reload."""
        async with self._lock:
            await self._disconnect()
            # Flush any delayed preference write before a new coordinator
            # loads the same storage key.
            await self._store.async_save(self._preferences.copy())

    async def _connect(self) -> None:
        """Connect to the device."""
        if self._client and self._client.is_connected:
            return

        _LOGGER.debug("Connecting to %s", self._ble_device.address)

        try:
            # Get updated BLE device from HA's Bluetooth manager
            ble_device = bluetooth.async_ble_device_from_address(
                self.hass, self._ble_device.address, connectable=True
            )

            if ble_device is None:
                raise UpdateFailed("Device not found")

            # Create our BLE client wrapper
            self._client = CosoriKettleBLEClient(
                ble_device,
                registration_key=self._registration_key,
                protocol_version=self._protocol_version,
                notification_callback=self._frame_handler,
                disconnected_callback=self._on_disconnect,
            )

            # Read device info BEFORE connecting (uses temporary client internally)
            device_info = await self._client.read_device_info()
            self._hw_version = device_info.hardware_version
            self._sw_version = device_info.software_version
            self._model_number = device_info.model_number
            self._manufacturer = device_info.manufacturer
            self._protocol_version = device_info.protocol_version

            # Update protocol version on client if detected
            self._client.set_protocol_version(device_info.protocol_version)

            # Now connect for actual communication
            await self._client.connect()

            # Send hello
            await self._send_hello()

            _LOGGER.info(
                "Connected to %s (HW: %s, SW: %s, Protocol: V%d)",
                self._ble_device.address,
                self._hw_version or "unknown",
                self._sw_version or "unknown",
                self._protocol_version,
            )

        except ConfigEntryAuthFailed:
            # Re-raise auth failures to trigger reconfiguration flow
            await self._disconnect()
            raise
        except (BleakError, asyncio.TimeoutError) as err:
            _LOGGER.error("Failed to connect: %s", err)
            await self._disconnect()
            raise UpdateFailed(f"Failed to connect: {err}") from err

    def _on_disconnect(self) -> None:
        """Handle disconnection.

        This callback is called when the BLE connection is lost.
        Updates will attempt to reconnect automatically.
        """
        _LOGGER.warning("Disconnected from %s", self._ble_device.address)
        # The next update cycle will attempt to reconnect

    async def _disconnect(self) -> None:
        """Disconnect from the device."""
        if self._client:
            try:
                await self._client.disconnect()
            except BleakError as err:
                _LOGGER.debug("Error during disconnect: %s", err)
            self._client = None

    @callback
    def _frame_handler(self, frame: Frame) -> None:
        """Handle received frames from BLE client.

        Extended status: ACK response to poll requests (CMD_POLL)
        Compact status: Unsolicited periodic updates from kettle (CMD_CTRL)

        Args:
            frame: Received frame from device
        """
        _LOGGER.debug(
            "Received frame: type=%02x seq=%02x payload=%s",
            frame.frame_type,
            frame.seq,
            frame.payload.hex(),
        )

        if len(frame.payload) < 2:
            return

        cmd_id = frame.payload[1]

        if cmd_id == CMD_POLL:
            # Extended status - ACK to our poll request
            status = parse_extended_status(frame.payload)
            if status.valid:
                self._update_data_from_status(status)
        elif cmd_id == CMD_CTRL:
            # Compact status - unsolicited periodic update from kettle
            status = parse_compact_status(frame.payload)
            if status.valid:
                self._update_data_from_compact_status(status)

    @property
    def last_heating_setting(self) -> tuple[int, int]:
        """Return the last valid heating setting."""
        mode = self._preferences.get("last_mode")
        temp = self._preferences.get("last_temp")

        if (
            type(mode) is int
            and mode in (
                MODE_BOIL, MODE_COFFEE, MODE_GREEN_TEA,
                MODE_OOLONG, MODE_MY_TEMP
            )
            and type(temp) is int
            and MIN_TEMP_F <= temp <= MAX_TEMP_F
        ):
            return mode, temp

        return MODE_BOIL, 212

    def _remember_heating_setting(
        self, stage: int, mode: int, temp: int
    ) -> None:
        """Remember the last observed heating setting."""
        if stage not in (1, 2, 3):
            return

        if mode not in (
            MODE_BOIL, MODE_COFFEE, MODE_GREEN_TEA,
            MODE_OOLONG, MODE_MY_TEMP
        ):
            return

        if not MIN_TEMP_F <= temp <= MAX_TEMP_F:
            return

        if (mode, temp) == self.last_heating_setting:
            return

        self._preferences["last_mode"] = mode
        self._preferences["last_temp"] = temp
        self._store.async_delay_save(
            lambda: self._preferences.copy(), 1
        )

    def _update_data_from_status(self, status: ExtendedStatus) -> None:
        """Update coordinator data from extended status."""
        self._remember_heating_setting(
            status.stage, status.mode, status.setpoint
        )

        duration = status.always_hold_duration

        if (
            duration is not None
            and 300 <= duration <= 3600
            and duration != self._preferences.get("always_hold_duration")
        ):
            self._preferences["always_hold_duration"] = duration
            self._store.async_delay_save(
                lambda: self._preferences.copy(), 1
            )
        self.async_set_updated_data({
            "stage": status.stage,
            "mode": status.mode,
            "setpoint": status.setpoint,
            "temperature": status.temp,
            "my_temp": status.my_temp,
            "configured_hold_time": status.configured_hold_time,
            "remaining_hold_time": status.remaining_hold_time,
            "on_base": status.on_base,
            "baby_formula_enabled": status.baby_formula_enabled,
            "maintain_hold_enabled": status.maintain_hold_enabled,
            "sound_enabled": status.sound_enabled,
            "always_hold_enabled": status.always_hold_enabled,
            "always_hold_duration": status.always_hold_duration,
            "heating": status.stage > 0,
        })

    def _update_data_from_compact_status(self, status: CompactStatus) -> None:
        """Update coordinator data from compact status.

        Compact status is sent periodically by the kettle as unsolicited updates.
        It only contains: stage, mode, setpoint, temp
        Preserve extended-only fields from previous data.
        """

        self._remember_heating_setting(
            status.stage, status.mode, status.setpoint
        )

        # Start with existing data to preserve extended fields
        data = self.data.copy() if self.data else {}

        # Detect state changes (not just temperature changes)
        state_changed = False
        if self.data:
            # Check for stage change (heating state)
            if data.get("stage") != status.stage:
                _LOGGER.debug(
                    "Stage changed: %s -> %s",
                    data.get("stage"),
                    status.stage,
                )
                state_changed = True

            # Check for mode change
            if data.get("mode") != status.mode:
                _LOGGER.debug(
                    "Mode changed: %s -> %s",
                    data.get("mode"),
                    status.mode,
                )
                state_changed = True

            # Check for setpoint change
            if data.get("setpoint") != status.setpoint:
                _LOGGER.debug(
                    "Setpoint changed: %s -> %s",
                    data.get("setpoint"),
                    status.setpoint,
                )
                state_changed = True

        # Update common fields from compact status
        data.update({
            "stage": status.stage,
            "mode": status.mode,
            "setpoint": status.setpoint,
            "temperature": status.temp,
            "heating": status.stage > 0,
        })

        # Initialize extended fields with defaults if not present
        data.setdefault("my_temp", 0)
        data.setdefault("configured_hold_time", 0)
        data.setdefault("remaining_hold_time", 0)
        data.setdefault("on_base", False)
        data.setdefault("baby_formula_enabled", False)

        self.async_set_updated_data(data)

        # If state changed (not just temperature), request full status immediately
        if state_changed:
            _LOGGER.debug("State change detected in compact status, requesting full status")
            asyncio.create_task(self._request_full_status())

    async def _request_full_status(self) -> None:
        """Request a full status update from the kettle.

        Called asynchronously when a state change is detected in compact status
        to get extended fields like remaining_hold_time, on_base, etc.
        """
        async with self._lock:
            try:
                if not self._client or not self._client.is_connected:
                    _LOGGER.debug("Cannot request full status: not connected")
                    return

                _LOGGER.debug("Requesting full status after state change")
                await self._client.send_status_request(wait_for_ack=True)
            except asyncio.TimeoutError:
                _LOGGER.debug("Timeout requesting full status after state change")
            except BleakError as err:
                _LOGGER.debug("Error requesting full status: %s", err)

    async def _send_hello(self) -> None:
        """Send hello packet.

        Raises:
            ConfigEntryAuthFailed: If registration key is invalid
        """
        try:
            await self._client.send_hello()
        except InvalidRegistrationKeyError as err:
            _LOGGER.error("Invalid registration key: %s", err)
            raise ConfigEntryAuthFailed(
                "Registration key is invalid. Please reconfigure the integration."
            ) from err

    async def _send_frame(self, frame: Frame, wait_for_ack: bool = True) -> bytes | None:
        """Send a frame to the device.

        Args:
            frame: Frame to send
            wait_for_ack: Whether to wait for ACK response

        Returns:
            ACK payload if waiting for ACK, None otherwise

        Raises:
            UpdateFailed: If not connected, ACK timeout, or command validation fails
        """
        if not self._client or not self._client.is_connected:
            raise UpdateFailed("Not connected to device")

        try:
            return await self._client.send_frame(frame, wait_for_ack=wait_for_ack)
        except (asyncio.TimeoutError, ValueError, ProtocolError) as err:
            raise UpdateFailed(f"Failed to send frame: {err}") from err

    async def _async_update_data(self) -> dict[str, Any]:
        """Poll the device for status."""
        async with self._lock:
            try:
                # Ensure connection
                if not self._client or not self._client.is_connected:
                    await self._connect()

                # Request status and wait for ACK
                await self._client.send_status_request(wait_for_ack=True)

                # Return current data (updated via notification handler)
                return self.data or {}

            except asyncio.TimeoutError as err:
                # ACK timeout - retry once after delay
                _LOGGER.warning(
                    "ACK timeout during status request, retrying in %ds: %s",
                    ACK_TIMEOUT_RETRY_DELAY,
                    err
                )

                # Wait before retry
                await asyncio.sleep(ACK_TIMEOUT_RETRY_DELAY)

                try:
                    # Retry the status request
                    await self._client.send_status_request(wait_for_ack=True)
                    _LOGGER.info("Retry successful after ACK timeout")
                    return self.data or {}
                except asyncio.TimeoutError:
                    # Second timeout - log but still keep device available
                    _LOGGER.warning("ACK timeout on retry, will try again on next update")
                    return self.data or {}
                except BleakError as retry_err:
                    # Connection lost during retry
                    _LOGGER.error("Bluetooth error during retry: %s", retry_err)
                    raise UpdateFailed(f"Bluetooth error: {retry_err}") from retry_err

            except BleakError as err:
                # Bluetooth error - attempt reconnection
                _LOGGER.error("Bluetooth error during update: %s", err)

                # Try to reconnect
                for attempt in range(1, MAX_RECONNECT_ATTEMPTS + 1):
                    _LOGGER.info("Reconnection attempt %d/%d", attempt, MAX_RECONNECT_ATTEMPTS)
                    try:
                        await self._disconnect()
                        await asyncio.sleep(1)  # Brief delay before reconnect
                        await self._connect()
                        _LOGGER.info("Successfully reconnected on attempt %d", attempt)
                        # Try to get status after reconnecting
                        await self._client.send_status_request(wait_for_ack=True)
                        return self.data or {}
                    except (BleakError, asyncio.TimeoutError) as reconnect_err:
                        _LOGGER.warning(
                            "Reconnection attempt %d failed: %s",
                            attempt,
                            reconnect_err
                        )
                        if attempt == MAX_RECONNECT_ATTEMPTS:
                            # All attempts failed
                            raise UpdateFailed(
                                f"Failed to reconnect after {MAX_RECONNECT_ATTEMPTS} attempts"
                            ) from err

    def _heating_hold_time(self, status: ExtendedStatus) -> int:
        """Resolve the configured hold duration from fresh status."""
        if self._protocol_version == PROTOCOL_VERSION_V1:
            if status.always_hold_enabled is True:
                duration = status.always_hold_duration
                if type(duration) is not int or not 300 <= duration <= 3600:
                    raise UpdateFailed("Invalid Always Hold duration")
                return duration
            if status.always_hold_enabled is None:
                _LOGGER.debug("Always Hold not reported; using legacy zero hold")
        return 0

    async def async_start_heating(self) -> None:
        """Resume the remembered preset only if fresh status confirms idle."""
        async with self._lock:
            status = await self._read_setting_status()
            if status.stage in (1, 2, 3):
                _LOGGER.debug("Kettle already active; skipping generic turn-on")
                return
            if status.stage != 0:
                raise UpdateFailed("Cannot start kettle: unknown heating stage")

            mode, temp_f = self.last_heating_setting
            temp_f = MODE_TEMPS.get(mode, temp_f)
            hold_time = self._heating_hold_time(status)
            await self._client.send_set_mode(mode, temp_f, hold_time)

    async def async_set_mode(
        self, mode: int, temp_f: int, hold_time: int | None = None
    ) -> None:
        """Set an explicit heating mode, respecting Always Hold Temp."""
        async with self._lock:
            if not self._client or not self._client.is_connected:
                raise UpdateFailed("Kettle is not connected")

            if hold_time is None:
                hold_time = 0
                if self._protocol_version == PROTOCOL_VERSION_V1:
                    status = await self._read_setting_status()
                    hold_time = self._heating_hold_time(status)

            await self._client.send_set_mode(mode, temp_f, hold_time)

    async def _read_setting_status(self) -> ExtendedStatus:
        """Read fresh status; retry a timed-out read once. Caller holds lock."""
        for attempt in range(2):
            if not self._client or not self._client.is_connected:
                raise UpdateFailed("Kettle is not connected")
            try:
                payload = await self._client.send_status_request()
            except asyncio.TimeoutError as err:
                if attempt == 1:
                    raise UpdateFailed("Kettle status request timed out") from err
                await asyncio.sleep(0.75)
                continue
            except BleakError as err:
                raise UpdateFailed(f"Bluetooth error reading kettle status: {err}") from err

            status = parse_extended_status(payload or b"")
            if not status.valid:
                raise UpdateFailed("Kettle status unavailable")
            return status

        raise UpdateFailed("Kettle status unavailable")

    async def _set_with_verified_retry(
        self,
        name: str,
        send: Callable[[], Awaitable[bytes | None]],
        matches: Callable[[ExtendedStatus], bool | None],
    ) -> None:
        """Retry an absolute setting only after a timeout and fresh readback.

        Caller holds the coordinator lock. None from matches means the
        relevant state is unknown, not that the setting needs retransmission.
        Heating, authentication and timer commands must not use this helper.
        """
        if not self._client or not self._client.is_connected:
            raise UpdateFailed("Kettle is not connected")

        try:
            await send()
            return  # Existing entity refresh handles the normal ACK path.
        except asyncio.TimeoutError:
            _LOGGER.warning("ACK timeout setting %s; checking device state", name)

        await asyncio.sleep(0.75)
        status = await self._read_setting_status()
        matched = matches(status)
        if matched is True:
            _LOGGER.info("%s already applied despite ACK timeout", name)
            return
        if matched is not False:
            raise UpdateFailed(f"Cannot verify {name}; not retrying")

        _LOGGER.warning("%s not applied; retrying once", name)
        try:
            await send()
        except asyncio.TimeoutError:
            _LOGGER.warning("Retry ACK timed out for %s; checking device state", name)

        # Even if the retry ACK is lost, report success only on fresh readback.
        # Explicit firmware errors and other exceptions are never retried.
        await asyncio.sleep(0.75)
        status = await self._read_setting_status()
        if matches(status) is not True:
            raise UpdateFailed(f"Could not confirm {name} after retry")
        _LOGGER.info("%s verified after retry", name)

    async def async_set_my_temp(self, temp_f: int) -> None:
        """Set my temp."""
        temp_f = max(MIN_TEMP_F, min(MAX_TEMP_F, temp_f))
        async with self._lock:
            await self._set_with_verified_retry(
                "MyBrew temperature",
                lambda: self._client.send_set_my_temp(temp_f),
                lambda status: status.my_temp == temp_f
                if type(status.my_temp) is int
                and MIN_TEMP_F <= status.my_temp <= MAX_TEMP_F else None,
            )

    async def async_set_baby_formula(self, enabled: bool) -> None:
        """Set baby formula mode."""
        async with self._lock:
            await self._client.send_set_baby_formula(enabled)

    async def async_set_maintain_hold(self, enabled: bool) -> None:
        """Set Maintain Hold Temp."""
        async with self._lock:
            await self._require_setting("maintain_hold_enabled", "Maintain Hold Temp")
            await self._set_with_verified_retry(
                "Maintain Hold Temp",
                lambda: self._client.send_set_maintain_hold(enabled),
                lambda status: status.maintain_hold_enabled is enabled
                if status.maintain_hold_enabled is not None else None,
            )

    async def async_set_sound(self, enabled: bool) -> None:
        """Enable or disable kettle sounds."""
        async with self._lock:
            await self._require_setting("sound_enabled", "Kettle Sounds")
            await self._set_with_verified_retry(
                "Kettle Sounds",
                lambda: self._client.send_set_sound(enabled),
                lambda status: status.sound_enabled is enabled
                if status.sound_enabled is not None else None,
            )

    async def async_set_always_hold(self, enabled: bool) -> None:
        """Enable or disable Always Hold Temp."""
        async with self._lock:
            status = await self._require_setting(
                "always_hold_enabled", "Always Hold Temp"
            )

            seconds = 0
            if enabled:
                seconds = status.always_hold_duration
                if type(seconds) is not int or not 300 <= seconds <= 3600:
                    seconds = self._preferences.get("always_hold_duration", 1800)
                if type(seconds) is not int or not 300 <= seconds <= 3600:
                    seconds = 1800

            def matches(status: ExtendedStatus) -> bool | None:
                if status.always_hold_enabled is None:
                    return None
                if status.always_hold_enabled is not enabled:
                    return False
                if not enabled:
                    return True
                if status.always_hold_duration is None:
                    return None
                return status.always_hold_duration == seconds

            await self._set_with_verified_retry(
                "Always Hold Temp",
                lambda: self._client.send_set_always_hold(enabled, seconds),
                matches,
            )

    async def async_set_always_hold_duration(self, seconds: int) -> None:
        """Set persistent Always Hold duration without re-enabling a disabled setting."""
        if type(seconds) is not int or not 300 <= seconds <= 3600:
            raise ValueError("Invalid Always Hold duration")

        async with self._lock:
            status = await self._require_setting(
                "always_hold_enabled", "Always Hold duration"
            )
            if status.always_hold_enabled is not True:
                raise UpdateFailed("Always Hold Temp must be enabled")

            def matches(status: ExtendedStatus) -> bool | None:
                if status.always_hold_enabled is not True:
                    # A physical disable must not be undone by a duration retry.
                    return None
                if status.always_hold_duration is None:
                    return None
                return status.always_hold_duration == seconds

            await self._set_with_verified_retry(
                "Always Hold duration",
                lambda: self._client.send_set_always_hold(True, seconds),
                matches,
            )

    async def async_set_hold_time(self, seconds: int) -> None:
        """Set keep warm hold time in seconds (0 disables)."""
        async with self._lock:
            await self._client.send_set_hold_time(seconds)

    async def async_stop_heating(self) -> None:
        """Stop heating."""
        async with self._lock:
            await self._client.send_stop()
