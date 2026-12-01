"""Regression tests for coordinator decisions without a BLE connection."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.cosori_kettle_ble.coordinator import CosoriKettleCoordinator
from custom_components.cosori_kettle_ble.cosori_kettle.exceptions import ProtocolError


@pytest.fixture
def coordinator():
    """Isolate command logic from HA scheduling and storage initialization."""
    coord = object.__new__(CosoriKettleCoordinator)
    coord._lock = asyncio.Lock()
    coord._protocol_version = 1
    coord._preferences = {"last_mode": 5, "last_temp": 187, "always_hold_duration": 1800}
    coord._client = Mock(is_connected=True)
    coord._client.send_set_mode = AsyncMock()
    coord._client.send_set_sound = AsyncMock()
    coord._client.send_set_always_hold = AsyncMock()
    coord._read_setting_status = AsyncMock(return_value=SimpleNamespace(
        stage=0, always_hold_enabled=False, always_hold_duration=0, sound_enabled=False,
    ))
    return coord


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", [1, 2, 3])
async def test_generic_start_does_not_restart_active_cycle(coordinator, stage):
    coordinator._read_setting_status.return_value.stage = stage
    await coordinator.async_start_heating()
    coordinator._read_setting_status.assert_awaited_once()
    coordinator._client.send_set_mode.assert_not_awaited()


@pytest.mark.asyncio
async def test_generic_start_uses_remembered_setting_and_hold(coordinator):
    status = coordinator._read_setting_status.return_value
    status.always_hold_enabled = True
    status.always_hold_duration = 1800
    await coordinator.async_start_heating()
    coordinator._client.send_set_mode.assert_awaited_once_with(5, 187, 1800)


@pytest.mark.asyncio
async def test_generic_start_defaults_to_boil(coordinator):
    coordinator._preferences.clear()
    await coordinator.async_start_heating()
    coordinator._client.send_set_mode.assert_awaited_once_with(4, 212, 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("stage,duration", [(99, 1800), (0, 65535)])
async def test_generic_start_rejects_unknown_stage_or_invalid_hold(coordinator, stage, duration):
    status = coordinator._read_setting_status.return_value
    status.stage = stage
    status.always_hold_enabled = True
    status.always_hold_duration = duration
    with pytest.raises(UpdateFailed):
        await coordinator.async_start_heating()
    coordinator._client.send_set_mode.assert_not_awaited()


@pytest.mark.asyncio
async def test_generic_start_requires_fresh_status(coordinator):
    coordinator._read_setting_status.side_effect = UpdateFailed("no status")
    with pytest.raises(UpdateFailed):
        await coordinator.async_start_heating()
    coordinator._client.send_set_mode.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("version,flag", [(0, False), (1, None)])
async def test_new_setting_requires_reported_v1_capability(coordinator, version, flag):
    coordinator._protocol_version = version
    coordinator._read_setting_status.return_value.sound_enabled = flag
    with pytest.raises(UpdateFailed):
        await coordinator.async_set_sound(True)
    coordinator._client.send_set_sound.assert_not_awaited()


@pytest.mark.asyncio
async def test_duration_does_not_enable_disabled_hold(coordinator):
    with pytest.raises(UpdateFailed):
        await coordinator.async_set_always_hold_duration(1200)
    coordinator._client.send_set_always_hold.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("readbacks,send_count,fails", [
    ([True], 1, False),
    ([False, True], 2, False),
    ([False, False], 2, True),
    ([None], 1, True),
])
async def test_timeout_retry_requires_readback(coordinator, readbacks, send_count, fails):
    send = AsyncMock(side_effect=asyncio.TimeoutError)
    coordinator._read_setting_status.side_effect = [
        SimpleNamespace(sound_enabled=value) for value in readbacks
    ]
    async def execute():
        await coordinator._set_with_verified_retry(
            "Kettle Sounds", send, lambda status: status.sound_enabled,
        )
    if fails:
        with pytest.raises(UpdateFailed):
            await execute()
    else:
        await execute()
    assert send.await_count == send_count


@pytest.mark.asyncio
async def test_firmware_rejection_is_not_retried(coordinator):
    send = AsyncMock(side_effect=ProtocolError("rejected", status_code=1))
    with pytest.raises(ProtocolError):
        await coordinator._set_with_verified_retry("Kettle Sounds", send, lambda _: True)
    send.assert_awaited_once()
    coordinator._read_setting_status.assert_not_awaited()
