"""Makes the integration importable without a Home Assistant install.

If homeassistant or aiohttp are installed, the real modules are used. If not,
the few names the tests touch are stubbed, so the suite runs with plain pytest.
"""
import importlib
import sys
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "custom_components"))


def _ensure(name, **attrs):
    """Register a stub module for name, unless the real one imports."""
    try:
        importlib.import_module(name)
        return
    except ImportError:
        pass
    mod = types.ModuleType(name)
    mod.__dict__.update(attrs)
    sys.modules[name] = mod


class _ClientSession:
    pass


class _ClientConnectionError(Exception):
    pass


class _ConfigEntryError(Exception):
    pass


class _LightEntity:
    pass


class _BinarySensorEntity:
    pass


class _CoordinatorEntity:
    """The bits of HA's Entity/CoordinatorEntity the entities rely on.

    Entity.name and Entity.unique_id read the _attr_ values the integration
    sets, so the stub provides them the same way.
    """

    def __init__(self, coordinator):
        self.coordinator = coordinator

    @property
    def name(self):
        return getattr(self, "_attr_name", None)

    @property
    def unique_id(self):
        return getattr(self, "_attr_unique_id", None)

    @property
    def available(self):
        return self.coordinator.last_update_success


_ensure("aiohttp", ClientSession=_ClientSession,
        ClientConnectionError=_ClientConnectionError,
        BasicAuth=lambda **kwargs: None)
_ensure("aiofiles")
_ensure("homeassistant")
_ensure("homeassistant.exceptions",
        ConfigEntryAuthFailed=type("ConfigEntryAuthFailed", (_ConfigEntryError,), {}),
        ConfigEntryNotReady=type("ConfigEntryNotReady", (_ConfigEntryError,), {}))
_ensure("homeassistant.components")
_ensure("homeassistant.components.light", ATTR_BRIGHTNESS="brightness",
        LightEntity=_LightEntity,
        ColorMode=types.SimpleNamespace(BRIGHTNESS="brightness", ONOFF="onoff"))
_ensure("homeassistant.components.binary_sensor",
        BinarySensorEntity=_BinarySensorEntity,
        BinarySensorDeviceClass=types.SimpleNamespace(MOTION="motion", SMOKE="smoke"))
_ensure("homeassistant.helpers")
_ensure("homeassistant.helpers.entity_registry", async_get=lambda hass: None)
_ensure("homeassistant.helpers.update_coordinator",
        CoordinatorEntity=_CoordinatorEntity)

COMPONENT = REPO / "custom_components" / "xcomfort"

# Register the package without running its __init__.py, which needs the full
# Home Assistant coordinator machinery. Its submodules import normally.
_package = types.ModuleType("xcomfort")
_package.__path__ = [str(COMPONENT)]
sys.modules["xcomfort"] = _package

import xcomfort.xcomfortAPI as xcomfort_api  # noqa: E402


class FakeResponse:
    """The parts of an aiohttp response the integration reads."""

    def __init__(self, status=200, headers=None, body=None):
        self.status = status
        self.headers = headers or {}
        self._body = body or {}

    async def json(self):
        return self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeSession:
    """Returns canned responses, or raises ClientConnectionError when told to."""

    def __init__(self, get_response=None, post_error=False, post_bodies=None):
        self._get_response = get_response
        self._post_error = post_error
        self._post_bodies = list(post_bodies or [])
        self.posts = []

    def get(self, url, auth=None):
        return self._get_response

    def post(self, url, data=None, headers=None):
        self.posts.append(data)
        if self._post_error:
            raise xcomfort_api.aiohttp.ClientConnectionError("unreachable")
        return FakeResponse(body=self._post_bodies.pop(0))


@pytest.fixture
def make_api():
    def _make(session=None):
        return xcomfort_api.xcomfortAPI(session, "http://shc", "zone1", "user", "pw", 1)

    return _make
