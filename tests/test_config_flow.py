"""Tests for the user-facing config flow.

Focused on the initial `async_step_user` and `async_step_manual_port`
paths, plus the options-flow steps that look up devices in the device
registry (delete controller, change serial port). The deep learning-wizard
options flow is exercised end-to-end against real hardware and isn't
unit-tested here.
"""

from __future__ import annotations

from contextlib import ExitStack
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant import config_entries, data_entry_flow
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.bromic_smart_heat_link.config_flow import MANUAL_PORT_OPTION
from custom_components.bromic_smart_heat_link.const import (
    CONF_CONTROLLER_TYPE,
    CONF_CONTROLLERS,
    CONF_LEARNED_BUTTONS,
    CONF_SERIAL_PORT,
    DOMAIN,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


class TestUserStep:
    """`async_step_user` shows a port-picker form and accepts a selection."""

    async def test_initial_form_shown_when_ports_discovered(
        self, hass: HomeAssistant
    ) -> None:
        # Mock port discovery so the form has options to render.
        discovered = [
            {"device": "/dev/ttyUSB0", "description": "USB UART"},
            {"device": "/dev/ttyUSB1", "description": "Other UART"},
        ]
        with patch(
            "custom_components.bromic_smart_heat_link.config_flow.BromicHub.discover_ports",
            AsyncMock(return_value=discovered),
        ):
            result = await hass.config_entries.flow.async_init(
                DOMAIN, context={"source": config_entries.SOURCE_USER}
            )

        assert result["type"] == data_entry_flow.FlowResultType.FORM
        assert result["step_id"] == "user"
        assert result["errors"] == {}

    async def test_successful_selection_creates_entry(
        self, hass: HomeAssistant
    ) -> None:
        discovered = [{"device": "/dev/ttyUSB0", "description": "USB UART"}]

        with (
            patch(
                "custom_components.bromic_smart_heat_link.config_flow.BromicHub.discover_ports",
                AsyncMock(return_value=discovered),
            ),
            patch(
                "custom_components.bromic_smart_heat_link.config_flow.BromicHub.async_connect",
                AsyncMock(),
            ),
            patch(
                "custom_components.bromic_smart_heat_link.config_flow.BromicHub.async_test_connection",
                AsyncMock(return_value=True),
            ),
            patch(
                "custom_components.bromic_smart_heat_link.config_flow.BromicHub.async_disconnect",
                AsyncMock(),
            ),
        ):
            result = await hass.config_entries.flow.async_init(
                DOMAIN, context={"source": config_entries.SOURCE_USER}
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                user_input={CONF_SERIAL_PORT: "/dev/ttyUSB0"},
            )

        assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
        assert result["data"][CONF_SERIAL_PORT] == "/dev/ttyUSB0"
        # New entries start with no controllers configured.
        assert result["options"]["controllers"] == {}

    async def test_failed_connection_shows_error(self, hass: HomeAssistant) -> None:
        discovered = [{"device": "/dev/ttyUSB0", "description": "USB UART"}]

        with (
            patch(
                "custom_components.bromic_smart_heat_link.config_flow.BromicHub.discover_ports",
                AsyncMock(return_value=discovered),
            ),
            patch(
                "custom_components.bromic_smart_heat_link.config_flow.BromicHub.async_connect",
                AsyncMock(side_effect=RuntimeError("nope")),
            ),
            patch(
                "custom_components.bromic_smart_heat_link.config_flow.BromicHub.async_disconnect",
                AsyncMock(),
            ),
        ):
            result = await hass.config_entries.flow.async_init(
                DOMAIN, context={"source": config_entries.SOURCE_USER}
            )
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                user_input={CONF_SERIAL_PORT: "/dev/ttyUSB0"},
            )

        assert result["type"] == data_entry_flow.FlowResultType.FORM
        assert result["errors"] == {"base": "cannot_connect"}


class TestManualPortStep:
    """`async_step_manual_port` is reached when the user picks 'Other'."""

    async def test_manual_port_accepts_input_and_creates_entry(
        self, hass: HomeAssistant
    ) -> None:
        # Empty discovery → form falls through to manual schema directly.
        with (
            patch(
                "custom_components.bromic_smart_heat_link.config_flow.BromicHub.discover_ports",
                AsyncMock(return_value=[]),
            ),
            patch(
                "custom_components.bromic_smart_heat_link.config_flow.BromicHub.async_connect",
                AsyncMock(),
            ),
            patch(
                "custom_components.bromic_smart_heat_link.config_flow.BromicHub.async_test_connection",
                AsyncMock(return_value=True),
            ),
            patch(
                "custom_components.bromic_smart_heat_link.config_flow.BromicHub.async_disconnect",
                AsyncMock(),
            ),
        ):
            result = await hass.config_entries.flow.async_init(
                DOMAIN, context={"source": config_entries.SOURCE_USER}
            )
            # The user step itself uses the manual schema when there's nothing
            # discovered. Submit a port directly.
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                user_input={CONF_SERIAL_PORT: "/dev/ttyACM0"},
            )

        assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
        assert result["data"][CONF_SERIAL_PORT] == "/dev/ttyACM0"


OLD_PORT = "/dev/ttyUSB0"
OLD_PORT_ID = "_dev_ttyUSB0"
NEW_PORT = "/dev/ttyUSB1"
CF = "custom_components.bromic_smart_heat_link.config_flow"


def _add_entry(hass: HomeAssistant, **kwargs: Any) -> MockConfigEntry:
    """Add a config entry without setting it up (no serial port needed)."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_SERIAL_PORT: OLD_PORT},
        options={
            CONF_CONTROLLERS: {
                "5": {CONF_CONTROLLER_TYPE: "onoff", CONF_LEARNED_BUTTONS: {}}
            }
        },
        **kwargs,
    )
    entry.add_to_hass(hass)
    return entry


def _patch_hub_ok(discovered: list[dict[str, str]]) -> ExitStack:
    """Patch the hub so port validation succeeds and reloads are no-ops."""
    stack = ExitStack()
    stack.enter_context(
        patch(f"{CF}.BromicHub.discover_ports", AsyncMock(return_value=discovered))
    )
    for name in ("async_connect", "async_test_connection", "async_disconnect"):
        stack.enter_context(patch(f"{CF}.BromicHub.{name}", AsyncMock()))
    stack.enter_context(
        patch(
            "homeassistant.config_entries.ConfigEntries.async_reload",
            AsyncMock(return_value=True),
        )
    )
    return stack


class TestOptionsDeviceRegistryLookups:
    """
    Options-flow steps that look up this integration's own devices.

    They use `async_get_device_by_identifier` scoped to this config entry:
    identifiers are only unique within a config entry, so a device with the
    same identifier owned by another entry must be left alone.
    """

    async def test_delete_controller_removes_only_own_device(
        self, hass: HomeAssistant
    ) -> None:
        entry = _add_entry(hass)
        other = MockConfigEntry(domain="other_domain")
        other.add_to_hass(hass)

        dev_reg = dr.async_get(hass)
        ent_reg = er.async_get(hass)
        identifier = (DOMAIN, f"{OLD_PORT_ID}_5")
        # The other entry's device is registered first, so a lookup that is
        # not scoped to this config entry would be ambiguous.
        foreign = dev_reg.async_get_or_create(
            config_entry_id=other.entry_id, identifiers={identifier}
        )
        own = dev_reg.async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={identifier}
        )
        assert own.id != foreign.id
        entity = ent_reg.async_get_or_create(
            "switch", DOMAIN, "uid_5", config_entry=entry, device_id=own.id
        )

        with _patch_hub_ok([]):
            result = await hass.config_entries.options.async_init(entry.entry_id)
            result = await hass.config_entries.options.async_configure(
                result["flow_id"], {"next_step_id": "manage_controllers"}
            )
            result = await hass.config_entries.options.async_configure(
                result["flow_id"], {"controller_id": "5", "action": "delete"}
            )
            await hass.async_block_till_done()

        assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
        assert result["data"][CONF_CONTROLLERS] == {}
        assert dev_reg.async_get(own.id) is None
        assert ent_reg.async_get(entity.entity_id) is None
        assert dev_reg.async_get(foreign.id) is not None

    async def test_delete_controller_without_registered_device(
        self, hass: HomeAssistant
    ) -> None:
        entry = _add_entry(hass)

        with _patch_hub_ok([]):
            result = await hass.config_entries.options.async_init(entry.entry_id)
            result = await hass.config_entries.options.async_configure(
                result["flow_id"], {"next_step_id": "manage_controllers"}
            )
            result = await hass.config_entries.options.async_configure(
                result["flow_id"], {"controller_id": "5", "action": "delete"}
            )
            await hass.async_block_till_done()

        assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
        assert result["data"][CONF_CONTROLLERS] == {}

    @pytest.mark.parametrize("manual", [False, True])
    async def test_change_port_removes_only_own_old_bridge(
        self, hass: HomeAssistant, manual: bool
    ) -> None:
        entry = _add_entry(hass)
        other = MockConfigEntry(domain="other_domain")
        other.add_to_hass(hass)

        dev_reg = dr.async_get(hass)
        identifier = (DOMAIN, OLD_PORT_ID)
        foreign = dev_reg.async_get_or_create(
            config_entry_id=other.entry_id, identifiers={identifier}
        )
        own = dev_reg.async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={identifier}
        )
        assert own.id != foreign.id

        discovered = [{"device": NEW_PORT, "description": "USB UART"}] if manual else []
        with _patch_hub_ok(discovered):
            result = await hass.config_entries.options.async_init(entry.entry_id)
            result = await hass.config_entries.options.async_configure(
                result["flow_id"], {"next_step_id": "change_serial_port"}
            )
            if manual:
                result = await hass.config_entries.options.async_configure(
                    result["flow_id"], {CONF_SERIAL_PORT: MANUAL_PORT_OPTION}
                )
                assert result["step_id"] == "change_serial_port_manual"
            result = await hass.config_entries.options.async_configure(
                result["flow_id"], {CONF_SERIAL_PORT: NEW_PORT}
            )
            await hass.async_block_till_done()

        assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
        assert result["data"][CONF_SERIAL_PORT] == NEW_PORT
        assert dev_reg.async_get(own.id) is None
        assert dev_reg.async_get(foreign.id) is not None

    async def test_change_port_to_same_port_keeps_bridge(
        self, hass: HomeAssistant
    ) -> None:
        entry = _add_entry(hass)
        dev_reg = dr.async_get(hass)
        own = dev_reg.async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={(DOMAIN, OLD_PORT_ID)}
        )

        with _patch_hub_ok([]):
            result = await hass.config_entries.options.async_init(entry.entry_id)
            result = await hass.config_entries.options.async_configure(
                result["flow_id"], {"next_step_id": "change_serial_port"}
            )
            result = await hass.config_entries.options.async_configure(
                result["flow_id"], {CONF_SERIAL_PORT: OLD_PORT}
            )
            await hass.async_block_till_done()

        assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
        assert dev_reg.async_get(own.id) is not None
