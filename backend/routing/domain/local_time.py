"""Interpret a wall-clock departure time in the origin's time zone.

A driver thinks in the local time where the truck starts, so the form sends a naive time and
the server attaches the origin's zone. Around daylight-saving changes a wall time can be
missing (clocks jump forward) or occur twice (clocks fall back):

- a missing time is rejected rather than silently shifted, so the plan never starts an hour
  away from what the driver typed;
- a repeated time means its first occurrence, the earlier of the two departures.

Elapsed driving time is added in UTC: aware arithmetic in a ``ZoneInfo`` zone is wall-clock
arithmetic, which would make a trip across a DST change an hour too short or too long.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo


class NonexistentLocalTimeError(ValueError):
    """The wall time falls in a daylight-saving gap in this zone."""


def localize(wall: datetime, zone: ZoneInfo) -> datetime:
    """Attach ``zone`` to a naive wall time (first occurrence if ambiguous)."""
    if wall.tzinfo is not None:
        raise ValueError("wall time must be naive")
    first = wall.replace(tzinfo=zone, fold=0)
    # A real wall time survives a round trip through UTC; a time in a DST gap does not.
    if first.astimezone(UTC).astimezone(zone).replace(tzinfo=None) != wall:
        raise NonexistentLocalTimeError(
            f"{wall:%Y-%m-%d %H:%M} does not exist in {zone.key}: clocks skip forward then."
        )
    return first


def add_elapsed(t: datetime, elapsed: timedelta) -> datetime:
    """``t`` plus real elapsed time, expressed in ``t``'s own zone."""
    if t.tzinfo is None:
        raise ValueError("datetime must be timezone-aware")
    return (t.astimezone(UTC) + elapsed).astimezone(t.tzinfo)
