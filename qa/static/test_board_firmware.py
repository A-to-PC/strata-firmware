"""strata-board-fw: flash Strata's board set, check, put stock back on failure.

Flashing and checking are stubbed: what is shown here is the decisions -- which
set goes on which board, what happens when a check fails at each step, and
what the next boot does after a power cut at any point.
Whether FlashForge's ISPCommand/IAPCommand take these files, and whether a real
printer passes the checks, only a printer can show.
"""

import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import zlib

import pytest

from lib.paths import ROOT

pytestmark = pytest.mark.static

SCRIPT = ROOT / "pkgs" / "board-firmware" / "payload" / "bin" / "strata-board-fw.py"
CONFIG = ROOT / "pkgs" / "klipper-config" / "payload" / "config"
STOCK_VERSIONS = {"levelboard": "ff-lvl-1", "eheaterboard": "ff-heat-1",
                  "eboard": "ff-e-1", "mcu": "ff-main-1"}
# The other stock set FlashForge shipped (older release), built in alongside
OTHER_VERSIONS = {"levelboard": "ff-lvl-0", "eheaterboard": "ff-heat-0",
                  "eboard": "ff-e-0", "mcu": "ff-main-1"}
MCU = {"levelBoard": "levelboard", "heaterBoard": "eheaterboard",
       "eBoard": "eboard", "mainBoardGD": "mcu"}
# The strata set: FlashForge's small boards as they are, its mainboard patched
# (so only the mainboard reports a version of its own)
STRATA_VERSIONS = dict(STOCK_VERSIONS, mcu="ff-main-1-strata")
VERSIONS = {"stock": STOCK_VERSIONS, "other": OTHER_VERSIONS,
            "strata": STRATA_VERSIONS}


def _mod():
    spec = importlib.util.spec_from_file_location("strata_board_fw", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _ihex(tag, board, version):
    """A real Intel HEX file whose firmware carries a Klipper-style data
    dictionary (zlib JSON with "version"), as FlashForge's .hex files do.
    The first line names the set for the fake flasher and is skipped by any
    HEX reader (it does not start with ':')."""
    body = (b"\x00\x20\x00\x20" + ("%s %s" % (tag, board)).encode() + b"\x00"
            + zlib.compress(json.dumps({"version": version,
                                        "commands": {}}).encode()))
    lines = [";set=%s" % tag, ":020000040800F2"]
    for off in range(0, len(body), 16):
        chunk = body[off:off + 16]
        rec = bytes([len(chunk), off >> 8, off & 0xff, 0]) + chunk
        lines.append(":" + (rec + bytes([(-sum(rec)) & 0xff])).hex().upper())
    lines.append(":00000001FF")
    return ("\n".join(lines) + "\n").encode()


def _hex_set(folder, tag, version=None, tools=False, covers=None):
    os.makedirs(folder, exist_ok=True)
    lines = []
    versions = VERSIONS.get(tag, {k: version or tag for k in STOCK_VERSIONS})
    for name in ("mainBoardGD", "eBoard", "heaterBoard", "levelBoard"):
        data = _ihex(tag, name, versions[MCU[name]])
        with open(os.path.join(folder, name + ".hex"), "wb") as f:
            f.write(data)
        lines.append("%s  %s.hex\n" % (hashlib.sha256(data).hexdigest(), name))
    if tools:
        for name in ("IAPCommand", "ISPCommand"):
            data = ("#!/bin/sh\n# %s %s\n" % (tools, name)).encode()
            with open(os.path.join(folder, name), "wb") as f:
                f.write(data)
            lines.append("%s  %s\n" % (hashlib.sha256(data).hexdigest(), name))
    if covers:
        with open(os.path.join(folder, "COVERS"), "w") as f:
            f.write(" ".join(covers) + "\n")
    if tools != "control":
        with open(os.path.join(folder, "SHA256SUMS"), "w") as f:
            f.writelines(lines)


def _set_of(hexpath):
    with open(hexpath, encoding="ascii") as f:
        first = f.readline()
    return first.strip()[len(";set="):] if first.startswith(";set=") else "?"


class PowerCut(Exception):
    pass


class Tools:
    """The boards, as far as the installer can see them."""

    def __init__(self, tmp):
        self.tmp = tmp
        self.firmware = {"levelBoard": "stock", "heaterBoard": "stock",
                         "eBoard": "stock", "mainBoardGD": "stock"}
        self.flashed = []            # (board, set) in order
        self.fail_board = {}         # board -> failures left
        self.cut_after = None        # power cut after this many flash calls
        self.calls = 0
        self.connected = True
        self.state = "standby"
        self.tool_dirs_used = []
        self.prompts = []            # touchscreen dialogs shown
        self.last_detail = ""

    def print_state(self):
        return self.state

    def klipper_connected(self):
        return self.connected

    def mcu_versions(self):
        # What the boards report: the version of whatever set is on them
        return {MCU[b]: VERSIONS[f][MCU[b]] for b, f in self.firmware.items()}

    bad_tools = ()                   # tool folders whose tools never work

    def flash(self, tool, hexpath, tty, tool_dir):
        self.calls += 1
        if self.cut_after is not None and self.calls > self.cut_after:
            raise PowerCut()
        board = os.path.basename(hexpath)[:-4]
        self.tool_dirs_used.append(tool_dir)
        assert os.path.isfile(os.path.join(tool_dir, tool + "Command"))
        if tool_dir in self.bad_tools:
            self.last_detail = "tool failed"
            return False
        if self.fail_board.get(board, 0):
            self.fail_board[board] -= 1
            self.last_detail = "no answer from %s on %s" % (board, tty)
            return False
        assert tool == ("ISP" if board == "mainBoardGD" else "IAP")
        which = _set_of(hexpath)
        self.firmware[board] = which
        self.flashed.append((board, which))
        return True

    def show_prompt(self, text):
        self.prompts.append(text)


class Checks:
    def __init__(self, tools):
        self.tools = tools
        self.fail = {}               # check -> detail
        self.fail_stock = {}         # check -> detail, when stock is expected
        self.ran = []

    def run(self, name, m, expect):
        self.ran.append((name, expect))
        if expect == "strata" and name in self.fail:
            return False, self.fail[name]
        if expect == "stock" and name in self.fail_stock:
            return False, self.fail_stock[name]
        if name == "versions":
            want = "strata" if expect == "strata" else "stock"
            bad = [b for b, f in self.tools.firmware.items() if f != want]
            return not bad, "wrong firmware on %s" % bad
        return True, ""


@pytest.fixture
def rig(tmp_path):
    m = _mod()
    strata = tmp_path / "mod" / "board-firmware" / "strata"
    _hex_set(str(strata), "strata")
    # The printer's FlashForge control package (its own stock set + tools)
    control = tmp_path / "prog" / "control" / "1.3.3"
    _hex_set(str(control), "stock", tools="control")
    # Built into the package: both stock sets FlashForge has shipped
    builtin = tmp_path / "mod" / "board-firmware" / "stock"
    _hex_set(str(builtin / "1.2.9"), "other", tools="builtin-1.2.9",
             covers=["1.2.9", "1.3.0", "1.3.1"])
    _hex_set(str(builtin / "1.3.3"), "stock", tools="builtin-1.3.3",
             covers=["1.3.3"])
    paths = {"marker": str(tmp_path / "marker.json"), "strata": str(strata),
             "control": str(control), "builtin": str(builtin),
             "stock": str(tmp_path / "state" / "stock")}
    tools = Tools(tmp_path)
    checks = Checks(tools)
    said = []
    inst = m.Installer(paths, tools, checks, say=said.append)
    return m, inst, tools, checks, said


def _boot_and_verify(inst, motion=True):
    inst.boot()
    return inst.verify(motion=motion)


# --------------------------------------------------------------------------
# The good path


def test_install_flash_check_done(rig):
    m, inst, tools, checks, said = rig
    marker = inst.install()
    assert marker["phase"] == "flash" and marker["stock_versions"] == STOCK_VERSIONS
    assert marker["strata_versions"] == STRATA_VERSIONS   # read from the .hex
    assert tools.flashed == []                    # nothing until the power cycle
    assert any("off and on" in s for s in said)
    inst.boot()
    # IAP boards first, the mainboard (ISP) last, all from the strata set
    assert tools.flashed == [("levelBoard", "strata"),
                             ("heaterBoard", "strata"),
                             ("eBoard", "strata"),
                             ("mainBoardGD", "strata")]
    assert inst.load()["phase"] == "verify"
    # No-motion checks on their own leave it waiting for the motion checks
    assert inst.verify()["phase"] == "verify"
    done = inst.verify(motion=True)
    assert done["phase"] == "done" and done["result"] == "strata"
    assert [c for c, _ in checks.ran] == ["versions", "klipper_ready", "home",
                                          "distance", "vfa_run"]


def test_waiting_for_the_motion_checks_is_not_a_failure(rig):
    m, inst, tools, checks, _ = rig
    inst.install()
    inst.boot()
    inst.verify()
    for _ in range(m.MAX_BOOTS + 2):
        inst.boot()
        assert inst.verify()["phase"] == "verify"
    assert all(f == "strata" for f in tools.firmware.values())


# --------------------------------------------------------------------------
# A check fails: stock goes back


@pytest.mark.parametrize("check", ["versions", "klipper_ready", "home",
                                   "distance", "vfa_run"])
def test_any_failed_check_queues_stock_for_the_next_power_on(rig, check):
    # Jason, 18/12/2026: rollback QUEUES stock, the power cycle flashes it.
    # The old live path (pause Klipper with pkill, which the printer does not
    # have) never paused anything and the level board could not be reached.
    m, inst, tools, checks, said = rig
    inst.install()
    inst.boot()
    flashed = len(tools.flashed)
    checks.fail[check] = "stubbed failure"
    queued = inst.verify(motion=True)
    assert queued["phase"] == "rollback"
    assert len(tools.flashed) == flashed            # nothing flashed live
    assert any("rollback: %s: stubbed failure" % check in l
               for l in queued["log"])
    # The checks run detached: the person is told on the screen
    assert len(tools.prompts) == 1
    assert "off and on" in tools.prompts[0] and "stubbed failure" in tools.prompts[0]
    inst.boot()                                     # the power cycle
    assert all(f == "stock" for f in tools.firmware.values())
    final = inst.verify()
    assert final["phase"] == "done" and final["result"] == "stock"


def test_rollback_asked_for_only_queues_and_says_so(rig):
    m, inst, tools, checks, said = rig
    inst.install()
    inst.boot()
    assert inst.verify(motion=True)["result"] == "strata"
    flashed = len(tools.flashed)
    queued = inst.rollback()
    assert queued["phase"] == "rollback"
    assert len(tools.flashed) == flashed
    assert "off and on" in said[-1]
    assert tools.prompts == []                      # the console says it
    inst.boot()
    assert all(f == "stock" for f in tools.firmware.values())
    assert inst.verify()["result"] == "stock"


def test_there_is_no_live_flash_path():
    # 18/12/2026, on Jason's printer: the live rollback ran `pkill -STOP`,
    # which busybox there does not have. Klipper was never paused,
    # IAPCommand said "Can not connect to board", nothing flashed. There is
    # no Klipper to pause and no bootloader command any more: every flash
    # runs at power-on.
    m = _mod()
    text = SCRIPT.read_text()
    assert "pkill" not in text
    assert "BOOTLOADER" not in text
    for name in ("stop_klipper", "start_klipper", "enter_bootloader"):
        assert not hasattr(m.PrinterTools, name), name


class RealVersionChecks(Checks):
    """The flasher's own check_versions, against boards that report the
    version of whatever set is on them."""

    def __init__(self, tools, mod):
        super().__init__(tools)
        self.real = mod.PrinterChecks(tools)

    def run(self, name, m, expect):
        if name == "versions" and not (expect == "strata"
                                       and name in self.fail):
            self.ran.append((name, expect))
            return self.real.check_versions(m, expect)
        return super().run(name, m, expect)


def _real_checks(rig):
    m, inst, tools, *_ = rig
    inst.checks = RealVersionChecks(tools, m)
    return inst.checks


def _fail_and_roll_back(rig):
    """Install, flash at power-on, a motion check fails: stock goes back."""
    m, inst, tools, checks, said = rig
    inst.boot()
    assert all(f == "strata" for f in tools.firmware.values())
    inst.checks.fail["home"] = "stubbed failure"
    final = inst.verify(motion=True)
    for _ in range(m.MAX_BOOTS + 2):                # power cycles, if needed
        if final["phase"] in ("done", "stuck"):
            break
        inst.boot()
        final = inst.verify()
    return final


def _corrupt(path):
    with open(path, "ab") as f:
        f.write(b":00000001FF\n")


def test_reinstalling_over_the_strata_set_keeps_the_real_stock_versions(rig):
    # 18/12/2026: boards already on a custom set (marker done/<that set>).
    # Installing again recorded the boards' CURRENT versions as "stock", so
    # after a failed check the rollback flashed FlashForge's set correctly and
    # then compared it with the custom set's versions: phase "stuck", "use
    # the USB recovery". Stock is what the stock .hex says, never the boards.
    m, inst, tools, checks, said = rig
    tools.firmware = {b: "strata" for b in tools.firmware}
    _real_checks(rig)
    inst.save({"phase": "done", "result": "strata", "target": "strata",
               "strata_versions": dict(STRATA_VERSIONS),
               "stock_versions": dict(STOCK_VERSIONS), "boots": 0,
               "done": [], "passed": list(m.CHECKS_AUTO + m.CHECKS_MOTION),
               "log": []})
    queued = inst.install()
    assert queued["stock_versions"] == STOCK_VERSIONS
    assert queued["strata_versions"] == STRATA_VERSIONS
    final = _fail_and_roll_back(rig)
    assert final["phase"] == "done" and final["result"] == "stock", final
    assert all(f == "stock" for f in tools.firmware.values())
    assert not any("USB" in s for s in said)


def test_stock_versions_are_read_from_the_stock_hex_not_the_boards(rig):
    # Boards on the strata set and no marker at all (lost): the boards
    # cannot say what stock is.
    m, inst, tools, *_ = rig
    tools.firmware = {b: "strata" for b in tools.firmware}
    _real_checks(rig)
    assert inst.install()["stock_versions"] == STOCK_VERSIONS
    final = _fail_and_roll_back(rig)
    assert final["phase"] == "done" and final["result"] == "stock", final


def test_the_check_wants_every_board_on_the_strata_versions(rig):
    # The small boards report the same as stock; the mainboard must report
    # the patched version, or the patch did not go on.
    m, inst, tools, *_ = rig
    checks = _real_checks(rig)
    marker = inst.install()
    inst.boot()
    tools.firmware["mainBoardGD"] = "stock"         # the mainboard kept stock
    ok, detail = checks.real.check_versions(marker, "strata")
    assert not ok and "mcu" in detail
    tools.firmware["mainBoardGD"] = "strata"
    assert checks.real.check_versions(marker, "strata")[0]


def test_a_damaged_saved_copy_is_repaired_before_stock_goes_back(rig):
    m, inst, tools, *_ = rig
    _real_checks(rig)
    inst.install()
    saved = os.path.join(inst.paths["stock"], "eBoard.hex")
    _corrupt(saved)
    final = _fail_and_roll_back(rig)
    assert final["phase"] == "done" and final["result"] == "stock", final
    assert tools.firmware["eBoard"] == "stock"
    assert m.set_sums(inst.paths["stock"]) == final["stock_sums"]
    assert any("repaired from" in l and l.endswith("1.3.3")
               for l in final["log"]), final["log"]


def test_stock_comes_from_the_built_in_set_when_both_printer_copies_are_bad(rig):
    m, inst, tools, *_ = rig
    _real_checks(rig)
    inst.install()
    import shutil
    shutil.rmtree(inst.paths["stock"])
    _corrupt(os.path.join(inst.paths["control"], "levelBoard.hex"))
    final = _fail_and_roll_back(rig)
    assert final["phase"] == "done" and final["result"] == "stock", final
    assert all(f == "stock" for f in tools.firmware.values())
    builtin = os.path.join(inst.paths["builtin"], "1.3.3")
    assert any(l.endswith(builtin) for l in final["log"]), final["log"]
    assert m.set_sums(inst.paths["stock"]) == m.set_sums(builtin)


def test_a_damaged_flashforge_folder_cannot_decide_what_stock_is(rig):
    # Install on a printer whose FlashForge folder is already damaged: its
    # control version (1.3.3) names the built-in set, so stock is that set.
    m, inst, tools, *_ = rig
    _real_checks(rig)
    _corrupt(os.path.join(inst.paths["control"], "eBoard.hex"))
    queued = inst.install()
    builtin = os.path.join(inst.paths["builtin"], "1.3.3")
    assert queued["stock_sums"] == m.set_sums(builtin)
    assert m.set_sums(inst.paths["stock"]) == m.set_sums(builtin)
    final = _fail_and_roll_back(rig)
    assert final["result"] == "stock" and tools.firmware["eBoard"] == "stock"


def test_an_older_flashforge_version_gets_its_own_built_in_set(rig, tmp_path):
    # A printer on FlashForge 2.0.0 (control 1.3.1) has the older set; the
    # 1.2.9 set covers it, so a rollback puts THAT back, not 2.0.2's.
    m, inst, tools, *_ = rig
    _real_checks(rig)
    control = tmp_path / "prog" / "control" / "1.3.1"
    _hex_set(str(control), "other", tools="control")
    inst.paths["control"] = str(control)
    tools.firmware = {b: "other" for b in tools.firmware}
    queued = inst.install()
    assert queued["stock_versions"] == OTHER_VERSIONS
    final = _fail_and_roll_back(rig)
    assert final["phase"] == "done" and final["result"] == "stock", final
    assert all(f == "other" for f in tools.firmware.values())


def test_a_flashforge_version_with_no_built_in_set_uses_its_own_files(rig, tmp_path):
    m, inst, tools, *_ = rig
    _real_checks(rig)
    VERSIONS["newer"] = {k: v + "-new" for k, v in STOCK_VERSIONS.items()}
    try:
        control = tmp_path / "prog" / "control" / "1.4.0"
        _hex_set(str(control), "newer", tools="control")
        inst.paths["control"] = str(control)
        tools.firmware = {b: "newer" for b in tools.firmware}
        queued = inst.install()
        assert queued["stock_sums"] == m.set_sums(str(control))
        final = _fail_and_roll_back(rig)
        assert final["phase"] == "done" and final["result"] == "stock", final
        assert all(f == "newer" for f in tools.firmware.values())
    finally:
        del VERSIONS["newer"]


def test_missing_flashforge_tools_use_the_built_in_ones(rig):
    m, inst, tools, *_ = rig
    for t in ("IAPCommand", "ISPCommand"):
        os.remove(os.path.join(inst.paths["control"], t))
    inst.install()
    inst.boot()
    assert all(f == "strata" for f in tools.firmware.values())
    assert set(tools.tool_dirs_used) <= {
        os.path.join(inst.paths["builtin"], s) for s in ("1.2.9", "1.3.3")}


def test_flashforge_tools_that_fail_fall_back_to_the_built_in_ones(rig):
    m, inst, tools, *_ = rig
    tools.bad_tools = (inst.paths["control"],)
    _real_checks(rig)
    inst.install()
    final = _fail_and_roll_back(rig)
    assert final["phase"] == "done" and final["result"] == "stock", final
    # The stock set's own release's tools are tried first
    stock_tools = os.path.join(inst.paths["builtin"], "1.3.3")
    assert tools.tool_dirs_used[0] == inst.paths["control"]
    assert stock_tools in tools.tool_dirs_used


def test_no_copy_of_stock_anywhere_refuses_the_install(rig):
    m, inst, tools, *_ = rig
    inst.paths["control"] = None
    inst.paths["builtin"] = None
    with pytest.raises(m.Error):
        inst.install()
    assert inst.load() is None
    assert tools.flashed == []


def test_rollback_with_no_install_behind_it(rig):
    # Boards on the strata set, no marker: BOARD_FIRMWARE_ROLLBACK still
    # knows what stock is and what it reports.
    m, inst, tools, *_ = rig
    tools.firmware = {b: "strata" for b in tools.firmware}
    _real_checks(rig)
    assert inst.rollback()["phase"] == "rollback"
    inst.boot()
    final = inst.verify()
    assert final["phase"] == "done" and final["result"] == "stock", final
    assert final["stock_versions"] == STOCK_VERSIONS


def test_hex_version_reads_the_data_dictionary():
    m = _mod()
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "x.hex")
        with open(p, "wb") as f:
            f.write(_ihex("stock", "eBoard", "?-20261126_203729-mm"))
        assert m.hex_version(p) == "?-20261126_203729-mm"
        # A record far away (option bytes) must not build a huge block
        with open(p, "ab") as f:
            f.write(b":020000041FFFDC\n:01000000AA55\n")
        assert m.hex_version(p) == "?-20261126_203729-mm"
        with open(p, "w") as f:
            f.write(":020000040800F2\n:0400000001020304F2\n:00000001FF\n")
        assert m.hex_version(p) is None


def test_klipper_not_connected_rolls_back_at_the_next_power_on(rig):
    m, inst, tools, checks, said = rig
    inst.install()
    inst.boot()
    tools.connected = False                         # mainboard never answered
    checks.fail["klipper_ready"] = "Klipper did not connect"
    marker = inst.verify()
    assert marker["phase"] == "rollback"
    assert any("off and on" in s for s in said)
    tools.connected = True
    inst.boot()                                     # power-on: boot stage resident
    assert all(f == "stock" for f in tools.firmware.values())
    assert inst.verify()["result"] == "stock"


# --------------------------------------------------------------------------
# Power cuts


@pytest.mark.parametrize("cut_after", [0, 1, 2, 3])
def test_power_cut_while_flashing_resumes_on_the_next_boot(rig, cut_after):
    m, inst, tools, checks, _ = rig
    inst.install()
    tools.cut_after = cut_after
    with pytest.raises(PowerCut):
        inst.boot()
    marker = inst.load()
    assert marker["phase"] == "flash"
    # The board being written when the power went is the one redone first
    assert marker["current"] == ["levelBoard", "heaterBoard", "eBoard",
                                 "mainBoardGD"][cut_after]
    assert marker["done"] == ["levelBoard", "heaterBoard", "eBoard"][:cut_after]
    tools.cut_after = None
    final = _boot_and_verify(inst)
    assert final["result"] == "strata"
    assert all(f == "strata" for f in tools.firmware.values())


def test_a_board_that_never_takes_it_rolls_back_after_max_boots(rig):
    m, inst, tools, checks, _ = rig
    inst.install()
    tools.fail_board["eBoard"] = 10 ** 6
    for _ in range(m.MAX_BOOTS):
        inst.boot()
        assert inst.load()["phase"] == "flash"
    tools.fail_board.clear()
    inst.boot()                                     # one boot too many
    assert all(f == "stock" for f in tools.firmware.values())
    assert inst.verify()["result"] == "stock"


def test_a_flash_that_fails_twice_then_works_is_fine(rig):
    m, inst, tools, checks, _ = rig
    inst.install()
    tools.fail_board["mainBoardGD"] = m.FLASH_TRIES - 1
    assert _boot_and_verify(inst)["result"] == "strata"


def test_power_cut_during_rollback_resumes_the_rollback(rig):
    m, inst, tools, checks, _ = rig
    inst.install()
    inst.boot()
    checks.fail["distance"] = "off by 2x"
    assert inst.verify(motion=True)["phase"] == "rollback"
    tools.calls = 0
    tools.cut_after = 2
    with pytest.raises(PowerCut):
        inst.boot()                                 # the power cycle, cut
    marker = inst.load()
    assert marker["phase"] == "rollback"
    assert marker["done"] == ["levelBoard", "heaterBoard"]
    tools.cut_after = None
    inst.boot()
    assert all(f == "stock" for f in tools.firmware.values())
    assert inst.verify()["result"] == "stock"


def test_rollback_that_never_works_ends_stuck_not_looping(rig):
    m, inst, tools, checks, said = rig
    inst.install()
    inst.boot()
    tools.connected = False
    checks.fail["klipper_ready"] = "no"
    inst.verify()
    tools.fail_board["mainBoardGD"] = 10 ** 6
    for _ in range(m.MAX_BOOTS + 1):
        inst.boot()
    assert inst.load()["phase"] == "stuck"
    calls = tools.calls
    inst.boot()
    assert tools.calls == calls                     # stuck does nothing more
    # ...until a person asks again (and switches it off and on)
    tools.fail_board.clear()
    tools.connected = True
    assert inst.rollback()["phase"] == "rollback"
    inst.boot()
    assert inst.verify()["result"] == "stock"


# Jason, 18/12/2026: a stuck rollback tries a few power-ons, then stops and
# says WHY (which board, what it said) and what to do next, "so you've got
# something to go off": BOARD_FIRMWARE_ROLLBACK once more, then FlashForge's
# stock package from a USB stick.

def _stuck_by_flash(rig, board="levelBoard"):
    m, inst, tools, checks, said = rig
    inst.install()
    inst.boot()
    tools.connected = False
    checks.fail["klipper_ready"] = "no"
    inst.verify()                                   # -> rollback, queued
    tools.fail_board[board] = 10 ** 6
    for _ in range(m.MAX_BOOTS + 1):
        inst.boot()
    return inst.load()


def test_stuck_says_which_board_failed_and_what_it_said(rig):
    m, inst, tools, checks, said = rig
    final = _stuck_by_flash(rig)
    assert final["phase"] == "stuck"
    assert final["why"]["board"] == "levelBoard"
    assert final["why"]["step"] == "flash"
    assert "no answer from levelBoard on /dev/ttyS7" in final["why"]["detail"]
    text = said[-1]
    assert "levelBoard" in text and "no answer from levelBoard" in text
    assert "%d" % m.MAX_BOOTS in text               # how many tries it had


def test_stuck_says_what_to_do_next(rig):
    m, inst, tools, checks, said = rig
    final = _stuck_by_flash(rig)
    for text in (said[-1], final["advice"]):
        assert "BOARD_FIRMWARE_ROLLBACK" in text
        assert "USB" in text and "FlashForge" in text


def test_stuck_shows_on_the_screen_at_every_power_on_without_flashing(rig):
    m, inst, tools, checks, said = rig
    _stuck_by_flash(rig)
    calls = tools.calls
    before = len(tools.prompts)                     # the failed check's dialog
    tools.connected = True
    for n in (1, 2):
        inst.boot()
        inst.verify()                               # ff-startup, Klipper up
        assert len(tools.prompts) == before + n
        assert "levelBoard" in tools.prompts[-1]
        assert "USB" in tools.prompts[-1]
    assert tools.calls == calls                     # told, never re-flashed
    assert inst.load()["phase"] == "stuck"


def test_stuck_after_stock_went_on_but_its_check_failed_says_so(rig):
    # Every board took the stock file, but Klipper cannot reach one of them:
    # the reason is Klipper's own words, not "the boards refused".
    m, inst, tools, checks, said = rig
    inst.install()
    inst.boot()
    checks.fail["home"] = "stubbed failure"
    checks.fail_stock["klipper_ready"] = (
        "Klipper: mcu 'levelboard': Unable to connect")
    assert inst.verify(motion=True)["phase"] == "rollback"
    inst.boot()                                     # stock flashed
    assert all(f == "stock" for f in tools.firmware.values())
    final = inst.verify()
    assert final["phase"] == "verify_stock"
    for _ in range(m.MAX_BOOTS + 1):
        inst.boot()
        final = inst.verify()
    assert final["phase"] == "stuck"
    assert final["why"]["step"] == "check"
    assert "Unable to connect" in final["why"]["detail"]
    text = said[-1]
    assert "Unable to connect" in text
    assert "refused" not in text
    assert "USB" in text


def test_status_puts_the_reason_first_in_plain_words(rig):
    m, inst, tools, checks, said = rig
    final = _stuck_by_flash(rig)
    first = m.summary(final).splitlines()[0]
    assert "stuck" in first.lower() and "levelBoard" in first
    assert m.summary(None).startswith("No board firmware")


def test_flash_tool_output_becomes_a_short_reason():
    m = _mod()
    out = "IAP start\n\nwaiting for Ready...\nERROR: no response from board\n\n"
    assert m.flash_detail(out, "/dev/ttyS7") == "ERROR: no response from board"
    assert "nothing" in m.flash_detail("", "/dev/ttyS7")
    assert "/dev/ttyS7" in m.flash_detail("  \n", "/dev/ttyS7")
    assert len(m.flash_detail("x" * 1000, "/dev/ttyS7")) <= 200


def test_power_cut_after_the_last_board_before_the_phase_moves_on(rig):
    m, inst, tools, checks, _ = rig
    inst.install()
    real = inst._phase

    def cut(mk, phase, **extra):
        if phase == "verify":
            raise PowerCut()
        return real(mk, phase, **extra)
    inst._phase = cut
    with pytest.raises(PowerCut):
        inst.boot()
    inst._phase = real
    assert inst.load()["phase"] == "flash"         # all done, still flash
    flashed = len(tools.flashed)
    assert _boot_and_verify(inst)["result"] == "strata"
    assert len(tools.flashed) == flashed           # nothing flashed twice


# --------------------------------------------------------------------------
# Refusals


def test_refuses_while_printing(rig):
    m, inst, tools, *_ = rig
    tools.state = "printing"
    with pytest.raises(m.Error):
        inst.install()
    assert inst.load() is None


def test_refuses_a_tampered_set(rig, tmp_path):
    m, inst, *_ = rig
    with open(os.path.join(inst.paths["strata"], "eBoard.hex"), "ab") as f:
        f.write(b"x")
    with pytest.raises(m.Error):
        inst.install()
    assert inst.load() is None


def test_refuses_a_second_install_while_one_is_running(rig):
    m, inst, *_ = rig
    inst.install()
    with pytest.raises(m.Error):
        inst.install()


S6 = ROOT / "pkgs" / "strata-core" / "payload" / "etc" / "s6-rc" / "source"
EXTRAS = ROOT / "pkgs" / "klipper" / "payload" / "klipper" / "klippy" / "extras"


def test_the_recipe_is_still_gated_on_its_flag():
    conf = (ROOT / "pkgs" / "board-firmware" / "pkg.conf").read_text()
    assert "PKG_WHEN='[ \"${BUILD_BOARD_FW:-0}\" = \"1\" ]'" in conf


STRATA_MAINBOARD_SHA256 = "d05feaa4bbfb11a1c9e6ba50bbc401cf6153851d7919d5fdea5163cd465bf5f1"


def test_the_strata_set_is_flashforges_with_our_mainboard_patch():
    # Jason, 18/12/2026, printing on the hand-flashed patched stock mainboard:
    # "That is it. There's perfect quality again. Put that firmware in our
    # printer firmware as the custom stepper firmware." The recipe builds the
    # set from FlashForge's control 1.3.3 files and tools/mainboard-patch,
    # and the mainboard must be the very file proven on the printer.
    recipe = (ROOT / "pkgs" / "board-firmware" / "build.sh").read_text()
    assert "STRATA_FROM=1.3.3" in recipe
    assert "STRATA_MAINBOARD_SHA256=%s" % STRATA_MAINBOARD_SHA256 in recipe
    assert '"$ROOT/tools/mainboard-patch/build.sh"' in recipe
    assert 'pkg_stage "$_set" "board-firmware/strata"' in recipe
    patch = ROOT / "tools" / "mainboard-patch"
    for f in ("build.sh", "hook.S", "cave.S", "patch.ld", "make_patched.py"):
        assert (patch / f).is_file(), f
    # The patch sources are in the cache key, or a warm tree keeps old hex
    conf = (ROOT / "pkgs" / "board-firmware" / "pkg.conf").read_text()
    assert "tools/mainboard-patch" in conf
    # What assembles it is pinned, not "whatever bookworm has today"
    docker = (ROOT / "docker" / "Dockerfile.build").read_text()
    assert "binutils-arm-none-eabi=" in docker


def test_nothing_of_opencreators_is_left():
    # Jason, 18/12/2026: "remove everything of theirs, all of it... Not a
    # single line of their code goes into this firmware." The board
    # firmware, its host extras, the bootloader command, the drying box
    # driver and the settings block are gone; set aside outside the repo.
    extras = ROOT / "pkgs" / "klipper" / "payload" / "klipper" / "klippy" / "extras"
    for f in ("mclib_oc.py", "mclib_ripple.py", "c5_mcu_flash.py", "ff_dryer.py"):
        assert not (extras / f).exists(), f
    assert not (CONFIG / "ff-dryer.cfg").exists()
    assert "ff-dryer.cfg" not in (CONFIG / "printer.base.cfg").read_text()
    m = _mod()
    for name in ("OC_OVERRIDES", "BLOCK_BEGIN", "with_block", "strip_block"):
        assert not hasattr(m, name), name
    hits = []
    for top in ("pkgs", "bin", "tools", "docker"):
        for p in (ROOT / top).rglob("*"):
            if not p.is_file() or "__pycache__" in p.parts \
                    or p.stat().st_size > 2_000_000:
                continue
            try:
                text = p.read_text(encoding="utf-8").lower()
            except (UnicodeDecodeError, OSError):
                continue
            if "opencreator" in text or "kalico" in text:
                hits.append(str(p.relative_to(ROOT)))
    for f in ("versions.env", "config.env"):
        if "kalico" in (ROOT / f).read_text().lower():
            hits.append(f)
    assert not hits, hits


# What each stock set's boards report, read out of FlashForge's own .hex on
# 18/12/2026. The 1.3.3 strings are also what Jason's boards reported on stock
# (the marker on his printer, recorded by the boards themselves on 17/12).
STOCK_SET_VERSIONS = {
    # 18/12/2026: FlashForge's older releases, from FlashForge's own page and
    # Parallel-7's mirror (files.flashforge.dev), each a set of its own.
    # 1.2.5 and 1.2.6 report the same versions from different files.
    "1.1.7": {"eboard": "?-20260325_115504-ubuntu",
              "eheaterboard": "?-20260203_110843-ubuntu",
              "levelboard": "?-20260325_115714-ubuntu",
              "mcu": "?-20260313_183805-ubuntu"},
    "1.2.3": {"eboard": "?-20260602_130217-zhengxiaomming",
              "eheaterboard": "?-20260602_130605-zhengxiaomming",
              "levelboard": "?-20260602_130720-zhengxiaomming",
              "mcu": "?-20260602_150429-zhengxiaomming"},
    "1.2.5": {"eboard": "?-20260602_130217-zhengxiaomming",
              "eheaterboard": "?-20260602_130605-zhengxiaomming",
              "levelboard": "?-20260609_102247-zhengxiaomming",
              "mcu": "?-20260529_142047-ubuntu"},
    "1.2.6": {"eboard": "?-20260602_130217-zhengxiaomming",
              "eheaterboard": "?-20260602_130605-zhengxiaomming",
              "levelboard": "?-20260609_102247-zhengxiaomming",
              "mcu": "?-20260529_142047-ubuntu"},
    "1.2.9": {"eboard": "?-20260626_094517-DESKTOP-OQU99DN",
              "eheaterboard": "?-20260602_130605-zhengxiaomming",
              "levelboard": "?-20260609_102247-zhengxiaomming",
              "mcu": "?-20260529_142047-ubuntu"},
    "1.3.3": {"eboard": "?-20261126_203729-mm-virtual-machine",
              "eheaterboard": "?-20261126_203854-mm-virtual-machine",
              "levelboard": "?-20261126_204806-mm-virtual-machine",
              "mcu": "?-20260529_142047-ubuntu"},
}


def test_every_stock_set_is_pinned_fetched_and_covered():
    env = (ROOT / "versions.env").read_text()
    sets = re.search(r'^STOCK_BOARD_SETS="([^"]*)"', env, re.M).group(1).split()
    ids = [s.split(":")[0] for s in sets]
    assert ids == sorted(STOCK_SET_VERSIONS, key=lambda v: [int(n) for n in v.split(".")])
    for s in sets:
        f = s.split(":")
        sid, name, sha = f[:3]
        assert len(f) in (3, 4), s
        if len(f) == 4:                              # where the package lives
            assert f[3] in ("flashforge", "parallel7"), s
        assert re.fullmatch(r"Creator5(Pro)?-[\d.]+-%s(-\d{8})?\.tgz" % re.escape(sid), name), s
        assert re.fullmatch(r"[0-9a-f]{64}", sha), s
    recipe = (ROOT / "pkgs" / "board-firmware" / "build.sh").read_text()
    covered = []
    for sid in ids:
        pins = re.search(r"^    %s\) cat <<'EOF'\n(.*?)^EOF$" % re.escape(sid),
                         recipe, re.M | re.S).group(1).split("\n")
        names = sorted(l.split()[1] for l in pins if l.strip())
        assert names == sorted(["eBoard.hex", "heaterBoard.hex", "levelBoard.hex",
                                "mainBoardGD.hex", "IAPCommand", "ISPCommand"])
        cov = re.search(r'^    %s\) echo "([^"]*)" ;;' % re.escape(sid),
                        recipe, re.M).group(1).split()
        assert sid in cov
        covered += cov
    # A control version names one set, or the flasher could pick either
    assert len(covered) == len(set(covered)), covered
    fetch = (ROOT / "bin" / "fetch-assets.sh").read_text()
    assert "for _s in $STOCK_BOARD_SETS; do" in fetch
    assert 'pkg_stage "$_stock" "board-firmware/stock"' in recipe


def test_every_stock_set_url_is_built_the_way_its_host_lays_files_out():
    # Runs fetch-assets' own stock loop with `get` swapped for an echo, so a
    # bad URL fails here rather than as a 404 inside `make vendor`.
    # Parallel-7: <base>/creator-5[-pro]/<FF ver>-<set>/<file>
    # FlashForge:  <base>/C5[P]%E5%9B%BA%E4%BB%B6/<file>
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("needs bash")
    fetch = (ROOT / "bin" / "fetch-assets.sh").read_text()
    loop = re.search(r"^    for _s in \$STOCK_BOARD_SETS; do\n.*?^    done$",
                     fetch, re.M | re.S).group(0)
    loop = re.sub(r"^\s*get .*$", '        echo "$_url"', loop, flags=re.M)
    script = '. ./versions.env\n' + loop + '\n'
    out = subprocess.run([bash, "-c", script], cwd=ROOT, capture_output=True,
                         text=True, check=True).stdout.split()
    env = (ROOT / "versions.env").read_text()
    sets = re.search(r'^STOCK_BOARD_SETS="([^"]*)"', env, re.M).group(1).split()
    assert len(out) == len(sets)
    for s, url in zip(sets, out):
        f = s.split(":")
        name, where = f[1], (f[3] if len(f) == 4 else "")
        pro = name.startswith("Creator5Pro-")
        ver = re.match(r"Creator5(?:Pro)?-(\d+(?:\.\d+)*-\d+(?:\.\d+)*)", name).group(1)
        if where == "parallel7":
            want = "https://files.flashforge.dev/firmware/%s/%s/%s" % (
                "creator-5-pro" if pro else "creator-5", ver, name)
        elif where == "flashforge":
            want = ("https://flashforge-resource.oss-us-east-1.aliyuncs.com/%s"
                    "%%E5%%9B%%BA%%E4%%BB%%B6/%s" % ("C5P" if pro else "C5", name))
        else:
            assert url.endswith("/" + name), url
            continue
        assert url == want, (s, url)


def test_the_built_package_carries_every_stock_set():
    # After `make packages`: the sets as they will land on the printer, each
    # passing the flasher's own check, covering its control versions, and
    # reporting the versions FlashForge's boards report.
    built = sorted((ROOT / "work" / "pkg" / "board-firmware").rglob(
        "board-firmware/stock"))
    built = [p for p in built if p.is_dir() and "/out/" in p.as_posix()] or built
    if not built:
        pytest.skip("board-firmware not built (make packages PKG=board-firmware)")
    m = _mod()
    root = str(built[0])
    sets = m.builtin_sets(root)
    assert sorted(os.path.basename(s) for s in sets) == sorted(STOCK_SET_VERSIONS)
    for folder in sets:
        sid = os.path.basename(folder)
        assert sid in m.covers(folder)
        got = {mcu: m.hex_version(os.path.join(folder, h))
               for _, h, _, _, mcu in m.BOARDS}
        assert got == STOCK_SET_VERSIONS[sid], (sid, got)
        for t in m.TOOL_NAMES:
            assert os.access(os.path.join(folder, t), os.X_OK) or os.name == "nt"


def test_the_built_package_carries_the_strata_set():
    # After `make packages`: the set as it lands on the printer. FlashForge
    # 1.3.3's small boards untouched, the mainboard the file proven on the
    # printer, reporting the version the flasher's check expects.
    built = sorted((ROOT / "work" / "pkg" / "board-firmware").rglob(
        "board-firmware/strata"))
    built = [p for p in built if p.is_dir()]
    if not built:
        pytest.skip("board-firmware not built (make packages PKG=board-firmware)")
    m = _mod()
    folder = str(built[0])
    m.check_set(folder)
    got = {mcu: m.hex_version(os.path.join(folder, h))
           for _, h, _, _, mcu in m.BOARDS}
    assert got == dict(STOCK_SET_VERSIONS["1.3.3"],
                       mcu="?-20260529_142047-strata"), got
    assert m.sha256(os.path.join(folder, "mainBoardGD.hex")) == STRATA_MAINBOARD_SHA256
    stock = os.path.join(os.path.dirname(folder), "stock", "1.3.3")
    for h in ("eBoard.hex", "heaterBoard.hex", "levelBoard.hex"):
        assert m.sha256(os.path.join(folder, h)) == m.sha256(os.path.join(stock, h)), h


def test_the_release_installs_the_package():
    # 2.0.0's first build made the .apk and never installed it: the payload
    # roots did not name it, so no printer ever had strata-board-fw.
    text = (ROOT / "bin" / "payload.sh").read_text()
    roots = re.search(r'^MOD_ROOTS="(.*?)"', text, re.M | re.S).group(1)
    assert "strata-board-firmware" in roots.split()


def _registered_names():
    """Every command name our Klipper extras register, by file.

    Literal names, and ('NAME', handler, desc) tuples an extra loops over.
    ff_print only takes over existing commands (register_command(cmd, None)),
    which Klipper already accepted.
    """
    found = {}
    for path in sorted(EXTRAS.glob("*.py")):
        text = path.read_text()
        names = set(re.findall(
            r"register_(?:mux_)?command\(\s*['\"]([^'\"]+)['\"]", text))
        if re.search(r"register_command\(\s*(?:name|cmd)\s*,\s*(?!None)", text):
            names |= set(re.findall(
                r"\(\s*'([A-Z_][A-Z0-9_]*)'\s*,\s*self\.cmd_", text))
        if names:
            found[path.name] = names
    return found


def test_every_extra_command_name_passes_klippers_own_check():
    # 17/12/2026: an extra registered a name with a digit as its second
    # character, which mainline Klipper refuses ("Can't register ... as it is
    # an invalid name"), and Klipper stopped at config load on the printer.
    # The old test only checked the file shipped. This runs every name
    # through register_command from the gcode.py we actually ship.
    gcode_py = ROOT / "work" / "pkg" / "klipper" / "klipper" / "klippy" / "gcode.py"
    if not gcode_py.is_file():
        pytest.skip("klipper not built (make packages PKG=klipper)")
    src = gcode_py.read_text()
    start = src.index("    def is_traditional_gcode(")
    end = src.index("    def register_mux_command(")
    ns = {}
    exec("class GCodeDispatch:\n" + src[start:end], ns)

    class ConfigError(Exception):
        pass

    class Printer:
        def config_error(self, msg):
            return ConfigError(msg)

    def dispatcher():
        d = ns["GCodeDispatch"]()
        d.printer = Printer()
        d.ready_gcode_handlers = {}
        d.base_gcode_handlers = {}
        d.gcode_help = {}
        d._build_status_commands = lambda: None
        d._get_extended_params = lambda p: p
        return d

    # The check itself: that name must still be refused, or this test is not
    # testing anything.
    with pytest.raises(ConfigError):
        dispatcher().register_command("C5_TEST", lambda g: None)

    found = _registered_names()
    assert found, "no extra registers a command?"
    bad = []
    for fname, names in found.items():
        for name in sorted(names):
            try:
                dispatcher().register_command(name, lambda g: None)
            except ConfigError as err:
                bad.append("%s: %s" % (fname, err))
    assert not bad, bad


def test_flash_commands_are_flashforges_own():
    # /usr/prog/PROGRAM/control/1.3.3/run.sh on a Creator 5 Pro.
    m = _mod()
    c = "/ctl"
    assert m.flash_argv(c, "ISP", "/x/mainBoardGD.hex", "/dev/ttyS2") == [
        "/ctl/ISPCommand", "/x/mainBoardGD.hex"]
    assert m.flash_argv(c, "IAP", "/x/eBoard.hex", "/dev/ttyS5") == [
        "/ctl/IAPCommand", "/x/eBoard.hex", "/dev/ttyS5", "115200", "460800"]
    assert m.flash_argv(c, "IAP", "/x/heaterBoard.hex", "/dev/ttyS4") == [
        "/ctl/IAPCommand", "/x/heaterBoard.hex", "/dev/ttyS4"]
    assert m.flash_argv(c, "IAP", "/x/levelBoard.hex", "/dev/ttyS7") == [
        "/ctl/IAPCommand", "/x/levelBoard.hex", "/dev/ttyS7"]


def test_flash_success_is_read_from_the_tools_real_output():
    # Lines from a printer's own UPDATA_*.log. The levelBoard's IAP run has
    # no "STM32Write: success" line, only sendFileSuccessful.
    m = _mod()
    level = "stm32.c sendFileSuccessful:\nrr=0, r=0\nSTM32iap finished NA.\n"
    gd = "STM32 Verity success.\nstm32 reset\nSTM32isp finished successfully.\n"
    assert m.FLASH_OK["IAP"].search(level)
    assert m.FLASH_OK["ISP"].search(gd)
    assert not m.FLASH_OK["IAP"].search("Waiting for serial frame\nSTM32iap finished NA.\n")
    assert not m.FLASH_OK["ISP"].search("Connected to board.\nSTM32-Erase: OK\n")


def test_boot_flashes_before_the_boards_are_woken():
    assert (S6 / "mcu-bringup" / "dependencies.d" / "board-fw").is_file()
    assert (S6 / "board-fw" / "type").read_text().strip() == "oneshot"
    # Minutes for four boards; mcu-bringup keeps its own minute.
    assert int((S6 / "board-fw" / "timeout-up").read_text()) >= 1800000
    assert (S6 / "mcu-bringup" / "timeout-up").read_text().strip() == "60000"
    up = (S6 / "board-fw" / "up").read_text()
    assert "strata-board-fw boot" in up
    assert up.rstrip().endswith('exit 0\n"') or up.rstrip().endswith('exit 0"')


def test_the_checks_run_after_klipper_without_holding_the_screen():
    up = (S6 / "ff-startup" / "up").read_text()
    assert "strata-board-fw --detach verify" in up
    assert up.index("ff-startup.py") < up.index("strata-board-fw --detach verify")


def test_only_a_person_queues_a_flash():
    # Nothing at boot installs; the one `install` is the touchscreen macro.
    hits = []
    for p in (ROOT / "pkgs").rglob("*"):
        if p.is_file() and p.suffix in (".sh", ".py", ".cfg", ".conf", "") \
                and p.stat().st_size < 2_000_000:
            try:
                text = p.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            code = "\n".join(l for l in text.splitlines()
                             if not l.lstrip().startswith("#"))
            if re.search(r"strata-board-fw(\.py)? install", code):
                hits.append(p.name)
    assert hits == ["ff-update.cfg"], hits


def test_the_macros_that_send_gcode_run_detached():
    cfg = (CONFIG / "ff-update.cfg").read_text()
    assert "strata-board-fw --detach verify --motion" in cfg
    # Rollback only queues, so it runs in the console where its "switch the
    # printer off and on" can be read
    assert "command: /usr/data/strata/bin/strata-board-fw rollback" in cfg
    assert "--detach rollback" not in cfg
    for macro in ("BOARD_FIRMWARE_INSTALL", "BOARD_FIRMWARE_STATUS",
                  "BOARD_FIRMWARE_CHECK_MOTION", "BOARD_FIRMWARE_ROLLBACK"):
        assert "[gcode_macro %s]" % macro in cfg
