"""Package versions only ever go UP between releases.

apk decides "newer" on the version string alone, and it compares the
`~<hash>` part BEFORE the `-r` release stamp. A version that is only
`<number>~<commit hash>` is therefore ordered by the hash: random. v2.0.0 hit
it (18/12/2026): strata-klipper 0.13.0~98fba05e sorted below 1.3.0's
0.13.0~f51aab7a, so the updater offered 1.3.0's Klipper as an "update" over
v2 -- a downgrade that would have taken the level-board and skip-object fixes
with it. Putting the commit's date in front of the hash orders by date, the
way afc and timelapse already did.
"""

import re
import shutil
import subprocess

import pytest

from lib.paths import ROOT

pytestmark = pytest.mark.static

# strata-klipper as published in the last release on the feed (1.3.0). Every
# later build must sort above it, or every 1.3.0 printer is offered a downgrade.
LAST_PUBLISHED_KLIPPER = "0.13.0~f51aab7a-r202612161"


def _bash():
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("needs bash")
    return bash


def _version(recipe):
    """The PKG_VERSION a recipe produces, worked out as the build does."""
    conf = (ROOT / "pkgs" / recipe / "pkg.conf").read_text()
    line = re.search(r"^PKG_VERSION=.*$", conf, re.M).group(0)
    out = subprocess.run([_bash(), "-c", ". ./versions.env\n%s\nprintf %%s \"$PKG_VERSION\"" % line],
                         cwd=ROOT, capture_output=True, text=True, check=True)
    return out.stdout


def _recipes_with_a_hash():
    for conf in sorted((ROOT / "pkgs").glob("**/pkg.conf")):
        line = re.search(r"^PKG_VERSION=.*$", conf.read_text(), re.M)
        if line and "~" in line.group(0):
            yield conf.parent.relative_to(ROOT / "pkgs").as_posix()


def test_a_commit_hash_version_is_ordered_by_its_date():
    found = list(_recipes_with_a_hash())
    assert "klipper" in found, found
    for recipe in found:
        v = _version(recipe)
        assert re.search(r"(^|[._a-z])\d{8}~[0-9a-f]{8}$", v), (recipe, v)


def test_klipper_sorts_above_the_last_published_release():
    apk = next((p for p in (ROOT / "work" / "host" / "bin" / "apk",
                            ROOT / "work" / "pkg" / "apk-tools" / "bin" / "apk")
                if p.is_file()), None)
    if apk is None:
        pytest.skip("apk not built (make packages)")
    ours = _version("klipper") + "-r0"          # lowest release stamp possible
    try:
        got = subprocess.run([str(apk), "version", "-t", ours, LAST_PUBLISHED_KLIPPER],
                             capture_output=True, text=True, check=True).stdout.strip()
    except OSError:
        pytest.skip("the built apk does not run here (Linux binary)")
    assert got == ">", (ours, got, LAST_PUBLISHED_KLIPPER)
