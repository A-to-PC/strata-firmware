"""The first-start wizard after a USB install (Jason, 19/12/2026).

"add the 3 first start commands at first start after usb install, firmware
for steppers run or skip with a discription and any risks, if skipped AB
skipped, then AC with a description then hit continue and first Plate off
Confirm or cancel, status bars etc, changes cal title and status bar per cal,
asks for plate on with confirm.cancel, if canceled run at next power cycle for
a total of 3 first power ons after usb install"

The wizard runs on the touchscreen before HelixScreen starts (ui/run), drives
Klipper through Moonraker one calibration at a time, and keeps its place in
/usr/data/strata-data/first-start.json, which the USB installer writes.
"""
import ast
import configparser
import importlib.util
import json
import struct
import sys

import jinja2
import pytest

from lib.paths import ROOT

pytestmark = pytest.mark.static

BIN = ROOT / "pkgs" / "strata-core" / "payload" / "bin"
WIZARD = BIN / "strata-first-start.py"
CFG = ROOT / "pkgs" / "klipper-config" / "payload" / "config" / "ff-calibrate.cfg"


def _load(path, name):
    sys.path.insert(0, str(path.parent))
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.pop(0)


@pytest.fixture(scope="module")
def fs():
    return _load(WIZARD, "strata_first_start")


@pytest.fixture(scope="module")
def ffscreen():
    return _load(BIN / "ffscreen.py", "ffscreen_dialog")


# -- the macros the wizard has to match ---------------------------------------

def _cfg():
    cp = configparser.RawConfigParser(strict=False)
    cp.read_string(CFG.read_text())
    return cp


def _render(macro, params, printer):
    cp = _cfg()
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

    def _raise(msg):
        raise RuntimeError(msg)
    own = dict(full.get("gcode_macro " + macro, {}))
    rendered = env.from_string(cp.get("gcode_macro " + macro, "gcode")).render(
        own, params=params, printer=full,
        action_respond_info=lambda m: info.append(m) or "",
        action_raise_error=_raise)
    return [ln.strip() for ln in rendered.splitlines() if ln.strip()], info


def _printer(no_filament=(), heaters=4):
    p = {"toolchanger": {"tool_numbers": [0, 1, 2, 3]},
         "gcode_macro _CAL_STATE": {"bed": 60.0, "nozzle": 230.0}}
    for h in ("extruder", "extruder1", "extruder2", "extruder3")[:heaters]:
        p[h] = {}
    for t in range(4):
        p["filament_switch_sensor fd_ex%d" % t] = {
            "filament_detected": t not in no_filament}
    return p


def _commands(steps):
    out = []
    for step in steps:
        out.extend(step[1].split("\n"))
    return out


def test_the_setup_is_the_same_as_ac_calibrate_all(fs):
    lines, _ = _render("AC_CALIBRATE_ALL", {}, {"print_stats": {"state": "standby"}})
    assert fs.setup_commands(60.0, 230.0) == [
        ln for ln in lines if ln.startswith("SET_GCODE_VARIABLE")]


def test_the_plate_off_steps_are_the_same_as_the_macro(fs):
    lines, _ = _render("_CAL_PART1", {}, {})
    assert _commands(fs.plate_off_steps()) == [
        ln for ln in lines if ln != "_CAL_PLATE_PROMPT"]


@pytest.mark.parametrize("no_filament", [(), (2,), (0, 3)])
def test_the_plate_on_steps_are_the_same_as_the_macro(fs, no_filament):
    printer = _printer(no_filament)
    lines, _ = _render("_CAL_PART2", {}, printer)
    assert _commands(fs.plate_on_steps(printer, 60.0, 230.0)) == [
        ln for ln in lines if ln != "_CAL_REPORT"]


def test_every_calibration_has_its_own_title(fs):
    steps = fs.plate_off_steps() + fs.plate_on_steps(_printer(), 60.0, 230.0)
    titles = [s[0] for s in steps]
    assert len(set(titles)) == len(titles)
    assert all(s[2] > 0 for s in steps)          # an expected time for the bar


def test_the_report_can_be_asked_for_without_its_dialog():
    printer = {"configfile": {"settings": {"extruder": {"pid_kp": 41.0}},
                              "save_config_pending": True,
                              "save_config_pending_items":
                                  {"extruder": {"pid_kp": "33.1"}}},
               "gcode_macro _CAL_STATE": {"bed": 60.0, "nozzle": 230.0,
                                          "pa_t0": None, "pa_t1": None,
                                          "pa_t2": None, "pa_t3": None,
                                          "pa_skipped": ""}}
    lines, info = _render("_CAL_REPORT", {"QUIET": "1"}, printer)
    assert not any(m.startswith("action:") for m in info)
    assert any("[extruder] pid_kp: 41.0 -> 33.1" in m for m in info)
    _, loud = _render("_CAL_REPORT", {}, printer)
    assert any(m.startswith("action:prompt_show") for m in loud)


# -- fakes --------------------------------------------------------------------

class Ui:
    def __init__(self, answers):
        self.answers = list(answers)
        self.asked = []
        self.progress = []
        self.messages = []

    def ask(self, title, lines, buttons, status=""):
        labels = [b[0] for b in buttons]
        self.asked.append((title, list(lines), labels))
        answer = self.answers.pop(0)
        assert answer in labels, (title, answer, labels)
        return answer

    def show_progress(self, title, status, fraction, lines=(), note=""):
        self.progress.append((title, status, fraction))

    def message(self, title, lines, status=""):
        self.messages.append((title, list(lines)))

    def clear(self):
        pass


class Moonraker:
    def __init__(self, printer=None, fail_on=None, pending=True,
                 table=("[extruder] pid_kp: 41.0 -> 33.1",)):
        self.printer = printer or _printer()
        self.fail_on = fail_on
        self.pending = pending
        self.table = list(table)
        self.sent = []

    def wait_ready(self, timeout):
        return True

    def print_state(self):
        return "standby"

    def gcode(self, script, timeout=None):
        self.sent.append(script)
        if self.fail_on and script.startswith(self.fail_on):
            return False, "boom: %s failed" % self.fail_on
        return True, "ok"

    def printer_status(self):
        return self.printer

    def save_pending(self):
        return self.pending

    def pa_measured(self):
        return False

    def gcode_store(self, count=200):
        msg = "// AC_CALIBRATE_ALL: old -> new\n" + "\n".join(
            "// " + t for t in self.table)
        return [{"message": "// something earlier", "time": 1.0},
                {"message": msg, "time": 2.0}]


class Board:
    """strata-board-fw, faked: each command moves the marker on."""

    def __init__(self, marker_path, after_install="flash", after_motion="done"):
        self.path = marker_path
        self.calls = []
        self.after_install = after_install
        self.after_motion = after_motion

    def write(self, **m):
        self.path.write_text(json.dumps(m))

    def __call__(self, args, timeout=None):
        self.calls.append(list(args))
        if args == ["install"]:
            self.write(phase=self.after_install, boots=0, log=[])
        elif args == ["verify", "--motion"]:
            if self.after_motion == "done":
                self.write(phase="done", result="strata",
                           passed=["versions", "klipper_ready", "home",
                                   "distance", "vfa_run"])
            else:
                self.write(phase="rollback", log=["rollback: home: no"],
                           why={"step": "check", "detail": "home: no"})
        return 0, ""


@pytest.fixture
def env(tmp_path, fs):
    state = tmp_path / "first-start.json"
    marker = tmp_path / "marker.json"

    def make(answers, state_value=None, mr=None, board=None):
        if state_value is not None:
            state.write_text(json.dumps(state_value))
        ui = Ui(answers)
        mr = mr or Moonraker()
        board = board or Board(marker)
        powered_off = []
        wiz = fs.Wizard(ui, mr, str(state), str(marker), board,
                        wait_power_off=lambda: powered_off.append(True),
                        sleep=lambda s: None)
        return wiz, ui, mr, board, powered_off
    make.state = state
    make.marker = marker
    return make


def _state(env):
    return json.loads(env.state.read_text()) if env.state.exists() else None


FRESH = {"boots": 0, "stage": "motor"}


# -- when it runs ---------------------------------------------------------------

def test_no_state_file_means_no_wizard(env):
    wiz, ui, mr, board, _ = env([])
    assert wiz.run() == 0
    assert ui.asked == [] and mr.sent == [] and board.calls == []


def test_after_three_power_ons_it_stops_coming_back(env):
    wiz, ui, mr, _, _ = env([], {"boots": 3, "stage": "calibrate"})
    assert wiz.run() == 0
    assert ui.asked == [] and mr.sent == []
    assert _state(env) is None


# -- step 1 ---------------------------------------------------------------------

def test_step_one_offers_run_or_skip_with_the_risks(env):
    wiz, ui, _, _, _ = env(["SKIP", "CONTINUE", "CANCEL"], dict(FRESH))
    wiz.run()
    title, lines, labels = ui.asked[0]
    assert "STEP 1 OF 3" in title
    assert labels == ["RUN", "SKIP"]
    text = " ".join(lines).upper()
    assert "RISK" in text
    assert "OFF AND ON" in text
    assert "STOCK" in text and "BY ITSELF" in text
    assert "SKIPS STEP 2" in text


def test_skip_goes_straight_to_step_three_and_skips_step_two(env):
    wiz, ui, mr, board, _ = env(["SKIP", "CONTINUE", "CANCEL"], dict(FRESH))
    wiz.run()
    assert board.calls == []
    assert "STEP 3 OF 3" in ui.asked[1][0]
    assert ui.asked[1][2] == ["CONTINUE"]
    assert ui.asked[2][2] == ["CONFIRM", "CANCEL"]
    assert "PLATE OFF" in ui.asked[2][0]


def test_run_queues_the_motor_firmware_and_waits_for_the_power_cycle(env):
    wiz, ui, mr, board, off = env(["RUN"], dict(FRESH))
    wiz.run()
    assert board.calls == [["install"]]
    assert off == [True]
    assert any("OFF AND ON" in " ".join(m[1]).upper() for m in ui.messages)
    st = _state(env)
    assert st["stage"] == "check" and st["continue"] is True
    assert st["boots"] == 1
    assert not any(s.startswith("TEST_RESONANCES") for s in mr.sent)


def test_the_step_is_on_the_disk_before_the_switch_off_screen(env, fs, monkeypatch):
    # Real K3M, 25/12/2026: switched off seconds after RUN, the step was still
    # waiting in the kernel's write-back (30 s) and the next power-on showed
    # step 1 again. The saved step must be fsynced before "switch off".
    events = []
    tmp = str(env.state) + ".tmp"
    real_fsync = fs.os.fsync

    def fsync(fd):
        try:
            with open(tmp) as fh:
                events.append(("fsync", json.load(fh).get("stage")))
        except (OSError, ValueError):
            events.append(("fsync", None))
        return real_fsync(fd)
    monkeypatch.setattr(fs.os, "fsync", fsync)
    monkeypatch.setattr(fs.os, "sync", lambda: events.append(("sync", None)))
    wiz, ui, mr, board, off = env(["RUN"], dict(FRESH))
    real_message = ui.message

    def message(title, lines, status=""):
        if "OFF AND ON" in " ".join(lines).upper():
            events.append(("switch-off screen", None))
        return real_message(title, lines, status)
    ui.message = message
    wiz.run()
    assert off == [True]
    shown = events.index(("switch-off screen", None))
    assert ("fsync", "check") in events[:shown]
    assert ("sync", None) in events[:shown]
    st = _state(env)
    assert st["stage"] == "check" and st["continue"] is True
    assert not (env.state.parent / "first-start.json.tmp").exists()


# -- step 2 ---------------------------------------------------------------------

def _flashed(env):
    env.marker.write_text(json.dumps(
        {"phase": "verify", "boots": 1, "passed": ["versions", "klipper_ready"]}))


def test_the_power_on_after_run_checks_the_motors_then_goes_to_step_three(env):
    _flashed(env)
    wiz, ui, mr, board, _ = env(["CONFIRM", "CONTINUE", "CANCEL"],
                                {"boots": 1, "stage": "check", "continue": True})
    wiz.run()
    title, lines, labels = ui.asked[0]
    assert "STEP 2 OF 3" in title and labels == ["CONFIRM", "CANCEL"]
    assert "BED" in " ".join(lines).upper() and "CLEAR" in " ".join(lines).upper()
    assert board.calls == [["verify", "--motion"]]
    assert "STEP 3 OF 3" in ui.asked[1][0]
    st = _state(env)
    assert st["boots"] == 1                 # the flash power-on does not count
    assert st["stage"] == "calibrate"


def test_cancel_at_step_two_comes_back_next_power_on_and_counts(env):
    _flashed(env)
    wiz, ui, mr, board, _ = env(["CANCEL"],
                                {"boots": 1, "stage": "check", "continue": True})
    wiz.run()
    assert board.calls == []
    st = _state(env)
    # Back at step 2 next power-on, and that power-on counts (no "continue").
    assert st["stage"] == "check" and not st.get("continue")
    assert st["boots"] == 1


def test_a_failed_motor_check_says_so_and_asks_for_the_power_cycle(env):
    _flashed(env)
    board = Board(env.marker, after_motion="rollback")
    wiz, ui, mr, _, off = env(["CONFIRM"], {"boots": 1, "stage": "check",
                                            "continue": True}, board=board)
    wiz.run()
    text = " ".join(" ".join(m[1]) for m in ui.messages).upper()
    assert "STOCK" in text and "OFF AND ON" in text
    assert off == [True]
    assert _state(env)["stage"] == "calibrate"


# -- step 3 ---------------------------------------------------------------------

def _run_calibration(env, answers, **mr_kwargs):
    mr = Moonraker(**mr_kwargs)
    wiz, ui, mr, board, off = env(answers, {"boots": 0, "stage": "calibrate"},
                                  mr=mr)
    wiz.run()
    return ui, mr


def test_plate_off_cancel_runs_nothing_and_comes_back(env):
    ui, mr = _run_calibration(env, ["CONTINUE", "CANCEL"])
    assert mr.sent == []
    st = _state(env)
    assert st["stage"] == "calibrate" and st["boots"] == 1


def test_the_whole_calibration_runs_in_order_with_a_title_per_step(env, fs):
    ui, mr = _run_calibration(env, ["CONTINUE", "CONFIRM", "CONFIRM",
                                    "SAVE ALL"])
    steps = fs.plate_off_steps() + fs.plate_on_steps(_printer(), 60.0, 230.0)
    expected = (fs.setup_commands(60.0, 230.0)
                + [s[1] for s in steps]
                + ["_CAL_REPORT QUIET=1", "_CAL_SAVE"])
    assert mr.sent == expected
    # The plate dialogs come at the right places.
    titles = [a[0] for a in ui.asked]
    assert "PLATE OFF" in titles[1] and "PLATE ON" in titles[2]
    # Each calibration changes the title, and its bar ends full.
    seen = []
    for title, status, fraction in ui.progress:
        if not seen or seen[-1] != title:
            seen.append(title)
    assert seen == [s[0] for s in steps]
    for step in steps:
        bars = [p for p in ui.progress if p[0] == step[0]]
        assert bars[-1][2] == 1.0
        assert "%d OF %d" % (steps.index(step) + 1, len(steps)) in bars[-1][1]
    assert _state(env) is None              # finished: never shown again


def test_the_end_shows_old_against_new_with_save_all_or_discard(env):
    ui, mr = _run_calibration(env, ["CONTINUE", "CONFIRM", "CONFIRM",
                                    "DISCARD"])
    title, lines, labels = ui.asked[-1]
    assert labels[-2:] == ["SAVE ALL", "DISCARD"]
    assert "[extruder] pid_kp: 41.0 -> 33.1" in lines
    assert mr.sent[-1] == "_CAL_DISCARD"
    assert _state(env) is None


def test_nothing_new_offers_close(env):
    ui, mr = _run_calibration(env, ["CONTINUE", "CONFIRM", "CONFIRM", "CLOSE"],
                              pending=False, table=())
    assert ui.asked[-1][2][-1] == "CLOSE"
    assert "_CAL_SAVE" not in mr.sent and "_CAL_DISCARD" not in mr.sent


def test_plate_on_cancel_throws_the_results_away_and_comes_back(env):
    ui, mr = _run_calibration(env, ["CONTINUE", "CONFIRM", "CANCEL"])
    assert "TURN_OFF_HEATERS" in mr.sent
    assert mr.sent[-1] == "FIRMWARE_RESTART"
    assert not any(s.startswith("PID_CALIBRATE") for s in mr.sent)
    assert _state(env)["stage"] == "calibrate"


def test_a_failed_calibration_stops_says_why_and_saves_nothing(env):
    ui, mr = _run_calibration(env, ["CONTINUE", "CONFIRM", "OK"],
                              fail_on="SHAPER_CALIBRATE")
    title, lines, labels = ui.asked[-1]
    assert labels == ["OK"]
    assert "boom: SHAPER_CALIBRATE failed" in " ".join(lines)
    assert "CALIBRATE_TOOL_OFFSETS" not in mr.sent
    assert mr.sent[-1] == "FIRMWARE_RESTART"
    assert _state(env)["stage"] == "calibrate"


# -- the report text ----------------------------------------------------------

def test_the_table_is_read_back_from_the_console(fs):
    one = [{"message": "// AC_CALIBRATE_ALL: old -> new\n// [a] b: 1 -> 2\n"
                       "// Belt check: x", "time": 5}]
    assert fs.table_from_store(one) == ["[a] b: 1 -> 2", "Belt check: x"]
    split = [{"message": "// AC_CALIBRATE_ALL: old -> new", "time": 5},
             {"message": "// [a] b: 1 -> 2", "time": 5},
             {"message": "// Belt check: x", "time": 5}]
    assert fs.table_from_store(split) == ["[a] b: 1 -> 2", "Belt check: x"]


# -- touch ----------------------------------------------------------------------

def _ev(t, c, v):
    return struct.pack("llHHi", 0, 0, t, c, v)


def test_a_tap_is_read_from_the_touch_events(fs):
    touch = fs.Touch(None, size=(800, 480), raw_max=(800, 480))
    data = (_ev(3, 0x39, 7) + _ev(3, 0x35, 100) + _ev(3, 0x36, 400)
            + _ev(1, 330, 1) + _ev(0, 0, 0)
            + _ev(3, 0x39, -1) + _ev(1, 330, 0) + _ev(0, 0, 0))
    assert touch.feed(data) == [(100, 400)]
    rects = [(50, 380, 200, 64), (300, 380, 200, 64)]
    assert fs.hit(rects, (100, 400)) == 0
    assert fs.hit(rects, (310, 390)) == 1
    assert fs.hit(rects, (10, 10)) is None


def test_touch_scales_and_flips_to_the_screen(fs):
    touch = fs.Touch(None, size=(800, 480), raw_max=(1600, 960),
                     flip_x=True, flip_y=False)
    data = (_ev(3, 0x35, 400) + _ev(3, 0x36, 480) + _ev(1, 330, 1)
            + _ev(1, 330, 0))
    assert touch.feed(data) == [(600, 240)]


def test_touch_on_the_rotated_panel_uses_the_screens_own_turn(fs, ffscreen, tmp_path):
    """Measured on the printer 19/12: the panel reports in the portrait
    framebuffer's pixels (x 0-480, y 0-800) although its reported limits say
    800 x 480. Jason's three taps on CONFIRM read raw (426, 528), (402, 524),
    (415, 509); his tap in the top-left corner read raw (36, 762)."""
    fb = tmp_path / "fb0"
    fb.write_bytes(b"")
    screen = ffscreen.Screen(str(fb), geometry=(480, 800, 32))
    assert screen.rotate == 90
    touch = fs.make_touch(screen, None)
    rects = screen.button_rects(2)            # CONFIRM, CANCEL
    for raw in [(426, 528), (402, 524), (415, 509)]:
        data = (_ev(3, 0x39, 1) + _ev(3, 0x35, raw[0]) + _ev(3, 0x36, raw[1])
                + _ev(3, 0x39, -1))
        (point,) = touch.feed(data)
        assert fs.hit(rects, point) == 0, (raw, point)
    data = _ev(3, 0x39, 1) + _ev(3, 0x35, 36) + _ev(3, 0x36, 762) + _ev(3, 0x39, -1)
    (corner,) = touch.feed(data)
    assert corner[0] < 60 and corner[1] < 60


def test_the_wizard_builds_its_touch_from_the_screen(fs):
    src = open(fs.__file__, encoding="utf-8").read()
    assert "make_touch(screen, find_touch_device()" in src


# -- the screen -----------------------------------------------------------------

def test_the_dialog_draws_buttons_along_the_bottom(ffscreen, tmp_path):
    fb = tmp_path / "fb0"
    fb.write_bytes(b"")
    screen = ffscreen.Screen(str(fb), geometry=(480, 800, 32))
    assert screen.ok and (screen.width, screen.height) == (800, 480)
    rects = screen.dialog("STEP 1 OF 3: QUIET MOTOR FIRMWARE", "POWER-ON 1 OF 3",
                          screen.wrap_body(["A LONG LINE " * 20]),
                          [("RUN", "primary"), ("SKIP", "secondary")],
                          progress=0.5, note="DO NOT TURN THE PRINTER OFF")
    assert len(fb.read_bytes()) == 480 * 800 * 4
    assert len(rects) == 2
    (x0, y0, w0, h0), (x1, y1, w1, h1) = rects
    assert y0 == y1 and y0 + h0 <= 480 and x0 + w0 < x1 and x1 + w1 <= 800
    assert screen.body_room(progress=True, buttons=True) >= 6
    assert all(screen._width_of(line, 2) <= 800 - 80
               for line in screen.wrap_body(["A LONG LINE " * 20]))


# -- where it is started from ---------------------------------------------------

def test_the_usb_install_arms_the_first_start(fs):
    text = (ROOT / "installer" / "runFirmwareExe.sh").read_text()
    done = text.index("=== mod install done ===")
    arm = text.index("first-start.json")
    assert arm < done
    assert '"stage": "motor"' in text and '"boots": 0' in text


def test_the_screen_service_runs_the_wizard_before_helixscreen():
    run = (ROOT / "pkgs" / "strata-core" / "payload" / "etc" / "s6-rc" /
           "source" / "ui" / "run").read_text()
    wizard = run.index("strata-first-start.py")
    assert wizard < run.index("killall helix-screen")
    assert wizard < run.index("exec $MODDIR/helixscreen/bin/helix-screen")
