"""Number platform for Cosori Kettle BLE."""
from __future__ import annotations

import logging

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfTime, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import MIN_TEMP_F, MAX_TEMP_F
from .coordinator import CosoriKettleCoordinator

_LOGGER = logging.getLogger(__name__)

ALWAYS_HOLD_DURATION = NumberEntityDescription(
    key="always_hold_duration",
    name="Always Hold Duration",
    device_class=NumberDeviceClass.DURATION,
    native_unit_of_measurement=UnitOfTime.MINUTES,
    native_min_value=5,
    native_max_value=60,
    native_step=1,
    mode=NumberMode.BOX,
)

KEEP_WARM_DURATION = NumberEntityDescription(
    key="keep_warm_duration",
    name="Session Keep Warm Duration",
    device_class=NumberDeviceClass.DURATION,
    native_unit_of_measurement=UnitOfTime.MINUTES,
    native_min_value=0,
    native_max_value=240,
    native_step=1,
    mode=NumberMode.BOX,
)

MY_BREW_TEMPERATURE = NumberEntityDescription(
    key="my_brew_temperature",
    name="MyBrew Temperature",
    device_class=NumberDeviceClass.TEMPERATURE,
    native_unit_of_measurement=UnitOfTemperature.FAHRENHEIT,
    native_min_value=MIN_TEMP_F,
    native_max_value=MAX_TEMP_F,
    native_step=1,
    mode=NumberMode.BOX,
    icon="mdi:thermometer",
)

async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the number platform."""
    coordinator: CosoriKettleCoordinator = entry.runtime_data
    async_add_entities([
        CosoriKettleKeepWarmDuration(coordinator),
        CosoriKettleMyBrewTemperature(coordinator),
        CosoriKettleAlwaysHoldDuration(coordinator),
    ])


class CosoriKettleKeepWarmDuration(CoordinatorEntity[CosoriKettleCoordinator], NumberEntity):
    """Number entity for keep warm duration."""

    entity_description = KEEP_WARM_DURATION
    _attr_has_entity_name = True

    def __init__(self, coordinator: CosoriKettleCoordinator) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.formatted_address}_keep_warm_duration"
        self._attr_device_info = coordinator.device_info

    @property
    def native_value(self) -> float | None:
        """Return the current keep warm duration in minutes."""
        if not self.coordinator.data:
            return None
        seconds = self.coordinator.data.get("configured_hold_time", 0)
        return round(seconds / 60)

    async def async_set_native_value(self, value: float) -> None:
        """Set the keep warm duration."""
        seconds = int(value * 60)
        await self.coordinator.async_set_hold_time(seconds)
        await self.coordinator.async_request_refresh()

class CosoriKettleMyBrewTemperature(
    CoordinatorEntity[CosoriKettleCoordinator], NumberEntity
):
    """Number entity for the stored MyBrew temperature."""

    entity_description = MY_BREW_TEMPERATURE
    _attr_has_entity_name = True

    def __init__(self, coordinator: CosoriKettleCoordinator) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self._attr_unique_id = (
            f"{coordinator.formatted_address}_my_brew_temperature"
        )
        self._attr_device_info = coordinator.device_info

    @property
    def native_value(self) -> float | None:
        """Return the stored MyBrew temperature."""
        if not self.coordinator.data:
            return None

        temp = self.coordinator.data.get("my_temp")
        if temp is None or not MIN_TEMP_F <= temp <= MAX_TEMP_F:
            return None

        return temp

    async def async_set_native_value(self, value: float) -> None:
        """Set the stored MyBrew temperature."""
        await self.coordinator.async_set_my_temp(round(value))
        await self.coordinator.async_request_refresh()

class CosoriKettleAlwaysHoldDuration(
    CoordinatorEntity[CosoriKettleCoordinator], NumberEntity
):
    """Number entity for persistent Always Hold duration."""

    entity_description = ALWAYS_HOLD_DURATION
    _attr_has_entity_name = True

    def __init__(self, coordinator: CosoriKettleCoordinator) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self._attr_unique_id = (
            f"{coordinator.formatted_address}_always_hold_duration"
        )
        self._attr_device_info = coordinator.device_info

    @property
    def available(self) -> bool:
        """Only allow changes when Always Hold is enabled."""
        return (
            super().available
            and self.coordinator.supports_setting("always_hold_enabled")
            and (self.coordinator.data or {}).get(
                "always_hold_enabled"
            ) is True
        )

    @property
    def native_value(self) -> float | None:
        """Return persistent hold duration in minutes."""
        seconds = (self.coordinator.data or {}).get(
            "always_hold_duration"
        )
        return seconds / 60 if seconds else None

    async def async_set_native_value(self, value: float) -> None:
        """Set persistent hold duration."""
        await self.coordinator.async_set_always_hold_duration(
            round(value * 60)
        )
        await self.coordinator.async_request_refresh()