"""Switch platform: switching actuators."""

import logging

from homeassistant.components.switch import SwitchEntity

from .const import DOMAIN
from .entity import XComfortDeviceEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, config_entry, async_add_entities):
    coordinator = hass.data[DOMAIN][config_entry.entry_id]
    entities = [
        xcSwitch(coordinator, index, device['id'], device['name'])
        for index, device in enumerate(coordinator.data)
        if "Switch" in device['type']
    ]
    async_add_entities(entities)


class xcSwitch(XComfortDeviceEntity, SwitchEntity):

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
