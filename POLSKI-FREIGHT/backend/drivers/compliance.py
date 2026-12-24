"""Monitoring of driving and rest times under Regulation (EC) 561/2006.

A planning and monitoring aid working from recorded duty periods. It reports what the
records show and cannot alter them; the tachograph remains the legal record. Rules
that need context the records do not hold (ferry rests, multi-manning, Article 12) are
not evaluated.
"""

import datetime as dt
from collections.abc import Sequence
from typing import Protocol
from zoneinfo import ZoneInfo

from pydantic import BaseModel

H = dt.timedelta(hours=1)
MAX_CONTINUOUS, BREAK = 4.5 * H, 0.75 * H
DAILY, DAILY_EXTENDED = 9 * H, 10 * H
WEEKLY, FORTNIGHTLY = 56 * H, 90 * H
REST_REDUCED, REST_FULL = 9 * H, 11 * H
WEEKLY_REST_REDUCED, WEEKLY_REST_FULL = 24 * H, 45 * H


class Period(Protocol):
    kind: str
    starts_at: dt.datetime
    ends_at: dt.datetime


class Finding(BaseModel):
    code: str
    severity: str  # "warning" or "infringement"
    at: dt.datetime
    hours: float


class Compliance(BaseModel):
    driving_today_h: float
    driving_week_h: float
    driving_fortnight_h: float
    continuous_driving_h: float
    remaining_today_h: float
    remaining_week_h: float
    findings: list[Finding]
    basis: str = "Regulation (EC) 561/2006 — planning aid, not a legal record"


def _hours(d: dt.timedelta) -> float:
    return round(d / H, 2)


def _overlap(p: Period, start: dt.datetime, end: dt.datetime) -> dt.timedelta:
    return max(min(p.ends_at, end) - max(p.starts_at, start), dt.timedelta(0))


def assess(records: Sequence[Period], at: dt.datetime, zone: str = "Europe/Warsaw") -> Compliance:
    periods = sorted((r for r in records if r.starts_at < at), key=lambda r: r.starts_at)
    findings: list[Finding] = []
    zero = dt.timedelta(0)
    continuous = daily = zero
    first_break_done = extended_flagged = False
    extensions: dict[tuple[int, int], int] = {}
    previous_end: dt.datetime | None = None
    last_weekly_rest_end: dt.datetime | None = periods[0].starts_at if periods else None
    weekly_rest_flagged = False

    def rested(duration: dt.timedelta, until: dt.datetime) -> None:
        nonlocal continuous, daily, first_break_done, extended_flagged, last_weekly_rest_end, weekly_rest_flagged
        # A 45-minute break may be split into at least 15 followed by at least 30 minutes.
        if duration >= BREAK or (first_break_done and duration >= 0.5 * H):
            continuous, first_break_done = zero, False
        elif duration >= 0.25 * H:
            first_break_done = True
        if duration >= REST_REDUCED:
            daily, extended_flagged = zero, False
        if duration >= WEEKLY_REST_REDUCED:
            last_weekly_rest_end, weekly_rest_flagged = until, False

    for p in periods:
        end = min(p.ends_at, at)
        if previous_end and p.starts_at > previous_end:
            # Time without a record counts as rest, as it does when no card activity exists.
            rested(p.starts_at - previous_end, p.starts_at)
        if p.kind == "rest" or p.kind == "availability":
            rested(end - p.starts_at, end)
        else:
            if last_weekly_rest_end and end - last_weekly_rest_end > 6 * 24 * H and not weekly_rest_flagged:
                weekly_rest_flagged = True
                findings.append(
                    Finding(
                        code="weekly_rest_overdue",
                        severity="infringement",
                        at=end,
                        hours=_hours(end - last_weekly_rest_end),
                    )
                )
            if p.kind == "driving":
                before_continuous, before_daily = continuous, daily
                continuous += end - p.starts_at
                daily += end - p.starts_at
                if before_continuous <= MAX_CONTINUOUS < continuous:
                    findings.append(
                        Finding(code="break_missed", severity="infringement", at=end, hours=_hours(continuous))
                    )
                if daily > DAILY and not extended_flagged:
                    extended_flagged = True
                    week = p.starts_at.astimezone(ZoneInfo(zone)).isocalendar()[:2]
                    extensions[week] = extensions.get(week, 0) + 1
                    severity = "infringement" if extensions[week] > 2 else "warning"
                    findings.append(
                        Finding(code="daily_driving_extended", severity=severity, at=end, hours=_hours(daily))
                    )
                if before_daily <= DAILY_EXTENDED < daily:
                    findings.append(
                        Finding(code="daily_driving_exceeded", severity="infringement", at=end, hours=_hours(daily))
                    )
        previous_end = max(previous_end or end, end)
    if previous_end and at > previous_end:
        rested(at - previous_end, at)

    # The regulation's week runs Monday 00:00 to Sunday 24:00 local time.
    local = at.astimezone(ZoneInfo(zone))
    week_start = (local - dt.timedelta(days=local.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    driving = [p for p in periods if p.kind == "driving"]
    week = sum((_overlap(p, week_start, at) for p in driving), zero)
    fortnight = sum((_overlap(p, week_start - dt.timedelta(days=7), at) for p in driving), zero)
    if week > WEEKLY:
        findings.append(Finding(code="weekly_driving_exceeded", severity="infringement", at=at, hours=_hours(week)))
    if fortnight > FORTNIGHTLY:
        findings.append(
            Finding(code="fortnightly_driving_exceeded", severity="infringement", at=at, hours=_hours(fortnight))
        )
    left_week = max(min(WEEKLY - week, FORTNIGHTLY - fortnight), zero)
    return Compliance(
        driving_today_h=_hours(daily),
        driving_week_h=_hours(week),
        driving_fortnight_h=_hours(fortnight),
        continuous_driving_h=_hours(continuous),
        remaining_today_h=_hours(min(max(DAILY - daily, zero), left_week)),
        remaining_week_h=_hours(left_week),
        findings=findings,
    )
