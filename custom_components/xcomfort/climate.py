"""Climate platform: radiator thermostats, one per configured heating zone."""

import logging

from homeassistant.core import callback
from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, PRECISION_HALVES, UnitOfTemperature
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

# Heating zones are configured as flat heating_zone<N> / heating_zone<N>_radiator
# keys in the config entry. Only the first (zone 0) is a room thermostat whose
# current temperature sits on the _u12 datapoint; the rest read _u0.
_MAX_HEATING_ZONES = 10


async def async_setup_entry(hass, config_entry, async_add_entities):
    coordinator = hass.data[DOMAIN][config_entry.entry_id]
    await coordinator.xc.get_zones()

    entities = []
    for n in range(_MAX_HEATING_ZONES):
        zone_id = config_entry.data.get(f"heating_zone{n}", "")
        if not zone_id:
            continue
        radiator = config_entry.data.get(f"heating_zone{n}_radiator", "")
        zone = next((z for z in coordinator.xc.zones_list if z['zoneId'] == zone_id), None)
        if zone is None:
            _LOGGER.warning("Heating zone %s not found on the SHC", zone_id)
            continue
        is_room_thermostat = (n == 0)
        entities.append(
            xcThermostat(coordinator, radiator, zone['zoneName'], zone_id, is_room_thermostat)
        )
    async_add_entities(entities)


class xcThermostat(CoordinatorEntity, ClimateEntity):
    _attr_target_temperature_step = PRECISION_HALVES
    _attr_hvac_mode = None
    _attr_hvac_modes = [HVACMode.HEAT, HVACMode.OFF]
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_max_temp = 24
    _attr_min_temp = 12
    _attr_icon = "mdi:thermometer-lines"
    _enable_turn_on_off_backwards_compatibility = False

    def __init__(self, coordinator, id, name, heating_zone, rm):
        super().__init__(coordinator)
        self.id = id
        self._attr_unique_id = 'climate' + id
        self._attr_name = name
        self.last_message_time = ''
        self.messages_per_day = ''
        self.temp_pos = 0
        self._heating_zone = heating_zone
        self._rm = rm
        coordinator.xc.add_heating_zone(heating_zone)
        self._update_attr()

    async def async_set_temperature(self, **kwargs):
        await self.coordinator.xc.set_temperature(self._heating_zone, kwargs.get(ATTR_TEMPERATURE))
        self.async_write_ha_state()

    async def async_set_hvac_mode(self, hvac_mode):
        heating = hvac_mode == HVACMode.HEAT
        if await self.coordinator.xc.set_heatingmode(self._heating_zone, heating):
            self._attr_hvac_mode = hvac_mode
        else:
            _LOGGER.error("Can't set hvac mode %s", self._heating_zone)
        self.async_write_ha_state()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._update_attr()
        self.async_write_ha_state()

    @callback
    def _update_attr(self) -> None:
        # The room thermostat reports its temperature on the _u12 datapoint,
        # a plain radiator on _u0.
        suffix = '_u12' if self._rm else '_u0'
        self._attr_current_temperature = self._datapoint_value('xCo:' + self.id + suffix)

        status = self.coordinator.xc.heating_status.get(self._heating_zone, {})
        if status.get('heating') == 'heating':
            self._attr_hvac_mode = HVACMode.HEAT
            self._attr_target_temperature = float(status['setpoint'])
        elif status:
            self._attr_hvac_mode = HVACMode.OFF
            self._attr_target_temperature = None
        else:
            self._attr_hvac_mode = None
            self._attr_target_temperature = None

    def _datapoint_value(self, datapoint_id):
        try:
            dev = next(x for x in self.coordinator.data if x['id'] == datapoint_id)
            return float(dev['value'])
        except (StopIteration, KeyError, TypeError, ValueError):
            return None

    @property
    def extra_state_attributes(self):
        stats_id = ('xCo:' + self.id + '_vp').replace('xCo', 'hdm:xComfort Adapter')
        entry = self.coordinator.xc.log_stats.get(stats_id, {})
        self.messages_per_day = entry.get('msgsPerDay', '0')
        self.last_message_time = entry.get('lastMsgTimeStamp', self.last_message_time)
        try:
            self.temp_pos = float(entry['eventLog'])
        except (KeyError, TypeError, ValueError):
            self.temp_pos = 0
        return {
            'Messages per day': self.messages_per_day,
            'Last message': self.last_message_time,
            'Position:': self.temp_pos,
        }
