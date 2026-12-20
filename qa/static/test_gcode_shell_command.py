"""RUN_SHELL_COMMAND ... WAIT=1 holds the macro until the command has ended.

Found on the printer 19/12/2026: AC_CALIBRATE_ALL's Save all ran
`RUN_SHELL_COMMAND CMD=strata_set_pa` and then SAVE_CONFIG. The shell command
runs in a thread and RUN_SHELL_COMMAND returned at once, so SAVE_CONFIG read
printer.cfg before strata-set-pa had written it and saved the old pressure
advance back over the new (its own backup, renamed a moment later, held the
new block). WAIT=1 makes the macro wait, with the reactor still running.
"""
import importlib.util
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "pkgs" / "klipper" / "payload" / "klipper" / "klippy" / "extras" / "gcode_shell_command.py"


def _load():
    spec = importlib.util.spec_from_file_location("gcode_shell_command_t", MODULE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Reactor:
    def __init__(self):
        self.paused = 0
        self.lock = threading.Lock()
        self.pending = []

    def monotonic(self):
        return time.monotonic()

    def pause(self, waketime):
        self.paused += 1
        self.run_callbacks()
        time.sleep(max(0.0, waketime - time.monotonic()))
        return time.monotonic()

    def register_async_callback(self, cb):
        with self.lock:
            self.pending.append(cb)

    def run_callbacks(self):
        with self.lock:
            cbs, self.pending = self.pending, []
        for cb in cbs:
            cb(time.monotonic())


class GCode:
    def __init__(self):
        self.handlers = {}
        self.said = []

    def register_mux_command(self, cmd, key, value, func, desc=None):
        self.handlers[(cmd, value)] = func

    def respond_info(self, msg):
        self.said.append(msg)


class Printer:
    def __init__(self):
        self.reactor = Reactor()
        self.gcode = GCode()

    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name):
        assert name == "gcode"
        return self.gcode


class Config:
    def __init__(self, printer, command):
        self.printer = printer
        self.command = command

    def get_printer(self):
        return self.printer

    def get_name(self):
        return "gcode_shell_command slow"

    def get(self, key):
        assert key == "command"
        return self.command

    def getfloat(self, key, default, above=None):
        return default

    def getboolean(self, key, default):
        return default

    def error(self, msg):
        return Exception(msg)


class GCmd:
    def __init__(self, **params):
        self.params = params

    def get(self, key, default=None):
        return self.params.get(key, default)

    def get_int(self, key, default=None, minval=None, maxval=None):
        return int(self.params.get(key, default))

    def error(self, msg):
        return Exception(msg)


def _setup(tmp_path):
    mark = tmp_path / "written"
    script = tmp_path / "slow.py"
    script.write_text(
        "import sys, time\n"
        "time.sleep(0.4)\n"
        "open(sys.argv[1], 'w').write('done')\n"
        "print('slow: wrote it')\n")
    printer = Printer()
    mod = _load()
    sc = mod.load_config_prefix(Config(printer, '"%s" "%s"' % (sys.executable, script)))
    run = printer.gcode.handlers[("RUN_SHELL_COMMAND", "slow")]
    return sc, run, mark, printer


def test_wait_1_returns_only_after_the_command_has_finished(tmp_path):
    sc, run, mark, printer = _setup(tmp_path)
    run(GCmd(PARAMS='"%s"' % mark, WAIT="1"))
    # The next line of the macro (SAVE_CONFIG in _CAL_SAVE) runs here.
    assert mark.read_text() == "done"
    # The reactor was kept running while it waited, and the command's own
    # output reached the console before RUN_SHELL_COMMAND returned.
    assert printer.reactor.paused > 0
    assert "slow: wrote it" in printer.gcode.said


def test_without_wait_it_still_returns_at_once(tmp_path):
    # Long commands (an update install) must not hold the gcode queue.
    sc, run, mark, printer = _setup(tmp_path)
    t0 = time.monotonic()
    run(GCmd(PARAMS='"%s"' % mark))
    assert time.monotonic() - t0 < 0.3
    assert not mark.exists()
    deadline = time.monotonic() + 5
    while not mark.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert mark.exists()
