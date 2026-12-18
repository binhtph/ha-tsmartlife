"""Share only non-identifying information useful for report compatibility."""

from .const import CONF_MODEL, EXTRA_REPORTS
from .entity import live_reading
from .report import REPORT_PATH
from .status import ACTUAL, CORE, DOORS, EXTRA, FEATURES, MODES, SETTINGS


async def async_get_config_entry_diagnostics(hass, entry):
    coordinator = entry.runtime_data
    snapshot = coordinator.data
    return {
        "model": entry.data[CONF_MODEL],
        "cloud_refresh_ok": coordinator.last_update_success,
        "online": snapshot.online,
        "temperature_query": snapshot.query_status,
        "temperature_code": snapshot.query_code,
        "cloud_temperature_fields": sorted(snapshot.temperatures),
        "cloud_status_queries": snapshot.live.queries,
        "missing_core_fields": sorted(CORE - snapshot.live.values.keys()),
        "status_poll_seconds": coordinator.update_interval.total_seconds(),
        "requested_status_poll_seconds": int(coordinator.status_poll),
        "lan_fallback": coordinator.lan_fallback,
        "field_sources": {
            key: live_reading(coordinator, key)[2] or "unavailable"
            for key in sorted(
                set(ACTUAL + SETTINGS + DOORS + MODES + FEATURES + EXTRA)
                | snapshot.live.values.keys()
            )
        },
        "report_path": REPORT_PATH,
        "report_status": snapshot.report.status,
        "report_code": snapshot.report.code,
        "report_type_trial": coordinator.client.report_type_trial,
        "weekly_divisor": coordinator.client.week_divisor or None,
        "weekly_fields": sorted(snapshot.report.week_raw),
        "records": snapshot.report.records,
        "door_time_unit": coordinator.client.door_unit,
        "extended_reports": coordinator.client.extended,
        "period_reports": {
            name: {
                "type": number,
                "status": detail.status,
                "code": detail.code,
                "hints": list(detail.hints),
                "response_shape": detail.shape,
                "records": detail.records,
                "received_fields": sorted(detail.values),
            }
            for number, name in EXTRA_REPORTS.items()
            if (detail := snapshot.report.extras.get(name)) is not None
        },
        "report_error_hints": list(snapshot.report.hints),
        "plugin_analysis": coordinator.plugin_analysis,
        "response_shape": snapshot.report.shape,
        "received_fields": sorted(snapshot.report.values),
    }
