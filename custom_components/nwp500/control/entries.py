"""Reservation entries: the ones the feature owns, and weekly timing.

A device entry is a single moment: at its weekday and minute it sets a mode
and a setpoint once. It repeats every week on the weekdays its bitfield
names. The feature's entries each name one weekday, the one of the date
they are meant for (spec section 5.2).

Raw device entries are compared as multisets: two identical entries on the
heater are two entries, and only as many of them as the feature sent are
its own.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, tzinfo
from enum import StrEnum
from typing import Any

from nwp500.temperature import HalfCelsius

from .. import schedule_state
from ..vocabulary import RESERVATION_MODE_IDS
from .observed import DEVICE_BOOL_OFF, DEVICE_BOOL_ON


class EntryKind(StrEnum):
    """What an entry of the feature's is for (reference section 7.1)."""

    PLAN = "plan"
    NEAR_TERM = "near_term"


KIND_PLAN = EntryKind.PLAN
KIND_NEAR_TERM = EntryKind.NEAR_TERM

# Reservation bitfield: Sunday is bit 7, Saturday bit 1. Python's weekday()
# has Monday as 0 and Sunday as 6.
_WEEK_BITS = (64, 32, 16, 8, 4, 2, 128)


def week_bit(local: datetime) -> int:
    """The weekday bit for a local date."""
    return _WEEK_BITS[local.weekday()]


def near_term_minute(now: datetime, lead: timedelta) -> datetime:
    """The first minute that starts at least `lead` from now."""
    earliest = now + lead
    minute = earliest.replace(second=0, microsecond=0)
    return minute if minute >= earliest else minute + timedelta(minutes=1)


@dataclass(frozen=True)
class OwnedEntry:
    """A reservation entry the feature wrote, or would write."""

    kind: str
    serves: str | None
    fires_at: datetime
    mode: str
    setpoint_raw: int

    @property
    def slot(self) -> tuple[int, int, int]:
        """The device slot: (weekday bit, hour, minute), local time."""
        return (
            week_bit(self.fires_at),
            self.fires_at.hour,
            self.fires_at.minute,
        )

    def localised(self, tz: tzinfo) -> OwnedEntry:
        """The same entry with its time in the device's time zone."""
        return replace(self, fires_at=self.fires_at.astimezone(tz))

    def as_entry(self) -> dict[str, int]:
        """The device payload."""
        week, hour, minute = self.slot
        return {
            "enable": DEVICE_BOOL_ON,
            "week": week,
            "hour": hour,
            "min": minute,
            "mode": RESERVATION_MODE_IDS[self.mode],
            "param": self.setpoint_raw,
        }

    def as_document(self) -> dict[str, Any]:
        """For storage."""
        return {
            "kind": self.kind,
            "serves": self.serves,
            "fires_at": self.fires_at.isoformat(),
            "mode": self.mode,
            "setpoint_raw": self.setpoint_raw,
        }

    def as_attributes(self) -> dict[str, Any]:
        """An entry as the entities report it (section 4.2).

        The stored keys, the owner label (the kind), the setpoint in both
        units, and the device slot under the Reservation Schedule sensor's
        key names.
        """
        week, hour, minute = self.slot
        setpoint = HalfCelsius(self.setpoint_raw)
        return {
            **self.as_document(),
            "owner": self.kind,
            "setpoint_f": round(setpoint.to_fahrenheit(), 1),
            "setpoint_c": round(setpoint.to_celsius(), 1),
            "week": week,
            "hour": hour,
            "min": minute,
        }

    @classmethod
    def from_document(cls, document: Mapping[str, Any]) -> OwnedEntry:
        """The inverse of `as_document`."""
        return cls(
            kind=str(document["kind"]),
            serves=document.get("serves"),
            fires_at=datetime.fromisoformat(document["fires_at"]),
            mode=str(document["mode"]),
            setpoint_raw=int(document["setpoint_raw"]),
        )


def entry_slot(entry: Mapping[str, int]) -> tuple[int, int, int]:
    """The slot of a raw device entry. Its weekday bits may be several."""
    return (int(entry["week"]), int(entry["hour"]), int(entry["min"]))


def in_feature_form(entry: Mapping[str, int]) -> bool:
    """Whether a device entry has the form every entry of the feature's has.

    Switched on, naming one weekday, and setting a mode a reservation entry
    of the feature's can set. People's entries can have it too: only the
    one-time sweep after an upgrade relies on it (reference section 6.10).
    """
    return (
        int(entry.get("enable", 0)) == DEVICE_BOOL_ON
        and int(entry.get("week", 0)) in _WEEK_BITS
        and int(entry.get("mode", 0)) in RESERVATION_MODE_IDS.values()
    )


def multiset_minus(
    entries: Iterable[Mapping[str, int]], taken: Iterable[Mapping[str, int]]
) -> list[dict[str, int]]:
    """`entries` less one copy of each of `taken`, in order."""
    remaining = [dict(e) for e in taken]
    result: list[dict[str, int]] = []
    for entry in entries:
        raw = dict(entry)
        if raw in remaining:
            remaining.remove(raw)
            continue
        result.append(raw)
    return result


def multiset_union(
    a: Iterable[Mapping[str, int]], b: Iterable[Mapping[str, int]]
) -> list[dict[str, int]]:
    """Each entry as many times as the larger of its counts in `a` and `b`."""
    result = [dict(e) for e in a]
    return result + multiset_minus(b, result)


def slots_collide(a: tuple[int, int, int], b: tuple[int, int, int]) -> bool:
    """Whether two slots share a weekday and a minute."""
    return bool(a[0] & b[0]) and a[1:] == b[1:]


def schedule_hash(schedule: Mapping[str, Any]) -> str:
    """The same hash the Reservation Schedule sensor reports."""
    return schedule_state.schedule_hash(
        schedule_state.reservation_canonical(dict(schedule))
    )


def compose_program(
    others: Iterable[dict[str, int]],
    owned: Iterable[OwnedEntry],
    *,
    reservations_on: bool = True,
) -> dict[str, Any]:
    """The list the feature wants on the device while live.

    `others` are the entries the feature does not own, kept as read. The
    reservation switch is on, unless a person turned it off after the
    feature took the list over (section 5.10): then it stays off.
    """
    reservation: list[dict[str, int]] = [dict(entry) for entry in others]
    reservation.extend(e.as_entry() for e in owned)
    return {
        "reservation_use": DEVICE_BOOL_ON
        if reservations_on
        else DEVICE_BOOL_OFF,
        "reservation": reservation,
    }
