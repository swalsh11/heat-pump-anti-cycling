"""Status sensor for the Anti Short-Cycle Guardian."""
from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([GuardianSensor(hass.data[DOMAIN][entry.entry_id], entry)])


class GuardianSensor(SensorEntity):
    _attr_should_poll = False
    _attr_has_entity_name = False
    _attr_name = "Anti Short-Cycle Guardian"

    def __init__(self, guardian, entry):
        self._g = guardian
        self._attr_unique_id = f"{entry.entry_id}_status"
        self.entity_id = "sensor.anti_short_cycle_guardian"

    async def async_added_to_hass(self) -> None:
        self._g.set_update_callback(self.async_write_ha_state)

    @property
    def native_value(self):
        return self._g.state

    @property
    def extra_state_attributes(self):
        return self._g.attributes
