"""Anti Short-Cycle Guardian: detect heat pump short-cycling and (optionally) nudge the leaving-water offset.

Starts in dry-run: it only reports what it would do until you turn dry run off in the options."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .guardian import Guardian

PLATFORMS = ["sensor", "select"]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    g = Guardian(hass, dict(entry.data), dict(entry.options))
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = g
    await g.async_load()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    g.start()
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


async def _reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    g = hass.data[DOMAIN].get(entry.entry_id)
    if g:
        g.stop()
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return ok
