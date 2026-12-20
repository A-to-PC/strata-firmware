"""VFA refine must start from the saved tables and never save a worse one.

What happened on 18/12/2026 (patched stock mainboard, Jason's printer):
STEPPER_RESONANCE_REFINE_CALIBRATE ran right after a good SEARCH_CALIBRATE
and came back worse than no correction at all on td2, on both motors
(stepper_y: -29% one way, -53% the other). Three things in FlashForge's
refine did it:
  1. printer.vibration.cfg sets tdN_amp_initial, and any amp_initial makes
     refine start from those fixed guesses instead of the saved table;
  2. it then only looked in a narrow window round the guess (Y td2:
     180-260 / 100-180 deg, while the search had found 324 / 360 deg), so
     every point it tried was worse than none, and it kept the least bad;
  3. nothing compared the result with what was loaded, and the saved
     amplitude was the larger of the two directions' - a value the other
     direction was never measured with.

These tests run the real refine code against a modelled motor: each
direction's ripple is a fixed vector the compensation (amp, phase) adds to,
so the residual is exactly |bare + K * amp * e^(i*phase)| and the best
setting is known.
"""
import cmath
import importlib.util
import math
import os
import sys
import types
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.klipper_pin import pinned_file  # noqa: E402

K = 100000.0           # residual per unit of amplitude, the size seen on the printer
TWO_PI = 2 * math.pi


def _tester_module():
    over = os.environ.get("STRATA_KLIPPY_SRC")
    if over:
        path = Path(over) / "extras" / "stepper_resonance_tester.py"
    else:
        path = pinned_file("extras/stepper_resonance_tester.py")
        if path is None:
            pytest.skip("pinned Klipper tarball not fetched")
    spec = importlib.util.spec_from_file_location("strata_srt_refine", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _GCmd:
    def __init__(self, params):
        self.p = dict(params)
        self.info = []

    def get(self, k, default=None):
        return self.p.get(k, default)

    def get_int(self, k, default=None, **kw):
        v = self.p.get(k, default)
        return None if v is None else int(v)

    def get_float(self, k, default=None, **kw):
        v = self.p.get(k, default)
        return None if v is None else float(v)

    def respond_info(self, msg):
        self.info.append(msg)

    def error(self, msg):
        return Exception(msg)


class _ConfigFile:
    def __init__(self):
        self.pending = {}

    def set(self, section, key, value):
        self.pending.setdefault(section, {})[key] = value


class _GCode:
    def __init__(self):
        self.scripts = []

    def run_script_from_command(self, s):
        self.scripts.append(s)


class _Motor:
    """Each direction's ripple: best (amp, phase) known, residual exact."""

    def __init__(self, best):
        # best[(tdx, direction)] = (amp, phase); bare = -K*amp*e^(i*phase)
        self.bare = {key: -K * a * cmath.exp(1j * ph) for key, (a, ph) in best.items()}
        self.calls = []

    def residual(self, tdx, direction, amp, phase):
        return abs(self.bare[(tdx, direction)] + K * amp * cmath.exp(1j * phase))

    def measure(self, gcmd, vel, tdx, direction, amp, phase):
        self.calls.append((tdx, direction, round(amp, 6), round(phase % TWO_PI, 6)))
        return self.residual(tdx, direction, amp, phase)


def _make(mod, stepper, loaded, best, dir_inverted=False):
    """A tester with `loaded` = {tdx: (amp, phase1, phase2)} in its tables,
    FlashForge's printer.vibration.cfg starting guesses, and a modelled motor."""
    t = object.__new__(mod.StepperResonanceTester)
    cfgfile, gcode = _ConfigFile(), _GCode()
    t.printer = types.SimpleNamespace(
        lookup_object=lambda name, default=None: cfgfile if name == "configfile" else default)
    t.gcode = gcode
    t.move_accel = 5000.0
    t.distance = 100.0
    t.min_distortion_threshold = 100.0
    t.kin = "corexy"
    t.center_xy = {"stepper_x": [40.0, 220.0], "stepper_y": [220.0, 220.0]}
    t.td_amp_initial = [0.010, 0.020, 0.010]          # printer.vibration.cfg
    t.td_phase_initial = [0.00, 3.14, 3.14]
    t.load_angle_max = 40.0
    t.td_config = {}
    for s in ("stepper_x", "stepper_y"):
        t.td_config[s] = {"accel_axis": 0, "freq": 200.0, "td_amp": [0.0] * 3,
                          "td_phase": [[0.0, 0.0] for _ in range(3)],
                          "dir_inverted": dir_inverted, "rotation_dis": 40.0,
                          "accel_chip": "lis2dw"}
    for tdx, (a, p1, p2) in loaded.items():
        i = tdx // 2
        t.td_config[stepper]["td_amp"][i] = a
        t.td_config[stepper]["td_phase"][i] = [p1, p2]
    motor = _Motor(best)
    t._apply_comp_and_measure = motor.measure
    t.save_to_csv = lambda *a, **k: None
    return t, motor, cfgfile, gcode


def _phase_for(direction, p1, p2, dir_inverted):
    return (p1, p2)[int(not (direction ^ dir_inverted))]


def _set_for(gcode, stepper, tdx):
    """The last MCLIB_SET_RESONANCE_DAMP sent for this td (amp, phase1, phase2)."""
    for s in reversed(gcode.scripts):
        if s.startswith("MCLIB_SET_RESONANCE_DAMP STEPPER=%s TDX=%d " % (stepper, tdx)):
            kv = dict(p.split("=") for p in s.split()[1:])
            return float(kv["AMP"]), float(kv["PHASE1"]), float(kv["PHASE2"])
    return None


# Jason's stepper_y after the 18/12 search (saved and loaded), and a motor
# whose true best sits right on those values for td2: exactly the case where
# FlashForge's refine searched round 180 deg and saved -29% / -53%.
Y_LOADED = {1: (0.0123, 0.432, 0.191), 2: (0.0187, 5.655, 6.280), 4: (0.0137, 0.642, 5.342)}


def _best_from(loaded, dir_inverted=False, nudge=None):
    best = {}
    for tdx, (a, p1, p2) in loaded.items():
        for d in (1, 0):
            ph = _phase_for(d, p1, p2, dir_inverted)
            amp = a
            if nudge:
                da, dph = nudge.get((tdx, d), (0.0, 0.0))
                amp, ph = a + da, ph + dph
            best[(tdx, d)] = (amp, ph % TWO_PI)
    return best


@pytest.mark.parametrize("dir_inverted", [False, True])
def test_refine_searches_round_the_saved_table_not_the_config_guess(dir_inverted):
    mod = _tester_module()
    best = _best_from(Y_LOADED, dir_inverted, nudge={(2, 1): (0.0, math.radians(6)),
                                                     (2, 0): (0.0, math.radians(-6))})
    t, motor, _, _ = _make(mod, "stepper_y", Y_LOADED, best, dir_inverted)
    t.cmd_STEPPER_RESONANCE_REFINE_CALIBRATE(_GCmd(dict(STEPPER="stepper_y", TDX="2")))
    a, p1, p2 = Y_LOADED[2]
    for d in (1, 0):
        saved = _phase_for(d, p1, p2, dir_inverted)
        # Round 1 = the first five compensated moves in this direction
        # (later check moves always include the loaded table, so only the
        # sweep itself shows where refine looked).
        tried = [ph for (tdx, dd, amp, ph) in motor.calls if tdx == 2 and dd == d and amp > 0][:5]
        assert len(tried) == 5, "refine's phase sweep on td2 dir %d is missing" % d
        nearest = min(abs(((ph - saved + math.pi) % TWO_PI) - math.pi) for ph in tried)
        assert nearest < math.radians(1), (
            "td2 dir %d: refine never tried the saved phase %.1f deg (tried %s)"
            % (d, math.degrees(saved), [round(math.degrees(x), 1) for x in tried]))


@pytest.mark.parametrize("dir_inverted", [False, True])
def test_refine_never_leaves_a_table_worse_than_the_loaded_one(dir_inverted):
    """Loaded values already the best there is: whatever refine finds, the
    table it leaves on the board and in SAVE_CONFIG measures no worse."""
    mod = _tester_module()
    best = _best_from(Y_LOADED, dir_inverted)
    t, motor, cfgfile, gcode = _make(mod, "stepper_y", Y_LOADED, best, dir_inverted)
    t.cmd_STEPPER_RESONANCE_REFINE_CALIBRATE(_GCmd(dict(STEPPER="stepper_y")))
    pending = cfgfile.pending.get("mclib stepper_y", {})
    for tdx, (a0, p10, p20) in Y_LOADED.items():
        sent = _set_for(gcode, "stepper_y", tdx)
        assert sent is not None, "td%d: refine left whatever it tested last on the board" % tdx
        a, p1, p2 = sent
        if "td%d_amp" % tdx in pending:
            assert float(pending["td%d_amp" % tdx]) == pytest.approx(a, abs=1e-3)
            assert float(pending["td%d_phase1" % tdx]) == pytest.approx(p1, abs=1e-3)
            assert float(pending["td%d_phase2" % tdx]) == pytest.approx(p2, abs=1e-3)
        for d in (1, 0):
            now = motor.residual(tdx, d, a, _phase_for(d, p1, p2, dir_inverted))
            before = motor.residual(tdx, d, a0, _phase_for(d, p10, p20, dir_inverted))
            assert now <= before + 1e-6, (
                "td%d dir %d: refine left %.1f, loaded table gave %.1f" % (tdx, d, now, before))


def test_refine_keeps_the_loaded_table_when_it_cannot_beat_it():
    """Each direction alone finds a better amplitude, but the board has one
    amplitude for both: 0.020 suits one way, 0.005 the other, and the loaded
    0.0125 is better than either across both directions. Nothing refine
    found beats the loaded table, so the loaded table stays - on the board
    and out of SAVE_CONFIG."""
    mod = _tester_module()
    loaded = {2: (0.0125, 5.655, 6.280)}
    best = {(2, 1): (0.0200, 6.280), (2, 0): (0.0050, 5.655)}
    t, motor, cfgfile, gcode = _make(mod, "stepper_y", loaded, best)
    t.cmd_STEPPER_RESONANCE_REFINE_CALIBRATE(_GCmd(dict(STEPPER="stepper_y", TDX="2")))
    sent = _set_for(gcode, "stepper_y", 2)
    assert sent is not None
    a, p1, p2 = sent
    for d in (1, 0):
        now = motor.residual(2, d, a, _phase_for(d, p1, p2, False))
        before = motor.residual(2, d, 0.0125, _phase_for(d, 5.655, 6.280, False))
        assert now <= before + 1e-6, "dir %d: left %.1f, loaded gave %.1f" % (d, now, before)
    assert "td2_amp" not in cfgfile.pending.get("mclib stepper_y", {})


@pytest.mark.parametrize("dir_inverted", [False, True])
def test_the_saved_amplitude_was_measured_in_both_directions(dir_inverted):
    """The board has ONE amplitude per td for both directions. Whatever
    refine saves must have been measured, with each direction's own phase,
    in both directions - not just in the direction that found it."""
    mod = _tester_module()
    loaded = {4: (0.0130, 0.700, 5.300)}
    best = {(4, 1): (0.0142, 0.641 if not dir_inverted else 5.328),
            (4, 0): (0.0090, 5.328 if not dir_inverted else 0.641)}
    t, motor, cfgfile, gcode = _make(mod, "stepper_y", loaded, best, dir_inverted)
    t.cmd_STEPPER_RESONANCE_REFINE_CALIBRATE(_GCmd(dict(STEPPER="stepper_y", TDX="4")))
    a, p1, p2 = _set_for(gcode, "stepper_y", 4)
    for d in (1, 0):
        now = motor.residual(4, d, a, _phase_for(d, p1, p2, dir_inverted))
        before = motor.residual(4, d, 0.0130, _phase_for(d, 0.700, 5.300, dir_inverted))
        assert now <= before + 1e-6, "td4 dir %d: left %.1f, loaded gave %.1f" % (d, now, before)
        ph = _phase_for(d, p1, p2, dir_inverted) % TWO_PI
        assert any(tdx == 4 and dd == d and abs(amp - a) < 6e-4
                   and abs(((pp - ph + math.pi) % TWO_PI) - math.pi) < 2e-3
                   for (tdx, dd, amp, pp) in motor.calls), (
            "td4: saved amp %.4f / phase %.3f was never measured in direction %d" % (a, ph, d))


def test_refine_still_improves_a_table_that_is_off():
    """The guard must not block a real improvement: loaded a little off the
    true best, refine moves it closer in both directions."""
    mod = _tester_module()
    loaded = {1: (0.0123, 0.432, 0.191)}
    best = _best_from(loaded, nudge={(1, 1): (0.0015, math.radians(8)),
                                     (1, 0): (0.0015, math.radians(-8))})
    t, motor, cfgfile, gcode = _make(mod, "stepper_y", loaded, best)
    t.cmd_STEPPER_RESONANCE_REFINE_CALIBRATE(_GCmd(dict(STEPPER="stepper_y", TDX="1")))
    a, p1, p2 = _set_for(gcode, "stepper_y", 1)
    pending = cfgfile.pending.get("mclib stepper_y", {})
    assert "td1_amp" in pending
    for d in (1, 0):
        now = motor.residual(1, d, a, _phase_for(d, p1, p2, False))
        before = motor.residual(1, d, 0.0123, _phase_for(d, 0.432, 0.191, False))
        assert now < before * 0.6, "td1 dir %d: %.1f is not a clear improvement on %.1f" % (d, now, before)


def test_a_search_in_the_same_session_is_what_refine_starts_from():
    """Search applies its table to the board without a restart; a refine
    straight after must start from that, not from the file read at boot."""
    mod = _tester_module()
    t, motor, cfgfile, gcode = _make(mod, "stepper_y", {2: (0.0100, 1.0, 1.0)},
                                     _best_from({2: (0.0187, 5.655, 6.280)}))
    found = {1: (0.0187, 6.280), 0: (0.0187, 5.655)}      # dir_inverted False: dir1 -> phase2
    t.search_calibrate_one_direction = (
        lambda gcmd, tdx, direction, n_phase=12, n_amp=5: (found[direction][0], found[direction][1], []))
    t.cmd_STEPPER_RESONANCE_SEARCH_CALIBRATE(_GCmd(dict(STEPPER="stepper_y", TDX="2")))
    motor.calls.clear()
    t.cmd_STEPPER_RESONANCE_REFINE_CALIBRATE(_GCmd(dict(STEPPER="stepper_y", TDX="2")))
    tried_fwd = [ph for (tdx, d, amp, ph) in motor.calls if d == 1 and amp > 0][:5]   # Round 1
    assert min(abs(((ph - 6.280 + math.pi) % TWO_PI) - math.pi) for ph in tried_fwd) < math.radians(1)
