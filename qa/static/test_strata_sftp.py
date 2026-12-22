"""SFTP for the stock dropbear (Jason, 22/12/2026: SFTP, "Yes, either way").

strata-sftp.py patches one string in a copy of FlashForge's dropbear and
bind-mounts the copy over the original, so the subsystem path it runs is one
that exists. These tests hold the parts that can be held off the printer:
the patch itself, that it refuses binaries it does not understand, and that
the service, the package and the dependency that delivers it agree.
"""
import importlib.util
import os
import re

import pytest

from lib.paths import ROOT

CORE = os.path.join(ROOT, "pkgs", "strata-core")
SRC = os.path.join(CORE, "payload", "bin", "strata-sftp.py")
SVC = os.path.join(CORE, "payload", "etc", "s6-rc", "source", "sftp")
RECIPE = os.path.join(ROOT, "pkgs", "3rdparty", "sftp-server")


def _load():
    spec = importlib.util.spec_from_file_location("strata_sftp", SRC)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _read(path):
    with open(path, newline="") as f:
        return f.read().replace("\r\n", "\n")


def _fake_dropbear(copies=1):
    # Shaped like the real thing: strings packed back to back, NUL-ended.
    return (b"\x7fELF" + b"\0" * 60 + b"Dropbear v2019.78\0"
            + b"/usr/libexec/sftp-server\0" * copies
            + b"/bin/sh\0sftp\0" + b"\xaa" * 32)


def test_patch_swaps_the_path_and_moves_nothing():
    m = _load()
    blob = _fake_dropbear()
    out = m.patch(blob, m.LINK)
    assert len(out) == len(blob), "a patched binary must keep every offset"
    assert b"/usr/libexec/sftp-server" not in out
    i = out.index(m.LINK.encode())
    # The new string is NUL-terminated and padded to the old one's length.
    assert out[i + len(m.LINK)] == 0
    assert out[i:i + len(m.OLD)].rstrip(b"\0") == m.LINK.encode()
    # Everything outside the string is untouched.
    j = blob.index(m.OLD)
    assert out[:j] == blob[:j]
    assert out[j + len(m.OLD):] == blob[j + len(m.OLD):]


@pytest.mark.parametrize("copies", [0, 2])
def test_patch_refuses_a_binary_it_does_not_know(copies):
    m = _load()
    with pytest.raises(ValueError):
        m.patch(_fake_dropbear(copies), m.LINK)


def test_patch_refuses_a_path_that_does_not_fit():
    m = _load()
    with pytest.raises(ValueError):
        m.patch(_fake_dropbear(), "/usr/data/strata/libexec/sftp-server")


def test_the_link_fits_where_the_stock_path_was():
    m = _load()
    assert len(m.LINK.encode()) + 1 <= len(m.OLD)
    assert m.LINK.startswith("/run/"), "the link must live on a tmpfs, the root is read-only"
    assert m.SERVER == "/usr/data/strata/libexec/sftp-server"


def test_the_script_never_fails_the_boot():
    text = _read(SRC)
    assert text.rstrip().endswith("sys.exit(0)")
    assert "sys.exit(1)" not in text and "exit(2)" not in text
    # It must be able to put stock back if the patched dropbear does not answer.
    assert '"umount", STOCK' in text
    assert 'INIT, "start"' in text


def test_the_service_runs_after_the_host_keys():
    assert _read(os.path.join(SVC, "type")).strip() == "oneshot"
    assert os.path.isfile(os.path.join(SVC, "dependencies.d", "dropbear-keys"))
    up = _read(os.path.join(SVC, "up"))
    assert "strata-sftp.py" in up and "FF_PYTHON" in up
    assert up.rstrip().endswith('exit 0\n"') or up.rstrip().endswith('exit 0\n"'.rstrip())
    assert int(_read(os.path.join(SVC, "timeout-up")).strip()) >= 30000
    bundle = os.path.join(CORE, "payload", "etc", "s6-rc", "source", "ok-all", "contents.d", "sftp")
    assert os.path.isfile(bundle), "sftp is not in the ok-all bundle, so nothing starts it"


def test_the_binary_ships_where_the_script_looks():
    m = _load()
    build = _read(os.path.join(RECIPE, "build.sh"))
    assert 'pkg_ship "libexec/sftp-server"' in build
    assert "$MODDIR/libexec/sftp-server" in build
    assert m.SERVER.endswith("/libexec/sftp-server")
    # Only the one program: a plain `make` would try to build sshd and ssh.
    assert "PKG_MAKE_TARGET=sftp-server" in build
    assert "--without-openssl" in build


def test_an_update_brings_the_binary():
    """apk upgrade installs nothing new unless an installed package needs it."""
    name = re.search(r'^PKG_NAME=(\S+)', _read(os.path.join(RECIPE, "pkg.conf")), re.M).group(1)
    assert name == "strata-sftp-server"
    core = _read(os.path.join(CORE, "pkg.conf"))
    deps = re.search(r'^PKG_DEPENDS="([^"]*)"', core, re.M).group(1)
    assert name in [d.strip() for d in deps.split(",")]
    # strata-core is a payload root, so a fresh install gets it the same way.
    roots = re.search(r'^MOD_ROOTS="(.*?)"', _read(os.path.join(ROOT, "bin", "payload.sh")),
                      re.M | re.S).group(1).split()
    assert "strata-core" in roots


def test_the_version_is_one_apk_accepts():
    env = _read(os.path.join(ROOT, "versions.env"))
    ver = re.search(r'^OPENSSH_VERSION="([^"]+)"', env, re.M).group(1)
    assert re.fullmatch(r"\d+\.\d+p\d+", ver)
    conf = _read(os.path.join(RECIPE, "pkg.conf"))
    assert 'PKG_VERSION="${OPENSSH_VERSION%%p*}_p${OPENSSH_VERSION##*p}"' in conf
    major, patch = ver.split("p")
    assert re.fullmatch(r"\d+\.\d+_p\d+", "%s_p%s" % (major, patch))
