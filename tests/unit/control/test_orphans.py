"""The feature's own entries, recognised when its record of them is lost.

Issue #312: a plan entry the feature wrote, then lost track of, was kept as
`foreign` (section 6.8) and fired every week. The feature now keeps a
ledger of every entry it sends, apart from the rest of its state and across
restarts, until a confirmed write shows the entry gone. An entry of the
ledger found on the heater, and not tracked, is an orphan: it is removed at
the next list write. Entries anything else wrote are still kept.
"""

from __future__ import annotations

import copy
import json
from datetime import timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.util import dt as dt_util
from jsonschema import Draft202012Validator

from custom_components.nwp500.control.engine import WRITE_CLEANUP, Planner
from custom_components.nwp500.control.entries import (
    KIND_NEAR_TERM,
    KIND_PLAN,
    OwnedEntry,
)
from custom_components.nwp500.control.intent import parse_plan
from custom_components.nwp500.control.sensor import ControlLastWriteSensor
from custom_components.nwp500.control.store import storage_key

from . import test_live
from .conftest import make_document, segment
from .test_device import MAC, _publish
from .test_engine import (
    NOW,
    SCHEMA,
    TZ,
    give,
    minutes,
    obs,
    planner_with,
)
from .test_live import FOREIGN_ENTRY, OWNER_ENTRY, OWNER_LIST, _two_segments

live_gate = test_live.live_gate
live_factory = test_live.live_factory

# The entry of issue #312: Sunday 20:50, heat pump at raw 122 (141.8 degF).
ORPHAN = {
    "enable": 2,
    "week": 128,
    "hour": 20,
    "min": 50,
    "mode": 1,
    "param": 122,
}


def _replacement(now, **kwargs) -> dict[str, Any]:
    """A newer plan that no longer wants the first plan's `later` entry."""
    return make_document(
        now,
        [
            segment(now, "now", -5, mode="heat_pump", setpoint_f=140),
            segment(now, "later", 150, setpoint_f=125),
        ],
        intent_id="i-2",
        issued_at=now + timedelta(minutes=1),
        **kwargs,
    )


def _record(hass_storage: dict) -> dict[str, Any]:
    return hass_storage[storage_key("entry1")]["data"]["devices"][MAC]


def _foreign(control) -> list[dict[str, Any]]:
    """The entries the program reports as not the feature's."""
    return [
        {k: v for k, v in e.items() if k != "owner"}
        for e in control.program_details()["entries"]
        if e["owner"] == "foreign"
    ]


class TestRestartBetweenWriteAndCleanup:
    """Acceptance: a restart between the write and the cleanup."""

    @pytest.mark.asyncio
    async def test_a_stale_first_read_after_a_restart(
        self, hass, live_factory, now
    ):
        _publish(hass, _two_segments(now))
        heater, control = await live_factory()
        later = next(e for e in control.planner.owned if e.serves == "later")
        assert later.as_entry() in heater.schedule["reservation"]
        await control.async_stop()

        # After the restart the first list the coordinator holds is a reply
        # to a read made before the write: it lacks the plan's entries.
        heater.coordinator.reservation_schedules[MAC] = copy.deepcopy(
            OWNER_LIST
        )
        _, again = await live_factory(reuse=True)
        _publish(hass, _replacement(now))
        await hass.async_block_till_done()

        assert later.as_entry() not in heater.schedule["reservation"]
        assert _foreign(again) == [OWNER_ENTRY]

    @pytest.mark.asyncio
    async def test_unreadable_stored_state_after_a_restart(
        self, hass, hass_storage, live_factory, now
    ):
        _publish(hass, _two_segments(now))
        heater, control = await live_factory()
        later = next(e for e in control.planner.owned if e.serves == "later")
        await control.async_stop()

        # The planner's stored state does not load (an earlier format, a
        # damaged file): the planner starts with no record of its entries.
        _record(hass_storage)["engine"]["owned"] = [{"unknown": True}]
        _, again = await live_factory(reuse=True)
        _publish(hass, _replacement(now))
        await hass.async_block_till_done()

        assert later.as_entry() not in heater.schedule["reservation"]
        assert _foreign(again) == [OWNER_ENTRY]

    @pytest.mark.asyncio
    async def test_a_superseded_plans_entry_missed_by_one_read(
        self, hass, live_factory, now
    ):
        """The case reported: the plan superseded, the entry never removed."""
        _publish(hass, _two_segments(now))
        heater, control = await live_factory()
        later = next(e for e in control.planner.owned if e.serves == "later")

        # A late reply to an earlier read lands as the new plan arrives.
        heater.coordinator.reservation_schedules[MAC] = copy.deepcopy(
            OWNER_LIST
        )
        _publish(hass, _replacement(now))
        await hass.async_block_till_done()

        assert later.as_entry() not in heater.schedule["reservation"]
        assert _foreign(control) == [OWNER_ENTRY]


def _plan(now, n: int, later_min: int, setpoint_f: int) -> dict[str, Any]:
    return make_document(
        now,
        [
            segment(now, "now", -5, mode="heat_pump", setpoint_f=140),
            segment(now, f"later{n}", later_min, setpoint_f=setpoint_f),
        ],
        intent_id=f"i-{n}",
        issued_at=now + timedelta(minutes=n),
    )


class TestADeletionThatWasNot:
    """An entry reported deleted that is on the heater again is the feature's.

    Review of #312: the ledger keeps a reported entry, so without taking it
    back it would be an orphan, and removed.
    """

    @pytest.mark.asyncio
    async def test_a_stale_read_then_a_fresh_one(self, hass, live_factory, now):
        _publish(hass, _two_segments(now))
        heater, control = await live_factory()
        later = next(e for e in control.planner.owned if e.serves == "later")

        # A late reply to a read made before the write lands in the cache.
        heater.coordinator.reservation_schedules[MAC] = copy.deepcopy(
            OWNER_LIST
        )
        await control._async_evaluate(dt_util.utcnow())
        await hass.async_block_till_done()
        assert "later" in control.planner.removed_segments

        # The next read is of the heater's list as it is.
        await heater.async_read()
        await control._async_evaluate(dt_util.utcnow())
        await hass.async_block_till_done()

        assert later.as_entry() in heater.schedule["reservation"]
        assert later in control.planner.owned
        assert control.planner.removed_segments == set()
        assert not [
            r for r in control.planner.reports.values() if r.segment == "later"
        ]
        assert _foreign(control) == [OWNER_ENTRY]

    @pytest.mark.asyncio
    async def test_a_person_switches_an_entry_off_and_on(
        self, hass, live_factory, now
    ):
        _publish(hass, _two_segments(now))
        heater, control = await live_factory()
        later = next(e for e in control.planner.owned if e.serves == "later")
        mine = later.as_entry()
        off = {**mine, "enable": 1}

        def swap(old, new):
            heater.person_sets(
                {
                    **heater.schedule,
                    "reservation": [
                        new if r == old else r
                        for r in heater.schedule["reservation"]
                    ],
                }
            )

        swap(mine, off)
        await control._async_evaluate(dt_util.utcnow())
        await hass.async_block_till_done()
        assert "later" in control.planner.removed_segments
        swap(off, mine)
        await control._async_evaluate(dt_util.utcnow())
        await hass.async_block_till_done()

        assert mine in heater.schedule["reservation"]
        assert later in control.planner.owned
        assert control.planner.removed_segments == set()

    @pytest.mark.asyncio
    async def test_an_old_plans_entry_seen_again_is_removed(
        self, hass, live_factory, now
    ):
        _publish(hass, _two_segments(now))
        heater, control = await live_factory()
        near = next(
            e for e in control.planner.owned if e.kind == KIND_NEAR_TERM
        )
        # A late reply lacking the plan's entries, as a new plan arrives
        # whose segment in force is the heater's state: it needs no
        # near-term entry.
        heater.coordinator.reservation_schedules[MAC] = copy.deepcopy(
            OWNER_LIST
        )
        await control._async_evaluate(dt_util.utcnow())
        await hass.async_block_till_done()
        _publish(
            hass,
            make_document(
                now,
                [
                    segment(
                        now, "now2", -5, mode="energy_saver", setpoint_f=139.1
                    ),
                    segment(now, "later2", 200, setpoint_f=125),
                ],
                intent_id="i-2",
                issued_at=now + timedelta(minutes=2),
            ),
        )
        await hass.async_block_till_done()
        await heater.async_read()
        await control._async_evaluate(dt_util.utcnow())
        await hass.async_block_till_done()

        assert near.as_entry() not in heater.schedule["reservation"]
        assert near not in control.planner.extra
        assert _foreign(control) == [OWNER_ENTRY]


class TestALateLanding:
    """A write never confirmed lands after a later one was confirmed."""

    @pytest.mark.asyncio
    async def test_its_entries_are_the_features(self, hass, live_factory, now):
        _publish(hass, _two_segments(now))
        heater, control = await live_factory()
        heater.lose = 1
        _publish(hass, _plan(now, 2, 200, 125))
        await hass.async_block_till_done()
        lost = copy.deepcopy(heater.writes[-1])
        assert control.planner.unconfirmed
        control._clear_failures()
        _publish(hass, _plan(now, 3, 300, 120))
        await hass.async_block_till_done()
        assert not control.planner.unconfirmed
        wanted = [e.as_entry() for e in control.planner.owned]
        stray = [
            e
            for e in lost["reservation"]
            if e not in heater.schedule["reservation"]
        ]
        assert stray

        # The lost write, queued, lands now.
        heater.person_sets(lost)
        await control._async_evaluate(dt_util.utcnow())
        await hass.async_block_till_done()

        assert _foreign(control) == [OWNER_ENTRY]
        for entry in stray:
            assert entry not in heater.schedule["reservation"]
        # The landing was not a person's change: the plan in force is
        # programmed again in full.
        for entry in wanted:
            assert entry in heater.schedule["reservation"]
        assert control.planner.removed_segments == set()
        assert not control.planner.reports

    @pytest.mark.asyncio
    async def test_a_retry_of_the_same_list_is_no_landing(
        self, hass, live_factory, now
    ):
        heater, control = await live_factory()
        heater.lose = 1
        # The segment in force is the heater's state: the retry sends the
        # very list the lost write did.
        _publish(
            hass,
            make_document(
                now,
                [
                    segment(
                        now, "now", -5, mode="energy_saver", setpoint_f=139.1
                    ),
                    segment(
                        now, "later", 120, mode="heat_pump", setpoint_f=130
                    ),
                ],
            ),
        )
        await hass.async_block_till_done()
        assert control.planner.unconfirmed
        control._clear_failures()
        await control._async_evaluate(dt_util.utcnow())
        await hass.async_block_till_done()
        assert not control.planner.unconfirmed
        later = next(e for e in control.planner.owned if e.serves == "later")

        # A stale read, then the list as it is: the entry is taken back.
        heater.coordinator.reservation_schedules[MAC] = copy.deepcopy(
            OWNER_LIST
        )
        await control._async_evaluate(dt_util.utcnow())
        await hass.async_block_till_done()
        assert "later" in control.planner.removed_segments
        await heater.async_read()
        await control._async_evaluate(dt_util.utcnow())
        await hass.async_block_till_done()

        assert later.as_entry() in heater.schedule["reservation"]
        assert later in control.planner.owned
        assert control.planner.removed_segments == set()
        assert not control.planner.reports

    @pytest.mark.asyncio
    async def test_a_lost_write_that_is_a_subset_lands(
        self, hass, live_factory, now
    ):
        heater, control = await live_factory()
        first = [
            segment(now, "now", -5, mode="energy_saver", setpoint_f=139.1),
            segment(now, "later", 120, mode="heat_pump", setpoint_f=130),
        ]
        heater.lose = 1
        _publish(hass, make_document(now, first))
        await hass.async_block_till_done()
        lost = copy.deepcopy(heater.writes[-1])
        control._clear_failures()
        # The next plan adds an entry to the lost write's list.
        _publish(
            hass,
            make_document(
                now,
                [
                    *first,
                    segment(
                        now, "later2", 300, mode="heat_pump", setpoint_f=125
                    ),
                ],
                intent_id="i-2",
                issued_at=now + timedelta(minutes=2),
            ),
        )
        await hass.async_block_till_done()
        assert not control.planner.unconfirmed
        added = [
            e
            for e in heater.schedule["reservation"]
            if e not in lost["reservation"]
        ]
        assert added

        heater.person_sets(lost)
        await control._async_evaluate(dt_util.utcnow())
        await hass.async_block_till_done()

        for entry in added:
            assert entry in heater.schedule["reservation"]
        assert control.planner.removed_segments == set()
        assert not control.planner.reports

    @pytest.mark.parametrize("pending", [False, True])
    @pytest.mark.asyncio
    async def test_a_plan_back_on_a_lost_list_is_no_landing(
        self, hass, live_factory, now, pending
    ):
        heater, control = await live_factory()
        both = [
            segment(now, "now", -5, mode="energy_saver", setpoint_f=139.1),
            segment(now, "later", 120, mode="heat_pump", setpoint_f=130),
            segment(now, "later2", 300, mode="heat_pump", setpoint_f=125),
        ]
        heater.lose = 1
        _publish(hass, make_document(now, both))
        await hass.async_block_till_done()
        lost = copy.deepcopy(heater.writes[-1])
        control._clear_failures()
        _publish(
            hass,
            make_document(
                now,
                both[:2],
                intent_id="i-2",
                issued_at=now + timedelta(minutes=2),
            ),
        )
        await hass.async_block_till_done()
        assert not control.planner.unconfirmed
        # The plan after it wants the lost write's very list.
        _publish(
            hass,
            make_document(
                now,
                both,
                intent_id="i-3",
                issued_at=now + timedelta(minutes=3),
            ),
        )
        await hass.async_block_till_done()
        assert sorted(map(str, heater.schedule["reservation"])) == sorted(
            map(str, lost["reservation"])
        )
        later2 = next(e for e in control.planner.owned if e.serves == "later2")
        if pending:
            # A further write is sent and lost: the ledger holds its
            # entries too, though the heater holds the confirmed list.
            heater.lose = 1
            _publish(
                hass,
                make_document(
                    now,
                    [
                        *both,
                        segment(
                            now,
                            "later3",
                            400,
                            mode="heat_pump",
                            setpoint_f=120,
                        ),
                    ],
                    intent_id="i-4",
                    issued_at=now + timedelta(minutes=4),
                ),
            )
            await hass.async_block_till_done()
            assert control.planner.unconfirmed
            heater.lose = 1

        stale = copy.deepcopy(heater.schedule)
        stale["reservation"] = [
            e for e in stale["reservation"] if e != later2.as_entry()
        ]
        heater.coordinator.reservation_schedules[MAC] = stale
        await control._async_evaluate(dt_util.utcnow())
        await hass.async_block_till_done()
        assert "later2" in control.planner.removed_segments
        await heater.async_read()
        await control._async_evaluate(dt_util.utcnow())
        await hass.async_block_till_done()

        assert later2.as_entry() in heater.schedule["reservation"]
        assert later2 in control.planner.owned
        assert control.planner.removed_segments == set()

    def test_they_stay_the_features_for_a_day(self):
        planner = planner_with(shadow=False)
        stray = OwnedEntry(
            KIND_PLAN, "gone", minutes(30), "heat_pump", 122
        ).as_entry()
        planner.late.append((minutes(60), [stray], []))
        on_device = obs(reservations=(stray,))
        assert planner.others(on_device) == []
        planner.step(minutes(61), obs(reservations=()))
        assert planner.late == []
        assert planner.others(on_device) == [stray]


class TestForeignEntriesAreKept:
    """Section 6.8: an entry the feature did not write stays."""

    @pytest.mark.asyncio
    async def test_a_persons_entry_stays_through_a_new_plan_and_a_restart(
        self, hass, live_factory, now
    ):
        _publish(hass, _two_segments(now))
        heater, control = await live_factory()
        # A person adds an entry in the very form the feature writes.
        heater.person_sets(
            {
                **heater.schedule,
                "reservation": [*heater.schedule["reservation"], FOREIGN_ENTRY],
            }
        )
        _publish(hass, _replacement(now))
        await hass.async_block_till_done()
        assert FOREIGN_ENTRY in heater.schedule["reservation"]
        await control.async_stop()

        _, again = await live_factory(reuse=True)
        _publish(
            hass,
            _replacement(
                now,
            )
            | {
                "intent_id": "i-3",
                "issued_at": (now + timedelta(minutes=2)).isoformat(),
            },
        )
        await hass.async_block_till_done()

        assert FOREIGN_ENTRY in heater.schedule["reservation"]
        assert sorted(_foreign(again), key=lambda e: e["week"]) == [
            OWNER_ENTRY,
            FOREIGN_ENTRY,
        ]


class TestUpgrade:
    """Orphans left by a version without the ledger are removed once."""

    @staticmethod
    async def _upgraded(hass, hass_storage, live_factory, now, *extra):
        """A heater taken over by an earlier version, with `extra` on it."""
        _publish(hass, _two_segments(now))
        heater, control = await live_factory()
        await control.async_stop()
        heater.person_sets(
            {
                **heater.schedule,
                "reservation": [*heater.schedule["reservation"], *extra],
            }
        )
        _record(hass_storage).pop("ledger", None)
        return heater

    @pytest.mark.asyncio
    async def test_an_orphan_in_the_features_form_is_removed(
        self, hass, hass_storage, live_factory, now
    ):
        heater = await self._upgraded(
            hass, hass_storage, live_factory, now, ORPHAN
        )
        _, again = await live_factory(reuse=True)
        await hass.async_block_till_done()

        assert ORPHAN not in heater.schedule["reservation"]
        assert OWNER_ENTRY in heater.schedule["reservation"]
        assert again.last_write.reason == WRITE_CLEANUP
        assert list(again.last_write.orphans) == [ORPHAN]
        # The plan's own entries were recognised, not removed.
        assert again.last_write.removed == ()
        assert _foreign(again) == [OWNER_ENTRY]

    @pytest.mark.asyncio
    async def test_entries_not_in_the_features_form_stay(
        self, hass, hass_storage, live_factory, now
    ):
        switched_off = {**ORPHAN, "enable": 1}
        two_days = {**ORPHAN, "week": 128 | 64}
        heater = await self._upgraded(
            hass, hass_storage, live_factory, now, switched_off, two_days
        )
        _, again = await live_factory(reuse=True)
        await hass.async_block_till_done()

        for entry in (OWNER_ENTRY, switched_off, two_days):
            assert entry in heater.schedule["reservation"]

    @pytest.mark.asyncio
    async def test_the_sweep_runs_once(
        self, hass, hass_storage, live_factory, now
    ):
        heater = await self._upgraded(
            hass, hass_storage, live_factory, now, ORPHAN
        )
        _, again = await live_factory(reuse=True)
        await hass.async_block_till_done()
        assert ORPHAN not in heater.schedule["reservation"]
        await again.async_stop()

        # A person's entry added after the upgrade is not swept.
        heater.person_sets(
            {
                **heater.schedule,
                "reservation": [*heater.schedule["reservation"], FOREIGN_ENTRY],
            }
        )
        _, third = await live_factory(reuse=True)
        await hass.async_block_till_done()
        assert FOREIGN_ENTRY in heater.schedule["reservation"]
        assert FOREIGN_ENTRY in _foreign(third)

    @pytest.mark.asyncio
    async def test_no_sweep_on_a_heater_never_taken_over(
        self, hass, hass_storage, live_factory, now
    ):
        # Shadow first: nothing is written, the heater is not taken over.
        schedule = {**OWNER_LIST, "reservation": [OWNER_ENTRY, ORPHAN]}
        heater, shadow = await live_factory(
            schedule=schedule, control_mode="shadow"
        )
        await shadow.async_stop()
        _record(hass_storage).pop("ledger", None)

        _publish(hass, _two_segments(now))
        _, live = await live_factory(reuse=True)
        await hass.async_block_till_done()

        assert ORPHAN in heater.schedule["reservation"]
        assert ORPHAN in _foreign(live)


class TestLedger:
    """The planner's record of what it sent (no Home Assistant)."""

    @staticmethod
    def _fits_the_schema(write) -> None:
        control = MagicMock()
        control.last_write = write
        attributes = ControlLastWriteSensor(
            control, "last_write"
        ).extra_state_attributes
        assert attributes["orphans"] == [dict(e) for e in write.orphans]
        schema = json.loads(SCHEMA.read_text())
        Draft202012Validator(
            {"$defs": schema["$defs"], "$ref": "#/$defs/last_write_attributes"}
        ).validate(attributes)

    @staticmethod
    def _live(segments) -> Planner:
        planner = planner_with(shadow=False)
        give(planner, segments)
        return planner

    def test_sending_records_the_entries_before_confirmation(self):
        planner = Planner(planner_with().capabilities, TZ, shadow=False)
        planner.set_plan(
            parse_plan(
                make_document(
                    NOW,
                    [segment(NOW, "a", 60, mode="heat_pump", setpoint_f=130)],
                )
            ),
            NOW,
            obs(),
        )
        write = planner.step(NOW, obs())
        assert write is not None
        planner.sending(write, "hash")
        assert [e.as_entry() for e in write.added] == planner.ledger

    def test_a_confirmed_write_prunes_what_it_removed(self):
        planner = self._live(
            [segment(NOW, "a", 60, mode="heat_pump", setpoint_f=130)]
        )
        first = list(planner.ledger)
        assert first == [e.as_entry() for e in planner.owned]
        give(
            planner,
            [segment(NOW, "b", 90, mode="heat_pump", setpoint_f=120)],
            now=minutes(1),
            observed=obs(reservations=tuple(first)),
            intent_id="i-2",
        )
        assert planner.ledger == [e.as_entry() for e in planner.owned]
        assert first[0] not in planner.ledger

    def test_an_orphan_is_not_foreign_and_is_removed(self):
        planner = self._live(
            [segment(NOW, "a", 60, mode="heat_pump", setpoint_f=130)]
        )
        # An entry the feature sent for an earlier plan, then lost track of.
        stray = OwnedEntry(
            KIND_PLAN, "gone", minutes(30), "heat_pump", 122
        ).as_entry()
        planner.ledger.append(stray)
        mine = planner.owned[0].as_entry()
        on_device = obs(reservations=(mine, stray, FOREIGN_ENTRY))

        assert planner.others(on_device) == [FOREIGN_ENTRY]
        assert planner.orphans(on_device) == [stray]
        write = planner.step(minutes(1), on_device)
        assert write is not None
        assert write.reason == WRITE_CLEANUP
        assert write.orphans == (stray,)
        self._fits_the_schema(write)
        program = planner.program(on_device, write.result)
        assert stray not in program["reservation"]
        assert FOREIGN_ENTRY in program["reservation"]
        assert mine in program["reservation"]

    def test_an_orphan_the_plan_wants_again_is_kept(self):
        planner = self._live(
            [segment(NOW, "a", 60, mode="heat_pump", setpoint_f=130)]
        )
        lost = planner.owned[0]
        planner.owned = []
        on_device = obs(reservations=(lost.as_entry(),))
        write = planner.step(minutes(1), on_device)
        assert write is not None
        assert write.orphans == ()
        assert lost in write.result
        assert planner.program(on_device, write.result)["reservation"] == [
            lost.as_entry()
        ]

    def test_only_as_many_copies_as_were_sent_are_the_features(self):
        planner = self._live(
            [segment(NOW, "a", 60, mode="heat_pump", setpoint_f=130)]
        )
        mine = planner.owned[0].as_entry()
        # A person added an identical entry: one copy is the feature's.
        on_device = obs(reservations=(mine, mine))
        assert planner.others(on_device) == [mine]
        assert planner.orphans(on_device) == []

    def test_no_orphans_in_shadow(self):
        planner = planner_with(
            [segment(NOW, "a", 60, mode="heat_pump", setpoint_f=130)]
        )
        planner.ledger.append(FOREIGN_ENTRY)
        assert planner.orphans(obs(reservations=(FOREIGN_ENTRY,))) == []

    def test_an_orphan_write_waits_for_nothing_but_keeps_read_backs(self):
        planner = self._live(
            [segment(NOW, "a", 60, mode="heat_pump", setpoint_f=130)]
        )
        fired = planner.owned[0]
        stray = OwnedEntry(
            KIND_PLAN, "gone", minutes(30), "heat_pump", 122
        ).as_entry()
        planner.ledger.append(stray)
        # Just after `a` fired: its read-back is still to be made.
        when = minutes(61.2)
        on_device = obs(
            reservations=(fired.as_entry(), stray),
            status_at=when,
            mode="heat_pump",
            setpoint_raw=fired.setpoint_raw,
        )
        write = planner.step(when, on_device)
        assert write is not None
        assert write.orphans == (stray,)
        assert fired in write.result
        assert write.removed == ()

    def test_the_ledger_survives_a_restart(self):
        planner = self._live(
            [segment(NOW, "a", 60, mode="heat_pump", setpoint_f=130)]
        )
        planner.sweep_due = True
        planner.late.append((minutes(90), [FOREIGN_ENTRY], ["hash"]))
        planner.deleted.append(planner.owned[0])
        copy_ = Planner(planner.capabilities, TZ, shadow=False)
        copy_.load_ledger(planner.ledger_document())
        assert copy_.ledger == planner.ledger
        assert copy_.confirmed == planner.confirmed != []
        assert copy_.sweep_due is True
        assert copy_.late == planner.late
        assert copy_.deleted == planner.deleted
