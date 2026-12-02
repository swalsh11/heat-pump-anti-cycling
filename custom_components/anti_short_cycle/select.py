"""Learning-mode switch: learn (adapt) or locked (frozen, watched for divergence)."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .learn import MODE_LEARN, MODE_LOCKED


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([LearningMode(hass.data[DOMAIN][entry.entry_id], entry)])


class LearningMode(SelectEntity):
    _attr_should_poll = False
    _attr_has_entity_name = False
    _attr_options = [MODE_LEARN, MODE_LOCKED]
    _attr_name = "Anti Short-Cycle learning mode"

    def __init__(self, guardian, entry):
        self._g = guardian
        self._attr_unique_id = f"{entry.entry_id}_learning_mode"
        self.entity_id = "select.anti_short_cycle_learning_mode"

    @property
    def current_option(self):
        return self._g.learner.mode

    async def async_select_option(self, option: str) -> None:
        self._g.set_learning_mode(option)
        self.async_write_ha_state()
