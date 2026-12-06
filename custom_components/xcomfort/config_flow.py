"""Config flow for the xComfort SHC integration.

Two steps: first the connection (URL + credentials + scan interval), which is
used to log in and pull the zone list from the SHC, then a zone step whose
dropdowns are populated from that list instead of free text.
"""

from homeassistant import config_entries
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
import aiohttp
import voluptuous as vol
import logging

from .const import DOMAIN, zone_unique_id
from .xcomfortAPI import xcomfortAPI

_LOGGER = logging.getLogger(__name__)

# Number of optional heating zones offered on the zone step; matches the
# climate platform, which reads heating_zone0..N from the entry.
_HEATING_ZONE_SLOTS = 6

STEP_USER_SCHEMA = vol.Schema(
    {
        vol.Required("url", default="http://10.0.0.20"): str,
        vol.Required("username", default="admin1"): str,
        vol.Required("password", default=""): str,
        vol.Required("scan_interval", default=5): int,
    }
)

REAUTH_SCHEMA = vol.Schema(
    {
        vol.Required("password"): str,
    }
)


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self):
        self._connection = {}
        self._zones = []

    async def async_step_user(self, user_input=None):
        """First step: connect to the SHC and fetch its zone list."""
        errors = {}

        if user_input is not None:
            zones, error = await self._async_fetch_zones(
                user_input["url"], user_input["username"], user_input["password"]
            )
            if error is None:
                self._connection = user_input
                self._zones = zones
                return await self.async_step_zone()
            errors["base"] = error

        return self.async_show_form(
            step_id="user", data_schema=STEP_USER_SCHEMA, errors=errors
        )

    async def async_step_zone(self, user_input=None):
        """Second step: pick the zone (and optional heating zones) from a list."""
        if user_input is not None:
            data = {**self._connection, **user_input}
            zone_id = data["zone"]

            # The unique id is URL + zone, so several zones of the same SHC can
            # each be their own entry. URL alone would abort the second zone
            # with already_configured.
            await self.async_set_unique_id(
                zone_unique_id(data["url"], zone_id), raise_on_progress=False
            )
            self._abort_if_unique_id_configured()
            # Entries from before the URL + zone unique id still carry the bare
            # URL until they are next set up and migrated, so match those on
            # their data as well.
            for entry in self._async_current_entries(include_ignore=False):
                if entry.data.get("url") == data["url"] and entry.data.get("zone") == zone_id:
                    return self.async_abort(reason="already_configured")

            return self.async_create_entry(title=self._entry_title(zone_id), data=data)

        return self.async_show_form(step_id="zone", data_schema=self._zone_schema())

    def _zone_schema(self):
        schema = {vol.Required("zone"): self._zone_selector()}
        for n in range(_HEATING_ZONE_SLOTS):
            schema[vol.Optional(f"heating_zone{n}", default="")] = self._zone_selector(
                include_empty=True
            )
            schema[vol.Optional(f"heating_zone{n}_radiator", default="")] = str
        return vol.Schema(schema)

    def _zone_selector(self, include_empty=False):
        """A dropdown of the SHC's zones, labelled 'Name (hz_x)'."""
        options = []
        if include_empty:
            # Lets an optional heating-zone slot be left unset.
            options.append(SelectOptionDict(value="", label="—"))
        for zone in self._zones:
            zid = zone.get("zoneId", "")
            options.append(
                SelectOptionDict(value=zid, label=f'{zone.get("zoneName", zid)} ({zid})')
            )
        return SelectSelector(
            SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
        )

    def _entry_title(self, zone_id):
        zone_name = next(
            (z.get("zoneName") for z in self._zones if z.get("zoneId") == zone_id),
            zone_id,
        )
        return f"xComfort {zone_name}"

    async def _async_fetch_zones(self, url, username, password):
        """Return (zones, error_key): the SHC's zone list, or an error to show."""
        session = async_get_clientsession(self.hass)
        api = xcomfortAPI(session, url, "", username, password, 1)
        try:
            await api.connect()
            await api.get_zones()
        except ConfigEntryAuthFailed:
            return [], "invalid_auth"
        except (ConfigEntryNotReady, aiohttp.ClientError) as err:
            _LOGGER.error("Zone fetch: cannot reach SHC: %s", err)
            return [], "cannot_connect"

        zones = api.zones_list
        # query() degrades to [{}] on a connection error rather than raising, so
        # an empty or placeholder list means the call did not really succeed.
        if not isinstance(zones, list) or not zones or not zones[0].get("zoneId"):
            return [], "cannot_connect"
        return zones, None

    async def _async_check_credentials(self, url, username, password):
        """Return an error key if the SHC rejects these credentials, else None."""
        session = async_get_clientsession(self.hass)
        auth = aiohttp.BasicAuth(login=username, password=password)
        try:
            async with session.get(url, auth=auth) as response:
                if response.status == 401:
                    return "invalid_auth"
                if response.status != 200:
                    _LOGGER.error(
                        "Reauth check: SHC responded with status %s", response.status
                    )
                    return "cannot_connect"
        except aiohttp.ClientError as err:
            _LOGGER.error("Reauth check: cannot reach SHC: %s", err)
            return "cannot_connect"
        return None

    async def async_step_reauth(self, entry_data):
        """Triggered when the SHC rejects the stored credentials."""
        self._reauth_entry = self.hass.config_entries.async_get_entry(
            self.context["entry_id"]
        )
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        """Ask for a new password and verify it against the SHC."""
        entry = self._reauth_entry
        errors = {}

        if user_input is not None:
            error = await self._async_check_credentials(
                entry.data["url"], entry.data["username"], user_input["password"]
            )
            if error is None:
                self.hass.config_entries.async_update_entry(
                    entry, data={**entry.data, "password": user_input["password"]}
                )
                await self.hass.config_entries.async_reload(entry.entry_id)
                return self.async_abort(reason="reauth_successful")
            errors["base"] = error

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=REAUTH_SCHEMA,
            description_placeholders={"username": entry.data["username"]},
            errors=errors,
        )
