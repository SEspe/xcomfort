"""The xComfort SHC integration: one config entry per SHC, any number of zones."""

import logging
import re
from datetime import timedelta
from urllib.parse import urlparse

from homeassistant.config_entries import SOURCE_IGNORE
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DOMAIN
from .entity import zone_battery_devices
from .settings import (
    CONF_PASSWORD,
    CONF_URL,
    CONF_USERNAME,
    entry_heating,
    entry_scan_interval,
    entry_zones,
    merge_options,
    v1_to_v2,
)
from .xcomfortAPI import xcomfortAPI

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["sensor", "binary_sensor", "light", "switch", "button", "cover", "climate"]

# Entries whose options changed and whose unselected zones' entities should be
# removed once the entry is set up again.
PRUNE_KEY = f"{DOMAIN}_prune"


async def async_setup(hass, config):
    await _async_merge_v1_entries(hass)
    return True


async def _async_merge_v1_entries(hass):
    """Fold several v1 per-zone entries of one SHC into a single v2 entry.

    Runs before any entry is set up. The first entry of each SHC is kept and
    takes over the zones, heating zones and entities of the others, which are
    then removed. Entities keep their unique ids and entity ids, so history,
    names and automations survive. A lone v1 entry is left to
    async_migrate_entry.
    """
    groups = {}
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.version == 1 and entry.source != SOURCE_IGNORE and CONF_URL in entry.data:
            groups.setdefault(entry.data[CONF_URL], []).append(entry)

    registry = er.async_get(hass)
    for url, entries in groups.items():
        if len(entries) < 2:
            continue
        primary, others = entries[0], entries[1:]
        data, options = v1_to_v2(primary.data)
        for other in others:
            options = merge_options(options, v1_to_v2(other.data)[1])
            for entity in er.async_entries_for_config_entry(registry, other.entry_id):
                registry.async_update_entity(entity.entity_id, config_entry_id=primary.entry_id)
        hass.config_entries.async_update_entry(
            primary, data=data, options=options, unique_id=url,
            title="xComfort SHC", version=2,
        )
        for other in others:
            await hass.config_entries.async_remove(other.entry_id)
        _LOGGER.info(
            "Merged %d xComfort entries for %s into one (zones %s)",
            len(entries), url, ", ".join(options["zones"]),
        )


async def async_migrate_entry(hass, config_entry):
    """v1 (one entry per zone) -> v2 (one entry per SHC, zones in options)."""
    if config_entry.version == 1:
        data, options = v1_to_v2(config_entry.data)
        hass.config_entries.async_update_entry(
            config_entry, data=data, options=options,
            unique_id=data[CONF_URL], version=2,
        )
        _LOGGER.debug("Migrated %s to version 2", config_entry.title)
    return config_entry.version <= 2


async def async_setup_entry(hass, config_entry):
    websession = async_get_clientsession(hass)
    coordinator = XCDataUpdateCoordinator(
        hass, websession,
        config_entry.data[CONF_URL], entry_zones(config_entry),
        config_entry.data[CONF_USERNAME], config_entry.data[CONF_PASSWORD],
        entry_scan_interval(config_entry),
    )
    await coordinator.xc.connect()
    # Raises ConfigEntryNotReady if the SHC does not answer, so HA retries
    # the setup later instead of creating entities without data.
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[config_entry.entry_id] = coordinator

    await hass.config_entries.async_forward_entry_setups(config_entry, PLATFORMS)

    # After an options change the entry is reloaded: entities of added zones
    # appear, and the entities of removed zones are cleaned up here.
    if config_entry.entry_id in hass.data.get(PRUNE_KEY, set()):
        hass.data[PRUNE_KEY].discard(config_entry.entry_id)
        _async_prune_unclaimed(hass, config_entry, coordinator)
    config_entry.async_on_unload(config_entry.add_update_listener(_async_options_updated))

    # The service is global, not per entry; register it once and let it dump
    # every configured SHC.
    if not hass.services.has_service(DOMAIN, "save_status_files"):
        async def async_save_status_files(service_call):
            coordinators = hass.data.get(DOMAIN, {}).values()
            multiple = len(coordinators) > 1
            for coord in coordinators:
                # Keep the plain filenames for a single SHC; disambiguate by
                # host only when more than one would clobber them.
                suffix = "_" + _host_slug(coord.xc.url) if multiple else ""
                await coord.xc.debug(hass.config.path(), suffix)

        hass.services.async_register(DOMAIN, "save_status_files", async_save_status_files)
    return True


async def _async_options_updated(hass, config_entry):
    hass.data.setdefault(PRUNE_KEY, set()).add(config_entry.entry_id)
    await hass.config_entries.async_reload(config_entry.entry_id)


def _async_prune_unclaimed(hass, config_entry, coordinator):
    """Remove this entry's entities that no selected zone provides.

    Unticking a zone only stops its entities being set up; their registry
    entries would stay behind as unavailable. Runs only after an options change,
    never on an ordinary restart, so a short SHC outage cannot delete entities.
    """
    keep = {d["id"] for d in coordinator.data if isinstance(d, dict) and d.get("id")}
    keep |= {s["id"] for s in coordinator.xc.scenes if isinstance(s, dict) and s.get("id")}
    batteries = zone_battery_devices(coordinator.data, coordinator.xc.get_battery_devices())
    keep |= {f"{uid}_battery" for uid in batteries}
    if coordinator.xc.get_battery_status():
        keep.add("xcomfort_batteries")
    keep |= {h["radiator"] for h in entry_heating(config_entry) if h.get("radiator")}

    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, config_entry.entry_id):
        if entity.unique_id not in keep:
            _LOGGER.info("Removing %s: its zone is no longer selected", entity.entity_id)
            registry.async_remove(entity.entity_id)


def _host_slug(url):
    return re.sub(r"\W+", "_", urlparse(url).netloc or url).strip("_")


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
    def __init__(self, hass, session, url, zones, username, password, scan_interval):
        stat_interval = max(1, 60 // scan_interval)
        self.xc = xcomfortAPI(session, url, zones, username, password, stat_interval)
        super().__init__(hass, _LOGGER, name=f"{DOMAIN} {url}",
                         update_interval=timedelta(seconds=scan_interval))

    async def _async_update_data(self):
        try:
            await self.xc.get_statuses()
        except ConfigEntryAuthFailed:
            raise
        except Exception as err:
            raise UpdateFailed(f"Error talking to the xComfort SHC: {err}") from err
        # The API drops the placeholder rows query() returns when the SHC
        # cannot be reached. Fail only when no zone answered at all: a zone
        # with no devices of its own (its devices sit in another zone) is a
        # valid answer and sets up with no entities.
        if not self.xc.devices and not self.xc.reply_received:
            raise UpdateFailed("No reply from the SHC")
        return self.xc.devices
