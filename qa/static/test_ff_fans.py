"""ff_fans: automatic chamber and mainboard fans (Jason's design, 19/12/2026).

  - Mainboard fan (chamber_fan): 30% at all times, 25% at or under 45 C,
    1.4% per C from 50 C to full at 100 C, with the mainboard
    temperature. Not driven by G-code.
  - Intake (chamber_heat_fan) + filtered exhaust (chamber_cool_fan,
    chamber_loop_fan): only to hold the chamber at the file's chamber
    temperature, 35 C with none set; off otherwise.
  - On the Pro the intake keeps heater_fan's rule (0.9 while the heater has a
    target or the chamber is over 50 C).

The rules are plain functions, tested directly; the Klipper layer is tested
against a small fake printer for the parts that touch klippy: taking
SET_FAN_SPEED over, giving it back, and driving the four fans.
"""

import importlib.util

import pytest

from lib.paths import ROOT

pytestmark = pytest.mark.static

MODULE = (ROOT / "pkgs" / "klipper" / "payload" / "klipper" /
          "klippy" / "extras" / "ff_fans.py")


def _module():
    spec = importlib.util.spec_from_file_location("ff_fans_test", MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


m = _module()


# --------------------------------------------------------------------------
# The rules


@pytest.mark.parametrize("temp,speed", [
    (20., .40), (47., .40), (50., .40), (75., .70), (100., 1.), (110., 1.),
    (None, .40)])
def test_mainboard_fan_40_at_idle_and_full_at_100(temp, speed):
    assert m.ramp(temp, 50., 50., .40) == pytest.approx(speed)


@pytest.mark.parametrize("temp,speed", [
    (38., .30), (40., .30), (40.1, .35), (45., .35), (45.1, .40), (47., .40),
    (50., .40), (75., .70), (100., 1.), (None, .40)])
def test_mainboard_fan_steps_down_below_the_base(temp, speed):
    """Jason, 19/12/2026: 40% base; at 45 C 35%, at 40 C 30%."""
    steps = m.parse_steps("45:0.35, 40:0.30")
    step = m.board_step(temp, steps, None, 1.)
    assert m.board_speed(temp, 50., 50., .40, steps, step) == \
        pytest.approx(speed)


def test_mainboard_fan_steps_back_up_only_1c_over_the_line():
    """The 1 C gap (Jason, 19/12/2026): down at 45, back to 40% at 46."""
    steps = m.parse_steps("45:0.35, 40:0.30")
    step = None
    seen = []
    for temp in (46., 45.2, 45., 45.4, 45.9, 46., 45.5, 40., 40.8, 41., 45.8):
        step = m.board_step(temp, steps, step, 1.)
        seen.append(m.board_speed(temp, 50., 50., .40, steps, step))
    assert seen == [.40, .40, .35, .35, .35, .40, .40, .30, .30, .35, .35]


def test_mainboard_fan_with_no_gap_follows_the_line_exactly():
    steps = m.parse_steps("45:0.35, 40:0.30")
    assert m.board_step(45.1, steps, 45., 0.) is None


def test_parse_steps_reads_the_config_form():
    assert m.parse_steps(" 45:0.35, 40:0.30 ") == [(40., .30), (45., .35)]
    assert m.parse_steps("") == []


def test_setpoint_is_the_files_chamber_temperature_first():
    assert m.chamber_setpoint(45., 60., 35.) == 45.


def test_setpoint_falls_back_to_a_heater_target_set_elsewhere():
    assert m.chamber_setpoint(0., 50., 35.) == 50.


def test_setpoint_is_35_with_no_chamber_temperature_set():
    assert m.chamber_setpoint(0., 0., 35.) == 35.


def test_cooling_starts_over_the_setpoint_and_stops_under_it():
    assert not m.chamber_cooling(35.4, 35., False, 1.)
    assert m.chamber_cooling(35.5, 35., False, 1.)
    assert m.chamber_cooling(34.6, 35., True, 1.)      # still on, inside the band
    assert not m.chamber_cooling(34.5, 35., True, 1.)
    assert not m.chamber_cooling(None, 35., True, 1.)


def test_chamber_fans_are_off_when_not_cooling():
    assert m.chamber_speeds(30., 35., False, 5., .3, 0., .9, 50.) == (0., 0.)


def test_chamber_fans_ramp_together_when_cooling():
    intake, exhaust = m.chamber_speeds(37.5, 35., True, 5., .3, 0., .9, 50.)
    assert exhaust == pytest.approx(.65)
    assert intake == pytest.approx(.65)
    assert m.chamber_speeds(45., 35., True, 5., .3, 0., .9, 50.) == (1., 1.)


def test_heater_target_runs_the_intake_at_heater_fan_speed_exhaust_stays_off():
    """Heating to a set point: the element's fan runs, the exhaust does not
    pull the heat out (exhaust off under the set point, Jason)."""
    intake, exhaust = m.chamber_speeds(40., 60., False, 5., .3, 60., .9, 50.)
    assert (intake, exhaust) == (.9, 0.)


def test_hot_chamber_keeps_the_intake_running_after_the_target_is_cleared():
    intake, _ = m.chamber_speeds(55., 60., False, 5., .3, 0., .9, 50.)
    assert intake == .9


# --------------------------------------------------------------------------
# The Klipper layer, on a fake printer


class _Cfg:
    def __init__(self, printer, values=None):
        self.printer, self.values = printer, values or {}

    def get_printer(self):
        return self.printer

    def _get(self, key, default):
        return self.values.get(key, default)

    def getfloat(self, key, default=None, **kw):
        return float(self._get(key, default))

    def getboolean(self, key, default=None):
        return bool(self._get(key, default))

    def get(self, key, default=None):
        return self._get(key, default)


class _Fan:
    def __init__(self):
        self.last_req_value = 0.
        self.sets = []

    def set_speed(self, value, print_time=None):
        self.last_req_value = value
        self.sets.append(value)


class _FanGeneric:
    def __init__(self):
        self.fan = _Fan()


class _Temp:
    def __init__(self, temp, target=None):
        self.temp, self.target = temp, target

    def get_status(self, eventtime):
        s = {"temperature": self.temp}
        if self.target is not None:
            s["target"] = self.target
        return s


class _Gcmd:
    def __init__(self, params=None, line=""):
        self.params, self.line, self.info = params or {}, line, []

    def get_float(self, key, default=None, **kw):
        v = self.params.get(key)
        return default if v is None else float(v)

    def get_int(self, key, default=None, **kw):
        v = self.params.get(key)
        return default if v is None else int(v)

    def respond_info(self, msg):
        self.info.append(msg)

    def get_commandline(self):
        return self.line


class _Gcode:
    def __init__(self):
        self.commands = {}
        self.mux_commands = {}

    def register_command(self, name, func, desc=None):
        self.commands[name] = func


class _Reactor:
    def monotonic(self):
        return 100.

    def register_timer(self, cb, when):
        return cb


class _Printer:
    def __init__(self, objects):
        self.objects = objects
        self.handlers = {}
        self.reactor = _Reactor()

    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def register_event_handler(self, event, cb):
        self.handlers[event] = cb

    def is_shutdown(self):
        return False

    def config_error(self, msg):
        return Exception(msg)


FANS = ("chamber_fan", "chamber_cool_fan", "chamber_loop_fan",
        "chamber_heat_fan")


def _printer(pro=True, chamber=30., target=0., board=52.):
    gcode = _Gcode()
    objects = {"gcode": gcode,
               "temperature_sensor mainboard": _Temp(board)}
    for f in FANS:
        objects["fan_generic " + f] = _FanGeneric()
    if pro:
        objects["heater_generic chamber_heater"] = _Temp(chamber, target)
    else:
        objects["temperature_sensor chamber"] = _Temp(chamber)
    originals = {}
    for f in FANS:
        originals[f] = lambda gcmd, f=f: gcmd.respond_info("original " + f)
    originals["fanM106"] = lambda gcmd: gcmd.respond_info("original fanM106")
    gcode.mux_commands["SET_FAN_SPEED"] = ("FAN", dict(originals))
    printer = _Printer(objects)
    fans = m.FFFans(_Cfg(printer))
    printer.handlers["klippy:connect"]()
    return printer, fans, gcode, originals


def _speed(printer, name):
    return printer.objects["fan_generic " + name].fan.last_req_value


def test_idle_machine_runs_only_the_mainboard_fan_at_30():
    printer, fans, _, _ = _printer(chamber=30., board=47.)
    fans._update(100.)
    assert _speed(printer, "chamber_fan") == pytest.approx(.30)
    for f in ("chamber_cool_fan", "chamber_loop_fan", "chamber_heat_fan"):
        assert _speed(printer, f) == 0., f


def test_chamber_over_35_with_nothing_set_turns_intake_and_exhaust_on():
    printer, fans, _, _ = _printer(chamber=38., board=47.)
    fans._update(100.)
    for f in ("chamber_cool_fan", "chamber_loop_fan", "chamber_heat_fan"):
        assert _speed(printer, f) == pytest.approx(.3 + .7 * 3. / 5.), f


def test_files_chamber_temperature_replaces_the_35_fallback():
    printer, fans, gcode, _ = _printer(pro=False, chamber=38., board=47.)
    gcode.commands["FF_FANS"](_Gcmd({"CHAMBER_TARGET": "45"}))
    fans._update(100.)
    assert _speed(printer, "chamber_cool_fan") == 0.
    gcode.commands["FF_FANS"](_Gcmd({"CHAMBER_TARGET": "0"}))
    fans._update(102.)
    assert _speed(printer, "chamber_cool_fan") > 0.


def test_hot_mainboard_raises_its_fan():
    printer, fans, _, _ = _printer(board=75.)
    fans._update(100.)
    assert _speed(printer, "chamber_fan") == pytest.approx(.65)


def test_set_fan_speed_for_an_owned_fan_is_ignored_once_with_a_message():
    printer, fans, gcode, _ = _printer()
    handlers = gcode.mux_commands["SET_FAN_SPEED"][1]
    g1 = _Gcmd(line="SET_FAN_SPEED FAN=chamber_fan SPEED=0")
    handlers["chamber_fan"](g1)
    assert len(g1.info) == 1 and "automatic control" in g1.info[0]
    g2 = _Gcmd(line="SET_FAN_SPEED FAN=chamber_fan SPEED=0")
    handlers["chamber_fan"](g2)
    assert g2.info == [], "only one console line per fan"
    g3 = _Gcmd()
    handlers["fanM106"](g3)
    assert g3.info == ["original fanM106"], "the part fan is not touched"


def test_enable_0_hands_the_fans_back_to_gcode():
    printer, fans, gcode, originals = _printer()
    gcode.commands["FF_FANS"](_Gcmd({"ENABLE": "0"}))
    handlers = gcode.mux_commands["SET_FAN_SPEED"][1]
    for f in FANS:
        assert handlers[f] is originals[f], f
        assert _speed(printer, f) == 0.
    fans._update(100.)
    assert _speed(printer, "chamber_fan") == 0., "disabled means hands off"
    gcode.commands["FF_FANS"](_Gcmd({"ENABLE": "1"}))
    assert handlers["chamber_fan"] is not originals["chamber_fan"]


def test_report_names_the_setpoint_and_speeds():
    printer, fans, gcode, _ = _printer(chamber=30., board=47.)
    g = _Gcmd()
    gcode.commands["FF_FANS"](g)
    assert "holds 35.0" in g.info[0] and "fan 30%" in g.info[0], g.info


def test_missing_fan_is_a_config_error():
    printer, _, _, _ = _printer()
    del printer.objects["fan_generic chamber_loop_fan"]
    fans = m.FFFans(_Cfg(printer))
    with pytest.raises(Exception, match="chamber_loop_fan"):
        printer.handlers["klippy:connect"]()


# --------------------------------------------------------------------------
# The shipped settings (Jason, 19/12/2026: "it is noticable at 40% back it
# down to 30% and fix the 2 ifs to under 45c 25%")

def _shipped_ff_fans():
    import configparser
    cfg = configparser.ConfigParser(inline_comment_prefixes=("#", ";"),
                                    strict=False, interpolation=None)
    text = (ROOT / "pkgs" / "klipper-config" / "payload" / "config" /
            "ff-chamber.cfg").read_text(encoding="utf-8")
    # Only the [ff_fans] section: the rest holds gcode blocks configparser
    # does not need to understand.
    import re
    start = re.search(r"^\[ff_fans\]", text, re.M).start()  # not the example in a comment
    nxt = re.search(r"^\[", text[start + 1:], re.M)
    cfg.read_string(text[start:start + 1 + nxt.start()] if nxt else text[start:])
    return cfg["ff_fans"]


def test_shipped_mainboard_fan_is_30_with_one_step_to_25_at_45():
    sec = _shipped_ff_fans()
    assert float(sec["board_min_speed"]) == pytest.approx(.30)
    assert m.parse_steps(sec["board_steps"]) == [(45., .25)]


@pytest.mark.parametrize("temp,speed", [
    (30., .25), (45., .25), (45.1, .30), (47., .30), (50., .30),
    (75., .65), (100., 1.), (None, .30)])
def test_shipped_mainboard_fan_speeds(temp, speed):
    sec = _shipped_ff_fans()
    steps = m.parse_steps(sec["board_steps"])
    step = m.board_step(temp, steps, None, float(sec["board_hysteresis"]))
    assert m.board_speed(temp, float(sec["board_target"]),
                         float(sec["board_band"]),
                         float(sec["board_min_speed"]), steps, step) == \
        pytest.approx(speed)


def test_shipped_mainboard_fan_back_up_to_30_only_at_46():
    sec = _shipped_ff_fans()
    steps = m.parse_steps(sec["board_steps"])
    step, seen = None, []
    for temp in (47., 45.5, 45., 45.6, 46., 45.9):
        step = m.board_step(temp, steps, step, float(sec["board_hysteresis"]))
        seen.append(m.board_speed(temp, 50., 50., float(sec["board_min_speed"]),
                                  steps, step))
    assert seen == [.30, .30, .25, .25, .30, .30]


def test_module_defaults_match_the_shipped_settings():
    src = MODULE.read_text(encoding="utf-8")
    assert "'board_min_speed', .30" in src
    assert "config.get('board_steps', '45:0.25')" in src


def test_chamber_heater_target_runs_the_loop_fan_at_0_3_as_stock():
    # Stock app couples the chamber heater to chamber_heat_fan 0.9 AND
    # chamber_loop_fan 0.3 (docs/notes/25, 47). Jason 23/12: "add loop fan
    # at .3". The filter exhaust (cool) stays off.
    printer, fans, _, _ = _printer(chamber=40., target=50., board=47.)
    fans._update(100.)
    assert _speed(printer, "chamber_heat_fan") == pytest.approx(.9)
    assert _speed(printer, "chamber_loop_fan") == pytest.approx(.3)
    assert _speed(printer, "chamber_cool_fan") == 0.


def test_loop_fan_back_off_when_the_chamber_heater_target_clears():
    printer, fans, _, _ = _printer(chamber=30., target=50., board=47.)
    fans._update(100.)
    assert _speed(printer, "chamber_loop_fan") == pytest.approx(.3)
    printer.objects["heater_generic chamber_heater"].target = 0.
    fans._update(102.)
    assert _speed(printer, "chamber_loop_fan") == 0.


def test_cooling_exhaust_above_0_3_wins_over_the_heater_loop_speed():
    printer, fans, _, _ = _printer(chamber=45., target=40., board=47.)
    fans._update(100.)
    assert _speed(printer, "chamber_loop_fan") == pytest.approx(1.)


# Stock firmware keeps chamber_fan (PE11) off while the chamber heats: any
# M141/M191 S>0 in the file forces "M106 P3 S0" and drops later P3 lines
# ("the chamber fan would fight the heater", stock virtual_sdcard.py).
# Proven on the printer 23/12/2026: with it off the chamber went 31.5 -> 50 C
# in 7 min 26 s; with it running, +4.6 C in the first 3 min against +9.6 C.
def test_chamber_fan_off_while_the_chamber_heater_has_a_target():
    printer, fans, _, _ = _printer(chamber=40., target=50., board=57.)
    fans._update(100.)
    assert _speed(printer, "chamber_fan") == 0.


def test_chamber_fan_back_on_board_temperature_when_the_target_clears():
    printer, fans, _, _ = _printer(chamber=40., target=50., board=57.)
    fans._update(100.)
    assert _speed(printer, "chamber_fan") == 0.
    printer.objects["heater_generic chamber_heater"].target = 0.
    fans._update(102.)
    assert _speed(printer, "chamber_fan") == pytest.approx(
        m.board_speed(57., 50., 50., .30, [(45., .25)]))


def test_chamber_fan_runs_on_a_creator5_given_a_file_chamber_temperature():
    # No heater on the plain Creator 5: nothing to protect, the fan stays on.
    printer, fans, gcode, _ = _printer(pro=False, chamber=40., board=57.)
    gcode.commands["FF_FANS"](_Gcmd({"CHAMBER_TARGET": "50"}))
    fans._update(100.)
    assert _speed(printer, "chamber_fan") > 0.
