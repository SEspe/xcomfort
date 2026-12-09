import asyncio

import pytest

from conftest import FakeResponse, FakeSession
from xcomfort.xcomfortAPI import ConfigEntryAuthFailed, ConfigEntryNotReady


def run(coro):
    return asyncio.run(coro)


def reply_with(api, reply):
    """Make api.query return reply for every call."""

    async def fake_query(method, params=None):
        return reply

    api.query = fake_query
    return api


# --- Controller replies -------------------------------------------------------

@pytest.mark.parametrize("reply, expected", [
    ({"status": "ok"}, True),
    ({"status": "error"}, False),
    ([{}], False),  # query() fallback when the SHC cannot be reached
    ({}, False),
])
def test_switch_reports_success_from_status(make_api, reply, expected):
    api = reply_with(make_api(), reply)
    assert run(api.switch("dev", "on")) is expected


def test_switch_does_not_raise_when_shc_unreachable(make_api):
    api = reply_with(make_api(), [{}])
    assert run(api.switch("dev", "off")) is False


@pytest.mark.parametrize("reply, expected", [
    ({"status": "ok"}, True),
    ([{}], False),
])
def test_scene_reports_success_from_status(make_api, reply, expected):
    api = reply_with(make_api(), reply)
    assert run(api.scene("scene1")) is expected


def test_set_heatingmode_does_not_raise_when_shc_unreachable(make_api):
    api = reply_with(make_api(), [{}])
    api.heating_status = {"zone1": {"heating": False, "setpoint": 20.0}}
    assert run(api.set_heatingmode("zone1", True)) is False
    assert api.heating_status["zone1"]["heating"] is False


def test_set_temperature_does_not_raise_when_shc_unreachable(make_api):
    api = reply_with(make_api(), [{}])
    api.heating_status = {"zone1": {"heating": True, "setpoint": 20.0}}
    assert run(api.set_temperature("zone1", 21.5)) is False
    assert api.heating_status["zone1"]["setpoint"] == 20.0


def test_set_temperature_updates_setpoint_on_success(make_api):
    api = reply_with(make_api(), {"status": "ok"})
    api.heating_status = {"zone1": {"heating": True, "setpoint": 20.0}}
    assert run(api.set_temperature("zone1", 21.5)) is True
    assert api.heating_status["zone1"]["setpoint"] == 21.5


# --- Connection handling ------------------------------------------------------

def test_query_returns_empty_result_on_connection_error(make_api):
    api = make_api(FakeSession(post_error=True))
    assert run(api.query("Diagnostics/getPhysicalDevices")) == [{}]


def test_connect_401_raises_auth_failed(make_api):
    session = FakeSession(get_response=FakeResponse(status=401))
    with pytest.raises(ConfigEntryAuthFailed):
        run(make_api(session).connect())


def test_connect_without_cookie_raises_not_ready(make_api):
    session = FakeSession(get_response=FakeResponse(status=200, headers={}))
    with pytest.raises(ConfigEntryNotReady):
        run(make_api(session).connect())


def test_connect_stores_session_cookie(make_api):
    cookie = "JSESSIONID=abc123; Path=/; HttpOnly; End"
    session = FakeSession(get_response=FakeResponse(
        status=200, headers={"Set-Cookie": cookie}))
    api = make_api(session)
    run(api.connect())
    assert api.is_connected is True
    assert api.sessionID.startswith("JSESSIONID=abc123")


def test_connect_other_error_raises_not_ready(make_api):
    session = FakeSession(get_response=FakeResponse(status=503))
    with pytest.raises(ConfigEntryNotReady):
        run(make_api(session).connect())


# --- Battery devices ----------------------------------------------------------

def test_battery_devices_skip_mains_children_and_unpowered(make_api):
    api = make_api()
    api.physical_devices = {
        "battery-button": {"deviceUid": "battery-button", "powered": "Battery",
                           "poweredId": "2", "name": "Button"},
        "mains-dimmer": {"deviceUid": "mains-dimmer", "powered": "Mains",
                         "poweredId": "6", "name": "Dimmer"},
        "channel": {"deviceUid": "channel", "parentId": "battery-button",
                    "powered": "Battery", "poweredId": "2", "name": "Channel 2"},
        "unpowered": {"deviceUid": "unpowered", "name": "Old"},
    }
    assert list(api.get_battery_devices()) == ["battery-button"]


def test_battery_status_is_empty_when_missing(make_api):
    api = make_api()
    api.system_states = {}
    assert api.get_battery_status() == {}


def test_set_heatingmode_stores_the_overview_string(make_api):
    # climate compares heating_status[...]['heating'] against 'heating'.
    api = reply_with(make_api(), {"status": "ok"})
    api.heating_status = {"zone1": {"heating": "off", "setpoint": 20.0}}
    assert run(api.set_heatingmode("zone1", True)) is True
    assert api.heating_status["zone1"]["heating"] == "heating"
    assert run(api.set_heatingmode("zone1", False)) is True
    assert api.heating_status["zone1"]["heating"] == "off"


def test_set_commands_work_before_the_zone_was_polled(make_api):
    api = reply_with(make_api(), {"status": "ok"})
    assert run(api.set_temperature("zone9", 21.0)) is True
    assert run(api.set_heatingmode("zone9", True)) is True
    assert api.heating_status["zone9"] == {"setpoint": 21.0, "heating": "heating"}


# --- Unreachable SHC during a diagnostics refresh -----------------------------

def test_get_statuses_keeps_last_diagnostics_when_shc_unreachable(make_api):
    # query() returns [{}] when the SHC cannot be reached. The diagnostics and
    # heating zone status must keep their last good values instead of storing
    # the fallback (a list in log_stats broke every entity's attributes) or
    # raising KeyError on the zone overview.
    api = reply_with(make_api(), [{}])
    api.add_heating_zone("hz_1")
    api.log_stats = {"hdm:xComfort Adapter1": {"msgsPerDay": 3}}
    api.physical_devices = {"dev": {"deviceUid": "dev"}}
    api.system_states = {"s": {"statusId": "s"}}
    api.heating_status = {"hz_1": {"heating": "off", "setpoint": 20.0}}

    assert run(api.get_statuses()) is True

    assert api.log_stats == {"hdm:xComfort Adapter1": {"msgsPerDay": 3}}
    assert api.physical_devices == {"dev": {"deviceUid": "dev"}}
    assert api.system_states == {"s": {"statusId": "s"}}
    assert api.heating_status == {"hz_1": {"heating": "off", "setpoint": 20.0}}


def test_get_statuses_reads_zone_overview(make_api):
    api = make_api()
    api.add_heating_zone("hz_1")

    async def fake_query(method, params=None):
        if method == "ClimateFunction/getZoneOverview":
            return [{"overview": [{"setpoint": "21.5", "typeId": "heating"}]}]
        return [{}]

    api.query = fake_query
    run(api.get_statuses())
    assert api.heating_status["hz_1"] == {"heating": "heating", "setpoint": 21.5}
# --- Several zones ------------------------------------------------------------

def test_get_statuses_merges_zones_and_remembers_each_items_zone(make_api):
    api = make_api()
    api.zones = ["hz_1", "hz_2"]
    replies = {
        ("StatusControlFunction/getDevices", "hz_1"): [{"id": "d1"}, {"id": "shared"}],
        ("StatusControlFunction/getDevices", "hz_2"): [{"id": "shared"}, {"id": "d2"}],
        ("SceneFunction/getScenes", "hz_1"): [{}],   # SHC placeholder: dropped
        ("SceneFunction/getScenes", "hz_2"): [{"id": "s2"}],
    }
    sent = []

    async def fake_query(method, params=None):
        sent.append((method, params))
        if params and (method, params[0]) in replies:
            return replies[(method, params[0])]
        return {"status": "ok"}

    api.query = fake_query
    api.update_counter = 1          # skip the diagnostics scan
    run(api.get_statuses())

    assert [d["id"] for d in api.devices] == ["d1", "shared", "d2"]
    assert api.device_zones == {"d1": "hz_1", "shared": "hz_1", "d2": "hz_2"}
    assert [s["id"] for s in api.scenes] == ["s2"]

    run(api.switch("d2", "on"))
    run(api.scene("s2"))
    assert sent[-2] == ("StatusControlFunction/controlDevice", ["hz_2", "d2", "on"])
    assert sent[-1] == ("SceneFunction/triggerScene", ["hz_2", "s2"])
