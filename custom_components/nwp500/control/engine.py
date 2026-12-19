"""The planner: from a plan to the reservation entries that carry it out.

Spec section 5 of issue #158. The planner is pure: it takes the time and an
`Observed` snapshot, and returns the list write the device should receive.
Nothing here touches Home Assistant or the device. In shadow mode the device
controller commits each write without sending it, so the planner's view of
"what is on the device" is a simulation. In live mode it commits only what
the device confirmed, and a write the device did not take is handed back
through `reject`.
"""

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta, tzinfo
from enum import StrEnum
from typing import Any

from .capabilities import (
    HORIZON,
    NEAR_TERM_LEAD,
    Capabilities,
)
from .entries import (
    KIND_NEAR_TERM,
    KIND_PLAN,
    OwnedEntry,
    compose_program,
    entry_slot,
    in_feature_form,
    multiset_minus,
    multiset_union,
    near_term_minute,
    schedule_hash,
    slots_collide,
)
from .evaluate import (
    REASON_BEYOND_HORIZON,
    REASON_ENTRY_BUDGET,
    REASON_NOT_APPLIED,
    REASON_WRITE_NOT_CONFIRMED,
    STATE_PARTLY_PROGRAMMED,
    STATE_PENDING,
    STATE_PROGRAMMED,
    STATE_SHADOW,
    STATUS_ENDED,
    STATUS_FAILED,
    STATUS_IN_FORCE,
    STATUS_MERGED,
    STATUS_PENDING,
    STATUS_PROGRAMMED,
    STATUS_REMOVED,
    STATUS_SCHEDULED,
    STATUS_SHADOW,
    WARNING_MOVED,
    Ack,
    ItemAck,
)
from .intent import Plan, Segment
from .observed import Observed

_LOGGER = logging.getLogger(__name__)

# An entry's minute is over this long after it starts.
FIRED_GRACE = timedelta(minutes=1)
# How long a write sent but never confirmed may still land, once a later
# write was confirmed: its entries stay the feature's that long (#312).
LATE_LANDING = timedelta(days=1)
# Read-back of an entry is skipped once it is this far past its window: the
# device's state then says nothing about that entry (a restart, an outage).
READBACK_STALE = timedelta(minutes=15)

# The mode a power-off entry sets, as the heater reports it.
MODE_POWER_OFF = "power_off"
# How many unconfirmed writes are kept for reconciling.
UNCONFIRMED_KEPT = 5


class WriteReason(StrEnum):
    """Why a list write was made: the last write's `reason` (section 8.4)."""

    PLAN = "plan"
    CLEANUP = "cleanup"
    NEAR_TERM = "near_term"
    # The first live write: the reservation switch on (5.1).
    TAKEOVER = "takeover"


WRITE_PLAN = WriteReason.PLAN
WRITE_CLEANUP = WriteReason.CLEANUP
WRITE_NEAR_TERM = WriteReason.NEAR_TERM
WRITE_TAKEOVER = WriteReason.TAKEOVER

# People's changes, as the override entity reports them (section 5.10).
REPORT_REMOVED = "removed"
# Reported by an earlier version only; dropped when its state loads.
REPORT_FOREIGN = "foreign_entry"
# The reservation switch is the heater's to report, as its setpoint and
# mode are: nothing tells who turned it off.
_EARLIER_REPORTS = frozenset(
    {REPORT_FOREIGN, "setpoint", "mode", "reservations_switched_off"}
)

# The reason a write reports, by the most telling kind of entry it adds.
_WRITE_REASONS = (
    (KIND_NEAR_TERM, WRITE_NEAR_TERM),
    (KIND_PLAN, WRITE_PLAN),
)


def _later(when: datetime, delta: timedelta) -> datetime:
    """`when` plus `delta` in elapsed time, in UTC.

    Adding to a local time adds on the wall clock and drops the second
    hour of a fall-back (`fold`): 01:00 PST plus 90 s would be 01:01:30
    PDT, an hour early.
    """
    return when.astimezone(UTC) + delta


def _instant(when: datetime) -> datetime:
    """`when` in UTC, to order times of one zone across a fall-back.

    Two times sharing a `ZoneInfo` compare on the wall clock: 01:59 PDT
    sorts after 01:00 PST, which comes a minute later.
    """
    return when.astimezone(UTC)


def _next_minute(when: datetime) -> datetime:
    """A minute later, in elapsed time: right across a change of offset."""
    return (when.astimezone(UTC) + timedelta(minutes=1)).astimezone(when.tzinfo)


@dataclass(frozen=True)
class State:
    """A mode and a setpoint, in half-degrees Celsius."""

    mode: str
    setpoint_raw: int

    def reported_by(self, observed: Observed) -> bool:
        """Whether the heater reports this state.

        A powered-off heater keeps its own setpoint (spec section 8.3), so
        a power-off is told by the mode alone.
        """
        return observed.mode == self.mode and (
            self.mode == MODE_POWER_OFF
            or observed.setpoint_raw == self.setpoint_raw
        )


@dataclass(frozen=True)
class Report:
    """A person's change the feature is reporting."""

    field: str
    value: Any
    detected_at: datetime
    segment: str | None

    def as_document(self) -> dict[str, Any]:
        """For storage and the override entity's attributes."""
        return {
            "field": self.field,
            "value": self.value,
            "detected_at": self.detected_at.isoformat(),
            "segment": self.segment,
        }

    @classmethod
    def from_document(cls, document: Mapping[str, Any]) -> Report:
        """The inverse of `as_document`."""
        return cls(
            field=str(document["field"]),
            value=document.get("value"),
            detected_at=datetime.fromisoformat(document["detected_at"]),
            segment=document.get("segment"),
        )


def _current_shape(report: Report) -> Report:
    """A stored removed entry's report, in the current entry item shape."""
    if report.field != REPORT_REMOVED or not isinstance(report.value, Mapping):
        return report
    try:
        entry = OwnedEntry.from_document(report.value)
    except KeyError, TypeError, ValueError:
        return report
    return replace(report, value=entry.as_attributes())


@dataclass(frozen=True)
class Write:
    """One whole-list write, sent or simulated."""

    reason: str
    at: datetime
    added: tuple[OwnedEntry, ...]
    removed: tuple[OwnedEntry, ...]
    result: tuple[OwnedEntry, ...]
    simulated: bool = True
    confirmed: bool | None = None
    # Entries of the feature's that it had lost track of, as the heater
    # holds them: the write removes them (reference section 6.4).
    orphans: tuple[dict[str, int], ...] = ()

    def as_document(self) -> dict[str, Any]:
        """For storage and the last write entity's attributes."""
        return {
            "reason": self.reason,
            "at": self.at.isoformat(),
            "added": [e.as_document() for e in self.added],
            "removed": [e.as_document() for e in self.removed],
            "result": [e.as_document() for e in self.result],
            "simulated": self.simulated,
            "confirmed": self.confirmed,
            "orphans": [dict(e) for e in self.orphans],
        }

    @classmethod
    def from_document(cls, document: Mapping[str, Any]) -> Write:
        """The inverse of `as_document`."""
        return cls(
            reason=str(document["reason"]),
            at=datetime.fromisoformat(document["at"]),
            added=tuple(
                OwnedEntry.from_document(e) for e in document.get("added", [])
            ),
            removed=tuple(
                OwnedEntry.from_document(e) for e in document.get("removed", [])
            ),
            result=tuple(
                OwnedEntry.from_document(e) for e in document.get("result", [])
            ),
            simulated=bool(document.get("simulated", True)),
            confirmed=document.get("confirmed"),
            orphans=tuple(
                {k: int(v) for k, v in e.items()}
                for e in document.get("orphans") or []
            ),
        )


@dataclass(frozen=True)
class _SegmentInfo:
    """What the last planning pass found for one segment."""

    candidate: bool
    reason: str | None = None
    warnings: tuple[str, ...] = ()
    fires_at: datetime | None = None


class Planner:
    """The planner for one heater."""

    def __init__(
        self,
        capabilities: Capabilities,
        tz: tzinfo,
        *,
        shadow: bool = True,
        explain_window: timedelta = timedelta(seconds=90),
    ) -> None:
        """Start with no plan and nothing programmed."""
        self.capabilities = capabilities
        self.tz = tz
        self.shadow = shadow
        # How long after an entry's minute its read-back is made: the poll
        # interval plus a minute (section 5.11).
        self.explain_window = explain_window
        self.plan: Plan | None = None
        # What the feature believes is on the device, of its own.
        self.owned: list[OwnedEntry] = []
        # Near-term entries wanted until they fire.
        self.extra: list[OwnedEntry] = []
        # Segments whose state an entry has put, or will put, in force.
        self.asserted: set[str] = set()
        self.reports: dict[str, Report] = {}
        # Segments of this plan whose entry a person deleted: nothing is
        # written for them again (section 5.10). A new plan starts with
        # none: it is the scheduler's answer (section 5.6).
        self.removed_segments: set[str] = set()
        self.last_write: Write | None = None
        # Live: whether the feature holds the list (section 5.1), segments
        # whose write failed after its retry (section 5.4), and the
        # read-back of each served item's latest entry (section 5.11).
        self.took_over = False
        # A live write sent but not confirmed, with the hash of the list
        # sent; and until when live writes are paused.
        # Every write sent since the last confirmed one: any of them may have
        # landed with its confirmation lost.
        self.unconfirmed: list[tuple[Write, str | None]] = []
        self.hold_until: datetime | None = None
        self.failed: dict[str, str] = {}
        self.readback: dict[str, str] = {}
        self._checked: set[str] = set()
        self.next_event_at: datetime | None = None
        self.last_step: datetime | None = None
        self._info: dict[str, _SegmentInfo] = {}
        self._programmed_until: datetime | None = None
        self._complete = False
        self._scheduled = 0
        # The owned plan entries that are the plan in force's, by check key:
        # written for it, or found at its adoption to be what it wants. An
        # entry is recognised by this, not by where it would be placed now:
        # the entry that moved it past a collision may have gone since.
        self._plan_entries: set[str] = set()
        # The owned entries, not yet fired, that the last planning pass
        # wants off the heater: an earlier plan's, or ones the plan in
        # force replaced. The plan is `pending` while the heater holds any,
        # and one that disappears from the list is what the plan wanted, not
        # a person's change to it.
        self._withdrawing: list[OwnedEntry] = []
        # Live: every entry the feature has sent to the heater as its own,
        # as the device holds it, until a confirmed write shows it gone
        # (#312). Kept apart from the rest of the state, so an entry the
        # planner loses track of is still recognised as the feature's.
        self.ledger: list[dict[str, int]] = []
        # The feature's entries of the last confirmed write: the heater held
        # exactly these then. The ledger also holds those of writes sent
        # since, not yet confirmed.
        self.confirmed: list[dict[str, int]] = []
        # Entries of writes sent and never confirmed, once a later write was
        # confirmed: such a write may still land (a queued or redelivered
        # message). They stay the feature's until the time each names; the
        # hashes are of the lists those writes sent.
        self.late: list[tuple[datetime, list[dict[str, int]], list[str]]] = []
        # Entries the feature took for a person's deletions (section 6.8),
        # while still in the ledger: one seen on the heater again was not
        # deleted (a stale read) or was put back, and is the feature's.
        self.deleted: list[OwnedEntry] = []
        # Set after an upgrade from a version without the ledger, on a
        # heater the feature took over: the first live read of the list
        # takes the entries in the feature's form for its own, once.
        self.sweep_due = False

    # -- persistence -------------------------------------------------------

    def as_document(self) -> dict[str, Any]:
        """The state worth keeping across a restart."""
        return {
            "owned": [e.as_document() for e in self.owned],
            "extra": [e.as_document() for e in self.extra],
            "asserted": sorted(self.asserted),
            "plan_entries": sorted(self._plan_entries),
            "withdrawing": [e.as_document() for e in self._withdrawing],
            "reports": [r.as_document() for r in self.reports.values()],
            "removed_segments": sorted(self.removed_segments),
            "last_write": self.last_write.as_document()
            if self.last_write
            else None,
            "took_over": self.took_over,
            "unconfirmed": [
                {"write": w.as_document(), "hash": h}
                for w, h in self.unconfirmed
            ],
            # Whether the entries below were simulated: going live must not
            # take shadow's simulated entries for entries on the heater.
            "shadow": self.shadow,
            "failed": dict(self.failed),
            "readback": dict(self.readback),
            "checked": sorted(self._checked),
        }

    def load_document(self, document: Mapping[str, Any]) -> None:
        """The inverse of `as_document`; tolerant of anything missing."""
        self.owned = [
            OwnedEntry.from_document(e) for e in document.get("owned", [])
        ]
        self.extra = [
            entry
            for entry in (
                OwnedEntry.from_document(e) for e in document.get("extra", [])
            )
            if entry.kind == KIND_NEAR_TERM
        ]
        self.asserted = set(document.get("asserted", []))
        # Stored before this was kept: every owned plan entry is taken for
        # the plan in force's, as it was then.
        self._plan_entries = set(
            document.get(
                "plan_entries",
                [self._check_key(e) for e in self.owned if e.kind == KIND_PLAN],
            )
        )
        self._withdrawing = [
            OwnedEntry.from_document(e) for e in document.get("withdrawing", [])
        ]
        self.reports = {}
        for raw in document.get("reports", []):
            report = _current_shape(Report.from_document(raw))
            if report.field in _EARLIER_REPORTS:
                # Judged by what an earlier version inferred.
                continue
            self.reports[self._report_key(report)] = report
        self.removed_segments = set(document.get("removed_segments", []))
        if raw_write := document.get("last_write"):
            self.last_write = Write.from_document(raw_write)
        self.took_over = bool(document.get("took_over", False))
        raw_unconfirmed = document.get("unconfirmed") or []
        if isinstance(raw_unconfirmed, Mapping):
            raw_unconfirmed = [raw_unconfirmed]
        self.unconfirmed = [
            (Write.from_document(raw["write"]), raw.get("hash"))
            for raw in raw_unconfirmed
        ]
        self.failed = {
            str(k): str(v) for k, v in document.get("failed", {}).items()
        }
        self.readback = {
            str(k): str(v) for k, v in document.get("readback", {}).items()
        }
        self._checked = set(document.get("checked", []))

    def ledger_document(self) -> dict[str, Any]:
        """The ledger, stored apart from `as_document`."""
        return {
            "entries": [dict(e) for e in self.ledger],
            "confirmed": [dict(e) for e in self.confirmed],
            "sweep": self.sweep_due,
            "late": [
                {
                    "until": until.isoformat(),
                    "entries": [dict(e) for e in raw],
                    "hashes": list(hashes),
                }
                for until, raw, hashes in self.late
            ],
            "deleted": [e.as_document() for e in self.deleted],
        }

    def load_ledger(self, document: Mapping[str, Any]) -> None:
        """The inverse of `ledger_document`."""

        def raw(entries: Any) -> list[dict[str, int]]:
            return [{k: int(v) for k, v in e.items()} for e in entries or []]

        self.ledger = raw(document.get("entries"))
        self.confirmed = raw(document.get("confirmed", document.get("entries")))
        self.sweep_due = bool(document.get("sweep", False))
        self.late = [
            (
                datetime.fromisoformat(item["until"]),
                raw(item["entries"]),
                [str(h) for h in item.get("hashes") or []],
            )
            for item in document.get("late") or []
        ]
        self.deleted = [
            OwnedEntry.from_document(e) for e in document.get("deleted") or []
        ]

    def _ledgered(self) -> list[dict[str, int]]:
        """The ledger's entries and those of writes that may still land."""
        result = list(self.ledger)
        for _until, entries, _hashes in self.late:
            result = multiset_union(result, entries)
        return result

    def seed_ledger(self) -> None:
        """A ledger from the records of an earlier version, which kept none.

        Only for a heater the feature took over, so the records are of live
        writes: what it owns and is withdrawing, the last write, and the
        writes not yet confirmed.
        """
        seeds: list[OwnedEntry] = [*self.owned, *self._withdrawing]
        writes = [w for w, _hash in self.unconfirmed]
        if self.last_write is not None and not self.last_write.simulated:
            writes.append(self.last_write)
        for write in writes:
            seeds.extend(write.added)
            seeds.extend(write.result)
        for entry in seeds:
            self.ledger = multiset_union(self.ledger, [entry.as_entry()])

    @staticmethod
    def _report_key(report: Report) -> str:
        """One report per key; a newer one replaces it (section 4.2)."""
        if report.field == REPORT_REMOVED and isinstance(report.value, Mapping):
            # A segment's plan and near-term entries can both be removed:
            # the kind tells them apart.
            kind = report.value.get("kind")
            return f"{report.field}:{kind}:{report.segment}"
        if report.field == REPORT_REMOVED:
            return f"{report.field}:{report.segment or report.value}"
        return report.field

    def withdraw_plan(self) -> None:
        """No plan is in force: nothing the earlier one issued serves one.

        The entries stay owned, so the next pass removes them from the
        heater.
        """
        self.extra = []
        self.asserted = set()
        self._plan_entries = set()

    def forget_simulated(self) -> None:
        """Drop what shadow simulated, on going live.

        Shadow's entries were never written. Kept, they would be taken for
        entries a person removed from the heater. The plan is programmed
        afresh from what the heater holds; the segment in force is asserted.
        """
        self.owned = []
        self._plan_entries = set()
        self._withdrawing = []
        self.extra = []
        self.asserted = set()
        self.removed_segments = set()
        self.readback = {}
        self._checked = set()
        self.unconfirmed = []
        self.last_write = None
        self.reports = {
            k: v for k, v in self.reports.items() if v.field != REPORT_REMOVED
        }

    # -- the timeline ------------------------------------------------------

    def resolve(self, segment: Segment) -> State:
        """A segment's state."""
        return State(segment.mode, segment.setpoint_raw)

    def _timeline(self) -> list[tuple[Segment, State, bool]]:
        """Each segment, its state, and whether it merges into the last."""
        result: list[tuple[Segment, State, bool]] = []
        previous: State | None = None
        for segment in self.plan.segments if self.plan else ():
            state = self.resolve(segment)
            # A segment that repeats the state before it needs no entry,
            # unless it asks to re-assert it (protocol 1.1).
            merged = state == previous and not segment.reassert
            result.append((segment, state, merged))
            previous = state
        return result

    def _anchor(self, now: datetime) -> tuple[Segment, State] | None:
        """The plan's segment in force: the last one that has started.

        Merged segments are taken back to the first of their run. None
        before the first segment starts, or without a plan.
        """
        anchor: tuple[Segment, State] | None = None
        for segment, state, merged in self._timeline():
            if segment.start > now:
                break
            if not merged or anchor is None:
                anchor = (segment, state)
        return anchor

    def segment_in_force(self, now: datetime) -> str | None:
        """The id of the plan's segment in force, if any."""
        anchor = self._anchor(now)
        return anchor[0].id if anchor is not None else None

    def wanted_state(self, now: datetime) -> State | None:
        """The state the plan's segment in force sets; None before it."""
        anchor = self._anchor(now)
        return anchor[1] if anchor is not None else None

    # -- plans -------------------------------------------------------------

    def set_plan(
        self,
        plan: Plan,
        now: datetime,
        observed: Observed,
        *,
        restoring: bool = False,
    ) -> None:
        """Replace the plan in force from now (section 5.6).

        A new plan is the scheduler's answer to everything reported so far,
        people's changes included: it is programmed as it stands, and what
        people removed from the plan before it is no longer held against
        it. Its segment in force gets a near-term entry when the heater
        reports another state. `restoring` is start-up re-adopting the
        stored plan (section 6.5): the same plan, so what was removed from
        it stays removed, and its segment in force was put in force before
        the restart and gets no near-term entry.
        """
        restored = restoring and self.plan is None
        self.plan = plan
        ids = {s.id for s in plan.segments}
        if restored:
            self.removed_segments &= ids
        else:
            # The removals were reported against the old plan; the new plan
            # is the scheduler's answer to them.
            self.removed_segments = set()
            self.reports = {
                k: r
                for k, r in self.reports.items()
                if r.field != REPORT_REMOVED
            }
            # An entry taken for a deletion was the old plan's: seen again,
            # it is an orphan, unless the new plan writes it again.
            self.deleted = []
            # The entries on the heater that are what the new plan wants,
            # judged against the list they were placed on.
            self._recognise_plan_entries(observed)
            # The statuses were the old plan's. A restored plan keeps its
            # own: a refused or unconfirmed segment stays so (section 6.5).
            self.failed = {}
        # A near-term entry still serves the new plan if the new plan has
        # the same segment in force now, in the same state. Any other served
        # the old plan only.
        current = self._anchor(now)
        keep = (current[0].id, current[1]) if current is not None else None
        self.extra = [
            e
            for e in self.extra
            if e.kind != KIND_NEAR_TERM
            or (e.serves, State(e.mode, e.setpoint_raw)) == keep
        ]
        # A plan entry already programmed where the new plan places it, in
        # the same state, serves the new plan's segment of the same id too.
        # One elsewhere does not: the new plan's entry is a different one
        # (a segment moved inside the lead gets its near-term entry).
        states = {s.id: self.resolve(s) for s in plan.segments}
        asserted = {
            e.serves
            for e in self.owned
            if e.kind == KIND_PLAN
            and e.serves is not None
            and self._check_key(e) in self._plan_entries
            and states.get(e.serves) == State(e.mode, e.setpoint_raw)
        }
        if restored:
            # The same plan: what it asserted and read back stays.
            self.asserted |= asserted
        else:
            self.asserted = asserted
            self.readback = {
                k: v for k, v in self.readback.items() if k in self.asserted
            }

        if keep is None or keep[0] in self.removed_segments:
            # Nothing of the plan's is in force yet, or a person deleted
            # the entry that puts it in force.
            return
        segment_id, state = keep
        self.asserted.add(segment_id)
        if restoring or any(
            e.kind == KIND_NEAR_TERM and e.serves == segment_id
            for e in self.extra
        ):
            # In force before the restart, or an entry kept for it will put
            # it in force.
            return
        if not state.reported_by(observed):
            self._near_term(segment_id, state, now)

    # -- a planning pass ---------------------------------------------------

    def step(self, now: datetime, observed: Observed) -> Write | None:
        """Update from what the device reports; return the write it needs."""
        self.last_step = now
        self.late = [item for item in self.late if item[0] > now]
        self.reconcile_unconfirmed(observed)
        self._sweep(observed)
        self._track_list_changes(now, observed)
        self._track_readback(now, observed)
        self._assert_in_force(now)
        self._hold(now)
        self.extra = [
            e for e in self.extra if _later(e.fires_at, FIRED_GRACE) > now
        ]

        desired = self._desired(now, observed)
        self._withdrawing = self._withdrawn(desired, now)
        self.next_event_at = self._next_event(now)
        write = self._diff(desired, now, self.orphans(observed))
        if (
            write is None
            and not self.shadow
            and not self.took_over
            and self.owned
        ):
            # Going live with nothing to add yet still takes the list over:
            # the reservation switch must be on for the entries it has.
            write = Write(
                reason=WRITE_TAKEOVER,
                at=now,
                added=(),
                removed=(),
                result=tuple(self.owned),
                simulated=False,
            )
        return write

    def commit(
        self,
        write: Write,
        *,
        confirmed_at: datetime | None = None,
        observed: Observed | None = None,
    ) -> None:
        """Record a write as done: confirmed in live, simulated in shadow.

        A near-term entry confirmed only after its minute never fired; it is
        issued again for the next minute it can make (section 5.2).

        `observed` is the device's list when the write was planned for
        another plan (an unconfirmed write found to have landed): its plan
        entries are the plan in force's only where it places them.
        """
        self.owned = list(write.result)
        self.last_write = write
        if observed is None:
            # A write's plan entries are the plan in force's.
            self._plan_entries = {
                self._check_key(e) for e in self.owned if e.kind == KIND_PLAN
            }
        else:
            self._recognise_plan_entries(observed)
        for entry in write.added:
            if (
                entry.kind == KIND_PLAN
                and entry.serves
                and self._check_key(entry) in self._plan_entries
            ):
                self.asserted.add(entry.serves)
        if not write.simulated:
            # The device holds the whole wanted list now: of the feature's
            # entries, exactly those of the write.
            self.took_over = True
            # Writes sent before this one and never confirmed may still
            # land: entries of theirs this write lacks stay the feature's
            # for a while, and their lists' hashes tell a landing. One with
            # exactly this write's entries (this write itself, or a retry
            # of the same list) changes nothing by landing: it is left out.
            # Even so, `_landed` takes no list for a landing that holds
            # exactly the entries of the last confirmed write.
            confirmed_entries = [e.as_entry() for e in write.result]
            late: list[dict[str, int]] = []
            hashes: list[str] = []
            for earlier, earlier_hash in self.unconfirmed:
                entries = [e.as_entry() for e in earlier.result]
                extra = multiset_minus(entries, confirmed_entries)
                if not extra and not multiset_minus(confirmed_entries, entries):
                    continue
                late = multiset_union(late, extra)
                if earlier_hash is not None:
                    hashes.append(earlier_hash)
            if late or hashes:
                until = (confirmed_at or write.at) + LATE_LANDING
                self.late.append((until, late, hashes))
            self.unconfirmed = []
            self.ledger = [e.as_entry() for e in write.result]
            self.confirmed = list(self.ledger)
            # A deletion the write confirmed: the entry is off the heater.
            self.deleted = [
                e for e in self.deleted if e.as_entry() in self._ledgered()
            ]
            # A segment that ended before any write held its entries was
            # never put in force: it stays failed.
            self.failed = {
                k: v
                for k, v in self.failed.items()
                if v != REASON_WRITE_NOT_CONFIRMED or self._ended(k)
            }
        if confirmed_at is not None:
            for entry in write.added:
                if (
                    entry.kind == KIND_NEAR_TERM
                    and entry.serves is not None
                    and entry.fires_at <= confirmed_at
                ):
                    _LOGGER.info(
                        "The %s entry for %s was confirmed after its minute; "
                        "issuing it again",
                        entry.kind,
                        entry.serves,
                    )
                    self._checked.add(self._check_key(entry))
                    self._retime(entry.serves, confirmed_at)

    def reject(
        self,
        write: Write,
        now: datetime,
        *,
        retry_at: datetime,
        final: bool,
        written_hash: str | None = None,
        sent: bool = True,
    ) -> None:
        """A live write the device did not confirm (section 5.4).

        What it added may or may not be on the device: a write can land
        with its confirmation lost. It is kept as unconfirmed, with the hash
        of the list sent, and reconciled against the next read of the list
        (`reconcile_unconfirmed`). Plan entries stay candidates and go in
        the next write. A near-term entry, which must fire soon, is moved to the first minute it can still make
        after `retry_at`, so the retry does not write an entry whose minute
        has passed. After the retry has failed too (`final`), what it served
        is `failed`. A write that was never sent (the list could not be read
        first) cannot have landed, and is not recorded as unconfirmed.
        """
        self.last_write = replace(write, simulated=False, confirmed=False)
        if sent:
            self.sending(write, written_hash)
        for entry in write.added:
            if entry in self.owned:
                continue
            if final and entry.serves:
                self.failed[entry.serves] = REASON_WRITE_NOT_CONFIRMED
            if entry.kind != KIND_NEAR_TERM or entry.serves is None:
                continue
            self._retime(entry.serves, retry_at)

    def _retime(self, serves: str, when: datetime) -> None:
        """Move a pending near-term entry to the first minute after `when`.

        Matched by what it serves, not by equality: the copy that was
        written may have been moved past a collision. Dropped if the next
        segment starts by then, and once its segment is no longer the one
        in force (#172): it would put an ended segment's state back.
        """
        earliest = near_term_minute(when, NEAR_TERM_LEAD)
        for entry in [
            e
            for e in self.extra
            if e.kind == KIND_NEAR_TERM and e.serves == serves
        ]:
            if entry.fires_at >= earliest:
                continue
            self.extra = [e for e in self.extra if e != entry]
            anchor = self._anchor(when)
            if anchor is None or anchor[0].id != serves:
                continue
            self._near_term(serves, State(entry.mode, entry.setpoint_raw), when)

    def _hold(self, now: datetime) -> None:
        """In live, keep unwritten near-term entries makeable.

        A near-term entry that has not reached the device must not be
        dropped when its minute passes, or the segment it asserts is never
        put in force. While writes are paused it is moved past the pause;
        otherwise, once its minute has passed unwritten, to the next minute
        it can make.
        """
        if self.shadow:
            return
        until = self.hold_until
        if until is not None and now >= until:
            until = None
        for entry in [e for e in self.extra if e.kind == KIND_NEAR_TERM]:
            if entry.serves is None or self._written(entry):
                continue
            if until is not None:
                self._retime(entry.serves, until)
            elif _later(entry.fires_at, FIRED_GRACE) <= now:
                self._retime(entry.serves, now)

    def _written(self, entry: OwnedEntry) -> bool:
        """Whether a near-term entry is on the device.

        Its copy on the device may have been moved past a collision.
        """
        return any(
            o.kind == entry.kind
            and o.serves == entry.serves
            and o.mode == entry.mode
            and o.setpoint_raw == entry.setpoint_raw
            and _instant(o.fires_at) >= _instant(entry.fires_at)
            for o in self.owned
        )

    def sending(self, write: Write, written_hash: str | None) -> None:
        """Keep a write about to be sent as unconfirmed until confirmed.

        Recorded before it is sent, so a write that lands just before HA
        is killed is still recognised as the feature's at the next start.
        """
        # The heater may hold this list's entries from now on.
        self.ledger = multiset_union(
            self.ledger, [e.as_entry() for e in write.result]
        )
        if (write, written_hash) in self.unconfirmed:
            return
        self.unconfirmed = [*self.unconfirmed, (write, written_hash)][
            -UNCONFIRMED_KEPT:
        ]

    def reconcile_unconfirmed(self, observed: Observed) -> None:
        """Settle a write that was not confirmed, against the device's list.

        If the device holds the whole list that was sent, the write landed
        and is committed. Otherwise any of its added entries found on the
        device are the feature's, and any of its removed entries gone from
        it were removed by the feature: neither is a person's doing.
        """
        schedule = observed.schedule
        if not self.unconfirmed or schedule is None:
            return
        device_hash = schedule_hash(schedule)
        for write, written_hash in reversed(self.unconfirmed):
            if written_hash is not None and device_hash == written_hash:
                _LOGGER.info("An unconfirmed %s write had landed", write.reason)
                # The plan in force may have been replaced since it was
                # planned: its entries are judged against the list.
                self.commit(
                    replace(write, simulated=False, confirmed=True),
                    observed=observed,
                )
                return
        on_device = [dict(e) for e in schedule["reservation"]]
        for write, _hash in self.unconfirmed:
            for entry in write.added:
                if entry not in self.owned and entry.as_entry() in on_device:
                    self.owned.append(entry)
                    if entry.kind == KIND_PLAN and self._placed_as_planned(
                        entry, observed
                    ):
                        self._plan_entries.add(self._check_key(entry))
            for entry in write.removed:
                if entry in self.owned and entry.as_entry() not in on_device:
                    self.owned.remove(entry)

    # People's changes (section 5.10)

    def _track_list_changes(self, now: datetime, observed: Observed) -> None:
        """Find the feature's entries gone from the list (section 5.10).

        One the plan in force does not own (`_owned_by_plan`) is gone as
        the plan wanted: it is dropped without a report, fired or not.
        """
        if observed.reservations is None:
            return

        if self.shadow:
            # In shadow nothing of the feature's is on the device.
            return
        on_device = [dict(e) for e in observed.reservations]
        if self._landed(observed, on_device):
            # A write sent before the last confirmed one has landed: the
            # list is one the feature sent, not a person's change. Entries
            # it lacks are dropped unreported, and written again as wanted.
            _LOGGER.info("A write sent before the last confirmed one landed")
            self.owned = [e for e in self.owned if e.as_entry() in on_device]
            return
        self._readopt(now, observed, on_device)
        for owned_entry in list(self.owned):
            if (
                not self._owned_by_plan(owned_entry)
                and owned_entry.as_entry() not in on_device
            ):
                # Gone as the plan wanted: nothing a person changed.
                self.owned = [e for e in self.owned if e != owned_entry]
                continue
            # One whose minute is over is past: its deletion removes nothing.
            if (
                _later(owned_entry.fires_at, FIRED_GRACE) <= now
                or owned_entry.as_entry() in on_device
            ):
                continue
            serves = owned_entry.serves
            if serves is not None and self._serves_plan(owned_entry):
                # Nothing is written for its segment again (section 5.10).
                self.removed_segments.add(serves)
                self.extra = [
                    e
                    for e in self.extra
                    if not (e.kind == KIND_NEAR_TERM and e.serves == serves)
                ]
            # The entry as the last write entity reported it (section 4.2).
            report = Report(
                REPORT_REMOVED,
                owned_entry.as_attributes(),
                now,
                owned_entry.serves,
            )
            self.reports[self._report_key(report)] = report
            # A person removed it: it is not written again (section 5.4).
            self.owned = [e for e in self.owned if e != owned_entry]
            self.extra = [e for e in self.extra if e != owned_entry]
            if owned_entry.as_entry() in self._ledgered():
                self.deleted.append(owned_entry)

    def _landed(
        self, observed: Observed, on_device: list[dict[str, int]]
    ) -> bool:
        """Whether the list is one of the late writes, landed.

        Its hash is one of theirs, and the feature's entries on it are not
        those of the last confirmed write (`confirmed`; the ledger may also
        hold a write sent since): a list that is the confirmed one is no
        landing, whichever earlier write sent the same list.
        """
        if observed.schedule is None:
            return False
        device_hash = schedule_hash(observed.schedule)
        if not any(device_hash in hashes for _u, _e, hashes in self.late):
            return False
        held = multiset_minus(
            on_device, multiset_minus(on_device, self._ledgered())
        )
        return bool(
            multiset_minus(held, self.confirmed)
            or multiset_minus(self.confirmed, held)
        )

    def _readopt(
        self,
        now: datetime,
        observed: Observed,
        on_device: list[dict[str, int]],
    ) -> None:
        """Take back an entry reported deleted that is on the heater again.

        The read that lacked it was stale (a late reply), or a person put it
        back as it was (switched off and on again): either way it is the
        feature's, as sent. If the plan in force still wants it, it is owned
        again, its report is withdrawn, and its segment is programmed again
        unless another of its entries is still reported. If not, it stays
        in the ledger only: an orphan, removed at the next write.
        """
        untracked = multiset_minus(
            on_device, [e.as_entry() for e in self.owned]
        )
        current = self._anchor(now)
        keep = (current[0].id, current[1]) if current is not None else None
        for entry in list(self.deleted):
            if entry.as_entry() not in self._ledgered():
                self.deleted.remove(entry)
                continue
            if entry.as_entry() not in untracked:
                continue
            self.deleted.remove(entry)
            if entry.kind == KIND_NEAR_TERM:
                wanted = (
                    entry.serves,
                    State(entry.mode, entry.setpoint_raw),
                ) == keep
            else:
                wanted = self._placed_as_planned(entry, observed)
            if not wanted:
                continue
            untracked.remove(entry.as_entry())
            self.owned.append(entry)
            if entry.kind == KIND_NEAR_TERM:
                self.extra.append(entry)
            else:
                self._plan_entries.add(self._check_key(entry))
            report = Report(
                REPORT_REMOVED,
                entry.as_attributes(),
                entry.fires_at,
                entry.serves,
            )
            self.reports.pop(self._report_key(report), None)
            if entry.serves is not None and not any(
                r.field == REPORT_REMOVED and r.segment == entry.serves
                for r in self.reports.values()
            ):
                self.removed_segments.discard(entry.serves)

    def _owned_by_plan(self, entry: OwnedEntry) -> bool:
        """Whether an owned entry is the plan in force's.

        A plan entry recognised as its own (`_plan_entries`), or a near-term
        entry it issued: one in `extra`, whose copy on the heater may have
        moved past a collision. Anything else on the heater is an earlier
        plan's, or one the plan replaced, and is to be removed.
        """
        if entry.kind == KIND_PLAN:
            return self._check_key(entry) in self._plan_entries
        return any(
            e.kind == entry.kind
            and e.serves == entry.serves
            and e.mode == entry.mode
            and e.setpoint_raw == entry.setpoint_raw
            for e in self.extra
        )

    def _serves_plan(self, entry: OwnedEntry) -> bool:
        """Whether a deleted entry was one the plan in force wants.

        A near-term entry, or a plan entry of the plan in force: not one a
        newer plan replaced, not yet removed from the heater.
        """
        if entry.kind == KIND_PLAN:
            return self._check_key(entry) in self._plan_entries
        return entry.kind == KIND_NEAR_TERM

    def _recognise_plan_entries(self, observed: Observed) -> None:
        """The owned plan entries the plan in force places where they are.

        In time order, so a cascade of moves past each other is followed.
        """
        self._plan_entries = set()
        for e in sorted(
            (e for e in self.owned if e.kind == KIND_PLAN),
            key=lambda e: _instant(e.fires_at),
        ):
            if self._placed_as_planned(e, observed):
                self._plan_entries.add(self._check_key(e))

    def _placed_as_planned(self, entry: OwnedEntry, observed: Observed) -> bool:
        """Whether a plan entry is where the plan in force places it now.

        Its segment's state, at the segment's start or moved from there
        only past minutes other entries on the heater occupy, the plan's own
        recognised entries included (section 5.2). `set_plan` recognises
        them in time order, so a cascade of moves is followed.
        """
        segment = next(
            (
                s
                for s in (self.plan.segments if self.plan else ())
                if s.id == entry.serves
            ),
            None,
        )
        if segment is None or self.resolve(segment) != State(
            entry.mode, entry.setpoint_raw
        ):
            return False
        # The plan's own entries recognised so far occupy their minutes as
        # well: one moved past another of the plan's is placed as planned.
        # Not an earlier plan's, which the plan in force removes.
        occupied = [
            *self._occupied(self.others(observed)),
            *(
                o.slot
                for o in self.owned
                if o != entry
                and o.kind == KIND_PLAN
                and self._check_key(o) in self._plan_entries
            ),
        ]
        probe = replace(entry, fires_at=segment.start.astimezone(self.tz))
        # In elapsed time: the same zone compares by wall clock, which runs
        # back in the repeated hour of a fall-back.
        target = entry.fires_at.astimezone(UTC)
        while probe.fires_at.astimezone(UTC) < target:
            if not any(slots_collide(probe.slot, slot) for slot in occupied):
                return False
            probe = replace(probe, fires_at=_next_minute(probe.fires_at))
        return probe.fires_at.astimezone(UTC) == target

    # Read-back (section 5.11)

    @staticmethod
    def _check_key(entry: OwnedEntry) -> str:
        return f"{entry.kind}:{entry.serves}:{entry.fires_at.isoformat()}"

    def _track_readback(self, now: datetime, observed: Observed) -> None:
        """Compare the device's state with the latest entry that fired.

        Live only. Checked once per entry, after the poll interval plus a
        minute, against a status the heater reported after the entry's
        minute. A setpoint or mode that differs is `not_applied_on_device`.
        """
        if self.shadow:
            return
        keys = {self._check_key(e) for e in self.owned}
        self._checked &= keys
        if observed.mode is None or observed.setpoint_raw is None:
            return
        due = [
            e
            for e in self.owned
            if _later(e.fires_at, self.explain_window) <= now
            and self._check_key(e) not in self._checked
        ]
        if not due:
            return
        latest = max(due, key=lambda e: _instant(e.fires_at))
        stale = (
            now - _later(latest.fires_at, self.explain_window) > READBACK_STALE
        )
        if (
            not stale
            and observed.status_at is not None
            and observed.status_at < latest.fires_at
        ):
            # The heater has not reported since the entry's minute.
            return
        self._checked.update(self._check_key(e) for e in due)
        if latest.serves is None or stale:
            return
        if State(latest.mode, latest.setpoint_raw).reported_by(observed):
            self.readback.pop(latest.serves, None)
            return
        self.readback[latest.serves] = REASON_NOT_APPLIED
        _LOGGER.warning(
            "Entry for %s at %s: the heater reports %s at %d half-degrees, "
            "not %s at %d",
            latest.serves,
            latest.fires_at.isoformat(),
            observed.mode,
            observed.setpoint_raw,
            latest.mode,
            latest.setpoint_raw,
        )

    def _next_change_after(self, when: datetime) -> Segment | None:
        """The first segment after `when` whose entry changes the state.

        A merged segment repeats the state before it and has no entry, and
        a segment a person removed puts nothing on the heater.
        """
        for segment, _state, merged in self._timeline():
            if (
                segment.start > when
                and not merged
                and segment.id not in self.removed_segments
            ):
                return segment
        return None

    def _swap_extra(self, old: OwnedEntry, new: OwnedEntry) -> None:
        self.extra = [new if e == old else e for e in self.extra]

    # Entries

    def _near_term(
        self, serves: str, state: State, now: datetime
    ) -> OwnedEntry | None:
        """An entry for the first minute at least the lead time away.

        None if a segment changing the state starts by then: its own entry
        makes this one pointless. A merged segment has none. It replaces a
        near-term entry still pending for the segment.
        """
        fires_at = near_term_minute(now, NEAR_TERM_LEAD).astimezone(self.tz)
        nxt = self._next_change_after(now)
        if nxt is not None and nxt.start <= fires_at:
            return None
        entry = OwnedEntry(
            KIND_NEAR_TERM, serves, fires_at, state.mode, state.setpoint_raw
        )
        self.extra = [
            e
            for e in self.extra
            if not (e.kind == KIND_NEAR_TERM and e.serves == serves)
        ]
        self.extra.append(entry)
        return entry

    def _assert_in_force(self, now: datetime) -> None:
        """A segment in force that no entry put in force gets a near-term.

        Not one whose entry a person deleted (section 5.10).
        """
        anchor = self._anchor(now)
        if anchor is None:
            return
        segment, state = anchor
        if segment.id in self.asserted or segment.id in self.removed_segments:
            return
        self.asserted.add(segment.id)
        self._near_term(segment.id, state, now)

    def _mine(self) -> list[dict[str, int]]:
        """Every entry the feature may have on the heater: tracked or not."""
        return multiset_union(
            self._ledgered(), [e.as_entry() for e in self.owned]
        )

    def others(self, observed: Observed) -> list[dict[str, int]]:
        """Entries on the device that are not the feature's (section 6.8).

        The feature's are those it owns and those in its ledger: one it
        lost track of is still its own, not a person's (#312).
        """
        return multiset_minus(observed.reservations or (), self._mine())

    def orphans(self, observed: Observed) -> list[dict[str, int]]:
        """Entries of the feature's on the heater that it no longer tracks.

        In its ledger, on the device, and not owned. Live only: in shadow
        nothing is written to remove them.
        """
        if self.shadow or observed.reservations is None:
            return []
        on_device = list(observed.reservations)
        held = multiset_minus(
            on_device, multiset_minus(on_device, self._ledgered())
        )
        return multiset_minus(held, [e.as_entry() for e in self.owned])

    def _sweep(self, observed: Observed) -> None:
        """After an upgrade, take untracked entries in the feature's form.

        Once, at the first live read of the list: an earlier version kept no
        ledger, so its orphans can be told only by their form (reference
        section 6.10). They join the ledger, and the next write removes them.
        """
        if not self.sweep_due or self.shadow or observed.reservations is None:
            return
        self.sweep_due = False
        claimed = [e for e in self.others(observed) if in_feature_form(e)]
        for entry in claimed:
            _LOGGER.warning(
                "Taking reservation entry %s for one the feature wrote and "
                "lost track of; the next write removes it",
                entry,
            )
        self.ledger = [*self.ledger, *claimed]

    def _unfired_plan_entry(
        self,
        segment: Segment,
        now: datetime,
        occupied: list[tuple[int, int, int]],
    ) -> OwnedEntry | None:
        """A begun segment's own plan entry that has not fired yet.

        Only one moved past its start, and only one the plan in force
        wants: a replacement plan may reuse the segment's id with another
        state. An enabled entry put on its minute since it was written
        moves it on again, as any plan entry (section 5.2). It is dropped
        once the next segment changing the state begins at or before it,
        since it would put an ended segment's state back.
        """
        entry = next(
            (
                e
                for e in self.owned
                if e.kind == KIND_PLAN
                and e.serves == segment.id
                and e.fires_at > now
                and self._serves_plan(e)
            ),
            None,
        )
        if entry is None:
            return None
        # Restored from storage, its time carries a fixed offset: moving it
        # on must follow the device's clock across a change of offset.
        placed = self._place(entry.localised(self.tz), occupied)
        nxt = self._next_change_after(segment.start)
        if nxt is not None and nxt.start <= placed.fires_at:
            return None
        return placed

    def _desired(self, now: datetime, observed: Observed) -> list[OwnedEntry]:
        """The owned entries the device should hold now (sections 5.2-5.3)."""
        others = self.others(observed)
        extra = [e.localised(self.tz) for e in self.extra]
        candidates, info = self._plan_candidates(now, self._occupied(others))
        desired = self._within_budget(candidates, info, others, extra)
        desired = self._with_extra(desired, others, extra)
        self._info = info
        self._note_scheduled(now, info)
        return desired

    def _plan_candidates(
        self, now: datetime, occupied: list[tuple[int, int, int]]
    ) -> tuple[list[tuple[Segment, OwnedEntry]], dict[str, _SegmentInfo]]:
        """The plan's entries to write, in order, and each segment's info.

        Each entry is placed past the minutes `occupied` holds, which it
        then holds itself.
        """
        owned_now = {
            e for e in self.owned if _later(e.fires_at, FIRED_GRACE) > now
        }
        info: dict[str, _SegmentInfo] = {}
        candidates: list[tuple[Segment, OwnedEntry]] = []
        for segment, state, merged in self._timeline():
            warnings: list[str] = []
            if merged or segment.id in self.removed_segments:
                info[segment.id] = _SegmentInfo(False, warnings=tuple(warnings))
                continue
            if segment.start <= now:
                # Begun. Its own entry, moved past an occupied minute
                # (section 5.2), may not have fired yet: it stays until it
                # does, unless the next change begins first.
                pending = self._unfired_plan_entry(segment, now, occupied)
                if pending is not None:
                    occupied.append(pending.slot)
                    candidates.append((segment, pending))
                    info[segment.id] = _SegmentInfo(
                        True,
                        warnings=(WARNING_MOVED,),
                        fires_at=pending.fires_at,
                    )
                else:
                    info[segment.id] = _SegmentInfo(False)
                continue
            entry = OwnedEntry(
                KIND_PLAN,
                segment.id,
                segment.start.astimezone(self.tz),
                state.mode,
                state.setpoint_raw,
            )
            # Placed now, past any collision, so that an entry already on
            # the device is reused only if it is this entry exactly: same
            # segment, state and minute (section 5.6). A plan that moves a
            # segment's start must not keep the old minute's entry.
            placed = self._place(entry, occupied)
            if placed != entry:
                warnings.append(WARNING_MOVED)
            if placed not in owned_now and segment.start < now + NEAR_TERM_LEAD:
                # Too close to program; it is asserted when it begins.
                info[segment.id] = _SegmentInfo(False, warnings=tuple(warnings))
                continue
            if segment.start - now >= HORIZON:
                info[segment.id] = _SegmentInfo(
                    False, REASON_BEYOND_HORIZON, tuple(warnings)
                )
                continue
            occupied.append(placed.slot)
            candidates.append((segment, placed))
            info[segment.id] = _SegmentInfo(
                True, warnings=tuple(warnings), fires_at=placed.fires_at
            )
        return candidates, info

    def _within_budget(
        self,
        candidates: list[tuple[Segment, OwnedEntry]],
        info: dict[str, _SegmentInfo],
        others: list[dict[str, int]],
        extra: list[OwnedEntry],
    ) -> list[OwnedEntry]:
        """The candidates the entry budget has room for, earliest first.

        The rest are marked in `info` as left out for the budget.
        """
        cap = self.capabilities
        room = min(
            cap.entry_limit - len(others) - cap.entry_reserve,
            cap.entry_limit - len(others) - len(extra),
        )
        room = max(room, 0)
        for segment, _entry in candidates[room:]:
            previous = info[segment.id]
            info[segment.id] = replace(
                previous, candidate=False, reason=REASON_ENTRY_BUDGET
            )
        return [e for _, e in candidates[:room]]

    def _with_extra(
        self,
        desired: list[OwnedEntry],
        others: list[dict[str, int]],
        extra: list[OwnedEntry],
    ) -> list[OwnedEntry]:
        """`desired` and the near-term entries, each placed past the rest."""
        desired = list(desired)
        # Slots of the plan entries that will not be written go free again.
        occupied = self._occupied(others) + [e.slot for e in desired]
        for entry in extra:
            placed = self._place(entry, occupied)
            if placed == entry:
                occupied.append(placed.slot)
                desired.append(placed)
                continue
            # A near-term entry moved to, or past, the start of the next
            # segment changing the state would undo that segment. The
            # segment's own entry supersedes it there, so it is dropped.
            nxt = self._next_change_after(entry.fires_at)
            if nxt is not None and placed.fires_at >= nxt.start:
                continue
            # Kept at the minute it was moved to, so it is not taken for
            # fired, and withdrawn, at its original minute.
            self._swap_extra(entry, placed)
            occupied.append(placed.slot)
            desired.append(placed)
        return desired

    def _note_scheduled(
        self, now: datetime, info: dict[str, _SegmentInfo]
    ) -> None:
        """How much of the plan is programmed, and until when."""
        scheduled = [
            s
            for s, _state, merged in self._timeline()
            if not merged
            and s.start > now
            and not info[s.id].candidate
            # A person removed its entry: it is not waiting to be written.
            and s.id not in self.removed_segments
        ]
        self._scheduled = len(scheduled)
        self._complete = not scheduled
        if scheduled:
            self._programmed_until = scheduled[0].start
        elif self.plan is not None and self.plan.segments:
            self._programmed_until = self.plan.segments[-1].start
        else:
            self._programmed_until = None

    @staticmethod
    def _occupied(
        others: list[dict[str, int]],
    ) -> list[tuple[int, int, int]]:
        """Slots a plan entry must not share (section 5.2.6).

        Only enabled entries count: the device stores two entries in one
        minute and fires only the enabled one (section 8, test 10).
        """
        return [
            entry_slot(entry) for entry in others if entry.get("enable") == 2
        ]

    @staticmethod
    def _place(
        entry: OwnedEntry, occupied: list[tuple[int, int, int]]
    ) -> OwnedEntry:
        """The entry, moved a minute at a time past any occupied slot."""
        placed = entry
        while any(slots_collide(placed.slot, slot) for slot in occupied):
            placed = replace(placed, fires_at=_next_minute(placed.fires_at))
        return placed

    def _withdrawn(
        self, desired: list[OwnedEntry], now: datetime
    ) -> list[OwnedEntry]:
        """The owned entries, not yet fired, that `desired` leaves out.

        A fired entry is left out at its minute while its read-back is
        made: it holds nothing pending.
        """
        return [
            e
            for e in self.owned
            if e not in desired and _instant(e.fires_at) > _instant(now)
        ]

    def _diff(
        self,
        desired: list[OwnedEntry],
        now: datetime,
        orphans: list[dict[str, int]] | None = None,
    ) -> Write | None:
        added = [e for e in desired if e not in self.owned]
        removed = [e for e in self.owned if e not in desired]
        # An orphan the write adds again stays: it is wanted.
        orphans = multiset_minus(orphans or [], [e.as_entry() for e in added])
        if not added and not removed and not orphans:
            return None
        # An entry whose minute has come stays for its read-back (section
        # 5.11), unless another write removes it first.
        if (
            not added
            and not self.shadow
            and all(e.fires_at <= now for e in removed)
            and any(self._awaiting_readback(e, now) for e in removed)
        ):
            if not orphans:
                return None
            # The orphans go now; a fired entry stays for its read-back.
            held = [e for e in removed if self._awaiting_readback(e, now)]
            desired = [*desired, *held]
            removed = [e for e in removed if e not in held]
        kinds = {e.kind for e in added}
        reason = next(
            (
                write_reason
                for kind, write_reason in _WRITE_REASONS
                if kind in kinds
            ),
            WRITE_PLAN
            if any(e.fires_at > now for e in removed)
            else WRITE_CLEANUP,
        )
        return Write(
            reason=reason,
            at=now,
            added=tuple(added),
            removed=tuple(removed),
            result=tuple(desired),
            simulated=self.shadow,
            orphans=tuple(orphans),
        )

    def _awaiting_readback(self, entry: OwnedEntry, now: datetime) -> bool:
        """Whether an entry's read-back is still to be made."""
        return (
            self._check_key(entry) not in self._checked
            and now - _later(entry.fires_at, self.explain_window)
            <= READBACK_STALE
        )

    def _next_event(self, now: datetime) -> datetime | None:
        times: list[datetime] = []
        if self.plan is not None:
            times.extend(s.start for s in self.plan.segments)
            times.extend(
                _later(s.start, -HORIZON)
                for s in self.plan.segments
                if s.id in self._info
                and self._info[s.id].reason == REASON_BEYOND_HORIZON
            )
        # An entry's own minute too: a moved one fires after its segment
        # began, and its segment is in force from then (section 5.9).
        times.extend(_instant(e.fires_at) for e in self.owned + self.extra)
        times.extend(
            _later(e.fires_at, FIRED_GRACE) for e in self.owned + self.extra
        )
        if not self.shadow:
            for e in self.owned:
                if self._check_key(e) in self._checked:
                    continue
                due = _later(e.fires_at, self.explain_window)
                # The read-back, and when it is given up without a fresh
                # status (section 5.11).
                times.append(due)
                times.append(due + READBACK_STALE + timedelta(seconds=1))
        future = [t for t in times if t > now]
        return min(future) if future else None

    # -- what the entities read -------------------------------------------

    @property
    def programmed_until(self) -> datetime | None:
        """How far the device's copy of the plan reaches."""
        return self._programmed_until

    @property
    def programmed_complete(self) -> bool:
        """Whether every segment is programmed."""
        return self._complete

    @property
    def scheduled_count(self) -> int:
        """Segments waiting for the horizon or for room."""
        return self._scheduled

    def next_entry(self, now: datetime) -> OwnedEntry | None:
        """The next owned entry to fire."""
        upcoming = [e for e in self.owned if e.fires_at > now]
        return (
            min(upcoming, key=lambda e: _instant(e.fires_at))
            if upcoming
            else None
        )

    def reservations_on(
        self, observed: Observed, owned: Iterable[OwnedEntry]
    ) -> bool:
        """The reservation switch the feature wants with `owned` on the list.

        On, to take the list over for its entries. With none, or once it
        holds the list, as the device reports it: a person who turned it
        off keeps it off (section 5.10).
        """
        if observed.reservations_enabled is None:
            return True
        if not self.took_over and any(True for _ in owned):
            return True
        return observed.reservations_enabled

    def program(
        self, observed: Observed, owned: Iterable[OwnedEntry] | None = None
    ) -> dict[str, Any]:
        """The whole list the feature wants on the device."""
        entries = list(self.owned if owned is None else owned)
        return compose_program(
            self.others(observed),
            entries,
            reservations_on=self.reservations_on(observed, entries),
        )

    def program_hash(self, observed: Observed) -> str:
        """The program's `schedule_hash`."""
        return schedule_hash(self.program(observed))

    def _begun_status(self, item: str, now: datetime) -> str:
        """A begun segment's status in live, by the entry that asserts it.

        `pending` while its near-term entry is not on the device,
        `programmed` while it is but has not fired, else `in_force`. Its own
        plan entry, moved past an occupied minute (section 5.2), can fire
        after the segment begins: it is `programmed` until then too.
        """
        asserting = [
            e
            for e in self.extra
            if e.kind == KIND_NEAR_TERM and e.serves == item
        ]
        if any(not self._written(e) for e in asserting):
            return STATUS_PENDING
        if any(e.fires_at > now for e in asserting):
            return STATUS_PROGRAMMED
        if any(
            e.kind == KIND_PLAN and e.serves == item and e.fires_at > now
            for e in self.owned
        ):
            return STATUS_PROGRAMMED
        return STATUS_IN_FORCE

    def _ended(self, item: str) -> bool:
        """Whether a segment had begun by the last step and a later one has.

        Merged segments count with the first of their run.
        """
        now = self.last_step
        if now is None:
            return False
        anchor = self._anchor(now)
        for segment, _state, _merged in self._timeline():
            if segment.id == item:
                return (
                    segment.start <= now
                    and anchor is not None
                    and anchor[0].id != item
                )
        return False

    def _live_status(
        self, item: str, status: str, reason: str | None
    ) -> tuple[str, str | None]:
        """A segment's status with live write and read-back failures.

        A failure stands while the segment waits inside the near-term lead,
        and once a later segment has started: the heater never took its
        state.
        """
        if item in self.failed and status in (
            STATUS_SCHEDULED,
            STATUS_PENDING,
            STATUS_IN_FORCE,
            STATUS_ENDED,
        ):
            return STATUS_FAILED, self.failed[item]
        if status in (STATUS_IN_FORCE, STATUS_ENDED) and item in self.readback:
            found = self.readback[item]
            if found == REASON_NOT_APPLIED:
                return STATUS_FAILED, found
            if status == STATUS_IN_FORCE:
                return status, found
        return status, reason

    def ack(self, intent_id: str | None) -> Ack:
        """The acknowledgement of the plan in force."""
        now = self.last_step
        if self.plan is None or now is None:
            return Ack(intent_id=intent_id, state="none")
        owned = set(self.owned)
        anchor = self._anchor(now)
        segments = tuple(
            self._segment_ack(segment, merged, now, owned, anchor)
            for segment, _state, merged in self._timeline()
        )
        return Ack(
            intent_id=intent_id,
            state=self._ack_state([s.status for s in segments]),
            segments=segments,
        )

    def _segment_ack(
        self,
        segment: Segment,
        merged: bool,
        now: datetime,
        owned: set[OwnedEntry],
        anchor: tuple[Segment, State] | None,
    ) -> ItemAck:
        """One segment's acknowledgement: its status, reason and timing."""
        info = self._info.get(segment.id, _SegmentInfo(False))
        fires_at = info.fires_at
        if fires_at is None:
            # A segment put in force by a near-term entry.
            fires_at = next(
                (
                    e.fires_at
                    for e in (*self.owned, *self.extra)
                    if e.kind == KIND_NEAR_TERM and e.serves == segment.id
                ),
                None,
            )
        # Not one whose entry a person deleted (section 5.10).
        in_force = (
            anchor is not None
            and anchor[0].id == segment.id
            and segment.id not in self.removed_segments
        )
        detail: dict[str, Any] = {
            "fires_at": fires_at.isoformat() if fires_at else None,
            "in_force": in_force,
        }
        reason = info.reason
        status: str
        if segment.id in self.removed_segments:
            status = STATUS_REMOVED
        elif merged:
            status = STATUS_MERGED
        elif segment.start <= now:
            # Begun, and not the plan's segment in force: a later one
            # has started.
            if not in_force:
                status = STATUS_ENDED
            elif self.shadow:
                status = STATUS_SHADOW
            else:
                status = self._begun_status(segment.id, now)
        elif info.candidate:
            programmed = any(
                e.kind == KIND_PLAN and e.serves == segment.id for e in owned
            )
            if self.shadow:
                status = STATUS_SHADOW
            else:
                status = STATUS_PROGRAMMED if programmed else STATUS_PENDING
        else:
            status = STATUS_SCHEDULED
        if not self.shadow:
            status, reason = self._live_status(segment.id, status, reason)
        return ItemAck(
            id=segment.id,
            status=status,
            reason=reason,
            warnings=info.warnings,
            extra=segment.extra,
            detail=detail,
        )

    def _ack_state(self, statuses: list[str]) -> str:
        """The plan's state from its segments' statuses."""
        if self.shadow:
            return STATE_SHADOW
        if STATUS_PENDING in statuses or any(
            e in self.owned for e in self._withdrawing
        ):
            # Or entries the plan wants off the heater are still on it.
            return STATE_PENDING
        if STATUS_REMOVED in statuses or STATUS_FAILED in statuses:
            return STATE_PARTLY_PROGRAMMED
        return STATE_PROGRAMMED
