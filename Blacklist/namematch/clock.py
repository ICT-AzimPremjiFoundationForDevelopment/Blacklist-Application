"""The one time zone times are recorded and shown in.

India Standard Time unless NAMEMATCH_TIMEZONE names another IANA zone. Set
here rather than taken from the machine, because the machine differs: a
laptop is on IST, a Cloud Run container on UTC, and a time written in one and
read as the other is 5 h 30 min out.

Every time the engine writes is ISO text carrying its offset
("2026-11-27T14:05:09+05:30"), so it reads the same anywhere. Text from before
this module -- no offset -- was written on an IST machine, and is read as IST.
"""

from __future__ import annotations

import datetime as _dt
import os
from zoneinfo import ZoneInfo

ZONE_NAME = os.environ.get("NAMEMATCH_TIMEZONE", "").strip() or "Asia/Kolkata"
ZONE = ZoneInfo(ZONE_NAME)


def now() -> _dt.datetime:
    return _dt.datetime.now(ZONE)


def now_text() -> str:
    """Now, as ISO text with its offset, to the second."""
    return now().isoformat(timespec="seconds")


def local(value: _dt.datetime) -> _dt.datetime:
    """`value` in the display zone. A value with no offset is taken as
    already in it (older engine text was written on an IST machine)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=ZONE)
    return value.astimezone(ZONE)
