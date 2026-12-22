"""The rescue stick (installer/rescue.sh), run against a fake printer.

The script is run for real, by a POSIX shell, over a throwaway tree laid out
like the printer's /usr/prog and /usr/data, with the stick beside it. Only two
things differ from a printer: RESCUE_ROOT points every path at that tree, and
uname/reboot are stand-ins (a fake reboot records that it was asked and
returns, which is also how the "reboot did not happen" path is covered).

The md5 gate is the one constant a fake tree cannot satisfy -- no fake
app_startup.sh hashes to FlashForge's -- so the copy put on the fake stick has
the fake's md5 added to its list. Everything else is the shipped file byte for
byte. test_known_versions_are_well_formed covers the list itself.

busybox ash is what the printer runs; dash is used where there is no busybox,
as in the build image. Both are POSIX shells without bash's extensions, and
qa/static/test_shell_syntax.py separately holds the script to dash's dialect.
"""

import hashlib
import io
import os
import re
import shutil
import subprocess
import zipfile

import pytest

from lib.paths import ROOT

SCRIPT = ROOT / "installer" / "rescue.sh"
CHOICE = ROOT / "installer" / "rescue.txt"
BUILDER = ROOT / "bin" / "rescue-stick.sh"

STRATA_FW = "#!/bin/sh\n# strata firmwareExe\n"
STRATA_START = "#!/bin/sh\n# strata start.sh\n"
STOCK_FW = b"\x7fELF stock firmwareExe"
STOCK_START = "#!/bin/sh\n# flashforge start.sh\n"


def _shell():
    if shutil.which("busybox"):
        return ["busybox", "ash"]
    if shutil.which("dash"):
        return ["dash"]
    pytest.fail("neither busybox nor dash is installed, so the rescue script "
                "could not be run as the printer runs it. The build image has "
                "dash: run `make qa-static`.")


class Printer:
    """A fake printer tree and a stick, and a way to boot the stick on it."""

    def __init__(self, root, layout="2.0", arch="mips"):
        self.root = root
        self.prog = root / "usr" / "prog"
        self.data = root / "usr" / "data"
        self.stick = root / "mnt"
        self.bin = root / "fakebin"
        self.sw = self.prog / "PROGRAM" / "software"

        # FlashForge's own copy of what it installed.
        ver = self.sw / ("2.0.2" if layout == "2.0" else "1.9.7")
        (ver / "klipper").mkdir(parents=True)
        if layout == "2.0":
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr("firmwareExe", STOCK_FW)
            (ver / "firmwareExe.zip").write_bytes(buf.getvalue())
        else:
            (ver / "firmwareExe").write_bytes(STOCK_FW)
        # Where each version's own run.sh copies the start script from --
        # 2.0.x from klipper/, 1.9.7 from the top of the folder (the replica
        # run against the real 1.9.7 tree is what showed the difference).
        if layout == "2.0":
            (ver / "klipper" / "start.sh").write_text(STOCK_START)
        else:
            (ver / "start.sh").write_text(STOCK_START)
        (self.prog / "PROGRAM" / "control" / "1.3.3").mkdir(parents=True)

        # Strata, linked in the way strata-link-prog.sh links it.
        strata_prog = self.data / "strata" / "prog"
        strata_prog.mkdir(parents=True)
        (strata_prog / "firmwareExe").write_text(STRATA_FW)
        (strata_prog / "start.sh").write_text(STRATA_START)
        (self.prog / "klipper").mkdir(parents=True)
        os.symlink(strata_prog / "firmwareExe", self.sw / "firmwareExe")
        os.symlink(strata_prog / "start.sh", self.prog / "klipper" / "start.sh")

        self.app_startup = self.prog / "app_startup.sh"
        self.app_startup.write_text("#!/bin/sh\nMACHINE=Creator5Pro\n")

        (self.data / "logs").mkdir(parents=True)
        (self.data / "logs" / "printer.log").write_text("klippy says hello\n")
        (self.data / "strata-install.log").write_text("installed\n")

        self.stick.mkdir()
        self.bin.mkdir()
        self._tool("uname", "echo %s" % arch)
        self._tool("reboot", 'echo "$@" >> "%s"' % (root / "rebooted"))
        self.choose("logs")
        self.install_script(known=True)

    def _tool(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\n%s\n" % body)
        path.chmod(0o755)

    def install_script(self, known):
        text = SCRIPT.read_text()
        if known:
            md5 = hashlib.md5(self.app_startup.read_bytes()).hexdigest()
            text = text.replace("KNOWN_APP_STARTUP='",
                                "KNOWN_APP_STARTUP='%s Fake-0.0\n" % md5, 1)
        (self.stick / "runFirmwareExe.sh").write_text(text)

    def choose(self, word_or_text):
        text = CHOICE.read_text()
        if "\n" in word_or_text or "﻿" in word_or_text:
            (self.stick / "rescue.txt").write_text(word_or_text, newline="")
        else:
            (self.stick / "rescue.txt").write_text(
                re.sub(r"(?m)^logs$", word_or_text, text))

    def boot(self):
        env = dict(os.environ, RESCUE_ROOT=str(self.root),
                   PATH="%s:%s" % (self.bin, os.environ["PATH"]))
        done = subprocess.run(
            _shell() + [str(self.stick / "runFirmwareExe.sh"), "Creator5Pro", "0029"],
            env=env, capture_output=True, text=True, timeout=60)
        return done

    @property
    def rebooted(self):
        return (self.root / "rebooted").exists()

    def report(self, n=1):
        return self.stick / "strata-rescue" / ("report-%d" % n)

    def result(self, n=1):
        return (self.report(n) / "RESULT.txt").read_text()

    def choice_word(self):
        lines = [l for l in (self.stick / "rescue.txt").read_text().splitlines()
                 if l.strip() and not l.lstrip().startswith("#")]
        return lines[-1]


@pytest.fixture
def printer(tmp_path):
    return Printer(tmp_path)


def _strata_untouched(p):
    assert (p.sw / "firmwareExe").is_symlink()
    assert (p.prog / "klipper" / "start.sh").is_symlink()
    assert (p.data / "strata" / "prog" / "firmwareExe").read_text() == STRATA_FW


# ------------------------------------------------------------------ logs ---

def test_logs_are_saved_and_nothing_changes(printer):
    done = printer.boot()
    assert done.returncode != 0, "exit 0 makes app_startup.sh sleep for ever"
    assert not printer.rebooted
    files = printer.report() / "files"
    assert (files / "usr_data_logs_printer.log").read_text() == "klippy says hello\n"
    assert (files / "usr_data_strata-install.log").read_text() == "installed\n"
    assert "== uname -a" in (printer.report() / "printer.txt").read_text()
    assert "Nothing on the printer was changed" in printer.result()
    _strata_untouched(printer)


def test_each_boot_gets_its_own_report(printer):
    printer.boot()
    printer.boot()
    assert printer.report(1).is_dir() and printer.report(2).is_dir()


def test_an_unknown_word_only_saves_logs(printer):
    printer.choose("reinstall")
    done = printer.boot()
    assert done.returncode != 0 and not printer.rebooted
    assert "not logs, stock or strata" in printer.result()
    _strata_untouched(printer)


def test_not_a_printer_does_nothing(tmp_path):
    p = Printer(tmp_path, arch="x86_64")
    done = p.boot()
    assert done.returncode != 0
    assert not (p.stick / "strata-rescue").exists()


# ----------------------------------------------------------------- stock ---

@pytest.mark.parametrize("layout", ["2.0", "1.9"])
def test_stock_puts_flashforges_screen_back(tmp_path, layout):
    p = Printer(tmp_path, layout=layout)
    p.choose("stock")
    done = p.boot()
    assert done.returncode != 0, done.stdout + done.stderr
    assert p.rebooted, p.result()
    fw = p.sw / "firmwareExe"
    assert not fw.is_symlink() and fw.read_bytes() == STOCK_FW
    assert os.access(str(fw), os.X_OK)
    start = p.prog / "klipper" / "start.sh"
    assert not start.is_symlink() and start.read_text() == STOCK_START
    # Replaced the links, never wrote through them into Strata's files.
    assert (p.data / "strata" / "prog" / "firmwareExe").read_text() == STRATA_FW
    assert (p.data / "strata" / "prog" / "start.sh").read_text() == STRATA_START
    assert "stock done" in p.result()
    assert not (p.sw / ".rescue-new").exists()


def test_after_a_repair_the_stick_goes_back_to_logs(printer):
    printer.choose("stock")
    printer.boot()
    assert printer.choice_word() == "logs"
    # The explanation stays in the file.
    assert "STRATA RESCUE STICK" in (printer.stick / "rescue.txt").read_text()
    # So the next boot, stick still in, changes nothing and does not reboot.
    (printer.root / "rebooted").unlink()
    done = printer.boot()
    assert done.returncode != 0 and not printer.rebooted


def test_notepad_line_endings_and_bom_are_read(printer):
    printer.choose("﻿# edited in Notepad\r\nStock\r\n")
    printer.boot()
    assert printer.rebooted
    assert not (printer.sw / "firmwareExe").is_symlink()


def test_stock_refuses_when_the_start_script_has_no_copy(printer):
    (printer.sw / "2.0.2" / "klipper" / "start.sh").unlink()
    printer.choose("stock")
    done = printer.boot()
    assert done.returncode != 0 and not printer.rebooted
    assert "did not finish" in printer.result()
    # Neither file changed: no half-stock printer.
    _strata_untouched(printer)


def test_stock_refuses_without_flashforges_program(printer):
    (printer.sw / "2.0.2" / "firmwareExe.zip").unlink()
    printer.choose("stock")
    done = printer.boot()
    assert done.returncode != 0 and not printer.rebooted
    assert "did not finish" in printer.result()
    assert (printer.sw / "firmwareExe").is_symlink()


# ---------------------------------------------------------------- strata ---

def _installer(p, code):
    folder = p.stick / "strata"
    folder.mkdir()
    (folder / "runFirmwareExe.sh").write_text(
        '#!/bin/sh\necho "$@" > "%s"\nexit %d\n' % (p.root / "installer-args", code))


def test_strata_runs_the_installer_on_the_stick(printer):
    _installer(printer, 0)
    printer.choose("strata")
    done = printer.boot()
    assert done.returncode != 0
    assert (printer.root / "installer-args").read_text().split() == ["Creator5Pro", "0029"]
    assert printer.rebooted
    assert printer.choice_word() == "logs"


def test_a_failed_reinstall_does_not_reboot_or_reset(printer):
    _installer(printer, 1)
    printer.choose("strata")
    done = printer.boot()
    assert done.returncode != 0 and not printer.rebooted
    assert "code 1" in printer.result()
    assert printer.choice_word() == "strata"


def test_strata_without_the_folder_says_so(printer):
    printer.choose("strata")
    done = printer.boot()
    assert done.returncode != 0 and not printer.rebooted
    assert "no Strata package" in printer.result()


# ----------------------------------------------------------------- gates ---

def test_a_pending_board_update_blocks_a_repair(printer):
    (printer.prog / "PROGRAM" / "control" / "1.3.3" / "Update").write_text("")
    printer.choose("stock")
    done = printer.boot()
    assert done.returncode != 0 and not printer.rebooted
    assert "board update is waiting" in printer.result()
    assert (printer.report() / "files" / "usr_data_logs_printer.log").exists()
    _strata_untouched(printer)


def test_an_unknown_flashforge_version_blocks_a_repair(printer):
    printer.install_script(known=False)
    printer.choose("stock")
    done = printer.boot()
    assert done.returncode != 0 and not printer.rebooted
    assert "not one the rescue stick knows" in printer.result()
    _strata_untouched(printer)


def test_the_printer_is_not_rebooted_when_the_choice_cannot_be_reset(printer):
    printer.choose("stock")
    # A directory where the new rescue.txt is written stands in for a stick
    # that refuses the write -- and, unlike a read-only file, holds as root.
    (printer.stick / "rescue.txt.new").mkdir()
    done = printer.boot()
    assert done.returncode != 0
    assert not printer.rebooted
    assert "could not be set back" in printer.result()
    assert printer.choice_word() == "stock"


# ------------------------------------------------------------ the contract ---

def test_never_exits_zero_anywhere():
    """exit 0 is app_startup.sh's cue to sleep 100000: every exit is 1."""
    # Shell exits are statements of their own; the `exit` inside the awk
    # programs (an awk exit, not the script's) never starts a line.
    exits = [l.split()[1] for l in SCRIPT.read_text().splitlines()
             if l.strip().startswith("exit")]
    assert exits and set(exits) == {"1"}, exits


def test_known_versions_are_well_formed():
    block = re.search(r"KNOWN_APP_STARTUP='([^']*)'", SCRIPT.read_text()).group(1)
    rows = [l.split() for l in block.splitlines()]
    assert len(rows) >= 4
    for row in rows:
        assert len(row) == 2 and re.fullmatch(r"[0-9a-f]{32}", row[0]), row


def test_known_versions_include_the_stock_package_this_tree_was_built_from():
    """work/software is the stock software component bin/unpack.sh opened."""
    startup = ROOT / "work" / "software" / "app_startup.sh"
    if not startup.exists():
        pytest.skip("no work/software in this checkout (bin/unpack.sh not run)")
    md5 = hashlib.md5(startup.read_bytes()).hexdigest()
    assert md5 in SCRIPT.read_text()


def test_the_stick_choice_file_defaults_to_logs():
    lines = [l for l in CHOICE.read_text().splitlines()
             if l.strip() and not l.startswith("#")]
    assert lines == ["logs"]


def test_the_builder_makes_a_zip_with_only_the_rescue_at_its_root(tmp_path):
    env = dict(os.environ)
    if not (ROOT / "config.env").exists():
        env["CONFIG_ENV"] = str(ROOT / "config.env.example")
    out = None
    try:
        done = subprocess.run(["bash", str(BUILDER)], cwd=str(ROOT), env=env,
                              capture_output=True, text=True, timeout=120)
        assert done.returncode == 0, done.stdout + done.stderr
        # config.env may pin MOD_VER, so the name is read back, not assumed.
        named = re.search(r"^Rescue stick: (\S+)$", done.stdout, re.M)
        assert named, done.stdout
        out = ROOT / named.group(1)
        names = zipfile.ZipFile(str(out)).namelist()
        assert sorted(names) == ["rescue.txt", "runFirmwareExe.sh"]
        with zipfile.ZipFile(str(out)) as z:
            assert z.read("runFirmwareExe.sh") == SCRIPT.read_bytes()
    finally:
        if out is not None and out.exists():
            out.unlink()
        shutil.rmtree(str(ROOT / "work" / "rescue-stage"), ignore_errors=True)
