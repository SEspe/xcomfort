"""Shared base classes for the xComfort entities.

Every platform used to spell out the same boilerplate: ``should_poll`` False,
``available`` from ``coordinator.last_update_success``, an ``async_added_to_hass``
that registers a coordinator listener, and an ``extra_state_attributes`` that
pulls the SHC message-log stats. All of that lives here now.

``CoordinatorEntity`` already provides ``should_poll``, ``available`` (exactly
``coordinator.last_update_success``) and the listener that rewrites state on
each refresh, so the base classes below only add what is specific to xComfort.
"""

from homeassistant.helpers.update_coordinator import CoordinatorEntity

# The SHC message-log diagnostics (log_stats) are keyed by an adapter id that
# is the device's own id with this prefix swapped in.
_STATS_KEY_FROM = "xCo"
_STATS_KEY_TO = "hdm:xComfort Adapter"


def adapter_number(text):
    """The adapter number in an SHC id.

    A device id such as 'xCo:5618956_u0' and a physical unit uid such as
    'hdm:xComfort Adapter:5618956' share the number 5618956.
    """
    return str(text).rsplit(":", 1)[-1].split("_")[0]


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

    The row is found by the device id. The position handed out at setup is
    tried first, since the list keeps its order between refreshes; if the row
    there is a different device (a zone failed to load, or the SHC's list
    changed) the list is searched. Access goes through ``_row`` / ``_value`` so
    a missing device degrades to an unknown value instead of raising.
    """

    def __init__(self, coordinator, index, device_id, name):
        super().__init__(coordinator, name, device_id)
        self._index = index
        self._device_id = device_id

    @property
    def _row(self):
        data = self.coordinator.data
        if not isinstance(data, list):
            return {}
        if 0 <= self._index < len(data):
            row = data[self._index]
            if isinstance(row, dict) and row.get("id") == self._device_id:
                return row
        for index, row in enumerate(data):
            if isinstance(row, dict) and row.get("id") == self._device_id:
                self._index = index
                return row
        return {}

    @property
    def _value(self):
        return self._row.get("value")


def zone_battery_devices(devices, batteries):
    """The battery units that have a device in the selected zones.

    ``devices`` is the zone device list, ``batteries`` the physical units keyed
    by uid. A unit is kept when its adapter number matches a device's.
    """
    adapters = {
        adapter_number(d["id"]) for d in devices if isinstance(d, dict) and d.get("id")
    }
    return {uid: dev for uid, dev in batteries.items() if adapter_number(uid) in adapters}
