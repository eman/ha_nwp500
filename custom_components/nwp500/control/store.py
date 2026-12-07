"""Persistent state of the feature, one file per config entry.

Per device: the last accepted plan, so a restart with the intent source
unavailable does not lose it (spec section 2.1); the planner's state, which
includes the entries the feature owns; the ledger of every entry it has
sent to the heater, kept apart so that a planner state that does not load
leaves it (#312); what became of each device command, so a restart does not
apply one again; and whether the feature has written the heater's list.
"""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, NotRequired, TypedDict, cast

from homeassistant.helpers.storage import Store

from ..const import control_storage_key

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

STORAGE_VERSION = 1


class StoredIntent(TypedDict):
    """The last accepted plan document, when it came, and its entity."""

    document: dict[str, Any]
    #: ISO 8601.
    received_at: str
    source: str | None


class LedgerRecord(TypedDict):
    """The planner's `ledger_document`."""

    #: Raw device entries the feature sent and has not seen removed.
    entries: list[dict[str, int]]
    #: The feature's entries of the last confirmed write. Absent when
    #: stored by an earlier build of the ledger: `entries` stands in.
    confirmed: NotRequired[list[dict[str, int]]]
    #: The one-time sweep after an upgrade is still to run.
    sweep: bool
    #: Entries of writes never confirmed that may still land, with the
    #: time until which they are the feature's (`until`, ISO 8601) and the
    #: hashes of the lists those writes sent (`hashes`).
    late: NotRequired[list[dict[str, Any]]]
    #: Entries taken for a person's deletions, as `OwnedEntry` documents.
    deleted: NotRequired[list[dict[str, Any]]]


class DeviceRecord(TypedDict):
    """What the file keeps for one heater; each part once it is set."""

    intent: NotRequired[StoredIntent]
    #: The planner's `as_document`.
    engine: NotRequired[dict[str, Any]]
    #: The command runner's document, by command id.
    commands: NotRequired[dict[str, Any]]
    ledger: NotRequired[LedgerRecord]
    took_over: NotRequired[bool]


class StoreData(TypedDict):
    """The file: each heater's record, by MAC address."""

    devices: dict[str, DeviceRecord]


def storage_key(entry_id: str) -> str:
    """The storage key for an entry's control state."""
    return control_storage_key(entry_id)


class ControlStore:
    """Typed access to the feature's storage file."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Bind to the entry's file; nothing is read until `async_load`."""
        self._store: Store[StoreData] = Store(
            hass, STORAGE_VERSION, storage_key(entry_id)
        )
        self._data: StoreData = {"devices": {}}

    async def async_load(self) -> None:
        """Read the file, if there is one."""
        loaded = await self._store.async_load()
        if loaded:
            self._data = loaded
            self._data.setdefault("devices", {})

    def _device(self, mac_address: str) -> DeviceRecord:
        return self._data["devices"].setdefault(mac_address, {})

    def stored_intent(self, mac_address: str) -> StoredIntent | None:
        """The stored document and its receipt time, or None."""
        record = self._device(mac_address).get("intent")
        return StoredIntent(**record) if record else None

    async def async_set_intent(
        self,
        mac_address: str,
        document: dict[str, Any],
        received_at: str,
        source: str | None = None,
    ) -> None:
        """Remember the last accepted document, and the entity it came from."""
        self._device(mac_address)["intent"] = {
            "document": document,
            "received_at": received_at,
            "source": source,
        }
        await self._store.async_save(self._data)

    async def async_clear_intent(self, mac_address: str) -> None:
        """Forget the stored document, once it is stale or withdrawn."""
        if self._device(mac_address).pop("intent", None) is not None:
            await self._store.async_save(self._data)

    def stored_engine(self, mac_address: str) -> dict[str, Any] | None:
        """The engine state kept across a restart, or None."""
        record = self._device(mac_address).get("engine")
        return dict(record) if record else None

    async def async_set_engine(
        self, mac_address: str, document: dict[str, Any]
    ) -> None:
        """Remember the engine state, if it changed."""
        if self._device(mac_address).get("engine") == document:
            return
        self._device(mac_address)["engine"] = document
        await self._store.async_save(self._data)

    def stored_ledger(self, mac_address: str) -> dict[str, Any] | None:
        """The ledger of the feature's entries, or None if none is stored.

        None after an upgrade from a version that kept none.
        """
        record = self._device(mac_address).get("ledger")
        return dict(record) if record is not None else None

    async def async_set_ledger(
        self, mac_address: str, document: Mapping[str, Any]
    ) -> None:
        """Remember the ledger (a `LedgerRecord`), if it changed."""
        if self._device(mac_address).get("ledger") == document:
            return
        self._device(mac_address)["ledger"] = cast(LedgerRecord, dict(document))
        await self._store.async_save(self._data)

    def stored_commands(self, mac_address: str) -> dict[str, Any]:
        """What became of each device command, kept across a restart."""
        return dict(self._device(mac_address).get("commands") or {})

    async def async_set_commands(
        self, mac_address: str, document: dict[str, Any]
    ) -> None:
        """Remember what became of each device command, if it changed."""
        if self._device(mac_address).get("commands", {}) == document:
            return
        self._device(mac_address)["commands"] = document
        await self._store.async_save(self._data)

    def took_over(self, mac_address: str) -> bool:
        """Whether the feature has taken over the heater's reservation list.

        True from before the first live write is sent (spec section 5.1).
        """
        return bool(self._device(mac_address).get("took_over", False))

    async def async_set_took_over(self, mac_address: str, value: bool) -> None:
        """Record whether the feature holds the heater's reservation list."""
        if self.took_over(mac_address) == value:
            return
        self._device(mac_address)["took_over"] = value
        await self._store.async_save(self._data)

    async def async_remove(self) -> None:
        """Delete the file (the feature was switched off)."""
        self._data = {"devices": {}}
        await self._store.async_remove()
