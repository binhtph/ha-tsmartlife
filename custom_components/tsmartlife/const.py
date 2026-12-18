"""Constants shared by the TSmartLife integration."""

DOMAIN = "tsmartlife"
CONF_APPLIANCE = "appliance_id"
CONF_REPORT = "energy_report"
CONF_MODEL = "model"
CONF_WEEK_DIVISOR = "weekly_divisor"
CONF_DOOR_UNIT = "door_time_unit"
CONF_EXTENDED = "extended_reports"
DEFAULT_WEEK_DIVISOR = 1
EXTRA_REPORTS = {2: "month", 3: "year"}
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
