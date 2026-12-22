#!/bin/sh
# Over-the-air update, through the apk feed every printer already trusts.
#
#     strata-update.sh check      poll the feed, say what is waiting, touch the
#                                status file the UI reads. Network, no changes.
#     strata-update.sh install    refuse mid-print, then apk update + upgrade,
#                                keeping HelixScreen's user files across it.
#     strata-update.sh poll       what the twice-daily service runs: check,
#                                unless the owner turned the automatic check
#                                off -- then exit 0 silently. A human's own
#                                CHECK_FIRMWARE_UPDATES uses `check` and is
#                                never silenced.
#     strata-update.sh status     repeat the last check's result from the status
#                                file, no network: "check: N package(s)
#                                waiting ..." or nothing. The touchscreen asks
#                                on every connect, so a result the timer found
#                                before the screen was up still reaches the
#                                notification bell.
#     strata-update.sh autocheck [on|off|status]
#                                own the automatic-check flag. Some owners want
#                                to read release notes and decide, not be told;
#                                off means the printer never mentions updates
#                                until asked. Answers "autocheck: on|off",
#                                which the touchscreen's toggle follows.
#
# Exit codes: 0 done (check: also "nothing to do"), 1 refused or failed,
# 2 updates are waiting (check mode only, so a caller can branch on it).
#
# WHAT AN UPGRADE CANNOT DO, so this script says it out loud instead of
# pretending: a new s6 service database is compiled by the packages' own
# postinst but a RUNNING s6 only reads it at boot, and nothing restarts
# klipper or the screen underneath the user. So `install` ends by asking for
# a power cycle rather than performing surgery on a live printer.
set -u

MODDIR=/usr/data/strata
# strata-env.sh appends to LD_LIBRARY_PATH, which a bare ssh session leaves
# unset -- under set -u that expansion is fatal and the script dies before the
# subcommand runs. Give it a value first.
export LD_LIBRARY_PATH="${LD_LIBRARY_PATH:-}"
[ -f $MODDIR/strata-env.sh ] && . $MODDIR/strata-env.sh

LOG=/usr/data/logs/strata-update.log
STATUS=/tmp/strata-update-status
# The owner's "don't tell me" flag. Under strata-data, not $MODDIR: it must
# survive both an apk upgrade (which replaces $MODDIR packages) and a USB
# reflash (which wipes $MODDIR whole). Presence = automatic check off.
AUTOCHECK_OFF=/usr/data/strata-data/update-autocheck-off
mkdir -p /usr/data/logs

say() { echo "$*"; echo "$(date -u '+%Y-%m-%d %H:%M:%S') $*" >> "$LOG"; }

# The HelixScreen files that are the OWNER'S, not the package's. The .tgz
# installer keeps this same list across its wipe (runFirmwareExe.sh); an
# `apk upgrade` of strata-helixscreen would otherwise hand the user a factory
# settings.json. settings.json.backup rides along because Config::init falls
# back to it when the live file is missing or carries no config_version.
HELIX_USER_FILES="settings.json settings.json.backup helixscreen.env
                  .disabled_services tool_spools.json crash_history.json"
HELIX_CONF=$MODDIR/helixscreen/config
KEEP=/tmp/strata-update-keep

printing_now() {
    # Moonraker answers on :80 from the printer itself. A printer that cannot
    # answer is not safely mid-print, but it is not safely idle either --
    # refuse, and let the caller try again when the stack is up.
    _s=$(wget -qO- "http://127.0.0.1/printer/objects/query?print_stats" 2>/dev/null)
    case "$_s" in
        "") return 0 ;;
        *'"state": "printing"'*|*'"state": "paused"'*) return 0 ;;
    esac
    return 1
}

do_check() {
    say "check: polling the feed"
    if ! apk update > /dev/null 2>&1; then
        say "check: feed unreachable -- staying on what is installed"
        rm -f "$STATUS"
        return 1
    fi
    _up=$(apk upgrade --simulate 2>/dev/null | grep -c '^(')
    if [ "${_up:-0}" -gt 0 ]; then
        # The notes line first, the count last: the touchscreen's status row
        # keeps the final check: line, and the count is the better headline.
        say "check: release notes: github.com/A-to-PC/strata-firmware/releases"
        say "check: $_up package(s) waiting -- UPDATE_FIRMWARE installs them"
        echo "$_up" > "$STATUS"
        return 2
    fi
    say "check: up to date"
    rm -f "$STATUS"
    return 0
}

do_status() {
    # Read-only and offline, so it is cheap enough to ask on every connect.
    # Nothing waiting, or never checked: print nothing -- "up to date" would be
    # a claim this file cannot back.
    _up=$(cat "$STATUS" 2>/dev/null)
    case "$_up" in
        ''|*[!0-9]*) return 0 ;;
    esac
    [ "$_up" -gt 0 ] || return 0
    echo "check: $_up package(s) waiting -- UPDATE_FIRMWARE installs them"
    return 0
}

# The timer's check runs with no console attached, so its result would sit in
# the status file until someone asked. Tell Klipper's console instead: the
# touchscreen hears the line and puts it on the notification bell. Never during
# a print -- wait for the printer to be idle (bounded: a day), so a running job
# is never handed a shell command.
announce() {
    _waited=0
    while printing_now; do
        [ "$_waited" -ge 86400 ] && return 0
        sleep 60
        _waited=$((_waited + 60))
    done
    [ -f "$STATUS" ] || return 0
    curl -s -m 20 -X POST \
        "http://127.0.0.1/printer/gcode/script?script=_FIRMWARE_UPDATE_STATUS" \
        > /dev/null 2>&1 || say "announce: could not reach Moonraker"
    return 0
}

do_install() {
    if printing_now; then
        say "install: refused -- the printer is printing (or Moonraker is not answering)"
        return 1
    fi
    say "install: apk update"
    if ! apk update >> "$LOG" 2>&1; then
        say "install: feed unreachable -- nothing changed"
        return 1
    fi
    _up=$(apk upgrade --simulate 2>/dev/null | grep -c '^(')
    if [ "${_up:-0}" -eq 0 ]; then
        rm -f "$STATUS"
        say "install: nothing to install -- already up to date"
        return 0
    fi
    rm -rf "$KEEP"; mkdir -p "$KEEP"
    for f in $HELIX_USER_FILES; do
        [ -f "$HELIX_CONF/$f" ] && cp -f "$HELIX_CONF/$f" "$KEEP/$f"
    done
    say "install: apk upgrade"
    # apk numbers its steps "(3/6) Upgrading <name> (...)". Each one becomes
    # "install: progress 3/6 <name>" on the console, which the touchscreen's
    # Install row draws as a progress bar. Everything apk says still goes to
    # the log. ash has no pipefail, so apk's own exit status comes out
    # through a file.
    _rc_file=/tmp/strata-update-rc
    rm -f "$_rc_file"
    { apk upgrade 2>&1; echo $? > "$_rc_file"; } | while IFS= read -r _line; do
        echo "$_line" >> "$LOG"
        case "$_line" in
            '('*/*') '*)
                _step=${_line#(}; _step=${_step%%)*}
                _name=${_line#*) }; _name=${_name#* }; _name=${_name%% *}
                echo "install: progress $_step $_name"
                ;;
        esac
    done
    _rc=$(cat "$_rc_file" 2>/dev/null)
    rm -f "$_rc_file"
    if [ "${_rc:-1}" != "0" ]; then
        say "install: upgrade FAILED -- see $LOG"
        return 1
    fi
    for f in $HELIX_USER_FILES; do
        [ -f "$KEEP/$f" ] && cp -f "$KEEP/$f" "$HELIX_CONF/$f"
    done
    rm -rf "$KEEP"
    rm -f "$STATUS"
    say "install: done -- power cycle the printer to finish"
    return 0
}

do_autocheck() {
    case "${1:-status}" in
        on)  rm -f "$AUTOCHECK_OFF"; say "autocheck: on" ;;
        off)
            mkdir -p "$(dirname "$AUTOCHECK_OFF")"
            touch "$AUTOCHECK_OFF"
            say "autocheck: off"
            ;;
        *)
            if [ -f "$AUTOCHECK_OFF" ]; then say "autocheck: off"; else say "autocheck: on"; fi
            ;;
    esac
    return 0
}

case "${1:-}" in
    check)   do_check ;;
    install) do_install ;;
    poll)
        [ -f "$AUTOCHECK_OFF" ] && exit 0
        do_check
        _rc=$?
        [ "$_rc" -eq 2 ] && announce
        exit "$_rc"
        ;;
    status)  do_status ;;
    autocheck) do_autocheck "${2:-status}" ;;
    *) echo "usage: strata-update.sh check|install|poll|status|autocheck [on|off|status]"; exit 1 ;;
esac
