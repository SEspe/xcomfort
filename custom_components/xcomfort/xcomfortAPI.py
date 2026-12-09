"""HTTP/JSON-RPC client for the Eaton xComfort Smart Home Controller (SHC).

The SHC authenticates an HTTP Basic login and hands back a session cookie,
after which every call is a JSON-RPC POST to ``/remote/json-rpc`` carrying that
cookie. The wire protocol (method names, params, the cookie handling) is
dictated by the controller and is reproduced here unchanged.
"""

import logging
import json
import os
import aiohttp
import aiofiles

from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady

_LOGGER = logging.getLogger(__name__)

# Diagnostics/getPhysicalDevices reports how a device is powered as an id plus
# a text, the same text the SHC web interface shows. Mains powered devices use
# poweredId '6' / powered 'Mains', battery powered ones the lower ids. Ids '1'
# and '2' are both shown as 'Good', so the text is the level to go by, not the
# id.
POWERED_MAINS_ID = '6'

# 'statusId' of the battery entry in Diagnostics/getAllSystemStates. It sums up
# every battery powered device, e.g. 'Sensor(s) battery OK' / statusColor green.
BATTERY_STATUS_ID = 'batteries'

_JSON_RPC_PATH = '/remote/json-rpc'


def _succeeded(result):
    """True if a controlDevice/triggerScene/set* reply reports status 'ok'.

    query() returns [{}] when the SHC cannot be reached, and a list cannot be
    indexed by name, so anything that is not a dict counts as a failure.
    """
    return isinstance(result, dict) and result.get('status') == 'ok'


def _index_by(items, key):
    """Map each dict in items by its key field, skipping anything without it."""
    indexed = {}
    if not isinstance(items, list):
        return indexed
    for item in items:
        try:
            indexed[item[key]] = item
        except (TypeError, KeyError):
            _LOGGER.debug("_index_by() item without %s=%s", key, item)
    return indexed


class xcomfortAPI:
    def __init__(self, session: aiohttp.ClientSession, url, zones, username, password, stat_interval):
        """``zones`` is the list of SHC zone ids (hz_x) to read; a single id
        is accepted too."""
        self.sessionID = ''
        self.session = session
        self.devices = []
        self.scenes = []
        # Device and scene commands have to name the zone the item was read
        # from, so remember it per id.
        self.device_zones = {}
        self.scene_zones = {}
        self.log_stats = {}
        self.physical_devices = {}
        self.system_states = {}
        self.zones_list = {}
        self.heating_zones = []
        self.heating_status = {}
        self.username = username
        self.url = url
        self.zones = [zones] if isinstance(zones, str) else list(zones)
        self.password = password
        self.update_counter = 0
        self.stat_interval = stat_interval
        self.stat_scan_now = False
        self.is_connected = False
        # True when the SHC answered the last device query, even with an empty
        # list. A zone with no devices of its own is an answer, not a failure.
        self.reply_received = False

    async def connect(self):
        _LOGGER.debug("connect()")
        if self.is_connected:
            return

        auth = aiohttp.BasicAuth(login=self.username, password=self.password)

        async with self.session.get(self.url, auth=auth) as response:
            _LOGGER.debug("connect() response.status=%d", response.status)
            if response.status == 401:
                raise ConfigEntryAuthFailed('Invalid username/password for the xComfort SHC')
            if response.status != 200:
                raise ConfigEntryNotReady(
                    'xComfort SHC responded with status code ' + str(response.status)
                )

            sID = response.headers.get("Set-Cookie")
            if not sID:
                raise ConfigEntryNotReady(
                    'xComfort SHC accepted the login but sent no session cookie'
                )
            # The cookie the SHC sets is the JSESSIONID up to and including the
            # literal 'End' marker; the rest (Path, HttpOnly) is dropped.
            end = sID.find("End")
            self.sessionID = sID[0:end + 3]
            self.is_connected = True
            _LOGGER.debug('connect() new sessionID = %s', self.sessionID)

    def _rpc_headers(self):
        return {
            'Cookie': self.sessionID,
            'Accept-Encoding': 'gzip, deflate',
            'Content-Type': 'application/json',
            'Accept': 'application/json, text/javascript, */*; q=0.01',
        }

    async def _post_rpc(self, rpc_data):
        json_url = self.url + _JSON_RPC_PATH
        async with self.session.post(
            json_url, data=json.dumps(rpc_data), headers=self._rpc_headers()
        ) as resp:
            return await resp.json()

    async def query(self, method, params=['', '']):
        rpc_data = {"jsonrpc": "2.0", 'method': method, 'params': params, 'id': 1}

        try:
            response = await self._post_rpc(rpc_data)
        except aiohttp.ClientConnectionError:
            _LOGGER.error('query() client connection error')
            return [{}]

        # An 'error' in the reply usually means the session expired. Reconnect
        # once and retry the same call before giving up.
        if 'error' in response:
            _LOGGER.error("query() error, reconnecting")
            self.is_connected = False
            await self.connect()
            try:
                response = await self._post_rpc(rpc_data)
            except aiohttp.ClientConnectionError:
                _LOGGER.error('query() client connection error after connect()')
                return [{}]

        if 'result' not in response:
            # The SHC answered but has no data for this call (for example a zone
            # with no devices of its own). That is an empty answer, not an
            # unreachable SHC, so return an empty list rather than the placeholder.
            _LOGGER.debug("%s reply without result, treating as empty: %s", method, response)
            return []
        return response['result']

    async def _command(self, method, params):
        """Run a control RPC and report whether the SHC accepted it."""
        return _succeeded(await self.query(method, params))

    def add_heating_zone(self, zone):
        self.heating_zones.append(zone)
        self.stat_scan_now = True
        _LOGGER.debug("add_heating_zone zone=%s", zone)

    async def _query_zones(self, method):
        """Run ``method`` for every zone and merge the items by their id.

        A device or scene can be listed in more than one zone (a root zone
        holds everything); it is kept once, with the first zone it came from.
        Placeholder rows (query() returns [{}] when the SHC is unreachable)
        are dropped. Returns (items, {id: zone}, answered), where answered is
        True if any zone gave a real reply, even an empty list.
        """
        items = []
        item_zones = {}
        answered = False
        for zone in self.zones:
            result = await self.query(method, params=[zone, ''])
            # Raw reply per zone, to see what the SHC sends for a zone that
            # has no devices of its own.
            _LOGGER.debug("%s zone %s raw reply: %s", method, zone, result)
            if not isinstance(result, list) or result == [{}]:
                continue
            answered = True
            for item in result:
                item_id = item.get('id') if isinstance(item, dict) else None
                if item_id is None or item_id in item_zones:
                    continue
                item_zones[item_id] = zone
                items.append(item)
        return items, item_zones, answered

    async def get_statuses(self):
        _LOGGER.debug("get_statuses() counter=%d, stat_interval=%d", self.update_counter, self.stat_interval)
        self.devices, self.device_zones, devices_answered = await self._query_zones(
            'StatusControlFunction/getDevices')
        self.scenes, self.scene_zones, _ = await self._query_zones('SceneFunction/getScenes')
        self.reply_received = devices_answered

        # The diagnostics calls below are heavier and change rarely, so they run
        # only every stat_interval refreshes (or on demand via stat_scan_now).
        if (self.update_counter <= 0) or self.stat_scan_now:
            _LOGGER.debug("get_statuses() refreshing diagnostics")
            self.update_counter = self.stat_interval
            self.stat_scan_now = False

            # A failed query() returns [{}] instead of the expected data. In that
            # case each block below keeps the last good data rather than
            # storing the fallback, which the entities cannot read.
            log_stats = await self.query('Diagnostics/getPhysicalDevicesWithLogStats')
            if isinstance(log_stats, dict):
                self.log_stats = log_stats
            else:
                _LOGGER.warning("get_statuses() unexpected log stats reply, keeping the last one")

            physical_devices = _index_by(
                await self.query('Diagnostics/getPhysicalDevices'), 'deviceUid')
            if physical_devices:
                self.physical_devices = physical_devices
            else:
                _LOGGER.warning("get_statuses() no physical devices in reply, keeping the last ones")

            system_states = _index_by(
                await self.query('Diagnostics/getAllSystemStates'), 'statusId')
            if system_states:
                self.system_states = system_states
            else:
                _LOGGER.warning("get_statuses() no system states in reply, keeping the last ones")

            for zone in self.heating_zones:
                results = await self.query('ClimateFunction/getZoneOverview', [zone])
                try:
                    overview = results[0]['overview'][0]
                    status = {'heating': overview['typeId'],
                              'setpoint': float(overview['setpoint'])}
                except (IndexError, KeyError, TypeError, ValueError):
                    _LOGGER.warning("get_statuses() no overview for heating zone %s, keeping the last one", zone)
                    continue
                self.heating_status[zone] = status

        self.update_counter -= 1
        return True

    def get_battery_devices(self):
        """The physical devices that run on a battery, keyed on their uid.

        Battery and signal state belong to the physical unit, so the datapoint
        children a unit exposes are skipped: a dual push-button gets one entry,
        not one per channel.
        """
        battery_devices = {}
        for uid, device in self.physical_devices.items():
            if device.get('parentId'):
                continue
            if not device.get('powered'):
                continue
            if str(device.get('poweredId')) == POWERED_MAINS_ID:
                continue
            battery_devices[uid] = device
        _LOGGER.debug("get_battery_devices() %d battery devices", len(battery_devices))
        return battery_devices

    def get_battery_status(self):
        """The controller's own summary of every battery powered device."""
        return self.system_states.get(BATTERY_STATUS_ID, {})

    async def get_zones(self):
        _LOGGER.debug("get_zones()")
        self.zones_list = await self.query('HFM/getZones', params=[''])
        return True

    async def switch(self, dev_id, state):
        return await self._command(
            'StatusControlFunction/controlDevice', [self._zone_of(self.device_zones, dev_id), dev_id, state]
        )

    async def scene(self, scene_id):
        return await self._command(
            'SceneFunction/triggerScene', [self._zone_of(self.scene_zones, scene_id), scene_id]
        )

    def _zone_of(self, item_zones, item_id):
        """The zone an item was read from; the first zone if it is unknown."""
        return item_zones.get(item_id, self.zones[0] if self.zones else '')

    async def set_temperature(self, zone_id, temp):
        _LOGGER.debug("set_temperature %s %s", zone_id, temp)
        if not await self._command('ClimateFunction/setSetpoint', [zone_id, str(temp)]):
            _LOGGER.debug("set_temperature %s failed", zone_id)
            return False
        # The zone may not have been polled yet (filled by the diagnostics scan).
        self.heating_status.setdefault(zone_id, {})['setpoint'] = temp
        self.stat_scan_now = True
        return True

    async def set_heatingmode(self, zone_id, mode):
        _mode = 'heating' if mode else 'off'
        if not await self._command('ClimateFunction/setControlType', [zone_id, _mode]):
            _LOGGER.debug("set_heatingmode %s failed", zone_id)
            return False
        # Store the same string the zone overview reports ('heating'/'off');
        # the climate entity compares against that, not against a bool.
        self.heating_status.setdefault(zone_id, {})['heating'] = _mode
        self.stat_scan_now = True
        return True

    @property
    def available(self):
        """Return True if device data is available."""
        return bool(self.devices)

    async def debug(self, directory, suffix=""):
        """Write the raw SHC payloads into ``directory`` for troubleshooting.

        The caller passes Home Assistant's config directory; a bare filename
        would land in the process working directory, which in the HA OS and
        Docker images is not /config. ``suffix`` keeps the files of different
        zones apart (e.g. '_hz_2') when more than one entry is configured; it
        is empty for a single entry, so the filenames stay as documented.
        """
        for filename, payload in (
            ("xcomfort_devices", self.devices),
            ("xcomfort_log_stats", self.log_stats),
            ("xcomfort_physical_devices", self.physical_devices),
        ):
            path = os.path.join(directory, filename + suffix)
            async with aiofiles.open(path, "w") as file:
                await file.write(json.dumps(payload, indent=4))
