#!/usr/bin/env python3
# strata-set-pa.py -- write each head's pressure advance into printer.cfg.
#
#   strata-set-pa.py [--config PATH] extruder=0.031667 extruder1=0.0300 ...
#
# AC_CALIBRATE_ALL's Save all calls this (ff-calibrate.cfg), just before its
# SAVE_CONFIG. FF_PA_CALIBRATE only reports a number, and the place a head's
# pressure advance belongs is the owner's own printer.cfg, under [extruder]
# .. [extruder3], after their other settings and above Klipper's SAVE_CONFIG
# block (docs/pressure-advance.md).
#
# What it does to the file:
#   * the values go in one block of ours, the LAST thing before the
#     SAVE_CONFIG block, so they win over any earlier [extruder<n>] in the
#     file (Klipper merges same-named sections; the last value wins). A rerun
#     replaces that block in place of adding a second one.
#   * an earlier pressure_advance line for a head being written is commented
#     out, the way Klipper's own SAVE_CONFIG comments out a value it moves,
#     so the file never shows two numbers for one head.
#   * the SAVE_CONFIG block itself is never touched. It is split off with
#     Klipper's own header string, exactly as configfile.py does, and put
#     back byte for byte. Klipper refuses a file with "#*# " above that
#     header, so nothing written here contains it.
#   * a copy of the file as it was is kept beside it (printer.cfg.before-pa).
#
# Klipper reads the file at its next restart; the caller applies the same
# values live with SET_PRESSURE_ADVANCE, so nothing waits for that.

import os
import re
import sys

CONFIG = "/usr/data/strata-data/config/printer.cfg"

# configfile.py's AUTOSAVE_HEADER, character for character.
AUTOSAVE_HEADER = """
#*# <---------------------- SAVE_CONFIG ---------------------->
#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.
#*#
"""

BEGIN = "# --- pressure advance per head, written by AC_CALIBRATE_ALL (Save all) ---"
END = "# --- end of AC_CALIBRATE_ALL pressure advance ---"
REPLACED = "# (replaced by AC_CALIBRATE_ALL below) "

SECTION = re.compile(r"^\s*\[([^\]]+)\]")
PA_LINE = re.compile(r"^(\s*)pressure_advance\s*[:=]")
EXTRUDER = re.compile(r"^extruder[1-9]?$")


class Error(Exception):
    pass


def parse_args(argv):
    path, values = CONFIG, {}
    args = list(argv)
    while args:
        a = args.pop(0)
        if a == "--config":
            if not args:
                raise Error("--config needs a path")
            path = args.pop(0)
            continue
        if "=" not in a:
            raise Error("expected extruder<n>=<value>, got %r" % a)
        name, value = a.split("=", 1)
        name = name.strip().lower()
        if not EXTRUDER.match(name):
            raise Error("%r is not an extruder section" % name)
        try:
            v = float(value)
        except ValueError:
            raise Error("%s: %r is not a number" % (name, value))
        if not 0.0 <= v <= 1.0:
            raise Error("%s: %g is outside 0..1" % (name, v))
        values[name] = v
    if not values:
        raise Error("no values given")
    return path, values


def split_autosave(data):
    pos = data.find(AUTOSAVE_HEADER)
    if pos < 0:
        return data, ""
    return data[:pos], data[pos:]


def rewrite(data, values):
    body, autosave = split_autosave(data)
    lines = body.split("\n")

    # Drop the block a previous run wrote.
    out, skipping = [], False
    for ln in lines:
        if ln.strip() == BEGIN:
            skipping = True
            continue
        if skipping:
            if ln.strip() == END:
                skipping = False
            continue
        out.append(ln)
    if skipping:
        raise Error("found %r without its end line; not touching the file"
                    % BEGIN)

    # Comment out any other pressure_advance for a head being written.
    section = None
    for i, ln in enumerate(out):
        m = SECTION.match(ln)
        if m:
            section = m.group(1).strip().lower()
            continue
        if section in values and PA_LINE.match(ln):
            out[i] = REPLACED + ln.lstrip()

    while out and not out[-1].strip():
        out.pop()
    block = [BEGIN]
    for name in sorted(values, key=lambda n: (len(n), n)):
        block += ["[%s]" % name, "pressure_advance: %.6f" % values[name]]
    block.append(END)
    new_body = "\n".join(out + [""] + block) + "\n"
    if "\n#*# " in new_body:
        raise Error("refusing to write '#*# ' above the SAVE_CONFIG block")

    warnings, section = [], None
    for ln in autosave.split("\n"):
        text = ln[4:] if ln.startswith("#*# ") else ""
        m = SECTION.match(text)
        if m:
            section = m.group(1).strip().lower()
        elif section in values and PA_LINE.match(text):
            warnings.append("[%s] also has pressure_advance in the SAVE_CONFIG "
                            "block, which overrides printer.cfg" % section)
    return new_body + autosave, warnings


def main(argv):
    try:
        path, values = parse_args(argv)
        with open(path, encoding="utf-8") as f:
            data = f.read()
        new, warnings = rewrite(data, values)
        with open(path + ".before-pa", "w", encoding="utf-8") as f:
            f.write(data)
        tmp = path + ".tmp-pa"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(new)
        os.replace(tmp, path)
    except (Error, OSError) as e:
        print("strata-set-pa: %s" % e)
        return 1
    for w in warnings:
        print("strata-set-pa: warning: %s" % w)
    print("strata-set-pa: printer.cfg: " + ", ".join(
        "%s %.6f" % (n, values[n]) for n in sorted(values, key=lambda n: (len(n), n))))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
