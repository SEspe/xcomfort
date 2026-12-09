import asyncio


def run(coro):
    return asyncio.run(coro)


def _api_with(make_api, replies):
    api = make_api()
    api.zones = ["hz_2"]
    api.update_counter = 1  # skip the diagnostics scan

    async def fake_query(method, params=None):
        return replies.get(method, [{}])

    api.query = fake_query
    return api


def test_zone_with_no_devices_is_an_answer_not_a_failure(make_api):
    # The SHC answers with an empty list for a zone whose devices sit in another zone.
    api = _api_with(make_api, {
        "StatusControlFunction/getDevices": [],
        "SceneFunction/getScenes": [],
    })

    run(api.get_statuses())

    assert api.devices == []
    assert api.reply_received is True


def test_unreachable_shc_is_not_a_reply(make_api):
    # query() returns [{}] when the SHC cannot be reached.
    api = _api_with(make_api, {})

    run(api.get_statuses())

    assert api.devices == []
    assert api.reply_received is False


def test_reply_without_result_is_an_empty_answer(make_api):
    # The SHC answers {'id': 1, 'jsonrpc': '2.0'} for a zone it has no data for.
    api = make_api()

    async def fake_post(rpc_data):
        return {"id": 1, "jsonrpc": "2.0"}

    api._post_rpc = fake_post
    assert run(api.query("StatusControlFunction/getDevices", ["hz_2", ""])) == []


def test_battery_only_for_units_with_a_device_in_the_selected_zones():
    from xcomfort.entity import zone_battery_devices

    devices = [{"id": "xCo:5618956_u0"}, {"id": "xCo:5565705_u1"}]
    batteries = {
        "hdm:xComfort Adapter:5618956": {"name": "SEN_WC"},
        "hdm:xComfort Adapter:5493439": {"name": "Other room"},
    }

    kept = zone_battery_devices(devices, batteries)

    assert list(kept) == ["hdm:xComfort Adapter:5618956"]


def test_adapter_number_from_device_id_and_unit_uid():
    from xcomfort.entity import adapter_number

    assert adapter_number("xCo:5618956_u0") == "5618956"
    assert adapter_number("hdm:xComfort Adapter:5618956") == "5618956"
