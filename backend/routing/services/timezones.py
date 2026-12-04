"""Time zone at a point, from tzfpy's bundled boundary data (offline, no API calls).

tzfpy is a ~5 MB wheel with no dependencies; it loads its data on the first lookup (~0.5 s).
"""

from __future__ import annotations

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from tzfpy import get_tz


def timezone_at(lat: float, lon: float) -> ZoneInfo | None:
    """The IANA zone at a point, or None if there is no zone or the system lacks its data."""
    name = get_tz(lon, lat)  # tzfpy takes longitude first
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        return None
