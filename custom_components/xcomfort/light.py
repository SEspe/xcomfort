"""Light platform: dimming and switching light actuators."""

import logging

from homeassistant.components.light import ATTR_BRIGHTNESS, ColorMode, LightEntity

from .const import DOMAIN
from .entity import XComfortDeviceEntity, unclaimed

_LOGGER = logging.getLogger(__name__)

# SHC device types this platform claims, by substring of device['type'].
_LIGHT_TYPES = ("DimAct", "LightAct")


async def async_setup_entry(hass, config_entry, async_add_entities):
    coordinator = hass.data[DOMAIN][config_entry.entry_id]
    entities = []
    for index, device in enumerate(coordinator.data):
        if any(t in device['type'] for t in _LIGHT_TYPES):
            entities.append(xcLight(coordinator, index, device['id'], device['name'], device['type']))
    async_add_entities(unclaimed(hass, config_entry, "light", entities))


class xcLight(XComfortDeviceEntity, LightEntity):
    def __init__(self, coordinator, index, device_id, name, type):
        super().__init__(coordinator, index, device_id, name)
        self.type = type
        _LOGGER.debug("xcLight.init() done %s", name)

    @property
    def _is_dimmer(self):
        return self.type == 'DimActuator'

    @property
    def icon(self):
        if not self.available:
            return "mdi:exclamation-thick"
        return "mdi:lightbulb-on" if self.is_on else "mdi:lightbulb-outline"

    @property
    def is_on(self):
        value = self._value
        if value is None:
            # No data row for this device (e.g. the list changed): unknown,
            # not 'on'.
            return None
        if self._is_dimmer:
            return value != "0"
        return value == 'ON'

    @property
    def brightness(self):
        try:
            return int(255 * float(self._value) / 100)
        except (TypeError, ValueError):
            return None

    @property
    def color_mode(self):
        return ColorMode.BRIGHTNESS if self._is_dimmer else ColorMode.ONOFF

    @property
    def supported_color_modes(self):
        return {self.color_mode}

    async def _apply(self, command, new_value, label):
        """Send a command and, on success, reflect it locally until next poll."""
        if await self.xc.switch(self._device_id, command):
            self._row['value'] = new_value
            self.async_write_ha_state()
            _LOGGER.debug("xcLight %s %s success", label, self.name)
        else:
            _LOGGER.debug("xcLight %s %s unsuccessful", label, self.name)

    async def async_turn_on(self, **kwargs):
        if self._is_dimmer:
            # Rounding down would send 0 for HA brightness 1-2, which switches
            # the dimmer off while HA still shows it on.
            brightness = max(1, int(100 * kwargs.get(ATTR_BRIGHTNESS, 255) / 255))
            await self._apply(str(brightness), str(brightness), "turn_on dim")
        else:
            await self._apply("on", "ON", "turn_on")

    async def async_turn_off(self, **kwargs):
        if self._is_dimmer:
            await self._apply("0", "0", "turn_off dim")
        else:
            await self._apply("off", "OFF", "turn_off")
