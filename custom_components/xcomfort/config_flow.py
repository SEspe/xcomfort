"""Config and options flow for the xComfort SHC integration.

One entry per SHC. Setup logs in once, pulls the SHC's zone list and lets the
user tick any number of zones, then configure the heating zones. Zones and
heating zones can be changed later under Configure, without logging in again.
"""

import logging

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .const import DOMAIN
from .settings import (
    CONF_HEATING,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_URL,
    CONF_USERNAME,
    CONF_ZONES,
    DEFAULT_SCAN_INTERVAL,
    entry_heating,
    entry_scan_interval,
    entry_zones,
)
from .xcomfortAPI import xcomfortAPI

_LOGGER = logging.getLogger(__name__)

# Heating-zone slots shown on the heating step. There is always at least one
# free slot, so a further heating zone can be added later.
_MIN_HEATING_SLOTS = 6

STEP_USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_URL, default="http://10.0.0.20"): str,
        vol.Required(CONF_USERNAME, default="admin1"): str,
        vol.Required(CONF_PASSWORD, default=""): str,
        vol.Required(CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL): int,
    }
)

REAUTH_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_PASSWORD): str,
    }
)


async def _async_fetch_zones(hass, url, username, password):
    """Return (zones, error_key): the SHC's zone list, or an error to show."""
    session = async_get_clientsession(hass)
    api = xcomfortAPI(session, url, [], username, password, 1)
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
    if not isinstance(zones, list):
        return [], "cannot_connect"
    zones = [z for z in zones if isinstance(z, dict) and z.get("zoneId")]
    if not zones:
        return [], "cannot_connect"
    return zones, None


def _zone_options(zones, include_empty=False):
    """Dropdown options for the SHC's zones, labelled 'Name (hz_x)'."""
    options = []
    if include_empty:
        # Lets an optional heating-zone slot be left unset.
        options.append(SelectOptionDict(value="", label="—"))
    for zone in zones:
        zid = zone.get("zoneId", "")
        options.append(SelectOptionDict(value=zid, label=f'{zone.get("zoneName", zid)} ({zid})'))
    return options


def _zones_schema(zones, selected, scan_interval=None):
    schema = {
        vol.Required(CONF_ZONES, default=selected): SelectSelector(
            SelectSelectorConfig(
                options=_zone_options(zones),
                multiple=True,
                mode=SelectSelectorMode.LIST,
            )
        ),
    }
    if scan_interval is not None:
        schema[vol.Required(CONF_SCAN_INTERVAL, default=scan_interval)] = int
    return vol.Schema(schema)


def _heating_slot_count(heating):
    return max(_MIN_HEATING_SLOTS, len(heating) + 1)


def _heating_schema(zones, heating):
    """One slot per heating zone: the zone, its radiator/RM id, and whether
    the device is a room thermostat (RM)."""
    zone_select = SelectSelector(
        SelectSelectorConfig(
            options=_zone_options(zones, include_empty=True),
            mode=SelectSelectorMode.DROPDOWN,
        )
    )
    schema = {}
    for n in range(_heating_slot_count(heating)):
        current = heating[n] if n < len(heating) else {}
        schema[vol.Optional(f"heating_zone{n}", default=current.get("zone", ""))] = zone_select
        schema[vol.Optional(f"heating_zone{n}_radiator", default=current.get("radiator", ""))] = str
        schema[vol.Optional(f"heating_zone{n}_room", default=current.get("room", False))] = bool
    return vol.Schema(schema)


def _heating_from_input(user_input):
    """The filled-in heating slots as a list of {zone, radiator, room}."""
    heating = []
    n = 0
    while f"heating_zone{n}" in user_input:
        zone = user_input.get(f"heating_zone{n}", "")
        if zone:
            heating.append({
                "zone": zone,
                "radiator": user_input.get(f"heating_zone{n}_radiator", "").strip(),
                "room": bool(user_input.get(f"heating_zone{n}_room", False)),
            })
        n += 1
    return heating


def _known_zones(zones, selected):
    """The SHC's zones, plus any selected id it no longer reports, so the
    selection can still be shown (and removed)."""
    known = {z["zoneId"] for z in zones}
    return zones + [{"zoneId": z, "zoneName": z} for z in selected if z not in known]


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 2

    def __init__(self):
        self._connection = {}
        self._scan_interval = DEFAULT_SCAN_INTERVAL
        self._zones = []
        self._selected = []

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return OptionsFlowHandler(config_entry)

    async def async_step_user(self, user_input=None):
        """First step: connect to the SHC and fetch its zone list."""
        errors = {}

        if user_input is not None:
            url = user_input[CONF_URL]
            await self.async_set_unique_id(url, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            # Entries not yet migrated to one-per-SHC can carry another unique
            # id, so match the URL in their data as well.
            for entry in self._async_current_entries(include_ignore=False):
                if entry.data.get(CONF_URL) == url:
                    return self.async_abort(reason="already_configured")

            zones, error = await _async_fetch_zones(
                self.hass, url, user_input[CONF_USERNAME], user_input[CONF_PASSWORD]
            )
            if error is None:
                self._connection = {
                    CONF_URL: url,
                    CONF_USERNAME: user_input[CONF_USERNAME],
                    CONF_PASSWORD: user_input[CONF_PASSWORD],
                }
                self._scan_interval = user_input[CONF_SCAN_INTERVAL]
                self._zones = zones
                return await self.async_step_zones()
            errors["base"] = error

        return self.async_show_form(
            step_id="user", data_schema=STEP_USER_SCHEMA, errors=errors
        )

    async def async_step_zones(self, user_input=None):
        """Second step: tick the zones whose devices should be added."""
        errors = {}
        if user_input is not None:
            if user_input[CONF_ZONES]:
                self._selected = list(user_input[CONF_ZONES])
                return await self.async_step_heating()
            errors["base"] = "no_zones"

        return self.async_show_form(
            step_id="zones",
            data_schema=_zones_schema(self._zones, self._selected),
            errors=errors,
        )

    async def async_step_heating(self, user_input=None):
        """Third step: the optional heating zones (thermostats)."""
        if user_input is not None:
            return self.async_create_entry(
                title="xComfort SHC",
                data=self._connection,
                options={
                    CONF_ZONES: self._selected,
                    CONF_SCAN_INTERVAL: self._scan_interval,
                    CONF_HEATING: _heating_from_input(user_input),
                },
            )

        return self.async_show_form(
            step_id="heating", data_schema=_heating_schema(self._zones, [])
        )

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
                entry.data[CONF_URL], entry.data[CONF_USERNAME], user_input[CONF_PASSWORD]
            )
            if error is None:
                self.hass.config_entries.async_update_entry(
                    entry, data={**entry.data, CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )
                await self.hass.config_entries.async_reload(entry.entry_id)
                return self.async_abort(reason="reauth_successful")
            errors["base"] = error

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=REAUTH_SCHEMA,
            description_placeholders={"username": entry.data[CONF_USERNAME]},
            errors=errors,
        )


class OptionsFlowHandler(config_entries.OptionsFlow):
    """Change the zones, scan interval and heating zones of an SHC entry."""

    def __init__(self, config_entry):
        # Kept under our own name: newer HA sets self.config_entry itself and
        # warns when an integration assigns it.
        self._entry = config_entry
        self._zones = []
        self._options = {}

    async def async_step_init(self, user_input=None):
        entry = self._entry
        selected = entry_zones(entry)
        errors = {}

        if not self._zones:
            zones, error = await _async_fetch_zones(
                self.hass, entry.data[CONF_URL], entry.data[CONF_USERNAME], entry.data[CONF_PASSWORD]
            )
            if error is not None:
                # Still allow editing what is configured, just without the
                # names and the zones that could be added.
                errors["base"] = error
            self._zones = _known_zones(zones, selected)

        if user_input is not None:
            if user_input[CONF_ZONES]:
                self._options = {
                    CONF_ZONES: list(user_input[CONF_ZONES]),
                    CONF_SCAN_INTERVAL: user_input[CONF_SCAN_INTERVAL],
                }
                return await self.async_step_heating()
            errors["base"] = "no_zones"

        return self.async_show_form(
            step_id="init",
            data_schema=_zones_schema(self._zones, selected, entry_scan_interval(entry)),
            errors=errors,
        )

    async def async_step_heating(self, user_input=None):
        heating = entry_heating(self._entry)
        if user_input is not None:
            return self.async_create_entry(
                title="",
                data={**self._options, CONF_HEATING: _heating_from_input(user_input)},
            )

        zones = _known_zones(self._zones, [h["zone"] for h in heating])
        return self.async_show_form(
            step_id="heating", data_schema=_heating_schema(zones, heating)
        )
