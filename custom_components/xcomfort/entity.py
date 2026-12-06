"""Shared base classes for the xComfort entities.

Every platform used to spell out the same boilerplate: ``should_poll`` False,
``available`` from ``coordinator.last_update_success``, an ``async_added_to_hass``
that registers a coordinator listener, and an ``extra_state_attributes`` that
pulls the SHC message-log stats. All of that lives here now.

``CoordinatorEntity`` already provides ``should_poll``, ``available`` (exactly
``coordinator.last_update_success``) and the listener that rewrites state on
each refresh, so the base classes below only add what is specific to xComfort.
"""

import logging

from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

# The SHC message-log diagnostics (log_stats) are keyed by an adapter id that
# is the device's own id with this prefix swapped in.
_STATS_KEY_FROM = "xCo"
_STATS_KEY_TO = "hdm:xComfort Adapter"


def unclaimed(hass, config_entry, platform, entities):
    """Drop the entities another config entry already owns.

    Several zones of one SHC are separate entries, but battery and system
    diagnostics cover the whole SHC, and a device, scene or radiator can be
    listed in more than one zone. Each entry would then build the same unique
    id, and Home Assistant would reject every copy after the first with an
    error. The entry that registered an id first keeps it; the others skip it.
    """
    registry = er.async_get(hass)
    kept = []
    for entity in entities:
        entity_id = registry.async_get_entity_id(platform, DOMAIN, entity.unique_id)
        if entity_id is not None:
            owner = registry.async_get(entity_id).config_entry_id
            if owner != config_entry.entry_id:
                _LOGGER.debug(
                    "%s %s is already provided by another entry, skipping",
                    platform, entity.unique_id,
                )
                continue
        kept.append(entity)
    return kept


class XComfortEntity(CoordinatorEntity):
    """Common wiring for every xComfort entity."""

    def __init__(self, coordinator, name, unique_id):
        super().__init__(coordinator)
        self._attr_name = name
        self._attr_unique_id = unique_id

    @property
    def xc(self):
        """The xcomfortAPI instance behind the coordinator."""
        return self.coordinator.xc


class XComfortLogStatsEntity(XComfortEntity):
    """Adds the SHC message-log attributes shared by most entities."""

    @property
    def _stats_key(self):
        """The log_stats key for this entity; its device id by default."""
        return str(self._attr_unique_id)

    def _log_stats(self):
        stats_id = self._stats_key.replace(_STATS_KEY_FROM, _STATS_KEY_TO)
        log_stats = self.xc.log_stats
        stats = log_stats.get(stats_id) if isinstance(log_stats, dict) else None
        return stats if isinstance(stats, dict) else {}

    @property
    def extra_state_attributes(self):
        stats = self._log_stats()
        return {
            "Messages per day": stats.get("msgsPerDay", ""),
            "Last message": stats.get("lastMsgTimeStamp", ""),
        }


class XComfortDeviceEntity(XComfortLogStatsEntity):
    """An entity backed by one row of ``coordinator.data``.

    The row is addressed by its position in the device list, the index handed
    out while the platform iterates the list at setup. Access goes through
    ``_row`` / ``_value`` so a short or missing list degrades to an unknown
    value instead of raising.
    """

    def __init__(self, coordinator, index, device_id, name):
        super().__init__(coordinator, name, device_id)
        self._index = index
        self._device_id = device_id

    @property
    def _row(self):
        try:
            return self.coordinator.data[self._index]
        except (IndexError, KeyError, TypeError):
            return {}

    @property
    def _value(self):
        return self._row.get("value")
