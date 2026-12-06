"""Button platform: scenes exposed as buttons."""

import logging

from homeassistant.components.button import ButtonEntity

from .const import DOMAIN
from .entity import XComfortEntity, unclaimed

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, config_entry, async_add_entities):
    coordinator = hass.data[DOMAIN][config_entry.entry_id]
    entities = [
        xcScene(coordinator, scene['id'], scene['name'])
        for scene in coordinator.xc.scenes
    ]
    async_add_entities(unclaimed(hass, config_entry, "button", entities))


class xcScene(XComfortEntity, ButtonEntity):

    def __init__(self, coordinator, scene_id, name):
        super().__init__(coordinator, name, scene_id)
        self._scene_id = scene_id
        _LOGGER.debug("xcScene.init() %s", name)

    async def async_press(self) -> None:
        _LOGGER.debug("Scene %s activation called", self.name)
        if await self.xc.scene(self._scene_id):
            _LOGGER.debug("Scene %s activation success", self.name)
        else:
            _LOGGER.debug("Scene %s activation unsuccessful", self.name)
