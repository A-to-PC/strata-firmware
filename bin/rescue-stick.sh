#!/usr/bin/env bash
# The rescue stick: a zip whose contents go on the root of a FAT32 stick.
#   ./bin/rescue-stick.sh                 logs + put the stock screen back
#   ./bin/rescue-stick.sh --with-strata   also carries Strata, to reinstall it
#
# What is in it, and why nothing else is:
#
#     runFirmwareExe.sh   installer/rescue.sh. app_startup.sh runs a plain
#                         /mnt/runFirmwareExe.sh on every boot, as root, with no
#                         key -- see that file's header for the contract.
#     rescue.txt          the one word the owner edits: logs, stock or strata.
#     strata/             (--with-strata) the plain install package from
#                         `./bin/pack.sh --plain`, run by the rescue script.
#
# NO Creator5*-*.tgz and NO software-*.tar.xz, ever. app_startup.sh looks for
# an encrypted package BEFORE it looks for runFirmwareExe.sh and stops at the
# first it finds, so a .tgz on the stick would be installed and the rescue
# script never run; and 2.0.2 skips the script altogether when a
# software-*.tar.xz on the stick matches the installed version. The check at
# the end refuses a zip with either in it.
set -euo pipefail
. "$(dirname "$0")/common.sh"

WITH_STRATA=0
for a in "$@"; do
    case "$a" in
        --with-strata) WITH_STRATA=1 ;;
        *) echo "unknown option: $a" >&2; exit 1 ;;
    esac
done

STAGE=work/rescue-stage
OUT="work/out/strata-rescue-${MOD_VER:?}.zip"
if [ "$WITH_STRATA" = 1 ]; then
    OUT="work/out/strata-rescue-$MOD_VER-with-strata.zip"
fi

rm -rf "$STAGE"
mkdir -p "$STAGE" work/out

cp installer/rescue.sh "$STAGE/runFirmwareExe.sh"
cp installer/rescue.txt "$STAGE/rescue.txt"
chmod 755 "$STAGE/runFirmwareExe.sh"
# It must parse as the printer will run it: a stick whose script does not
# parse is a stick that does nothing, silently.
sh -n "$STAGE/runFirmwareExe.sh" || { echo "runFirmwareExe.sh does not parse" >&2; exit 1; }

if [ "$WITH_STRATA" = 1 ]; then
    [ -f work/out/plain/runFirmwareExe.sh ] || {
        echo "no plain package in work/out/plain -- run ./bin/pack.sh --plain first" >&2
        exit 1; }
    mkdir -p "$STAGE/strata"
    cp -a work/out/plain/. "$STAGE/strata/"
fi

# Either of these at the root would stop the rescue script from ever running.
if compgen -G "$STAGE/Creator5*.tgz" >/dev/null || compgen -G "$STAGE/software-*.tar.xz" >/dev/null; then
    echo "the stick would carry a FlashForge package at its root -- app_startup.sh would run that instead" >&2
    exit 1
fi

# python's zipfile, because the build image has unzip and no zip. Fixed
# timestamps, so two builds of the same files are the same zip.
rm -f "$OUT"
python3 - "$STAGE" "$OUT" <<'EOF'
import os, sys, zipfile
stage, out = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for base, dirs, files in os.walk(stage):
        dirs.sort()
        for name in sorted(files):
            path = os.path.join(base, name)
            info = zipfile.ZipInfo(os.path.relpath(path, stage).replace(os.sep, "/"),
                                   date_time=(1980, 1, 1, 0, 0, 0))
            info.external_attr = (os.stat(path).st_mode & 0o777) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            with open(path, "rb") as f:
                z.writestr(info, f.read())
EOF

echo
echo "Rescue stick: $OUT"
python3 -c 'import sys, zipfile; [print("   " + n) for n in zipfile.ZipFile(sys.argv[1]).namelist() if n.count("/") < 2]' "$OUT"
echo
echo "Unzip it onto the root of a FAT32 USB stick. rescue.txt chooses what it does."
