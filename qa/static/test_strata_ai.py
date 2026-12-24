"""The on-printer AI check (strata-ai), a choice beside Obico (Jason, 23/12/2026).

These hold what can be held off the printer: the decision (3 bad checks in a
row, one alert per run, off unless turned on), the dark-frame guard, the
AI_CHECK switch, and that the recipe, the service, the pins and the
dependency that delivers it agree.
"""
import ast
import configparser
import importlib.util
import os
import re

import jinja2
import pytest

from lib.paths import ROOT

PKG = os.path.join(ROOT, "pkgs", "strata-ai")
SRC = os.path.join(PKG, "payload", "bin", "strata-ai.py")
SVC = os.path.join(PKG, "payload", "etc", "s6-rc", "source", "ai")
CFG_DIR = os.path.join(ROOT, "pkgs", "klipper-config", "payload", "config")
AI_CFG = os.path.join(CFG_DIR, "ff-ai.cfg")


def _read(path):
    with open(path, newline="") as f:
        return f.read().replace("\r\n", "\n")


@pytest.fixture(scope="module")
def ai():
    spec = importlib.util.spec_from_file_location("strata_ai", SRC)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# -- the decision -------------------------------------------------------------

def test_off_unless_turned_on(ai):
    assert ai.settings_from({}) == (False, True, 0.6)
    assert ai.settings_from(None) == (False, True, 0.6)
    assert ai.settings_from({"ai_check": 1})[0] is True
    assert ai.settings_from({"ai_check": 0})[0] is False


def test_pause_and_threshold_settings(ai):
    assert ai.settings_from({"ai_check": 1, "ai_check_pause": 0}) == (True, False, 0.6)
    assert ai.settings_from({"ai_check_threshold": 0.75})[2] == 0.75
    # Out of range or rubbish falls back to the default instead of
    # alarming on every frame (0) or never (1).
    for bad in (0, 1.0, -3, "x", None):
        assert ai.settings_from({"ai_check_threshold": bad})[2] == 0.6


def test_three_in_a_row_alerts_once(ai):
    w = ai.Watch()
    assert [w.check("spaghetti", 0.9, 0.6) for _ in range(5)] == [False, False, True, False, False]


def test_a_good_frame_resets_the_count_and_rearms(ai):
    w = ai.Watch()
    assert not w.check("spaghetti", 0.9, 0.6)
    assert not w.check("spaghetti", 0.9, 0.6)
    assert not w.check("spaghetti", 0.2, 0.6)       # count back to 0
    assert [w.check("warping", 0.7, 0.6) for _ in range(3)] == [False, False, True]
    assert not w.check("warping", 0.1, 0.6)         # run over: re-armed
    assert [w.check("warping", 0.7, 0.6) for _ in range(3)] == [False, False, True]


def test_reset_after_a_pause(ai):
    w = ai.Watch()
    for _ in range(3):
        w.check("spaghetti", 0.9, 0.6)
    w.reset()                                       # not printing (paused)
    assert w.strikes == 0 and not w.alerted
    assert [w.check("spaghetti", 0.9, 0.6) for _ in range(3)] == [False, False, True]


def test_only_failure_labels_count(ai):
    labels = ["spaghetti", "warping", "first_layer", "failure", "stringing", "blob", "crack"]
    alert = {"spaghetti", "warping", "first_layer", "failure"}
    scores = [0.1, 0.3, 0.2, 0.05, 0.99, 0.98, 0.97]   # only warnings are high
    assert ai.top_alert(labels, scores, alert) == ("warping", 0.3)


def test_alert_text(ai):
    assert ai.alert_text("first_layer", 0.874, True) == "AI check: possible first layer (87%), print paused"
    assert ai.alert_text("spaghetti", 0.6, False) == "AI check: possible spaghetti (60%)"


def test_dark_frames_are_not_judged(ai):
    Image = pytest.importorskip("PIL.Image")
    # The measured frames: idle with the light off mean 20.6, light on 127.6.
    assert ai.brightness(Image.new("RGB", (1280, 720), (20, 21, 20))) < ai.MIN_BRIGHTNESS
    assert ai.brightness(Image.new("RGB", (1280, 720), (128, 127, 126))) > ai.MIN_BRIGHTNESS


# -- the AI_CHECK switch ------------------------------------------------------

def _render(params, saved, macro="AI_CHECK"):
    """Render a macro the way Klipper does; a console line from
    action_respond_info comes out as '// <text>', as Klipper prints it."""
    cp = configparser.RawConfigParser(strict=False)
    cp.read_string(_read(AI_CFG))
    env = jinja2.Environment("{%", "%}", "{", "}")

    def _raise(msg):
        raise RuntimeError(msg)
    out = env.from_string(cp.get("gcode_macro " + macro, "gcode")).render(
        params=params, printer={"save_variables": {"variables": saved}},
        action_raise_error=_raise,
        action_respond_info=lambda msg: "\n// %s\n" % msg)
    return [ln.strip() for ln in out.splitlines() if ln.strip()]


def test_ai_check_shows_off_by_default():
    lines = _render({}, {})
    assert not [ln for ln in lines if ln.startswith("SAVE_VARIABLE")]
    assert lines[-1] == "// AI check: off, pauses on a failure, threshold 0.60"


def test_ai_check_turns_on_and_saves_only_what_was_given():
    lines = _render({"ENABLE": "1"}, {})
    assert "SAVE_VARIABLE VARIABLE=ai_check VALUE=1" in lines
    assert not [ln for ln in lines if "ai_check_pause" in ln or "ai_check_threshold" in ln]
    assert "AI check: on" in lines[-1]


def test_ai_check_warn_only_and_threshold():
    lines = _render({"PAUSE": "0", "THRESHOLD": "0.7"}, {"ai_check": 1})
    assert "SAVE_VARIABLE VARIABLE=ai_check_pause VALUE=0" in lines
    assert "SAVE_VARIABLE VARIABLE=ai_check_threshold VALUE=0.7" in lines
    assert lines[-1] == "// AI check: on, warns only on a failure, threshold 0.70"


def test_ai_check_refuses_a_silly_threshold():
    with pytest.raises(RuntimeError):
        _render({"THRESHOLD": "1.5"}, {})


def test_nothing_uses_respond():
    # Strata has no [respond] section, so RESPOND is an unknown command on the
    # printer (found 23/12/2026: the macro's reply line failed). Every message
    # goes through action_respond_info, as in the other ff-*.cfg macros.
    assert not re.search(r"^\s*RESPOND\b", _read(AI_CFG), re.M)
    assert "RESPOND " not in _read(SRC)


def test_the_alert_macro_shows_on_screen_and_console():
    lines = _render({"MSG": "AI check: possible spaghetti (91%), print paused"}, {}, "_AI_TELL")
    assert lines == ["M117 AI check: possible spaghetti (91%), print paused",
                     "// !! AI check: possible spaghetti (91%), print paused"]


def test_the_service_alerts_through_the_macro(ai, monkeypatch):
    sent = []
    monkeypatch.setattr(ai, "post", lambda url, data=None: sent.append((url, data)))
    ai.tell('AI check: possible "x" (70%)')
    assert sent == [(ai.MOONRAKER + "/printer/gcode/script",
                     {"script": "_AI_TELL MSG=\"AI check: possible 'x' (70%)\""})]


def test_a_failed_message_never_stops_the_check(ai, monkeypatch):
    def boom(url, data=None):
        raise OSError("HTTP Error 400")
    logged = []
    monkeypatch.setattr(ai, "post", boom)
    monkeypatch.setattr(ai, "log", logged.append)
    ai.tell("AI check: possible spaghetti (91%)")      # must not raise
    assert logged and "400" in logged[0]


def test_the_pause_goes_before_the_message():
    # A pause must never wait on (or be lost to) the message.
    src = _read(SRC)
    fire = src[src.index("if fire:"):]
    assert fire.index('"/printer/print/pause"') < fire.index("tell(text)")


def test_the_macro_and_the_service_read_the_same_variables(ai):
    cfg = _read(AI_CFG)
    src = _read(SRC)
    for name in ("ai_check", "ai_check_pause", "ai_check_threshold"):
        assert "VARIABLE=%s " % name in cfg
        assert '"%s"' % name in src


def test_ff_ai_is_included():
    assert "[include ff-ai.cfg]" in _read(os.path.join(CFG_DIR, "printer.base.cfg"))


# -- package, service, pins ---------------------------------------------------

def _conf(path, key):
    m = re.search(r'^%s="?([^"\n]*(?:\n\s+[^"\n]*)*)"?' % key, _read(path), re.M)
    return m.group(1) if m else ""


def test_delivered_by_klipper_config():
    deps = _conf(os.path.join(ROOT, "pkgs", "klipper-config", "pkg.conf"), "PKG_DEPENDS")
    assert "strata-ai" in [d.strip() for d in deps.split(",")]


def test_package_needs_numpy_and_pillow():
    deps = [d.strip() for d in _conf(os.path.join(PKG, "pkg.conf"), "PKG_DEPENDS").split(",")]
    for need in ("strata-python", "strata-python-numpy", "strata-python-pillow"):
        assert need in deps


def test_pillow_is_built_with_jpeg():
    # The camera sends JPEG: a zlib-only Pillow cannot open it (found 23/12).
    build = _read(os.path.join(ROOT, "pkgs", "3rdparty", "python-pillow", "build.sh"))
    assert "--enable-jpeg" in build
    assert not re.search(r"--disable-jpeg(?!2000)", build)
    assert "libjpeg" in _conf(os.path.join(ROOT, "pkgs", "3rdparty", "python-pillow", "pkg.conf"),
                              "PKG_BUILD_DEPENDS")


def test_service_shape():
    assert _read(os.path.join(SVC, "type")).strip() == "longrun"
    assert os.path.exists(os.path.join(SVC, "dependencies.d", "moonraker"))
    assert os.path.exists(os.path.join(PKG, "payload", "etc", "s6-rc", "source",
                                       "ok-all", "contents.d", "ai"))
    run = _read(os.path.join(SVC, "run"))
    assert run.startswith("#!/bin/sh")
    assert "strata-ai.py" in run and "nice -n 15" in run


def test_model_and_runner_are_pinned_and_fetched():
    env = _read(os.path.join(ROOT, "versions.env"))
    fetch = _read(os.path.join(ROOT, "bin", "fetch-assets.sh"))
    for key in ("PBSOLO_VERSION", "PBSOLO_SHA256", "PBMODEL_TAG",
                "PBMODEL_NPZ_SHA256", "PBMODEL_JSON_SHA256"):
        assert re.search(r'^%s="[0-9a-z.\-]+"' % key, env, re.M), key
    for var in ("PBSOLO_TGZ", "PBMODEL_NPZ", "PBMODEL_JSON"):
        assert '"$%s"' % var in fetch


def test_runner_and_licence_ship_unchanged_with_the_credit():
    build = _read(os.path.join(PKG, "build.sh"))
    for f in ("lite_numpy.py", "LICENSE", "NOTICE"):
        assert '"$_src/%s" "ai/%s"' % (f, f) in build
    credit = "AI model provided by Printer Buddy (https://github.com/printer-buddy/printer-buddy)"
    for path in (SRC, AI_CFG, os.path.join(PKG, "pkg.conf")):
        assert credit in _read(path), path


def test_the_loop_is_python_that_parses():
    ast.parse(_read(SRC))
