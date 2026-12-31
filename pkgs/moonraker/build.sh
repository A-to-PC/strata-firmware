#!/usr/bin/env bash
# Moonraker -- stage the pinned source tree into the prefix.
#
# GitHub's generated tarball wraps everything in moonraker-<ref>/, and what we
# want is the moonraker/ package directory inside it, not the repository root.
# The pin is a tag and GitHub strips its leading "v" from that directory name,
# which ${MOONRAKER_VERSION#v} undoes.
# The unpack keeps the wrapper and the stage reaches through it, rather than
# --strip-components hiding the archive's shape from whoever reads this.
#
# tests/ is a sizeable part of the tree and never runs on a printer, so it is
# trimmed here, once, on the way in.
set -euo pipefail
. ./bin/common.sh
. pkgs/lib.sh

pkg_begin moonraker || exit 0
pkg_unpack "$MOONRAKER_TGZ"

_src="$PKG_WORK/src/moonraker-${MOONRAKER_VERSION#v}/moonraker"
# The guard bin/payload.sh has always had, kept: a tarball whose shape changed
# under us would otherwise stage nothing, which looks like a clean build and a
# dead web UI.
[ -f "$_src/moonraker.py" ] || pkg_die \
    "moonraker: no moonraker/moonraker.py in $(basename "$MOONRAKER_TGZ")"

pkg_stage "$_src" "moonraker"
# THE VERSION FILE MOONRAKER FALLS BACK TO. A release tarball is not a git
# checkout, so utils.get_software_info() reads moonraker/.version beside the
# package -- and without one it reports "?", which Mainsail shows as-is and
# HelixScreen as "Unknown". (PKG_EXCLUDE strips only the root .version stamp.)
echo "$MOONRAKER_VERSION" > "$PKG_WORK/stage$MODDIR/moonraker/.version"
rm -rf "$PKG_WORK/stage$MODDIR/moonraker/tests"
# REBOOT AND SHUT DOWN FROM THE WEB PAGES. Moonraker decides it is inside a
# container when process 1 is not called "init" or "systemd" (machine.py,
# _check_inside_container, the /proc/1/sched fallback) and then refuses
# /machine/reboot and /machine/shutdown: "Cannot reboot from within a lxc
# container" (Creator 5 Pro, 01/01/2027). FlashForge's process 1 is
# "linuxrc", its real init, so linuxrc is added to the names it accepts.
# The guard stops the build if that line ever changes upstream, rather than
# shipping a printer whose buttons fail again.
_machine="$PKG_WORK/stage$MODDIR/moonraker/components/machine.py"
grep -q 'if proc_name not in \["init", "systemd"\]:' "$_machine" || pkg_die \
    "moonraker: machine.py container check changed; see pkgs/moonraker/build.sh"
sed -i 's/if proc_name not in \["init", "systemd"\]:/if proc_name not in ["init", "systemd", "linuxrc"]:/' "$_machine"
# Our own components (payload/moonraker/components), beside Moonraker's: a
# component is a module in moonraker.components, loaded when its section is
# in the config. File by file: Moonraker's components/ already exists in the
# stage, and cp -a of a directory onto one would nest it inside.
for _c in "$PKG_DIR"/payload/moonraker/components/*.py; do
    pkg_stage "$_c" "moonraker/components/$(basename "$_c")"
done

# moonraker.conf is Moonraker's config -- its socket, its trusted clients and
# its components -- and is meaningless without the server it configures.
#
# It installs to $MODDIR/config, a STAGING directory rather than where
# Moonraker reads it: installer/runFirmwareExe.sh copies $MODDIR/config/* into
# /usr/data/strata-data/config/, which is Moonraker's config directory as well
# as klippy's -- the service runs moonraker with `-d /usr/data/strata-data`.
# moonraker.conf is overwritten there on every update and moonraker-custom.conf
# is created once, because a printer reached through a tuned trusted_clients
# block must not lose that access on an update.
pkg_stage "$PKG_DIR/payload/config" "config"

pkg_ship "moonraker" "config"
pkg_end
