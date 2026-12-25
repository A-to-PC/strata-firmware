"""bin/sudo: the stand-in that lets Moonraker's reboot and shutdown buttons work.

Moonraker's [machine] provider "none" runs `sudo reboot` / `sudo poweroff`
(BaseProvider in components/machine.py), and neither printer has a sudo, so
the buttons failed with "Error running shell command: 'sudo reboot'" (found on
the K3M 25/12/2026, the C5 has none either). Everything of Strata's runs as
root, so the stand-in runs the command as it is.

`id` is faked on PATH so the root and not-root paths are both tested without
running the suite as root.
"""
import os
import pathlib
import subprocess
import tempfile

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SHIM = ROOT / 'pkgs' / 'strata-core' / 'payload' / 'bin' / 'sudo'
CONF = ROOT / 'pkgs' / 'moonraker' / 'payload' / 'config' / 'moonraker.conf'


def run(args, uid='0', stdin=''):
    with tempfile.TemporaryDirectory() as d:
        fake = pathlib.Path(d) / 'id'
        fake.write_text('#!/bin/sh\necho %s\n' % uid)
        fake.chmod(0o755)
        env = dict(os.environ, PATH=d + os.pathsep + os.environ['PATH'])
        return subprocess.run(['sh', str(SHIM)] + args, input=stdin,
                              capture_output=True, text=True, env=env,
                              timeout=10)


def test_shim_exists_and_moonraker_still_needs_it():
    assert SHIM.is_file()
    # The stand-in exists because of this line: if the provider ever changes,
    # this test says whether the shim is still the thing the buttons use.
    assert 'provider: none' in CONF.read_text()


def test_runs_the_command_as_root():
    r = run(['echo', 'rebooting'])
    assert r.returncode == 0, r.stderr
    assert r.stdout == 'rebooting\n'


def test_drops_sudo_options_and_throws_the_password_away():
    # Moonraker sends `sudo -S <cmd>` with the password on stdin when one is
    # configured; the command must not read it.
    r = run(['-S', 'cat'], stdin='not-for-the-command\n')
    assert r.returncode == 0, r.stderr
    assert r.stdout == ''
    r = run(['-n', '--', 'echo', '-x'])
    assert r.stdout == '-x\n'


@pytest.mark.parametrize('opt', ['-u', '-g', '-i', '-s'])
def test_refuses_anything_that_changes_the_user(opt):
    r = run([opt, 'nobody', 'echo', 'ran'])
    assert r.returncode == 1
    assert 'ran' not in r.stdout


def test_not_root_refuses():
    r = run(['echo', 'ran'], uid='1000')
    assert r.returncode == 1
    assert 'ran' not in r.stdout


def test_no_command():
    assert run([]).returncode == 1


def test_executable_in_git():
    out = subprocess.run(['git', 'ls-files', '-s', str(SHIM)], cwd=ROOT,
                         capture_output=True, text=True)
    if out.returncode != 0 or not out.stdout:
        pytest.skip('not a git checkout (or the file is not added yet)')
    assert out.stdout.startswith('100755'), out.stdout
