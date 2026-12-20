"""Our Klipper fork (github.com/A-to-PC/klipper): the level board wake.

FlashForge's klippy.py ran /usr/prog/bin/wakeup_level after EVERY exit. That
program waits, with no time limit, for the level board's boot stage to say
"Ready", which only comes when the exit reset the board. Any other exit hung,
and a Klipper killed while it hung left wakeup_level on ttyS7 reading the next
Klipper's replies (17/12/2026, s6.log: "levelboard: Unable to connect" until a
power cycle; seen on stock board firmware too).

The fix is a commit on our fork, so these tests read the klippy.py the build
unpacks. It runs wakeup_level only after a real reset, for at most 10 s, and
kills it with Klipper. What is shown here: Klipper comes from our fork; the
decision uses the real mcu.py/serialhdl.py reset code; the time limit and the
tie to Klipper hold for a real child process; and Strata overlays no file
Klipper has, so a fix cannot hide outside the fork again. Whether the level
board then answers is for the printer to show.
"""

import ast
import os
import signal
import subprocess
import sys
import textwrap
import time
import types
import importlib.util

import pytest

from lib.klipper_pin import member_names, pinned_file
from lib.paths import ROOT

pytestmark = pytest.mark.static

KLIPPY = pinned_file("klippy.py")
if KLIPPY is None:
    pytest.skip("pinned klipper tarball not fetched (make vendor)",
                allow_module_level=True)
FETCH = ROOT / "bin" / "fetch-assets.sh"
PAYLOAD = ROOT / "pkgs" / "klipper" / "payload" / "klipper" / "klippy"


def _pinned(member):
    return pinned_file(member).read_text()


def _methods(src, cls, names):
    """Real method source from a class in a pinned file, by name."""
    tree = ast.parse(src)
    node = next(n for n in tree.body
                if isinstance(n, ast.ClassDef) and n.name == cls)
    out = {}
    for fn in node.body:
        if isinstance(fn, ast.FunctionDef) and fn.name in names:
            out[fn.name] = ast.get_source_segment(src, fn)
    assert set(out) == set(names), set(names) - set(out)
    return "".join(textwrap.indent(textwrap.dedent(out[n]), "    ") + "\n"
                   for n in names)


# ------------------------------------------------------------- the source


def test_klipper_comes_from_our_fork():
    assert ('get "https://github.com/A-to-PC/klipper/archive/'
            '$KLIPPER_VERSION.tar.gz"') in FETCH.read_text()


def test_the_pinned_klippy_has_the_guarded_wake():
    src = KLIPPY.read_text()
    assert 'os.system("cd /usr/prog/bin && ./wakeup_level")' not in src
    assert 'WAKEUP_LEVEL = "/usr/prog/bin/wakeup_level"' in src
    assert "WAKEUP_LEVEL_TIMEOUT = 10." in src
    assert "libc.prctl(1, signal.SIGKILL, 0, 0, 0)" in src


def test_strata_overlays_no_file_klipper_has():
    # Fixes to Klipper's own files are commits on the fork. What Strata
    # stages on top of the tree must be add-ons Klipper does not ship.
    ours = {p.relative_to(PAYLOAD).as_posix() for p in PAYLOAD.rglob("*.py")
            if "__pycache__" not in p.parts}
    assert "extras/ff_toolchange.py" in ours
    clash = sorted(ours & member_names())
    assert not clash, "commit these to github.com/A-to-PC/klipper: %s" % clash


# ------------------------------------------------- the decision, real code

KLIPPY_IMPORTS = ("util", "reactor", "queuelogger", "msgproto", "gcode",
                  "configfile", "pins", "mcu", "toolhead", "webhooks")


def _load_klippy(path, monkeypatch):
    """klippy.py with its sibling imports stubbed (no cffi/greenlet here)."""
    for name in KLIPPY_IMPORTS:
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    sys.modules["configfile"].error = type("error", (Exception,), {})
    sys.modules["configfile"].sentinel = object()
    sys.modules["gcode"].CommandError = type("CommandError", (Exception,), {})
    spec = importlib.util.spec_from_file_location(
        "klippy_under_test_%d" % id(path), path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Cmd:
    def __init__(self, log, what):
        self.log, self.what = log, what

    def send(self, *a, **kw):
        self.log.append(self.what)


class _Reactor:
    def monotonic(self):
        return 0.

    def pause(self, t):
        return t

    def run(self):
        return None


def _mcu_classes():
    ns = {"logging": __import__("logging")}
    exec("class Serial:\n" + _methods(_pinned("serialhdl.py"), "SerialReader",
                                      ["disconnect"]), ns)
    exec("class MCU:\n" + _methods(_pinned("mcu.py"), "MCU", [
        "_disconnect", "_shutdown", "_restart_via_command",
        "_firmware_restart"]), ns)
    return ns["Serial"], ns["MCU"]


def _board(name, sent, connected=True, answering=True,
           reset=True, config_reset=True, method="command"):
    Serial, MCU = _mcu_classes()
    ser = Serial()
    ser.serialqueue = object() if connected else None
    ser.background_thread = None
    ser.serial_dev = None
    ser.pending_notifications = {}
    ser.ffi_lib = types.SimpleNamespace(serialqueue_exit=lambda q: None)
    m = MCU()
    m._name = name
    m._serial = ser
    m._reactor = _Reactor()
    m._restart_method = method
    m._is_mcu_bridge = False
    m._is_shutdown = False
    m._steppersync = None
    m._clocksync = types.SimpleNamespace(is_active=lambda: answering)
    known = connected  # commands are looked up when the board connects
    m._reset_cmd = _Cmd(sent, name + " reset") if reset and known else None
    m._config_reset_cmd = (_Cmd(sent, name + " config_reset")
                           if config_reset and known else None)
    m._emergency_stop_cmd = _Cmd(sent, name + " estop") if known else None
    return m


def _exit(path, monkeypatch, run_result, level=None, **level_kw):
    """Run Printer.run() to its end; return what was run to wake the board."""
    mod = _load_klippy(path, monkeypatch)
    sent, woke = [], []

    def rec_system(cmd):
        if "wakeup_level" in cmd:
            woke.append(cmd)
        return 0

    def rec_run(argv, **kw):
        if "wakeup_level" in " ".join(argv):
            woke.append(argv)
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(os, "system", rec_system)
    monkeypatch.setattr(subprocess, "run", rec_run)
    p = mod.Printer.__new__(mod.Printer)
    p.reactor = _Reactor()
    p.run_result = run_result
    p.event_handlers = {}
    p.objects = {}
    boards = [_board("mcu", sent)]
    if level is not False:
        boards.append(_board("levelboard", sent, **level_kw))
    for b in boards:
        p.objects["mcu" if b._name == "mcu" else "mcu " + b._name] = b
        # mcu.py's own registrations (MCU.__init__)
        p.event_handlers.setdefault("klippy:firmware_restart",
                                    []).append(b._firmware_restart)
        p.event_handlers.setdefault("klippy:disconnect",
                                    []).append(b._disconnect)
    assert p.run() == run_result
    return woke, sent


# (case, run_result, level board, should wake)
CASES = [
    ("config error before any board connected", "error_exit",
     dict(connected=False), False),
    ("crash with the level board connected, no reset", "error_exit",
     dict(), False),
    ("plain RESTART: the boards are not reset", "restart", dict(), False),
    ("clean exit", "exit", dict(), False),
    ("FIRMWARE_RESTART: level board reset", "firmware_restart", dict(), True),
    ("FIRMWARE_RESTART via config_reset only", "firmware_restart",
     dict(reset=False), True),
    ("FIRMWARE_RESTART, level board not answering: no reset sent",
     "firmware_restart", dict(answering=False), False),
    ("FIRMWARE_RESTART before the level board connected",
     "firmware_restart", dict(connected=False), False),
    ("FIRMWARE_RESTART, no level board in the config",
     "firmware_restart", False, False),
]


@pytest.mark.parametrize("case,run_result,level,wake", CASES,
                         ids=[c[0] for c in CASES])
def test_wakes_only_when_the_exit_reset_the_level_board(
        monkeypatch, case, run_result, level, wake):
    kw = level if isinstance(level, dict) else {}
    woke, sent = _exit(KLIPPY, monkeypatch, run_result,
                       level=None if level is not False else False, **kw)
    assert len(woke) == (1 if wake else 0), (case, woke, sent)
    if wake:
        assert woke[0] == ["/usr/prog/bin/wakeup_level"]
        assert any(s.startswith("levelboard ") and "reset" in s
                   for s in sent), sent


# --------------------------------------------- the child process, for real


def _script(tmp_path, body):
    f = tmp_path / "wakeup_level"
    f.write_text("#!/bin/sh\n" + body)
    f.chmod(0o755)
    return f


def _gone(pid):
    try:
        with open("/proc/%d/stat" % pid) as f:
            return f.read().split(") ")[1][0] in "ZX"
    except FileNotFoundError:
        return True


def _printer(monkeypatch, script, timeout):
    mod = _load_klippy(KLIPPY, monkeypatch)
    p = mod.Printer.__new__(mod.Printer)
    p.WAKEUP_LEVEL = str(script)
    p.WAKEUP_LEVEL_TIMEOUT = timeout
    return p


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="linux prctl")
def test_wake_runs_in_its_own_folder_and_returns(monkeypatch, tmp_path, caplog):
    out = tmp_path / "out"
    s = _script(tmp_path, 'pwd > "%s"\necho "MCU restart ok!"\n' % out)
    caplog.set_level("INFO")
    _printer(monkeypatch, s, 10.)._wake_level_board()
    assert out.read_text().strip() == str(tmp_path)
    assert "wakeup_level exited 0" in caplog.text


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="linux prctl")
def test_wake_that_never_gets_ready_is_killed_at_the_limit(
        monkeypatch, tmp_path, caplog):
    pidf = tmp_path / "pid"
    s = _script(tmp_path, 'echo $$ > "%s"\nexec sleep 100\n' % pidf)
    t = time.monotonic()
    _printer(monkeypatch, s, 1.)._wake_level_board()
    assert time.monotonic() - t < 5
    assert _gone(int(pidf.read_text()))
    assert "got no 'Ready' in 1s; killed it" in caplog.text


CHILD = r'''
import sys, types, importlib.util
for n in %r:
    sys.modules[n] = types.ModuleType(n)
sys.modules["configfile"].error = Exception
sys.modules["configfile"].sentinel = object()
sys.modules["gcode"].CommandError = Exception
spec = importlib.util.spec_from_file_location("k", sys.argv[1])
k = importlib.util.module_from_spec(spec); spec.loader.exec_module(k)
p = k.Printer.__new__(k.Printer)
p.WAKEUP_LEVEL = sys.argv[2]
p.WAKEUP_LEVEL_TIMEOUT = 60.
p._wake_level_board()
''' % (KLIPPY_IMPORTS,)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="linux prctl")
def test_wake_dies_with_klipper(tmp_path):
    # The 17/12 failure: Klipper killed while wakeup_level waited, and
    # wakeup_level stayed on the port. Kill the "Klipper" here the same way.
    pidf = tmp_path / "pid"
    s = _script(tmp_path, 'echo $$ > "%s"\nexec sleep 100\n' % pidf)
    klipper = subprocess.Popen([sys.executable, "-c", CHILD, str(KLIPPY),
                                str(s)])
    try:
        deadline = time.monotonic() + 20
        while not (pidf.exists() and pidf.read_text().strip()):
            assert time.monotonic() < deadline, "wake never started"
            time.sleep(0.05)
        pid = int(pidf.read_text())
        assert not _gone(pid)
        klipper.send_signal(signal.SIGKILL)
        klipper.wait()
        deadline = time.monotonic() + 3
        while not _gone(pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        alive = not _gone(pid)
        if alive:
            os.kill(pid, signal.SIGKILL)
        assert not alive, "wakeup_level outlived Klipper"
    finally:
        if klipper.poll() is None:
            klipper.kill()
