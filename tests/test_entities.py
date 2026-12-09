import asyncio
import types

import pytest

from xcomfort import binary_sensor, light


class FakeXC:
    """Records the state values the entities send to the SHC."""

    def __init__(self, switch_ok=True):
        self.switch_ok = switch_ok
        self.sent = []

    async def switch(self, dev_id, state):
        self.sent.append(state)
        return self.switch_ok


def make_coordinator(value, xc=None):
    return types.SimpleNamespace(
        xc=xc or FakeXC(),
        data=[{"id": "xCo1", "value": value}],
        last_update_success=True,
    )


def make_dimmer(xc):
    coordinator = make_coordinator("0", xc)
    entity = light.xcLight(coordinator, 0, "xCo1", "Dimmer", "DimActuator")
    entity.async_write_ha_state = lambda: None
    return entity


# --- Dimmer brightness --------------------------------------------------------

@pytest.mark.parametrize("ha_brightness, sent", [
    (1, "1"),      # 1/255 used to round down to 0, which switches the dimmer off
    (2, "1"),
    (3, "1"),
    (128, "50"),
    (255, "100"),
])
def test_dimmer_turn_on_sends_percentage(ha_brightness, sent):
    xc = FakeXC()
    entity = make_dimmer(xc)
    asyncio.run(entity.async_turn_on(brightness=ha_brightness))
    assert xc.sent == [sent]


def test_dimmer_turn_on_without_brightness_is_full():
    xc = FakeXC()
    asyncio.run(make_dimmer(xc).async_turn_on())
    assert xc.sent == ["100"]


def test_dimmer_never_sends_zero_on_turn_on():
    xc = FakeXC()
    entity = make_dimmer(xc)
    for ha_brightness in range(1, 256):
        asyncio.run(entity.async_turn_on(brightness=ha_brightness))
    assert "0" not in xc.sent


def test_dimmer_turn_off_sends_zero():
    xc = FakeXC()
    entity = make_dimmer(xc)
    asyncio.run(entity.async_turn_off())
    assert xc.sent == ["0"]


def test_dimmer_failed_switch_does_not_update_state():
    xc = FakeXC(switch_ok=False)
    coordinator = make_coordinator("0", xc)
    entity = light.xcLight(coordinator, 0, "xCo1", "Dimmer", "DimActuator")
    entity.async_write_ha_state = lambda: None
    asyncio.run(entity.async_turn_on(brightness=128))
    assert coordinator.data[0]["value"] == "0"


# --- Binary sensor ------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    ("ON", True),
    ("OPEN", True),
    ("MOTION", True),
    ("OFF", False),
    ("CLOSE", False),
    ("CLOSED", False),
    ("NO MOTION", False),  # contains "MOTION"; must not read as on
    ("  on ", True),
    ("garbage", None),
])
def test_binary_sensor_maps_shc_values(value, expected):
    sensor = binary_sensor.xcBinarySensor(make_coordinator(value), 0, "xCo1", "Door", None)
    assert sensor.is_on is expected


def test_binary_sensor_unknown_when_id_missing():
    sensor = binary_sensor.xcBinarySensor(make_coordinator("ON"), 5, "xCo9", "Door", None)
    assert sensor.is_on is None


# --- Smoke sensor -------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    # The only clear value seen on a live SHC, as sent (trailing space) and
    # with other case/whitespace.
    ("AKTIV", False),
    ("AKTIV ", False),
    ("  aktiv  ", False),
    ("?", None),
    ("", None),
    ("ALARM", True),
    ("BRAND", True),
    ("BRAND AKTIV", True),
    ("ALARM NOCH AKTIV", True),    # 'NO' inside 'NOCH' must not negate
    ("SMOKE NOT CLEARED", True),   # 'OK' inside 'SMOKE' must not read as clear
    # Unseen wordings next to a clear word must not read as clear (review).
    ("ALARMIERT AKTIV", None),
    ("BRANDALARM AKTIV", None),
    ("RAUCHALARM", None),
    ("AUSGELÖST", None),
    ("STÖRUNG AKTIV", None),
    ("AKTIV ?", None),
    ("INAKTIV", None),
    ("OK", None),
    ("NORMAL", None),
    # Negated alarm phrases were never observed, so they are unknown, not clear.
    ("KEIN RAUCH", None),
    ("NO SMOKE", None),
    ("Kein Alarm", None),
    ("garbage", None),
])
def test_smoke_sensor_maps_shc_values(value, expected):
    sensor = binary_sensor.xcSmokeSensor(make_coordinator(value), 0, "xCo1", "Smoke")
    assert sensor.is_on is expected


# --- Missing data row ---------------------------------------------------------

def test_light_without_data_row_is_unknown():
    coordinator = make_coordinator("50")
    entity = light.xcLight(coordinator, 5, "xCo9", "Dimmer", "DimActuator")
    assert entity.is_on is None
    assert entity.brightness is None


# --- Log stats ----------------------------------------------------------------

@pytest.mark.parametrize("log_stats", [[{}], None, {"hdm:xComfort Adapter1": "bad"}])
def test_attributes_survive_unexpected_log_stats(log_stats):
    # query() returns [{}] when the SHC cannot be reached; this used to raise
    # AttributeError in every entity's extra_state_attributes.
    xc = FakeXC()
    xc.log_stats = log_stats
    sensor = binary_sensor.xcSmokeSensor(make_coordinator("AKTIV", xc), 0, "xCo1", "Smoke")
    attrs = sensor.extra_state_attributes
    assert attrs["Messages per day"] == ""
    assert attrs["Last message"] == ""
def test_device_row_is_found_by_id_when_the_list_shifts():
    # A zone that failed to load shortens the list; the entity must not pick
    # up its neighbour's value.
    coordinator = types.SimpleNamespace(
        xc=FakeXC(), last_update_success=True,
        data=[{"id": "xCo2", "value": "OFF"}, {"id": "xCo1", "value": "ON"}],
    )
    sensor = binary_sensor.xcBinarySensor(coordinator, 0, "xCo1", "Door", None)
    assert sensor.is_on is True
