"""Constants shared by the TSmartLife integration."""

DOMAIN = "tsmartlife"
CONF_APPLIANCE = "appliance_id"
CONF_REPORT = "energy_report"
CONF_MODEL = "model"
CONF_WEEK_DIVISOR = "weekly_divisor"
CONF_DOOR_UNIT = "door_time_unit"
CONF_EXTENDED = "extended_reports"
CONF_LAN = "lan_fallback"
CONF_STATUS_POLL = "status_poll_seconds"
STATUS_POLL_CHOICES = ("15", "30", "60", "120", "300")
DEFAULT_STATUS_POLL = "300"
DEFAULT_WEEK_DIVISOR = 1
EXTRA_REPORTS = {2: "month", 3: "year"}
PERIODS = ("today", "week", "month", "year")
DOOR_PERIODS = ("today", "yesterday", "week", "last_week", "month", "last_month")
REPORT_MORE = (
    "energy_yesterday",
    "energy_last_month",
    "door_open_count_yesterday",
    "door_open_count_last_week",
    "door_open_count_month",
    "door_open_count_last_month",
    "door_open_duration_yesterday",
    "door_open_duration_last_week",
    *(f"raw_door_time_{period}" for period in DOOR_PERIODS),
)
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
