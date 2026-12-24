#!/usr/bin/env bash
# IJG libjpeg -- cross-compiled for the printer, as a build dependency of Pillow.
#
# NOTHING INSTALLS THIS ON A PRINTER: static archive only, linked into Pillow's
# _imaging. -fPIC because that is a shared extension module, and a non-PIC .a
# cannot go into a .so on MIPS.
set -euo pipefail
. ./bin/common.sh
. pkgs/lib.sh

pkg_begin libjpeg || exit 0
pkg_toolchain
pkg_unpack "$JPEG_TGZ"

pkg_build "jpeg-$JPEG_VERSION" \
    --build="$(uname -m)-linux-gnu" \
    --disable-shared --enable-static --with-pic \
    CFLAGS="-O2 -fPIC -D_FILE_OFFSET_BITS=64"

pkg_ship "include/jpeglib.h" "include/jconfig.h" "include/jmorecfg.h" \
         "include/jerror.h" "lib/libjpeg.a"
pkg_end
