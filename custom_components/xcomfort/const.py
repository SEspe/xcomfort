DEFAULT_NAME = "XComfort SHC"
DOMAIN = "xcomfort"
VERSION = "1.3.17"


def zone_unique_id(url, zone_id):
    """The config entry unique id: one entry per zone of an SHC."""
    return f"{url}_{zone_id}"
