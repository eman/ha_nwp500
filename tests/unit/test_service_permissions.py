"""Who may call the integration's actions.

Home Assistant checks a user's permissions for an entity's own actions,
not for an integration's: these hold that a user may run an action only
for a heater they may control, as `water_heater.set_temperature` asks.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.auth.const import GROUP_ID_USER
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import Unauthorized, UnknownUser
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry, MockUser

from custom_components.nwp500.const import DOMAIN
from custom_components.nwp500.services import (
    _SERVICES,
    SERVICE_CLEAR_RESERVATIONS,
    SERVICE_SIMULATE,
    NWP500ServiceHandler,
    async_setup_services,
)


@dataclass
class Heater:
    device_id: str
    water_heater: str
    sensor: str


@dataclass
class Site:
    garage: Heater
    basement: Heater
    other: str


def _heater(
    hass: HomeAssistant, entry: MockConfigEntry, mac: str, name: str
) -> Heater:
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, mac)}
    )
    entities = er.async_get(hass)
    water_heater = entities.async_get_or_create(
        "water_heater",
        DOMAIN,
        f"{mac}_water_heater",
        config_entry=entry,
        device_id=device.id,
        suggested_object_id=name,
    )
    sensor = entities.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{mac}_tank_upper",
        config_entry=entry,
        device_id=device.id,
        suggested_object_id=f"{name}_tank_upper",
    )
    return Heater(device.id, water_heater.entity_id, sensor.entity_id)


@pytest.fixture
def site(hass: HomeAssistant) -> Site:
    """Two heaters, and an entity of another integration's."""
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    other = er.async_get(hass).async_get_or_create(
        "light", "demo", "kitchen", suggested_object_id="kitchen"
    )
    return Site(
        garage=_heater(hass, entry, "aabbccddeeff", "garage"),
        basement=_heater(hass, entry, "112233445566", "basement"),
        other=other.entity_id,
    )


@pytest.fixture
def actions(hass: HomeAssistant) -> Iterator[dict[str, AsyncMock]]:
    """Every action registered, each handler a mock that does nothing."""
    mocks = {attr: AsyncMock(return_value={}) for _, attr, _ in _SERVICES}
    with patch.multiple(NWP500ServiceHandler, **mocks):
        async_setup_services(hass)
        yield mocks


async def _clear(
    hass: HomeAssistant, user_id: str | None, **target: str
) -> None:
    await hass.services.async_call(
        DOMAIN,
        SERVICE_CLEAR_RESERVATIONS,
        target,
        blocking=True,
        context=Context(user_id=user_id),
    )


async def _user_in(hass: HomeAssistant, group_id: str) -> MockUser:
    group = await hass.auth.async_get_group(group_id)
    return MockUser(groups=[group]).add_to_hass(hass)


def _controlling(hass: HomeAssistant, *entity_ids: str) -> MockUser:
    """A user whose policy lets them control these entities alone."""
    user = MockUser().add_to_hass(hass)
    user.mock_policy(
        {"entities": {"entity_ids": dict.fromkeys(entity_ids, True)}}
    )
    return user


@pytest.mark.usefixtures("actions")
def test_every_action_is_checked(hass: HomeAssistant) -> None:
    services = hass.services.async_services_for_domain(DOMAIN)
    assert set(services) == {name for name, _, _ in _SERVICES}
    for service in services.values():
        # `wraps` names the check as the action: its code is its own.
        code = service.job.target.__code__
        assert code.co_qualname == "_controlled.<locals>.checked"


@pytest.mark.parametrize("by", ["entity_id", "device_id"])
async def test_a_read_only_user_is_refused(
    hass: HomeAssistant, site: Site, actions, hass_read_only_user, by
) -> None:
    target = (
        {"entity_id": site.garage.water_heater}
        if by == "entity_id"
        else {"device_id": site.garage.device_id}
    )
    with pytest.raises(Unauthorized):
        await _clear(hass, hass_read_only_user.id, **target)
    actions["async_clear_reservations"].assert_not_awaited()


@pytest.mark.usefixtures("site")
async def test_a_read_only_user_is_refused_a_document_alone(
    hass: HomeAssistant, actions, hass_read_only_user
) -> None:
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SIMULATE,
            {"use_heater": False, "scenario": {}},
            blocking=True,
            context=Context(user_id=hass_read_only_user.id),
            return_response=True,
        )
    actions["async_simulate"].assert_not_awaited()


async def test_a_user_and_an_admin_may(
    hass: HomeAssistant, site: Site, actions, hass_admin_user
) -> None:
    user = await _user_in(hass, GROUP_ID_USER)
    for who in (user, hass_admin_user):
        await _clear(hass, who.id, entity_id=site.garage.water_heater)
    assert actions["async_clear_reservations"].await_count == 2


async def test_a_call_no_user_made_goes_ahead(
    hass: HomeAssistant, site: Site, actions
) -> None:
    await _clear(hass, None, device_id=site.garage.device_id)
    actions["async_clear_reservations"].assert_awaited_once()


async def test_an_unknown_user_is_refused(
    hass: HomeAssistant, site: Site, actions
) -> None:
    with pytest.raises(UnknownUser):
        await _clear(hass, "no-such-user", device_id=site.garage.device_id)
    actions["async_clear_reservations"].assert_not_awaited()


async def test_a_user_may_act_on_the_heater_they_control_alone(
    hass: HomeAssistant, site: Site, actions
) -> None:
    user = _controlling(hass, site.garage.water_heater)

    await _clear(hass, user.id, device_id=site.garage.device_id)
    await _clear(hass, user.id, entity_id=site.garage.water_heater)
    with pytest.raises(Unauthorized):
        await _clear(hass, user.id, device_id=site.basement.device_id)
    with pytest.raises(Unauthorized):
        await _clear(hass, user.id, entity_id=site.basement.water_heater)
    assert actions["async_clear_reservations"].await_count == 2


async def test_a_named_entity_must_be_controlled_too(
    hass: HomeAssistant, site: Site, actions
) -> None:
    heater_only = _controlling(hass, site.garage.water_heater)
    with pytest.raises(Unauthorized):
        await _clear(hass, heater_only.id, entity_id=site.garage.sensor)

    both = _controlling(hass, site.garage.water_heater, site.garage.sensor)
    await _clear(hass, both.id, entity_id=site.garage.sensor)
    actions["async_clear_reservations"].assert_awaited_once()


async def test_the_heater_must_be_controlled_through_a_named_sensor(
    hass: HomeAssistant, site: Site, actions
) -> None:
    sensor_only = _controlling(hass, site.garage.sensor)
    with pytest.raises(Unauthorized):
        await _clear(hass, sensor_only.id, entity_id=site.garage.sensor)
    actions["async_clear_reservations"].assert_not_awaited()


async def test_a_document_alone_needs_any_heater(
    hass: HomeAssistant, site: Site, actions
) -> None:
    user = _controlling(hass, site.basement.water_heater)
    await hass.services.async_call(
        DOMAIN,
        SERVICE_SIMULATE,
        {"use_heater": False, "scenario": {}},
        blocking=True,
        context=Context(user_id=user.id),
        return_response=True,
    )
    actions["async_simulate"].assert_awaited_once()


async def test_a_target_not_the_integrations_is_refused(
    hass: HomeAssistant, site: Site, actions
) -> None:
    user = _controlling(hass, site.other, site.garage.water_heater)
    with pytest.raises(Unauthorized):
        await _clear(hass, user.id, entity_id=site.other)
    actions["async_clear_reservations"].assert_not_awaited()
