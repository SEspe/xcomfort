from xcomfort.settings import merge_options, v1_to_v2


def v1(zone, *heating, interval=5):
    data = {"url": "http://shc", "username": "u", "password": "p",
            "scan_interval": interval, "zone": zone}
    for n, (hz, radiator) in enumerate(heating):
        data[f"heating_zone{n}"] = hz
        data[f"heating_zone{n}_radiator"] = radiator
    return data


def test_v1_to_v2_splits_connection_and_options():
    data, options = v1_to_v2(v1("hz_1", ("hz_1", "rm1"), ("hz_2", "rad2")))
    assert data == {"url": "http://shc", "username": "u", "password": "p"}
    assert options == {
        "zones": ["hz_1"],
        "scan_interval": 5,
        "heating": [
            {"zone": "hz_1", "radiator": "rm1", "room": True},   # slot 0 was the RM
            {"zone": "hz_2", "radiator": "rad2", "room": False},
        ],
    }


def test_v1_to_v2_skips_empty_heating_slots():
    data = v1("hz_1")
    data["heating_zone0"] = ""
    data["heating_zone3"] = "hz_4"
    data["heating_zone3_radiator"] = "rad4"
    _, options = v1_to_v2(data)
    assert options["heating"] == [{"zone": "hz_4", "radiator": "rad4", "room": False}]


def test_merge_options_combines_zones_and_heating_without_duplicates():
    _, first = v1_to_v2(v1("hz_1", ("hz_1", "rm1"), interval=10))
    _, second = v1_to_v2(v1("hz_2", ("hz_1", "rm1"), ("hz_2", "rm2"), interval=5))
    merged = merge_options(first, second)
    assert merged["zones"] == ["hz_1", "hz_2"]
    assert merged["scan_interval"] == 5
    assert [h["radiator"] for h in merged["heating"]] == ["rm1", "rm2"]
