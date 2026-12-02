###Version 1.3.7
import logging

from datetime import timedelta
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.exceptions import ConfigEntryAuthFailed

#from xcomfortshc import xcomfortAPI
from .xcomfortAPI import xcomfortAPI

from .const import DOMAIN, zone_unique_id
_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["sensor", "binary_sensor", "light", "switch", "button", "cover", "climate"]

async def async_setup(hass, config):
    return True

def _migrate_unique_id(hass, config_entry):
    """Move an entry from the old bare-URL unique id to URL + zone.

    Entries made before several zones per SHC were supported used the URL
    alone, so re-adding the same zone would not be caught as a duplicate.
    """
    url = config_entry.data.get("url")
    new_id = zone_unique_id(url, config_entry.data.get("zone"))
    if config_entry.unique_id != url or config_entry.unique_id == new_id:
        return
    for other in hass.config_entries.async_entries(DOMAIN):
        if other.unique_id == new_id:
            _LOGGER.warning("Not migrating %s: %s is already in use", config_entry.title, new_id)
            return
    _LOGGER.debug("Migrating unique id %s -> %s", url, new_id)
    hass.config_entries.async_update_entry(config_entry, unique_id=new_id)


async def async_setup_entry(hass, config_entry):
    _migrate_unique_id(hass, config_entry)

    websession = async_get_clientsession(hass)
    coordinator = XCDataUpdateCoordinator(hass, websession, config_entry.data["url"],config_entry.data["zone"],
        config_entry.data["username"], config_entry.data["password"], config_entry.data["scan_interval"])
    await coordinator.xc.connect()
    await coordinator.async_refresh()

    # One coordinator per config entry, so several zones of the same SHC (each
    # its own entry) can coexist instead of overwriting a single slot.
    hass.data.setdefault(DOMAIN, {})[config_entry.entry_id] = coordinator

    await hass.config_entries.async_forward_entry_setups(config_entry, PLATFORMS)

    # The service is global, not per entry; register it once and let it dump
    # every configured coordinator.
    if not hass.services.has_service(DOMAIN, "save_status_files"):
        async def async_save_status_files(service_call):
            coordinators = hass.data.get(DOMAIN, {}).values()
            multiple = len(coordinators) > 1
            for coord in coordinators:
                # Keep the plain filenames for a single entry; disambiguate by
                # zone only when more than one entry would clobber them.
                suffix = f"_{coord.xc.zone}" if multiple else ""
                await coord.xc.debug(hass.config.path(), suffix)

        hass.services.async_register(DOMAIN, "save_status_files", async_save_status_files)
    return True

async def async_unload_entry(hass, config_entry):
    """Unload the entry so it can be reloaded or removed without restarting HA."""
    unloaded = await hass.config_entries.async_unload_platforms(config_entry, PLATFORMS)
    if unloaded:
        hass.data[DOMAIN].pop(config_entry.entry_id, None)
        # Remove the shared service only once the last entry is gone.
        if not hass.data[DOMAIN]:
            hass.services.async_remove(DOMAIN, "save_status_files")
            hass.data.pop(DOMAIN, None)
    return unloaded

class XCDataUpdateCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, session, url, zone, username, password, scan_interval,  ):
        stat_interval = 60 // scan_interval
        if stat_interval == 0:
            stat_interval = 1
        self.xc = xcomfortAPI(session, url, zone, username, password, stat_interval)
        super().__init__(hass, _LOGGER, name=f"{DOMAIN} {zone}", update_interval=timedelta(seconds=scan_interval))

    async def _async_update_data(self):
        try:
            await self.xc.get_statuses()
        except ConfigEntryAuthFailed:
            raise
        except Exception as err:
            raise UpdateFailed(f"Error talking to the xComfort SHC: {err}") from err
        # query() falls back to [{}] when the SHC cannot be reached, which is
        # truthy, so the emptiness has to be checked one level down as well.
        # Without this the coordinator reports success on a connection error and
        # every entity reads None while still claiming to be available.
        if not self.xc.devices or not self.xc.devices[0]:
            raise UpdateFailed("Invalid sensors data")
        return self.xc.devices
