"""Binary sensor platform: motion sensors, binary inputs and smoke sensors."""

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

# Smoke sensor states. The SHC reports a BinarySmokeSensor as German/English
# text; the only non-alarm values observed on a live controller were 'AKTIV'
# (the detector is reporting / OK) and '?' (no current reading). The alarm text
# could not be observed without setting off a detector, so the alarm tokens
# below are the plausible ones and SHOULD be confirmed with the detector's test
# button. Anything unrecognised maps to None (unknown), never to 'clear', so an
# unseen alarm wording is never misreported as no-smoke.
SMOKE_OK_TOKENS = ("AKTIV", "OK", "NORMAL", "BEREIT", "INAKTIV", "KEIN RAUCH", "NO SMOKE")
SMOKE_ALARM_TOKENS = ("ALARM", "RAUCH", "SMOKE", "FEUER", "FIRE")
SMOKE_NEGATIONS = ("KEIN", "NO", "OHNE", "NICHT")


async def async_setup_entry(hass, config_entry, async_add_entities):
    coordinator = hass.data[DOMAIN][config_entry.entry_id]
    entities = []
    for index, device in enumerate(coordinator.data):
        dtype = device['type']
        if "BinarySmokeSensor" in dtype:
            entities.append(xcSmokeSensor(coordinator, index, device['id'], device['name']))
        elif "BinaryMotionSensor" in dtype:
            entities.append(xcBinarySensor(coordinator, index, device['id'], device['name'],
                                           BinarySensorDeviceClass.MOTION))
        elif "BinaryInput" in dtype:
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


class xcSmokeSensor(XComfortDeviceEntity, BinarySensorEntity):
    """A smoke detector. is_on True means smoke detected.

    The mapping fails safe: an unknown or unreadable value reports None
    (unknown) rather than False, so a smoke state the controller words in a way
    this code does not recognise is never shown as 'no smoke'.
    """

    _attr_device_class = BinarySensorDeviceClass.SMOKE

    @property
    def is_on(self):
        value = self._value
        if value is None:
            return None
        text = str(value).strip().upper()
        if not text or text == "?":
            return None
        negated = any(neg in text for neg in SMOKE_NEGATIONS)
        if not negated and any(tok in text for tok in SMOKE_ALARM_TOKENS):
            return True
        if any(tok in text for tok in SMOKE_OK_TOKENS):
            return False
        _LOGGER.warning(
            "xcSmokeSensor %s: unrecognised value %r, reporting unknown", self.name, value
        )
        return None

    @property
    def extra_state_attributes(self):
        attrs = super().extra_state_attributes
        # The controller's raw text, so the real wording is visible even when
        # is_on falls back to unknown.
        attrs["Raw value"] = self._value
        return attrs
