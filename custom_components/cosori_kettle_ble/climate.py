"""Climate platform for Cosori Kettle BLE."""
from __future__ import annotations

import math
from typing import Any

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    MAX_TEMP_F,
    MIN_TEMP_F,
    MODE_BOIL,
    MODE_COFFEE,
    MODE_GREEN_TEA,
    MODE_MY_TEMP,
    MODE_OOLONG,
)
from .coordinator import MODE_TEMPS, CosoriKettleCoordinator

# Presets for different heating modes
PRESET_BOIL = "Boil"
PRESET_GREEN_TEA = "Green Tea"
PRESET_OOLONG = "Oolong"
PRESET_COFFEE = "Coffee"
PRESET_MY_TEMP = "MyBrew"

PRESET_TO_KETTLE_MODE = {
    PRESET_BOIL: MODE_BOIL,
    PRESET_GREEN_TEA: MODE_GREEN_TEA,
    PRESET_OOLONG: MODE_OOLONG,
    PRESET_COFFEE: MODE_COFFEE,
    PRESET_MY_TEMP: MODE_MY_TEMP,
}

KETTLE_MODE_TO_PRESET = {v: k for k, v in PRESET_TO_KETTLE_MODE.items()}



async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the climate platform."""
    coordinator: CosoriKettleCoordinator = entry.runtime_data
    async_add_entities([CosoriKettleClimate(coordinator)])


class CosoriKettleClimate(CoordinatorEntity[CosoriKettleCoordinator], ClimateEntity):
    """Climate entity for Cosori Kettle."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_temperature_unit = UnitOfTemperature.FAHRENHEIT
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT]
    _attr_preset_modes = [
        PRESET_BOIL,
        PRESET_GREEN_TEA,
        PRESET_OOLONG,
        PRESET_COFFEE,
        PRESET_MY_TEMP,
    ]
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.PRESET_MODE
        | ClimateEntityFeature.TURN_OFF
        | ClimateEntityFeature.TURN_ON
    )
    _attr_min_temp = MIN_TEMP_F
    _attr_max_temp = MAX_TEMP_F
    _attr_target_temperature_step = 1
    _attr_precision = 1.0
    _attr_suggested_display_precision = 0

    def __init__(
        self,
        coordinator: CosoriKettleCoordinator,
    ) -> None:
        """Initialize the climate entity."""
        super().__init__(coordinator)

        self._attr_unique_id = f"{coordinator.formatted_address}_climate"
        self._attr_device_info = coordinator.device_info

    @property
    def current_temperature(self) -> float | None:
        """Return the current temperature."""
        if self.coordinator.data:
            return self.coordinator.data.get("temperature")
        return None

    @property
    def target_temperature(self) -> float | None:
        """Return the active or remembered target temperature."""
        if (
            self.coordinator.data
            and self.coordinator.data.get("heating")
        ):
            return self.coordinator.data.get("setpoint")

        mode, temp = self.coordinator.last_heating_setting
        return MODE_TEMPS.get(mode, temp)

    @property
    def hvac_mode(self) -> HVACMode:
        """Return current HVAC mode."""
        if not self.coordinator.data:
            return HVACMode.OFF

        # If not heating, return OFF
        if not self.coordinator.data.get("heating"):
            return HVACMode.OFF

        # If heating, return HEAT
        return HVACMode.HEAT

    @property
    def preset_mode(self) -> str | None:
        """Return the active or remembered preset."""
        if (
            self.coordinator.data
            and self.coordinator.data.get("heating")
        ):
            mode = self.coordinator.data.get("mode")
        else:
            mode, _ = self.coordinator.last_heating_setting

        return KETTLE_MODE_TO_PRESET.get(mode, PRESET_MY_TEMP)

    @property
    def hvac_action(self) -> HVACAction:
        """Return current HVAC action."""
        if self.coordinator.data:
            if self.coordinator.data.get("heating"):
                return HVACAction.HEATING
            if self.coordinator.data.get("stage") == 0:
                return HVACAction.IDLE
        return HVACAction.OFF

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set target temperature.

        If the temperature is within 1 degree C (~2 deg F) of a preset mode,
        use that mode. Otherwise use MY_TEMP mode.
        """
        if (temperature := kwargs.get(ATTR_TEMPERATURE)) is None:
            return

        if (
            type(temperature) not in (int, float)
            or not math.isfinite(temperature)
            or not MIN_TEMP_F <= temperature <= MAX_TEMP_F
        ):
            raise HomeAssistantError("Kettle target temperature must be 104–212°F (40–100°C)")
        temp_f = int(temperature)

        # Find the closest mode temperature within 2 degrees F (approximately 1 degree C)
        mode = MODE_MY_TEMP
        for kettle_mode, preset_temp in MODE_TEMPS.items():
            if abs(temp_f - preset_temp) <= 2:
                mode = kettle_mode
                temp_f = preset_temp  # Use the exact preset temperature
                break

        await self.coordinator.async_set_mode(mode, temp_f)
        await self.coordinator.async_request_refresh()

    async def async_set_hvac_mode(
        self, hvac_mode: HVACMode
    ) -> None:
        """Set HVAC mode."""
        if hvac_mode == HVACMode.OFF:
            await self.coordinator.async_stop_heating()

        elif hvac_mode == HVACMode.HEAT:
            await self.coordinator.async_start_heating()

        await self.coordinator.async_request_refresh()

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Set preset mode."""
        if preset_mode not in PRESET_TO_KETTLE_MODE:
            return

        # Get the kettle mode
        kettle_mode = PRESET_TO_KETTLE_MODE[preset_mode]

        # Get the temperature for this mode
        if kettle_mode in MODE_TEMPS:
            temp_f = MODE_TEMPS[kettle_mode]
        else:
            # Never substitute boiling for an unknown MyBrew target.
            temp_f = (self.coordinator.data or {}).get("my_temp")
            if type(temp_f) is not int or not MIN_TEMP_F <= temp_f <= MAX_TEMP_F:
                raise HomeAssistantError(
                    "MyBrew temperature is unavailable. Set MyBrew Temperature first."
                )

        await self.coordinator.async_set_mode(kettle_mode, temp_f)
        await self.coordinator.async_request_refresh()

    async def async_turn_on(self) -> None:
        """Turn on."""
        await self.async_set_hvac_mode(HVACMode.HEAT)

    async def async_turn_off(self) -> None:
        """Turn off."""
        await self.async_set_hvac_mode(HVACMode.OFF)
