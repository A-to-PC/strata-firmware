"""The Klipper config we ship: one pin, one owner, and macros that compile.

THE BUG THIS EXISTS FOR. `chamber_heat_fan` once had to change section type
per model -- `[heater_fan]` on the Pro so the element's fan followed the
chamber heater, `[fan_generic]` on the plain Creator 5, which has no
`chamber_heater` for `lookup_heater()` to resolve at `klippy:ready`. Klipper
can override an option but cannot un-declare a section, so the section MOVED
out of `printer.base.cfg` into the per-model `chamber/<model>.cfg`. (Since
19/12/2026 it is `[fan_generic]` on both, run by ff_fans, which carries the
heater_fan rule on the Pro; the section stayed per model.)

That move is the dangerous kind. Leave the old section behind and PD12 is
claimed twice; `pins.py` raises "pin PD12 used multiple times in config" and
klippy refuses to start -- on a printer, after a flash, with no UI to say why.
Nothing else in the suite reads these files: `test_ipk.py` checks that the
chamber configs are PACKAGED, never that they PARSE.

WHY THIS LANE, AND WHAT IT THEREFORE CANNOT SEE. The static lane runs on a bare
checkout, so the only configs here are the ones this repo ships. FlashForge's
own includes -- printer.filament.cfg, printer.probe.cfg, printer.mesh.cfg,
printer.vibration.cfg -- exist only under work/ after `bin/unpack.sh`, and
conftest is explicit that a missing firmware image is a failure rather than a
skip, so depending on them here would make this lane fail on a clean clone.
They are skipped, and a pin they claim that one of ours also claims is NOT
caught here. That is a real hole; what closes it is that every pin-bearing
section on the main MCU lives in printer.base.cfg, which is ours.

WHY RawConfigParser(strict=False). Klipper's own parser. Same-named sections
MERGE and the last value wins, which is the mechanism ff-chamber.cfg uses to
override `initial_WHITE` on `[led chamber_led]`; a strict parser would call
that a duplicate-section error and this test would be wrong about the file the
printer actually reads.
"""
import ast
import configparser
import re
import shlex

import jinja2
import pytest

from lib.paths import ROOT

pytestmark = pytest.mark.static

CONFIG = ROOT / "pkgs" / "klipper-config" / "payload" / "config"
MODELS = ("Creator5", "Creator5Pro")
# Only the Pro has a chamber heating element, which is the single functional
# difference between the two stock firmwareExe builds.
HAS_HEATER = {"Creator5": False, "Creator5Pro": True}

# Outputs and thermistors. `endstop_pin` is deliberately absent: Klipper shares
# endstops by design (share_type "endstop"), and FlashForge's hd_home and
# e_stop extras re-claim those same input pins on purpose. An output pin or an
# ADC pin cannot be claimed twice under any share_type, so those are the ones
# worth asserting on.
PIN_OPTS = ("pin", "heater_pin", "sensor_pin", "white_pin", "red_pin",
            "green_pin", "blue_pin", "step_pin", "dir_pin", "enable_pin")
SHARED_SECTION_TYPES = ("hd_home", "e_stop", "gcode_button")

INCLUDE = re.compile(r"^\[include (.+)\]\s*$")


def _resolve(name, model):
    # printer.chamber.cfg is not a file in the payload: the package ships a
    # chamber/ directory and strata-link-prog.sh links the model's file into
    # place on the printer. Resolve it the same way.
    if name == "printer.chamber.cfg":
        return CONFIG / "chamber" / (model + ".cfg")
    path = CONFIG / name
    return path if path.is_file() else None


def _assemble(model):
    """The config text klippy would see, minus FlashForge's own includes."""
    seen, chunks, skipped = set(), [], []

    def load(name):
        path = _resolve(name, model)
        if path is None:
            skipped.append(name)
            return
        if path in seen:
            return
        seen.add(path)
        body = []
        for line in path.read_text(encoding="utf-8").splitlines():
            m = INCLUDE.match(line)
            if m:
                load(m.group(1).strip())
                body.append("")
            else:
                body.append(line)
        chunks.append("\n".join(body))

    load("printer.base.cfg")
    return "\n".join(chunks), skipped


def _parse(model):
    text, _ = _assemble(model)
    # klippy's own parser settings (configfile.py). inline_comment_prefixes
    # matters as much as strict=False: configparser strips ';' and '#' only
    # when whitespace precedes them, so a ';' inside a string literal -- as in
    # ff-filament's "paused with T%s mounted; filament operations ..." --
    # survives. Stripping comments by hand instead reports those as broken.
    cp = configparser.RawConfigParser(
        strict=False, inline_comment_prefixes=(";", "#"))
    cp.read_string(text)
    return cp


# --------------------------------------------------------------------------
# Running the macros, because parsing them is not the same as believing them.
#
# THE BUG THIS HALF EXISTS FOR. SET_HEATER_TEMPERATURE is a MUX command keyed
# on HEATER: klippy dispatches it through _cmd_mux, which raises "The value
# 'chamber_heater' is not valid for HEATER" for a heater that was never
# registered (gcode.py). That is a command error, and a command error aborts a
# running print. On the plain Creator 5 there is no chamber_heater, and the
# gate in ff-chamber.cfg only blocked TARGET > 0 -- so `M141 S0`, which is what
# slicers put in their END G-CODE, went straight to the base command and killed
# the print at the very end. The file's own header said "chamber off behaves
# exactly as before"; it did not.
#
# Reading the macro did not show that. Running it did.
# --------------------------------------------------------------------------

ARGS_R = re.compile("([A-Z_]+|[A-Z*])")


def _is_traditional(cmd):
    return len(cmd) >= 2 and cmd[0].isupper() and cmd[1].isdigit()


def _parse_params(line, cmd):
    """klippy's TWO parameter parsers, which disagree with each other.

    Traditional (M141): args_r.split(line.upper()) -- the whole line is
    uppercased, and "M141 S60" yields {'M': '141', 'S': '60'}.

    Extended (SET_HEATER_TEMPERATURE): shlex over the RAW text, keys uppercased
    and values left alone, which is why HEATER=chamber_heater stays lowercase
    and the macro's `|lower` is load-bearing rather than decorative.
    """
    rest = line[len(line.split()[0]):]
    if _is_traditional(cmd):
        parts = ARGS_R.split(line.upper())
        return {parts[i]: parts[i + 1].strip()
                for i in range(1, len(parts) - 1, 2)}
    lex = shlex.shlex(rest, posix=True)
    lex.whitespace_split = True
    lex.commenters = "#;"
    return {k.upper(): v for k, v in (a.split("=", 1) for a in lex)}


# The bed's max_temp on the Creator 5 / 5 Pro (stock printer.cfg, read back
# from the printer 23/12/2026).
BED_MAX_TEMP = 130.0


def _run(model, command, has_heater, extra=None):
    """Expand `command` until only non-macro commands remain, as klippy would.

    `extra` adds printer objects a macro reads that are not macros themselves,
    such as {"ff_print": {...}}.

    Returns (emitted commands, action_respond_info messages).
    """
    cp = _parse(model)
    printer = {}
    for sec in cp.sections():
        if sec.startswith("gcode_macro "):
            variables = {}
            for opt in cp.options(sec):
                if opt.startswith("variable_"):
                    try:
                        variables[opt[9:]] = ast.literal_eval(cp.get(sec, opt))
                    except (ValueError, SyntaxError):
                        variables[opt[9:]] = cp.get(sec, opt)
            printer[sec] = variables
    if has_heater:
        printer["heater_generic chamber_heater"] = {
            "temperature": 25.0, "target": 0.0}
    printer["print_stats"] = {"state": "standby"}
    printer["configfile"] = {"settings": {"heater_bed": {"max_temp": BED_MAX_TEMP}}}
    printer.update(extra or {})

    env = jinja2.Environment("{%", "%}", "{", "}")
    out, info = [], []

    def step(line, depth=0):
        assert depth < 10, "macro recursion in %s" % command
        line = line.strip()
        if not line:
            return
        cmd = line.split()[0].upper()
        sec = next((s for s in cp.sections()
                    if s.lower() == ("gcode_macro " + cmd).lower()), None)
        if sec is None or not cp.has_option(sec, "gcode"):
            out.append(line)
            return
        rendered = env.from_string(cp.get(sec, "gcode")).render(
            params=_parse_params(line, cmd),
            rawparams=line[len(line.split()[0]):].strip(),
            printer=printer,
            action_respond_info=lambda m: info.append(m) or "",
            action_raise_error=_raise,
        )
        for sub in rendered.splitlines():
            step(sub, depth + 1)

    step(command)
    return out, info


def _raise(msg):
    raise AssertionError("macro raised: %s" % msg)


def test_setting_a_chamber_target_hands_it_to_the_fans_first():
    """ff_fans holds the chamber at the file's temperature (Jason, 19/12/2026);
    the old 0.3 loop-fan coupling is gone, ff_fans owns that fan now."""
    out, _ = _run("Creator5Pro", "M141 S60", has_heater=True)
    assert out[:2] == [
        "FF_FANS CHAMBER_TARGET=60.0",
        "SET_HEATER_TEMPERATURE_BASE HEATER=chamber_heater TARGET=60.0",
    ], out


def test_clearing_a_chamber_target_puts_the_fans_back_on_the_fallback():
    out, _ = _run("Creator5Pro", "M141 S0", has_heater=True)
    assert out == [
        "FF_FANS CHAMBER_TARGET=0.0",
        "SET_HEATER_TEMPERATURE_BASE HEATER=chamber_heater TARGET=0.0",
    ], out
    assert not any(line.startswith("SET_FAN_SPEED") for line in out), out


def test_m191_waits_below_the_target_by_the_band():
    out, _ = _run("Creator5Pro", "M191 S60", has_heater=True)
    assert 'TEMPERATURE_WAIT SENSOR="heater_generic chamber_heater" ' \
           "MINIMUM=58.0" in out, out


# Stock heaters.py: a chamber target over 25 C sets SET_IDLE_TIMEOUT 3000, and
# once the chamber is within 0.5 C of it, back to 600. Without it a chamber
# heat-up outside a print is cut by the 600 s idle timeout (PID run 1,
# 23/12/2026). During a print the print owns the idle timeout, so the chamber
# leaves it alone.
def test_a_chamber_target_outside_a_print_raises_the_idle_timeout_as_stock():
    out, _ = _run("Creator5Pro", "M141 S50", has_heater=True)
    assert "SET_IDLE_TIMEOUT TIMEOUT=3000" in out, out
    assert "SET_GCODE_VARIABLE MACRO=_FF_CHAMBER VARIABLE=idle_raised " \
           "VALUE=True" in out, out
    assert "UPDATE_DELAYED_GCODE ID=_ff_chamber_idle DURATION=2" in out, out


@pytest.mark.parametrize("state", ["printing", "paused"])
def test_a_chamber_target_during_a_print_leaves_the_idle_timeout(state):
    out, _ = _run("Creator5Pro", "M191 S50", has_heater=True,
                  extra={"print_stats": {"state": state}})
    assert not any(ln.startswith("SET_IDLE_TIMEOUT") for ln in out), out


def test_clearing_the_chamber_puts_the_idle_timeout_back_to_600():
    raised = {"gcode_macro _FF_CHAMBER": dict(
        wait_band=2.0, idle_heating=3000, idle_back=600, idle_raised=True)}
    out, _ = _run("Creator5Pro", "M141 S0", has_heater=True, extra=raised)
    assert "SET_IDLE_TIMEOUT TIMEOUT=600" in out, out
    out, _ = _run("Creator5Pro", "M141 S0", has_heater=True)
    assert not any(ln.startswith("SET_IDLE_TIMEOUT") for ln in out), out


def test_no_idle_timeout_change_on_a_model_without_a_chamber_heater():
    out, _ = _run("Creator5", "M141 S50", has_heater=False)
    assert not any(ln.startswith("SET_IDLE_TIMEOUT") for ln in out), out


def _chamber_idle_watch(temp, target, state="standby", raised=True):
    cp = _parse("Creator5Pro")
    env = jinja2.Environment("{%", "%}", "{", "}")
    printer = {
        "gcode_macro _FF_CHAMBER": dict(wait_band=2.0, idle_heating=3000,
                                        idle_back=600, idle_raised=raised),
        "heater_generic chamber_heater": {"temperature": temp,
                                          "target": target},
        "print_stats": {"state": state}}
    rendered = env.from_string(
        cp.get("delayed_gcode _ff_chamber_idle", "gcode")).render(
        printer=printer)
    return [ln.strip() for ln in rendered.splitlines() if ln.strip()]


def test_the_chamber_idle_watch_keeps_checking_while_heating():
    assert _chamber_idle_watch(40., 50.) == [
        "UPDATE_DELAYED_GCODE ID=_ff_chamber_idle DURATION=2"]


@pytest.mark.parametrize("temp,target", [(49.6, 50.), (40., 0.)])
def test_the_chamber_idle_watch_puts_600_back_at_target(temp, target):
    assert _chamber_idle_watch(temp, target) == [
        "SET_IDLE_TIMEOUT TIMEOUT=600",
        "SET_GCODE_VARIABLE MACRO=_FF_CHAMBER VARIABLE=idle_raised VALUE=False"]


def test_the_chamber_idle_watch_hands_over_to_a_print():
    assert _chamber_idle_watch(40., 50., state="printing") == [
        "SET_GCODE_VARIABLE MACRO=_FF_CHAMBER VARIABLE=idle_raised VALUE=False"]


def test_the_chamber_idle_watch_does_nothing_when_not_raised():
    assert _chamber_idle_watch(40., 50., raised=False) == []


@pytest.mark.parametrize("command", ["M141 S0", "M191 S0", "M141"])
def test_turning_the_chamber_off_is_silent_on_a_model_without_one(command):
    """The end-of-print case. Emitting a chamber heater command here aborts the
    print; only the fan hand-over (a Strata command that cannot fail) goes."""
    out, info = _run("Creator5", command, has_heater=False)
    assert out == ["FF_FANS CHAMBER_TARGET=0.0"], (
        "%s reaches klippy on a Creator 5 and SET_HEATER_TEMPERATURE is a mux "
        "command: it raises \"The value 'chamber_heater' is not valid for "
        "HEATER\" and aborts the print. Emitted: %s" % (command, out))
    assert info == [], "nothing to turn off is not worth a message: %s" % info


def test_asking_for_chamber_heat_on_a_model_without_one_warns_and_continues():
    out, info = _run("Creator5", "M141 S60", has_heater=False)
    assert out == ["FF_FANS CHAMBER_TARGET=60.0"], (
        "the fans still hold the file's chamber temperature on a Creator 5", out)
    assert info and "ignoring TARGET=60.0" in info[0], info


@pytest.mark.parametrize("model", MODELS)
def test_other_heaters_are_untouched(model):
    """The gate must not cost the hotend or the bed anything."""
    out, info = _run(model, "SET_HEATER_TEMPERATURE HEATER=extruder TARGET=220",
                     HAS_HEATER[model])
    assert out == ["SET_HEATER_TEMPERATURE_BASE HEATER=extruder TARGET=220"], out
    assert info == []


@pytest.mark.parametrize("model", MODELS)
def test_the_shipped_config_parses(model):
    cp = _parse(model)
    assert cp.sections(), "%s assembled to nothing -- includes did not resolve" % model


@pytest.mark.parametrize("model", MODELS)
def test_dc24v_rail_follows_every_hotend(model):
    cp = _parse(model)
    section = "heater_fan dc24v_ctl"
    assert cp.has_section(section), "%s has no [%s]" % (model, section)
    assert cp.get(section, "pin").strip() == "eheaterboard:PA3"
    # The Pro ties the rail to its chamber heater too, as the stock app does
    # (heatManager forces it on while the chamber heats); R16, 23/12/2026.
    want = "extruder,extruder1,extruder2,extruder3"
    if HAS_HEATER[model]:
        want += ",chamber_heater"
    assert cp.get(section, "heater").replace(" ", "") == want
    assert cp.getfloat(section, "heater_temp") == 50.0
    assert cp.getfloat(section, "fan_speed") == 1.0
    assert cp.getfloat(section, "shutdown_speed") == 0.0
    assert cp.getfloat(section, "kick_start_time") == 0.0
    assert not cp.has_section("output_pin DC24V_CTL")


def test_the_pro_chamber_heater_runs_at_full_power():
    """Stock caps the element at 0.8. R16 runs it at 1.0 (Jason, 23/12/2026):
    the chamber MPC was calibrated and proven at 1.0, 32 -> 50 C in 7 min 36 s."""
    cp = _parse("Creator5Pro")
    assert cp.getfloat("heater_generic chamber_heater", "max_power") == 1.0


@pytest.mark.parametrize("model", MODELS)
def test_no_output_pin_is_claimed_twice(model):
    cp = _parse(model)
    claims = {}
    for sec in cp.sections():
        if sec.split()[0] in SHARED_SECTION_TYPES:
            continue
        for opt in PIN_OPTS:
            if not cp.has_option(sec, opt):
                continue
            raw = cp.get(sec, opt).split(",")[0].strip()
            pin = raw.lstrip("!^~").strip()
            # A templated or empty value is not a literal claim.
            if not pin or "{" in pin:
                continue
            claims.setdefault(pin, []).append("[%s] %s" % (sec, opt))

    dupes = {p: v for p, v in sorted(claims.items()) if len(v) > 1}
    assert not dupes, "klippy would refuse to start on %s:\n%s" % (
        model,
        "\n".join("  pin %s claimed by %s" % (p, " AND ".join(v))
                  for p, v in dupes.items()),
    )


@pytest.mark.parametrize("model", MODELS)
def test_every_gcode_macro_body_compiles(model):
    # Klipper's own delimiters (gcode_macro.py: Environment('{%','%}','{','}')).
    # A default Environment would read `{rawparams}` as literal text and compile
    # anything, which is a test that cannot fail.
    env = jinja2.Environment("{%", "%}", "{", "}")
    cp = _parse(model)
    broken = []
    for sec in cp.sections():
        if not sec.startswith("gcode_macro ") or not cp.has_option(sec, "gcode"):
            continue
        # No hand-stripping: _parse() already read this with klippy's own
        # inline_comment_prefixes, so the body here is the body Jinja gets.
        src = cp.get(sec, "gcode")
        try:
            env.from_string(src)
        except jinja2.TemplateSyntaxError as exc:
            broken.append("  [%s] line %s: %s" % (sec, exc.lineno, exc.message))
    assert not broken, "macros klippy would reject on %s:\n%s" % (
        model, "\n".join(broken))


@pytest.mark.parametrize("model", MODELS)
def test_the_chamber_heater_fan_matches_the_model(model):
    """The point of the move: the Pro binds the fan to the heater, the plain
    Creator 5 cannot, and neither may leave the section in printer.base.cfg."""
    cp = _parse(model)
    base = (CONFIG / "printer.base.cfg").read_text(encoding="utf-8")
    assert not re.search(r"^\[\w+ chamber_heat_fan\]", base, re.M), (
        "chamber_heat_fan must live in chamber/<model>.cfg, not printer.base.cfg: "
        "a section left in both claims PD12 twice")

    sec = "fan_generic chamber_heat_fan"
    assert sec in cp.sections(), (
        "PD12 is the chamber intake on both models and ff_fans drives it, "
        "so it is a [fan_generic] on both")
    assert cp.get(sec, "pin").strip() == "PD12"
    assert "heater_fan chamber_heat_fan" not in cp.sections(), (
        "a [heater_fan] would fight ff_fans for PD12")
    if model == "Creator5Pro":
        assert float(cp.get(sec, "shutdown_speed")) == 1.0, (
            "heater_fan drove the element's fan to full on an MCU shutdown; "
            "the fan_generic that replaced it must too")


@pytest.mark.parametrize("model", MODELS)
def test_ff_fans_runs_the_four_fans_on_both_models(model):
    """Jason, 19/12/2026: mainboard fan 30% at all times (25% at or under
    45 C) then by temperature,
    chamber fans only to hold the set temperature, 35 C with none set."""
    cp = _parse(model)
    assert "ff_fans" in cp.sections()
    assert float(cp.get("ff_fans", "chamber_fallback")) == 35.0
    assert float(cp.get("ff_fans", "board_min_speed")) == 0.30
    assert float(cp.get("ff_fans", "board_target")) == 50.0
    assert float(cp.get("ff_fans", "board_band")) == 50.0
    assert cp.get("ff_fans", "board_steps").strip() == "45:0.25"
    assert float(cp.get("ff_fans", "board_hysteresis")) == 1.0
    assert cp.get("ff_fans", "board_sensor").strip() == \
        "temperature_sensor mainboard"
    assert cp.get("temperature_sensor mainboard", "sensor_type").strip() == \
        "temperature_mcu"
    for fan in ("chamber_fan", "chamber_cool_fan", "chamber_loop_fan",
                "chamber_heat_fan"):
        assert "fan_generic " + fan in cp.sections(), fan


def test_no_shipped_macro_drives_a_fan_ff_fans_owns():
    """ff_fans ignores SET_FAN_SPEED for its fans, so a macro still sending one
    is dead code that reads as if it worked."""
    owned = ("chamber_fan", "chamber_cool_fan", "chamber_loop_fan",
             "chamber_heat_fan")
    for path in sorted(CONFIG.rglob("*.cfg")):
        text = path.read_text(encoding="utf-8")
        for fan in owned:
            assert not re.search(r"SET_FAN_SPEED\s+FAN=%s\b" % fan, text), (
                "%s still sets %s" % (path.name, fan))
        assert not re.search(r"^\s*M106 P[23]\b", text, re.M), (
            "%s still sends M106 P2/P3" % path.name)


# --------------------------------------------------------------------------
# START_PRINT under AFC.
#
# The file's tool numbers are logical: AFC (ff-afc.cfg) decides which head
# prints a T<n>, and SET_MAP moves that. START_PRINT's own T<n> and M104 T<n>
# go through AFC and follow the map by themselves. The tool-presence gate, the
# calibration gate and the nozzle clean act on HEADS, so START_PRINT has to
# translate -- and a slip there cleans and gates one head while AFC prints
# with another. Rendered with the real template against the status AFC and
# ff_toolchange report, with the lanes and extruder names read out of the
# shipped ff-afc.cfg.
# --------------------------------------------------------------------------

def _afc_lanes(cp):
    return sorted(sec.split(None, 1)[1] for sec in cp.sections()
                  if sec.startswith("AFC_extruder "))


def _render(cp, macro, params, printer):
    """One macro's own lines, one level deep, against `printer` plus every
    gcode_macro's variables as klippy would expose them."""
    full = dict(printer)
    for sec in cp.sections():
        if sec.startswith("gcode_macro "):
            variables = {}
            for opt in cp.options(sec):
                if opt.startswith("variable_"):
                    try:
                        variables[opt[9:]] = ast.literal_eval(cp.get(sec, opt))
                    except (ValueError, SyntaxError):
                        variables[opt[9:]] = cp.get(sec, opt)
            full.setdefault(sec, variables)
    env = jinja2.Environment("{%", "%}", "{", "}")
    info = []
    # Klipper also hands a macro its own variables as bare names.
    own = dict(full.get("gcode_macro " + macro, {}))
    rendered = env.from_string(cp.get("gcode_macro " + macro, "gcode")).render(
        own, params=params, printer=full,
        action_respond_info=lambda m: info.append(m) or "",
        action_raise_error=_raise)
    return [ln.strip() for ln in rendered.splitlines() if ln.strip()], info


def _start_print(params, maps=None, afc=True, prime=None):
    """START_PRINT's own lines for AFC maps `maps`: {lane: ['T<n>', ...]}.
    Unlisted lanes keep the map ff-afc.cfg ships. `prime` sets the
    touchscreen's Prime switch (initial_purge); None keeps the shipped one."""
    cp = _parse("Creator5Pro")
    lanes = _afc_lanes(cp)
    assert lanes, "ff-afc.cfg declares no [AFC_extruder] lanes"
    printer = {"configfile": {"settings": {"heater_bed": {"max_temp": BED_MAX_TEMP}}}}
    if prime is not None:
        printer["gcode_macro _FF_FILAMENT"] = dict(
            _render_vars(cp, "_FF_FILAMENT"), initial_purge=prime)
    if afc:
        printer["AFC"] = {"lanes": lanes}
        for lane in lanes:
            shipped = cp.get("AFC_extruder " + lane, "map").strip()
            printer["AFC_lane " + lane] = {
                "map": (maps or {}).get(lane, [shipped]), "extruder": lane}
    return _render(cp, "START_PRINT", params, printer)


def _line(lines, cmd):
    found = [ln for ln in lines if ln.split()[0] == cmd]
    assert len(found) == 1, "%s: expected one line, got %s" % (cmd, found)
    return found[0]


def test_start_print_with_the_shipped_map_gates_the_files_tools():
    lines, info = _start_print({"TOOL": "0", "TOOLS": "0:220,2:240",
                                "NOZZLE": "220", "BED": "60", "CLEAN": "1"})
    assert _line(lines, "_FF_PREFLIGHT") == "_FF_PREFLIGHT TOOL=0 TOOLS=0,2"
    assert _line(lines, "T0") == "T0"
    assert info == [], info


def test_start_print_gates_the_heads_afc_will_print_with():
    """SET_MAP LANE=e2 MAP=T0 moves T0 to e2: the file's T0 prints on the
    third head, so that is the head that must be docked and calibrated --
    while START_PRINT still asks AFC for T0, which is what makes AFC pick the
    third head."""
    lines, info = _start_print({"TOOL": "0", "TOOLS": "0:220,1:230",
                                "NOZZLE": "220", "BED": "60", "CLEAN": "1"},
                               maps={"e0": [], "e2": ["T0", "T2"]})
    assert _line(lines, "_FF_PREFLIGHT") == "_FF_PREFLIGHT TOOL=2 TOOLS=2,1"
    assert _line(lines, "T0") == "T0"
    # Dock warm, then print temp: both by the FILE's T0, which AFC maps
    # (the dock warm is the first-layer temperature since 22/12/2026).
    assert [ln for ln in lines if ln.startswith("M104")] == \
        ["M104 S220.0 T0", "M104 S220.0 T0"]
    offset = _line(lines, "TOOLCHANGE_SET_PRINT_OFFSET")
    assert "TOOL=" not in offset, (
        "the print offset belongs to the head on the carriage after T0, which "
        "under a map is not tool 0: %s" % offset)
    assert info and "print on heads [2, 1]" in info[0], info


def test_multiple_file_tools_can_map_to_one_head():
    """AFC multiple mapping exposes a list: every T-number in it must resolve
    to the lane's physical head for the preflight gates."""
    lines, info = _start_print(
        {"TOOL": "1", "TOOLS": "1:220,2:220", "NOZZLE": "220", "CLEAN": "1"},
        maps={"e0": [], "e1": ["T1", "T2"], "e2": []})
    assert _line(lines, "_FF_PREFLIGHT") == "_FF_PREFLIGHT TOOL=1 TOOLS=1"
    assert info and "file tools [1, 2] print on heads [1]" in info[0], info


def test_start_print_without_afc_reports_takes_tools_as_heads():
    """Before AFC's PREP has run there is no map to follow."""
    lines, info = _start_print({"TOOL": "1", "TOOLS": "1:230", "NOZZLE": "230"},
                               afc=False)
    assert _line(lines, "_FF_PREFLIGHT") == "_FF_PREFLIGHT TOOL=1 TOOLS=1"
    assert info == [], info


# --------------------------------------------------------------------------
# The contracts the macros rely on in ff-afc.cfg.
# --------------------------------------------------------------------------

def test_afc_multiple_mapping_is_enabled_for_helixscreen():
    cp = _parse("Creator5Pro")
    assert cp.getboolean("AFC", "enable_multiple_mapping")
    end_print = cp.get("gcode_macro END_PRINT", "gcode")
    assert "AFC_RESET_MAPPING RUNOUT=no" in end_print
    assert "RESET_AFC_MAPPING" not in end_print.replace(
        "AFC_RESET_MAPPING", "")


def test_afc_lane_n_is_head_n():
    """START_PRINT, LOAD_FILAMENT and the nozzle clean find a head's lane as
    `AFC_lane e<n>`. A lane named for one head but bound to another's
    extruder would clean, heat and gate the wrong head."""
    cp = _parse("Creator5Pro")
    lanes = _afc_lanes(cp)
    assert lanes == ["e0", "e1", "e2", "e3"], lanes
    for n, lane in enumerate(lanes):
        sec = "AFC_extruder " + lane
        want = "extruder" if n == 0 else "extruder%d" % n
        assert cp.get(sec, "extruder_name").strip() == want, sec
        assert cp.get(sec, "map").strip() == "T%d" % n, sec
        assert cp.get(sec, "u1_park_detector_name").strip() == "T%d" % n, sec


def test_afc_lifts_the_head_over_the_parts_on_the_way_back():
    """With z_hop 0 the new head came back from its dock at print height and
    mowed through the parts on its way to the prime tower (two-colour Benchy,
    23/12/2026: the black Benchy and the tower knocked off). AFC lifts this
    far before the old head leaves and lowers only over the target (Jason:
    2 mm)."""
    for model in MODELS:
        cp = _parse(model)
        assert cp.getfloat("AFC", "z_hop") == 2.0, model


def _afc_material_temps(cp):
    raw = cp.get("AFC", "default_material_temps")
    pairs = [p.strip().split(":") for p in raw.split(",") if p.strip()]
    return [(k.strip(), float(v)) for k, v in pairs]


def test_afc_heats_from_the_same_material_table_as_the_macros():
    cp = _parse("Creator5Pro")
    macro = ast.literal_eval(cp.get("gcode_macro _FF_FILAMENT", "variable_temps"))
    default = float(cp.get("gcode_macro _FF_FILAMENT", "variable_default_temp"))
    afc = _afc_material_temps(cp)
    afc_map = dict(afc)
    assert afc_map.pop("default") == default
    assert {k: float(v) for k, v in macro.items()} == afc_map


def test_afc_material_table_resolves_every_name_to_itself():
    """AFC takes the FIRST entry whose name is a substring of the lane's
    material (AFC._get_default_material_temps). An entry listed after one it
    contains -- PLA-CF after PLA -- would never be reached."""
    cp = _parse("Creator5Pro")
    names = [k for k, _ in _afc_material_temps(cp) if k != "default"]
    for name in names:
        first = next(k for k in names if k.lower() in name.lower())
        assert first == name, "%s resolves to %s in AFC" % (name, first)


def _filament_printer(lane=None, tool=1):
    printer = {
        "ff_toolchange": {"current_tool": -1},
        "pause_resume": {"is_paused": False},
        "configfile": {"settings": {
            ("extruder" if tool == 0 else "extruder%d" % tool):
                {"nozzle_diameter": 0.4}}},
        "tool T%d" % tool: {
            "extruder": "extruder" if tool == 0 else "extruder%d" % tool},
    }
    if lane is not None:
        printer["AFC_lane e%d" % tool] = lane
    return printer


def _prep_temp(lines):
    prep = _line(lines, "_FF_FILAMENT_PREP")
    return float(re.search(r"TEMP=([0-9.]+)", prep).group(1))


@pytest.mark.parametrize("lane,params,want", [
    # AFC's own temperature for the lane (Spoolman's) wins...
    ({"material": "PETG", "extruder_temp": 245}, {}, 245 + 30),
    # ...else the table by the lane's material...
    ({"material": "PETG", "extruder_temp": None}, {}, 240 + 30),
    ({"material": "petg", "extruder_temp": 0}, {}, 240 + 30),
    # ...else default_temp.
    ({"material": "", "extruder_temp": None}, {}, 220 + 30),
    (None, {}, 220 + 30),
    # MATERIAL= and TEMP= on the command override the lane.
    ({"material": "PETG", "extruder_temp": 245}, {"MATERIAL": "ABS"}, 250 + 30),
    ({"material": "PETG", "extruder_temp": 245}, {"TEMP": "200"}, 200 + 30),
])
def test_load_filament_takes_its_temperature_from_the_heads_afc_lane(lane, params, want):
    cp = _parse("Creator5Pro")
    lines, _ = _render(cp, "LOAD_FILAMENT", dict(params, TOOL="1"),
                       _filament_printer(lane))
    assert _prep_temp(lines) == want, lines


@pytest.mark.parametrize("lane,want", [
    ({"material": "PETG", "extruder_temp": None}, 240),
    ({"material": "PETG", "extruder_temp": 250}, 250),
    (None, 210),
])
def test_the_nozzle_clean_falls_back_from_afcs_record_to_the_print(lane, want):
    cp = _parse("Creator5Pro")
    lines, _ = _render(cp, "_FF_NOZZLE_CLEAN", {"TOOLS": "1", "TEMP": "210"},
                       _filament_printer(lane))
    assert _prep_temp(lines) == want, lines


def test_every_afc_head_waits_for_its_temperature_before_the_restore():
    """AFC restores the print position as soon as the grab returns, so the
    grab is _FF_AFC_SELECT: it selects the head, then waits for the target
    the file already set, on that head's own heater."""
    cp = _parse("Creator5Pro")
    for n, lane in enumerate(_afc_lanes(cp)):
        sec = "AFC_extruder " + lane
        assert cp.get(sec, "custom_tool_swap").strip() == \
            "_FF_AFC_SELECT TOOL=%d" % n, sec


@pytest.mark.parametrize("tool,heater", [
    (0, "extruder"), (1, "extruder1"), (3, "extruder3")])
def test_the_afc_grab_waits_just_under_the_heads_target(tool, heater):
    cp = _parse("Creator5Pro")
    lines, _ = _render(cp, "_FF_AFC_SELECT", {"TOOL": str(tool)},
                       {heater: {"target": 245.0}})
    assert lines == ["SELECT_TOOL T=%d" % tool,
                     "TEMPERATURE_WAIT SENSOR=%s MINIMUM=243.0" % heater]


def test_the_afc_grab_does_not_wait_for_a_head_with_no_target():
    cp = _parse("Creator5Pro")
    lines, _ = _render(cp, "_FF_AFC_SELECT", {"TOOL": "2"},
                       {"extruder2": {"target": 0.0}})
    assert lines == ["SELECT_TOOL T=2"]


def test_afc_moves_back_at_travel_speed_within_the_limits():
    """AFC's restore after every change runs at resume_speed/resume_z_speed,
    25 mm/s unless set -- a visible crawl back to the print on every
    toolchange. Set, and inside what [printer] allows."""
    cp = _parse("Creator5Pro")
    xy = cp.getfloat("AFC", "resume_speed")
    z = cp.getfloat("AFC", "resume_z_speed")
    assert 25 < xy <= cp.getfloat("printer", "max_velocity"), xy
    assert 0 < z <= cp.getfloat("printer", "max_z_velocity"), z


# --------------------------------------------------------------------------
# Print start: heating, deferred mesh, adaptive mesh.
# --------------------------------------------------------------------------

def _commands(out):
    """What klippy would see: comment text gone, blank lines gone."""
    lines = (line.split(";", 1)[0].strip() for line in out)
    return [line for line in lines if line]


def _idle_file():
    return {"ff_toolchange": {
        "calibrated_tools": [0, 1, 2, 3], "docked_tools": [0, 1, 2, 3],
        "current_tool": -1, "station_z": 1.0, "print_offset_ready": True,
        "state_ok": True, "state_reason": ""},
        # START_PRINT runs from the file, so the print is already printing.
        "print_stats": {"state": "printing"}}


@pytest.mark.parametrize("model", MODELS)
def test_the_bed_starts_heating_before_the_first_homing(model):
    out, _ = _run(model, "START_PRINT BED=60 TOOL=0 NOZZLE=220 CLEAN=0",
                  has_heater=model == "Creator5Pro", extra=_idle_file())
    out = _commands(out)

    # ff-legacy.cfg's G28 wrapper docks a mounted tool and calls G28.1.
    assert out.index("M140 S62.0") < out.index("G28.1")


@pytest.mark.parametrize("model", MODELS)
def test_start_print_without_defer_still_meshes_and_grabs_the_first_tool(model):
    out, _ = _run(model, "START_PRINT BED=60 TOOL=2 NOZZLE=220 CLEAN=0",
                  has_heater=model == "Creator5Pro", extra=_idle_file())
    out = _commands(out)

    assert "BED_MESH_PROFILE LOAD=MESH_DATA" in out
    # One home: the bed heats on its way up, so there is no Z re-home.
    assert out.index("G28.1") < out.index("BED_MESH_PROFILE LOAD=MESH_DATA")
    assert "G28.1 Z" not in out
    assert out.index("BED_MESH_PROFILE LOAD=MESH_DATA") < out.index("T2")
    assert ("TOOLCHANGE_SET_PRINT_OFFSET NOZZLE=220.0 BED=60.0 LAYER=0.0"
            in out)


@pytest.mark.parametrize("model", MODELS)
def test_a_deferred_start_leaves_the_mesh_and_the_grab_to_the_file(model):
    out, _ = _run(model,
                  "START_PRINT BED=60 TOOL=2 NOZZLE=220 CLEAN=0 DEFER_MESH=1",
                  has_heater=model == "Creator5Pro", extra=_idle_file())
    out = _commands(out)

    assert "TEMPERATURE_WAIT SENSOR=heater_bed MINIMUM=60.0" in out
    assert "M190 S60.0" not in out
    for left_to_the_file in ("G28.1 Z", "T2", "BED_MESH_PROFILE LOAD=MESH_DATA",
                             "BED_MESH_CALIBRATE", "G1 Z10 F1200"):
        assert left_to_the_file not in out
    assert not any(c.startswith("TOOLCHANGE_SET_PRINT_OFFSET") for c in out)


@pytest.mark.parametrize("model", MODELS)
def test_defer_mesh_is_passed_on_only_when_the_variable_asks_for_it(model):
    cp = _parse(model)
    macro = cp.get("gcode_macro FF_BEFORE_PRINT_START", "gcode")

    assert cp.get("gcode_macro FF_BEFORE_PRINT_START",
                  "variable_defer_mesh").strip() == "0"
    assert "{% if me.defer_mesh %} DEFER_MESH=1{% endif %}" in macro


@pytest.mark.parametrize("model", MODELS)
def test_the_adaptive_mesh_probes_then_grabs_the_first_tool(model):
    out, _ = _run(model,
                  "ADAPTIVE_MESH TOOL=1 NOZZLE=230 BED=60 LAYER=0.2",
                  has_heater=model == "Creator5Pro", extra=_idle_file())
    out = _commands(out)
    probe = "BED_MESH_CALIBRATE ADAPTIVE=1 ADAPTIVE_MARGIN=16.0"

    assert out[:4] == ["TOOLCHANGE_SET_PRINT_OFFSET CLEAR=1", "TOOLCHANGE_PARK",
                       "G28.1 Z", "BED_MESH_CLEAR"]
    assert out.index(probe) < out.index("T1")
    assert out[-3:] == [
        "M104 S230.0 T1", "T1",
        "TOOLCHANGE_SET_PRINT_OFFSET NOZZLE=230.0 BED=60.0 LAYER=0.2"]


@pytest.mark.parametrize("model", MODELS)
def test_the_toggle_chooses_between_a_new_mesh_and_the_saved_one(model):
    gcode = _parse(model).get("gcode_macro ADAPTIVE_MESH", "gcode")
    env = jinja2.Environment("{%", "%}", "{", "}")

    def render(enabled):
        return _commands(env.from_string(gcode).render(
            params={}, printer={
                "gcode_macro ADAPTIVE_MESH_TOGGLE": {"enabled": enabled}},
            action_respond_info=lambda m: "",
            action_raise_error=_raise).splitlines())

    saved, probed = render(0), render(1)
    assert "BED_MESH_PROFILE LOAD=MESH_DATA" in saved
    assert not any(c.startswith("BED_MESH_CALIBRATE") for c in saved)
    assert any(c.startswith("BED_MESH_CALIBRATE ADAPTIVE=1") for c in probed)
    assert "BED_MESH_PROFILE LOAD=MESH_DATA" not in probed


@pytest.mark.parametrize("model", MODELS)
def test_the_toggle_flips_and_validates(model):
    flipped, _ = _run(model, "ADAPTIVE_MESH_TOGGLE", has_heater=False)
    off, info = _run(model, "ADAPTIVE_MESH_TOGGLE ENABLE=0", has_heater=False)
    disable = ("SET_GCODE_VARIABLE MACRO=ADAPTIVE_MESH_TOGGLE "
               "VARIABLE=enabled VALUE=0")

    assert _commands(flipped) == [disable]
    assert _commands(off) == [disable]
    assert any("DISABLED" in m for m in info)
    with pytest.raises(AssertionError, match="ENABLE must be 0 or 1"):
        _run(model, "ADAPTIVE_MESH_TOGGLE ENABLE=2", has_heater=False)


@pytest.mark.parametrize("model", MODELS)
def test_the_prime_tower_is_defined_from_the_files_measured_outline(model):
    tower = {
        "prime_tower_x": 16.4744, "prime_tower_y": 221.74,
        "prime_tower_width": 28.0, "prime_tower_depth": 27.0,
        "prime_tower_brim": 2.2, "prime_tower_rotation": 0.0,
        "prime_tower_center_x": 23.645, "prime_tower_center_y": 209.136,
        "prime_tower_core_min_x": None,
        "prime_tower_outer_min_x": 7.413, "prime_tower_outer_max_x": 39.877,
        "prime_tower_outer_min_y": 193.394, "prime_tower_outer_max_y": 224.878,
    }
    out, info = _run(
        model, "DEFINE_PRIME_TOWER_OBJECT X=999 Y=999 WIDTH=10",
        has_heater=False, extra={"ff_print": tower})

    assert _commands(out) == [
        "EXCLUDE_OBJECT_DEFINE NAME=PRIME_TOWER CENTER=23.645,209.136 "
        "POLYGON=[[6.413,192.394],[40.877,192.394],[40.877,225.878],"
        "[6.413,225.878],[6.413,192.394]]"]
    assert any("replacing the start G-code's 999.000,999.000" in m
               for m in info)


@pytest.mark.parametrize("model", MODELS)
def test_a_tower_without_a_measured_outline_is_boxed_at_any_rotation(model):
    blank = {key: None for key in (
        "prime_tower_x", "prime_tower_y", "prime_tower_width",
        "prime_tower_depth", "prime_tower_brim", "prime_tower_rotation",
        "prime_tower_center_x", "prime_tower_center_y",
        "prime_tower_core_min_x", "prime_tower_outer_min_x")}
    out, _ = _run(
        model, "DEFINE_PRIME_TOWER_OBJECT X=100 Y=200 WIDTH=20 DEPTH=10 BRIM=2",
        has_heater=False, extra={"ff_print": blank})

    # Centre (110, 205); half extents 10+2+1 and 5+2+1; r = sqrt(2) * 13.
    (command,) = _commands(out)
    assert command.startswith(
        "EXCLUDE_OBJECT_DEFINE NAME=PRIME_TOWER CENTER=110.0,205.0 POLYGON=")
    assert "[[91.615" in command and "128.384" in command


# --------------------------------------------------------------------------
# Door pause (ff-door.cfg): the lid and front door switches read PRESSED when
# shut and RELEASED when opened, so an opening is release_gcode. It pauses
# only a running print with the chamber heater targeted.
# --------------------------------------------------------------------------

def _door(state="printing", paused=False, chamber_target=60.0, door_pause=None,
          model="Creator5Pro", door="lid"):
    cp = _parse(model)
    printer = {"print_stats": {"state": state},
               "pause_resume": {"is_paused": paused}}
    if HAS_HEATER[model]:
        printer["heater_generic chamber_heater"] = {
            "temperature": 55.0, "target": chamber_target}
    if door_pause is not None:
        printer["gcode_macro _FF_DOOR_CFG"] = {"door_pause": door_pause}
    return _render(cp, "_FF_DOOR_OPENED", {"DOOR": door}, printer)


@pytest.mark.parametrize("model", MODELS)
def test_opening_either_door_runs_the_door_macro(model):
    cp = _parse(model)
    for section, door, pin in (("gcode_button topDoor", "lid", "!eheaterboard:PC2"),
                               ("gcode_button frontDoor", "door", "!PE0")):
        assert cp.get(section, "release_gcode").strip() == "_FF_DOOR_OPENED DOOR=" + door
        assert cp.get(section, "pin").strip() == pin


@pytest.mark.parametrize("door,what", [("lid", "lid"), ("door", "front door")])
def test_an_opened_door_pauses_a_heated_print_and_says_so(door, what):
    lines, info = _door(door=door)
    assert lines[0] == "PAUSE"
    assert lines[1] == "M117 Paused: %s opened" % what
    assert lines[2] == '_FF_DOOR_PROMPT WHAT="%s"' % what
    assert any("Close it, then RESUME" in m for m in info)


@pytest.mark.parametrize("kwargs", [
    {"chamber_target": 0.0},
    {"state": "standby"},
    {"paused": True},
    {"door_pause": 0},
    {"model": "Creator5"},
], ids=["chamber-off", "no-print", "already-paused", "switched-off", "plain-creator5"])
def test_an_opened_door_does_not_pause_otherwise(kwargs):
    lines, info = _door(**kwargs)
    assert "PAUSE" not in lines
    assert len(info) == 1


def test_the_door_prompt_is_a_dialog_whose_button_closes_it():
    cp = _parse("Creator5Pro")
    lines, info = _render(cp, "_FF_DOOR_PROMPT", {"WHAT": "lid"}, {})
    assert lines == []
    assert [m.split()[0] for m in info] == [
        "action:prompt_begin", "action:prompt_text",
        "action:prompt_footer_button", "action:prompt_show"]
    assert "The lid was opened" in info[1]
    label, gcode, style = info[2].split(" ", 1)[1].split("|")
    assert (label, style) == ("Close", "primary")
    _, closed = _render(cp, gcode, {}, {})
    assert closed == ["action:prompt_end"]


# --------------------------------------------------------------------------
# PAUSE parks over the purge chute when it is safe, and RESUME purges there
# before crossing back to the print at the parked height.
# --------------------------------------------------------------------------

def _pause_printer(x=120.0, y=100.0, z=5.0, tool=1, state_ok=True,
                   by_object=False, max_z=34.02, homed="xyz", z_origin=0.0):
    return {
        "pause_resume": {"is_paused": False},
        "extruder": {"target": 0.0}, "extruder1": {"target": 230.0},
        "extruder2": {"target": 0.0}, "extruder3": {"target": 0.0},
        "gcode_move": {"gcode_position": {"x": x, "y": y, "z": z},
                       "homing_origin": {"z": z_origin}},
        "toolhead": {"homed_axes": homed, "extruder": "extruder1",
                     "axis_maximum": {"z": 260.0}},
        "ff_toolchange": {"current_tool": tool, "state_ok": state_ok,
                          "state_reason": "" if state_ok else "head lost"},
        "ff_print": {"by_object": by_object, "max_z": max_z},
        "extruder1": {"target": 230.0, "can_extrude": True},
    }


def _moves(lines):
    return [ln for ln in lines if ln.startswith("G1 ")]


def test_pause_turns_the_heads_off_then_parks_over_the_chute():
    cp = _parse("Creator5Pro")
    lines, info = _render(cp, "PAUSE", {}, _pause_printer())
    off = lines.index("SET_HEATER_TEMPERATURE HEATER=extruder3 TARGET=0")
    lift = lines.index("G1 Z15.000 F500")
    assert off < lift
    # T1's chute nudge is (-2, 0): X to the corridor, Y, then into the chute.
    assert _moves(lines)[-3:] == ["G1 X250.0 F12000", "G1 Y254.0 F24000",
                                  "G1 X273.0 F2400"]
    assert lines.index("G1 X250.0 F12000") > lift
    assert "SET_GCODE_VARIABLE MACRO=PAUSE VARIABLE=parked VALUE=1" in lines
    assert "SET_GCODE_VARIABLE MACRO=PAUSE VARIABLE=x VALUE=120.0" in lines
    assert "SET_GCODE_VARIABLE MACRO=PAUSE VARIABLE=z VALUE=5.0" in lines
    assert info == ["Paused at the purge chute"]


def test_pause_in_a_print_by_object_clears_the_tallest_object():
    cp = _parse("Creator5Pro")
    lines, info = _render(cp, "PAUSE", {},
                          _pause_printer(z=5.0, by_object=True, max_z=40.0))
    assert "G1 Z50.000 F500" in lines
    assert info == ["Paused at the purge chute"]


def test_pause_stays_below_the_z_limit_in_the_tool_frame():
    cp = _parse("Creator5Pro")
    lines, info = _render(cp, "PAUSE", {},
                          _pause_printer(z=200.0, z_origin=3.2))
    assert "G1 Z210.000 F500" in lines
    lines, info = _render(cp, "PAUSE", {},
                          _pause_printer(z=250.0, z_origin=3.2))
    assert "G1 Z255.800 F500" in lines
    assert info == ["Paused at the purge chute"]
    # Under 2 mm of room left: lowered as far as it goes, but no XY trip.
    lines, info = _render(cp, "PAUSE", {},
                          _pause_printer(z=254.5, z_origin=3.2))
    assert "G1 Z255.800 F500" in lines
    assert info == ["Paused in place: too tall to clear"]


@pytest.mark.parametrize("kwargs,why", [
    ({"by_object": None}, "print order unknown"),
    ({"by_object": True, "max_z": None}, "tallest object unknown"),
    ({"x": 260.0}, "head is beside the docks"),
    ({"tool": -1}, "no tool mounted"),
    ({"state_ok": False}, "toolchanger: head lost"),
    ({"homed": "z"}, "not homed"),
], ids=["order-unknown", "height-unknown", "beside-docks", "no-tool",
        "toolchanger", "not-homed"])
def test_pause_stays_in_place_when_parking_is_not_safe(kwargs, why):
    cp = _parse("Creator5Pro")
    lines, info = _render(cp, "PAUSE", {}, _pause_printer(**kwargs))
    assert not [m for m in _moves(lines) if " X" in m or " Y" in m]
    assert "SET_GCODE_VARIABLE MACRO=PAUSE VARIABLE=parked VALUE=1" not in lines
    assert info == ["Paused in place: " + why]


def test_pause_parking_can_be_switched_off():
    cp = _parse("Creator5Pro")
    printer = _pause_printer()
    printer["gcode_macro PAUSE"] = dict(_render_vars(cp, "PAUSE"), park=0)
    lines, info = _render(cp, "PAUSE", {}, printer)
    assert info == ["Paused in place: parking is off"]


def _render_vars(cp, macro):
    variables = {}
    for opt in cp.options("gcode_macro " + macro):
        if opt.startswith("variable_"):
            try:
                variables[opt[9:]] = ast.literal_eval(cp.get("gcode_macro " + macro, opt))
            except (ValueError, SyntaxError):
                variables[opt[9:]] = cp.get("gcode_macro " + macro, opt)
    return variables


def _resume(x=273.0, y=254.0, parked=1, t1=230.0, retracted=3.0,
            prime_tower=False):
    cp = _parse("Creator5Pro")
    printer = _pause_printer(x=x, y=y, z=15.0)
    printer["pause_resume"] = {"is_paused": True}
    printer["ff_print"]["prime_tower"] = prime_tower
    printer["gcode_macro PAUSE"] = dict(
        _render_vars(cp, "PAUSE"), t1=t1, retracted=retracted, parked=parked,
        x=120.0, y=100.0, z=5.0)
    return _render(cp, "RESUME", {}, printer)


def _extrusions(lines):
    return [ln for ln in lines if ln.startswith("G1 E")]


def test_resume_without_a_tower_gives_the_park_back_at_the_part():
    lines, _ = _resume()
    # Nothing comes out at the chute: one 3 mm push, after the trip back and
    # the drop onto the print, the way the slicer primes a parked head.
    assert _extrusions(lines) == ["G1 E3.0 F1800"]
    order = ["TEMPERATURE_WAIT SENSOR=extruder1 MINIMUM=230.0",
             "G1 X250.0 F2400", "G1 Y150 F6000", "G1 X120.0 Y100.0 F12000",
             "G1 Z5.0 F500", "G1 E3.0 F1800", "BASE_RESUME"]
    assert [lines.index(step) for step in order] == sorted(
        lines.index(step) for step in order)
    assert lines[-1] == "BASE_RESUME"


def test_resume_without_a_tower_paused_in_place_drops_then_pushes():
    lines, _ = _resume(x=120.0, y=100.0, parked=0)
    assert not [m for m in _moves(lines) if " X" in m or " Y" in m]
    assert lines.index("G1 Z5.0 F500") < lines.index("G1 E3.0 F1800")
    assert lines[-1] == "BASE_RESUME"


@pytest.mark.parametrize("prime_tower", [True, None], ids=["tower", "unknown"])
def test_resume_with_a_tower_gives_the_park_back_as_before(prime_tower):
    lines, _ = _resume(prime_tower=prime_tower)
    assert _extrusions(lines) == ["G1 E3.0 F1800"]
    assert lines.index("G1 E3.0 F1800") < lines.index("G1 X250.0 F2400")
    assert "G1 Z5.0 F500" not in lines
    assert lines[-1] == "BASE_RESUME"


def test_resume_never_extrudes_with_a_cold_head():
    lines, _ = _resume(t1=0.0)
    assert not _extrusions(lines)
    assert "G1 X120.0 Y100.0 F12000" in lines


# --------------------------------------------------------------------------
# RESUME heats the mounted head alone and waits for it; the parked heads come
# back one at a time after the print is running (_ff_resume_reheat), never
# all four at once on the power supply.
# --------------------------------------------------------------------------

def _resume_temps(t0=0.0, t1=230.0, t2=0.0, t3=0.0, tool=1, extruder="extruder1"):
    cp = _parse("Creator5Pro")
    printer = _pause_printer(x=120.0, y=100.0, z=15.0, tool=tool)
    printer["toolhead"]["extruder"] = extruder
    printer["pause_resume"] = {"is_paused": True}
    printer["ff_print"]["prime_tower"] = True
    printer["gcode_macro PAUSE"] = dict(
        _render_vars(cp, "PAUSE"), t0=t0, t1=t1, t2=t2, t3=t3, retracted=3.0,
        parked=0, x=120.0, y=100.0, z=5.0)
    return _render(cp, "RESUME", {}, printer)


def test_resume_heats_only_the_mounted_head_then_queues_the_rest():
    lines, _ = _resume_temps(t0=215.0, t1=230.0, t3=205.0)
    heats = [ln for ln in lines if ln.startswith("SET_HEATER_TEMPERATURE")]
    waits = [ln for ln in lines if ln.startswith("TEMPERATURE_WAIT")]
    assert heats == ["SET_HEATER_TEMPERATURE HEATER=extruder1 TARGET=230.0"]
    assert waits == ["TEMPERATURE_WAIT SENSOR=extruder1 MINIMUM=230.0"]
    queue = ("SET_GCODE_VARIABLE MACRO=_FF_RESUME_REHEAT VARIABLE=queue "
             "VALUE=\"[['extruder', 215.0], ['extruder3', 205.0]]\"")
    assert queue in lines
    start = "UPDATE_DELAYED_GCODE ID=_ff_resume_reheat DURATION=1"
    assert lines.index(queue) < lines.index(start) < lines.index("BASE_RESUME")
    assert lines[-1] == "BASE_RESUME"


def test_resume_with_only_the_mounted_head_hot_queues_nothing():
    lines, _ = _resume_temps(t1=230.0)
    assert ("SET_GCODE_VARIABLE MACRO=_FF_RESUME_REHEAT VARIABLE=queue "
            "VALUE=\"[]\"") in lines
    assert not [ln for ln in lines if ln.startswith("UPDATE_DELAYED_GCODE")]


def test_resume_with_no_head_mounted_waits_for_none_and_queues_all():
    lines, _ = _resume_temps(t0=215.0, t1=230.0, tool=-1)
    assert not [ln for ln in lines if ln.startswith(("SET_HEATER", "TEMPERATURE_WAIT"))]
    assert ("SET_GCODE_VARIABLE MACRO=_FF_RESUME_REHEAT VARIABLE=queue "
            "VALUE=\"[['extruder', 215.0], ['extruder1', 230.0]]\"") in lines


def _reheat_tick(queue, started, heater_state, state="printing"):
    """One run of [delayed_gcode _ff_resume_reheat]."""
    cp = _parse("Creator5Pro")
    printer = {"print_stats": {"state": state}}
    for name in ("extruder", "extruder1", "extruder2", "extruder3"):
        printer[name] = {"target": 0.0, "temperature": 25.0}
    printer.update(heater_state)
    printer["gcode_macro _FF_RESUME_REHEAT"] = {"queue": queue, "started": started}
    env = jinja2.Environment("{%", "%}", "{", "}")
    out = env.from_string(cp.get("delayed_gcode _ff_resume_reheat", "gcode")).render(
        printer=printer)
    return [ln.strip() for ln in out.splitlines()
            if ln.strip() and not ln.strip().startswith(";")]


Q = [["extruder", 215.0], ["extruder3", 205.0]]
AGAIN = "UPDATE_DELAYED_GCODE ID=_ff_resume_reheat DURATION=1"


def test_reheat_starts_the_first_parked_head_only():
    lines = _reheat_tick(Q, 0, {})
    assert lines == ["SET_HEATER_TEMPERATURE HEATER=extruder TARGET=215.0",
                     "SET_GCODE_VARIABLE MACRO=_FF_RESUME_REHEAT VARIABLE=started VALUE=1",
                     AGAIN]


def test_reheat_waits_while_the_head_is_still_heating():
    lines = _reheat_tick(Q, 1, {"extruder": {"target": 215.0, "temperature": 150.0}})
    assert lines == [AGAIN]


def test_reheat_moves_on_when_the_head_is_there():
    lines = _reheat_tick(Q, 1, {"extruder": {"target": 215.0, "temperature": 213.5}})
    assert lines == [
        "SET_GCODE_VARIABLE MACRO=_FF_RESUME_REHEAT VARIABLE=queue "
        "VALUE=\"[['extruder3', 205.0]]\"",
        "SET_GCODE_VARIABLE MACRO=_FF_RESUME_REHEAT VARIABLE=started VALUE=0",
        AGAIN]


def test_reheat_leaves_a_head_the_print_has_set_alone():
    # The slicer's M104 T<n> got there first: not overwritten, and on to the next.
    lines = _reheat_tick(Q, 0, {"extruder": {"target": 220.0, "temperature": 100.0}})
    assert not [ln for ln in lines if ln.startswith("SET_HEATER_TEMPERATURE")]
    lines = _reheat_tick(Q, 1, {"extruder": {"target": 220.0, "temperature": 100.0}})
    assert "VALUE=\"[['extruder3', 205.0]]\"" in lines[0]


@pytest.mark.parametrize("state", ["paused", "cancelled", "complete", "standby"])
def test_reheat_stops_when_the_print_is_not_running(state):
    lines = _reheat_tick(Q, 0, {}, state=state)
    assert lines == ["_FF_RESUME_REHEAT"]


def test_reheat_does_nothing_with_an_empty_queue():
    assert _reheat_tick([], 0, {}) == []


def test_pause_keeps_the_temperature_owed_to_a_head_still_waiting():
    cp = _parse("Creator5Pro")
    printer = _pause_printer()
    printer["gcode_macro _FF_RESUME_REHEAT"] = {"queue": [["extruder3", 205.0]], "started": 0}
    lines, _ = _render(cp, "PAUSE", {}, printer)
    assert "SET_GCODE_VARIABLE MACRO=PAUSE VARIABLE=t3 VALUE=205.0" in lines
    assert "SET_GCODE_VARIABLE MACRO=PAUSE VARIABLE=t1 VALUE=230.0" in lines
    assert "SET_GCODE_VARIABLE MACRO=PAUSE VARIABLE=t0 VALUE=0.0" in lines
    assert lines.index("_FF_RESUME_REHEAT") < lines.index("BASE_PAUSE")


def test_a_change_to_a_head_still_waiting_heats_it_before_printing():
    cp = _parse("Creator5Pro")
    printer = {"extruder3": {"target": 0.0},
               "gcode_macro _FF_RESUME_REHEAT": {"queue": [["extruder3", 205.0]], "started": 0}}
    lines, _ = _render(cp, "_FF_AFC_SELECT", {"TOOL": "3"}, printer)
    assert lines == ["SET_HEATER_TEMPERATURE HEATER=extruder3 TARGET=205.0",
                     "SELECT_TOOL T=3",
                     "TEMPERATURE_WAIT SENSOR=extruder3 MINIMUM=203.0"]
    # A target the file set itself is used as before.
    printer["extruder3"] = {"target": 210.0}
    lines, _ = _render(cp, "_FF_AFC_SELECT", {"TOOL": "3"}, printer)
    assert lines == ["SELECT_TOOL T=3", "TEMPERATURE_WAIT SENSOR=extruder3 MINIMUM=208.0"]


# --------------------------------------------------------------------------
# Homing parks out of the way. X/Y home at 0,0 -- the front, by the door --
# and Jason wants the empty carriage at the back-left corner afterwards, the
# spot END_PRINT already parks it. The firmware's own mid-job homes opt out.
# --------------------------------------------------------------------------

def _home(raw, tool=-1, state_ok=True, state="standby", homed="xyz"):
    cp = _parse("Creator5Pro")
    env = jinja2.Environment("{%", "%}", "{", "}")
    printer = {"ff_toolchange": {"current_tool": tool, "state_ok": state_ok,
                                 "state_reason": "test"},
               "print_stats": {"state": state},
               "toolhead": {"homed_axes": homed}}
    out = env.from_string(cp.get("gcode_macro G28", "gcode")).render(
        _render_vars(cp, "G28"), rawparams=raw, params={}, printer=printer,
        action_respond_info=lambda m: "", action_raise_error=_raise)
    return [ln.split(";")[0].strip() for ln in out.splitlines()
            if ln.split(";")[0].strip()]


PARK = "G1 X0 Y256 F9000"


@pytest.mark.parametrize("raw", ["", "X Y", "X", "Y", "x y"])
def test_a_home_with_x_or_y_ends_at_the_back_left_corner(raw):
    lines = _home(raw)
    assert lines[-2:] == [PARK, "RESTORE_GCODE_STATE NAME=_ff_home_park"]
    homed = [i for i, ln in enumerate(lines) if ln.startswith("G28.1")]
    assert homed and homed[-1] < lines.index(PARK)


def test_a_z_only_home_does_not_park():
    lines = _home("Z")
    assert lines == ["G28.1 Z"]


def test_nopark_homes_without_parking_and_is_not_passed_on():
    assert _home("X Y NOPARK=1") == ["G28.1 X Y"]
    assert _home("NOPARK=1") == ["G28.1"]


def test_an_xy_home_with_a_head_on_does_not_park():
    # END_PRINT docks before parking; a head on the carriage stays put.
    assert _home("X Y", tool=2) == ["G28.1 X Y"]


def test_a_full_home_with_a_head_on_docks_then_parks_last():
    lines = _home("", tool=1)
    assert lines.index("G28.1 X Y") < lines.index("TOOLCHANGE_PARK") \
        < lines.index("G28.1 Z") < lines.index(PARK)


def test_a_refused_z_home_never_parks():
    with pytest.raises(Exception):
        _home("", state_ok=False)


def test_the_home_park_is_the_end_print_park():
    end = (CONFIG / "ff-print-macros.cfg").read_text(encoding="utf-8")
    assert "G1 X0 Y256 F9000" in end
    v = _render_vars(_parse("Creator5Pro"), "G28")
    assert (v["park_x"], v["park_y"]) == (0, 256)


def test_the_firmwares_own_homes_opt_out_of_the_park():
    extras = ROOT / "pkgs" / "klipper" / "payload" / "klipper" / "klippy" / "extras"
    bad = []
    for f in extras.glob("*.py"):
        for n, ln in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if "_run('G28" in ln and "NOPARK=1" not in ln:
                bad.append("%s:%d %s" % (f.name, n, ln.strip()))
    assert not bad, "mid-job homes that would wander to the corner:\n" + "\n".join(bad)


BED_DOWN = "G1 Z180 F1800"


def test_a_home_after_a_cancel_drops_the_bed_to_clean():
    lines = _home("", state="cancelled")
    assert lines.index(BED_DOWN) < lines.index(PARK)       # bed first, then XY
    assert lines.index("G28.1") < lines.index(BED_DOWN)


def test_start_prints_own_home_leaves_the_bed_alone():
    lines = _home("", state="printing")
    assert BED_DOWN not in lines and PARK in lines


def test_an_xy_home_drops_the_bed_only_if_z_is_already_homed():
    assert BED_DOWN in _home("X Y", homed="xyz")
    assert BED_DOWN not in _home("X Y", homed="")


def test_the_bed_drop_is_end_prints_presentation_height():
    end = (CONFIG / "ff-print-macros.cfg").read_text(encoding="utf-8")
    assert "G1 Z180 F1800" in end
    assert _render_vars(_parse("Creator5Pro"), "G28")["park_z"] == 180


def test_macros_that_home_and_move_on_opt_out():
    # ff-print-macros.cfg too: START_PRINT homes before the file starts,
    # when print_stats still reads standby.
    for f in ("ff-filament.cfg", "ff-toolchange.cfg", "ff-print-macros.cfg"):
        for ln in (CONFIG / f).read_text(encoding="utf-8").splitlines():
            code = ln.split(";")[0].strip()
            if code == "G28":
                raise AssertionError("%s: a bare G28 inside a macro would"
                                     " drop the bed to 180: %s" % (f, ln))


def _end_print(z, max_z, state="complete", by_object=False, z_origin=0.0):
    """END_PRINT's own lines with the head at gcode Z `z` and the file's
    `; max_z_height:` at `max_z`."""
    cp = _parse("Creator5Pro")
    printer = _pause_printer(z=z, max_z=max_z, by_object=by_object,
                             z_origin=z_origin)
    printer["toolhead"] = dict(printer["toolhead"], axis_maximum={"z": 270.0},
                               position={"z": z + z_origin})
    printer["print_stats"] = {"state": state}
    lines, _ = _render(cp, "END_PRINT", {"STATE": state}, printer)
    return [m for m in _moves(lines) if m.startswith("G1 Z")]


def test_a_print_taller_than_180_ends_with_the_bed_10mm_below_its_top():
    # 2026-12-20, Jason's 199.9 mm trophy: the C5 Pro end G-code's G1 Z180
    # raised the bed 20 mm, END_PRINT left it there and docked the head
    # through the top of the print. Jason: "if heigher then 180 lower 10mm
    # at end of print."
    assert _end_print(z=180.0, max_z=199.9) == ["G1 Z209.900 F1800"]
    assert _end_print(z=209.9, max_z=199.9) == ["G1 Z219.900 F1800"]
    assert _end_print(z=180.0, max_z=180.0) == ["G1 Z190.000 F1800"]


def test_a_tall_print_never_drives_the_bed_past_the_apps_lowest_park():
    assert _end_print(z=250.0, max_z=250.0) == ["G1 Z256.800 F1800"]
    assert _end_print(z=250.0, max_z=250.0, z_origin=15.0) == \
        ["G1 Z254.000 F1800"]


def test_a_cancel_low_down_keeps_the_presentation_drop():
    # Only what was printed counts: a cancel at 50 mm of a 200 mm file
    # printed nothing above 50 mm.
    assert _end_print(z=50.0, max_z=199.9, state="cancelled") == \
        ["G1 Z150 F1800"]
    assert _end_print(z=120.0, max_z=60.0) == ["G1 Z180 F1800"]


def test_a_cancelled_print_by_object_clears_its_tallest_object():
    # By object, a finished object can stand taller than the head is now.
    assert _end_print(z=50.0, max_z=199.9, state="cancelled",
                      by_object=True) == ["G1 Z209.900 F1800"]


def test_start_prints_home_never_drops_the_bed():
    # 2026-12-17: START_PRINT's G28 ran before the file started, read as a
    # home from the screen, and dropped the bed to 180 under a hot head.
    out, _ = _run("Creator5Pro", "START_PRINT BED=60 TOOL=0 NOZZLE=220 CLEAN=0",
                  has_heater=True, extra=dict(_idle_file(),
                                              print_stats={"state": "standby"}))
    assert not any("Z180" in ln for ln in _commands(out))


# --------------------------------------------------------------------------
# Print start in Jason's order: bed heating and the first head warming in
# its dock, one home, mesh, one pickup, then the file's own prime line.
# --------------------------------------------------------------------------

def _start(params, prime=None):
    lines, _ = _start_print(dict({"TOOL": "0", "TOOLS": "0:220,2:240",
                                  "NOZZLE": "220", "BED": "60"}, **params),
                            prime=prime)
    return lines


def _cleans(params, prime=None):
    """Prime on = the one 3 mm purge, _FF_START_PRIME."""
    return any(ln.startswith("_FF_START_PRIME") for ln in _start(params, prime))


def test_print_start_does_no_prime_by_default():
    assert not _cleans({})


def test_prime_never_runs_flashforges_old_clean():
    # Jason, 18/12/2026, after the old clean ran on a test print: "it should
    # just go prime the 3 mil, come back, do the line and start printing ...
    # not go back to the old ways". The old clean heated, purged, wiped,
    # cooled to 130, docked the head and picked it up again.
    for params, prime in (({}, 1), ({"CLEAN": "1"}, 0), ({"CLEAN": "1"}, 1)):
        lines = _start(params, prime)
        assert not any(ln.startswith("_FF_NOZZLE_CLEAN") for ln in lines), lines
        assert [ln for ln in lines if ln in ("T0", "T1", "T2", "T3")] == ["T0"]
        assert not any(ln.startswith("UNSELECT_TOOL") for ln in lines), lines


def test_prime_is_one_purge_after_the_mesh_and_the_one_pickup():
    # bed at temp, home, mesh, pick the head up, heat, purge, then the file's
    # test line (after START_PRINT) -- in that order.
    lines = _start({}, prime=1)
    prime = _line(lines, "_FF_START_PRIME")
    assert prime == "_FF_START_PRIME TEMP=220.0"
    order = [lines.index("TEMPERATURE_WAIT SENSOR=heater_bed MINIMUM=60.0"),
             lines.index("BED_MESH_PROFILE LOAD=MESH_DATA"),
             lines.index("T0"),
             lines.index(prime),
             lines.index(_line(lines, "TOOLCHANGE_SET_PRINT_OFFSET"))]
    assert order == sorted(order), lines


def test_the_bed_is_at_its_full_target_before_levelling():
    # Jason, 23/12/2026: "put a pause just before lvling until target bed temp
    # is reached"; then "heat nozzle and bed+2 on the way up, lvl waits for bed
    # temp, then continues". The bed heats aimed 2 C over the print
    # temperature from before the homing (no wait before the bed rises), the
    # levelling waits for the print temperature, then the target goes back.
    # No M190: it lets go 5 C early (FlashForge's PID_SETTLE_DELTA 5).
    for level, mesh in ((1, "BED_MESH_CALIBRATE"),
                        (0, "BED_MESH_PROFILE LOAD=MESH_DATA")):
        lines = _start({"LEVEL": str(level)})
        wait = "TEMPERATURE_WAIT SENSOR=heater_bed MINIMUM=60.0"
        order = [lines.index("M140 S62.0"), lines.index("G28 NOPARK=1"),
                 lines.index(wait), lines.index("M140 S60.0"),
                 lines.index(mesh)]
        assert order == sorted(order), lines
        assert not any(ln.startswith("M190") for ln in lines), lines


def test_the_bed_plus_two_never_asks_past_the_beds_max_temp():
    lines = _start({"BED": "129"})
    assert "M140 S130.0" in lines, lines
    assert "TEMPERATURE_WAIT SENSOR=heater_bed MINIMUM=129.0" in lines, lines


def test_no_bed_wait_when_the_bed_is_not_heated():
    lines = _start({"BED": "0"})
    assert not any(ln.startswith("TEMPERATURE_WAIT SENSOR=heater_bed")
                   for ln in lines), lines


def test_the_start_prime_purges_with_the_mounted_head_and_keeps_it():
    cp = _parse("Creator5Pro")
    printer = _filament_printer(tool=1)
    printer["ff_toolchange"] = {"current_tool": 1}
    lines, _ = _render(cp, "_FF_START_PRIME", {"TEMP": "220"}, printer)
    ff = _render_vars(cp, "_FF_FILAMENT")
    assert _line(lines, "_FF_FILAMENT_PREP") == \
        "_FF_FILAMENT_PREP TOOL=1 TEMP=220.0 ALLOW_PRINTING=1"
    pushes = [ln for ln in lines if ln.startswith("G1 E")]
    assert pushes == ["G1 E%s F%s" % (ff["purge_length"], ff["load_feed"]),
                      "G1 E-%s F%s" % (ff["park_retract"], ff["load_feed"])]
    assert _line(lines, "_FF_FILAMENT_FINISH") == \
        "_FF_FILAMENT_FINISH RELEASE=0 HEAT_OFF=0"
    for gone in ("UNSELECT_TOOL", "SELECT_TOOL", "_FF_NOZZLE_WIPE", "M109"):
        assert not any(ln.split()[0] == gone for ln in lines), (gone, lines)


def test_the_start_prime_hands_over_at_the_purge_line_start():
    # Jason, 18/12/2026, after the 4-benchy start lost steps reversing off the
    # chute: "add the purge line start location as hand over position for end
    # of 3mm purge, for start only ... then slicer takes over from its
    # starting position". The head leaves the chute X-first then Y (the way
    # _FF_FILAMENT_PREP entered it, so it never cuts across the docks) and
    # stops at the slicer's purge line start, X256 Y0, at the purge height.
    cp = _parse("Creator5Pro")
    printer = _filament_printer(tool=0)
    printer["ff_toolchange"] = {"current_tool": 0}
    lines, _ = _render(cp, "_FF_START_PRIME", {"TEMP": "220"}, printer)
    ff = _render_vars(cp, "_FF_FILAMENT")
    sp = _render_vars(cp, "_FF_START_PRIME")
    assert (sp["handover_x"], sp["handover_y"]) == (256.0, 0.0)
    moves = [ln for ln in lines if ln.startswith("G1 X") or ln.startswith("G1 Y")]
    assert moves == ["G1 X%s F%s" % (ff["purge_x"] - 25, ff["approach_feed"]),
                     "G1 Y%s F%s" % (sp["handover_y"], ff["travel_y_feed"]),
                     "G1 X%s F%s" % (sp["handover_x"], ff["travel_x_feed"])], lines
    retract = lines.index("G1 E-%s F%s" % (ff["park_retract"], ff["load_feed"]))
    first = lines.index(moves[0])
    assert retract < lines.index("G90") < first
    assert first < lines.index("RESTORE_GCODE_STATE NAME=_ff_prime") \
        < lines.index(_line(lines, "_FF_FILAMENT_FINISH"))
    assert not any(ln.startswith("G1 Z") for ln in lines), lines


def test_only_the_start_prime_hands_over():
    # "for start only": PURGE / LOAD keep the head at the chute.
    cp = _parse("Creator5Pro")
    for macro in ("_FF_FILAMENT_PREP", "_FF_FILAMENT_FINISH"):
        assert "handover" not in cp.get("gcode_macro %s" % macro, "gcode")


def test_the_start_prime_with_no_head_on_does_nothing():
    cp = _parse("Creator5Pro")
    printer = _filament_printer(tool=1)
    lines, info = _render(cp, "_FF_START_PRIME", {"TEMP": "220"}, printer)
    assert lines == [] and info, (lines, info)


def test_a_deferred_mesh_primes_inside_adaptive_mesh_after_its_pickup():
    lines = _start({"DEFER_MESH": "1"}, prime=1)
    assert not any(ln.startswith("_FF_START_PRIME") for ln in lines)
    assert "SET_GCODE_VARIABLE MACRO=START_PRINT VARIABLE=prime VALUE=1" in lines
    assert "SET_GCODE_VARIABLE MACRO=START_PRINT VARIABLE=prime VALUE=0" in \
        _start({"DEFER_MESH": "1"}, prime=0)
    cp = _parse("Creator5Pro")
    for on in (1, 0):
        printer = {"gcode_macro START_PRINT": dict(
            _render_vars(cp, "START_PRINT"), prime=on),
            "gcode_macro ADAPTIVE_MESH_TOGGLE": {"enabled": 0}}
        got, _ = _render(cp, "ADAPTIVE_MESH",
                         {"TOOL": "0", "NOZZLE": "220", "BED": "60"}, printer)
        if on:
            prime = _line(got, "_FF_START_PRIME")
            assert prime == "_FF_START_PRIME TEMP=220.0"
            offset = [ln for ln in got
                      if ln.startswith("TOOLCHANGE_SET_PRINT_OFFSET NOZZLE=")]
            assert len(offset) == 1, got
            assert got.index("T0") < got.index(prime) < got.index(offset[0])
            assert "SET_GCODE_VARIABLE MACRO=START_PRINT VARIABLE=prime VALUE=0" in got
        else:
            assert not any(ln.startswith("_FF_START_PRIME") for ln in got)


def test_the_prime_switch_ships_off():
    v = _render_vars(_parse("Creator5Pro"), "_FF_FILAMENT")
    assert v["initial_purge"] == 0


def test_the_touchscreen_prime_switch_turns_the_clean_on():
    assert _cleans({}, prime=1)
    assert not _cleans({}, prime=0)


def test_a_files_clean_overrides_the_switch_either_way():
    assert _cleans({"CLEAN": "1"}, prime=0)
    assert not _cleans({"CLEAN": "0"}, prime=1)


def test_the_first_head_warms_in_its_dock_before_the_home():
    # Jason, 21/12/2026: "change target nozzle temp on bed rise from 170 to
    # print temp of 1st layer" -- the head warms to the full first-layer
    # temperature in its dock while the bed rises (was 60 below).
    lines, _ = _start_print({"TOOL": "1", "TOOLS": "1:230", "NOZZLE": "230",
                             "BED": "60"})
    warm = lines.index("M104 S230.0 T1")          # first-layer temperature
    assert lines.index("M140 S62.0") < warm < lines.index("G28 NOPARK=1")
    assert lines.index("G28 NOPARK=1") < lines.index("T1")
    assert "M104 S170.0 T1" not in lines


def test_print_start_homes_once():
    lines, _ = _start_print({"TOOL": "1", "TOOLS": "1:230", "NOZZLE": "230",
                             "BED": "60"})
    assert [ln for ln in lines if ln.startswith("G28")] == ["G28 NOPARK=1"]


def test_the_dock_warm_is_the_first_layer_temperature():
    v = _render_vars(_parse("Creator5Pro"), "START_PRINT")
    assert v["dock_warm_delta"] == 0


# --------------------------------------------------------------------------
# AA_UPDATE_MOTOR_FIRMWARE / AB_CHECK_MOTOR_FIRMWARE / AC_CALIBRATE_ALL
# (ff-calibrate.cfg): the three steps, in order, at the top of the macro list
# (Jason, 19/12/2026: "make it easier for users, not half up top and find the
# next step").
# --------------------------------------------------------------------------

def _klipper_accepts(name):
    """gcode.py register_command's rule for an extended command name."""
    return (name.upper() == name and name.replace("_", "A").isalnum()
            and not name[0].isdigit() and not name[1:2].isdigit())


def test_the_calibrate_all_buttons_are_first_in_the_macro_list():
    cp = _parse("Creator5Pro")
    shown = [sec.split(None, 1)[1] for sec in cp.sections()
             if sec.startswith("gcode_macro ")
             and not sec.split(None, 1)[1].startswith("_")
             and not cp.has_option(sec, "rename_existing")]
    # Mainsail sorts with localeCompare, where '_' comes before letters; a
    # space stands in for it here.
    order = sorted(shown, key=lambda n: n.upper().replace("_", " "))
    assert order[:3] == ["AA_UPDATE_MOTOR_FIRMWARE", "AB_CHECK_MOTOR_FIRMWARE",
                         "AC_CALIBRATE_ALL"]
    for name in order[:3]:
        assert _klipper_accepts(name)
    # Why not "1" or "A1": Klipper refuses both.
    assert not _klipper_accepts("1_CALIBRATE_ALL")
    assert not _klipper_accepts("A1_CALIBRATE_ALL")


def test_calibrate_all_asks_for_the_plate_off_first_and_waits():
    # Jason, 19/12: AC tells the user to take the plate off and waits for
    # Continue before anything moves.
    cp = _parse("Creator5Pro")
    lines, info = _render(cp, "AC_CALIBRATE_ALL", {}, {"print_stats": {"state": "standby"}})
    cmds = [ln for ln in lines if not ln.startswith("SET_GCODE_VARIABLE")]
    assert cmds == []
    assert "SAVE_CONFIG" not in lines
    assert "SET_GCODE_VARIABLE MACRO=_CAL_STATE VARIABLE=bed VALUE=60.0" in lines
    assert "SET_GCODE_VARIABLE MACRO=_CAL_STATE VARIABLE=nozzle VALUE=230.0" in lines
    for t in range(4):
        assert "SET_GCODE_VARIABLE MACRO=_CAL_STATE VARIABLE=pa_t%d VALUE=None" % t in lines
    assert info[0].startswith("action:prompt_begin")
    assert info[-1] == "action:prompt_show"
    buttons = [m.split(" ", 1)[1].split("|") for m in info
               if m.startswith("action:prompt_footer_button")]
    assert buttons == [["Continue", "_CAL_PART1", "primary"],
                       ["Cancel", "_CAL_CANCEL", "secondary"]]
    assert "build plate off" in " ".join(info)


def test_calibrate_part1_runs_the_plate_off_steps_in_order_then_asks_for_the_plate():
    cp = _parse("Creator5Pro")
    lines, info = _render(cp, "_CAL_PART1", {}, {"print_stats": {"state": "standby"}})
    assert info[0] == "action:prompt_end"
    assert lines == [
        "TEST_RESONANCES AXIS=1,1",
        "TEST_RESONANCES AXIS=1,-1",
        "STEPPER_RESONANCE_FACTORY_CALIBRATE",
        "STEPPER_RESONANCE_REFINE_CALIBRATE STEPPER=stepper_x",
        "STEPPER_RESONANCE_REFINE_CALIBRATE STEPPER=stepper_y",
        "SHAPER_CALIBRATE",
        "CALIBRATE_TOOL_OFFSETS",
        "_CAL_PLATE_PROMPT"]


def test_calibrate_cancel_closes_the_dialog_and_runs_nothing():
    cp = _parse("Creator5Pro")
    lines, info = _render(cp, "_CAL_CANCEL", {}, {})
    assert lines == []
    assert info[0] == "action:prompt_end"
    assert "nothing" in " ".join(info[1:]).lower()


@pytest.mark.parametrize("state", ["printing", "paused"])
def test_calibrate_all_refuses_during_a_print(state):
    cp = _parse("Creator5Pro")
    with pytest.raises(Exception, match="no print running"):
        _render(cp, "AC_CALIBRATE_ALL", {}, {"print_stats": {"state": state}})


def test_the_plate_dialog_continues_or_stops_to_the_report():
    cp = _parse("Creator5Pro")
    lines, info = _render(cp, "_CAL_PLATE_PROMPT", {}, {})
    assert lines == []
    buttons = [m.split(" ", 1)[1].split("|") for m in info
               if m.startswith("action:prompt_footer_button")]
    assert buttons == [["Continue", "_CAL_PART2", "primary"],
                       ["Stop here", "_CAL_REPORT", "secondary"]]
    assert "build plate on" in " ".join(info)


def _part2_printer(no_filament=()):
    p = {"toolchanger": {"tool_numbers": [0, 1, 2, 3]},
         "gcode_macro _CAL_STATE": {"bed": 65.0, "nozzle": 240.0}}
    for h in ("extruder", "extruder1", "extruder2", "extruder3"):
        p[h] = {}
    for t in range(4):
        p["filament_switch_sensor fd_ex%d" % t] = {
            "filament_detected": t not in no_filament}
    return p


def test_part_two_heats_meshes_hot_and_measures_every_head():
    cp = _parse("Creator5Pro")
    lines, info = _render(cp, "_CAL_PART2", {}, _part2_printer())
    assert info[0] == "action:prompt_end"
    assert lines == [
        "PID_CALIBRATE HEATER=heater_bed TARGET=65.0",
        "PID_CALIBRATE HEATER=extruder TARGET=240.0",
        "PID_CALIBRATE HEATER=extruder1 TARGET=240.0",
        "PID_CALIBRATE HEATER=extruder2 TARGET=240.0",
        "PID_CALIBRATE HEATER=extruder3 TARGET=240.0",
        "M190 S65.0", "G28", "BED_MESH_CALIBRATE",
        "BED_MESH_PROFILE SAVE=MESH_DATA",
        "FF_PA_CALIBRATE TOOL=0 TEMP=240.0", "_CAL_PA_KEEP TOOL=0",
        "FF_PA_CALIBRATE TOOL=1 TEMP=240.0", "_CAL_PA_KEEP TOOL=1",
        "FF_PA_CALIBRATE TOOL=2 TEMP=240.0", "_CAL_PA_KEEP TOOL=2",
        "FF_PA_CALIBRATE TOOL=3 TEMP=240.0", "_CAL_PA_KEEP TOOL=3",
        "SET_HEATER_TEMPERATURE HEATER=extruder TARGET=0",
        "SET_HEATER_TEMPERATURE HEATER=extruder1 TARGET=0",
        "SET_HEATER_TEMPERATURE HEATER=extruder2 TARGET=0",
        "SET_HEATER_TEMPERATURE HEATER=extruder3 TARGET=0",
        "SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=0",
        "_CAL_REPORT"]


def test_a_head_with_no_filament_is_skipped_not_fatal():
    cp = _parse("Creator5Pro")
    lines, _ = _render(cp, "_CAL_PART2", {}, _part2_printer(no_filament=(2,)))
    assert "_CAL_PA_SKIP TOOL=2" in lines
    assert not any(ln.startswith("FF_PA_CALIBRATE TOOL=2") for ln in lines)
    assert "FF_PA_CALIBRATE TOOL=3 TEMP=240.0" in lines


def test_a_measured_pa_is_kept_only_when_that_head_succeeded():
    cp = _parse("Creator5Pro")
    ok, _ = _render(cp, "_CAL_PA_KEEP", {"TOOL": "1"},
                    {"ff_pa": {"last_tool": 1, "last_result": 0.031667}})
    assert ok == ["SET_GCODE_VARIABLE MACRO=_CAL_STATE VARIABLE=pa_t1 VALUE=0.031667"]
    for pa in ({"last_tool": 1, "last_result": None},
               {"last_tool": 0, "last_result": 0.03}):
        lines, info = _render(cp, "_CAL_PA_KEEP", {"TOOL": "1"}, {"ff_pa": pa})
        assert lines == []
        assert "no pressure advance result for T1" in info[0]


def _report(pending, settings, pa=(None, None, None, None), skipped=""):
    cp = _parse("Creator5Pro")
    state = {"bed": 60.0, "nozzle": 230.0, "pa_skipped": skipped}
    state.update({"pa_t%d" % t: v for t, v in enumerate(pa)})
    printer = {"configfile": {"settings": settings,
                              "save_config_pending": bool(pending),
                              "save_config_pending_items": pending},
               "gcode_macro _CAL_STATE": state}
    return _render(cp, "_CAL_REPORT", {}, printer)


def _texts(info):
    return [m.split(" ", 1)[1] for m in info if m.startswith("action:prompt_text")]


def _buttons(info):
    return [m.split(" ", 1)[1].split("|") for m in info
            if m.startswith("action:prompt_footer_button")]


def test_the_report_shows_old_and_new_and_leaves_out_what_did_not_change():
    pending = {
        "input_shaper": {"shaper_freq_x": "61.0", "shaper_type_x": "zv"},
        "extruder": {"pid_kp": "33.100"},
        "bed_mesh MESH_DATA": {
            "version": "1",
            "points": "\n0.100, -0.200\n0.300, 0.000"}}
    settings = {
        "input_shaper": {"shaper_freq_x": 60.6, "shaper_type_x": "zv"},
        "extruder": {"pid_kp": 41.242, "pressure_advance": 0.0283},
        "bed_mesh mesh_data": {"version": 1,
                               "points": ((0.1, -0.4), (0.4, 0.0))}}
    lines, info = _report(pending, settings, pa=(0.031667, None, None, None))
    texts = _texts(info)
    assert "[input_shaper] shaper_freq_x: 60.6 -> 61.0" in texts
    assert "[extruder] pid_kp: 41.242 -> 33.100" in texts
    assert "[bed_mesh MESH_DATA] mesh range: 0.800 -> 0.500 mm" in texts
    assert "[extruder] pressure_advance: 0.0283 -> 0.031667" in texts
    assert not any("shaper_type_x" in t or "version" in t for t in texts)
    assert _buttons(info) == [["Save all", "_CAL_SAVE", "primary"],
                              ["Discard", "_CAL_DISCARD", "error"]]
    assert info[-1] == "action:prompt_show"
    assert lines == []


def test_the_report_with_nothing_new_offers_only_close():
    lines, info = _report({}, {})
    assert "Nothing new to save." in _texts(info)
    assert _buttons(info) == [["Close", "_FF_PROMPT_CLOSE", "primary"]]


def test_save_all_applies_and_writes_pa_then_saves_the_rest():
    cp = _parse("Creator5Pro")
    state = {"pa_t0": 0.031667, "pa_t1": None, "pa_t2": 0.03, "pa_t3": None}
    lines, info = _render(cp, "_CAL_SAVE", {}, {
        "gcode_macro _CAL_STATE": state,
        "configfile": {"save_config_pending": True}})
    assert info == ["action:prompt_end"]
    assert lines == [
        "SET_PRESSURE_ADVANCE EXTRUDER=extruder ADVANCE=0.031667",
        "SET_PRESSURE_ADVANCE EXTRUDER=extruder2 ADVANCE=0.030000",
        # WAIT=1: SAVE_CONFIG reads printer.cfg, so the PA writer must have
        # finished first (19/12: without it SAVE_CONFIG saved the old PA back).
        'RUN_SHELL_COMMAND CMD=strata_set_pa PARAMS="extruder=0.031667 extruder2=0.030000" WAIT=1',
        "SAVE_CONFIG"]
    # The shell command it calls is the launcher strata-core ships.
    assert cp.get("gcode_shell_command strata_set_pa", "command").strip() == \
        "/usr/data/strata/bin/strata-set-pa"
    assert (ROOT / "pkgs" / "strata-core" / "payload" / "bin" / "strata-set-pa").is_file()


def test_save_all_with_only_pa_does_not_restart_klipper():
    cp = _parse("Creator5Pro")
    state = {"pa_t0": None, "pa_t1": 0.03, "pa_t2": None, "pa_t3": None}
    lines, _ = _render(cp, "_CAL_SAVE", {}, {
        "gcode_macro _CAL_STATE": state,
        "configfile": {"save_config_pending": False}})
    assert "SAVE_CONFIG" not in lines
    assert lines[-1].startswith("RUN_SHELL_COMMAND CMD=strata_set_pa")


@pytest.mark.parametrize("pending,want", [(True, ["FIRMWARE_RESTART"]), (False, [])])
def test_discard_restarts_only_when_something_was_staged(pending, want):
    cp = _parse("Creator5Pro")
    lines, info = _render(cp, "_CAL_DISCARD", {}, {
        "configfile": {"save_config_pending": pending}})
    assert lines == want
    assert info[0] == "action:prompt_end"


def test_update_motor_firmware_queues_stratas_board_firmware():
    cp = _parse("Creator5Pro")
    lines, _ = _render(cp, "AA_UPDATE_MOTOR_FIRMWARE", {}, {})
    assert lines == ["BOARD_FIRMWARE_INSTALL"]
    # It names the next step, so nobody has to go looking for it.
    assert "AB_CHECK_MOTOR_FIRMWARE" in cp.get("gcode_macro AA_UPDATE_MOTOR_FIRMWARE",
                                               "description")


def test_check_motor_firmware_runs_the_motion_checks_and_names_the_next_step():
    cp = _parse("Creator5Pro")
    lines, _ = _render(cp, "AB_CHECK_MOTOR_FIRMWARE", {}, {})
    assert lines == ["BOARD_FIRMWARE_CHECK_MOTION"]
    assert "AC_CALIBRATE_ALL" in cp.get("gcode_macro AB_CHECK_MOTOR_FIRMWARE",
                                        "description")


# ---------------------------------------------------------------------------
# STRATA_JOB_OPTIONS: Kobra Slicer's upload-and-print ticks, for the next print
# only (Jason, 19/12/2026: "Sent at print start").

def _job(**changes):
    cp = _parse("Creator5Pro")
    return {"gcode_macro _FF_JOB": dict(_render_vars(cp, "_FF_JOB"), **changes)}


@pytest.mark.parametrize("model", MODELS)
def test_the_level_tick_takes_a_fresh_mesh_for_that_print(model):
    out, _ = _run(model, "START_PRINT BED=60 TOOL=0 NOZZLE=220 CLEAN=0",
                  has_heater=model == "Creator5Pro",
                  extra=dict(_idle_file(), **_job(level=1)))
    out = _commands(out)
    assert "BED_MESH_CALIBRATE" in out
    assert "BED_MESH_PROFILE LOAD=MESH_DATA" not in out


@pytest.mark.parametrize("model", MODELS)
def test_no_tick_and_no_level_uses_the_saved_mesh(model):
    out, _ = _run(model, "START_PRINT BED=60 TOOL=0 NOZZLE=220 CLEAN=0",
                  has_heater=model == "Creator5Pro",
                  extra=dict(_idle_file(), **_job()))
    out = _commands(out)
    assert "BED_MESH_CALIBRATE" not in out
    assert "BED_MESH_PROFILE LOAD=MESH_DATA" in out


def test_a_files_own_level_beats_the_tick():
    out, _ = _run("Creator5Pro", "START_PRINT BED=60 TOOL=0 NOZZLE=220 CLEAN=0 LEVEL=0",
                  has_heater=True, extra=dict(_idle_file(), **_job(level=1)))
    assert "BED_MESH_CALIBRATE" not in _commands(out)


def test_job_options_store_the_ticks_and_remember_the_timelapse_switch():
    extra = dict(_job(), **{"gcode_macro TIMELAPSE_TAKE_FRAME": {"enable": False}})
    out, _ = _run("Creator5Pro", "STRATA_JOB_OPTIONS LEVEL=1 TIMELAPSE=1",
                  has_heater=True, extra=extra)
    out = _commands(out)
    assert "SET_GCODE_VARIABLE MACRO=_FF_JOB VARIABLE=level VALUE=1" in out
    assert "SET_GCODE_VARIABLE MACRO=_FF_JOB VARIABLE=timelapse_was VALUE=0" in out
    assert "_SET_TIMELAPSE_SETUP ENABLE=True" in out


def test_job_options_without_the_timelapse_add_on_skip_the_timelapse():
    out, _ = _run("Creator5Pro", "STRATA_JOB_OPTIONS LEVEL=0 TIMELAPSE=1",
                  has_heater=True, extra=_job())
    out = _commands(out)
    assert "SET_GCODE_VARIABLE MACRO=_FF_JOB VARIABLE=level VALUE=0" in out
    assert not any("TIMELAPSE" in ln for ln in out)


def test_the_end_of_the_job_clears_the_ticks_and_puts_the_timelapse_back():
    extra = dict(_job(level=1, timelapse_was=1, ended=1),
                 **{"gcode_macro TIMELAPSE_TAKE_FRAME": {"enable": False}})
    out, _ = _run("Creator5Pro", "FF_AFTER_PRINT_END STATE=complete",
                  has_heater=True, extra=extra)
    out = _commands(out)
    assert "SET_GCODE_VARIABLE MACRO=_FF_JOB VARIABLE=level VALUE=-1" in out
    assert "_SET_TIMELAPSE_SETUP ENABLE=True" in out
    assert "SET_GCODE_VARIABLE MACRO=_FF_JOB VARIABLE=timelapse_was VALUE=-1" in out
