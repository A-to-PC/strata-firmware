"""Files from the pinned Klipper -- our fork, github.com/A-to-PC/klipper.

Fixes to Klipper's own files are commits on that fork, not copies in this
repo, so a test of them has to read the tarball the build unpacks. Each file
is extracted once into a cache directory named after the pin, so a re-pin
never reads a stale copy.
"""
import os
import re
import tarfile
import tempfile
from pathlib import Path

from lib.paths import ROOT


def pin():
    text = (ROOT / "versions.env").read_text()
    return re.search(r'^KLIPPER_VERSION="([0-9a-f]{40})"', text, re.M).group(1)


def tarball():
    return ROOT / "vendor" / ("klipper-%s.tar.gz" % pin())


def pinned_file(rel):
    """Path to klippy/<rel> from the pinned tarball, or None if not fetched.

    STRATA_KLIPPER_SRC=<fork checkout> reads the file from that checkout
    instead, to test a fork change before it is committed and re-pinned.
    """
    src = os.environ.get("STRATA_KLIPPER_SRC")
    if src:
        out = Path(src) / "klippy" / rel
        return out if out.is_file() else None
    tgz = tarball()
    if not tgz.is_file():
        return None
    out = Path(tempfile.gettempdir()) / ("strata-klipper-" + pin()) / "klippy" / rel
    if not out.is_file():
        with tarfile.open(tgz) as tf:
            data = tf.extractfile(
                "klipper-%s/klippy/%s" % (pin(), rel)).read()
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".part")
        tmp.write_bytes(data)
        tmp.replace(out)
    return out


def member_names():
    """Every path in the pinned tree, relative to klippy/."""
    tgz = tarball()
    if not tgz.is_file():
        return None
    prefix = "klipper-%s/klippy/" % pin()
    with tarfile.open(tgz) as tf:
        return {m.name[len(prefix):] for m in tf.getmembers()
                if m.name.startswith(prefix) and m.isfile()}
