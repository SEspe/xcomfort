"""Where a config entry keeps its settings, and the conversion from v1.

Version 2 (one entry per SHC):
  data:    url, username, password            (the connection)
  options: zones          list of SHC zone ids (hz_x) to read
           scan_interval  seconds between polls
           heating        list of {"zone", "radiator", "room"} thermostats

Version 1 was one entry per zone, with everything in data: ``zone`` and the
flat ``heating_zone<N>`` / ``heating_zone<N>_radiator`` keys, where slot 0 was
the room thermostat.
"""

CONF_URL = "url"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"
CONF_ZONES = "zones"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_HEATING = "heating"

DEFAULT_SCAN_INTERVAL = 5

# How many v1 heating slots there could be (the old climate platform read up to
# heating_zone9).
_V1_HEATING_SLOTS = 10


def entry_zones(entry):
    return list(entry.options.get(CONF_ZONES, []))


def entry_scan_interval(entry):
    return entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)


def entry_heating(entry):
    return list(entry.options.get(CONF_HEATING, []))


def v1_to_v2(data):
    """Split a v1 entry's data into (data, options) of the v2 layout."""
    heating = []
    for n in range(_V1_HEATING_SLOTS):
        zone = data.get(f"heating_zone{n}", "")
        if zone:
            heating.append({
                "zone": zone,
                "radiator": data.get(f"heating_zone{n}_radiator", ""),
                "room": n == 0,
            })
    new_data = {
        CONF_URL: data[CONF_URL],
        CONF_USERNAME: data.get(CONF_USERNAME, ""),
        CONF_PASSWORD: data.get(CONF_PASSWORD, ""),
    }
    options = {
        CONF_ZONES: [data["zone"]] if data.get("zone") else [],
        CONF_SCAN_INTERVAL: data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
        CONF_HEATING: heating,
    }
    return new_data, options


def merge_options(first, second):
    """Combine the v2 options of two entries for the same SHC."""
    zones = list(first[CONF_ZONES])
    zones += [z for z in second[CONF_ZONES] if z not in zones]
    heating = list(first[CONF_HEATING])
    seen = {(h["zone"], h["radiator"]) for h in heating}
    heating += [h for h in second[CONF_HEATING] if (h["zone"], h["radiator"]) not in seen]
    return {
        CONF_ZONES: zones,
        # The shorter interval, so no zone polls slower than before.
        CONF_SCAN_INTERVAL: min(first[CONF_SCAN_INTERVAL], second[CONF_SCAN_INTERVAL]),
        CONF_HEATING: heating,
    }
