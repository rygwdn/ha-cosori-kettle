"""Regression coverage for preference persistence during entry reload."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.cosori_kettle_ble import async_unload_entry
from custom_components.cosori_kettle_ble.const import (
    DOMAIN,
    MODE_BOIL,
    MODE_MY_TEMP,
)
from custom_components.cosori_kettle_ble.coordinator import CosoriKettleCoordinator
from custom_components.cosori_kettle_ble.cosori_kettle.protocol import ExtendedStatus


@pytest.mark.asyncio
async def test_unload_flushes_preferences_before_reload(hass, hass_storage):
    """A new coordinator must load the latest preferences immediately."""
    device = MagicMock()
    device.address = "AA:BB:CC:DD:EE:FF"
    key = bytes.fromhex("00112233445566778899AABBCCDDEEFF")
    storage_key = f"{DOMAIN}.{device.address}.preferences"
    previous = {
        "last_mode": MODE_BOIL,
        "last_temp": 212,
        "always_hold_duration": 1800,
    }
    hass_storage[storage_key] = {"version": 1, "data": previous.copy()}

    async def start_without_ble(coordinator):
        with (
            patch.object(coordinator, "_connect", new_callable=AsyncMock),
            patch.object(
                coordinator, "async_config_entry_first_refresh", new_callable=AsyncMock
            ),
        ):
            await coordinator.async_start()

    coordinator = CosoriKettleCoordinator(hass, device, key)
    await start_without_ble(coordinator)
    assert coordinator.last_heating_setting == (MODE_BOIL, 212)

    # A real Store schedules its one-second delayed write when status changes.
    coordinator._update_data_from_status(
        ExtendedStatus(
            stage=1,
            mode=MODE_MY_TEMP,
            setpoint=187,
            temp=100,
            my_temp=187,
            configured_hold_time=1200,
            remaining_hold_time=0,
            on_base=True,
            baby_formula_enabled=False,
            valid=True,
            always_hold_enabled=True,
            always_hold_duration=1200,
        )
    )
    expected = {
        "last_mode": MODE_MY_TEMP,
        "last_temp": 187,
        "always_hold_duration": 1200,
    }
    assert coordinator.last_heating_setting == (MODE_MY_TEMP, 187)
    assert coordinator._preferences == expected
    assert hass_storage[storage_key]["data"] == previous

    # Unload immediately; do not advance time or manually flush the Store.
    entry = MagicMock()
    entry.runtime_data = coordinator
    with (
        patch.object(
            hass.config_entries, "async_unload_platforms",
            new_callable=AsyncMock, return_value=True,
        ),
        patch.object(coordinator, "_disconnect", new_callable=AsyncMock) as disconnect,
    ):
        assert await async_unload_entry(hass, entry) is True
        disconnect.assert_awaited_once()

    assert hass_storage[storage_key]["data"] == expected

    reloaded = CosoriKettleCoordinator(hass, device, key)
    await start_without_ble(reloaded)
    assert reloaded.last_heating_setting == (MODE_MY_TEMP, 187)
    assert reloaded._preferences["always_hold_duration"] == 1200
    await reloaded.async_stop()
