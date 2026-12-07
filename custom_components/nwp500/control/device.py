"""The controller for one heater: intake, the planner's clock, and storage.

Spec sections 2, 3, 5 and 6 of issue #158. The planning is in `engine.py`;
this module feeds it what the device reports, keeps time for it, commits the
writes it asks for, and persists what it must remember across a restart.

In shadow each write the planner asks for is committed as simulated and
never sent. In live (delivery step 5) every write goes through one
`ListWriter`: the list is read first, written whole, and committed only once
the device holds it (section 5.4). Live is gated by `CONTROL_LIVE_AVAILABLE`;
without it, it runs as shadow.
"""

import asyncio
import logging
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CALLBACK_TYPE, Event, callback
from homeassistant.helpers.event import (
    EventStateChangedData,
    async_track_point_in_utc_time,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util

from ..const import (
    CONF_CONTROL_INTENT_ENTITY,
    CONF_SCAN_INTERVAL,
    CONTROL_LIVE_AVAILABLE,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    control_follows_plan,
)
from ..vocabulary import (
    CONF_CONTROL_MODE,
    CONTROL_MODE_DISABLED,
    CONTROL_MODE_LIVE,
    CONTROL_MODE_SHADOW,
    DEFAULT_CONTROL_MODE,
)
from .capabilities import (
    WAKE_AFTER,
    Capabilities,
    build_capabilities,
    setpoint_range,
)
from .commands import Commands
from .engine import Planner, Report, State, Write
from .entries import schedule_hash
from .evaluate import Ack, check_plan, rejected_ack
from .intent import (
    REASON_SUPERSEDED,
    IntentRejected,
    Plan,
    document_from_attributes,
    parse_plan,
)
from .observed import Observed, observe
from .writer import CoordinatorWriter, ListWriter

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from nwp500 import Device  # type: ignore[attr-defined]

    from ..coordinator import NWP500ConfigEntry, NWP500DataUpdateCoordinator
    from .store import ControlStore

_LOGGER = logging.getLogger(__name__)

# The heartbeat entity must move at least every 15 minutes (spec section
# 5.12). Ticking at a third of that leaves room for a missed tick.
HEARTBEAT_INTERVAL = timedelta(minutes=5)


# An unconfirmed live write is retried once after this (section 5.4).
WRITE_RETRY = timedelta(seconds=60)
# After the retry fails too, writing waits this long before trying again.
WRITE_PAUSE = timedelta(minutes=15)


def _same_plan(document: Mapping[str, Any], plan: Plan) -> bool:
    """Whether a document is `plan`: the same id, issued at the same time.

    A plan is identified by both (section 6.5): a newer document may reuse
    the id.
    """
    issued = document.get("issued_at")
    issued_at = (
        dt_util.parse_datetime(issued) if isinstance(issued, str) else None
    )
    return (
        document.get("intent_id") == plan.intent_id
        and issued_at is not None
        and issued_at == plan.issued_at
    )


def live_writes(options: Mapping[str, Any]) -> bool:
    """Whether these options write the list to the heater.

    Live, with the gate open. Anything else writes nothing.
    """
    return CONTROL_LIVE_AVAILABLE and control_follows_plan(options)


class DeviceControl:
    """External control of one heater."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: NWP500ConfigEntry,
        coordinator: NWP500DataUpdateCoordinator,
        mac_address: str,
        device: Device,
        store: ControlStore,
        writer: ListWriter | None = None,
    ) -> None:
        """Bind to a device. Nothing listens until `async_start`."""
        self.hass = hass
        self.entry = entry
        self.coordinator = coordinator
        self.mac_address = mac_address
        self.device = device
        self.store = store
        self.writer: ListWriter = writer or CoordinatorWriter(
            coordinator, mac_address
        )

        options = entry.options
        mode = str(options.get(CONF_CONTROL_MODE, DEFAULT_CONTROL_MODE))
        if mode == CONTROL_MODE_LIVE and not CONTROL_LIVE_AVAILABLE:
            # Nothing can select it yet; an options file edited by hand is
            # run in shadow rather than trusted to write.
            _LOGGER.warning(
                "External control: live mode is switched off in this build "
                "(CONTROL_LIVE_AVAILABLE); running in shadow"
            )
            mode = CONTROL_MODE_SHADOW
        elif mode == CONTROL_MODE_LIVE and not control_follows_plan(options):
            # An earlier version's live with its segments switch off wrote
            # nothing; the declaration says what runs.
            mode = CONTROL_MODE_SHADOW
        self.mode = mode
        self.writes = live_writes(options)
        self.intent_entity_id: str | None = options.get(
            CONF_CONTROL_INTENT_ENTITY
        )
        poll = int(options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))

        self.plan: Plan | None = None
        self.received_at: datetime | None = None
        self.heartbeat: datetime | None = None
        # When this controller started: the entry's setup or reload.
        self.started_at: datetime | None = None
        self._rejected: Ack | None = None
        # Documents are numbered as they arrive, so that accepting one that
        # waited clears only a rejection of an earlier document.
        self._received = 0
        self._rejected_at = 0
        self._device_hash: str | None = None
        self._device_hash_seen_at: datetime | None = None
        self._feature_version = "unknown"

        self.planner = Planner(
            build_capabilities(
                self._effective_options(),
                feature_version=self._feature_version,
            ),
            dt_util.get_default_time_zone(),
            shadow=not self.writes,
            explain_window=timedelta(seconds=poll + 60),
        )
        # The heater has a poll and a minute to report a command's setting.
        self.commands = Commands(timedelta(seconds=poll + 60))

        self._listeners: list[CALLBACK_TYPE] = []
        self._unsubscribe: list[CALLBACK_TYPE] = []
        self._cancel_event: CALLBACK_TYPE | None = None
        # One evaluation at a time: a live write awaits the device, and
        # changes arriving meanwhile are folded into the next pass.
        self._lock = asyncio.Lock()
        self._again = False
        self._failures = 0
        self._paused_until: datetime | None = None
        self._cancel_retry: CALLBACK_TYPE | None = None
        # Stopped: no pass runs and no timer is armed.
        self._stopped = False
        # Starting live on a heater that holds nothing of the feature's: the
        # stored plan is adopted as new, since nothing of it is in force.
        self._going_live = False

    # -- lifecycle ---------------------------------------------------------

    async def async_start(self) -> None:
        """Restore state, adopt the plan, and start listening."""
        self._feature_version = await self._async_feature_version()
        now = dt_util.utcnow()
        self.heartbeat = now
        self.started_at = now
        if engine_state := self.store.stored_engine(self.mac_address):
            try:
                self.planner.load_document(engine_state)
            except KeyError, TypeError, ValueError:
                # State from an earlier version of the feature.
                if self.store.took_over(self.mac_address):
                    _LOGGER.error(
                        "Unreadable stored control state for %s while the "
                        "heater may hold the feature's entries. Its ledger "
                        "still names them: those the plan does not want are "
                        "removed at the next write",
                        self.mac_address,
                    )
                else:
                    _LOGGER.info(
                        "Discarding unreadable stored control state for %s",
                        self.mac_address,
                    )
                self.planner = Planner(
                    self.planner.capabilities,
                    self.planner.tz,
                    shadow=not self.writes,
                    explain_window=self.planner.explain_window,
                )
        self._load_ledger()
        try:
            self.commands.load_document(
                self.store.stored_commands(self.mac_address)
            )
        except KeyError, TypeError, ValueError:
            # From an earlier version; a command is then applied again.
            _LOGGER.info(
                "Discarding unreadable stored commands for %s",
                self.mac_address,
            )
        if self.writes and not self.holds_device:
            # Going live on a heater that holds nothing of the feature's:
            # whatever the stored state says it owns was simulated.
            self.planner.forget_simulated()
            self._going_live = True
        observed = self.observe()

        # Stopped: no plan is adopted and nothing is written.
        if self.mode != CONTROL_MODE_DISABLED:
            if self.intent_entity_id:
                self._unsubscribe.append(
                    async_track_state_change_event(
                        self.hass,
                        [self.intent_entity_id],
                        self._on_intent_event,
                    )
                )
            await self._async_adopt_initial(now, observed)

        self._unsubscribe.append(
            async_track_time_interval(
                self.hass, self._on_heartbeat, HEARTBEAT_INTERVAL
            )
        )
        self._unsubscribe.append(
            self.coordinator.async_add_listener(self._on_coordinator_update)
        )
        await self._async_evaluate(now)

    def _load_ledger(self) -> None:
        """Restore the record of every entry the feature has sent (#312).

        It is stored apart from the planner's state, so it survives that
        state not loading. A store without one is from an earlier version:
        the ledger is rebuilt from the planner's records, and on a heater
        the feature took over, the first live read of the list sweeps the
        entries in the feature's form it can no longer place (reference
        section 6.10).
        """
        stored = self.store.stored_ledger(self.mac_address)
        if stored is not None:
            try:
                self.planner.load_ledger(stored)
            except AttributeError, TypeError, ValueError:
                _LOGGER.warning(
                    "Unreadable stored ledger for %s; sweeping the list once",
                    self.mac_address,
                )
                self.planner.ledger = []
                self.planner.sweep_due = self.holds_device
            return
        if self.holds_device:
            self.planner.seed_ledger()
            self.planner.sweep_due = True

    async def async_stop(self) -> None:
        """Stop listening. Writes nothing (spec section 6.4).

        A pass already writing is waited for, so its outcome is recorded
        before a new controller reads the same store, and no timer is armed
        after the stop.
        """
        self._stopped = True
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        self._unsubscribe.clear()
        self._cancel_timers()
        async with self._lock:
            pass
        self._cancel_timers()

    def _cancel_timers(self) -> None:
        if self._cancel_event is not None:
            self._cancel_event()
            self._cancel_event = None
        self._cancel_retry_timer()

    def _cancel_retry_timer(self) -> None:
        if self._cancel_retry is not None:
            self._cancel_retry()
            self._cancel_retry = None

    async def _async_feature_version(self) -> str:
        try:
            integration = await async_get_integration(self.hass, DOMAIN)
        except Exception:  # noqa: BLE001 - the version is informational
            return "unknown"
        return str(integration.version or "unknown")

    @property
    def holds_device(self) -> bool:
        """Whether the heater may hold the feature's list.

        The store's flag is set before any live write is sent, since a write
        can land without being confirmed; the planner's once one is.
        """
        return self.planner.took_over or self.store.took_over(self.mac_address)

    @property
    def capabilities(self) -> Capabilities:
        """The current declaration."""
        capabilities = self._build_capabilities()
        self.planner.capabilities = capabilities
        return capabilities

    def _effective_options(self) -> dict[str, Any]:
        """The options, with the mode that is actually running.

        A hand-edited `live` runs as shadow, and the declaration must say
        so: a consumer reading `live` would believe writes reach the heater.
        """
        return {**self.entry.options, CONF_CONTROL_MODE: self.mode}

    def _setpoint_range(self) -> tuple[int, int] | None:
        """The heater's setpoint range, raw half-degrees Celsius.

        None until its features are read.
        """
        return setpoint_range(
            self.coordinator.device_features.get(self.mac_address)
        )

    def _build_capabilities(self) -> Capabilities:
        capabilities = build_capabilities(
            self._effective_options(),
            feature_version=self._feature_version,
            setpoint_range=self._setpoint_range(),
        )
        observed = self.observe()
        if observed.reservations is None:
            return capabilities
        in_use = len(self.planner.program(observed)["reservation"])
        return replace(
            capabilities,
            entries_available=max(
                capabilities.entry_limit - in_use - capabilities.entry_reserve,
                0,
            ),
        )

    @property
    def ack(self) -> Ack:
        """The plan in force's ack, with any document rejected since.

        A rejected document leaves the plan in force, so its statuses stay
        on show, and the rejection is reported beside them (section 4.2).
        With no plan in force, the rejection is the ack.
        """
        if self.plan is None:
            if self._rejected is None:
                return self.planner.ack(None)
            return replace(self._rejected, rejection=self._rejected)
        ack = replace(
            self.planner.ack(self.plan.intent_id),
            commands=self.commands.ack(),
        )
        if self._rejected is None:
            return ack
        return replace(ack, rejection=self._rejected)

    @property
    def wanted(self) -> State | None:
        """The state the plan puts the heater in now."""
        return self.planner.wanted_state(dt_util.utcnow())

    @property
    def last_write(self) -> Write | None:
        """The last list write, sent or simulated."""
        return self.planner.last_write

    @property
    def reports(self) -> dict[str, Report]:
        """People's changes being reported."""
        return self.planner.reports

    def program_details(self) -> dict[str, Any]:
        """The program list, its hash, and the device's hash.

        The program holds every entry on the device that is not the
        feature's, so it is not known until the device's list has been
        read: before that first read after a start, `hash`, `entry_count`
        and `entries` are None (section 4.2). The coordinator's copy of the
        list starts empty at every start, and the read at setup is
        best-effort, so a device that does not answer it leaves the list
        unread until the periodic refresh.
        """
        observed = self.observe()
        if observed.reservations is None:
            return {
                "hash": None,
                "entry_count": None,
                "entries": None,
                "device_hash": self._device_hash,
                "read_at": self._device_hash_seen_at,
            }
        program = self.planner.program(observed)
        entries: list[dict[str, Any]] = []
        for entry in self.planner.others(observed):
            # Every entry the feature does not own is kept as read.
            entries.append({**entry, "owner": "foreign"})
        for owned in self.planner.owned:
            # The device's own keys win: `mode` is the device's mode id here,
            # as in every other entry of this list, with the name in
            # `mode_name`.
            entries.append(
                {
                    **owned.as_attributes(),
                    **owned.as_entry(),
                    "mode_name": owned.mode,
                }
            )
        return {
            "hash": schedule_hash(program),
            "entry_count": len(program["reservation"]),
            "entries": entries,
            "device_hash": self._device_hash,
            "read_at": self._device_hash_seen_at,
        }

    @callback
    def async_add_listener(self, listener: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Call `listener` whenever the reported state changes."""
        self._listeners.append(listener)

        @callback
        def remove() -> None:
            self._listeners.remove(listener)

        return remove

    @callback
    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    # -- observation -------------------------------------------------------

    def observe(self) -> Observed:
        """A snapshot of what the device reports now."""
        device_data = self.coordinator.data.get(self.mac_address) or {}
        return observe(
            device_data.get("status"),
            self.coordinator.reservation_schedules.get(self.mac_address),
            status_at=device_data.get("last_update"),
        )

    def _track_device_hash(self, observed: Observed, now: datetime) -> None:
        schedule = observed.schedule
        device_hash = schedule_hash(schedule) if schedule is not None else None
        if device_hash != self._device_hash:
            self._device_hash = device_hash
            self._device_hash_seen_at = now

    # -- evaluation --------------------------------------------------------

    async def _async_evaluate(self, now: datetime) -> None:
        """One planning pass, the write it needs, and persistence.

        Passes do not overlap. One asked for while another runs is folded
        into a further pass right after it (section 5.4, coalesced).
        """
        if self._stopped:
            return
        if self._lock.locked():
            self._again = True
            return
        async with self._lock:
            while not self._stopped:
                self._again = False
                await self._async_evaluate_once(now)
                if not self._again:
                    break
                now = dt_util.utcnow()

    async def _async_evaluate_once(self, now: datetime) -> None:
        observed = self.observe()
        self._track_device_hash(observed, now)
        self.planner.capabilities = self._build_capabilities()
        if self.mode != CONTROL_MODE_DISABLED:
            write = self.planner.step(now, observed)
            if write is not None and write.simulated:
                if self.holds_device:
                    # The heater holds the feature's real entries: a
                    # simulated write must not replace the record of them,
                    # or going live again could not recognise them.
                    _LOGGER.debug(
                        "Not simulating over the live entries on %s",
                        self.mac_address,
                    )
                else:
                    self._commit(write)
            elif write is not None:
                await self._async_write_live(now)
                self._track_device_hash(self.observe(), now)
            # After the list: a plan's commands follow its entries (3.7).
            await self._async_apply_commands(now)
        if self.planner.took_over:
            await self.store.async_set_took_over(self.mac_address, True)
        if not self._stopped:
            self._schedule_next_event()
        await self._async_persist()
        self._notify()

    async def _async_apply_commands(self, now: datetime) -> None:
        """Read sent commands back, then send those not yet sent, in order.

        All are sent as fast as the library takes them, then one status
        request reads them back; each status is what the heater then
        reports. In shadow nothing is sent: each is reported `shadow`.
        """
        self.commands.check(now, self.observe())
        if not self.writes:
            return
        sent = False
        for command in self.commands.to_send():
            # Recorded as sent first, so a restart does not send it again.
            self.commands.sending(command, dt_util.utcnow())
            await self._async_persist()
            try:
                await self.writer.async_send_command(command)
            except Exception as err:  # noqa: BLE001 - reported on the ack
                _LOGGER.warning(
                    "The %s command %s to %s failed: %s",
                    command.command,
                    command.id,
                    self.mac_address,
                    err,
                )
                self.commands.failed(command, str(err) or type(err).__name__)
                continue
            sent = True
        if sent:
            await self.writer.async_request_status()
            self.commands.check(dt_util.utcnow(), self.observe())

    async def _async_fresh_read(self) -> dict[str, Any] | None:
        try:
            return await self.writer.async_read()
        except Exception as err:  # noqa: BLE001 - a failed read is reported
            _LOGGER.warning(
                "Reading the reservation list of %s failed: %s",
                self.mac_address,
                err,
            )
            return None

    async def _async_write_list(
        self, schedule: dict[str, Any], observed: Observed
    ) -> bool:
        """Write the whole list; True once the device holds it."""
        current = observed.schedule
        if current is not None and schedule_hash(current) == schedule_hash(
            schedule
        ):
            return True
        try:
            read = await self.writer.async_write(schedule)
        except Exception as err:  # noqa: BLE001 - an unconfirmed write
            _LOGGER.warning(
                "Writing the reservation list of %s failed: %s",
                self.mac_address,
                err,
            )
            return False
        return read is not None and schedule_hash(read) == schedule_hash(
            schedule
        )

    async def _async_write_live(self, now: datetime) -> None:
        """Read first, plan on what was read, write, and confirm (5.4).

        The heater's list is held from the read through the write, so a
        reservation service cannot change it in between.
        """
        if self._paused_until is not None and now < self._paused_until:
            return
        async with self.writer.locked():
            fresh = await self._async_fresh_read()
            observed = self.observe()
            write = self.planner.step(now, observed)
            if write is None:
                if fresh is not None and not self.planner.unconfirmed:
                    # The list read is what the plan wants, an earlier
                    # unconfirmed write included: nothing is failing.
                    self._clear_failures()
                return
            schedule = self.planner.program(observed, write.result)
            confirmed = False
            sent = False
            if fresh is not None:
                current = observed.schedule
                if current is None or schedule_hash(current) != schedule_hash(
                    schedule
                ):
                    # From here the heater may hold the feature's list,
                    # confirmed or not: kept before it is sent.
                    self.planner.sending(write, schedule_hash(schedule))
                    await self._async_persist()
                    await self.store.async_set_took_over(self.mac_address, True)
                    sent = True
                confirmed = await self._async_write_list(schedule, observed)
        if confirmed:
            self._clear_failures()
            self._commit(
                replace(write, simulated=False, confirmed=True),
                confirmed_at=dt_util.utcnow(),
            )
            return
        self._failures += 1
        final = self._failures >= 2
        retry_at = now + (WRITE_PAUSE if final else WRITE_RETRY)
        if final:
            self._failures = 0
        self.planner.reject(
            write,
            now,
            retry_at=retry_at,
            final=final,
            written_hash=schedule_hash(schedule) if fresh is not None else None,
            sent=sent,
        )
        self._paused_until = retry_at
        self.planner.hold_until = retry_at
        _LOGGER.warning(
            "The %s write to %s was not confirmed; %s at %s",
            write.reason,
            self.mac_address,
            "writing pauses until" if final else "retrying",
            retry_at.isoformat(),
        )
        self._cancel_retry_timer()
        if self._stopped:
            return
        self._cancel_retry = async_track_point_in_utc_time(
            self.hass, self._on_retry, retry_at
        )

    def _clear_failures(self) -> None:
        """No write is failing: the next lost one is retried (5.4)."""
        self._failures = 0
        self._paused_until = None
        self.planner.hold_until = None
        self._cancel_retry_timer()

    async def _on_retry(self, now: datetime) -> None:
        self._cancel_retry = None
        await self._async_evaluate(now)

    def _commit(
        self, write: Write, *, confirmed_at: datetime | None = None
    ) -> None:
        """Commit a write: simulated in shadow, confirmed in live."""
        self.planner.commit(write, confirmed_at=confirmed_at)
        _LOGGER.debug(
            "%s write for %s (%s): +%d -%d entries",
            "Simulated" if write.simulated else "Confirmed",
            self.mac_address,
            write.reason,
            len(write.added),
            len(write.removed),
        )

    async def _async_persist(self) -> None:
        await self.store.async_set_engine(
            self.mac_address, self.planner.as_document()
        )
        ledger = self.planner.ledger_document()
        await self.store.async_set_ledger(
            self.mac_address,
            {"entries": ledger["entries"], "sweep": ledger["sweep"]},
        )
        await self.store.async_set_commands(
            self.mac_address, self.commands.as_document()
        )

    @callback
    def _on_coordinator_update(self) -> None:
        self.hass.async_create_task(self._async_evaluate(dt_util.utcnow()))

    def _schedule_next_event(self) -> None:
        """Wake at the next moment the plan changes on its own."""
        if self._cancel_event is not None:
            self._cancel_event()
            self._cancel_event = None
        times = [
            t
            for t in (self.planner.next_event_at, self.commands.next_deadline)
            if t is not None
        ]
        when = min(times, default=None)
        if when is None or self.mode == CONTROL_MODE_DISABLED:
            return
        self._cancel_event = async_track_point_in_utc_time(
            self.hass, self._on_planned_event, when + WAKE_AFTER
        )

    async def _on_planned_event(self, now: datetime) -> None:
        self._cancel_event = None
        await self._async_evaluate(now)

    async def _on_heartbeat(self, now: datetime) -> None:
        self.heartbeat = now
        await self._async_evaluate(now)

    # -- intake ------------------------------------------------------------

    def _parse(self, document: Mapping[str, Any]) -> Plan:
        """Parse and check a document; raises `IntentRejected`."""
        plan = parse_plan(document)
        check_plan(plan, self._setpoint_range())
        return plan

    async def _async_adopt_initial(
        self, now: datetime, observed: Observed
    ) -> None:
        """Take the newer of the stored plan and the entity's document."""
        stored = self.store.stored_intent(self.mac_address)
        stored_plan: Plan | None = None
        unusable = False
        source = stored.get("source") if stored is not None else None
        other_source = stored is not None and source not in (
            None,
            self.intent_entity_id,
        )
        if other_source:
            # The plan entity has changed: a plan from another entity is not
            # one the feature was pointed at. Its entries are withdrawn
            # unless the new entity's plan wants them.
            _LOGGER.info(
                "Stored plan for %s came from %s, not %s; not restoring it",
                self.mac_address,
                source,
                self.intent_entity_id,
            )
            await self.store.async_clear_intent(self.mac_address)
            stored = None
        if stored is not None:
            try:
                stored_plan = self._parse(stored["document"])
            except IntentRejected as err:
                _LOGGER.info(
                    "Stored plan for %s is no longer usable (%s); dropping it",
                    self.mac_address,
                    err.reason,
                )
                await self.store.async_clear_intent(self.mac_address)
                unusable = True

        entity_document: dict[str, Any] | None = None
        state = self.hass.states.get(self.intent_entity_id or "")
        if state is not None and state.state not in (
            STATE_UNKNOWN,
            STATE_UNAVAILABLE,
        ):
            entity_document = document_from_attributes(state.attributes)

        if stored_plan is not None and stored is not None:
            received_at = dt_util.parse_datetime(stored["received_at"]) or now
            self._adopt(
                stored_plan,
                received_at,
                now,
                observed,
                restoring=not self._going_live,
                stored=True,
            )
        if entity_document is not None and (
            stored_plan is None or not _same_plan(entity_document, stored_plan)
        ):
            # A newer document published while HA was down, or the
            # entity's plan when none was stored (section 6.5).
            await self.async_receive(entity_document, now)
        if (other_source or unusable) and self.plan is None:
            # No plan to restore: its entries, near-term ones included, are
            # withdrawn (section 6.5.2).
            self.planner.withdraw_plan()

    @callback
    def _on_intent_event(self, event: Event[EventStateChangedData]) -> None:
        new_state = event.data["new_state"]
        if new_state is None or new_state.state in (
            STATE_UNKNOWN,
            STATE_UNAVAILABLE,
        ):
            # The source went away. The plan in force stays in force.
            return
        # Attributes count too: a source may write a new state before its
        # document. The plan in force received again changes nothing.
        document = document_from_attributes(new_state.attributes)
        self.hass.async_create_task(
            self.async_receive(document, dt_util.utcnow())
        )

    async def async_receive(
        self, document: Mapping[str, Any], now: datetime
    ) -> bool:
        """Validate a document and, if accepted, make it the plan."""
        raw_id = document.get("intent_id")
        intent_id = raw_id if isinstance(raw_id, str) else None
        self._received += 1
        number = self._received
        try:
            plan = self._parse(document)
            if self.plan is not None and plan.issued_at < self.plan.issued_at:
                raise IntentRejected(
                    REASON_SUPERSEDED,
                    f"issued_at {plan.issued_at.isoformat()} is earlier than "
                    f"the plan in force ({self.plan.intent_id})",
                )
        except IntentRejected as err:
            _LOGGER.warning(
                "Plan %s for %s rejected: %s",
                intent_id or "<no id>",
                self.mac_address,
                err,
            )
            self._reject(
                number, rejected_ack(intent_id, err.reason, err.detail)
            )
            return False

        # Not while a pass is writing: that write was planned on the plan
        # before, and is committed or rejected against it.
        async with self._lock:
            if self._stopped:
                return False
            if (
                self.plan is not None
                and plan.intent_id == self.plan.intent_id
                and plan.issued_at == self.plan.issued_at
            ):
                # The plan in force, received again (the source dropped out
                # and came back). Adopting it again would undo nothing
                # useful and could restore what a person removed.
                self._accept(number)
                return True
            if self.plan is not None and plan.issued_at < self.plan.issued_at:
                # Another document was adopted while this one waited.
                _LOGGER.warning(
                    "Plan %s for %s rejected: superseded while waiting",
                    intent_id or "<no id>",
                    self.mac_address,
                )
                self._reject(
                    number,
                    rejected_ack(
                        intent_id, REASON_SUPERSEDED, "superseded while waiting"
                    ),
                )
                return False
            now = max(now, dt_util.utcnow())
            self._adopt(plan, now, now, self.observe())
            self._accept(number)
            await self.store.async_set_intent(
                self.mac_address,
                plan.as_document(),
                now.isoformat(),
                self.intent_entity_id,
            )
        await self._async_evaluate(now)
        return True

    def _reject(self, number: int, ack: Ack) -> None:
        """Report a rejected document, unless a later one was rejected."""
        if number < self._rejected_at:
            return
        self._rejected = ack
        self._rejected_at = number
        self._notify()

    def _accept(self, number: int) -> None:
        """A document was accepted: an earlier one's rejection is over."""
        if self._rejected is not None and number > self._rejected_at:
            self._rejected = None
            self._notify()

    def _adopt(
        self,
        plan: Plan,
        received_at: datetime,
        now: datetime,
        observed: Observed,
        *,
        restoring: bool = False,
        stored: bool = False,
    ) -> None:
        """Adopt a plan; `stored` is the stored plan at start-up.

        Its commands keep what became of them even when the list is
        programmed afresh on going live: one sent may have been applied
        (section 3.7).
        """
        self.plan = plan
        self.received_at = received_at
        self.planner.capabilities = self._build_capabilities()
        self.planner.set_plan(plan, now, observed, restoring=restoring)
        self.commands.set_plan(
            plan.intent_id,
            plan.commands,
            writes=self.writes,
            restoring=restoring or stored,
        )
        _LOGGER.debug(
            "Plan %s for %s adopted: %d segment(s)",
            plan.intent_id,
            self.mac_address,
            len(plan.segments),
        )
