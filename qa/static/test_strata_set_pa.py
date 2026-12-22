"""bin/strata-set-pa.py: AC_CALIBRATE_ALL's Save all writes each head's pressure
advance into printer.cfg, above Klipper's SAVE_CONFIG block, without ever
touching that block."""

import importlib.util

import pytest

from lib.paths import ROOT

pytestmark = pytest.mark.static

SCRIPT = ROOT / "pkgs" / "strata-core" / "payload" / "bin" / "strata-set-pa.py"


def _load():
    spec = importlib.util.spec_from_file_location("strata_set_pa", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SP = _load()

AUTOSAVE = (SP.AUTOSAVE_HEADER
            + "#*# [extruder]\n#*# pid_kp = 41.242\n#*#\n"
            "#*# [input_shaper]\n#*# shaper_freq_x = 60.6\n")

USER = """[include printer.base.cfg]

[extruder]
pressure_advance: 0.0283
pressure_advance_smooth_time: 0.02

[extruder1]
pressure_advance = 0.0283

[extruder3]
pressure_advance: 0.0317
"""


def _write(tmp_path, text):
    p = tmp_path / "printer.cfg"
    p.write_text(text, encoding="utf-8")
    return p


def test_the_save_config_block_comes_back_byte_for_byte(tmp_path):
    p = _write(tmp_path, USER + AUTOSAVE)
    assert SP.main(["--config", str(p), "extruder=0.031667"]) == 0
    out = p.read_text(encoding="utf-8")
    assert out.endswith(AUTOSAVE)
    assert out.count(SP.AUTOSAVE_HEADER) == 1


def test_the_values_are_the_last_thing_above_the_save_config_block(tmp_path):
    p = _write(tmp_path, USER + AUTOSAVE)
    SP.main(["--config", str(p), "extruder=0.031667", "extruder1=0.031667",
             "extruder2=0.03", "extruder3=0.033333"])
    body = p.read_text(encoding="utf-8").split(SP.AUTOSAVE_HEADER)[0]
    block = body.rstrip("\n").split("\n")
    assert block[-1] == SP.END
    start = block.index(SP.BEGIN)
    assert block[start:] == [
        SP.BEGIN,
        "[extruder]", "pressure_advance: 0.031667",
        "[extruder1]", "pressure_advance: 0.031667",
        "[extruder2]", "pressure_advance: 0.030000",
        "[extruder3]", "pressure_advance: 0.033333",
        SP.END]
    assert "\n#*# " not in body


def test_an_earlier_value_for_a_written_head_is_commented_out(tmp_path):
    p = _write(tmp_path, USER + AUTOSAVE)
    SP.main(["--config", str(p), "extruder=0.031667", "extruder1=0.031667"])
    body = p.read_text(encoding="utf-8").split(SP.BEGIN)[0]
    assert SP.REPLACED + "pressure_advance: 0.0283" in body
    assert SP.REPLACED + "pressure_advance = 0.0283" in body
    # Not a head being written, and not the smooth time: left alone.
    assert "\npressure_advance: 0.0317" in body
    assert "\npressure_advance_smooth_time: 0.02" in body


def test_a_rerun_replaces_its_block_instead_of_adding_one(tmp_path):
    p = _write(tmp_path, USER + AUTOSAVE)
    SP.main(["--config", str(p), "extruder=0.031667"])
    SP.main(["--config", str(p), "extruder=0.035"])
    out = p.read_text(encoding="utf-8")
    assert out.count(SP.BEGIN) == 1 and out.count(SP.END) == 1
    assert "pressure_advance: 0.035000" in out
    assert "0.031667" not in out
    assert out.endswith(AUTOSAVE)


def test_a_file_with_no_save_config_block(tmp_path):
    p = _write(tmp_path, USER)
    assert SP.main(["--config", str(p), "extruder2=0.03"]) == 0
    out = p.read_text(encoding="utf-8")
    assert out.rstrip("\n").endswith(SP.END)
    assert "[extruder2]\npressure_advance: 0.030000" in out


def test_the_old_file_is_kept(tmp_path):
    p = _write(tmp_path, USER + AUTOSAVE)
    SP.main(["--config", str(p), "extruder=0.031667"])
    assert (tmp_path / "printer.cfg.before-pa").read_text(encoding="utf-8") == USER + AUTOSAVE


@pytest.mark.parametrize("args", [
    [], ["stepper_x=0.03"], ["extruder=abc"], ["extruder=1.5"],
    ["extruder=-0.1"], ["extruder"],
])
def test_bad_input_leaves_the_file_alone(tmp_path, args):
    p = _write(tmp_path, USER + AUTOSAVE)
    assert SP.main(["--config", str(p)] + args) == 1
    assert p.read_text(encoding="utf-8") == USER + AUTOSAVE


def test_a_value_in_the_save_config_block_is_warned_about(tmp_path, capsys):
    autosave = SP.AUTOSAVE_HEADER + "#*# [extruder1]\n#*# pressure_advance = 0.04\n"
    p = _write(tmp_path, USER + autosave)
    assert SP.main(["--config", str(p), "extruder1=0.03"]) == 0
    assert "[extruder1] also has pressure_advance in the SAVE_CONFIG block" in capsys.readouterr().out


def test_the_launcher_runs_the_script_on_stratas_python():
    sh = (SCRIPT.parent / "strata-set-pa").read_text(encoding="utf-8")
    assert sh.startswith("#!/bin/sh")
    assert 'exec "$PY" "$MODDIR/bin/strata-set-pa.py" "$@"' in sh
