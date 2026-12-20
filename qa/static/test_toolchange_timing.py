"""The per-change timing log, and the three tool change speed-ups.

These run the real _toolchange, _release and _grab against a stand-in
toolhead that keeps a print clock: moves queue in a lookahead and are planned
(their timing callbacks fired) at the next wait, starting no sooner than the
restart delay its module's BUFFER_TIME_START says. Sensors always read the
way a good change needs. So they pin what is logged, what is measured, and
which commands each option changes -- not how the head moves on a printer.

make() reads the [ff_toolchange] options the way the printer does, so a bare
make() is the shipped config: all three speed-ups on. Each one switched off
gives back the commands the module sent before them (git HEAD).
"""
import importlib.util
import math
import re
import subprocess
import sys
import types
from types import SimpleNamespace

import pytest

from lib.paths import ROOT

pytestmark = pytest.mark.static

REL = "pkgs/klipper/payload/klipper/klippy/extras/ff_toolchange.py"
MODULE = ROOT / REL

DOCKS = {0: (290.0, 55.7), 1: (290.0, 106.3), 2: (290.0, 155.8),
         3: (290.0, 205.3)}
MACRO_TIME = {"MOTOR_GRAB": 0.45, "MOTOR_GRAB2": 1.5, "MOTOR_RELEASE": 0.5,
              "MOTOR_STOP": 0.0}


class CommandError(Exception):
    pass


# The stand-in toolhead lives in a module of its own with the constant
# ff_toolchange lowers, the way Klipper's toolhead.py does.
FAKE_MODULE = types.ModuleType("ff_fake_toolhead")
FAKE_MODULE.BUFFER_TIME_START = 0.25
sys.modules[FAKE_MODULE.__name__] = FAKE_MODULE


class Move:
    def __init__(self, duration):
        self.duration = duration
        self.timing_callbacks = []


class Lookahead:
    def __init__(self):
        self.queue = []

    def get_last(self):
        return self.queue[-1] if self.queue else None


class Clock:
    def __init__(self):
        self.now = 100.0

    def monotonic(self):
        return self.now

    def pause(self, waketime):
        self.now = max(self.now, waketime)
        return self.now


class FakeToolhead:
    def __init__(self, clock, position):
        self.clock = clock
        self.lookahead = Lookahead()
        self.mcu = SimpleNamespace(estimated_print_time=lambda t: t)
        self.print_time = 0.0
        self.position = list(position) + [0.0, 0.0]
        self.accel = 20000.0
        self.restart_delays = []
        self.sync_handlers = []

    def get_position(self):
        return list(self.position)

    def get_status(self, eventtime):
        return {"max_accel": self.accel, "square_corner_velocity": 9.0,
                "minimum_cruise_ratio": 0.5, "homed_axes": "xyz"}

    def get_extruder(self):
        return SimpleNamespace(
            get_status=lambda t: {"can_extrude": True})

    def queue_move(self, duration):
        self.lookahead.queue.append(Move(duration))

    def register_lookahead_callback(self, callback):
        last = self.lookahead.get_last()
        if last is None:
            callback(max(self.clock.now, self.print_time))
            return
        last.timing_callbacks.append(callback)

    def flush(self):
        if not self.lookahead.queue:
            return
        # A restart after the head stood still waits the restart delay, read
        # from the module constant at that moment, as _calc_print_time does.
        if self.print_time < self.clock.now:
            delay = FAKE_MODULE.BUFFER_TIME_START
            self.restart_delays.append(delay)
            self.print_time = self.clock.now + delay
            for handler in self.sync_handlers:
                handler(self.clock.now, self.clock.now, self.print_time)
        for move in self.lookahead.queue:
            self.print_time += move.duration
            for cb in move.timing_callbacks:
                cb(self.print_time)
        self.lookahead.queue = []

    def wait_moves(self):
        self.flush()
        self.clock.now = max(self.clock.now, self.print_time)


FakeToolhead.__module__ = FAKE_MODULE.__name__


def _words(script):
    return {w[0]: float(w[1:]) for w in script.split()[1:]
            if len(w) > 1 and w[0] in "XYFIJ"}


def load(path=MODULE, name="anvil_ff_toolchange_timing"):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Config:
    def __init__(self, **values):
        self.values = values

    def getboolean(self, name, default=None):
        return self.values.get(name, default)

    def getfloat(self, name, default=None, **limits):
        return self.values.get(name, default)


def make(module, start=(120.0, 130.0), mounted=0, config=None, **options):
    FAKE_MODULE.BUFFER_TIME_START = 0.25
    clock = Clock()
    th = FakeToolhead(clock, start)
    tc = module.FFToolchange.__new__(module.FFToolchange)
    tc.log, tc.info = [], []
    tc.changing = False
    tc.reactor = clock
    tc.x_safe, tc.fast_feed, tc.accel_move = 250.0, 36000, 8640
    tc.corner_radius = 20.0
    tc.corner_velocity, tc.minimum_cruise_ratio = 20.0, 0.0
    tc.contact_depth = tc.contact_margin = 2.5
    tc.contact_speed = tc.withdrawal_speed = 20.0
    tc.contact_accel, tc.ease_distance = 50.0, 5.0
    tc.lock_bed_distance, tc.lock_finish_wait = 20.0, 0.0
    tc.accel_restore = None
    tc.dock_retract = tc.dock_unretract = 0.0
    tc.pending_unretract = 0.0
    tc.release_overlap = None
    tc.grab_macro, tc.grab2_macro = "MOTOR_GRAB", "MOTOR_GRAB2"
    tc.release_macro, tc.stop_macro = "MOTOR_RELEASE", "MOTOR_STOP"
    tc.x_correction, tc.dock_x_offset = 0.0, []
    tc.tools = [SimpleNamespace(
        dock_x=DOCKS[i][0], dock_y=DOCKS[i][1], has_dock=lambda: True,
        extruder_name="extruder" if i == 0 else "extruder%d" % i)
        for i in range(4)]
    tc.gcode = SimpleNamespace(respond_info=tc.info.append)
    tc.afc = None
    tc.fail_release = False
    gcode_move = SimpleNamespace(get_status=lambda: {
        "absolute_coordinates": True, "speed": 6000.0})

    def lookup_object(name, default=None):
        return {"toolhead": th, "gcode_move": gcode_move,
                "AFC": tc.afc}.get(name, default)

    tc.printer = SimpleNamespace(command_error=CommandError,
                                 lookup_object=lookup_object,
                                 is_shutdown=lambda: False)
    # The option reader as on the printer (a HEAD module has none).
    if hasattr(tc, "_read_change_options"):
        tc._read_change_options(Config(**(config or {})))
    for key, value in options.items():
        setattr(tc, key, value)
    if hasattr(tc, "_handle_sync_print_time"):
        th.sync_handlers.append(tc._handle_sync_print_time)

    def run(script):
        tc.log.append(script)
        cmd = script.split()[0]
        if cmd in ("G1", "G2", "G3"):
            w = _words(script)
            if "F" in w:
                th.feed = w["F"] / 60.0
            target = [w.get("X", th.position[0]), w.get("Y", th.position[1])]
            dist = math.hypot(target[0] - th.position[0],
                              target[1] - th.position[1])
            speed = getattr(th, "feed", 100.0)
            th.position[0], th.position[1] = target
            if dist:
                th.queue_move(dist / speed + speed / th.accel)
        elif cmd == "SET_VELOCITY_LIMIT" and "ACCEL=" in script:
            th.accel = float(script.split("ACCEL=")[1].split()[0])
        elif cmd in MACRO_TIME:
            if cmd == "MOTOR_RELEASE" and tc.fail_release:
                raise CommandError("endstop not triggered")
            th.wait_moves()
            clock.now += MACRO_TIME[cmd]
            at = at_dock()
            if cmd == "MOTOR_RELEASE" and state["held"] is not None:
                state["docked"].add(state["held"])
                state["held"] = None
            elif cmd == "MOTOR_GRAB" and at in state["docked"]:
                state["docked"].discard(at)
                state["held"] = at

    # Sensors from a small model: which heads sit in docks, which is held.
    state = {"held": mounted if mounted >= 0 else None,
             "docked": {t for t in DOCKS if t != mounted}}

    def at_dock(reach=8.0):
        x, y = th.position[0], th.position[1]
        for tool, (dx, dy) in DOCKS.items():
            if abs(y - dy) < 0.5 and dx - reach <= x <= dx + 0.5:
                return tool
        return None

    def in_location(tool, eventtime=None):
        return tool in state["docked"] or (
            state["held"] == tool and at_dock(0.5) == tool)

    def grab_sensor(eventtime=None):
        return state["held"] is not None or at_dock() in state["docked"]

    tc._run = run
    tc._wait_moves = th.wait_moves
    tc._sleep = lambda s: clock.pause(clock.now + s)

    def poll(check, timeout):
        clock.pause(clock.now + 0.05)
        return bool(check())
    tc._poll_until = poll
    tc._in_location = in_location
    tc._grab_sensor = grab_sensor
    tc._ensure_homed = lambda *a: None
    tc._derive_current_tool = lambda: (mounted, "sensors")
    tc._set_tool_frame = lambda tool: None
    tc._arm_runout = lambda tool, reset=True: None
    tc._disarm_runout = lambda: None
    return tc, th


GCMD = SimpleNamespace(get=lambda name, default=None: default,
                       error=CommandError)

LINE = re.compile(
    r"^Tool change T0->T2: dock\+pickup (\d+\.\d\d)s \(seat (\d+\.\d\d), "
    r"unlocked (\d+\.\d\d), at mount (\d+\.\d\d), locked (\d+\.\d\d), "
    r"verified (\d+\.\d\d)\); from print (\d+\.\d\d)s$")


def change(tc, tool=2):
    tc._toolchange(GCMD, tool)
    return [line for line in tc.info if line.startswith("Tool change")]


def test_one_line_per_change_with_every_phase_in_order():
    tc, _ = make(load(), log_timing=True)
    lines = change(tc)
    assert len(lines) == 1
    m = LINE.match(lines[0])
    assert m, lines[0]
    total, *phases, travel = map(float, m.groups())
    assert all(p > 0 for p in phases)
    assert sum(phases) == pytest.approx(total, abs=0.03)
    assert travel > 0


def test_the_trip_from_the_print_is_not_in_dock_plus_pickup():
    # Both come from the print, so the lane move is queued and the seat
    # follows it without a restart, as on a printer.
    near, _ = make(load(), start=(240.0, 70.0), log_timing=True)
    far, _ = make(load(), start=(60.0, 230.0), log_timing=True)
    m_near, m_far = (LINE.match(change(t)[0]) for t in (near, far))
    assert float(m_far.group(1)) == pytest.approx(float(m_near.group(1)),
                                                  abs=0.01)
    assert float(m_far.group(7)) > float(m_near.group(7)) + 0.1


def test_a_pickup_with_nothing_mounted_has_no_release_phases():
    tc, _ = make(load(), mounted=-1, log_timing=True)
    (line,) = change(tc)
    assert re.match(r"^Tool change none->T2: dock\+pickup \d+\.\d\ds "
                    r"\(at mount \d+\.\d\d, locked \d+\.\d\d, "
                    r"verified \d+\.\d\d\); from print \d+\.\d\ds$", line)


def test_the_trip_back_is_timed_from_afcs_restore_move():
    tc, th = make(load(), log_timing=True)

    def restore_pos(*a, **k):
        tc._run("G1 X120.000 Y130.000 F36000")
    tc.afc = SimpleNamespace(restore_pos=restore_pos)
    tc._hook_afc_restore()
    change(tc)
    tc.afc.restore_pos()
    assert not [l for l in tc.info if "back to print" in l]  # still queued
    th.wait_moves()
    back = [l for l in tc.info if "back to print" in l]
    assert len(back) == 1
    assert re.match(r"^Tool change T0->T2: back to print \d+\.\d\ds$", back[0])


def test_timing_off_logs_nothing_and_sends_the_same_commands():
    on, _ = make(load(), log_timing=True)
    off, _ = make(load(), log_timing=False)
    change(on)
    change(off)
    assert not [l for l in off.info if l.startswith("Tool change")]
    assert on.log == off.log


# The last commit before the tool change speed-ups. These tests used HEAD while
# the speed-ups were uncommitted; once 8cf8fc0 committed them, HEAD had them
# too and stopped being "today's" commands to compare against.
BEFORE_SPEED_UPS = "788b803"


def _head_module(tmp_path):
    try:
        text = subprocess.run(["git", "show", BEFORE_SPEED_UPS + ":" + REL], cwd=ROOT,
                              capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git history not available")
    path = tmp_path / "ff_toolchange_head.py"
    path.write_text(text, encoding="utf-8")
    return load(path, "anvil_ff_toolchange_head")


ALL_OFF = {"fast_change": False}
EACH_OFF = {"restart": {"change_start_delay": 0.0},
            "exit": {"fast_exit_after_lock": False},
            "bed-in": {"bed_in_speed": 0.0}}


def test_with_every_speed_up_off_the_commands_are_todays(tmp_path):
    head, _ = make(_head_module(tmp_path))
    now, _ = make(load(), config=ALL_OFF)
    change(head)
    change(now)
    assert now.log == head.log


def test_each_switch_off_with_the_others_off_too_is_todays(tmp_path):
    # fast_change stays on; the three set off one by one still win over it.
    head, _ = make(_head_module(tmp_path))
    now, now_th = make(load(), config=dict(
        kv for off in EACH_OFF.values() for kv in off.items()))
    change(head)
    change(now)
    assert now.log == head.log
    assert set(now_th.restart_delays) == {0.25}


def _exit_after_lock(log):
    after = log[log.index("MOTOR_GRAB2"):]
    i = next(i for i, c in enumerate(after) if c.startswith("G1 X250"))
    return after[i - 1:i + 1]


def _bed_in(log):
    i = next(i for i, c in enumerate(log) if c.startswith("G1 X270.000000"))
    return log[i - 1:i + 1]


TODAY_EXIT = ["SET_VELOCITY_LIMIT ACCEL=50.000", "G1 X250.000000 F1200.000"]
TODAY_BED_IN = ["SET_VELOCITY_LIMIT ACCEL=50.000", "G1 X270.000000 F1200.000"]


def test_shipped_leaves_the_locked_head_at_travel_speed():
    tc, _ = make(load())
    change(tc)
    assert _exit_after_lock(tc.log) == [
        "SET_VELOCITY_LIMIT ACCEL=8640", "G1 X250.000000 F36000"]


def test_shipped_beds_in_at_stocks_f4800_and_accel_8000():
    tc, _ = make(load())
    change(tc)
    assert _bed_in(tc.log) == [
        "SET_VELOCITY_LIMIT ACCEL=8000.000", "G1 X270.000000 F4800.000"]
    # bed_in_accel 0 falls back to accel_move.
    own, _ = make(load(), config={"bed_in_accel": 0.0})
    change(own)
    assert _bed_in(own.log)[0] == "SET_VELOCITY_LIMIT ACCEL=8640.000"


@pytest.mark.parametrize("which", sorted(EACH_OFF))
def test_one_switch_off_gives_back_todays_commands_for_that_step(which):
    # One after the other: the two stand-ins share the toolhead module, and
    # a change leaves its short delay for the next restart to put back.
    on, on_th = make(load())
    change(on)
    off, off_th = make(load(), config=EACH_OFF[which])
    change(off)
    # The step switched off is today's ...
    if which == "exit":
        assert _exit_after_lock(off.log) == TODAY_EXIT
    elif which == "bed-in":
        assert _bed_in(off.log) == TODAY_BED_IN
    else:
        assert set(off_th.restart_delays) == {0.25}
    # ... the other two stay sped up.
    if which != "exit":
        assert _exit_after_lock(off.log) == _exit_after_lock(on.log)
    if which != "bed-in":
        assert _bed_in(off.log) == _bed_in(on.log)
    if which != "restart":
        assert set(off_th.restart_delays) == {0.1}
    # The restart delay alone changes no command.
    if which == "restart":
        assert off.log == on.log


def test_shipped_short_restart_delay_during_the_change_then_put_back():
    tc, th = make(load())
    change(tc)
    assert th.restart_delays and set(th.restart_delays) == {0.1}
    # Kept for the first restart after the change (AFC's move back) ...
    assert FAKE_MODULE.BUFFER_TIME_START == 0.1
    tc._run("G1 X120.000 Y130.000 F36000")
    th.wait_moves()
    assert th.restart_delays[-1] == 0.1
    # ... which puts it back.
    assert FAKE_MODULE.BUFFER_TIME_START == 0.25
    assert not hasattr(FAKE_MODULE, "_ff_buffer_time_start")


def test_restart_delay_put_back_at_once_when_a_change_fails():
    tc, _ = make(load())
    assert tc.change_start_delay == 0.1
    tc.fail_release = True
    with pytest.raises(CommandError):
        change(tc)
    assert FAKE_MODULE.BUFFER_TIME_START == 0.25
    assert not [l for l in tc.info if l.startswith("Tool change")]
    assert tc._marks is None


def test_restart_delay_left_over_from_a_restart_is_put_back_when_ready():
    tc, _ = make(load())
    tc._apply_start_delay()
    assert FAKE_MODULE.BUFFER_TIME_START == 0.1
    tc._restore_start_delay()
    assert FAKE_MODULE.BUFFER_TIME_START == 0.25


@pytest.mark.parametrize("values,expected", [
    ({}, (True, 0.1, True, 80.0, 8000.0)),
    ({"fast_change": False}, (True, 0.0, False, 0.0, 8000.0)),
    ({"bed_in_speed": 0.0}, (True, 0.1, True, 0.0, 8000.0)),
    ({"fast_change": False, "fast_exit_after_lock": True},
     (True, 0.0, True, 0.0, 8000.0)),
    ({"log_timing": False}, (False, 0.1, True, 80.0, 8000.0)),
], ids=["shipped", "all-off", "one-off", "all-off-plus-one", "no-log"])
def test_options_default_on_and_each_switches_off(values, expected):
    module = load()
    tc = module.FFToolchange.__new__(module.FFToolchange)
    tc.fast_feed = 36000
    tc._read_change_options(Config(**values))
    assert (tc.log_timing, tc.change_start_delay, tc.fast_exit_after_lock,
            tc.bed_in_speed, tc.bed_in_accel) == expected
