"""Constants shared by the TSmartLife integration."""

DOMAIN = "tsmartlife"
CONF_APPLIANCE = "appliance_id"
CONF_REPORT = "energy_report"
CONF_MODEL = "model"
PERIODS = ("today", "week", "month", "year")
REPORT_STATES = (
    "disabled",
    "available",
    "unrecognized",
    "empty",
    "rejected",
    "route_unavailable",
    "connection_error",
)
