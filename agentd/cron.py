"""Zero-dependency 5-field cron expression parser and matcher."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


ALIASES = {
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}


def _parse_field(expr: str, min_val: int, max_val: int, is_dow: bool = False) -> set[int]:
    values: set[int] = set()
    for part in expr.split(","):
        part = part.strip()
        if not part:
            raise ValueError(f"Empty cron segment in '{expr}'")

        step = 1
        if "/" in part:
            base, step_str = part.split("/", 1)
            step = int(step_str)
            if step <= 0:
                raise ValueError(f"Cron step must be positive: '{part}'")
        else:
            base = part

        if base == "*":
            start, end = min_val, (6 if is_dow else max_val)
        elif "-" in base:
            s_str, e_str = base.split("-", 1)
            start, end = int(s_str), int(e_str)
        else:
            val = int(base)
            if is_dow and val == 7:
                val = 0
            start, end = val, val

        if start < min_val or end > max_val or start > end:
            raise ValueError(
                f"Cron value out of range [{min_val}, {max_val}]: '{part}'"
            )

        for v in range(start, end + 1, step):
            values.add(0 if (is_dow and v == 7) else v)

    return values


@dataclass(frozen=True)
class CronSchedule:
    """Parsed 5-field cron schedule (minute, hour, day-of-month, month, day-of-week)."""

    raw: str
    minutes: frozenset[int]
    hours: frozenset[int]
    days: frozenset[int]
    months: frozenset[int]
    weekdays: frozenset[int]  # 0 = Sunday .. 6 = Saturday

    @classmethod
    def parse(cls, expression: str) -> "CronSchedule":
        normalized = expression.strip()
        normalized = ALIASES.get(normalized.lower(), normalized)
        parts = normalized.split()
        if len(parts) != 5:
            raise ValueError(
                f"Cron expression must have 5 fields (min hour dom mon dow), got: '{expression}'"
            )
        minutes = _parse_field(parts[0], 0, 59)
        hours = _parse_field(parts[1], 0, 23)
        days = _parse_field(parts[2], 1, 31)
        months = _parse_field(parts[3], 1, 12)
        weekdays = _parse_field(parts[4], 0, 7, is_dow=True)
        return cls(
            raw=expression.strip(),
            minutes=frozenset(minutes),
            hours=frozenset(hours),
            days=frozenset(days),
            months=frozenset(months),
            weekdays=frozenset(weekdays),
        )

    def matches(self, dt: datetime) -> bool:
        """Return True if dt (to the minute) matches this cron schedule."""
        # Python weekday(): Monday=0..Sunday=6 -> cron: Sunday=0, Monday=1..Saturday=6
        cron_dow = (dt.weekday() + 1) % 7
        return (
            dt.minute in self.minutes
            and dt.hour in self.hours
            and dt.day in self.days
            and dt.month in self.months
            and cron_dow in self.weekdays
        )
