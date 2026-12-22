"""The G-code commands the touchscreen is given are macros the firmware ships.

ui/run hands HelixScreen command names in HELIX_*_CMD variables (Updates and
Obico screens). A name with no macro behind it gives the owner a button that
answers "Unknown command", and nothing else checks the two files agree.
"""

import re

import jinja2

from lib.paths import ROOT

RUN = ROOT / "pkgs" / "strata-core" / "payload" / "etc" / "s6-rc" / "source" / "ui" / "run"
OBICO_CFG = ROOT / "pkgs" / "obico" / "payload" / "config" / "obico.cfg"
CMD = re.compile(r"^(HELIX_\w+_CMD)=(\S+)\s*$", re.M)
MACRO = re.compile(r"^\[gcode_macro\s+(\S+?)\]", re.M)


def _commands():
    return dict(CMD.findall(RUN.read_text(encoding="utf-8")))


def _shipped_macros():
    names = set()
    for cfg in ROOT.glob("pkgs/*/payload/config/**/*.cfg"):
        names.update(m.upper() for m in MACRO.findall(cfg.read_text(encoding="utf-8")))
    return names


def test_every_command_the_screen_is_given_is_a_shipped_macro():
    cmds = _commands()
    assert cmds, "found no HELIX_*_CMD in %s" % RUN
    macros = _shipped_macros()
    missing = {var: cmd for var, cmd in cmds.items() if cmd.upper() not in macros}
    assert not missing, "ui/run names commands no shipped .cfg defines: %s" % missing


def test_the_screen_is_given_all_three_obico_commands():
    # HelixScreen offers Settings > Obico only when all three are set.
    cmds = _commands()
    for var in ("HELIX_OBICO_LINK_CMD", "HELIX_OBICO_UNLINK_CMD", "HELIX_OBICO_STATUS_CMD"):
        assert var in cmds, "%s is not exported to the screen" % var
    assert re.search(r"^export .*\bHELIX_OBICO_STATUS_CMD\b", RUN.read_text(encoding="utf-8"),
                     re.M), "the Obico commands are set but not exported"


def test_the_obico_macros_compile():
    # Klipper's own delimiters (gcode_macro.py); a default Environment compiles anything.
    env = jinja2.Environment("{%", "%}", "{", "}")
    text = OBICO_CFG.read_text(encoding="utf-8")
    bodies = re.findall(r"^\[gcode_macro [^\]]+\]\n(?:(?!^\[).*\n?)*", text, re.M)
    assert len(bodies) >= 4, "expected OBICO_LINK, OBICO_UNLINK, _OBICO_STATUS, OBICO_LINK_STATUS"
    for body in bodies:
        gcode = re.search(r"^gcode:\s*\n((?:[ \t]+.*\n?)*)", body, re.M)
        assert gcode, "a macro with no gcode body:\n%s" % body
        env.from_string(gcode.group(1))
