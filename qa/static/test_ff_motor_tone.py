"""MOTOR_TONE_TEST: the moves it plans, and the yes/no it gives.

The 198 Hz tone itself can only come from the real motors. What can be shown
here is that the moves are the ones meant (speeds, places, a long enough
constant-speed stretch), that only that stretch is analysed, and that the
analysis says YES to a capture with the tone in it and NO to one without.
"""

import importlib.util
import math

import pytest

from lib.paths import ROOT

pytestmark = pytest.mark.static

MODULE = (ROOT / "pkgs" / "klipper" / "payload" / "klipper" /
          "klippy" / "extras" / "ff_motor_tone.py")

RD, FULL = 40.4, 200          # printer.base.cfg [stepper_x]
ACCEL, VMAX = 5000., 600.
RATE = 1600.                  # [lis2dw]'s data rate
SPAN = (30., 230.)
CENTRE = (130., 130.)
STEP_LINE = 2.5 * 200 * 16 / 40.4   # 198.02 Hz, the round-speed step pattern


def _module():
    spec = importlib.util.spec_from_file_location("ff_motor_tone_test", MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _plan(m, speeds=None, passes=2, axes=("X", "Y")):
    return m.plan(list(axes), list(speeds or m.DEFAULT_SPEEDS), passes, SPAN,
                  SPAN, CENTRE, ACCEL, VMAX, RD, FULL)


# --------------------------------------------------------------------------
# The moves


def test_default_runs_cover_both_axes_round_and_other_speeds():
    m = _module()
    runs = _plan(m)
    assert len(runs) == 2 * len(m.DEFAULT_SPEEDS) * 2
    speeds = sorted(set(r["speed"] for r in runs))
    assert [s for s in speeds if m.is_round(s)] == [50., 100., 150.]
    assert [s for s in speeds if not m.is_round(s)] == [51.3, 98.7, 148.7]
    for r in runs:
        if r["axis"] == "X":
            assert r["start"][1] == r["end"][1] == CENTRE[1]
            assert sorted((r["start"][0], r["end"][0])) == list(SPAN)
        else:
            assert r["start"][0] == r["end"][0] == CENTRE[0]
            assert sorted((r["start"][1], r["end"][1])) == list(SPAN)


def test_passes_go_there_and_back():
    m = _module()
    runs = _plan(m, speeds=[50.], passes=3, axes=("X",))
    assert [r["start"][0] for r in runs] == [30., 230., 30.]
    assert [r["end"][0] for r in runs] == [230., 30., 230.]


def test_every_default_run_has_a_second_of_constant_speed():
    m = _module()
    for speed in m.DEFAULT_SPEEDS:
        assert m.steady_time(SPAN[1] - SPAN[0], speed, ACCEL) >= m.MIN_STEADY


def test_the_window_is_the_constant_speed_part_minus_the_margins():
    m = _module()
    speed, distance = 100., 200.
    # A rest-to-rest trapezoid takes distance/speed + speed/accel.
    t0 = 10.
    t1 = t0 + distance / speed + speed / ACCEL
    w0, w1 = m.steady_window(t0, t1, speed, ACCEL)
    assert w0 == pytest.approx(t0 + speed / ACCEL + m.MARGIN)
    assert w1 == pytest.approx(t1 - speed / ACCEL - m.MARGIN)
    assert w1 - w0 == pytest.approx(m.steady_time(distance, speed, ACCEL))


@pytest.mark.parametrize("speed,harmonic", [
    (20., 8), (26.7, 6), (40., 4), (80., 2), (160., 1),
])
def test_speeds_that_put_a_motor_harmonic_on_198_are_refused(speed, harmonic):
    m = _module()
    why = m.check_speed(speed, RD, FULL, VMAX)
    assert why is not None and "x%d harmonic" % harmonic in why
    with pytest.raises(ValueError):
        _plan(m, speeds=[speed])


def test_too_fast_for_a_second_of_constant_speed_is_refused():
    m = _module()
    assert m.check_speed(175., RD, FULL, VMAX) is None
    with pytest.raises(ValueError, match="constant speed"):
        _plan(m, speeds=[175.])


def test_over_max_velocity_is_refused():
    m = _module()
    assert "max_velocity" in m.check_speed(650., RD, FULL, VMAX)


def test_round_means_a_whole_multiple_of_2_5():
    m = _module()
    assert m.is_round(50.) and m.is_round(147.5)
    assert not m.is_round(51.3) and not m.is_round(98.7)


# --------------------------------------------------------------------------
# The analysis, on made-up captures

def _capture(np, rng, speed, tone_hz=None, tone=30., noise=50.):
    """One run's constant-speed samples: noise, the motor's own harmonics,
    and optionally a tone."""
    seconds = 2 * 1.0 + 0.5    # two passes' worth, roughly
    t = np.arange(int(seconds * RATE)) / RATE
    data = rng.normal(0., noise, (len(t), 3))
    fe = speed / RD * FULL / 4.
    for k, amp in ((1, 200.), (2, 80.), (4, 40.)):
        data[:, 0] += amp * np.sin(2 * np.pi * k * fe * t)
    if tone_hz is not None:
        data[:, 1] += tone * np.sin(2 * np.pi * tone_hz * t + 0.3)
    return data


def _results(m, np, tone_for):
    rng = np.random.default_rng(7)
    results = []
    for speed in m.DEFAULT_SPEEDS:
        chunks = [_capture(np, rng, speed, tone_for(speed))]
        results.append(m.analyse(chunks, RATE, speed, RD, FULL))
    return results


def test_tone_on_round_speeds_only_is_a_yes():
    np = pytest.importorskip("numpy")
    m = _module()
    results = _results(m, np, lambda s: STEP_LINE if m.is_round(s) else None)
    for speed, r in zip(m.DEFAULT_SPEEDS, results):
        assert r["error"] is None
        if m.is_round(speed):
            assert m.at_line(r), (speed, r)
            assert r["peak_hz"] == pytest.approx(198.0, abs=0.5)
        else:
            assert not m.at_line(r), (speed, r)
    assert m.verdict(results)[0] == "YES"


def test_tone_that_moves_off_198_on_other_speeds_is_still_a_yes():
    np = pytest.importorskip("numpy")
    m = _module()
    results = _results(m, np,
                       lambda s: STEP_LINE if m.is_round(s) else 194.5)
    assert m.verdict(results)[0] == "YES"


def test_no_tone_is_a_no():
    np = pytest.importorskip("numpy")
    m = _module()
    results = _results(m, np, lambda s: None)
    assert not any(m.at_line(r) for r in results)
    assert m.verdict(results)[0] == "NO"


def test_a_tone_too_faint_to_stand_out_is_a_no():
    np = pytest.importorskip("numpy")
    m = _module()
    rng = np.random.default_rng(11)
    results = [m.analyse([_capture(np, rng, s, STEP_LINE, tone=3.)], RATE, s,
                         RD, FULL) for s in m.DEFAULT_SPEEDS]
    assert m.verdict(results)[0] == "NO"


def test_198_at_every_speed_is_not_blamed_on_the_firmware():
    np = pytest.importorskip("numpy")
    m = _module()
    results = _results(m, np, lambda s: STEP_LINE)
    word, reason = m.verdict(results)
    assert word == "UNCLEAR" and "does not follow the step timing" in reason


def test_too_few_samples_is_no_data():
    np = pytest.importorskip("numpy")
    m = _module()
    short = np.zeros((100, 3))
    results = [m.analyse([short], RATE, s, RD, FULL)
               for s in m.DEFAULT_SPEEDS]
    assert all(r["error"] for r in results)
    assert m.verdict(results)[0] == "NO DATA"


# --------------------------------------------------------------------------
# The whole command, against a pretend printer whose accelerometer records
# what the moves would shake out of it.

class _Toolhead:
    def __init__(self):
        self.print_time = 0.
        self.pos = [0., 0., 0., 0.]
        self.accel = 20000.
        self.ratio = 0.5
        self.moves = []          # (t0, t1, speed, accel)

    def get_status(self, eventtime):
        return {"max_velocity": VMAX, "max_accel": self.accel,
                "minimum_cruise_ratio": self.ratio,
                "axis_minimum": (-5., -5., -10., 0.),
                "axis_maximum": (310., 260., 270., 0.)}

    def get_position(self):
        return list(self.pos)

    def dwell(self, seconds):
        self.print_time += seconds

    def get_last_move_time(self):
        return self.print_time

    def move(self, target, speed):
        d = math.dist(self.pos[:3], target)
        if d > 0.:
            if d >= speed * speed / self.accel:
                duration = d / speed + speed / self.accel
            else:
                duration = 2. * math.sqrt(d / self.accel)
            self.moves.append((self.print_time, self.print_time + duration,
                               speed, self.accel))
            self.print_time += duration
        self.pos[:3] = target


class _Gcode:
    def __init__(self, toolhead):
        self.toolhead = toolhead
        self.scripts = []

    def run_script_from_command(self, script):
        self.scripts.append(script)
        words = script.split()
        if words[0] == "G1":
            target = list(self.toolhead.pos[:3])
            feed = None
            for w in words[1:]:
                if w[0] in "XYZ":
                    target["XYZ".index(w[0])] = float(w[1:])
                elif w[0] == "F":
                    feed = float(w[1:]) / 60.
            self.toolhead.move(target, feed)
        elif words[0] == "SET_VELOCITY_LIMIT":
            for w in words[1:]:
                k, v = w.split("=")
                if k == "ACCEL":
                    self.toolhead.accel = float(v)
                elif k == "MINIMUM_CRUISE_RATIO":
                    self.toolhead.ratio = float(v)


class _Chip:
    """Samples at 1600 Hz from start to finish. `shake(t, move)` is the
    acceleration at time t during `move` (None when standing still)."""
    def __init__(self, toolhead, shake):
        self.toolhead = toolhead
        self.shake = shake

    def start_internal_client(self):
        chip = self

        class Client:
            def __init__(self):
                self.t0 = chip.toolhead.print_time

            def finish_measurements(self):
                self.t1 = chip.toolhead.print_time

            def get_samples(self):
                import numpy as np
                rng = np.random.default_rng(int(self.t0 * 1000))
                out = []
                t = self.t0
                while t <= self.t1:
                    move = next((mv for mv in chip.toolhead.moves
                                 if mv[0] <= t <= mv[1]), None)
                    a = chip.shake(t, move)
                    out.append((t, a + rng.normal(0., 50.),
                                rng.normal(0., 50.), rng.normal(0., 50.)))
                    t += 1. / RATE
                return out

            def write_to_file(self, name):
                pass

        return Client()


class _Printer:
    def __init__(self, objects):
        self.objects = objects

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def get_reactor(self):
        class Reactor:
            def monotonic(self):
                return 0.
        return Reactor()


def _tester(shake):
    m = _module()
    toolhead = _Toolhead()
    gcode = _Gcode(toolhead)
    printer = _Printer({"toolhead": toolhead, "gcode": gcode,
                        "lis2dw": _Chip(toolhead, shake)})
    t = m.FFMotorTone.__new__(m.FFMotorTone)
    t.printer, t.gcode, t.accel_chip = printer, gcode, "lis2dw"
    t.x_span, t.y_span, t.centre = SPAN, SPAN, CENTRE
    t.z, t.accel = 50., ACCEL
    t.rotation_distance, t.full_steps = RD, FULL
    return m, t, toolhead, gcode


class _Cmd:
    def __init__(self, **params):
        self.params = {k.upper(): str(v) for k, v in params.items()}
        self.info = []

    class error(Exception):
        pass

    def get(self, name, default=None):
        return self.params.get(name, default)

    def get_int(self, name, default=None, minval=None, maxval=None):
        return int(self.params.get(name, default))

    def get_float(self, name, default=None, minval=None, maxval=None):
        return float(self.params.get(name, default))

    def respond_info(self, msg):
        self.info.append(msg)


def _cruising(t, move):
    t0, t1, speed, accel = move
    ramp = speed / accel
    return t0 + ramp <= t <= t1 - ramp


def test_command_moves_restores_and_says_yes_to_the_tone():
    pytest.importorskip("numpy")

    def shake(t, move):
        # The flaw as modelled: a 198 Hz line while cruising at a round speed.
        if move is not None and _cruising(t, move) and \
                abs(move[2] / 2.5 - round(move[2] / 2.5)) < 1e-6:
            return 30. * math.sin(2 * math.pi * STEP_LINE * t)
        return 0.

    m, tester, toolhead, gcode = _tester(shake)
    cmd = _Cmd(speeds="50,51.3,100,98.7")
    tester.cmd_MOTOR_TONE_TEST(cmd)
    s = gcode.scripts
    assert s[0] == "_FF_SHAPER_PREP"
    assert s[1] == "SAVE_GCODE_STATE NAME=_ff_motor_tone"
    assert "G1 Z50.000 F600" in s
    assert "SET_VELOCITY_LIMIT ACCEL=5000.000 MINIMUM_CRUISE_RATIO=0" in s
    # Put back exactly as found, even the cruise ratio.
    assert s[-2] == "SET_VELOCITY_LIMIT ACCEL=20000.000 MINIMUM_CRUISE_RATIO=0.500"
    assert s[-1] == "RESTORE_GCODE_STATE NAME=_ff_motor_tone"
    feeds = sorted(set(w for line in s if line.startswith("G1 X")
                       for w in line.split() if w.startswith("F")))
    assert feeds == ["F3000.000", "F3078.000", "F5922.000", "F6000.000",
                     "F9000"]
    assert cmd.info[-1].startswith("MOTOR TONE VERDICT: YES"), cmd.info


def test_only_the_constant_speed_part_is_listened_to():
    """A loud 198 Hz burst while speeding up and slowing down -- where the
    ramps really do shake the carriage -- must not count."""
    pytest.importorskip("numpy")

    def shake(t, move):
        if move is not None and not _cruising(t, move):
            return 3000. * math.sin(2 * math.pi * STEP_LINE * t)
        return 0.

    m, tester, toolhead, gcode = _tester(shake)
    cmd = _Cmd(speeds="50,51.3,100,98.7")
    tester.cmd_MOTOR_TONE_TEST(cmd)
    assert cmd.info[-1].startswith("MOTOR TONE VERDICT: NO"), cmd.info


def test_a_refused_speed_stops_it_before_anything_moves():
    m, tester, toolhead, gcode = _tester(lambda t, move: 0.)
    with pytest.raises(_Cmd.error, match="harmonic"):
        tester.cmd_MOTOR_TONE_TEST(_Cmd(speeds="50,80"))
    assert gcode.scripts == []


def test_no_accelerometer_stops_it_before_anything_moves():
    m, tester, toolhead, gcode = _tester(lambda t, move: 0.)
    del tester.printer.objects["lis2dw"]
    with pytest.raises(_Cmd.error, match="accelerometer"):
        tester.cmd_MOTOR_TONE_TEST(_Cmd())
    assert gcode.scripts == []
