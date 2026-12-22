#!/bin/sh
# Persist dropbear's SSH host keys across reboots.
#
# Stock starts dropbear with -R, and /etc/dropbear is a symlink into the tmpfs
# /var/run/dropbear, so a brand-new host key is generated on every boot. /etc
# is a bind mount of /usr/prog/etc, and stock's own S50dropbear even tries to
# convert that symlink into a real directory so the keys would survive -- but
# the image re-lays the symlink each boot, so the conversion never sticks. The
# result is a different host key after every power cycle, and every SSH client
# (and plink, and Mainsail's own tooling) greets you with a HOST KEY CHANGED
# warning. That is the one that gets you every time.
#
# Keep the keys in strata-data instead. That directory survives both an apk
# upgrade (which replaces the $MODDIR packages) and a USB reflash (which wipes
# $MODDIR whole), so the key generated here outlives everything short of
# deleting the file by hand. Point /etc/dropbear at it, and if dropbear already
# came up this boot on an ephemeral key, restart it onto the persistent one.
#
# Idempotent by design: once /etc/dropbear points at the store and the keys
# exist, every later run is a no-op. Safe to run on every boot.
set -u

STORE=/usr/data/strata-data/dropbear
LOG=/usr/data/logs/strata-dropbear.log
mkdir -p "$STORE" /usr/data/logs
chmod 700 "$STORE"

say() { echo "$(date -u '+%Y-%m-%d %H:%M:%S') $*" >> "$LOG"; }

# Generate each host key once, into persistent storage. -s guards against a
# zero-byte file from a half-finished earlier run; a good key is never
# regenerated, so the fingerprint is stable for the life of the printer.
for kt in ecdsa rsa; do
    kf="$STORE/dropbear_${kt}_host_key"
    if [ ! -s "$kf" ]; then
        if dropbearkey -t "$kt" -f "$kf" >/dev/null 2>&1; then
            say "generated $kt host key"
        else
            say "WARNING: dropbearkey failed for $kt"
        fi
    fi
done

# Point /etc/dropbear at the persistent store. On a normal boot it starts life
# as the stock symlink into tmpfs (or the real dir S50dropbear just made), so
# this replaces it. Writing here lands on /usr/prog/etc, which is persistent,
# but we re-assert it every boot anyway because the image keeps restoring the
# original symlink.
if [ "$(readlink /etc/dropbear 2>/dev/null)" != "$STORE" ]; then
    rm -rf /etc/dropbear
    ln -sfn "$STORE" /etc/dropbear
    say "repointed /etc/dropbear -> $STORE"

    # dropbear is started from rcS (S50dropbear) before any s6 service runs, so
    # by now it is already listening on an ephemeral key. Restart it onto the
    # persistent key. During boot no client is connected yet, so this is
    # invisible; the pidfile makes the restart precise.
    if [ -f /var/run/dropbear.pid ] && [ -x /etc/init.d/S50dropbear ]; then
        if /etc/init.d/S50dropbear restart >/dev/null 2>&1; then
            say "restarted dropbear onto persistent keys"
        else
            say "WARNING: dropbear restart failed"
        fi
    fi
fi

exit 0
