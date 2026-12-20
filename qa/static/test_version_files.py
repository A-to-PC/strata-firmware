"""Klipper and Moonraker must ship the version file they fall back to.

Both are packaged from release tarballs, not git checkouts, so each reads a
.version file instead -- klippy/.version and moonraker/.version. Without them
both report "?", which Mainsail shows as-is and HelixScreen's Printer Manager
as "Unknown".
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _recipe(name):
    return (ROOT / "pkgs" / name / "build.sh").read_text(encoding="utf-8")


def test_klipper_writes_klippy_version_file():
    src = _recipe("klipper")
    assert re.search(r'echo "v0\.13\.0-g\$\(printf \'%\.8s\' "\$KLIPPER_VERSION"\)"\s*\\\s*\n\s*> '
                     r'"\$PKG_WORK/stage\$MODDIR/klipper/klippy/\.version"', src)
    # Written after klippy is staged, or the stage would not exist yet.
    assert src.index('"klipper/klippy"\n') < src.index("klipper/klippy/.version")


def test_moonraker_writes_its_version_file():
    src = _recipe("moonraker")
    assert 'echo "$MOONRAKER_VERSION" > "$PKG_WORK/stage$MODDIR/moonraker/.version"' in src
    assert src.index('pkg_stage "$_src" "moonraker"') < src.index("moonraker/.version")


def test_package_exclude_only_strips_the_root_stamp():
    # PKG_EXCLUDE is ".version" in both recipes; the packager must not delete
    # .version files below the package root, or the two above never ship.
    src = (ROOT / "bin" / "build-packages.sh").read_text(encoding="utf-8")
    assert re.search(r'find "\$LAYOUT\$MODDIR" -maxdepth 1 -name "\$p"', src)
