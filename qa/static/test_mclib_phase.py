"""The mainboard must never be sent a negative ripple-compensation phase.

What happened on 18/12/2026: STEPPER_RESONANCE_REFINE_CALIBRATE on stepper_x
found td1 phase2 = -0.175 rad (its three-point fallback fit returns the raw,
unwrapped phase). mclib.py sent it as an unsigned number, so the mainboard
stored 4294967.121 rad. FlashForge's mainboard sine routine (0x08002b50)
brings an angle into range by subtracting 2*pi in a loop: 2.74 million
instructions for that value instead of about 30 (emulated on the stock image),
inside the 20 kHz X/Y control update. The mainboard stopped answering mid
move ("Timeout with MCU 'mcu'") and the X motor ground until the power was
cut.

The same angle is always sendable inside 0..2*pi, so both doors are checked:
  - mclib.py wraps every phase it sends (config and MCLIB_SET_RESONANCE_DAMP)
  - the refine fit returns a wrapped phase, so the saved config is clean too
"""
import importlib.util
import math
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.klipper_pin import pinned_file  # noqa: E402

TWO_PI_MRAD = int(2 * math.pi * 1000)      # 6283: largest legal value + 1


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _paths():
    over = __import__("os").environ.get("STRATA_KLIPPY_SRC")
    if over:
        root = Path(over)
        return root / "extras" / "mclib.py", root / "extras" / "stepper_resonance_tester.py"
    m = pinned_file("extras/mclib.py")
    t = pinned_file("extras/stepper_resonance_tester.py")
    if m is None or t is None:
        pytest.skip("pinned Klipper tarball not fetched")
    return m, t


class _Cfg:
    def __init__(self, printer, name, values):
        self.printer, self.name, self.values = printer, name, values
        self.error = Exception

    def get_printer(self):
        return self.printer

    def get_name(self):
        return self.name

    def has_section(self, s):
        return True

    def getsection(self, s):
        return self

    def getchoice(self, k, choices):
        return choices[16]

    def getfloat(self, k, default=None, **kw):
        return self.values.get(k, default)

    def getboolean(self, k, default=None):
        return default


class _Cmd:
    def __init__(self):
        self.sent = []

    def send(self, args):
        self.sent.append(args)


class _Mcu:
    def __init__(self):
        self.config, self.cmd = [], _Cmd()

    def create_oid(self):
        return 7

    def add_config_cmd(self, s):
        self.config.append(s)

    def lookup_command(self, fmt):
        return self.cmd


class _GCmd:
    def __init__(self, params):
        self.p = params

    def get_int(self, k, default=None, **kw):
        return int(self.p.get(k, default))

    def get_float(self, k, default=None, **kw):
        return float(self.p.get(k, default))

    def error(self, msg):
        return Exception(msg)


def _mclib(values):
    mpath, _ = _paths()
    sys.modules.setdefault("stepper", types.ModuleType("stepper"))
    mod = _load(mpath, "strata_mclib_under_test")
    printer = types.SimpleNamespace(
        register_event_handler=lambda *a: None,
        lookup_object=lambda n: types.SimpleNamespace(register_mux_command=lambda *a, **k: None))
    base = dict(motor_rs=1.7, motor_ls=0.0026, motor_km=0.1729, bus_voltage=24.,
                run_current=1.8, hold_current=1.5, stall_threshold=24000.)
    base.update(values)
    m = mod.MCLIB(_Cfg(printer, "mclib stepper_x", base))
    m.mcu = _Mcu()
    m._build_config()
    return m


def _phases_in(cfg_line):
    kv = dict(p.split("=") for p in cfg_line.split()[1:])
    return int(kv["phase1"]), int(kv["phase2"])


def test_refine_phase_from_18_12_is_sent_wrapped():
    m = _mclib({})
    m.cmd_MCLIB_SET_RESONANCE_DAMP(_GCmd(dict(TDX=1, AMP=0.006, PHASE1=4.713, PHASE2=-0.175)))
    oid, tdx, amp, p1, p2 = m.mcu.cmd.sent[-1]
    assert (p1, p2) == (4713, int((-0.175 % (2 * math.pi)) * 1000))   # 6108
    assert 0 <= p2 < TWO_PI_MRAD


@pytest.mark.parametrize("phase", [-0.175, -6.5, -100.0, 6.2832, 7.0, 1e6])
def test_every_gcode_phase_reaches_the_board_inside_one_turn(phase):
    m = _mclib({})
    m.cmd_MCLIB_SET_RESONANCE_DAMP(_GCmd(dict(TDX=2, AMP=0.01, PHASE1=phase, PHASE2=phase)))
    _, _, _, p1, p2 = m.mcu.cmd.sent[-1]
    for p in (p1, p2):
        assert 0 <= p < TWO_PI_MRAD
        assert abs(math.sin(p / 1000.0) - math.sin(phase)) < 2e-3      # same angle


def test_a_negative_phase_in_printer_cfg_is_sent_wrapped():
    m = _mclib(dict(td1_amp=0.0066, td1_phase1=4.713, td1_phase2=-0.175))
    td1 = [l for l in m.mcu.config if l.startswith("mclib_set_resonance_damp") and "tdx=1" in l][0]
    p1, p2 = _phases_in(td1)
    assert (p1, p2) == (4713, 6108)


def test_normal_phases_are_sent_exactly_as_before():
    """FlashForge's saved values (all inside 0..2pi) must not change by a bit."""
    vals = dict(td1_amp=0.009, td1_phase1=5.122, td1_phase2=5.052,
                td2_amp=0.0194, td2_phase1=5.882, td2_phase2=0.355,
                td4_amp=0.0119, td4_phase1=1.517, td4_phase2=4.749)
    m = _mclib(vals)
    got = [_phases_in(l) for l in m.mcu.config if l.startswith("mclib_set_resonance_damp")]
    assert got == [(int(5.122 * 1000), int(5.052 * 1000)),
                   (int(5.882 * 1000), int(0.355 * 1000)),
                   (int(1.517 * 1000), int(4.749 * 1000))]


def test_refine_fallback_fit_returns_a_wrapped_phase():
    """The exact Round 3 numbers from printer.log, 18/12 01:00 UTC."""
    np = pytest.importorskip("numpy")
    _, tpath = _paths()
    tester = _load(tpath, "strata_srt_under_test")
    phases = np.radians([-10.0, 0.0, 10.0])
    residuals = np.array([247.8176, 298.9407, 331.5345])
    phase_opt = tester.StepperResonanceTester._r2_sinusoidal_fit(phases, residuals)[0]
    assert 0.0 <= phase_opt < 2 * math.pi
    assert abs(phase_opt - (2 * math.pi - math.radians(10.0))) < 1e-6
