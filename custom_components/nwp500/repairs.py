"""Repairs: the restart that finishes an update of the AWS SDK.

Imports nothing of nwp500-python's (restart_required), so it loads when
the integration could not import it.
"""

from typing import Any

from homeassistant.components.repairs import (
    ConfirmRepairFlow,
    RepairsFlow,
    RepairsFlowResult,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .restart_required import ISSUE_RESTART_REQUIRED


class RestartRequiredFlow(ConfirmRepairFlow):
    """Restart Home Assistant once the user confirms."""

    async def async_step_confirm(
        self, user_input: dict[str, str] | None = None
    ) -> RepairsFlowResult:
        """Restart on confirming; until then, ask."""
        if user_input is not None:
            # Blocking: Home Assistant refuses to restart with an invalid
            # configuration, and the issue must then stay. It returns once
            # the restart is scheduled, not once it is done.
            try:
                await self.hass.services.async_call(
                    "homeassistant", "restart", blocking=True
                )
            except HomeAssistantError as err:
                return self.async_abort(
                    reason="restart_failed",
                    description_placeholders={"error": str(err)},
                )
            return self.async_create_entry(data={})
        return await super().async_step_confirm()


async def async_create_fix_flow(
    hass: HomeAssistant,
    issue_id: str,
    data: dict[str, Any] | None,
) -> RepairsFlow:
    """The flow that fixes `issue_id`."""
    if issue_id == ISSUE_RESTART_REQUIRED:
        return RestartRequiredFlow()
    raise ValueError(f"The NWP500 integration cannot fix {issue_id}")
