"""strata_power: Moonraker component that restarts the printer through a
network power switch (Jason, 21/12/2026: "a setable power device for on off
restart to function on screen").

The component is loaded here against a stand-in Moonraker (the same calls the
real one has: register_endpoint, register_remote_method, the event loop's
delay_callback, http_client.get), and the stand-in's names are checked against
the pinned Moonraker source when the build tree is present.
"""
import asyncio
import importlib.util
import logging
import os
import re
import sys
import types

import pytest

from lib.paths import ROOT

SRC = os.path.join(ROOT, "pkgs", "moonraker", "payload", "moonraker",
                   "components", "strata_power.py")
URL = "http://10.0.0.4/?s=0&t=30&u=admin&p=s3cret%21"


def _load():
    pkg = types.ModuleType("moonraker")
    pkg.__path__ = []
    comps = types.ModuleType("moonraker.components")
    comps.__path__ = []
    common = types.ModuleType("moonraker.common")

    class RequestType:
        GET = 1
        POST = 2
    common.RequestType = RequestType
    sys.modules.update({"moonraker": pkg, "moonraker.components": comps,
                        "moonraker.common": common})
    spec = importlib.util.spec_from_file_location(
        "moonraker.components.strata_power", SRC)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod, RequestType


class _Resp:
    def __init__(self, fail):
        self.fail = fail

    def raise_for_status(self):
        if self.fail:
            raise RuntimeError("HTTP 401 " + URL)


class _Client:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    async def get(self, url, **kw):
        self.calls.append((url, kw))
        return _Resp(self.fail)


class _Loop:
    def __init__(self):
        self.later = []

    def delay_callback(self, delay, cb, *args):
        self.later.append((delay, cb, args))


class _Server:
    def __init__(self, client):
        self.endpoints = {}
        self.remote = {}
        self.loop = _Loop()
        self.client = client

    def register_endpoint(self, path, rtype, cb):
        self.endpoints[path] = (rtype, cb)

    def register_remote_method(self, name, cb):
        self.remote[name] = cb

    def get_event_loop(self):
        return self.loop

    def lookup_component(self, name):
        assert name == "http_client"
        return self.client


class _Tmpl:
    def __init__(self, text):
        self.text = text

    def render(self, ctx=None):
        return self.text


class _Config:
    def __init__(self, server, opts):
        self.server = server
        self.opts = opts

    def get_server(self):
        return self.server

    def get(self, key, default=None):
        return self.opts.get(key, default)

    def getfloat(self, key, default=None, minval=None):
        return float(self.opts.get(key, default))

    def gettemplate(self, key):
        if key not in self.opts:
            raise KeyError(key)
        return _Tmpl(self.opts[key])


def _make(fail=False, **opts):
    mod, rt = _load()
    client = _Client(fail)
    server = _Server(client)
    o = {"restart_url": URL}
    o.update(opts)
    comp = mod.load_component(_Config(server, o))
    return comp, server, client, rt


def _run_later(server):
    for delay, cb, args in list(server.loop.later):
        asyncio.run(cb(*args))
    server.loop.later.clear()


def test_it_registers_the_two_endpoints_and_the_remote_method():
    comp, server, _c, rt = _make()
    assert server.endpoints["/machine/strata_power/info"][0] == rt.GET
    assert server.endpoints["/machine/strata_power/restart"][0] == rt.POST
    assert "strata_power_restart" in server.remote


def test_info_names_the_device():
    comp, server, _c, _rt = _make(device="C5 Pro Power")
    info = asyncio.run(server.endpoints["/machine/strata_power/info"][1](None))
    assert info == {"device": "C5 Pro Power", "can_restart": True,
                    "restarting": False}


def test_the_device_defaults_to_printer():
    comp, *_ = _make()
    assert comp.device == "Printer"


def test_the_restart_replies_before_the_switch_is_called():
    """The request takes the server's own power away: the caller's reply has
    to go out first, so nothing is sent until the event loop runs it."""
    comp, server, client, _rt = _make(restart_delay="1.5")
    reply = asyncio.run(
        server.endpoints["/machine/strata_power/restart"][1](None))
    assert reply["result"] == "restarting"
    assert client.calls == []
    assert [d for d, _cb, _a in server.loop.later] == [1.5]
    _run_later(server)
    assert [u for u, _kw in client.calls] == [URL]


def test_a_second_press_while_one_is_pending_sends_nothing_more():
    comp, server, client, _rt = _make()
    server.remote["strata_power_restart"]()
    server.remote["strata_power_restart"]()
    assert len(server.loop.later) == 1
    _run_later(server)
    assert len(client.calls) == 1


def test_a_refused_restart_can_be_tried_again_and_never_logs_the_url(caplog):
    comp, server, client, _rt = _make(fail=True)
    caplog.set_level(logging.INFO)
    comp.restart()
    _run_later(server)
    assert comp.pending is False
    text = caplog.text
    assert "s3cret" not in text and "p=" not in text and "10.0.0.4" not in text
    comp.restart()
    assert len(server.loop.later) == 1


def test_restart_url_is_required():
    mod, _rt = _load()
    with pytest.raises(KeyError):
        mod.load_component(_Config(_Server(_Client()), {}))


def test_the_recipe_stages_the_component_beside_moonrakers_own():
    build = open(os.path.join(ROOT, "pkgs", "moonraker", "build.sh")).read()
    assert 'payload/moonraker/components/*.py' in build
    assert '"moonraker/components/$(basename "$_c")"' in build


def test_the_calls_it_makes_exist_in_the_pinned_moonraker():
    base = os.path.join(ROOT, "work", "pkg", "moonraker", "moonraker")
    if not os.path.isdir(base):
        pytest.skip("Moonraker build tree not present")
    server = open(os.path.join(base, "server.py")).read()
    assert "def register_remote_method(" in server
    # server.register_endpoint is the application component's own method
    assert "self.register_endpoint = app.register_endpoint" in server
    app = open(os.path.join(base, "components", "application.py")).read()
    assert "def register_endpoint(" in app
    loop = open(os.path.join(base, "eventloop.py")).read()
    assert "def delay_callback(" in loop
    http = open(os.path.join(base, "components", "http_client.py")).read()
    # get() passes **kwargs through to request()
    assert re.search(r"async def get\([^)]*\*\*kwargs", http, re.S)
    sig = re.search(r"async def request\((.*?)\)\s*->", http, re.S).group(1)
    for kw in ("request_timeout", "attempts", "retry_pause_time",
               "enable_cache"):
        assert kw in sig, kw
    assert "RequestType" in open(os.path.join(base, "common.py")).read()
