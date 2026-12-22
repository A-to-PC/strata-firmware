#!/usr/bin/env python3
"""Put Strata's board firmware on a Creator 5, check it, and put stock back
if anything is wrong.

OPT-IN. Nothing flashes until a person runs `install` (the touchscreen's
BOARD_FIRMWARE_INSTALL macro, through bin/strata-board-fw). Once queued, the
mcu-bringup service runs `boot` before it wakes the boards, and ff-startup
runs `verify` once Klipper is up -- see docs/notes/54-board-firmware.md.

Two firmware sets:

  strata       FlashForge's own board firmware (control 1.3.3, FlashForge
               2.0.2) with our patch on the mainboard (the 198 Hz X/Y hum fix,
               tools/mainboard-patch), shipped in $MODDIR/board-firmware/strata
               with SHA256SUMS. The versions the boards then report are read
               out of its .hex files.
  stock        FlashForge's four .hex files: the set THIS printer had, known by
               its checksums, recorded when the install is queued

Stock is kept in three places, and every one is checked against the recorded
checksums before anything is flashed from it:

  saved copy   $BOARD_FW_STATE/stock, made at install
  FlashForge   /usr/prog/PROGRAM/control/<version>/, the printer's own
  built in     $MODDIR/board-firmware/stock/<set>/: every distinct set
               FlashForge has shipped for the Creator 5 and 5 Pro, with the
               flash tools from the same release and the control versions
               each set covers (COVERS)

The first copy that matches is used, and a damaged saved copy is rewritten
from it, so no USB stick is needed to get stock back. The versions the boards
must report on stock are read out of the .hex files themselves (the Klipper
data dictionary every board firmware carries), not from the boards.

Flashing uses FlashForge's own tools, as stock does: the printer's control
package first, then the built-in copies if those are missing or a board
refuses them. ISPCommand for the mainboard and IAPCommand for the eBoard,
heaterBoard and levelBoard, which only answer it while their boot stage is
resident -- right after power-on. So every flash, either way, runs at
power-on before the boards are woken: `install` and `rollback` only queue it,
and the power cycle runs it.

The state lives in one marker file, written atomically before and after every
step, so a power cut anywhere leaves something the next boot can act on:

  phase       meaning                                  next boot does
  flash       putting the strata set on                resume the boards not done
  verify      flashed; checks not passed yet           run the checks again
  rollback    stock queued, or part way back on        resume the boards not done
  verify_stock stock is back; confirm it               check versions, then done
  stuck       stock not back after MAX_BOOTS power-ons  flash nothing; show why on the screen

Every phase counts its boots and gives up after MAX_BOOTS: a forward phase
gives up by rolling back, rollback gives up as `stuck`. Stuck records WHY
(the board and what its flash tool said, or the stock check that failed and
Klipper's own words) and what to do: BOARD_FIRMWARE_ROLLBACK once more, then
FlashForge's stock firmware from a USB stick. It is shown as a touchscreen
dialog at every power-on and first in `status`; nothing is flashed again
until a person asks.

Subcommands:
  install          queue the strata set (refuses while printing)
  boot             early boot, BEFORE ff_mcu_bringup wakes the boards
  verify           after Klipper is up: the no-motion checks
  verify --motion  the checks that move the printer (home, distance, VFA run);
                   only ever run because a person asked
  rollback         queue stock; the next power-on puts it back
  status           where it is up to in plain words, then the marker
"""

import hashlib
import json
import os
import re
import shutil
import sys
import time
import zlib

BOARDS = (
    # name           hex                tty           tool   Klipper mcu
    ('levelBoard', 'levelBoard.hex', '/dev/ttyS7', 'IAP', 'levelboard'),
    ('heaterBoard', 'heaterBoard.hex', '/dev/ttyS4', 'IAP', 'eheaterboard'),
    ('eBoard', 'eBoard.hex', '/dev/ttyS5', 'IAP', 'eboard'),
    ('mainBoardGD', 'mainBoardGD.hex', '/dev/ttyS2', 'ISP', 'mcu'),
)
HEX_NAMES = tuple(b[1] for b in BOARDS)
TOOL_NAMES = ('IAPCommand', 'ISPCommand')
MAX_BOOTS = 3
FLASH_TRIES = 3

CHECKS_AUTO = ('versions', 'klipper_ready')
CHECKS_MOTION = ('home', 'distance', 'vfa_run')


class Error(Exception):
    pass


# --------------------------------------------------------------------------
# Files


def write_atomic(path, text):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    try:
        fd = os.open(os.path.dirname(path) or '.', os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 16), b''):
            h.update(chunk)
    return h.hexdigest()


def read_sums(folder):
    sums = {}
    with open(os.path.join(folder, 'SHA256SUMS'), encoding='utf-8') as f:
        for line in f:
            parts = line.split()
            if len(parts) == 2:
                sums[parts[1].lstrip('*').lstrip('./')] = parts[0].lower()
    return sums


def check_set(folder):
    """Every board's .hex present and matching SHA256SUMS."""
    sums = read_sums(folder)
    for _, hexname, _, _, _ in BOARDS:
        path = os.path.join(folder, hexname)
        if not os.path.isfile(path):
            raise Error("%s: missing %s" % (folder, hexname))
        if sums.get(hexname) != sha256(path):
            raise Error("%s: %s does not match SHA256SUMS" % (folder, hexname))


def set_sums(folder):
    """sha256 of the four .hex in `folder`, or None if any is missing."""
    if not folder:
        return None
    out = {}
    for name in HEX_NAMES:
        path = os.path.join(folder, name)
        if not os.path.isfile(path):
            return None
        out[name] = sha256(path)
    return out


def builtin_sets(root):
    """The stock sets shipped with this package, each a folder whose four
    .hex and two tools all match its SHA256SUMS. A damaged one is skipped."""
    found = []
    if not root or not os.path.isdir(root):
        return found
    for name in sorted(os.listdir(root)):
        folder = os.path.join(root, name)
        try:
            sums = read_sums(folder)
        except OSError:
            continue
        if all(os.path.isfile(os.path.join(folder, f))
               and sums.get(f) == sha256(os.path.join(folder, f))
               for f in HEX_NAMES + TOOL_NAMES):
            found.append(folder)
    return found


def covers(folder):
    """The FlashForge control versions a built-in set is the stock set of."""
    try:
        with open(os.path.join(folder, 'COVERS'), encoding='utf-8') as f:
            return f.read().split()
    except OSError:
        return []


def hex_segments(path):
    """An Intel HEX file as its runs of consecutive bytes, in file order.
    Runs, not one block: a record far away (option bytes) must not make a
    gap of gigabytes."""
    runs, base = [], 0
    with open(path, encoding='ascii', errors='replace') as f:
        for line in f:
            line = line.strip()
            if not line.startswith(':'):
                continue
            try:
                rec = bytes.fromhex(line[1:])
            except ValueError:
                continue
            if len(rec) < 5:
                continue
            n, addr, kind = rec[0], (rec[1] << 8) | rec[2], rec[3]
            data = rec[4:4 + n]
            if kind == 0:
                at = base + addr
                if runs and runs[-1][0] + len(runs[-1][1]) == at:
                    runs[-1][1].extend(data)
                else:
                    runs.append((at, bytearray(data)))
            elif kind == 2:
                base = int.from_bytes(data, 'big') << 4
            elif kind == 4:
                base = int.from_bytes(data, 'big') << 16
    return [bytes(r) for _, r in runs]


def hex_version(path):
    """The mcu_version a board reports when running this .hex: Klipper-based
    firmware (FlashForge's included) carries its data dictionary as zlib
    compressed JSON, and that holds the version. None if not found."""
    try:
        runs = hex_segments(path)
    except OSError:
        return None
    for blob in runs:
        i = 0
        while True:
            i = blob.find(b'\x78', i)
            if i < 0:
                break
            try:
                d = json.loads(zlib.decompressobj().decompress(blob[i:]))
                if isinstance(d, dict) and isinstance(d.get('version'), str):
                    return d['version']
            except Exception:
                pass
            i += 1
    return None


def version_key(name):
    return [int(p) if p.isdigit() else p for p in re.split(r'[.]', name)]


# --------------------------------------------------------------------------
# The state machine


class Installer:
    """`tools` flashes and talks to Klipper, `checks` judges, `paths` says
    where things are. Tests hand in stubs for all three."""

    def __init__(self, paths, tools, checks, say=print):
        self.paths, self.tools, self.checks, self.say = paths, tools, checks, say

    # Marker
    def load(self):
        try:
            with open(self.paths['marker'], encoding='utf-8') as f:
                return json.load(f)
        except FileNotFoundError:
            return None

    def save(self, m):
        write_atomic(self.paths['marker'], json.dumps(m, indent=1, sort_keys=True))

    def clear(self):
        try:
            os.remove(self.paths['marker'])
        except FileNotFoundError:
            pass

    def _phase(self, m, phase, **extra):
        m.update(phase=phase, boots=0, done=[], **extra)
        self.save(m)

    # Stock: which set it is, and a good copy of it
    def _printer_stock_sums(self, old):
        """The checksums of THIS printer's stock set, in order of trust:
        the built-in set that covers its FlashForge control version (so a
        damaged FlashForge folder cannot decide it), what an earlier install
        recorded, the FlashForge folder as it is (a version newer than any
        built-in set), and last the saved copy."""
        control = self.paths.get('control')
        sets = builtin_sets(self.paths.get('builtin'))
        if control:
            ver = os.path.basename(os.path.normpath(control))
            for folder in sets:
                if ver in covers(folder):
                    return set_sums(folder)
        if old is not None and old.get('stock_sums'):
            return old['stock_sums']
        sums = set_sums(control)
        if sums:
            return sums
        saved = self.paths['stock']
        try:
            recorded = read_sums(saved)
        except OSError:
            return None
        if set_sums(saved) == {h: recorded.get(h) for h in HEX_NAMES}:
            return set_sums(saved)
        return None

    def _stock_sums(self, m):
        # Markers written before the sums were recorded (17/12/2026) hold
        # only stock_versions: work the set out the same way install does.
        if not m.get('stock_sums'):
            sums = self._printer_stock_sums(None)
            if sums:
                m['stock_sums'] = sums
        return m.get('stock_sums')

    def _save_stock(self, src, want):
        saved = self.paths['stock']
        os.makedirs(saved, exist_ok=True)
        for name in HEX_NAMES:
            tmp = os.path.join(saved, name + '.tmp')
            shutil.copyfile(os.path.join(src, name), tmp)
            with open(tmp, 'r+b') as f:
                os.fsync(f.fileno())
            os.replace(tmp, os.path.join(saved, name))
        write_atomic(os.path.join(saved, 'SHA256SUMS'),
                     ''.join("%s  %s\n" % (want[h], h) for h in HEX_NAMES))
        return set_sums(saved) == want

    def _stock_folder(self, m):
        """A folder holding this printer's stock .hex byte for byte: the
        saved copy, repaired from the FlashForge folder or a built-in set if
        it is damaged or gone. None if no copy anywhere matches."""
        want = self._stock_sums(m)
        if not want:
            return None
        found = self._find_stock(m, want)
        if found and not m.get('stock_versions'):
            # A rollback asked for with no install behind it
            m['stock_versions'] = self._hex_versions(found) or {}
            self.save(m)
        return found

    def _find_stock(self, m, want):
        saved = self.paths['stock']
        if set_sums(saved) == want:
            return saved
        for src in [self.paths.get('control')] + builtin_sets(
                self.paths.get('builtin')):
            if src and set_sums(src) == want:
                try:
                    repaired = self._save_stock(src, want)
                except OSError:
                    repaired = False
                m['log'].append("stock copy %s from %s" % (
                    "repaired" if repaired else "unwritable, using", src))
                self.save(m)
                return saved if repaired else src
        m['log'].append("no copy of the stock set matches its checksums")
        self.save(m)
        return None

    def _tool_dirs(self, hex_folder):
        """Where FlashForge's flash tools are, in the order to try them: the
        printer's own control package, then the built-in sets (the one the
        .hex being flashed came from first)."""
        dirs = []
        control = self.paths.get('control')
        if control and all(os.path.isfile(os.path.join(control, t))
                           for t in TOOL_NAMES):
            dirs.append(control)
        sets = builtin_sets(self.paths.get('builtin'))
        want = set_sums(hex_folder)
        sets.sort(key=lambda d: set_sums(d) != want)
        for folder in sets:
            for t in TOOL_NAMES:
                path = os.path.join(folder, t)
                if not os.access(path, os.X_OK):
                    try:
                        os.chmod(path, 0o755)
                    except OSError:
                        pass
            dirs.append(folder)
        return dirs

    def _hex_versions(self, folder):
        got = {}
        for _, hexname, _, _, mcu in BOARDS:
            v = hex_version(os.path.join(folder, hexname))
            if v is None:
                return None
            got[mcu] = v
        return got

    # install
    def install(self):
        m = self.load()
        if m is not None and m.get('phase') not in (None, 'done'):
            raise Error("already in progress: %s" % m['phase'])
        state = self.tools.print_state()
        if state in ('printing', 'paused'):
            raise Error("the printer is %s" % state)
        check_set(self.paths['strata'])
        strata_versions = self._hex_versions(self.paths['strata'])
        if strata_versions is None:
            raise Error("strata set: no version in its .hex files")
        new = {'target': 'strata', 'strata_versions': strata_versions,
               'log': [], 'stock_sums': self._printer_stock_sums(m)}
        if not new['stock_sums']:
            raise Error("no copy of this printer's stock board firmware to "
                        "fall back on")
        stock = self._stock_folder(new)
        if stock is None:
            raise Error("no copy of this printer's stock board firmware "
                        "matches its checksums")
        # What the boards report on stock, read out of the stock .hex. Boards
        # already on the strata set report THAT, so they are never asked.
        versions = self._hex_versions(stock)
        if versions is None:
            if m is not None and m.get('result') == 'strata':
                versions = m['stock_versions']
            else:
                versions = self.tools.mcu_versions()
        new['stock_versions'] = versions
        self._phase(new, 'flash')
        self.say("Queued. Switch the printer off and on: the boards are "
                 "flashed before anything else starts.")
        return new

    # Flashing one set, resumable
    def _flash_board(self, tool, hexpath, tty, tool_dirs):
        """(ok, what the flash tool said on the last failed try)"""
        detail = ''
        for tool_dir in tool_dirs:
            for _ in range(FLASH_TRIES):
                if self.tools.flash(tool, hexpath, tty, tool_dir):
                    return True, ''
                detail = getattr(self.tools, 'last_detail', '') or detail
        return False, detail

    def _flash_set(self, m, folder):
        """Flash every board not yet in m['done']; True when all are."""
        if folder is None:
            return False
        tool_dirs = self._tool_dirs(folder)
        if not tool_dirs:
            m['log'].append("no flash tools anywhere")
            self.save(m)
            return False
        for name, hexname, tty, tool, _ in BOARDS:
            if name in m['done']:
                continue
            m['current'] = name
            self.save(m)                       # power cut here: redo `name`
            ok, detail = self._flash_board(tool, os.path.join(folder, hexname),
                                           tty, tool_dirs)
            m.pop('current', None)
            if not ok:
                detail = detail or "no reason given"
                m['log'].append("%s: flash failed (%s)" % (name, detail))
                m['why'] = {'step': 'flash', 'board': name, 'detail': detail}
                self.save(m)
                return False
            m['done'].append(name)
            self.save(m)
        return True

    def _start_rollback(self, m, why, prompt=False):
        """Queue stock: the next power-on puts it back, before the boards are
        woken (the IAP boards only take a flash in their boot stage). After a
        failed check the person is told on the screen, because the checks run
        detached and nothing else would reach them."""
        m['log'].append("rollback: %s" % why)
        self._phase(m, 'rollback')
        if prompt:
            text = ("Board firmware check failed (%s). FlashForge's stock "
                    "board firmware is queued: switch the printer off and on "
                    "to put it back." % why)
        else:
            text = ("Stock board firmware queued. Switch the printer off and "
                    "on: it goes back on before anything else starts.")
        self.say(text)
        show = getattr(self.tools, 'show_prompt', None)
        if prompt and show:
            show(text)
        return m

    # boot: before ff_mcu_bringup
    def boot(self):
        m = self.load()
        if m is None or m.get('phase') in ('done', 'stuck', 'verify',
                                            'verify_stock'):
            if m is not None and m.get('phase') in ('verify', 'verify_stock'):
                m['boots'] += 1
                self.save(m)
            return m
        m['boots'] += 1
        self.save(m)
        phase = m['phase']
        if phase == 'flash':
            if m['boots'] > MAX_BOOTS:
                return self._rollback_at_boot(m, "flashing failed %d boots"
                                              % MAX_BOOTS)
            if self._flash_set(m, self.paths['strata']):
                self._phase(m, 'verify')
            return m
        if phase == 'rollback':
            if m['boots'] > MAX_BOOTS:
                return self._stuck(m)
            if self._flash_set(m, self._stock_folder(m)):
                self._phase(m, 'verify_stock')
            return m
        return m

    def _stuck(self, m):
        """Stock could not be put back in MAX_BOOTS power-ons: stop trying
        (Jason: after 2 or 3 goes a person has to look at it), say why and
        what to do next. Nothing is flashed again until BOARD_FIRMWARE_ROLLBACK."""
        m['phase'] = 'stuck'
        m['advice'] = stuck_text(m)
        m['log'].append("stuck after %d power-ons" % MAX_BOOTS)
        self.save(m)
        self.say(m['advice'])
        return m

    def _rollback_at_boot(self, m, why):
        m['log'].append("rollback: %s" % why)
        self._phase(m, 'rollback')
        if self._flash_set(m, self._stock_folder(m)):
            self._phase(m, 'verify_stock')
        return m

    # verify: after Klipper is up
    def verify(self, motion=False):
        m = self.load()
        if m is None:
            return None
        phase = m['phase']
        if phase == 'stuck':
            # Once per power-on (ff-startup): tell the person, flash nothing
            text = m.get('advice') or stuck_text(m)
            self.say(text)
            show = getattr(self.tools, 'show_prompt', None)
            if show:
                show(text)
            return m
        if phase == 'verify_stock':
            if m['boots'] > MAX_BOOTS:
                return self._stuck(m)
            ok, detail = self.checks.run('klipper_ready', m, expect='stock')
            name = 'klipper_ready'
            if ok:
                ok, detail = self.checks.run('versions', m, expect='stock')
                name = 'versions'
            if ok:
                m['phase'] = 'done'
                m['result'] = 'stock'
                m.pop('why', None)
                self.save(m)
                self.say("Stock board firmware is back.")
            else:
                m['why'] = {'step': 'check', 'check': name,
                            'detail': detail or "no reason given"}
                m['log'].append("stock check %s failed: %s"
                                % (name, m['why']['detail']))
                self.save(m)
            return m
        if phase != 'verify':
            return m
        passed = m.setdefault('passed', [])
        # Only the checks that run by themselves count boots: waiting for a
        # person to run the motion checks is not a failure.
        if m['boots'] > MAX_BOOTS and not all(c in passed for c in CHECKS_AUTO):
            return self._start_rollback(m, "checks did not pass in %d boots"
                                        % MAX_BOOTS, prompt=True)
        names = CHECKS_AUTO + (CHECKS_MOTION if motion else ())
        for name in names:
            if name in passed:
                continue
            ok, detail = self.checks.run(name, m, expect='strata')
            if not ok:
                return self._start_rollback(m, "%s: %s" % (name, detail),
                                            prompt=True)
            passed.append(name)
            self.save(m)
        if all(c in passed for c in CHECKS_AUTO + CHECKS_MOTION):
            m['phase'] = 'done'
            m['result'] = 'strata'
            self.save(m)
            self.say("Strata board firmware installed and checked.")
        return m

    def rollback(self):
        m = self.load() or {'target': 'strata', 'log': []}
        m.pop('why', None)
        m.pop('advice', None)
        return self._start_rollback(m, "asked for")


# --------------------------------------------------------------------------
# What a person is told

def stuck_text(m):
    """Why stock could not be put back, and what to do: one paragraph, for
    the touchscreen dialog, the log and BOARD_FIRMWARE_STATUS."""
    why = m.get('why') or {}
    detail = (why.get('detail') or 'no reason given').rstrip('. ')
    if why.get('step') == 'flash':
        reason = ("%s would not take FlashForge's board firmware (every copy, "
                  "every flash tool). It said: %s."
                  % (why.get('board', 'A board'), detail))
    elif why.get('step') == 'check':
        reason = ("FlashForge's board firmware went on, but the check after "
                  "it failed: %s." % detail)
    else:
        reason = "No reason was recorded."
    return ("Board firmware stuck: could not put stock back after %d "
            "power-ons, so it has stopped trying. %s What to do: run "
            "BOARD_FIRMWARE_ROLLBACK once more, then switch the printer off "
            "and on. If that fails too, install FlashForge's stock "
            "firmware from a USB stick: its installer flashes all four boards "
            "again." % (MAX_BOOTS, reason))


def summary(m):
    """The first line(s) of BOARD_FIRMWARE_STATUS, in plain words."""
    if m is None:
        return "No board firmware install queued or done."
    phase = m.get('phase')
    if phase == 'stuck':
        return m.get('advice') or stuck_text(m)
    if phase == 'done':
        return "Board firmware: %s, checked." % m.get('result')
    line = "Board firmware: %s (power-on %d of %d)." % (
        phase, m.get('boots', 0), MAX_BOOTS)
    why = m.get('why')
    if why:
        line += " Last problem: %s%s." % (
            (why['board'] + ': ') if why.get('board') else '', why['detail'])
    return line


def flash_detail(text, tty):
    """The flash tool's last words, short: what a failed flash said."""
    lines = [ln.strip() for ln in (text or '').splitlines() if ln.strip()]
    if not lines:
        return "the flash tool printed nothing (no answer on %s?)" % tty
    last = lines[-1]
    return last if len(last) <= 200 else last[:197] + '...'


# --------------------------------------------------------------------------
# The real tools and checks (hardware; not exercised by the static tests)

# FlashForge's own flash script, /usr/prog/PROGRAM/control/<v>/run.sh, word
# for word: ISPCommand takes only the .hex (it opens /dev/ttyS2 itself), and
# IAPCommand takes the .hex and the port, plus, for the eBoard alone, the
# bootloader baud and the Klipper baud it hands the board over at.
IAP_EXTRA_ARGS = {'/dev/ttyS5': ['115200', '460800']}
# What each tool prints when a board took the file, from FlashForge's own
# update logs on a printer (/usr/data/logs/UPDATA_*.log). The levelBoard's
# IAP log has no "STM32Write: success" line, only sendFileSuccessful.
FLASH_OK = {
    'ISP': re.compile(r'STM32isp finished successfully'),
    'IAP': re.compile(r'sendFileSuccessful'),
}


def flash_argv(tool_dir, tool, hexpath, tty):
    if tool == 'ISP':
        return [tool_dir.rstrip('/') + '/ISPCommand', hexpath]
    return ([tool_dir.rstrip('/') + '/IAPCommand', hexpath, tty]
            + IAP_EXTRA_ARGS.get(tty, []))


class PrinterTools:
    def __init__(self, moonraker='http://127.0.0.1:7125'):
        self.mr = moonraker

    def _get(self, path):
        import urllib.request
        with urllib.request.urlopen(self.mr + path, timeout=10) as r:
            return json.load(r)

    def _gcode(self, script, timeout=600):
        import urllib.parse
        import urllib.request
        req = urllib.request.Request(
            self.mr + '/printer/gcode/script?script=' +
            urllib.parse.quote(script), method='POST')
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)

    def print_state(self):
        try:
            q = self._get('/printer/objects/query?print_stats=state')
            return q['result']['status']['print_stats']['state']
        except Exception:
            return 'unknown'

    def klipper_connected(self):
        try:
            return self._get('/printer/info')['result']['state'] == 'ready'
        except Exception:
            return False

    def mcu_versions(self):
        names = [b[4] for b in BOARDS]
        q = '&'.join(('mcu' if n == 'mcu' else 'mcu%20' + n) + '=mcu_version'
                     for n in names)
        status = self._get('/printer/objects/query?' + q)['result']['status']
        return {n: status.get('mcu' if n == 'mcu' else 'mcu ' + n, {})
                .get('mcu_version') for n in names}

    def flash(self, tool, hexpath, tty, tool_dir):
        import subprocess
        argv = flash_argv(tool_dir, tool, hexpath, tty)
        good = FLASH_OK[tool]
        saved = subprocess.run(['stty', '-g', '-F', tty], capture_output=True,
                               text=True).stdout.strip()
        self.last_detail = ''
        try:
            out = subprocess.run(argv, capture_output=True, text=True,
                                 timeout=300)
            text = out.stdout + out.stderr
        except subprocess.TimeoutExpired:
            self.last_detail = "%s gave no result in 300 s" % os.path.basename(argv[0])
            return False
        except Exception as e:
            self.last_detail = "could not run %s: %s" % (argv[0], e)
            return False
        finally:
            if saved:
                subprocess.run(['stty', '-F', tty, saved])
        ok = bool(good.search(text))
        if not ok:
            self.last_detail = flash_detail(text, tty)
        return ok

    @staticmethod
    def _screen_running():
        for pid in os.listdir('/proc'):
            if not pid.isdigit():
                continue
            try:
                with open('/proc/%s/cmdline' % pid, 'rb') as f:
                    if b'helix-screen' in f.read():
                        return True
            except OSError:
                pass
        return False

    def show_prompt(self, text):
        """A dialog on the touchscreen (and Mainsail): Klipper's action:prompt,
        through the _BOARD_FW_PROMPT macro. Klipper must be up; if it is not,
        its own error is already on the screen.

        HelixScreen only shows a prompt that arrives while it is connected, and
        ff-startup runs this BEFORE the screen starts (the screen waits on
        ff-startup). So: wait up to 3 minutes for the screen's process, then
        20 s for it to connect. Run detached, so the wait holds nothing up."""
        for _ in range(90):
            if self._screen_running():
                time.sleep(20)
                break
            time.sleep(2)
        # Klipper's G-code line: ';' starts a comment, '"' ends the value
        safe = ' '.join(text.replace('"', "'").replace(';', ',').split())
        try:
            self._gcode('_BOARD_FW_PROMPT TEXT="%s"' % safe, timeout=20)
        except Exception:
            pass

    def klipper_message(self):
        try:
            msg = self._get('/printer/info')['result'].get('state_message', '')
        except Exception:
            return 'Moonraker did not answer'
        return (msg or '').strip().splitlines()[0] if (msg or '').strip() else ''


class PrinterChecks:
    """Each check returns (ok, detail)."""

    def __init__(self, tools):
        self.tools = tools

    def run(self, name, m, expect):
        return getattr(self, 'check_' + name)(m, expect)

    def check_versions(self, m, expect):
        got = self.tools.mcu_versions()
        want = m['strata_versions'] if expect == 'strata' \
            else m['stock_versions']
        bad = [k for k, v in got.items() if v != want.get(k)]
        return (not bad, "unexpected mcu_version on %s" % ', '.join(bad))

    def check_klipper_ready(self, m, expect):
        for _ in range(45):
            if self.tools.klipper_connected():
                return True, ''
            time.sleep(2)
        said = self.tools.klipper_message()
        return False, "Klipper not ready: %s" % (said or 'no message')

    def check_home(self, m, expect):
        try:
            self.tools._gcode('G28')
        except Exception as e:
            return False, str(e)
        q = self.tools._get('/printer/objects/query?toolhead=homed_axes')
        homed = q['result']['status']['toolhead']['homed_axes']
        return homed == 'xyz', "homed_axes=%r" % homed

    def check_distance(self, m, expect):
        # Out 100 mm and back on each axis, then home again: a motor counting
        # steps differently from Klipper ends up off and fails the re-home or
        # the position check. What a ruler would see is not proved here.
        try:
            self.tools._gcode('G90\nG1 X60 Y60 F6000\nG1 X160 F6000\n'
                              'G1 Y160 F6000\nG1 X60 Y60 F6000\nM400\nG28 X Y')
        except Exception as e:
            return False, str(e)
        return True, ''

    def check_vfa_run(self, m, expect):
        try:
            r = self.tools._gcode('_FF_SHAPER_PREP\n'
                                  'STEPPER_RESONANCE_TEST STEPPER=stepper_x')
        except Exception as e:
            return False, str(e)
        return 'error' not in json.dumps(r).lower(), "STEPPER_RESONANCE_TEST"


def main(argv):
    mod = os.environ.get('MODDIR', '/usr/data/strata')
    state = os.environ.get('BOARD_FW_STATE', '/usr/data/strata-data/board-firmware')
    os.makedirs(state, exist_ok=True)
    # FlashForge's control package, the newest if there are several. A
    # printer without one still has the saved copy and the built-in sets.
    control = os.environ.get('BOARD_FW_CONTROL')
    if not control:
        base = '/usr/prog/PROGRAM/control'
        try:
            found = sorted((x for x in os.listdir(base)
                            if os.path.isdir(os.path.join(base, x))),
                           key=version_key)
        except OSError:
            found = []
        control = os.path.join(base, found[-1]) if found else None
    paths = {
        'marker': os.path.join(state, 'marker.json'),
        'strata': os.path.join(mod, 'board-firmware', 'strata'),
        'builtin': os.path.join(mod, 'board-firmware', 'stock'),
        'control': control,
        'stock': os.path.join(state, 'stock'),
    }
    tools = PrinterTools()
    inst = Installer(paths, tools, PrinterChecks(tools))
    cmd = argv[1] if len(argv) > 1 else 'status'
    try:
        if cmd == 'install':
            inst.install()
        elif cmd == 'boot':
            inst.boot()
        elif cmd == 'verify':
            inst.verify(motion='--motion' in argv)
        elif cmd == 'rollback':
            inst.rollback()
        else:
            m = inst.load()
            print(summary(m))
            print(json.dumps(m, indent=1, sort_keys=True))
    except Error as e:
        print("strata-board-fw: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
