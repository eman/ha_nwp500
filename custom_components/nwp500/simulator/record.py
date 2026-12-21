"""The heater's own record, for the simulator's calibration.

Home Assistant's recorder keeps 10 days by default, and the library's fit
wants weeks: its tank fit reads the last 7 (`sim_calibrate.TANK_WEEKS`),
and the heat pump's fits need recoveries and climbs that come a few a
week. So while the simulator runs, each heater's statuses are kept here
too, for up to `KEEP`, without raising the recorder's retention for every
entity Home Assistant has.

Two series, a file of each per UTC day, gzipped, under
``.storage/nwp500/simulator_record/<entry>/<heater>/``
(`const.simulator_record_directory`):

- ``statuses/``: every status the heater sends, as it sent it, one line
  each in the library's history format (`nwp500.status_history.line`, as
  ``nwp-cli simulate record`` writes it). The library reads them back
  (`status_history.iter_read`) and calibrates on them
  (`sim_calibrate.calibrate`).
- ``inputs/``: each change of the simulator's input entities (its air,
  humidity, demand, draw volume and circulation pump), as the recorder's
  history holds a row: entity, state, unit and when, and a draw's start.
  The library reads them as it reads the recorder's
  (`sim_home_assistant.record_inputs`).

Lines are kept in memory and written every `FLUSH_EVERY`, and when the
simulator stops, each write a gzip member of its own. A day of statuses
is about 0.3 MB.
"""

import asyncio
import contextlib
import gzip
import io
import json
import logging
import zlib
from collections.abc import Iterable, Iterator, Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT
from homeassistant.core import HomeAssistant, State

from nwp500 import status_history
from nwp500.status_history import TimedStatus

from ..const import ATTR_DRAW_START_TIME, simulator_heater_record_directory

_LOGGER = logging.getLogger(__name__)

#: How long the record is kept: the most history the calibration reads
#: (`calibration.MAX_HISTORY`, 60 days), and a day more. Days are dropped
#: whole, so the day the 60 days begin in must outlast them.
KEEP = timedelta(days=61)
#: How often what was recorded is written.
FLUSH_EVERY = timedelta(minutes=15)

_STATUSES = "statuses"
_INPUTS = "inputs"
_SUFFIX = ".jsonl.gz"


def _heater_directory(hass: HomeAssistant, entry_id: str, mac: str) -> Path:
    return simulator_heater_record_directory(hass, entry_id, mac)


def _name(path: Path) -> tuple[date, int] | None:
    """The UTC day a file holds and its part, from its name.

    ``2026-10-01.jsonl.gz`` is the day's first part, ``2026-10-01.1.jsonl.gz``
    the next: one is begun after a damaged write.
    """
    day, _, part = path.name.removesuffix(_SUFFIX).partition(".")
    try:
        return date.fromisoformat(day), int(part) if part else 0
    except ValueError:
        return None


def _files(directory: Path) -> list[tuple[date, Path]]:
    """A series' files, by day and part."""
    if not directory.is_dir():
        return []
    found = [
        (name, path)
        for path in directory.glob(f"*{_SUFFIX}")
        if (name := _name(path)) is not None
    ]
    return [(day, path) for (day, _), path in sorted(found)]


def _sound(path: Path) -> bool:
    """Whether the file reads through to its end."""
    try:
        with gzip.open(path, "rb") as f:
            while f.read(1 << 20):
                pass
    except EOFError, OSError, zlib.error:
        return False
    return True


# The size each file had when a read began (`HeaterRecord.async_sizes`).
type Sizes = Mapping[Path, int]


def _lines(path: Path, size: int | None = None) -> Iterator[str]:
    """A file's lines, up to any damaged write.

    A member cut short (the disk filled, the host stopped mid-write) ends
    the file there. With `size`, only the file's first `size` bytes: the
    members whole when the read began, not one being appended now.
    """
    try:
        if size is None:
            with gzip.open(path, "rt", encoding="utf-8") as f:
                yield from f
            return
        with path.open("rb") as raw:
            whole = io.BytesIO(raw.read(size))
        with gzip.open(whole, "rt", encoding="utf-8") as f:
            yield from f
    except (EOFError, OSError, zlib.error, UnicodeDecodeError) as err:
        _LOGGER.debug("%s is read up to a damaged write: %s", path, err)


def _state_row(state: State) -> dict[str, Any]:
    """A state as the recorder's history gives it, as far as it is read.

    Its entity, state, unit and instant: what the library reads of a row;
    and when a draw began (`ha_client.draws_from_document`).
    """
    row: dict[str, Any] = {
        "entity_id": state.entity_id,
        "state": state.state,
        "last_updated": state.last_updated.isoformat(),
    }
    attributes: dict[str, Any] = {}
    unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
    if unit is not None:
        attributes[ATTR_UNIT_OF_MEASUREMENT] = unit
    began = state.attributes.get(ATTR_DRAW_START_TIME)
    if isinstance(began, datetime):
        began = began.isoformat()
    if isinstance(began, str):
        attributes[ATTR_DRAW_START_TIME] = began
    if attributes:
        row["attributes"] = attributes
    return row


class HeaterRecord:
    """One heater's record: what is waiting to be written, and its files.

    The methods that read or write the files run in an executor; the
    others in the event loop.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        mac: str,
        inputs: Iterable[str] = (),
    ) -> None:
        """Set up, for the input entities `inputs`.

        Nothing is read until `async_load`.
        """
        self.hass = hass
        self.directory = _heater_directory(hass, entry_id, mac)
        #: The input entities whose changes are kept.
        self.inputs = tuple(inputs)
        #: When the record begins: its first status kept. None while it
        #: has none.
        self.since: datetime | None = None
        self._statuses: list[tuple[datetime, str]] = []
        self._inputs: list[tuple[datetime, str]] = []
        self._seeded: date | None = None
        self._writing = asyncio.Lock()
        # The files this process found whole, or began: written to without
        # checking again. Only `_write` touches it, one at a time.
        self._checked: set[Path] = set()
        # Once closed, nothing more is written: the simulator turned off
        # removes the record, and a late write would bring it back.
        self._closed = False

    async def async_load(self) -> None:
        """Find where the record begins."""
        self.since = await self.hass.async_add_executor_job(self.first)

    def add_status(self, at: datetime, payload: Mapping[str, Any]) -> None:
        """Keep a status the heater sent at `at`, as it sent it."""
        # The heater's address is the record's directory's business, not
        # each line's (as nwp-cli simulate record has it).
        status = {k: v for k, v in payload.items() if k != "macAddress"}
        self._statuses.append((at, status_history.line(at, status)))
        if self.since is None:
            self.since = at

    def add_current_states(self, now: datetime) -> None:
        """Keep the input entities' states now, written in `now`'s day.

        When the record starts, and as each day's file opens: the value in
        force from then on, until a change, once the days before are
        dropped.
        """
        self._seeded = now.astimezone(UTC).date()
        for entity in self.inputs:
            if (state := self.hass.states.get(entity)) is not None:
                self._inputs.append((now, json.dumps(_state_row(state))))

    def add_state(self, state: State) -> None:
        """Keep a change of an input entity."""
        self._inputs.append((state.last_updated, json.dumps(_state_row(state))))

    async def async_flush(self, now: datetime) -> None:
        """Write what is waiting, and drop the days past `KEEP`.

        Each day's inputs file opens with the input entities' states then:
        the value in force when the record's earliest day begins, once the
        days before it are dropped.
        """
        if self._closed:
            return
        if now.astimezone(UTC).date() != self._seeded:
            self.add_current_states(now)
        async with self._writing:
            # Closed while an earlier write held it.
            if self.closed():
                return
            # Taken once it is this write's turn: a write cancelled while it
            # waits leaves them for the next.
            statuses, self._statuses = self._statuses, []
            inputs, self._inputs = self._inputs, []
            writing = self.hass.async_add_executor_job(
                self._write, statuses, inputs, now
            )
            try:
                self.since = await asyncio.shield(writing)
            except asyncio.CancelledError:
                # The thread writes on: hold the lock until it ends, so no
                # other write opens the same file meanwhile.
                with contextlib.suppress(Exception):
                    self.since = await writing
                raise

    def closed(self) -> bool:
        """Whether nothing more is written."""
        return self._closed

    async def async_close(self, now: datetime) -> None:
        """Write what is waiting, then nothing more."""
        await self.async_flush(now)
        self._closed = True

    def _write(
        self,
        statuses: list[tuple[datetime, str]],
        inputs: list[tuple[datetime, str]],
        now: datetime,
    ) -> datetime | None:
        self._append(self.directory / _STATUSES, statuses)
        self._append(self.directory / _INPUTS, inputs)
        oldest = (now - KEEP).astimezone(UTC).date()
        dropped = False
        for name in (_STATUSES, _INPUTS):
            for day, path in _files(self.directory / name):
                if day < oldest:
                    path.unlink(missing_ok=True)
                    dropped = True
        return self.first() if dropped or self.since is None else self.since

    def _append(
        self, directory: Path, lines: Iterable[tuple[datetime, str]]
    ) -> None:
        """Append `lines` to their days' files, a gzip member to each."""
        by_day: dict[date, list[str]] = {}
        for at, text in lines:
            by_day.setdefault(at.astimezone(UTC).date(), []).append(text)
        for day, texts in by_day.items():
            path = None
            try:
                directory.mkdir(parents=True, exist_ok=True)
                path = self._target(directory, day)
                with gzip.open(path, "at", encoding="utf-8") as f:
                    f.write("".join(f"{text}\n" for text in texts))
                self._checked.add(path)
            except OSError as err:
                # The file may end in a damaged member now: checked again
                # before the next write to it.
                if path is not None:
                    self._checked.discard(path)
                _LOGGER.warning(
                    "The simulator's record of the heater is not written: %s",
                    err,
                )

    def _target(self, directory: Path, day: date) -> Path:
        """The file to append `day`'s lines to.

        Its latest part, unless that ends in a damaged write (a crash, a
        full disk): what is appended behind one can't be read, so a new
        part is begun. A part is checked once, the first time this
        process writes to it.
        """
        parts = [path for d, path in _files(directory) if d == day]
        if not parts:
            return directory / f"{day.isoformat()}{_SUFFIX}"
        latest = parts[-1]
        if latest in self._checked or _sound(latest):
            self._checked.add(latest)
            return latest
        _LOGGER.warning(
            "%s ends in a damaged write; the record goes on in a new file",
            latest,
        )
        named = _name(latest)
        part = 1 if named is None else named[1] + 1
        return directory / f"{day.isoformat()}.{part}{_SUFFIX}"

    async def async_sizes(self) -> Sizes:
        """The size of each file now, between writes.

        A read given these takes only the members written whole by then:
        `_write` appends in a thread, and a member half-appended reads as
        a damaged write, which would end that day's file there.
        """
        async with self._writing:
            return await self.hass.async_add_executor_job(self._sizes)

    def _sizes(self) -> dict[Path, int]:
        sizes: dict[Path, int] = {}
        for name in (_STATUSES, _INPUTS):
            for _, path in _files(self.directory / name):
                with contextlib.suppress(OSError):
                    sizes[path] = path.stat().st_size
        return sizes

    def first(self) -> datetime | None:
        """The instant of the earliest status kept."""
        for _, path in _files(self.directory / _STATUSES):
            for at, _ in self._read(path):
                return at
        return None

    def readings(
        self, start: datetime, sizes: Sizes | None = None
    ) -> Iterator[TimedStatus]:
        """The statuses kept from `start` on, as the calibration takes them.

        A file at a time, a status at a time: none is held after it is
        taken. With `sizes` (`async_sizes`), the files as they were then.
        """
        first_day = start.astimezone(UTC).date()
        for day, path in self._files_in(_STATUSES, sizes):
            if day < first_day:
                continue
            for at, status in self._read(path, sizes):
                if at >= start:
                    yield at, status

    def _files_in(
        self, name: str, sizes: Sizes | None
    ) -> list[tuple[date, Path]]:
        """A series' files; with `sizes`, those there when they were taken."""
        files = _files(self.directory / name)
        if sizes is None:
            return files
        return [(day, path) for day, path in files if path in sizes]

    @staticmethod
    def _read(path: Path, sizes: Sizes | None = None) -> Iterator[TimedStatus]:
        for text in _lines(path, None if sizes is None else sizes[path]):
            if not text.strip():
                continue
            try:
                yield from status_history.iter_read((text,))
            except ValueError:
                # A line cut short by a damaged write.
                continue

    def history_document(
        self,
        entities: Iterable[str],
        start: datetime,
        end: datetime,
        sizes: Sizes | None = None,
    ) -> list[list[dict[str, Any]]]:
        """The input entities' history from `start` to `end`.

        As the recorder's (`/api/history/period`) gives it: each entity's
        state in force at `start`, dated `start`, then its changes. With
        `sizes` (`async_sizes`), the files as they were then.
        """
        names = set(entities)
        # Each row once, by its instant, parsed once: a state kept twice
        # (the day's opening states) is one row.
        rows: dict[str, dict[datetime, dict[str, Any]]] = {n: {} for n in names}
        for _, path in self._files_in(_INPUTS, sizes):
            for text in _lines(path, None if sizes is None else sizes[path]):
                try:
                    row = cast(dict[str, Any], json.loads(text))
                    entity = row["entity_id"]
                    at = datetime.fromisoformat(row["last_updated"])
                except ValueError, KeyError, TypeError:
                    continue
                if entity in rows:
                    rows[entity][at] = row
        doc: list[list[dict[str, Any]]] = []
        for entity in sorted(names):
            series = sorted(rows[entity].items(), key=lambda item: item[0])
            before = [row for at, row in series if at <= start]
            out = (
                [{**before[-1], "last_updated": start.isoformat()}]
                if before
                else []
            )
            out.extend(row for at, row in series if start < at <= end)
            if out:
                doc.append(out)
        return doc


__all__ = ["FLUSH_EVERY", "KEEP", "HeaterRecord"]
