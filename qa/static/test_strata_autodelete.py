"""strata_autodelete: Moonraker component that deletes uploaded G-code files
never printed once they are older than 30 days (Jason, 21/12/2026: "delete
models older then 30days not printed on/off toggle"; 22/12/2026: ships off).

Loaded against a stand-in Moonraker (database namespace, print history,
file_manager, the event loop's timer); the calls it makes are checked against
the pinned Moonraker source when the build tree is present.
"""
import asyncio
import importlib.util
import os
import re
import sys
import time
import types

import pytest

from lib.paths import ROOT

SRC = os.path.join(ROOT, "pkgs", "moonraker", "payload", "moonraker",
                   "components", "strata_autodelete.py")
CONF = os.path.join(ROOT, "pkgs", "moonraker", "payload", "config",
                    "moonraker.conf")
DAY = 86400.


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
        "moonraker.components.strata_autodelete", SRC)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _NS:
    def __init__(self):
        self.data = {}

    async def get(self, key, default=None):
        return self.data.get(key, default)

    async def insert(self, key, value):
        self.data[key] = value


class _DB:
    def __init__(self):
        self.ns = {}

    def register_local_namespace(self, name):
        # the stored records outlive a Moonraker restart
        return self.ns.setdefault(name, _NS())


class _Cursor:
    def __init__(self, rows):
        self.rows = rows

    async def set_arraysize(self, n):
        pass

    async def fetchall(self):
        return self.rows


class _Table:
    def __init__(self, printed):
        self.printed = printed
        self.sql = []

    async def execute(self, sql, args):
        self.sql.append(sql)
        return _Cursor([{"filename": f} for f in self.printed])


class _History:
    def __init__(self, printed):
        self.history_table = _Table(printed)


class _FM:
    def __init__(self, files, busy=()):
        self.files = files
        self.busy = set(busy)
        self.deleted = []

    def get_file_list(self, root):
        assert root == "gcodes"
        return dict(self.files)

    async def delete_file(self, path):
        assert path.startswith("gcodes/")
        if path[7:] in self.busy:
            raise RuntimeError("File currently in use")
        self.deleted.append(path[7:])


class _Timer:
    def __init__(self, cb):
        self.cb = cb
        self.started = None

    def start(self, delay=0.):
        self.started = delay


class _Loop:
    def __init__(self):
        self.timers = []

    def register_timer(self, cb):
        self.timers.append(_Timer(cb))
        return self.timers[-1]


class _Server:
    def __init__(self, fm, history):
        self.endpoints = {}
        self.loop = _Loop()
        self.comps = {"database": _DB(), "file_manager": fm,
                      "history": history}

    def register_endpoint(self, path, rtype, cb):
        self.endpoints[path] = (rtype, cb)

    def get_event_loop(self):
        return self.loop

    def lookup_component(self, name):
        return self.comps[name]


class _Config:
    def __init__(self, server, opts=None):
        self.server = server
        self.opts = opts or {}

    def get_server(self):
        return self.server

    def getfloat(self, key, default=None, minval=None):
        return float(self.opts.get(key, default))


class _Req:
    def __init__(self, **args):
        self.args = args

    def get_boolean(self, key, default=None):
        v = self.args.get(key, default)
        if v is None:
            raise KeyError(key)
        return v in (True, "true", "True", "1", 1)

    def get_str(self, key, default=None):
        return self.args.get(key, default)


def _files(now):
    return {
        "old_never.gcode": {"modified": now - 40 * DAY},
        "old_printed.gcode": {"modified": now - 90 * DAY},
        "new_never.gcode": {"modified": now - 5 * DAY},
        "sub/old_never.gcode": {"modified": now - 31 * DAY},
        "old_busy.gcode": {"modified": now - 60 * DAY},
        "no_time.gcode": {"modified": 0},
    }


def _make(files=None, printed=("old_printed.gcode",), busy=("old_busy.gcode",)):
    mod = _load()
    now = time.time()
    fm = _FM(files if files is not None else _files(now), busy)
    server = _Server(fm, _History(list(printed)))
    comp = mod.load_component(_Config(server))
    asyncio.run(comp.component_init())
    return mod, comp, server, fm


def _call(server, path, **args):
    return asyncio.run(server.endpoints[path][1](_Req(**args)))


def test_it_ships_off_and_checks_ten_minutes_after_start_then_daily():
    mod, comp, server, fm = _make()
    assert comp.enabled is False
    assert server.loop.timers[0].started == 600.
    st = _call(server, "/server/strata_autodelete/status")
    assert st["enabled"] is False and st["days"] == 30.


def test_off_the_timer_deletes_nothing():
    mod, comp, server, fm = _make()
    nxt = asyncio.run(server.loop.timers[0].cb(1000.))
    assert fm.deleted == []
    assert nxt == 1000. + 24 * 3600.


def test_only_never_printed_files_past_the_age_go():
    now = time.time()
    victims = _load().pick_victims(_files(now), {"old_printed.gcode"}, now, 30)
    assert victims == ["old_busy.gcode", "old_never.gcode",
                       "sub/old_never.gcode"]


def test_a_folder_limits_it():
    now = time.time()
    assert _load().pick_victims(_files(now), set(), now, 30,
                                folder="sub") == ["sub/old_never.gcode"]


def test_on_the_timer_deletes_and_a_file_in_use_is_kept():
    mod, comp, server, fm = _make()
    st = _call(server, "/server/strata_autodelete/settings", enabled="true")
    assert st["enabled"] is True
    asyncio.run(server.loop.timers[0].cb(1000.))
    assert sorted(fm.deleted) == ["old_never.gcode", "sub/old_never.gcode"]
    st = _call(server, "/server/strata_autodelete/status")
    assert st["last_deleted"] == ["old_never.gcode", "sub/old_never.gcode"]
    assert st["last_run"] > 0


def test_the_switch_is_kept_in_the_database():
    mod, comp, server, fm = _make()
    _call(server, "/server/strata_autodelete/settings", enabled="true")
    ns = server.comps["database"].ns["strata_autodelete"]
    assert ns.data["enabled"] is True
    comp2 = mod.load_component(_Config(server))
    asyncio.run(comp2.component_init())
    assert comp2.enabled is True


def test_a_dry_run_lists_and_deletes_nothing():
    mod, comp, server, fm = _make()
    r = _call(server, "/server/strata_autodelete/run", dry_run="true")
    assert r == {"dry_run": True, "files": ["old_busy.gcode",
                                             "old_never.gcode",
                                             "sub/old_never.gcode"]}
    assert fm.deleted == []


def test_printed_means_any_job_in_history():
    mod, comp, server, fm = _make()
    printed = asyncio.run(comp.printed_files())
    assert printed == {"old_printed.gcode"}
    assert "DISTINCT filename FROM job_history" in \
        server.comps["history"].history_table.sql[0]


def test_the_shipped_moonraker_conf_loads_it():
    text = open(CONF).read()
    assert re.search(r"^\[strata_autodelete\]\s*\ndays: 30\b", text, re.M)


def test_the_calls_it_makes_exist_in_the_pinned_moonraker():
    base = os.path.join(ROOT, "work", "pkg", "moonraker", "moonraker")
    if not os.path.isdir(base):
        pytest.skip("Moonraker build tree not present")
    db = open(os.path.join(base, "components", "database.py")).read()
    assert "def register_local_namespace(" in db
    ns = db[db.index("class NamespaceWrapper"):]
    assert "    def insert(" in ns and "    def get(" in ns
    hist = open(os.path.join(base, "components", "history.py")).read()
    assert 'HIST_TABLE = "job_history"' in hist
    assert "self.history_table = database.register_table(" in hist
    assert "filename TEXT" in hist
    fm = open(os.path.join(base, "components", "file_manager",
                           "file_manager.py")).read()
    assert "def get_file_list(" in fm and "async def delete_file(" in fm
    # a file being printed is refused by delete_file itself
    body = fm[fm.index("async def delete_file("):]
    assert "_handle_operation_check(full_path)" in body[:1200]
    loop = open(os.path.join(base, "eventloop.py")).read()
    assert "def register_timer(" in loop
    assert "TimerCallback = Callable[[float], Union[float, Awaitable[float]]]" \
        in loop
