"""Constants for Anti Short-Cycle Guardian."""
DOMAIN = "anti_short_cycle"

CONF_ALTHERMA = "althermasensors_entity"
CONF_OFFSET = "offset_entity"
CONF_RATELIMIT = "ratelimit_entity"

# Option name -> default. Everything here is editable in the integration's options.
OPTION_DEFAULTS = {
    "dry_run": True,
    "coexist_with_setback": True,
    "require_turndown_cause": True,
    "require_ratelimit_signal": True,
    "short_run_minutes": 5.0,
    "rolling_window_hours": 3.0,
    "short_run_threshold": 4,
    "step_c": 1.0,
    "max_offset_c": 5.0,
    "min_offset_c": 0.0,
    "adjustment_cooldown_hours": 24.0,
    "recovery_quiet_hours": 24.0,
    "post_dhw_blackout_minutes": 20.0,
    "ratelimit_floor": 20,
    "monitor_room_gap": True,
    "monitor_outdoor_temp": True,
    "use_onecta_source": False,
    "room_gap_risk_c": 1.5,
    "outdoor_risk_low_c": 8.0,
    "outdoor_risk_high_c": 16.0,
}
ENTITY_DEFAULTS = {
    CONF_ALTHERMA: "sensor.althermasensors",
    CONF_OFFSET: "climate.altherma_leaving_water_offset",
    CONF_RATELIMIT: "sensor.altherma_gateway_ratelimit_remaining_day",
}
