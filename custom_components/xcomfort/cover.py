"""Cover platform: shutter actuators."""

import logging

from homeassistant.components.cover import CoverEntity, CoverEntityFeature

from .const import DOMAIN
from .entity import XComfortDeviceEntity, unclaimed

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, config_entry, async_add_entities):
    coordinator = hass.data[DOMAIN][config_entry.entry_id]
    entities = [
        xcShutter(coordinator, index, device['id'], device['name'])
        for index, device in enumerate(coordinator.data)
        if "Shutt" in device['type']
    ]
    async_add_entities(unclaimed(hass, config_entry, "cover", entities))


class xcShutter(XComfortDeviceEntity, CoverEntity):

    _attr_device_class = "shutter"
    _attr_assumed_state = True
    _attr_supported_features = (
        CoverEntityFeature.CLOSE
        | CoverEntityFeature.OPEN
        | CoverEntityFeature.STOP
        | CoverEntityFeature.OPEN_TILT
        | CoverEntityFeature.CLOSE_TILT
    )

    @property
    def icon(self):
        if not self.available:
            return "mdi:exclamation-thick"
        if self.is_closed is True:
            return "mdi:window-shutter"
        if self.is_closed is False:
            return "mdi:window-shutter-open"
        return "mdi:help-circle-outline"

    @property
    def is_closed(self):
        value = str(self._value).lower()
        if value == "opened":
            return False
        if value == "closed":
            return True
        return None

    async def _send(self, command, label):
        if await self.xc.switch(self._device_id, command):
            _LOGGER.debug("xcShutter.%s %s success", label, self.name)
            return True
        _LOGGER.debug("xcShutter.%s %s unsuccessful", label, self.name)
        return False

    async def async_open_cover(self, **kwargs):
        await self._send("open", "open")

    async def async_close_cover(self, **kwargs):
        await self._send("close", "close")

    async def async_stop_cover(self, **kwargs):
        if await self._send("stop", "stop"):
            # The real position is unknown after a stop until the next poll.
            self._row['value'] = "?"

    async def async_open_cover_tilt(self, **kwargs):
        await self._send("stepOpen", "stepOpen")

    async def async_close_cover_tilt(self, **kwargs):
        await self._send("stepClose", "stepClose")
