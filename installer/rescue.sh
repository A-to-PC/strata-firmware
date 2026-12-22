#!/bin/sh
# THE RESCUE STICK. Ships as runFirmwareExe.sh at the root of a FAT32 stick.
#
# FlashForge's app_startup.sh, on every boot, mounts the first USB partition
# at /mnt and runs a plain /mnt/runFirmwareExe.sh as root -- no key, no
# encrypted package, just the file. 1.9.7 and 2.0.2 both do it (2.0.2 skips it
# only when a software-*.tar.xz on the stick matches the installed version,
# and this stick carries none). That is the door this uses: it needs nothing
# from Strata to be working, only FlashForge's own startup, which Strata never
# edits.
#
#     /mnt/runFirmwareExe.sh <MACHINE> <PID>
#
# THE EXIT CODE IS THE OTHER HALF OF THE CONTRACT, and it is the trap:
#
#     exit 0     app_startup.sh unmounts the stick and runs `sleep 100000` --
#                the printer just sits there.
#     exit != 0  it unmounts and goes on booting.
#
# So this script NEVER exits 0. After a repair it reboots the printer itself;
# otherwise (logs only, a refusal, a failure) it exits 1 and the printer boots
# on, with whatever it now has.
#
# WHAT IT DOES is chosen by the owner with one word in rescue.txt beside it:
#
#     logs     save the logs and a description of the printer onto the stick
#     stock    the same, then put FlashForge's own screen program back
#     strata   the same, then reinstall Strata from the strata/ folder
#
# The logs are always saved first, whatever the word, into
# strata-rescue/report-N/ on the stick, so a stick that did nothing else still
# brought back something to look at.
#
# After a repair the word is set back to `logs` before the reboot. Without
# that, the stick -- still plugged in -- would repair again on every boot, and
# a reinstall would loop for ever. If the word cannot be set back, the printer
# is NOT rebooted, for the same reason.
#
# IT REFUSES TO REPAIR (and only saves the logs) when:
#   - a FlashForge board update is pending: app_startup.sh runs it straight
#     after this script, and changing the printer under it is not something to
#     do blind;
#   - app_startup.sh is not one we have read: the repair steps follow where
#     FlashForge's 1.9.7 and 2.0.x keep their files, and an unknown version
#     may keep them somewhere else.
#
# This runs under the printer's busybox ash. qa/static/test_shell_syntax.py
# parses it with that in mind; keep it dialect-clean.
#
# RESCUE_ROOT is for the tests alone: they run this against a fake printer
# tree. On a printer it is unset, and every path below is the real one.

R=${RESCUE_ROOT:-}
STICK=`dirname "$0"`
PROG=$R/usr/prog
DATA=$R/usr/data
SW=$PROG/PROGRAM/software
CONTROL=$PROG/PROGRAM/control
CHOICE_FILE=$STICK/rescue.txt

# app_startup.sh as FlashForge shipped it, by md5. Each was read out of
# FlashForge's own package (its software component), not off a printer:
#   Creator5    1.9.7  Creator5-1.9.7-1.2.9-20260810.tgz
#   Creator5Pro 1.9.7  Creator5Pro-1.9.7-1.2.9-20260810.tgz
#   Creator5Pro 2.0.0  the 2.0.0 software component
#   Creator5Pro 2.0.2  Creator5Pro-2.0.2-1.3.3-20261207.tgz
KNOWN_APP_STARTUP='6ff8d0bd5079b02d32f388abb003def2 Creator5-1.9.7
33b56e59bde85f132b9415fddabd6e50 Creator5Pro-1.9.7
5c636d667138779430bea97683c13981 Creator5Pro-2.0.0
0cfaf8b63c20a6188a357b2669968467 Creator5Pro-2.0.2'

# Copied logs are cut to their last 20 MB each: enough for any fault, and a
# full stick would stop the report half way.
LOG_TAIL_BYTES=20971520

# ---------------------------------------------------------------- the gates --
if [ "`uname -m`" != mips ]; then
    echo "rescue: not a printer (`uname -m`) -- nothing done"
    exit 1
fi

# ---------------------------------------------------------- the report folder
n=1
while [ -e "$STICK/strata-rescue/report-$n" ]; do
    n=$((n + 1))
done
REPORT=$STICK/strata-rescue/report-$n
if ! mkdir -p "$REPORT/files"; then
    echo "rescue: cannot write to the stick ($REPORT) -- nothing done"
    exit 1
fi
LOG=$REPORT/rescue.log
RESULT=$REPORT/RESULT.txt

log() {
    echo "rescue: $*"
    echo "$*" >> "$LOG"
}

# The one line an owner reads first. Written at every way out.
result() {
    echo "$*" > "$RESULT"
    log "RESULT: $*"
    sync
}

log "Strata rescue stick, report $n"
log "machine: ${1:-?} ${2:-?}"

# ------------------------------------------------- 1. the logs, always first
run() {
    echo "== $*"
    "$@" 2>&1
    echo
}

save_diagnostics() {
    {
        run uname -a
        run uptime
        run cat "$PROG/VERSION"
        run ls -la "$SW" "$CONTROL"
        for _d in "$CONTROL"/*; do
            [ -d "$_d" ] && run ls -la "$_d"
        done
        run ls -la "$SW/firmwareExe" "$PROG/klipper/start.sh" "$PROG/klipper/klipperDaemon"
        run readlink "$SW/firmwareExe"
        run readlink "$PROG/klipper/start.sh"
        run md5sum "$PROG/app_startup.sh"
        run ls -la "$DATA" "$DATA/strata"
        run df -h
        run mount
        run free
        run ps
        run dmesg
    } > "$REPORT/printer.txt" 2>&1
}

copy_logs() {
    for _f in "$DATA"/logs/* "$DATA/strata-install.log" \
              "$DATA/strata-data/config/printer.cfg" "$DATA/config/printer.cfg"; do
        [ -f "$_f" ] || continue
        # /usr/data/logs/printer.log -> usr_data_logs_printer.log: one flat
        # folder, every name unique, nothing a FAT stick refuses.
        _name=`echo "${_f#"$R"}" | sed 's|^/||; s|/|_|g'`
        tail -c "$LOG_TAIL_BYTES" "$_f" > "$REPORT/files/$_name" 2>/dev/null ||
            log "could not copy $_f"
    done
}

save_diagnostics
copy_logs
log "logs saved to strata-rescue/report-$n"

# --------------------------------------------------------- 2. the choice
# First word that is not a comment. Notepad may add \r and a BOM; anything
# that is not a letter is dropped before the word is read.
CHOICE=`awk '{ sub(/#.*/, ""); gsub(/[^A-Za-z]/, ""); if ($0 != "") { print tolower($0); exit } }' "$CHOICE_FILE" 2>/dev/null`
[ -n "$CHOICE" ] || CHOICE=logs
log "rescue.txt asks for: $CHOICE"

case "$CHOICE" in
    logs)
        result "Logs saved. Nothing on the printer was changed."
        exit 1 ;;
    stock|strata) ;;
    *)
        result "rescue.txt says '$CHOICE', which is not logs, stock or strata. Logs saved, nothing changed."
        exit 1 ;;
esac

# ------------------------------------------------- 3. is it safe to repair?
_sum=`md5sum "$PROG/app_startup.sh" 2>/dev/null | cut -d' ' -f1`
KNOWN=`echo "$KNOWN_APP_STARTUP" | awk -v s="$_sum" '$1 == s { print $2 }'`
if [ -z "$_sum" ] || [ -z "$KNOWN" ]; then
    result "This printer's FlashForge version is not one the rescue stick knows (app_startup.sh md5 '$_sum'). Logs saved, nothing changed."
    exit 1
fi
log "FlashForge version: $KNOWN"

for _flag in "$CONTROL"/*/Update; do
    if [ -f "$_flag" ]; then
        result "A FlashForge board update is waiting to run ($_flag). Logs saved, nothing changed: let the update finish, then use the stick again."
        exit 1
    fi
done

# ---------------------------------------------------- 4. the repair itself
failed() {
    result "$CHOICE did not finish: $*. Logs saved."
    exit 1
}

# The highest numbered folder in PROGRAM/software: FlashForge's own copy of
# the version it installed, which is what its own watchdog restores from.
stock_version() {
    _best=''
    for _d in "$SW"/*; do
        [ -d "$_d" ] || continue
        _v=`basename "$_d"`
        case "$_v" in ''|*[!0-9.]*) continue ;; esac
        if [ -z "$_best" ] ||
           awk -v a="$_v" -v b="$_best" 'BEGIN {
               na = split(a, x, "."); nb = split(b, y, ".")
               n = (na > nb) ? na : nb
               for (i = 1; i <= n; i++) {
                   u = (i <= na) ? x[i] + 0 : 0
                   v = (i <= nb) ? y[i] + 0 : 0
                   if (u > v) exit 0
                   if (u < v) exit 1
               }
               exit 1 }'; then
            _best=$_v
        fi
    done
    echo "$_best"
}

# FlashForge's screen program back, and the Klipper start script it runs.
#
# Strata's are symlinks into /usr/data/strata. Nothing is ever copied ONTO
# them -- cp and unzip would write through the link into Strata's own files --
# so each stock file is made beside its destination and renamed over it, which
# replaces the link itself. 2.0.x keeps the program zipped (firmwareExe.zip),
# 1.9.7 keeps it as is; both are what FlashForge's own watchdog restores from.
restore_stock() {
    _ver=`stock_version`
    [ -n "$_ver" ] || failed "no FlashForge version folder in $SW"
    _src=$SW/$_ver
    log "restoring FlashForge's screen program from $_src"

    # Both files are looked for BEFORE either is touched: a stock screen
    # program starting Strata's Klipper would be neither printer.
    #
    # The start script is where that version's own run.sh copies it from:
    #   2.0.x   cp $WORK_DIR/klipper/start.sh  /usr/prog/klipper/start.sh
    #   1.9.7   cp $WORK_DIR/start.sh          /usr/prog/klipper/start.sh
    _start=''
    for _c in "$_src/klipper/start.sh" "$_src/start.sh"; do
        if [ -f "$_c" ]; then
            _start=$_c
            break
        fi
    done
    if [ -z "$_start" ] && [ -L "$PROG/klipper/start.sh" ]; then
        failed "FlashForge's Klipper start script is not in $_src, so the stock screen would still start Strata's Klipper"
    fi

    _tmp=$SW/.rescue-new
    rm -rf "$_tmp"
    mkdir -p "$_tmp" || failed "cannot write to $SW"
    if [ -f "$_src/firmwareExe.zip" ]; then
        unzip -o "$_src/firmwareExe.zip" -d "$_tmp" >> "$LOG" 2>&1 ||
            failed "could not unzip $_src/firmwareExe.zip"
    elif [ -f "$_src/firmwareExe" ]; then
        cp "$_src/firmwareExe" "$_tmp/firmwareExe" ||
            failed "could not copy $_src/firmwareExe"
    else
        failed "FlashForge's screen program is not in $_src"
    fi
    [ -s "$_tmp/firmwareExe" ] || failed "the unpacked screen program is empty"
    chmod 755 "$_tmp/firmwareExe"
    mv -f "$_tmp/firmwareExe" "$SW/firmwareExe" || failed "could not put the screen program in place"
    rm -rf "$_tmp"
    log "screen program: FlashForge's $_ver"

    # The Klipper start script ships in the same folder. Without it the stock
    # screen would start Strata's Klipper, so it is put back too. A real file
    # already there with no copy to restore from is FlashForge's own, and is
    # left alone.
    if [ -n "$_start" ]; then
        rm -f "$PROG/klipper/start.sh.rescue-new"
        cp "$_start" "$PROG/klipper/start.sh.rescue-new" &&
            chmod 755 "$PROG/klipper/start.sh.rescue-new" &&
            mv -f "$PROG/klipper/start.sh.rescue-new" "$PROG/klipper/start.sh" ||
            failed "could not put FlashForge's Klipper start script back"
        log "klipper start script: FlashForge's $_ver"
    fi
}

# Strata's own installer, from the strata/ folder: the same files as the
# plain install package. It gates the model itself, so the machine and PID
# from app_startup.sh are handed straight on.
reinstall_strata() {
    _inst=$STICK/strata/runFirmwareExe.sh
    [ -f "$_inst" ] || failed "there is no Strata package in the strata folder on the stick"
    log "running the Strata installer from the stick"
    sh "$_inst" "$1" "$2" >> "$LOG" 2>&1
    _rc=$?
    [ "$_rc" -eq 0 ] || failed "the Strata installer stopped with code $_rc (strata-NOT-INSTALLED.txt on the stick says why)"
    log "Strata installed"
}

case "$CHOICE" in
    stock)  restore_stock ;;
    strata) reinstall_strata "$1" "$2" ;;
esac

# ------------------------------------------------------- 5. done: reboot
# Back to `logs` first, so the next boot -- stick still in -- does not repair
# again. The comment lines are kept, so the file still explains itself.
_new=$STICK/rescue.txt.new
if awk '/^[[:space:]]*#/ { print; next } { next } END { print "logs" }' "$CHOICE_FILE" > "$_new" 2>/dev/null &&
   mv -f "$_new" "$CHOICE_FILE"; then
    result "$CHOICE done. The printer restarts by itself. rescue.txt is set back to logs."
    sync
    reboot -f
    # Only reached when the reboot did not happen.
    exit 1
fi
rm -f "$_new"
result "$CHOICE done, but rescue.txt could not be set back to logs, so the printer was not restarted. Take the stick out, then switch the printer off and on."
exit 1
