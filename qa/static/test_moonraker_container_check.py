"""Moonraker's Reboot and Shut down must work on a printer whose process 1 is
FlashForge's "linuxrc".

Moonraker (components/machine.py, _check_inside_container) takes any process 1
not called "init" or "systemd" for an LXC container and then refuses
/machine/reboot and /machine/shutdown with "Cannot reboot from within a lxc
container". Seen on a Creator 5 Pro, 01/01/2027: the Reboot button in Strata
Dashboard (and Fluidd/Mainsail) did nothing. pkgs/moonraker/build.sh adds
linuxrc to the accepted names, and stops the build if the line changes.
"""
import pathlib
import re
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
BUILD = ROOT / 'pkgs' / 'moonraker' / 'build.sh'
OLD = 'if proc_name not in ["init", "systemd"]:'
NEW = 'if proc_name not in ["init", "systemd", "linuxrc"]:'


def sed_expr():
    m = re.search(r"sed -i '(s/if proc_name[^']*)' \"\$_machine\"", BUILD.read_text())
    assert m, "build.sh no longer patches machine.py's container check"
    return m.group(1)


def test_build_patches_the_container_check_and_guards_it():
    text = BUILD.read_text()
    assert 'pkg_die' in text.split('_machine=')[1].split('sed -i')[0]


def test_the_sed_turns_the_upstream_line_into_ours(tmp_path):
    f = tmp_path / 'machine.py'
    f.write_text('                    ' + OLD + '\n')
    subprocess.run(['sed', '-i', sed_expr(), str(f)], check=True)
    assert f.read_text().strip() == NEW


def test_the_sed_leaves_other_lines_alone(tmp_path):
    f = tmp_path / 'machine.py'
    f.write_text('x = ["init", "systemd"]\n')
    subprocess.run(['sed', '-i', sed_expr(), str(f)], check=True)
    assert f.read_text() == 'x = ["init", "systemd"]\n'


def test_a_built_moonraker_accepts_linuxrc():
    staged = list((ROOT / 'work' / 'pkg' / 'moonraker').glob('**/moonraker/components/machine.py'))
    if not staged:
        pytest.skip('no Moonraker build in work/ (run make packages)')
    for f in staged:
        text = f.read_text()
        assert NEW in text and OLD not in text, f
