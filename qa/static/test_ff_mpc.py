"""ff_mpc: our own model heater control (Jason, 22/12/2026: "our own").

The model and the calibration arithmetic are plain functions, tested against
a simulated heater (a block with heat capacity and air loss, a thermistor
that lags it, the part fan and filament flow). The klippy layer is tested on
a small fake printer: the control is only swapped in once calibrated, and it
goes back to the heater's PID when switched off.
"""

import importlib.util
import math
import re

import pytest

from lib.paths import ROOT

pytestmark = pytest.mark.static

MODULE = (ROOT / "pkgs" / "klipper" / "payload" / "klipper" /
          "klippy" / "extras" / "ff_mpc.py")
CFG = ROOT / "pkgs" / "klipper-config" / "payload" / "config" / "ff-mpc.cfg"


def _module():
    spec = importlib.util.spec_from_file_location("ff_mpc_test", MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


m = _module()


# --------------------------------------------------------------------------
# A simulated hotend: what the real one does, with numbers the model is not
# told.


class Plant:
    def __init__(self, watts=50., C=20., r=.6, k=.06, fan_k=.05, ambient=30.,
                 delay=.3):
        self.watts, self.C, self.r, self.k = watts, C, r, k
        self.fan_k, self.ambient = fan_k, ambient
        self.block = self.sensor = ambient
        self.duty_queue = [0.] * max(1, int(round(delay / .05)))
        self.fan = 0.
        self.flow = 0.          # mm3/s

    def step(self, duty, dt=.05):
        self.duty_queue.append(duty)
        applied = self.duty_queue.pop(0)
        loss = (self.k + self.fan_k * self.fan) * (self.block - self.ambient)
        fil = m.filament_watts(self.flow, 1.24, 1.8, self.block, self.ambient)
        self.block += (applied * self.watts - loss - fil) * dt / self.C
        self.sensor += (self.block - self.sensor) * (1. - math.exp(-self.r * dt))


def run(model, plant, target, seconds, t0=0., events=None):
    """Drive the plant with the model, a reading every 0.3 s. Returns the
    (time, sensor) readings."""
    out, duty, t = [], 0., t0
    events = dict(events or {})
    n = int(seconds / .05)
    for i in range(n):
        t = t0 + i * .05
        for at in list(events):
            if t >= at:
                events.pop(at)(plant)
        plant.step(duty)
        if i % 6 == 0:
            fan = plant.fan
            duty = model.update(t, plant.sensor, target, plant.ambient,
                                fan, plant.flow)
            out.append((t, plant.sensor))
    return out


def _model(plant, **kw):
    """A model told the plant's true numbers (as after a good calibration)."""
    by_fan = [plant.k, plant.k + plant.fan_k * .5, plant.k + plant.fan_k]
    return m.Model(plant.watts, 1., plant.C, plant.r, plant.k, by_fan,
                   density=1.24, heat_capacity=1.8, **kw)


# --------------------------------------------------------------------------
# Control


def test_heats_to_target_with_little_overshoot_and_settles():
    plant = Plant()
    log = run(_model(plant), plant, 210., 240.)
    peak = max(t for _, t in log)
    assert peak < 212., peak
    tail = [t for at, t in log if at > 180.]
    assert max(abs(t - 210.) for t in tail) < .5


def test_holds_through_the_part_fan_going_to_full():
    plant = Plant()
    log = run(_model(plant), plant, 210., 300.,
              events={150.: lambda p: setattr(p, 'fan', 1.)})
    after = [t for at, t in log if at > 150.]
    assert min(after) > 208., min(after)
    assert abs(after[-1] - 210.) < .5


def test_holds_through_a_burst_of_flow():
    """12 mm3/s of PLA: ~4 W of filament heat the model gives up front."""
    plant = Plant()
    log = run(_model(plant), plant, 210., 300.,
              events={150.: lambda p: setattr(p, 'flow', 12.),
                      220.: lambda p: setattr(p, 'flow', 0.)})
    window = [t for at, t in log if 150. < at < 260.]
    assert max(abs(t - 210.) for t in window) < 2., window


def test_without_flow_feed_forward_the_same_burst_drops_further():
    plant = Plant()
    log_ff = run(_model(plant), plant, 210., 220.,
                 events={150.: lambda p: setattr(p, 'flow', 12.)})
    plant2 = Plant()
    blind = _model(plant2)
    blind.density = 1e-9            # model blind to filament heat
    log_bl = run(blind, plant2, 210., 220.,
                 events={150.: lambda p: setattr(p, 'flow', 12.)})
    drop = lambda log: 210. - min(t for at, t in log if at > 150.)
    assert drop(log_ff) < drop(log_bl)


def test_trim_takes_up_a_wrong_air_loss():
    """Model told 40% too little air loss: the trim brings it back."""
    plant = Plant()
    model = _model(plant)
    model.k *= .6
    model.by_fan = [v * .6 for v in model.by_fan]
    log = run(model, plant, 210., 600.)
    assert abs(log[-1][1] - 210.) < .3
    assert model.trim > 0.


def test_wrong_heater_power_still_holds_temperature():
    """heater_power 50 W told, really 65 W, with C and k measured against
    the 50 W figure (as calibration would): same ratio, holds the same."""
    plant = Plant(watts=65.)
    ratio = 50. / 65.
    model = m.Model(50., 1., plant.C * ratio, plant.r, plant.k * ratio,
                    [plant.k * ratio, (plant.k + plant.fan_k * .5) * ratio,
                     (plant.k + plant.fan_k) * ratio])
    log = run(model, plant, 210., 240.)
    assert abs(log[-1][1] - 210.) < .5
    assert max(t for _, t in log) < 212.5


def test_target_zero_is_heater_off():
    plant = Plant()
    model = _model(plant)
    assert model.update(0., 100., 0., 30.) == 0.


def test_duty_never_over_max_power():
    model = m.Model(50., .8, 20., .6, .06)
    assert model.update(0., 30., 300., 30.) == pytest.approx(.8)


@pytest.mark.parametrize("speed,want", [(0., .06), (.25, .07), (.5, .08),
                                        (1., .11), (None, .06)])
def test_fan_transfer_follows_the_measured_points(speed, want):
    assert m.fan_transfer(.06, [.06, .08, .11], speed) == pytest.approx(want)


def test_fan_transfer_with_no_points_is_the_base():
    assert m.fan_transfer(.06, [], .7) == .06


def test_filament_watts():
    # 10 mm3/s, 1.24 g/cm3, 1.8 J/gK, 180 K rise = 4.0176 W
    assert m.filament_watts(10., 1.24, 1.8, 210., 30.) == \
        pytest.approx(4.0176)
    assert m.filament_watts(-3., 1.24, 1.8, 210., 30.) == 0.


# --------------------------------------------------------------------------
# Calibration arithmetic, on the simulated hotend


def _heatup(plant, target):
    log, t = [], 0.
    while plant.sensor < target:
        plant.step(1.)
        if int(round(t / .05)) % 6 == 0:
            log.append((t, plant.sensor))
        t += .05
    return log


def test_fit_finds_the_block_and_sensor_from_a_heatup():
    plant = Plant(delay=0.)
    log = _heatup(plant, 210.)
    C, r, rms = m.fit_heatup(log, 50., plant.k, 30.)
    assert C == pytest.approx(20., rel=.05)
    assert r == pytest.approx(.6, rel=.15)
    assert rms < .3


def test_fit_with_the_heater_delay_still_lands_close():
    plant = Plant()
    log = _heatup(plant, 210.)
    C, r, rms = m.fit_heatup(log, 50., plant.k, 30.)
    assert C == pytest.approx(20., rel=.1)
    assert rms < .5


def test_fitted_model_controls_the_plant():
    plant = Plant()
    log = _heatup(plant, 210.)
    C, r, _ = m.fit_heatup(log, 50., plant.k, 30.)
    plant2 = Plant()
    model = m.Model(50., 1., C, r, plant.k,
                    [plant.k, plant.k + plant.fan_k * .5, plant.k + plant.fan_k])
    out = run(model, plant2, 210., 240.)
    assert max(t for _, t in out) < 213.
    assert abs(out[-1][1] - 210.) < .5


def test_fit_refuses_a_heatup_that_never_rose():
    with pytest.raises(ValueError):
        m.fit_heatup([(0., 30.), (1., 30.), (2., 30.), (3., 30.),
                      (4., 30.), (5., 30.), (6., 30.)], 50., .06, 30.)


def test_fit_gives_the_reactor_a_turn_each_row():
    plant = Plant(delay=0.)
    calls = []
    m.fit_heatup(_heatup(plant, 120.), 50., plant.k, 30.,
                 pause=lambda: calls.append(1), grid=5, rounds=2)
    assert len(calls) == 10


def test_steady_needs_the_whole_window_inside_the_spread():
    flat = [(i * .3, 210. + (.2 if i % 2 else -.2)) for i in range(200)]
    assert m.steady(flat, 40., 1.)
    rising = [(i * .3, 200. + i * .1) for i in range(200)]
    assert not m.steady(rising, 40., 1.)
    assert not m.steady(flat[:50], 40., 1.), "not 40 s of readings yet"


def test_average_duty_uses_the_last_window_only():
    log = [(i, 210., .9 if i < 50 else .2) for i in range(100)]
    assert m.average_duty(log, 40.) == pytest.approx(.2)


def test_decimate_keeps_ends_and_count():
    s = list(range(1000))
    d = m.decimate(s, 300)
    assert len(d) == 300 and d[0] == 0 and d[-1] == 999


def test_parse_list():
    assert m.parse_list(" 0.05, 0.08,0.1 ") == [.05, .08, .1]
    assert m.parse_list("") == []


# --------------------------------------------------------------------------
# The klippy layer, on a fake printer


class _Cfg:
    def __init__(self, printer, name, values=None):
        self.printer, self.name, self.values = printer, name, values or {}

    def get_printer(self):
        return self.printer

    def get_name(self):
        return self.name

    def getfloat(self, key, default=None, **kw):
        v = self.values.get(key, default)
        return None if v is None else float(v)

    def getboolean(self, key, default=None):
        return bool(self.values.get(key, default))

    def get(self, key, default=None):
        return self.values.get(key, default)

    def error(self, msg):
        return Exception(msg)


class _Heater:
    def __init__(self):
        self.control = "PID"
        self.target_temp = 0.
        self.last_pwm_value = 0.
        self.pwm = []

    def set_control(self, control):
        old, self.control = self.control, control
        self.target_temp = 0.
        return old

    def get_max_power(self):
        return 1.

    def get_pwm_delay(self):
        return .3

    def set_pwm(self, read_time, value):
        self.pwm.append(value)


class _Heaters:
    def __init__(self, heater):
        self.heater = heater

    def lookup_heater(self, name):
        if name != "extruder":
            raise Exception("Unknown heater")
        return self.heater


class _Gcode:
    def __init__(self):
        self.mux = {}

    def register_mux_command(self, cmd, key, value, func, desc=None):
        self.mux[(cmd, value)] = func


class _Gcmd:
    def __init__(self, params=None):
        self.params, self.info = params or {}, []

    def get_int(self, key, default=None, **kw):
        v = self.params.get(key)
        return default if v is None else int(v)

    def get_float(self, key, default=None, **kw):
        v = self.params.get(key)
        return default if v is None else float(v)

    def get(self, key, default=None):
        return self.params.get(key, default)

    def respond_info(self, msg):
        self.info.append(msg)

    def error(self, msg):
        return Exception(msg)


class _Reactor:
    def __init__(self):
        self.async_calls = []

    def monotonic(self):
        return 100.

    def register_async_callback(self, cb):
        self.async_calls.append(cb)


class _Temp:
    def __init__(self, t):
        self.t = t

    def get_status(self, eventtime):
        return {"temperature": self.t}


class _Printer:
    def __init__(self, objects):
        self.objects, self.handlers = objects, {}
        self.reactor = _Reactor()

    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def register_event_handler(self, ev, cb):
        self.handlers[ev] = cb

    config_error = Exception


CAL = {"block_heat_capacity": "20", "sensor_responsiveness": "0.6",
       "ambient_transfer": "0.06"}


def _setup(values):
    heater = _Heater()
    gcode = _Gcode()
    printer = _Printer({"heaters": _Heaters(heater), "gcode": gcode,
                        "heater_generic chamber_heater": _Temp(31.)})
    v = {"heater_power": "50", "enabled": True,
         "ambient_sensor": "heater_generic chamber_heater"}
    v.update(values)
    mpc = m.FFMpc(_Cfg(printer, "ff_mpc extruder", v))
    printer.handlers["klippy:connect"]()
    return printer, heater, gcode, mpc


def test_not_calibrated_leaves_the_pid_in_place():
    _, heater, _, mpc = _setup({})
    assert heater.control == "PID"
    assert not mpc.active()


def test_calibrated_takes_over_the_heater():
    _, heater, _, mpc = _setup(CAL)
    assert isinstance(heater.control, m.MpcControl)
    assert mpc.active()


def test_enabled_false_keeps_the_pid_even_when_calibrated():
    _, heater, _, _ = _setup(dict(CAL, enabled=False))
    assert heater.control == "PID"


def test_air_temperature_is_the_chamber_plus_the_offset():
    printer, heater, _, mpc = _setup(dict(CAL, ambient_offset="4.5"))
    assert heater.control.ambient == pytest.approx(35.5)


def test_control_drives_the_heater_and_asks_for_a_refresh():
    printer, heater, _, mpc = _setup(CAL)
    heater.control.temperature_update(10., 30., 210.)
    assert heater.pwm[-1] == pytest.approx(1.)
    assert len(printer.reactor.async_calls) == 1


def test_enable_0_gives_the_pid_back_and_1_takes_over_again():
    _, heater, gcode, mpc = _setup(CAL)
    gcode.mux[("FF_MPC", "extruder")](_Gcmd({"ENABLE": "0"}))
    assert heater.control == "PID"
    gcode.mux[("FF_MPC", "extruder")](_Gcmd({"ENABLE": "1"}))
    assert isinstance(heater.control, m.MpcControl)


def test_switching_while_heating_is_refused():
    """set_control() zeroes the target, so never mid-heat."""
    _, heater, gcode, _ = _setup(CAL)
    heater.target_temp = 200.
    with pytest.raises(Exception, match="heating"):
        gcode.mux[("FF_MPC", "extruder")](_Gcmd({"ENABLE": "0"}))
    assert isinstance(heater.control, m.MpcControl)


def test_enable_1_uncalibrated_is_refused():
    _, heater, gcode, _ = _setup({})
    with pytest.raises(Exception, match="not calibrated"):
        gcode.mux[("FF_MPC", "extruder")](_Gcmd({"ENABLE": "1"}))
    assert heater.control == "PID"


def test_report_says_pid_until_calibrated():
    _, _, gcode, _ = _setup({})
    g = _Gcmd()
    gcode.mux[("FF_MPC", "extruder")](g)
    assert "not calibrated" in g.info[0]


def test_unknown_heater_is_a_config_error():
    heater = _Heater()
    printer = _Printer({"heaters": _Heaters(heater), "gcode": _Gcode()})
    m.FFMpc(_Cfg(printer, "ff_mpc extruder9", {"heater_power": "50"}))
    with pytest.raises(Exception, match="no heater"):
        printer.handlers["klippy:connect"]()


# --------------------------------------------------------------------------
# The shipped config


def _sections():
    text = CFG.read_text(encoding="utf-8")
    return text, re.findall(r"^\[(ff_mpc [^\]]+)\]", text, re.M)


def test_ff_mpc_cfg_has_every_heater():
    _, sections = _sections()
    assert sections == ["ff_mpc extruder", "ff_mpc extruder1",
                        "ff_mpc extruder2", "ff_mpc extruder3",
                        "ff_mpc heater_bed"]


def test_shipped_heaters_are_52w_hotends_2_5_and_a_350w_bed():
    """Hotends 52 W (metered heater, 23/12/2026) and filament heat 2.5 J/gK
    (PLA+ purge held on T0 and T1); bed 350 W (Jason's call, 23/12/2026)."""
    text, _ = _sections()
    assert text.count("heater_power: 52") == 4
    assert text.count("filament_heat_capacity: 2.5") == 4
    assert text.count("heater_power: 350") == 1
    assert "heater_power: 300" not in text


def test_shipped_config_holds_no_calibrated_values():
    """SAVE_CONFIG refuses to save a key that an included file sets, so the
    measured values must only ever come from the SAVE_CONFIG block."""
    text, _ = _sections()
    for key in m.CALIBRATED_KEYS + ("fan_ambient_transfer", "ambient_offset"):
        assert not re.search(r"^%s\s*:" % key, text, re.M), key


def test_base_config_includes_ff_mpc():
    base = (ROOT / "pkgs" / "klipper-config" / "payload" / "config" /
            "printer.base.cfg").read_text(encoding="utf-8")
    assert "[include ff-mpc.cfg]" in base


class _State:
    def __init__(self, state):
        self.state = state

    def get_status(self, eventtime):
        return {"state": self.state}


def _calibrate(printer, gcode):
    try:
        gcode.mux[("FF_MPC_CALIBRATE", "extruder")](_Gcmd())
    except Exception as e:  # the stand-in printer cannot run a calibration
        return str(e)
    return ""


def test_calibrate_runs_inside_a_macro():
    """idle_timeout says Printing while any gcode runs, MPC_CALIBRATE_TOOL included.

    Found on the printer 22/12/2026: the guard read idle_timeout, so the macro
    picked up T0, parked it and was refused every time.
    """
    printer, _, gcode, _ = _setup({})
    printer.objects["idle_timeout"] = _State("Printing")
    printer.objects["print_stats"] = _State("standby")
    assert "print" not in _calibrate(printer, gcode).lower()


@pytest.mark.parametrize("state", ["printing", "paused"])
def test_calibrate_is_refused_during_a_print(state):
    printer, _, gcode, _ = _setup({})
    printer.objects["print_stats"] = _State(state)
    assert "a print is running" in _calibrate(printer, gcode)


PRO_CHAMBER = (ROOT / "pkgs" / "klipper-config" / "payload" / "config"
               / "chamber" / "Creator5Pro.cfg")
C5_CHAMBER = PRO_CHAMBER.with_name("Creator5.cfg")


def test_pro_chamber_heater_is_on_mpc_and_the_c5_has_none():
    """Chamber heater on MPC too (R16, Jason 23/12/2026). Pro file only: the
    Creator 5 has no chamber heater, so a section in ff-mpc.cfg would stop
    Klipper there. No part fan and no air sensor: the chamber IS the air."""
    pro = PRO_CHAMBER.read_text(encoding="utf-8")
    secs = re.findall(r"^\[ff_mpc [^\]]+\]", pro, re.M)
    assert secs == ["[ff_mpc chamber_heater]"]
    body = pro.split("[ff_mpc chamber_heater]", 1)[1].split("\n[", 1)[0]
    assert re.search(r"^heater_power:\s*\d", body, re.M)
    assert "cooling_fan" not in body and "ambient_sensor" not in body
    assert "ff_mpc" not in C5_CHAMBER.read_text(encoding="utf-8")
