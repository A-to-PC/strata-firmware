#!/usr/bin/env bash
# sftp-server -- OpenSSH portable's SFTP subsystem, and nothing else of it.
#
# WHY ONLY THIS ONE PROGRAM. The SSH server on the printer is FlashForge's
# dropbear v2019.78, on the read-only stock rootfs, and it stays. dropbear
# has the sftp subsystem compiled in: when a client asks for "sftp" it runs
# /usr/libexec/sftp-server through the user's shell -- a path that does not
# exist on this rootfs, so the client is turned away. sftp-server is a plain
# program that speaks the SFTP protocol on its stdin/stdout; the encryption
# and the login are dropbear's. So no sshd, no ssh client and no OpenSSL here.
#
# HOW DROPBEAR FINDS IT is not this package's business: strata-core's
# strata-sftp.py (the sftp oneshot) points a copy of the stock dropbear at
# $MODDIR/libexec/sftp-server at every boot.
set -euo pipefail
. ./bin/common.sh
. pkgs/lib.sh

pkg_begin sftp-server || exit 0
pkg_toolchain
pkg_unpack "$OPENSSH_TGZ"

# --without-openssl: sftp-server uses no crypto, and the build then needs no
# libcrypto (libssh.a's crypto files fall back to OpenSSH's own, unused here).
# --without-zlib: compression is a transport feature, dropbear's side.
# --disable-strip: pkg_ship strips, and install(1) -s would use the HOST strip.
#
# ONE TARGET. `make` alone builds sshd, ssh and the rest, which want far more
# of the system than this printer's sysroot offers; `make sftp-server` builds
# libssh.a, openbsd-compat and the one program. No install target: OpenSSH's
# `make install` installs everything and writes host keys, so the binary is
# placed below.
#
# -D_FILE_OFFSET_BITS=64 for the reason every cross-build in this tree
# carries it (32-bit build, 64-bit inodes -- see versions.env): an SFTP
# server that lists /usr/data must stat files on a 64-bit-inode filesystem.
PKG_MAKE_TARGET=sftp-server
PKG_INSTALL_TARGET=none
pkg_build "openssh-$OPENSSH_VERSION" \
    --build="$(uname -m)-linux-gnu" \
    --without-openssl \
    --without-zlib \
    --disable-strip \
    CFLAGS="-O2 -D_FILE_OFFSET_BITS=64"

_stage="$PWD/$PKG_WORK/stage"
_src="$PKG_WORK/src/openssh-$OPENSSH_VERSION"
mkdir -p "$_stage$MODDIR/libexec"
install -m755 "$_src/sftp-server" "$_stage$MODDIR/libexec/sftp-server"

pkg_ship "libexec/sftp-server"
pkg_end
