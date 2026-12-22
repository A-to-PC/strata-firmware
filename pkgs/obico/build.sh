#!/usr/bin/env bash
# moonraker-obico into $MODDIR/obico, patched, without its Janus binaries.
set -euo pipefail
. ./bin/common.sh
. pkgs/lib.sh

pkg_begin obico || exit 0
pkg_unpack "$OBICO_TGZ"

# GitHub strips the leading "v" from the directory inside a tag archive.
_src="$PKG_WORK/src/moonraker-obico-${OBICO_VERSION#v}"
[ -f "$_src/moonraker_obico/app.py" ] || pkg_die \
    "obico: no moonraker_obico/app.py in $(basename "$OBICO_TGZ")"

# -p1 and --forward, as apk-tools: an already-applied patch means the source
# tree was not scratch, and then what builds is not what the pin says.
patch -p1 --forward --directory="$_src" < "$PKG_DIR/strata.patch" \
    || pkg_die "obico: strata.patch does not apply to moonraker-obico $OBICO_VERSION -- rebase it against the new pin"

# 56 MB of Janus built for Raspberry Pi and MKS boards: nothing here can run
# them. templates/ stays -- the agent reads it before deciding Janus is absent.
# bin/ffmpeg is a wrapper that probes for hardware h264 encoders this printer
# does not have; without it the probe fails at once instead of launching
# ffmpeg four times on every start.
rm -rf "$_src/moonraker_obico/bin/janus/precomplied" "$_src/moonraker_obico/bin/ffmpeg"
find "$_src/moonraker_obico" -name __pycache__ -prune -exec rm -rf {} +
[ ! -d "$_src/moonraker_obico/bin/janus/precomplied" ] || pkg_die "obico: Janus binaries survived"

pkg_stage "$_src/moonraker_obico" "obico/moonraker_obico"
pkg_stage "$PKG_DIR/payload/bin/strata-obico.sh" "bin/strata-obico.sh"
pkg_stage "$PKG_DIR/payload/bin/strata-obico.py" "bin/strata-obico.py"
pkg_stage "$PKG_DIR/payload/config/obico.cfg" "config/obico.cfg"
pkg_stage "$PKG_DIR/payload/etc/s6-rc/source/obico" "etc/s6-rc/source/obico"
pkg_stage "$PKG_DIR/payload/etc/s6-rc/source/ok-all/contents.d/obico" \
          "etc/s6-rc/source/ok-all/contents.d/obico"
chmod 755 "$PKG_WORK/stage$MODDIR/bin/strata-obico.sh" \
          "$PKG_WORK/stage$MODDIR/etc/s6-rc/source/obico/run"

pkg_ship "obico" "bin/strata-obico.sh" "bin/strata-obico.py" "config/obico.cfg" \
         "etc/s6-rc/source/obico" "etc/s6-rc/source/ok-all/contents.d/obico"
pkg_end
