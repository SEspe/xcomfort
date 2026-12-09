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
