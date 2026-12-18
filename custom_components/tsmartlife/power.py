"""Average watts derived exclusively from the refrigerator's cloud kWh report."""

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

from .records import number


@dataclass(frozen=True)
class AveragePower:
    watts: float
    basis: str
    hours: float
    energy_kwh: float
    sampled_at: datetime


def average_power(values: dict, sampled_at: datetime) -> AveragePower | None:
    """Keep a long window to smooth the 0.1 kWh resolution of daily records."""
    today = number(values.get("energy_today"))
    yesterday = number(values.get("energy_yesterday"))
    last_week = number(values.get("energy_last_week"))
    midnight = sampled_at.replace(hour=0, minute=0, second=0, microsecond=0, fold=0)
    start = midnight - timedelta(days=1)
    if yesterday is not None:
        if today is not None:
            kwh = yesterday + today
            hours = (sampled_at.timestamp() - start.timestamp()) / 3600
            basis = "yesterday_and_today"
        else:
            kwh = yesterday
            hours = (midnight.timestamp() - start.timestamp()) / 3600
            basis = "yesterday"
    elif last_week is not None:
        # At the start of a week/month both reports may omit yesterday.
        kwh, hours, basis = last_week, 168.0, "last_week"
    else:
        return None
    if hours <= 0 or not math.isfinite(watts := kwh * 1000 / hours):
        return None
    return AveragePower(round(watts, 3), basis, round(hours, 4), round(kwh, 6), sampled_at)
