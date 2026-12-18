"""Constants shared by the TSmartLife integration."""

DOMAIN = "tsmartlife"
CONF_APPLIANCE = "appliance_id"
CONF_REPORT = "energy_report"
CONF_MODEL = "model"
CONF_WEEK_DIVISOR = "weekly_divisor"
PERIODS = ("today", "week", "month", "year")
REPORT_STATES = (
    "disabled",
    "available",
    "needs_confirmation",
    "unrecognized",
    "empty",
    "rejected",
    "route_unavailable",
    "connection_error",
)
