"""strata_web + Strata Dashboard: which page the plain printer address (port
80) shows, and the dashboard on its own port 82 (Jason, 31/12/2026: "a setting
in firmware to set which is standard 80 for no :81-82 needed, just ip";
"put it in the firmware").

The component is loaded against a stand-in Moonraker; nginx.conf, the nginx
run script and moonraker.conf are checked as text against what it writes.
"""
import asyncio
import importlib.util
import os
import re
import sys
import types

import pytest

from lib.paths import ROOT

SRC = os.path.join(ROOT, "pkgs", "moonraker", "payload", "moonraker",
                   "components", "strata_web.py")
CONF = os.path.join(ROOT, "pkgs", "moonraker", "payload", "config",
                    "moonraker.conf")
NGINX = os.path.join(ROOT, "pkgs", "strata-core", "payload", "nginx",
                     "nginx.conf")
RUN = os.path.join(ROOT, "pkgs", "strata-core", "payload", "etc", "s6-rc",
                   "source", "nginx", "run")
CORE = os.path.join(ROOT, "pkgs", "strata-core", "pkg.conf")
DASH = os.path.join(ROOT, "pkgs", "strata-dashboard")
MODDIR = "/usr/data/strata"


def _read(p):
    with open(p, newline="") as fh:
        return fh.read().replace("\r\n", "\n")


def _load():
    pkg = types.ModuleType("moonraker")
    pkg.__path__ = []
    comps = types.ModuleType("moonraker.components")
    comps.__path__ = []
    common = types.ModuleType("moonraker.common")
    import enum

    class RequestType(enum.Flag):
        GET = enum.auto()
        POST = enum.auto()
    common.RequestType = RequestType
    sys.modules.update({"moonraker": pkg, "moonraker.components": comps,
                        "moonraker.common": common})
    spec = importlib.util.spec_from_file_location(
        "moonraker.components.strata_web", SRC)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


MOD = _load()


class _NS:
    def __init__(self):
        self.data = {}

    async def get(self, key, default=None):
        return self.data.get(key, default)

    async def insert(self, key, value):
        self.data[key] = value


class _Err(Exception):
    pass


class _Server:
    def __init__(self):
        self.ns = _NS()
        self.endpoints = {}

    def lookup_component(self, name, default=None):
        assert name == "database"
        srv = self

        class DB:
            def register_local_namespace(self, ns):
                assert ns == "strata_web"
                return srv.ns
        return DB()

    def register_endpoint(self, path, types_, cb):
        self.endpoints[path] = (types_, cb)

    def error(self, msg, code=400):
        return _Err(msg)


class _Config:
    def __init__(self, server, values):
        self.server, self.values = server, values

    def get_server(self):
        return self.server

    def get(self, key, default=None):
        return self.values.get(key, default)


class _Req:
    def __init__(self, rtype, args=None):
        self.rtype, self.args = rtype, args or {}

    def get_request_type(self):
        return self.rtype

    def get_str(self, key):
        return self.args[key]


def _make(tmp_path):
    server = _Server()
    web = MOD.load_component(_Config(server, {
        "default_file": str(tmp_path / "web-default.conf"),
        "www": MODDIR + "/www"}))
    web.reloads = []

    async def reload():
        web.reloads.append(web.choice)
    web.reload_nginx = reload
    return server, web


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_first_start_shows_mainsail_and_writes_the_include(tmp_path):
    server, web = _make(tmp_path)
    _run(web.component_init())
    assert (tmp_path / "web-default.conf").read_text() == \
        "root %s/www/mainsail;\n" % MODDIR
    assert web.reloads == ["mainsail"]
    types_, _ = server.endpoints["/server/strata_web/default"]
    assert types_ == (MOD.RequestType.GET | MOD.RequestType.POST)


def test_get_lists_every_page_with_its_own_port(tmp_path):
    server, web = _make(tmp_path)
    _run(web.component_init())
    _, cb = server.endpoints["/server/strata_web/default"]
    out = _run(cb(_Req(MOD.RequestType.GET)))
    assert out["default"] == "mainsail"
    assert {(c["id"], c["port"]) for c in out["choices"]} == {
        ("mainsail", 83), ("fluidd", 81), ("dashboard", 82)}


def test_picking_the_dashboard_rewrites_reloads_and_is_kept(tmp_path):
    server, web = _make(tmp_path)
    _run(web.component_init())
    _, cb = server.endpoints["/server/strata_web/default"]
    out = _run(cb(_Req(MOD.RequestType.POST, {"default": "dashboard"})))
    assert out["default"] == "dashboard"
    assert (tmp_path / "web-default.conf").read_text() == \
        "root %s/www/strata-dashboard;\n" % MODDIR
    assert web.reloads == ["mainsail", "dashboard"]
    assert server.ns.data["default"] == "dashboard"
    # the same choice again changes nothing and does not reload nginx
    _run(cb(_Req(MOD.RequestType.POST, {"default": "dashboard"})))
    assert web.reloads == ["mainsail", "dashboard"]
    # after a restart the saved choice comes back
    server2, web2 = _make(tmp_path)
    server2.ns = server.ns
    web2.db = server.ns
    _run(web2.component_init())
    assert web2.choice == "dashboard" and web2.reloads == []


def test_an_unknown_page_is_refused_and_changes_nothing(tmp_path):
    server, web = _make(tmp_path)
    _run(web.component_init())
    _, cb = server.endpoints["/server/strata_web/default"]
    with pytest.raises(_Err):
        _run(cb(_Req(MOD.RequestType.POST, {"default": "octoprint"})))
    assert web.choice == "mainsail"
    with pytest.raises(ValueError):
        MOD.root_conf(MODDIR + "/www", "octoprint")


def test_a_bad_saved_value_falls_back_to_mainsail(tmp_path):
    server, web = _make(tmp_path)
    server.ns.data["default"] = "nonsense"
    _run(web.component_init())
    assert web.choice == "mainsail"


def _servers():
    text = _read(NGINX)
    out = {}
    for m in re.finditer(r"\n    server \{\n(.*?)\n    \}\n", text, re.S):
        body = m.group(1)
        port = re.search(r"listen (?:127\.0\.0\.1:)?(\d+)", body).group(1)
        out[int(port)] = body
    return out


def test_nginx_port_80_includes_the_choice_and_each_page_has_a_port():
    s = _servers()
    assert "include /usr/data/strata-data/web-default.conf;" in s[80]
    assert not re.search(r"^\s*root ", s[80], re.M)
    roots = {p: re.search(r"^\s*root (\S+);", s[p], re.M).group(1)
             for p in (81, 82, 83)}
    assert roots == {81: MODDIR + "/www/fluidd",
                     82: MODDIR + "/www/strata-dashboard",
                     83: MODDIR + "/www/mainsail"}
    for p in (82, 83):
        assert "location /websocket" in s[p]
        assert "location ~ ^/(printer|api|access|machine|server)/" in s[p]
        assert "try_files $uri $uri/ /index.html =404;" in s[p]


def test_the_ports_the_component_names_are_the_ports_nginx_serves():
    s = _servers()
    for cid, (label, port, folder) in MOD.CHOICES.items():
        assert "root %s/www/%s;" % (MODDIR, folder) in s[port]


def test_the_run_script_seeds_exactly_what_the_component_writes():
    run = _read(RUN)
    assert "WEBDEF=/usr/data/strata-data/web-default.conf" in run
    for cid in MOD.CHOICES:
        line = MOD.root_conf("$MODDIR/www", cid).strip()
        assert '"%s"' % line in run
    assert 'echo "root $MODDIR/www/mainsail;" > $WEBDEF' in run
    # seeded before nginx is exec'd
    assert run.index("WEBDEF=") < run.index("exec $NGINX")


def test_moonraker_loads_the_component():
    assert re.search(r"^\[strata_web\]$", _read(CONF), re.M)


def test_the_dashboard_ships_and_an_update_brings_it():
    assert os.path.isfile(os.path.join(DASH, "payload", "www",
                                       "strata-dashboard", "index.html"))
    conf = _read(os.path.join(DASH, "pkg.conf"))
    assert re.search(r"^PKG_NAME=strata-dashboard$", conf, re.M)
    assert re.search(r"^PKG_ARCH=all$", conf, re.M)
    deps = re.search(r'^PKG_DEPENDS="([^"]*)"', _read(CORE), re.M).group(1)
    assert "strata-dashboard" in [d.strip() for d in deps.split(",")]
