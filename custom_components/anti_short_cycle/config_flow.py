"""Config + options flow."""
from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, OptionsFlow
from homeassistant.helpers import selector

from .const import CONF_ALTHERMA, CONF_OFFSET, CONF_RATELIMIT, DOMAIN, ENTITY_DEFAULTS, OPTION_DEFAULTS

BOOLS = ("auto_lock_learning", "dry_run", "coexist_with_setback", "require_turndown_cause", "require_ratelimit_signal",
         "monitor_room_gap", "monitor_outdoor_temp", "use_onecta_source")
INTS = ("short_run_threshold", "ratelimit_floor")
STRS = ("notify_service",)
MULTILINE = ("design_json",)


def _num(v):
    return selector.NumberSelector(selector.NumberSelectorConfig(min=-20, max=1000, step="any", mode="box"))


def _options_schema(cur: dict) -> vol.Schema:
    merged = {**OPTION_DEFAULTS, **cur}
    fields = {}
    for k, default in OPTION_DEFAULTS.items():
        d = merged[k]
        if k in MULTILINE:
            fields[vol.Optional(k, description={"suggested_value": d})] = selector.TextSelector(
                selector.TextSelectorConfig(multiline=True))
        elif k in STRS:
            fields[vol.Optional(k, description={"suggested_value": d})] = selector.TextSelector()
        else:
            fields[vol.Required(k, default=d)] = bool if k in BOOLS else _num(default)
    return vol.Schema(fields)


def _clean(user_input: dict) -> dict:
    return {k: (int(v) if k in INTS else v) for k, v in user_input.items()}


class GuardianConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        if user_input is not None:
            return self.async_create_entry(title="Anti Short-Cycle Guardian", data=user_input,
                                           options={"dry_run": True})
        ent = lambda dom: selector.EntitySelector(selector.EntitySelectorConfig(domain=dom))  # noqa: E731
        schema = vol.Schema({
            vol.Required(CONF_ALTHERMA, default=ENTITY_DEFAULTS[CONF_ALTHERMA]): ent("sensor"),
            vol.Required(CONF_OFFSET, default=ENTITY_DEFAULTS[CONF_OFFSET]): ent("climate"),
            vol.Required(CONF_RATELIMIT, default=ENTITY_DEFAULTS[CONF_RATELIMIT]): ent("sensor"),
        })
        return self.async_show_form(step_id="user", data_schema=schema)

    @staticmethod
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return GuardianOptionsFlow()


class GuardianOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input=None):
        if user_input is not None:
            txt = (user_input.get("design_json") or "").strip()
            if txt:
                from . import design_curve
                try:
                    design_curve.parse_json(txt)
                except design_curve.DesignDataError as ex:
                    return self.async_show_form(step_id="init", data_schema=_options_schema(user_input),
                                                errors={"base": "bad_design"}, description_placeholders={"error": str(ex)})
            user_input["design_json"] = txt
            return self.async_create_entry(data=_clean(user_input))
        return self.async_show_form(step_id="init", data_schema=_options_schema(dict(self.config_entry.options)),
                                    description_placeholders={"error": ""})
