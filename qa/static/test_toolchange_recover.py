"""FF_TOOL_RECOVER: the hand recovery for a head that will not pick up.

THE BUG THIS EXISTS FOR. 23/12/2026: after a crash (the nozzle dragged a
Benchy off the bed) T0 failed every pickup with E0051, "grab sensor not
pressed". The firmware's own retry re-homes X and Y, which cannot help: the
lock gear had lost its open position. With T0 seated by a slow creep, the
first unlock ran its full travel without reaching the open switch; after a
re-seat the second unlock triggered it, and T0 then picked up and docked
cleanly twice. The same hand recovery, with the drive-shaft nudge when the
head gets pushed, brought T3 back on 13/12/2026.

These run the real cmd_FF_TOOL_RECOVER and _recover_seat against stand-in
sensors: they pin the order of commands and the refusals, not motion on a
printer.
"""
import contextlib
import importlib.util
import re
from types import SimpleNamespace

import pytest

from lib.paths import ROOT

pytestmark = pytest.mark.static

MODULE = (ROOT / "pkgs" / "klipper" / "payload" / "klipper" / "klippy" /
          "extras" / "ff_toolchange.py")
DOCK_X = 297.0345
DOCK_Y = 55.6858
RELEASE = "FF_MOTOR_RELEASE"


class CommandError(Exception):
    pass


class Bench:
    """Stand-in sensors. The carriage X comes from the G1 moves sent.

    push_at: X at which the head is pushed out of its dock (dock sensor
    released), for that many passes; unlock_fails: how many unlocks miss the
    open switch before one triggers it."""

    def __init__(self, push_at=None, push_passes=0, unlock_fails=0,
                 grab=True):
        self.x = 0.
        self.push_at = push_at
        self.push_passes = push_passes
        self.unlock_fails = unlock_fails
        self.grab = grab
        self.pushed_passes = 0
        self.log = []

    def run(self, script):
        self.log.append(script)
        m = re.match(r"G1 X([-\d.]+)", script)
        if m:
            self.x = float(m.group(1))
        if script.startswith("FORCE_MOVE"):
            self.pushed_passes += 1
        if script == RELEASE:
            if self.unlock_fails > 0:
                self.unlock_fails -= 1
                raise CommandError("No trigger on manual_stepper gear_stepper"
                                   " after full movement")

    def in_location(self, tool, eventtime=None):
        if (self.push_at is not None and self.pushed_passes < self.push_passes
                and self.x >= self.push_at):
            return False
        return True

    def grab_sensor(self, eventtime=None):
        return self.grab and self.x >= DOCK_X - 6.3


@pytest.fixture
def make(monkeypatch):
    def build(bench, state="cancelled", mounted=-1, homed="xyz"):
        spec = importlib.util.spec_from_file_location("strata_ff_toolchange",
                                                      MODULE)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        tc = module.FFToolchange.__new__(module.FFToolchange)
        tc.changing = False
        tc.x_safe = 250.
        tc.accel_move = 8640
        tc.release_macro = RELEASE
        tc.reactor = SimpleNamespace(monotonic=lambda: 0.)
        info = []
        tc.gcode = SimpleNamespace(respond_info=info.append)
        stats = SimpleNamespace(get_status=lambda e: {"state": state})
        toolhead = SimpleNamespace(get_status=lambda e: {"homed_axes": homed})

        def lookup_object(name, default=None):
            return {"print_stats": stats, "toolhead": toolhead}.get(name,
                                                                    default)

        tc.printer = SimpleNamespace(command_error=CommandError,
                                     lookup_object=lookup_object)
        monkeypatch.setattr(tc, "_run", bench.run)
        monkeypatch.setattr(tc, "_wait_moves", lambda: None)
        monkeypatch.setattr(tc, "_derive_current_tool",
                            lambda eventtime=None: (mounted, "sensors"))
        monkeypatch.setattr(tc, "_in_location", bench.in_location)
        monkeypatch.setattr(tc, "_grab_sensor", bench.grab_sensor)
        monkeypatch.setattr(tc, "_dock", lambda tool: (DOCK_X, DOCK_Y))
        monkeypatch.setattr(tc, "_set_tool_frame", lambda tool: None)
        monkeypatch.setattr(tc, "_move_to_dock_y",
                            lambda y: bench.log.append("lane Y%.4f" % y))
        monkeypatch.setattr(tc, "_snapshot_motion_state",
                            contextlib.nullcontext)
        gcmd = SimpleNamespace(
            get_int=lambda name, default=None: 0 if name == "T" else default,
            get=lambda name, default=None: default,
            respond_info=info.append, error=CommandError)
        return module, tc, gcmd, info
    return build


def test_a_healthy_recovery_seats_unlocks_once_then_proves_a_pickup(make):
    bench = Bench()
    _, tc, gcmd, _ = make(bench)
    tc.cmd_FF_TOOL_RECOVER(gcmd)
    log = bench.log
    assert log.count(RELEASE) == 1
    assert not any(c.startswith("FORCE_MOVE") for c in log)
    unlock = log.index(RELEASE)
    # The unlock runs with the carriage at full seat, reached by the creep.
    seat = [c for c in log[:unlock] if c.startswith("G1 X")][-1]
    assert seat == "G1 X%.4f F360" % DOCK_X
    assert log[unlock + 1] == "G1 X250.000 F3000"
    assert log[-2:] == ["SELECT_TOOL T=0", "TOOLCHANGE_PARK"]
    assert log.index("lane Y%.4f" % DOCK_Y) < unlock
    assert not any(c.startswith("G28") for c in log)
    assert tc.changing is False


def test_the_creep_is_quarter_millimetre_steps_from_nine_out(make):
    bench = Bench()
    _, tc, gcmd, _ = make(bench)
    tc.cmd_FF_TOOL_RECOVER(gcmd)
    creep = [float(re.match(r"G1 X([\d.]+)", c).group(1))
             for c in bench.log if c.endswith("F360")]
    assert creep[0] == pytest.approx(DOCK_X - 9.0 + 0.25)
    steps = [b - a for a, b in zip(creep, creep[1:])]
    assert max(steps) <= 0.25 + 1e-9
    assert creep[-1] == pytest.approx(DOCK_X)


def test_a_pushed_head_backs_off_and_turns_the_shaft_then_seats(make):
    bench = Bench(push_at=294.0, push_passes=2)
    _, tc, gcmd, info = make(bench)
    tc.cmd_FF_TOOL_RECOVER(gcmd)
    nudges = [c for c in bench.log if c.startswith("FORCE_MOVE")]
    assert nudges == ["FORCE_MOVE STEPPER=extruder DISTANCE=0.050"
                      " VELOCITY=2"] * 2
    first = bench.log.index(nudges[0])
    assert bench.log[first - 1] == "G1 X%.4f F3000" % (DOCK_X - 9.0)
    assert any("seated on T0 (pass 3)" in m for m in info)
    assert bench.log.count(RELEASE) == 1


def test_an_unlock_that_misses_the_switch_re_seats_and_unlocks_again(make):
    bench = Bench(unlock_fails=1)
    _, tc, gcmd, _ = make(bench)
    tc.cmd_FF_TOOL_RECOVER(gcmd)
    log = bench.log
    unlocks = [i for i, c in enumerate(log) if c == RELEASE]
    assert len(unlocks) == 2
    between = log[unlocks[0] + 1:unlocks[1]]
    assert between[0] == "G1 X%.4f F3000" % (DOCK_X - 9.0)
    assert [c for c in between if c.startswith("G1 X")][-1] == \
        "G1 X%.4f F360" % DOCK_X
    assert log[-2:] == ["SELECT_TOOL T=0", "TOOLCHANGE_PARK"]


def test_three_missed_unlocks_stop_with_e0135_and_no_pickup(make):
    bench = Bench(unlock_fails=3)
    _, tc, gcmd, _ = make(bench)
    with pytest.raises(CommandError, match="E0135"):
        tc.cmd_FF_TOOL_RECOVER(gcmd)
    assert bench.log.count(RELEASE) == 3
    assert "SELECT_TOOL T=0" not in bench.log
    assert tc.changing is False


def test_a_head_that_never_seats_stops_without_unlocking(make):
    bench = Bench(push_at=292.0, push_passes=999)
    module, tc, gcmd, _ = make(bench)
    with pytest.raises(CommandError, match="could not seat on T0"):
        tc.cmd_FF_TOOL_RECOVER(gcmd)
    assert RELEASE not in bench.log
    assert sum(c.startswith("FORCE_MOVE") for c in bench.log) == \
        module.RECOVER_PASSES
    assert bench.log[-1] == "G1 X%.4f F3000" % (DOCK_X - 9.0)


def test_seated_with_no_grab_signal_stops_without_unlocking(make):
    bench = Bench(grab=False)
    _, tc, gcmd, _ = make(bench)
    with pytest.raises(CommandError, match="grab sensor is not pressed"):
        tc.cmd_FF_TOOL_RECOVER(gcmd)
    assert RELEASE not in bench.log


@pytest.mark.parametrize("state", ["printing", "paused"])
def test_it_refuses_during_a_print(make, state):
    bench = Bench()
    _, tc, gcmd, _ = make(bench, state=state)
    with pytest.raises(CommandError, match="not during a print"):
        tc.cmd_FF_TOOL_RECOVER(gcmd)
    assert bench.log == []


def test_it_refuses_with_a_head_on_the_carriage(make):
    bench = Bench()
    _, tc, gcmd, _ = make(bench, mounted=2)
    with pytest.raises(CommandError, match="T2 is on the carriage"):
        tc.cmd_FF_TOOL_RECOVER(gcmd)
    assert bench.log == []


def test_it_refuses_a_head_that_is_not_in_its_dock(make):
    bench = Bench(push_at=-1.0, push_passes=1)
    _, tc, gcmd, _ = make(bench)
    with pytest.raises(CommandError, match="not in its dock"):
        tc.cmd_FF_TOOL_RECOVER(gcmd)
    assert bench.log == []


def test_the_screen_button_is_a_plain_macro_that_runs_the_recovery():
    """HelixScreen's Macros panel lists every gcode_macro whose name does not
    start with "_" and asks for each params.NAME it finds: RECOVER_TOOL is
    the button, TOOL the number it asks for."""
    cfg = (ROOT / "pkgs" / "klipper-config" / "payload" / "config" /
           "ff-toolchange.cfg").read_text().replace("\r\n", "\n")
    m = re.search(r"^\[gcode_macro RECOVER_TOOL\]\n(.*?)(?=^\[|\Z)", cfg,
                  re.M | re.S)
    assert m, "no [gcode_macro RECOVER_TOOL] in ff-toolchange.cfg"
    body = m.group(1)
    assert re.search(r"^description: .+", body, re.M)
    assert "FF_TOOL_RECOVER T={params.TOOL|default(0)|int}" in body


@pytest.mark.parametrize("homed", ["", "xy"])
def test_it_homes_itself_first_when_not_homed(make, homed):
    """Jason 23/12/2026: "yes self home". After a Klipper restart nothing is
    homed, and the proving pickup needs X, Y and Z: the button homes the way
    the firmware's own homes do (NOPARK, the bed stays at homing height)."""
    bench = Bench()
    _, tc, gcmd, _ = make(bench, homed=homed)
    tc.cmd_FF_TOOL_RECOVER(gcmd)
    assert bench.log[0] == "G28 NOPARK=1"
    assert bench.log.count("G28 NOPARK=1") == 1
    assert bench.log[-2:] == ["SELECT_TOOL T=0", "TOOLCHANGE_PARK"]


def test_a_refusal_comes_before_any_homing(make):
    bench = Bench()
    _, tc, gcmd, _ = make(bench, mounted=1, homed="")
    with pytest.raises(CommandError, match="T1 is on the carriage"):
        tc.cmd_FF_TOOL_RECOVER(gcmd)
    assert bench.log == []
