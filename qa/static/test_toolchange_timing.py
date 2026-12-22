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
    def __init__(self, duration, start=None, end=None):
        self.duration = duration
        self.start, self.end = start, end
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
        # (print time start, end, (x, y) start, end) of every planned move.
        self.segments = []
        self.home = tuple(position)

    def get_position(self):
        return list(self.position)

    def get_status(self, eventtime):
        return {"max_accel": self.accel, "square_corner_velocity": 9.0,
                "minimum_cruise_ratio": 0.5, "homed_axes": "xyz"}

    def get_extruder(self):
        return SimpleNamespace(
            get_status=lambda t: {"can_extrude": True})

    def queue_move(self, duration, start=None, end=None):
        self.lookahead.queue.append(Move(duration, start, end))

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
            begin = self.print_time
            self.print_time += move.duration
            if move.start is not None:
                self.segments.append(
                    (begin, self.print_time, move.start, move.end))
            for cb in move.timing_callbacks:
                cb(self.print_time)
        self.lookahead.queue = []

    def wait_moves(self):
        self.flush()
        self.clock.now = max(self.clock.now, self.print_time)


FakeToolhead.__module__ = FAKE_MODULE.__name__


class FlowToolhead(FakeToolhead):
    """Klipper's toolhead as speed-up g reads it: get_last_move_time commits
    the lookahead and returns where it ends on the print clock, and the head
    is where its planned moves put it at the host's "now" (estimated print
    time = the host clock here). Sensor changes the lock makes happen at the
    stroke's end on the print clock (events), not when the host sent it."""

    can_pause = True

    def __init__(self, clock, position):
        super().__init__(clock, position)
        self.events = []
        # Klipper's flush timer commits queued moves while the host waits
        # (with under 1 s of motion ahead it always does): reading the print
        # clock happens at those waits.
        self.mcu = SimpleNamespace(estimated_print_time=self._clock_read)

    def _clock_read(self, t):
        self.flush()
        return t

    def get_last_move_time(self):
        if not self.lookahead.queue and self.print_time < self.clock.now:
            here = (self.position[0], self.position[1])
            self.queue_move(0.0, here, here)
        self.flush()
        return self.print_time

    def run_events(self):
        due = [e for e in self.events if e[0] <= self.clock.now]
        self.events = [e for e in self.events if e[0] > self.clock.now]
        for _, fn in sorted(due, key=lambda e: e[0]):
            fn()

    def pos_at(self, t):
        if not self.segments or t < self.segments[0][0]:
            return self.home if not self.segments else self.segments[0][2]
        for begin, end, a, b in self.segments:
            if t <= end:
                if t <= begin or end <= begin:
                    return a if t <= begin else b
                f = (t - begin) / (end - begin)
                return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
        return self.segments[-1][3]

    def wait_moves(self):
        super().wait_moves()
        self.run_events()


FlowToolhead.__module__ = FAKE_MODULE.__name__


def _words(script):
    return {w[0]: float(w[1:]) for w in script.split()[1:]
            if len(w) > 1 and w[0] in "XYFIJ"}


def load(path=MODULE, name="strata_ff_toolchange_timing"):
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

    def getint(self, name, default=None, **limits):
        return self.values.get(name, default)

    def get(self, name, default=None):
        return self.values.get(name, default)


def make(module, start=(120.0, 130.0), mounted=0, config=None, flow=False,
         ramp=False, **options):
    # Speed-up h (ramps) is off unless asked for: this stand-in times each
    # move as if it starts and ends stopped, so it cannot follow a ramp's
    # speeds. The ramp tests below check its numbers on their own.
    config = dict(config or {})
    if not ramp:
        config.setdefault("ramp_transitions", False)
    FAKE_MODULE.BUFFER_TIME_START = 0.25
    clock = Clock()
    th = (FlowToolhead if flow else FakeToolhead)(clock, start)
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
    tc.release_stuck = False
    tc.sent = []
    tc.gear_strokes, tc.unlock_starts = [], []
    # Sensor model: the grab plate is pressed this far before full seat
    # (6.3-7.3 mm measured); a carried head's dock switch frees this far out.
    tc.plate_reach, tc.switch_reach = 8.0, 0.5
    gcode_move = SimpleNamespace(get_status=lambda: {
        "absolute_coordinates": True, "speed": 6000.0})

    # The lock's manual stepper: the end of its last stroke on the print
    # clock (only the flow stand-in has one to read).
    gear = SimpleNamespace(next_cmd_time=0.0)
    tc.gear = gear if flow else None

    def lookup_object(name, default=None):
        return {"toolhead": th, "gcode_move": gcode_move,
                "AFC": tc.afc,
                "manual_stepper gear_stepper": tc.gear}.get(name, default)

    tc.printer = SimpleNamespace(command_error=CommandError,
                                 lookup_object=lookup_object,
                                 is_shutdown=lambda: False)
    # The option reader as on the printer (a HEAD module has none).
    if hasattr(tc, "_read_change_options"):
        tc._read_change_options(Config(**config))
    for key, value in options.items():
        setattr(tc, key, value)
    if hasattr(tc, "_handle_sync_print_time"):
        th.sync_handlers.append(tc._handle_sync_print_time)

    def run(script):
        tc.log.append(script)
        tc.sent.append((clock.now, script))
        cmd = script.split()[0]
        if cmd in ("G1", "G2", "G3"):
            w = _words(script)
            if "F" in w:
                th.feed = w["F"] / 60.0
            target = [w.get("X", th.position[0]), w.get("Y", th.position[1])]
            dist = math.hypot(target[0] - th.position[0],
                              target[1] - th.position[1])
            speed = getattr(th, "feed", 100.0)
            begin = (th.position[0], th.position[1])
            th.position[0], th.position[1] = target
            if dist:
                th.queue_move(dist / speed + speed / th.accel,
                              begin, tuple(target))
        elif cmd == "SET_VELOCITY_LIMIT" and "ACCEL=" in script:
            th.accel = float(script.split("ACCEL=")[1].split()[0])
        elif flow and cmd == "MOTOR_GRAB2" and "SYNC=0" in script:
            # On the gear's own clock: starts where the head's queued motion
            # ends, holds nothing.
            start = max(th.get_last_move_time(), gear.next_cmd_time)
            gear.next_cmd_time = start + MACRO_TIME[cmd]
            tc.gear_strokes.append((start, gear.next_cmd_time))
        elif flow and cmd in ("MOTOR_GRAB", "MOTOR_GRAB2"):
            # A lock stroke on the print clock: MANUAL_STEPPER SYNC=1 holds
            # the head for the stroke and returns to the host at once.
            here = (th.position[0], th.position[1])
            th.queue_move(MACRO_TIME[cmd], here, here)
            if cmd == "MOTOR_GRAB":
                th.lookahead.get_last().timing_callbacks.append(
                    lambda t: th.events.append((t, lambda: latch(t))))
        elif flow and cmd == "MOTOR_STOP":
            pass            # printer.motor.cfg: every line commented out
        elif cmd in MACRO_TIME:
            if cmd == "MOTOR_RELEASE" and tc.fail_release:
                raise CommandError("endstop not triggered")
            th.wait_moves()
            if flow:
                # manual_stepper syncs the head to the gear first: an unlock
                # never starts inside a stroke still running.
                clock.now = max(clock.now, gear.next_cmd_time)
                tc.unlock_starts.append(clock.now)
            clock.now += MACRO_TIME[cmd]
            at = at_dock()
            if cmd == "MOTOR_RELEASE" and tc.release_stuck:
                pass        # the cam opened but the head came along
            elif cmd == "MOTOR_RELEASE" and state["held"] is not None:
                state["docked"].add(state["held"])
                state["held"] = None
            elif cmd == "MOTOR_GRAB" and at in state["docked"]:
                state["docked"].discard(at)
                state["held"] = at

    # Sensors from a small model: which heads sit in docks, which is held.
    state = {"held": mounted if mounted >= 0 else None,
             "docked": {t for t in DOCKS if t != mounted}}

    def latch(t):
        # The cam closes at the stroke's end, where the head is then.
        at = at_dock(at_time=t)
        if at in state["docked"]:
            state["docked"].discard(at)
            state["held"] = at

    def at_dock(reach=None, at_time=None):
        if reach is None:
            reach = tc.plate_reach
        if flow and at_time is not None:
            x, y = th.pos_at(at_time)
        elif flow:
            th.run_events()
            x, y = th.pos_at(clock.now)
        else:
            x, y = th.position[0], th.position[1]
        for tool, (dx, dy) in DOCKS.items():
            if abs(y - dy) < 0.5 and dx - reach <= x <= dx + 0.5:
                return tool
        return None

    def in_location(tool, eventtime=None):
        if flow:
            th.run_events()
        return tool in state["docked"] or (
            state["held"] == tool and at_dock(tc.switch_reach) == tool)

    def grab_sensor(eventtime=None):
        if flow:
            th.run_events()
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
    return load(path, "strata_ff_toolchange_head")


ALL_OFF = {"fast_change": False}
EACH_OFF = {"restart": {"change_start_delay": 0.0},
            "exit": {"fast_exit_after_lock": False},
            "bed-in": {"bed_in_speed": 0.0}}
# The dock speed patch (21/12/2026): three more under fast_change.
DOCK_OFF = {"lock_without_stops": False, "seat_run_in": False,
            "precise_wait": False}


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
        [kv for off in EACH_OFF.values() for kv in off.items()]
        + list(DOCK_OFF.items())))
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
    on, on_th = make(load(), config=DOCK_OFF)
    change(on)
    off, off_th = make(load(), config=dict(EACH_OFF[which], **DOCK_OFF))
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


# --------------------------------------------------------------------------
# Dock speed patch (21/12/2026; Jason: "you are not changing dock code just
# speeding it up with updates"). Not yet run on a printer.


def test_dock_speed_options_default_on_and_each_switches_off():
    module = load()
    for values, expected in [
            ({}, (True, True, True, 0.08, "LOW_VREF")),
            ({"fast_change": False}, (False, False, False, 0.08, "LOW_VREF")),
            ({"seat_run_in": False}, (True, False, True, 0.08, "LOW_VREF")),
            ({"fast_change": False, "precise_wait": True},
             (False, False, True, 0.08, "LOW_VREF"))]:
        tc = module.FFToolchange.__new__(module.FFToolchange)
        tc.fast_feed = 36000
        tc._read_change_options(Config(**values))
        assert (tc.lock_without_stops, tc.seat_run_in, tc.precise_wait,
                tc.lock_hold_delay, tc.hold_current_timer) == expected


def test_the_pickup_seat_runs_in_after_the_depth_stop():
    tc, _ = make(load())
    change(tc)
    i = tc.log.index("MOTOR_GRAB")
    seat = tc.log[:i]
    j = max(k for k, c in enumerate(seat) if c.startswith("G1 X285.000000"))
    # From the stop at the contact boundary: up to 20 mm/s at travel accel,
    # then the release seat's braking from 4 mm out.
    assert seat[j + 1:] == [
        "SET_VELOCITY_LIMIT ACCEL=8640", "G1 X286.000000 F1200.000",
        "SET_VELOCITY_LIMIT ACCEL=50.000", "G1 X290.000000 F1200.000",
        "SET_VELOCITY_LIMIT ACCEL=8640 MINIMUM_CRUISE_RATIO=0.5"]


def test_the_release_seat_is_unchanged():
    on, _ = make(load())
    off, _ = make(load(), config={"seat_run_in": False})
    change(on)
    change(off)
    cut = lambda log: log[:log.index("MOTOR_RELEASE")]
    assert cut(on.log) == cut(off.log)


def test_seat_run_in_off_starts_from_the_stop_at_contact_accel():
    tc, _ = make(load(), config={"seat_run_in": False})
    change(tc)
    seat = tc.log[:tc.log.index("MOTOR_GRAB")]
    j = max(k for k, c in enumerate(seat) if c.startswith("G1 X285.000000"))
    assert seat[j + 1:j + 3] == ["SET_VELOCITY_LIMIT ACCEL=50.000",
                                 "G1 X290.000000 F1200.000"]


def _waits(tc):
    waits = tc._wait_moves

    def logged():
        tc.log.append("WAIT")
        waits()
    tc._wait_moves = logged


def _lock_part(log):
    return log[log.index("MOTOR_GRAB"):log.index("MOTOR_GRAB2") + 1]


def test_no_host_wait_inside_the_lock_by_default():
    tc, _ = make(load())
    _waits(tc)
    change(tc)
    lock = _lock_part(tc.log)
    assert "WAIT" not in lock
    assert lock[0] == "MOTOR_GRAB" and lock[-1] == "MOTOR_GRAB2"
    assert any(c.startswith("G1 X270.000000") for c in lock)   # the bed-in


def test_lock_without_stops_off_waits_after_stage_1_and_the_bed_in():
    tc, _ = make(load(), config={"lock_without_stops": False})
    _waits(tc)
    change(tc)
    lock = _lock_part(tc.log)
    assert lock[1] == "WAIT"                       # FF_MOTOR_GRAB's old M400
    bed = next(k for k, c in enumerate(lock) if c.startswith("G1 X270"))
    # (after _contact_profile puts the limits back)
    assert lock[bed + 1:bed + 3] == [
        "SET_VELOCITY_LIMIT ACCEL=8640 MINIMUM_CRUISE_RATIO=0.5", "WAIT"]
    assert lock[-1] == "MOTOR_GRAB2"


def test_the_hold_current_timer_is_set_to_end_after_stage_2():
    tc, th = make(load())
    timer = object()
    lookup = tc.printer.lookup_object
    tc.printer.lookup_object = lambda name, default=None: (
        timer if name == "delayed_gcode LOW_VREF" else lookup(name, default))
    change(tc)
    i = tc.log.index("MOTOR_GRAB2")
    assert tc.log[i + 1].startswith("UPDATE_DELAYED_GCODE ID=LOW_VREF DURATION=")
    # Stage 2 still 1.9 s ahead on the print clock: 1.9 + 0.08.
    th.print_time = th.clock.now + 1.9
    tc.log.clear()
    tc._realign_hold_current()
    assert tc.log == ["UPDATE_DELAYED_GCODE ID=LOW_VREF DURATION=1.980"]


def test_no_hold_current_timer_no_command():
    tc, _ = make(load())
    change(tc)
    assert not [c for c in tc.log if c.startswith("UPDATE_DELAYED_GCODE")]
    off, _ = make(load(), config={"lock_without_stops": False})
    off.printer.lookup_object = (lambda name, default=None, l=off.printer.lookup_object:
                                 object() if name.startswith("delayed_gcode")
                                 else l(name, default))
    change(off)
    assert not [c for c in off.log if c.startswith("UPDATE_DELAYED_GCODE")]


class _PreciseToolhead:
    """Klipper's toolhead as far as the precise wait reads it."""

    def __init__(self, clock, end):
        self.clock, self.print_time = clock, end
        self.mcu = SimpleNamespace(estimated_print_time=lambda t: t)
        self.flushed = 0
        self.waited_at = None

    def _flush_lookahead(self):
        self.flushed += 1

    def wait_moves(self):
        self.waited_at = self.clock.now


def test_the_precise_wait_wakes_just_after_the_motion_ends():
    module = load()
    tc = module.FFToolchange.__new__(module.FFToolchange)
    clock = Clock()
    wakes = []

    def pause(t):
        wakes.append(t)
        return clock.pause(t)
    tc.reactor = SimpleNamespace(monotonic=clock.monotonic, pause=pause)
    th = _PreciseToolhead(clock, clock.now + 0.437)
    tc.printer = SimpleNamespace(lookup_object=lambda n, d=None: th,
                                 is_shutdown=lambda: False)
    tc.precise_wait = True
    tc._wait_moves()
    assert th.flushed == 1
    # Klipper's own loop looks every 0.1 s: it would have seen it at +0.5.
    assert th.waited_at == pytest.approx(100.0 + 0.437 + 0.002)
    assert wakes == pytest.approx([100.1, 100.2, 100.3, 100.4, 100.439])


def test_precise_wait_off_or_without_the_internals_is_klippers_wait():
    module = load()
    tc = module.FFToolchange.__new__(module.FFToolchange)
    clock = Clock()
    tc.reactor = clock
    th = _PreciseToolhead(clock, clock.now + 0.437)
    tc.printer = SimpleNamespace(lookup_object=lambda n, d=None: th,
                                 is_shutdown=lambda: False)
    tc.precise_wait = False
    tc._wait_moves()
    assert th.flushed == 0 and th.waited_at == 100.0
    # Writing to a file (can_pause False) there is nothing to wait for.
    th.can_pause = False
    tc.precise_wait = True
    tc._wait_moves()
    assert th.flushed == 0
    plain = SimpleNamespace(wait_moves=lambda: setattr(plain, "w", True))
    tc.printer = SimpleNamespace(lookup_object=lambda n, d=None: plain,
                                 is_shutdown=lambda: False)
    tc.precise_wait = True
    tc._wait_moves()
    assert plain.w


# --------------------------------------------------------------------------
# Speed-up g, flow change (22/12/2026). Jason: "there only needs to be one
# stop, lock or unlock, the rest are approach or departure"; "each section of
# dock/pickup needs a smoother transition not a stop and handover sort of
# setup". Every check is still made, read on the move from the print clock.
# Not yet run on a printer.

FLOW_ON = {}                                  # shipped: flow_change on
FLOW_OFF = {"flow_change": False}
STAGE2_HELD = {"lock_in_motion": False}       # flow, stage 2 holds the head
# Stage 2 on the way out: no "locked" phase; the lock finishes after.
FLOW_LINE = re.compile(
    r"^Tool change T0->T2: dock\+pickup (\d+\.\d\d)s \(seat (\d+\.\d\d), "
    r"unlocked (\d+\.\d\d), at mount (\d+\.\d\d), "
    r"verified (\d+\.\d\d)\); from print (\d+\.\d\d)s; "
    r"lock done \+(\d+\.\d\d)s$")


def _keep_marks(tc):
    """The change clears _marks when it returns; keep the dict (the way-out
    marks still land in it once that move is planned)."""
    log = tc._log_change_timing

    def keep(current, tool):
        tc.kept = tc._marks
        log(current, tool)
    tc._log_change_timing = keep


def _gaps(th):
    """Print-clock gaps between planned moves: the head standing with
    nothing queued, then a restart."""
    segs = th.segments
    return [(a[1], b[0]) for a, b in zip(segs, segs[1:]) if b[0] > a[1] + 1e-9]


def _sent_at(tc, prefix, after=None):
    start = 0 if after is None else next(
        i for i, (_, c) in enumerate(tc.sent) if c.startswith(after))
    return next(t for t, c in tc.sent[start:] if c.startswith(prefix))


def _stroke_end(th, tc, macro):
    """Print time a lock stroke ends: the stationary segment it queued."""
    count = sum(1 for _, c in tc.sent if c == macro)
    strokes = [s for s in th.segments
               if s[2] == s[3] and s[1] - s[0] == pytest.approx(MACRO_TIME[macro])]
    assert len(strokes) == count
    return strokes[-1][1]


def test_flow_options_default_on_with_fast_change_and_switch_off():
    module = load()
    for values, expected in [({}, (True, 0.02, True)),
                             ({"fast_change": False}, (False, 0.02, False)),
                             ({"flow_change": False}, (False, 0.02, False)),
                             ({"flow_read_delay": 0.05}, (True, 0.05, True)),
                             ({"lock_in_motion": False}, (True, 0.02, False))]:
        tc = module.FFToolchange.__new__(module.FFToolchange)
        tc.fast_feed = 36000
        tc._read_change_options(Config(**values))
        assert (tc.flow_change, tc.flow_read_delay,
                tc.lock_in_motion) == expected
        assert tc.lock_stepper == "gear_stepper"


def test_flow_change_stops_only_for_the_unlock():
    tc, th = make(load(), flow=True, log_timing=True)
    _waits(tc)
    change(tc)
    th.wait_moves()
    # No host stop anywhere, apart from the unlock (MOTOR_RELEASE homes and
    # blocks, as it must): the one place the print clock has a gap.
    assert "WAIT" not in tc.log
    gaps = _gaps(th)
    assert len(gaps) == 1
    seat_end = next(s[1] for s in th.segments
                    if s[3] == (DOCKS[0][0], DOCKS[0][1]) and s[2] != s[3])
    assert gaps[0][0] == pytest.approx(seat_end)       # head seated in T0's dock
    assert gaps[0][1] - gaps[0][0] == pytest.approx(
        MACRO_TIME["MOTOR_RELEASE"] + 0.1, abs=0.07)   # the unlock + restart
    # The lock strokes are queued behind the seat, not after a stop.
    assert "MOTOR_GRAB" in tc.log and "MOTOR_GRAB2 SYNC=0" in tc.log


def test_flow_off_stops_at_every_check_as_today():
    tc, th = make(load(), flow=True, config=FLOW_OFF, log_timing=True)
    _waits(tc)
    change(tc)
    assert tc.log.count("WAIT") >= 4


def test_flow_off_sends_the_same_commands_as_the_stop_and_read_change():
    # Speed-up g switched off is the dock speed patch as it is on the
    # printer now (22/12, 20/20 passed).
    plain, _ = make(load())
    off, _ = make(load(), flow=True, config=FLOW_OFF)
    change(plain)
    change(off)
    assert off.log == plain.log


def test_flow_is_faster_than_stopping_in_the_same_model():
    on, on_th = make(load(), flow=True, log_timing=True)
    off, off_th = make(load(), flow=True, config=FLOW_OFF, log_timing=True)
    change(on)
    on_th.wait_moves()
    change(off)
    off_th.wait_moves()
    total = lambda tc: float(re.search(r"dock\+pickup (\d+\.\d\d)s", [
        l for l in tc.info if "dock+pickup" in l][0]).group(1))
    assert total(on) < total(off) - 0.2


def test_flow_logs_one_full_timing_line_once_the_way_out_is_planned():
    tc, th = make(load(), flow=True, log_timing=True)
    change(tc)
    th.wait_moves()
    lines = [l for l in tc.info if l.startswith("Tool change")]
    assert len(lines) == 1 and FLOW_LINE.match(lines[0]), lines


def test_flow_pickup_lock_is_queued_before_the_seat_ends():
    tc, th = make(load(), flow=True)
    change(tc)
    th.wait_moves()
    grab_sent = _sent_at(tc, "MOTOR_GRAB", after="MOTOR_RELEASE")
    stroke = [s for s in th.segments if s[2] == s[3]
              and s[1] - s[0] == pytest.approx(MACRO_TIME["MOTOR_GRAB"])][-1]
    # Sent while the head was still moving into the seat, and the stroke
    # starts the moment the seat ends (no gap before it).
    assert grab_sent < stroke[0]
    seat = th.segments[th.segments.index(stroke) - 1]
    assert seat[3][0] == pytest.approx(DOCKS[2][0])
    assert stroke[0] == pytest.approx(seat[1])


def test_flow_depth_check_read_on_the_move_never_locks_at_a_fake_depth():
    tc, th = make(load(), flow=True)
    tc.plate_reach = 3.0          # plate pressed only 3 mm out: not at 5 mm
    with pytest.raises(CommandError, match="checkpoint failed"):
        change(tc)
    after_release = tc.log[tc.log.index("MOTOR_RELEASE"):]
    assert "MOTOR_GRAB" not in after_release
    assert "G28 X Y NOPARK=1" in after_release


def test_flow_depth_check_passes_with_the_measured_plate_reach():
    for reach in (6.3, 7.3):
        tc, th = make(load(), flow=True)
        tc.plate_reach = reach
        change(tc)
        assert "G28 X Y NOPARK=1" not in tc.log


def test_stage_2_held_carried_check_is_read_during_lock_stage_2():
    tc, th = make(load(), flow=True, config=STAGE2_HELD, log_timing=True)
    _waits(tc)
    _keep_marks(tc)
    change(tc)
    th.wait_moves()
    assert "out_checked" in tc.kept
    stage2_end = _stroke_end(th, tc, "MOTOR_GRAB2")
    # The way out was sent while stage 2 was still tightening ...
    out_sent = _sent_at(tc, "G1 X250", after="MOTOR_GRAB2")
    assert out_sent < stage2_end
    # ... and runs on from the stroke's end without a gap.
    out = next(s for s in th.segments if s[0] >= stage2_end - 1e-9
               and s[3][0] == pytest.approx(250.0))
    assert out[0] == pytest.approx(stage2_end)
    assert tc.kept["out_checked"] < stage2_end
    assert "WAIT" not in tc.log


def test_stage_2_held_carried_check_not_read_in_time_falls_back_to_x_safe():
    # A dock switch that only frees 25 mm out (past the 20 mm bed-in): not
    # read as out during the lock, so the head stops at x_safe and it is
    # checked there, as today.
    tc, th = make(load(), flow=True, config=STAGE2_HELD, log_timing=True)
    tc.switch_reach = 25.0
    _waits(tc)
    _keep_marks(tc)
    change(tc)
    th.wait_moves()
    assert "out_checked" not in tc.kept
    after = tc.log[tc.log.index("MOTOR_GRAB2"):]
    i = next(k for k, c in enumerate(after) if c.startswith("G1 X250"))
    assert "WAIT" in after[i:]
    assert "verified" in tc.kept


def test_flow_release_runs_on_into_the_next_lane_inside_the_corridor():
    tc, th = make(load(), flow=True)
    _waits(tc)
    change(tc, tool=2)
    after = tc.log[tc.log.index("MOTOR_RELEASE") + 1:]
    moves = [c for c in after if c.split()[0] in ("G1", "G2", "G3")]
    # Out to x_safe, then the lane run to T2's dock Y, before any seat move
    # past x_safe -- and no host stop between the unlock and the next lock.
    assert moves[0].startswith("G1 X250")
    lane = moves[1:moves.index(next(m for m in moves[1:]
                                    if _words(m).get("X", 0) > 250.0))]
    assert lane and all(_words(m).get("X", 250.0) <= 250.0 for m in lane)
    assert _words(lane[-1]).get("Y") == pytest.approx(DOCKS[2][1])
    assert "WAIT" not in tc.log


def test_flow_release_left_check_fails_before_any_move_to_the_next_dock():
    tc, th = make(load(), flow=True)
    tc.release_stuck = True
    with pytest.raises(CommandError, match="state error after releasing T0"):
        change(tc)
    after = tc.log[tc.log.index("MOTOR_RELEASE") + 1:]
    xs = [_words(c).get("X") for c in after if c.split()[0] in ("G1", "G2", "G3")]
    assert all(x is None or x <= 250.0 for x in xs)
    assert "MOTOR_GRAB" not in after


def test_flow_release_seated_read_waits_for_the_seat_before_unlocking():
    tc, th = make(load(), flow=True, log_timing=True)
    _keep_marks(tc)
    change(tc)
    th.wait_moves()
    # The dock switch may read seated before the seat ends; the unlock (and
    # the 'seated' mark) still come only once the seat has ended.
    seat = next(s for s in th.segments
                if s[3] == (DOCKS[0][0], DOCKS[0][1]) and s[2] != s[3])
    assert tc.kept["seated"] >= seat[1] - 1e-9
    assert _sent_at(tc, "MOTOR_RELEASE") >= seat[0]


# Lock stage 2 on the way out (Jason, 22/12/2026: "pick up lock, pull off
# magnets 2nd lock as it moves to plate"; "the lock had to be activated
# enough to get the tool head off the magnets, so it should not need to be
# stationary for 2nd tightening").


def test_stage_2_tightens_while_the_head_travels_out():
    tc, th = make(load(), flow=True, log_timing=True)
    _keep_marks(tc)
    _waits(tc)
    change(tc)
    th.wait_moves()
    assert "MOTOR_GRAB2 SYNC=0" in tc.log and "WAIT" not in tc.log
    (start, end), = tc.gear_strokes
    # The stroke starts where the bed-in pull ends ...
    bed_in = next(s for s in th.segments if s[3][0] == pytest.approx(270.0)
                  and s[2] != s[3])
    assert start == pytest.approx(bed_in[1])
    # ... and the head does not stand still for it: it is moving out (and
    # past x_safe) before the tighten ends, with no gap after the bed-in.
    out = th.segments[th.segments.index(bed_in) + 1]
    assert out[0] == pytest.approx(bed_in[1])
    assert out[3][0] == pytest.approx(250.0) and out[1] < end
    assert not [s for s in th.segments if s[2] == s[3]
                and s[1] - s[0] == pytest.approx(MACRO_TIME["MOTOR_GRAB2"])]
    assert tc.kept["out_checked"] < end
    assert tc.kept["lock_done"] == pytest.approx(end)


def test_stage_2_on_the_way_out_is_faster_than_holding_the_head():
    on, on_th = make(load(), flow=True, log_timing=True)
    held, held_th = make(load(), flow=True, config=STAGE2_HELD,
                         log_timing=True)
    for tc, th in ((on, on_th), (held, held_th)):
        change(tc)
        th.wait_moves()
    total = lambda tc: float(re.search(r"dock\+pickup (\d+\.\d\d)s", [
        l for l in tc.info if "dock+pickup" in l][0]).group(1))
    assert total(on) < total(held) - 1.0


def test_stage_2_on_the_way_out_not_carried_stops_and_reports():
    tc, th = make(load(), flow=True)
    tc.switch_reach = 60.0          # dock switch never frees: left behind
    with pytest.raises(CommandError, match="pickup could not be verified"):
        change(tc)


def test_stage_1_still_at_the_seat_with_the_head_held():
    tc, th = make(load(), flow=True)
    change(tc)
    th.wait_moves()
    stroke = [s for s in th.segments if s[2] == s[3]
              and s[1] - s[0] == pytest.approx(MACRO_TIME["MOTOR_GRAB"])][-1]
    assert stroke[2] == (DOCKS[2][0], DOCKS[2][1])


def test_hold_current_drop_timed_to_the_stroke_and_cancelled_before_unlock():
    tc, th = make(load(), flow=True)
    lookup = tc.printer.lookup_object
    tc.printer.lookup_object = lambda name, default=None: (
        object() if name == "delayed_gcode LOW_VREF" else lookup(name, default))
    sent = []
    run = tc._run

    def logged(script):
        if script.startswith("UPDATE_DELAYED_GCODE"):
            sent.append((th.clock.now, script))
        run(script)
    tc._run = logged
    change(tc)                     # T0 -> T2
    (start, end), = tc.gear_strokes
    at, script = sent[-1]
    duration = float(script.split("DURATION=")[1])
    assert duration == pytest.approx(end - at + 0.08, abs=1e-3)
    tc._derive_current_tool = lambda: (2, "sensors")
    change(tc, tool=1)             # T2 -> T1: the pending drop is cancelled
    i = tc.log.index("MOTOR_RELEASE", tc.log.index("MOTOR_GRAB2 SYNC=0"))
    assert tc.log[i - 1] == "UPDATE_DELAYED_GCODE ID=LOW_VREF DURATION=0"


def test_no_gear_stepper_stage_2_holds_the_head():
    tc, th = make(load(), flow=True)
    tc.gear = None
    change(tc)
    assert "MOTOR_GRAB2" in tc.log and "MOTOR_GRAB2 SYNC=0" not in tc.log


def test_lock_in_motion_off_sends_stage_2_as_before():
    tc, th = make(load(), flow=True, config=STAGE2_HELD)
    change(tc)
    assert "MOTOR_GRAB2" in tc.log and "MOTOR_GRAB2 SYNC=0" not in tc.log
    assert not [c for c in tc.log if c.endswith("DURATION=0")]


# Speed-up h: ramps between speeds, no step and no stop (Jason, 22/12/2026:
# "half those distances and ramp the speed up from half to make it look
# seemless"; "for all transitions"; "after stage 2 to full speed transition,
# ramp it, same for others").

CFG = ROOT / "pkgs/klipper-config/payload/config/ff-toolchange.cfg"


class FakeGear:
    """manual_stepper's insides that a stroke is queued through."""

    def __init__(self):
        self.next_cmd_time = 0.0
        self.trapq = object()
        self.appended, self.generated, self.finalized = [], [], []
        self.pos = 0.07
        self.rail = SimpleNamespace(
            get_commanded_position=lambda: self.pos,
            generate_steps=self.generated.append)

    def trapq_append(self, trapq, *args):
        assert trapq is self.trapq
        self.appended.append(args)

    def trapq_finalize_moves(self, trapq, a, b):
        self.finalized.append((a, b))


def _ramped(late=False, **kw):
    tc, th = make(load(), flow=True, ramp=True, log_timing=True, **kw)
    tc.plate_reach = 12.0      # the stand-in's crude timing reads late
    tc.gear = FakeGear()
    th.activity = []
    th.note_mcu_movequeue_activity = th.activity.append
    run = tc._run

    def run_sync(script):
        run(script)
        if script == "MOTOR_GRAB":
            # MANUAL_STEPPER SYNC=1: the head is held to the stroke's end,
            # the gear's next_cmd_time.
            tc.gear.next_cmd_time = th.get_last_move_time()
            if late:
                th.clock.now = tc.gear.next_cmd_time
    tc._run = run_sync
    _keep_marks(tc)
    return tc, th


def test_ramp_options_default_on_with_flow_and_switch_off():
    module = load()
    for values, expected in [({}, True), ({"fast_change": False}, False),
                             ({"flow_change": False}, False),
                             ({"ramp_transitions": False}, False)]:
        tc = module.FFToolchange.__new__(module.FFToolchange)
        tc.fast_feed = 36000
        tc._read_change_options(Config(**values))
        assert tc.ramp_transitions is expected
        assert tc.ramp_steps == 3
        assert (tc.lock2_move, tc.lock2_speed, tc.lock2_accel,
                tc.lock2_current) == (0.03, 0.02, 1.0, "VREF_SET")


def test_lock2_defaults_are_ff_motor_grab2s_stroke():
    text = CFG.read_text(encoding="utf-8")
    macro = text.split("[gcode_macro FF_MOTOR_GRAB2]")[1].split("[gcode_macro")[0]
    line = next(l for l in macro.splitlines() if "MANUAL_STEPPER" in l)
    words = dict(w.split("=", 1) for w in line.split() if "=" in w)
    assert (float(words["MOVE"]), float(words["SPEED"]),
            float(words["ACCEL"])) == (0.03, 0.02, 1.0)
    assert "VREF_SET\n" in macro


def test_stage_1_runs_at_0_30_current_speed_0_35_accel_3():
    # Jason, 22/12/2026: "we use .25, they use .35 so .3 is middle, we user
    # .25, them .45, so .35 is middle".
    text = CFG.read_text(encoding="utf-8")
    macro = text.split("[gcode_macro FF_MOTOR_GRAB]")[1].split("[gcode_macro")[0]
    body = [l.strip() for l in macro.splitlines()
            if l.strip() and not l.strip().startswith("#")][1:]
    assert body == [
        "SET_PIN PIN=A4988_REF VALUE=0.30",
        "MANUAL_STEPPER STEPPER=gear_stepper ENABLE=1 SET_POSITION=0"
        " MOVE=0.07 SPEED=0.35 ACCEL=3"]


def _without_pull_off(log):
    """The log up to the lock: everything the ramp must leave alone."""
    return log[:log.index("MOTOR_GRAB", log.index("MOTOR_RELEASE"))]


def test_the_seats_and_release_are_unchanged_by_the_ramp():
    # Jason, 22/12/2026: "I did not mean up the speed for all"; the ramp is
    # the pickup pull-off only.
    on, _ = _ramped()
    change(on)
    off, _ = _ramped(config={"ramp_transitions": False})
    change(off)
    assert _without_pull_off(on.log) == _without_pull_off(off.log)
    # The pickup seat still crawls in at contact_speed (F1200) from the
    # depth point, as in the 3.05 s build.
    assert "G1 X290.000000 F1200.000" in _without_pull_off(on.log)


def _climb(dock_x=297.034, x_safe=250.0):
    tc, _ = make(load(), flow=True, ramp=True)
    tc.x_safe = x_safe
    return tc, tc._pull_ramp(dock_x - 10.0, 80.0)


def test_the_pull_off_climbs_80_to_600_in_doubling_accel_steps():
    # Jason, 22/12/2026: "so on pick up, it travel after stage 2 at XXmm/s,
    # have that ramp from XX to XX to better match the transistion speed".
    tc, steps = _climb()
    assert tc.ramp_steps == 3
    assert [a for _, _, a in steps] == [1080.0, 2160.0, 4320.0]
    ratio = 7.5 ** 0.25                    # 80 -> 600 in four equal ratios
    caps = [c for _, c, _ in steps]
    assert caps == pytest.approx([80 * ratio, 80 * ratio ** 2,
                                  80 * ratio ** 3])
    assert caps[-1] * ratio == pytest.approx(600.0)   # the way out's top
    # Each move is exactly its own speed-up: no cruise, no slowing.
    x, v = 287.034, 80.0
    for end_x, cap, accel in steps:
        assert x - end_x == pytest.approx((cap ** 2 - v ** 2) / (2 * accel))
        x, v = end_x, cap
    assert steps[-1][0] == pytest.approx(265.17, abs=0.01)
    assert steps[-1][0] > 250.0 + 1.0                 # clear of x_safe


def test_no_room_for_the_climb_goes_up_at_travel_accel():
    _, steps = _climb(x_safe=266.0)
    assert steps is None
    tc, _ = make(load(), flow=True, ramp=True)
    tc.x_safe = 260.0                  # the climb would end at X258.1
    tc._bed_in(290.0, ramp=True)
    i = tc.log.index("G1 X280.000000 F4800.000")
    assert tc.log[i + 1:i + 3] == ["SET_VELOCITY_LIMIT ACCEL=8640.000",
                                   "G1 X270.000000 F36000.000"]


def test_the_pull_off_ramps_into_the_way_out_with_stage_2_queued_not_sent():
    tc, th = _ramped()
    change(tc)
    th.wait_moves()
    log = tc.log
    assert "MOTOR_GRAB2" not in " ".join(log)
    i = log.index("MOTOR_GRAB", log.index("MOTOR_RELEASE"))
    assert log[i + 1] == "VREF_SET"                # stage 2's current
    assert log[i + 2:i + 5] == [
        "SET_VELOCITY_LIMIT MINIMUM_CRUISE_RATIO=0",
        "SET_VELOCITY_LIMIT ACCEL=8000.000", "G1 X280.000000 F4800.000"]
    steps = tc._pull_ramp(280.0, 80.0)
    climb = []
    for end_x, cap, accel in steps:
        climb += ["SET_VELOCITY_LIMIT ACCEL=%.3f" % accel,
                  "G1 X%.6f F%.3f" % (end_x, cap * 60)]
    assert log[i + 5:i + 11] == climb
    assert log[i + 11:i + 13] == [
        "SET_VELOCITY_LIMIT ACCEL=8640 MINIMUM_CRUISE_RATIO=0.5",
        "ACTIVATE_EXTRUDER EXTRUDER=extruder2"]
    # The head never stands still between stage 1 and the way out.
    stage1 = [s for s in th.segments if s[2] == s[3]
              and s[1] - s[0] == pytest.approx(MACRO_TIME["MOTOR_GRAB"])][-1]
    after = th.segments[th.segments.index(stage1) + 1:]
    assert after[0][0] == pytest.approx(stage1[1])
    ends = [280.0] + [x for x, _, _ in steps] + [250.0]
    assert [s[3][0] for s in after[:5]] == pytest.approx(ends)
    for a, b in zip(after, after[1:5]):
        assert b[0] == pytest.approx(a[1])
    # Stage 2 queued on the gear's clock from stage 1's end + the pull time,
    # never before the head is 20 mm out.
    (start, accel_t, cruise_t, decel_t, cp, *_rest), = tc.gear.appended
    assert start == pytest.approx(stage1[1] + tc._pull_time())
    # That it is never before the head is 20 mm out is checked with the
    # real speeds in test_pull_time_is_never_before_the_head_is_out (this
    # stand-in times each move as if it stops, so it runs slow here).
    end = start + accel_t + cruise_t + decel_t
    assert tc.kept["lock_done"] == pytest.approx(end)
    assert tc.gear.next_cmd_time == pytest.approx(end)
    assert tc.kept["out_checked"] >= start


def test_pull_time_is_never_before_the_head_is_out():
    tc, _ = make(load(), flow=True, ramp=True)
    for bed, speed, accel in [(20.0, 80.0, 8000.0), (20.0, 20.0, 50.0),
                              (10.0, 120.0, 3000.0), (30.0, 80.0, 0.0)]:
        tc.lock_bed_distance, tc.bed_in_speed, tc.bed_in_accel = (
            bed, speed, accel)
        a1 = accel or 8640.0
        # The real ramp: the first half from rest at a1 up to speed, the
        # second half speeding up at accel_move.
        half = bed / 2
        run_up = speed * speed / (2 * a1)
        t1 = (math.sqrt(2 * half / a1) if half <= run_up
              else speed / a1 + (half - run_up) / speed)
        v1 = min(speed, math.sqrt(2 * a1 * half))
        # The second half through the climb's steps, then the way out.
        steps = tc._pull_ramp(290.0 - half, speed) or []
        legs = [(c, a) for _, c, a in steps] + [(600.0, 8640.0)]
        t2, left, v = 0.0, half, v1
        for cap, a in legs:
            d = (cap * cap - v * v) / (2 * a)
            if d >= left:
                t2 += (math.sqrt(v * v + 2 * a * left) - v) / a
                left = 0.0
                break
            t2 += (cap - v) / a
            left -= d
            v = cap
        t2 += left / 600.0
        assert t1 + t2 <= tc._pull_time() + 1e-9


def test_the_queued_stroke_is_manual_steppers_trapezoid():
    tc, th = make(load(), flow=True, ramp=True)
    gear = FakeGear()
    gear.next_cmd_time = 5.0
    th.activity = []
    th.note_mcu_movequeue_activity = th.activity.append
    end = tc._queue_lock_stroke(gear, 6.0)
    (args,) = gear.appended
    assert args == pytest.approx((6.0, 0.02, 1.48, 0.02, 0.07, 0.0, 0.0,
                                  1.0, 0.0, 0.0, 0.0, 0.02, 1.0))
    assert end == pytest.approx(7.52)
    assert gear.next_cmd_time == end and gear.generated == [end]
    assert gear.finalized == [(end + 99999.9, end + 99999.9)]
    assert th.activity == [end]
    # Never inside a stroke still queued.
    assert tc._queue_lock_stroke(gear, 7.0) == pytest.approx(7.52 + 1.52)


def test_host_behind_stage_1_hands_stage_2_over_as_before():
    tc, th = _ramped(late=True)
    change(tc)
    assert "MOTOR_GRAB2 SYNC=0" in tc.log and not tc.gear.appended


def test_an_in_dock_retract_hands_stage_2_over_as_before():
    tc, th = _ramped(dock_retract=0.5)
    change(tc)
    assert "MOTOR_GRAB2 SYNC=0" in tc.log and not tc.gear.appended


def test_ramps_off_seat_and_pull_as_before():
    tc, th = _ramped(config={"ramp_transitions": False})
    change(tc)
    assert "MOTOR_GRAB2 SYNC=0" in tc.log and not tc.gear.appended
    assert "G1 X280.000000 F4800.000" not in tc.log


def test_ramped_change_logs_one_full_timing_line():
    tc, th = _ramped()
    change(tc)
    th.wait_moves()
    lines = [l for l in tc.info if l.startswith("Tool change")]
    assert len(lines) == 1 and FLOW_LINE.match(lines[0])


def _cfg_section(name):
    text = CFG.read_text(encoding="utf-8")
    body = text.split("\n[%s]\n" % name, 1)[1].split("\n[", 1)[0]
    return {l.split(":", 1)[0].strip(): l.split(":", 1)[1].strip()
            for l in body.splitlines()
            if l.strip() and not l.lstrip().startswith("#") and ":" in l}


def test_seat_stop_at_contact_accel_200_keeps_the_depth_point():
    # Jason, 22/12/2026: "fine tune for 2.5s".
    settings = _cfg_section("ff_toolchange")
    assert float(settings["contact_accel"]) == 200.0
    tc, _ = make(load(), flow=True)
    tc.contact_accel = 200.0
    # The depth check still reads at the ease point, 5 mm out.
    assert tc._seating_ease_distance() == 5.0


def test_release_at_accel_3_same_speed_at_the_switch():
    # Jason, 22/12/2026: "all of what we have done for power recovery and
    # tool change speed".
    text = CFG.read_text(encoding="utf-8")
    macro = text.split("[gcode_macro FF_MOTOR_RELEASE]")[1].split("[gcode_macro")[0]
    line = next(l for l in macro.splitlines()
                if l.strip().startswith("MANUAL_STEPPER"))
    words = dict(w.split("=", 1) for w in line.split() if "=" in w)
    assert (words["MOVE"], words["SPEED"], words["ACCEL"],
            words["STOP_ON_ENDSTOP"], words["SYNC"]) == (
        "-0.1", "0.5", "3", "1", "1")
