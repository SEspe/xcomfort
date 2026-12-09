"""Sensor platform: temperatures, meters, wheels and battery diagnostics."""

import logging

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTemperature,
)
from homeassistant.helpers.entity import EntityCategory

from .const import DOMAIN
from .entity import XComfortDeviceEntity, XComfortEntity, zone_battery_devices

_LOGGER = logging.getLogger(__name__)


def clean(value):
    """Normalise a value the SHC reports.

    It pads some of them, ' Very Weak' for a signal or a doubled space inside a
    device name, and that padding ends up in entity names and attributes.
    """
    if value is None:
        return None
    return " ".join(str(value).split()) or None


# Device types the SHC reports that map straight onto a numeric sensor, as
# type substring -> (device class, state class, unit, icon, display precision).
# A device class already implies an icon and a precision, so those two are only
# spelled out for the type that has no device class.
#
# WheelSensor is the adjustment wheel on a room thermostat: it reports how far
# the wheel has been turned, so the value is a relative offset in degrees
# (-3.1 as readily as 3.1) rather than an absolute temperature. It gets no
# device class for that reason.
SENSOR_TYPES = {
    "HumiditySensor": (SensorDeviceClass.HUMIDITY, SensorStateClass.MEASUREMENT, PERCENTAGE, None, None),
    "EnergyConsumptionMeter": (SensorDeviceClass.ENERGY, SensorStateClass.TOTAL_INCREASING, UnitOfEnergy.KILO_WATT_HOUR, None, None),
    "PowerConsumptionMeter": (SensorDeviceClass.POWER, SensorStateClass.MEASUREMENT, UnitOfPower.WATT, None, None),
    "WheelSensor": (None, SensorStateClass.MEASUREMENT, UnitOfTemperature.CELSIUS, "mdi:knob", 1),
}


async def async_setup_entry(hass, config_entry, async_add_entities):
    coordinator = hass.data[DOMAIN][config_entry.entry_id]
    entities = []
    for index, device in enumerate(coordinator.data):
        name = clean(device['name']) or device['id']
        if "Temp" in device['type']:
            # The channel suffix is kept. A room thermostat exposes both a
            # TemperatureSensor "(temperature)" and a WheelSensor "(adjustment)"
            # under one device name, so stripping it off the reading left the two
            # entities telling apart only by the wheel having a suffix. The SHC
            # emits both suffixes in English whatever its display language.
            entities.append(xcTemperature(coordinator, index, device['id'], name))
            continue
        for type_name, config in SENSOR_TYPES.items():
            if type_name in device['type']:
                entities.append(xcSensor(coordinator, index, device['id'], name, *config))
                break

    # Battery and signal state belong to the physical unit, not to the
    # datapoints it exposes, so these come from the diagnostics call. Only the
    # units with a device in the selected zones get a battery sensor.
    batteries = zone_battery_devices(coordinator.data, coordinator.xc.get_battery_devices())
    for uid, device in batteries.items():
        entities.append(xcBattery(coordinator, uid, device['name']))
    if coordinator.xc.get_battery_status():
        entities.append(xcBatteryStatus(coordinator))

    async_add_entities(entities)


class xcTemperature(XComfortDeviceEntity, SensorEntity):

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS

    @property
    def native_value(self):
        try:
            return float(self._value)
        except (TypeError, ValueError):
            return None

    @property
    def extra_state_attributes(self):
        attrs = super().extra_state_attributes
        log = self.xc.log_stats
        base_id = self._stats_key.replace("xCo", "hdm:xComfort Adapter")
        # The thermostat set-point and wheel position live on sibling datapoints
        # of the same adapter (_vp and _ta instead of _u0).
        temp_pos = log.get(base_id.replace("_u0", "_vp"), {}).get("eventLog")
        temp_set = log.get(base_id.replace("_u0", "_ta"), {}).get("eventLog")
        if temp_set is not None:
            attrs["Set Temperature"] = temp_set
            attrs["Position:"] = temp_pos
        return attrs


class xcSensor(XComfortDeviceEntity, SensorEntity):
    """A read-only numeric device the SHC exposes as a plain value."""

    def __init__(self, coordinator, index, device_id, name, device_class, state_class,
                 unit, icon, precision):
        super().__init__(coordinator, index, device_id, name)
        self._attr_device_class = device_class
        self._attr_state_class = state_class
        self._attr_native_unit_of_measurement = unit
        self._attr_icon = icon
        self._attr_suggested_display_precision = precision
        _LOGGER.debug("xcSensor.init() %s", name)

    @property
    def native_value(self):
        try:
            return float(self._value)
        except (TypeError, ValueError):
            return None


class xcBattery(XComfortEntity, SensorEntity):
    """Battery state of one battery powered device, as reported by the SHC.

    The controller only reports a coarse level as text, the same one its web
    interface shows, and two different poweredId values both come back as
    'Good'. There is nothing there to turn into a battery percentage, so the
    text is passed through and the id is kept as an attribute.
    """

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, device_uid, name):
        super().__init__(coordinator, (clean(name) or device_uid) + " battery",
                         device_uid + "_battery")
        self._device_uid = device_uid
        _LOGGER.debug("xcBattery.init() %s", self.name)

    @property
    def device(self):
        return self.xc.physical_devices.get(self._device_uid, {})

    @property
    def icon(self):
        return "mdi:battery-unknown" if self.native_value is None else "mdi:battery"

    @property
    def native_value(self):
        return clean(self.device.get('powered'))

    @property
    def extra_state_attributes(self):
        device = self.device
        return {"Battery id": clean(device.get('poweredId')),
                "Signal": clean(device.get('rssi')),
                "Signal id": clean(device.get('rssiId')),
                "Device type": clean(device.get('type')),
                "Serial number": clean(device.get('serialNr'))}


class xcBatteryStatus(XComfortEntity, SensorEntity):
    """The controller's battery summary for the whole installation."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator):
        super().__init__(coordinator, "xComfort batteries", "xcomfort_batteries")
        _LOGGER.debug("xcBatteryStatus.init() %s", self.name)

    @property
    def status(self):
        return self.xc.get_battery_status()

    @property
    def icon(self):
        if clean(self.status.get('statusColor')) == 'green':
            return "mdi:battery-check"
        return "mdi:battery-alert"

    @property
    def native_value(self):
        return clean(self.status.get('statusValue'))

    @property
    def extra_state_attributes(self):
        return {"Status color": clean(self.status.get('statusColor'))}
