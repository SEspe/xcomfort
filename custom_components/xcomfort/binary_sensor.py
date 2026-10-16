"""Binary sensor platform: motion sensors and binary inputs."""

import logging

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)

from .const import DOMAIN
from .entity import XComfortDeviceEntity

_LOGGER = logging.getLogger(__name__)

# The SHC reports these device types as plain strings in the "value" field.
# They are compared exactly rather than with find(), because "NO MOTION"
# contains "MOTION" and a substring test would invert the motion sensors.
ON_STATES = ("ON", "OPEN", "MOTION")
OFF_STATES = ("OFF", "CLOSE", "CLOSED", "NO MOTION")


async def async_setup_entry(hass, config_entry, async_add_entities):
    coordinator = hass.data[DOMAIN][config_entry.entry_id]
    entities = []
    for index, device in enumerate(coordinator.data):
        if "BinaryMotionSensor" in device['type']:
            entities.append(xcBinarySensor(coordinator, index, device['id'], device['name'],
                                           BinarySensorDeviceClass.MOTION))
        elif "BinaryInput" in device['type']:
            # A binary input can be wired to a door contact, a window contact or
            # anything else, and the SHC does not say which, so it gets no device
            # class and the user can assign one in Home Assistant.
            entities.append(xcBinarySensor(coordinator, index, device['id'], device['name'], None))
    async_add_entities(entities)


class xcBinarySensor(XComfortDeviceEntity, BinarySensorEntity):

    def __init__(self, coordinator, index, device_id, name, device_class):
        super().__init__(coordinator, index, device_id, name)
        self._attr_device_class = device_class
        _LOGGER.debug("xcBinarySensor.init() %s", name)

    @property
    def is_on(self):
        value = self._value
        if value is None:
            return None
        value = str(value).strip().upper()
        if value in ON_STATES:
            return True
        if value in OFF_STATES:
            return False
        # Logged at debug because the coordinator refreshes every few seconds.
        _LOGGER.debug("xcBinarySensor %s: unrecognised value %s", self.name, value)
        return None
