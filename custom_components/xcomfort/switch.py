"""Switch platform: switching actuators and door/gate actuators.

Door actuators (e.g. a driveway gate) are exposed as plain on/off switches:
they report an ON/OFF state like a switch actuator and take the same on/off
control command.
"""

import logging

from homeassistant.components.switch import SwitchEntity

from .const import DOMAIN
from .entity import XComfortDeviceEntity, unclaimed

_LOGGER = logging.getLogger(__name__)

# SHC device types this platform claims, by substring of device['type'].
_SWITCH_TYPES = ("Switch", "Door")


async def async_setup_entry(hass, config_entry, async_add_entities):
    coordinator = hass.data[DOMAIN][config_entry.entry_id]
    entities = [
        xcSwitch(coordinator, index, device['id'], device['name'], device['type'])
        for index, device in enumerate(coordinator.data)
        if any(t in device['type'] for t in _SWITCH_TYPES)
    ]
    async_add_entities(unclaimed(hass, config_entry, "switch", entities))


class xcSwitch(XComfortDeviceEntity, SwitchEntity):

    def __init__(self, coordinator, index, device_id, name, device_type=""):
        super().__init__(coordinator, index, device_id, name)
        if "Door" in device_type:
            self._attr_icon = "mdi:gate"

    @property
    def is_on(self):
        return bool(self._value == "ON")

    async def _apply(self, command, new_value, label):
        if await self.xc.switch(self._device_id, command):
            self._row['value'] = new_value
            self.async_write_ha_state()
            _LOGGER.debug("xcSwitch.%s %s success", label, self.name)
        else:
            _LOGGER.debug("xcSwitch.%s %s unsuccessful", label, self.name)

    async def async_turn_on(self, **kwargs):
        await self._apply("on", "ON", "turn_on")

    async def async_turn_off(self, **kwargs):
        await self._apply("off", "OFF", "turn_off")
