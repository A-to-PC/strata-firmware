# FlashForge VDS filament dryer: status, drying, presets and firmware update.
#
# Jason's design (22/12/2026): the VDS keeps FlashForge's own firmware ("leave
# it stock and add presets to strata"); Strata talks to it, keeps the drying
# presets, and can update it with FlashForge's VDS firmware the way the stock
# application does ("strata needs to be able to update it").
#
# The VDS is a separate board on the SoC's /dev/ttyS3, 115200 8N1. It answers
# one text command at a time and never speaks first (checked on a printer,
# 22/12/2026). What it understands was read out of FlashForge's VDS firmware
# (V1.0.2 / V1.0.5) and the stock application (firmwareExe), and the status,
# version and settings replies were checked against a real VDS:
#
#   M10 C<ch> L<temp> S<minutes>  start drying (temp 45-85, minutes 60-2880)
#   M11 C<ch>                     stop
#   M12 C<ch>                     pause (heater off; there is no resume)
#   M13 C<ch> L<0|1>              keep dry (automatic dehumidify) off / on
#   M14                           status (read only)
#   M16                           firmware version (read only)
#   M17                           enter its bootloader (firmware update)
#   M21 A..J                      write its settings
#   M22                           read its settings (read only)
#
# <ch> is 0 for chamber A, 1 for B, 2 for both. Every command that does
# something replies "Mxx ok."; the VDS sends NO error replies (a bad command
# gets silence) and drops a reply if the previous one is still going out, so
# commands go one at a time here, each waiting for its reply.
#
# "M10 ok." comes back even when a fault stops the chamber from starting, so
# every start is followed by a status read: a chamber that is not drying a few
# seconds later is reported, with the fault.
#
# M14: "M14 ok. <screen> A:<11 numbers> B:<11 numbers>", per chamber:
#   0 run state (0 idle, 2 drying, 3 paused)   6 lifetime drying minutes
#   1 run type (0 none, 1 keep dry, 2 drying)  7 humidity sensor fault
#   2 humidity %                               8 temperature sensor fault
#   3 temperature C (as its own screen shows)  9 heater fault (over 100 C or
#   4 minutes left                               no heat-up)
#   5 keep dry on                             10 fan fault
#
# The firmware update runs FlashForge's procedure in strata-vds-fw (the
# board-firmware package), proven on a printer (V1.0.3 -> V1.0.5, 22/12/2026).
# This module lets go of the port while it runs and takes it back after.
#
# Copyright (C) 2026 A to PC
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import errno
import logging
import os
import re
import subprocess

try:
    import termios
except ImportError:                       # tests on a host without termios
    termios = None

CHAMBERS = {'A': 0, 'B': 1, 'AB': 2}
MIN_TEMP, MAX_TEMP = 45, 85               # the VDS refuses anything else
MIN_MINUTES, MAX_MINUTES = 60, 2880
FAULTS = ('humidity_sensor', 'temperature_sensor', 'heater', 'fan')
RUN_STATES = {0: 'idle', 2: 'drying', 3: 'paused'}
RUN_TYPES = {0: 'none', 1: 'keep_dry', 2: 'drying'}

# FlashForge's own drying table, from the stock application (name, temp C,
# minutes, highest temp the material may be set to). Overridden or extended
# per material in printer.cfg: [ff_vds] preset_<name>: temp, minutes, max
DEFAULT_PRESETS = (
    ('PLA', 50, 480, 55), ('PETG', 65, 480, 75), ('TPU', 70, 720, 80),
    ('PLA-CF', 50, 480, 55), ('PETG-CF', 65, 480, 75), ('SILK', 50, 480, 55),
    ('PVA', 75, 720, 85), ('BVOH', 75, 720, 85), ('S-Multi', 80, 720, 85),
    ('S-PAHT', 80, 720, 85), ('ABS', 80, 720, 85), ('ASA', 80, 720, 85),
    ('PA-CF', 80, 720, 85), ('PET-CF', 80, 720, 85), ('PAHT-CF', 80, 720, 85),
    ('ASA-CF', 85, 720, 85), ('ASA-GF', 80, 720, 85), ('ABS-GF', 80, 720, 85),
    ('PPA-CF', 85, 720, 85), ('PPS-CF', 85, 720, 85), ('HIPS', 80, 720, 85),
    ('PC', 80, 720, 85), ('PA', 80, 720, 85), ('ABS-CF', 80, 720, 85),
    ('Other', 50, 480, 85),
)

VERSION_RE = re.compile(r'V(\d+)\.(\d+)\.(\d+)')
HEX_RE = re.compile(r'^VDS_V(\d+)\.(\d+)\.(\d+)(?:_\d+)?\.hex$')
PROGRESS_RE = re.compile(r'^PROGRESS (\d+)/(\d+)')


def parse_version(text):
    """'M16 ok. V1.0.5_2026.10.22_Alpha' -> (1, 0, 5); None if no version."""
    m = VERSION_RE.search(text or '')
    return tuple(int(x) for x in m.groups()) if m else None


def version_text(v):
    return 'V%d.%d.%d' % v if v else ''


def parse_status(line):
    """An M14 reply -> {'screen_fault': bool, 'A': {...}, 'B': {...}}, or None
    if it is not a whole M14 reply (both chambers need all 11 numbers)."""
    if not line or 'Boot' in line:
        return None
    parts = line.split()
    if len(parts) < 3 or parts[0] != 'M14' or parts[1] != 'ok.':
        return None
    try:
        screen = int(parts[2])
    except ValueError:
        return None
    blocks, name = {}, None
    for tok in parts[3:]:
        if tok[:2] in ('A:', 'B:'):
            name = tok[0]
            blocks[name] = []
            tok = tok[2:]
            if not tok:
                continue
        if name is None:
            return None
        try:
            blocks[name].append(int(tok))
        except ValueError:
            return None
    out = {'screen_fault': screen != 0}
    for name in ('A', 'B'):
        v = blocks.get(name)
        if v is None or len(v) < 11:
            return None
        out[name] = {
            'state': RUN_STATES.get(v[0], 'unknown'),
            'run_type': RUN_TYPES.get(v[1], 'unknown'),
            'humidity': v[2],
            'temperature': v[3],
            'remaining': v[4],
            'keep_dry': bool(v[5]),
            'lifetime_minutes': v[6],
            'faults': [f for f, on in zip(FAULTS, v[7:11]) if on],
        }
    return out


def parse_settings(line):
    """An M22 reply -> its ten numbers, or None."""
    parts = (line or '').split()
    if len(parts) < 12 or parts[0] != 'M22' or parts[1] != 'ok.':
        return None
    try:
        return [int(x) for x in parts[2:12]]
    except ValueError:
        return None


SETTING_LETTERS = 'ABCDEFGHIJ'
SOUND = 2       # C: the tune the VDS plays when a drying run finishes


def settings_command(settings):
    """Ten settings -> the M21 that writes them. The VDS ignores an M21
    that is missing any of the ten letters."""
    return 'M21 ' + ' '.join('%s%d' % (k, n)
                             for k, n in zip(SETTING_LETTERS, settings))


def parse_preset(name, text):
    """'50, 480, 55' -> (name, 50, 480, 55), checked against the VDS's
    limits. Raises ValueError with the reason."""
    vals = [v.strip() for v in text.split(',')]
    if len(vals) not in (2, 3):
        raise ValueError("preset %s: want 'temp, minutes[, max]'" % name)
    temp, minutes = int(vals[0]), int(vals[1])
    top = int(vals[2]) if len(vals) == 3 else MAX_TEMP
    if not MIN_TEMP <= top <= MAX_TEMP:
        raise ValueError("preset %s: max %d is outside %d-%d C"
                         % (name, top, MIN_TEMP, MAX_TEMP))
    if not MIN_TEMP <= temp <= top:
        raise ValueError("preset %s: temp %d is outside %d-%d C"
                         % (name, temp, MIN_TEMP, top))
    if not MIN_MINUTES <= minutes <= MAX_MINUTES:
        raise ValueError("preset %s: %d minutes is outside %d-%d"
                         % (name, minutes, MIN_MINUTES, MAX_MINUTES))
    return (name, temp, minutes, top)


def newest_firmware(folder):
    """The highest VDS_V*.hex in folder -> (path, version), or (None, None)."""
    best = (None, None)
    try:
        names = os.listdir(folder)
    except OSError:
        return best
    for n in names:
        m = HEX_RE.match(n)
        if m:
            v = tuple(int(x) for x in m.groups())
            if best[1] is None or v > best[1]:
                best = (os.path.join(folder, n), v)
    return best


class FFVds:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.port = config.get('serial', '/dev/ttyS3')
        self.poll_interval = config.getfloat('poll_interval', 2., minval=.5)
        self.reply_timeout = config.getfloat('reply_timeout', 2., minval=.2)
        self.lost_after = config.getfloat('lost_after', 10., minval=2.)
        self.start_check = config.getfloat('start_check_delay', 4., minval=1.)
        # The VDS drops a reply if a command lands while its last reply is
        # still going out (seen on the printer, 22/12/2026: an M22 sent the
        # instant the M16 reply ended was never answered), so the next
        # command waits this long after a reply.
        self.command_gap = config.getfloat('command_gap', .1, minval=0.)
        self.firmware_dir = config.get(
            'firmware_dir', '/usr/data/strata/board-firmware/vds')
        self.flasher = config.get('flasher', '/usr/data/strata/bin/strata-vds-fw')
        self.presets = self._load_presets(config)
        # serial
        self.fd = None
        self.fd_handle = None
        self.rx = b''
        self.queue = []                    # [(command, completion or None)]
        self.waiting = None                # (command, completion, deadline)
        self.quiet_until = 0.
        self.next_poll = 0.
        # what the VDS last told us
        self.status = None
        self.last_good = None
        self.version = None
        self.version_full = ''
        self.in_boot = False
        self.settings = None
        self.started = {'A': None, 'B': None}   # (material, temp, minutes)
        self.last_error = ''
        # firmware update
        self.fw_path, self.fw_version = newest_firmware(self.firmware_dir)
        self.update_proc = None
        self.update_out = b''
        self.updating = False
        self.update_progress = 0
        self.update_message = ''
        self.poll_timer = self.reactor.register_timer(self._poll)
        self.printer.register_event_handler('klippy:ready', self._ready)
        self.printer.register_event_handler('klippy:disconnect', self._close)
        gcode = self.printer.lookup_object('gcode')
        for name, fn, desc in (
                ('VDS_DRY', self.cmd_dry,
                 'Dry filament: CHAMBER=A|B|AB MATERIAL=PLA [TEMP=] '
                 '[HOURS=|MINUTES=]'),
                ('VDS_STOP', self.cmd_stop, 'Stop drying: CHAMBER=A|B|AB'),
                ('VDS_PAUSE', self.cmd_pause, 'Pause drying: CHAMBER=A|B|AB'),
                ('VDS_RESUME', self.cmd_resume,
                 'Resume a paused dry: CHAMBER=A|B|AB'),
                ('VDS_KEEP_DRY', self.cmd_keep_dry,
                 'Keep dry (auto dehumidify): CHAMBER=A|B|AB ENABLE=0|1'),
                ('VDS_SOUND', self.cmd_sound,
                 'The tune the VDS plays when drying finishes: ENABLE=0|1'),
                ('VDS_STATUS', self.cmd_status, 'Show the VDS dryer status'),
                ('VDS_PRESETS', self.cmd_presets, 'List the drying presets'),
                ('VDS_FIRMWARE_UPDATE', self.cmd_update,
                 "Update the VDS with FlashForge's VDS firmware [FORCE=1]")):
            gcode.register_command(name, fn, desc=desc)

    # ---------------------------------------------------------- presets
    @staticmethod
    def _load_presets(config):
        presets = [list(p) for p in DEFAULT_PRESETS]
        index = dict((p[0].upper(), i) for i, p in enumerate(presets))
        for opt in config.get_prefix_options('preset_'):
            raw = opt[len('preset_'):].upper()
            name = presets[index[raw]][0] if raw in index else raw
            try:
                p = parse_preset(name, config.get(opt))
            except ValueError as e:
                raise config.error(str(e))
            if raw in index:
                presets[index[raw]] = list(p)
            else:
                index[raw] = len(presets)
                presets.append(list(p))
        return [tuple(p) for p in presets]

    def preset(self, name):
        for p in self.presets:
            if p[0].upper() == (name or '').upper():
                return p
        return None

    # ----------------------------------------------------------- serial
    def _ready(self):
        self.reactor.update_timer(self.poll_timer, self.reactor.NOW)

    def _open(self):
        if self.fd is not None or self.updating:
            return self.fd is not None
        try:
            fd = os.open(self.port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        except OSError as e:
            if self.last_error != 'open: %s' % e.strerror:
                logging.info("ff_vds: cannot open %s: %s", self.port, e)
            self.last_error = 'open: %s' % e.strerror
            return False
        if termios is not None:
            try:
                a = termios.tcgetattr(fd)
                a[0] = 0
                a[1] = 0
                a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
                a[3] = 0
                a[4] = a[5] = termios.B115200
                a[6][termios.VMIN] = 0
                a[6][termios.VTIME] = 0
                termios.tcsetattr(fd, termios.TCSANOW, a)
                termios.tcflush(fd, termios.TCIOFLUSH)
            except termios.error as e:
                logging.info("ff_vds: cannot set up %s: %s", self.port, e)
        self.fd = fd
        self.rx = b''
        self.fd_handle = self.reactor.register_fd(fd, self._readable)
        return True

    def _close(self):
        if self.fd_handle is not None:
            self.reactor.unregister_fd(self.fd_handle)
            self.fd_handle = None
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None
        self.rx = b''

    def _readable(self, eventtime):
        try:
            data = os.read(self.fd, 4096)
        except OSError as e:
            if e.errno in (errno.EAGAIN, errno.EINTR):
                return
            logging.info("ff_vds: read error: %s", e)
            self._close()
            return
        if not data:
            return
        self.rx += data
        while b'\n' in self.rx:
            line, self.rx = self.rx.split(b'\n', 1)
            self._line(line.decode('ascii', 'replace').strip(), eventtime)
        if len(self.rx) > 1024:
            self.rx = b''

    def _send_next(self, eventtime):
        if self.waiting is not None or not self.queue or self.updating:
            return
        if not self._open():
            for _, completion in self.queue:
                if completion is not None:
                    completion.complete(None)
            self.queue = []
            return
        cmd, completion = self.queue.pop(0)
        if termios is not None:
            try:
                termios.tcflush(self.fd, termios.TCIFLUSH)
            except termios.error:
                pass
        self.rx = b''
        try:
            os.write(self.fd, (cmd + '\r\n').encode('ascii'))
        except OSError as e:
            logging.info("ff_vds: write error: %s", e)
            self._close()
            if completion is not None:
                completion.complete(None)
            return
        self.waiting = (cmd, completion, eventtime + self.reply_timeout)
        # the poll timer also ends a wait that got no reply
        due = self.waiting[2] + .01
        if getattr(self.poll_timer, 'waketime', due) > due:
            self.reactor.update_timer(self.poll_timer, due)

    def _line(self, line, eventtime):
        if self.waiting is None or not line:
            return
        cmd, completion, _ = self.waiting
        word = cmd.split()[0]
        if not line.startswith(word) and 'Boot' not in line:
            return                         # not the reply to this command
        self.waiting = None
        self.quiet_until = eventtime + self.command_gap
        self._got(cmd, line, eventtime)
        if completion is not None:
            completion.complete(line)
        self.reactor.update_timer(self.poll_timer, self.quiet_until)

    def _got(self, cmd, line, eventtime):
        if 'Boot' in line:
            self.in_boot = True
            self.last_good = eventtime
            return
        self.in_boot = False
        word = cmd.split()[0]
        if word == 'M14':
            st = parse_status(line)
            if st is not None:
                was_connected = self.connected(eventtime)
                self.status = st
                self.last_good = eventtime
                if not was_connected:
                    logging.info("ff_vds: VDS found on %s", self.port)
                    self.request('M16')
                    self.request('M22')
        elif word == 'M16':
            v = parse_version(line)
            if v is not None:
                self.version = v
                self.version_full = line.split('ok.', 1)[-1].strip()
                self.last_good = eventtime
        elif word == 'M22':
            s = parse_settings(line)
            if s is not None:
                self.settings = s
        elif 'ok.' in line:
            self.last_good = eventtime

    def request(self, cmd, completion=None):
        self.queue.append((cmd, completion))
        now = self.reactor.monotonic()
        if self.waiting is None and now >= self.quiet_until:
            self._send_next(now)
        elif self.waiting is None:
            self.reactor.update_timer(self.poll_timer, self.quiet_until)

    def connected(self, eventtime):
        return (self.last_good is not None
                and eventtime - self.last_good <= self.lost_after)

    def _poll(self, eventtime):
        if self.updating:
            self._update_poll(eventtime)
            return eventtime + .25
        if self.waiting is not None and eventtime >= self.waiting[2]:
            cmd, completion, _ = self.waiting
            self.waiting = None
            self.quiet_until = eventtime + self.command_gap
            if completion is not None:
                completion.complete(None)
        if self.waiting is None and not self.queue \
                and eventtime >= self.next_poll:
            self.next_poll = eventtime + self.poll_interval
            if self.settings is None and self.connected(eventtime):
                self.queue.append(('M22', None))    # missed on connect
            self.queue.append(('M14', None))
        if self.waiting is None and self.queue \
                and eventtime >= self.quiet_until:
            self._send_next(eventtime)
        wake = max(self.next_poll, eventtime + .01)
        if self.waiting is not None:
            wake = min(wake, self.waiting[2] + .01)
        elif self.queue:
            wake = min(wake, max(self.quiet_until, eventtime + .01))
        return wake

    def transact(self, cmd):
        """Send one command from G-code and wait for its reply (or None)."""
        completion = self.reactor.completion()
        self.request(cmd, completion)
        return completion.wait(self.reactor.monotonic()
                               + self.reply_timeout * 2 + 1.)

    # ---------------------------------------------------------- G-code
    def _need(self, gcmd):
        if self.updating:
            raise gcmd.error("VDS: a firmware update is running")
        if not self.connected(self.reactor.monotonic()):
            raise gcmd.error("VDS: no dryer answering on %s" % (self.port,))
        if self.in_boot:
            raise gcmd.error("VDS: the dryer is in its bootloader; run "
                             "VDS_FIRMWARE_UPDATE to put its firmware back")

    @staticmethod
    def _chamber(gcmd):
        name = gcmd.get('CHAMBER', 'AB').upper()
        if name not in CHAMBERS:
            raise gcmd.error("CHAMBER must be A, B or AB")
        return name

    def _simple(self, gcmd, cmd, what):
        reply = self.transact(cmd)
        if not reply or 'ok.' not in reply:
            raise gcmd.error("VDS: no reply to %s (%s)" % (what, cmd))
        return reply

    def cmd_dry(self, gcmd):
        self._need(gcmd)
        name = self._chamber(gcmd)
        material = gcmd.get('MATERIAL', None)
        p = self.preset(material) if material else None
        if material and p is None:
            raise gcmd.error("VDS: no preset for %s (VDS_PRESETS lists them)"
                             % (material,))
        top = p[3] if p else MAX_TEMP
        temp = gcmd.get_int('TEMP', p[1] if p else None,
                            minval=MIN_TEMP, maxval=top)
        hours = gcmd.get_float('HOURS', None, above=0.)
        minutes = gcmd.get_int(
            'MINUTES', int(round(hours * 60)) if hours is not None
            else (p[2] if p else None),
            minval=MIN_MINUTES, maxval=MAX_MINUTES)
        if temp is None or minutes is None:
            raise gcmd.error("VDS: give MATERIAL=, or TEMP= and HOURS= or "
                             "MINUTES=")
        cmd = 'M10 C%d L%d S%d' % (CHAMBERS[name], temp, minutes)
        self._simple(gcmd, cmd, 'start')
        label = p[0] if p else 'custom'
        for c in (('A', 'B') if name == 'AB' else (name,)):
            self.started[c] = (label, temp, minutes)
        gcmd.respond_info("VDS: chamber %s drying %s at %d C for %dh %02dm"
                          % (name, label, temp, minutes // 60, minutes % 60))
        self._check_started(gcmd, name)

    def _check_started(self, gcmd, name):
        """The VDS says ok. even when a fault blocks the start."""
        self.reactor.pause(self.reactor.monotonic() + self.start_check)
        reply = self.transact('M14')
        st = parse_status(reply)
        if st is None:
            gcmd.respond_info("VDS: could not read the status back to check "
                              "the start")
            return
        bad = []
        for c in (('A', 'B') if name == 'AB' else (name,)):
            ch = st[c]
            if ch['state'] != 'drying':
                why = ', '.join(f.replace('_', ' ') for f in ch['faults'])
                bad.append("chamber %s did not start%s"
                           % (c, (' (fault: %s)' % why) if why else ''))
        if bad:
            self.last_error = '; '.join(bad)
            raise gcmd.error("VDS: " + self.last_error)
        self.last_error = ''

    def cmd_stop(self, gcmd):
        self._need(gcmd)
        name = self._chamber(gcmd)
        self._simple(gcmd, 'M11 C%d' % CHAMBERS[name], 'stop')
        for c in (('A', 'B') if name == 'AB' else (name,)):
            self.started[c] = None
        gcmd.respond_info("VDS: chamber %s stopped" % (name,))

    def cmd_pause(self, gcmd):
        self._need(gcmd)
        name = self._chamber(gcmd)
        self._simple(gcmd, 'M12 C%d' % CHAMBERS[name], 'pause')
        gcmd.respond_info("VDS: chamber %s paused" % (name,))

    def cmd_resume(self, gcmd):
        """The VDS has no resume: start it again for the minutes left (the
        VDS takes 60 at least), at the temperature it was started at."""
        self._need(gcmd)
        name = self._chamber(gcmd)
        st = parse_status(self.transact('M14'))
        if st is None:
            raise gcmd.error("VDS: could not read the status")
        for c in (('A', 'B') if name == 'AB' else (name,)):
            ch, run = st[c], self.started[c]
            if ch['state'] != 'paused':
                raise gcmd.error("VDS: chamber %s is not paused" % (c,))
            if run is None:
                raise gcmd.error("VDS: chamber %s was not started from "
                                 "Strata; start it again with VDS_DRY" % (c,))
            left = max(MIN_MINUTES, min(MAX_MINUTES, ch['remaining']))
            self._simple(gcmd, 'M10 C%d L%d S%d'
                         % (CHAMBERS[c], run[1], left), 'resume')
            self.started[c] = (run[0], run[1], left)
            gcmd.respond_info("VDS: chamber %s resumed, %dh %02dm"
                              % (c, left // 60, left % 60))
        self._check_started(gcmd, name)

    def cmd_keep_dry(self, gcmd):
        self._need(gcmd)
        name = self._chamber(gcmd)
        on = gcmd.get_int('ENABLE', 1, minval=0, maxval=1)
        self._simple(gcmd, 'M13 C%d L%d' % (CHAMBERS[name], on), 'keep dry')
        gcmd.respond_info("VDS: keep dry %s for chamber %s"
                          % ('on' if on else 'off', name))

    def cmd_sound(self, gcmd):
        self._need(gcmd)
        on = gcmd.get_int('ENABLE', 1, minval=0, maxval=1)
        # Read the settings fresh: M21 writes all ten, so a stale copy would
        # put back an old value of something else.
        settings = parse_settings(self.transact('M22'))
        if settings is None:
            raise gcmd.error("VDS: could not read its settings (M22)")
        settings[SOUND] = on
        self._simple(gcmd, settings_command(settings), 'sound')
        back = parse_settings(self.transact('M22'))
        if back is not None:
            self.settings = back
        if back is None or back[SOUND] != on:
            raise gcmd.error("VDS: the sound setting did not stick")
        gcmd.respond_info("VDS: sound %s (the tune when drying finishes)"
                          % ('on' if on else 'off'))

    def cmd_status(self, gcmd):
        now = self.reactor.monotonic()
        if self.updating:
            gcmd.respond_info("VDS: firmware update %d%% %s"
                              % (self.update_progress, self.update_message))
            return
        if not self.connected(now):
            gcmd.respond_info("VDS: no dryer answering on %s" % (self.port,))
            return
        if self.in_boot:
            gcmd.respond_info("VDS: in its bootloader (VDS_FIRMWARE_UPDATE "
                              "puts its firmware back)")
            return
        lines = ["VDS %s" % (self.version_full or version_text(self.version))]
        if self.update_available():
            lines.append("Firmware %s available (VDS_FIRMWARE_UPDATE)"
                         % version_text(self.fw_version))
        for c in ('A', 'B'):
            ch = (self.status or {}).get(c)
            if ch is None:
                continue
            s = "Chamber %s: %s, %d%% RH, %d C" % (
                c, ch['state'], ch['humidity'], ch['temperature'])
            if ch['state'] != 'idle':
                s += ", %dh %02dm left" % (ch['remaining'] // 60,
                                           ch['remaining'] % 60)
            if ch['keep_dry']:
                s += ", keep dry on"
            if ch['faults']:
                s += ", FAULT: " + ', '.join(f.replace('_', ' ')
                                            for f in ch['faults'])
            lines.append(s)
        if self.settings:
            lines.append("Sound when drying finishes: %s"
                         % ('on' if self.settings[SOUND] else 'off'))
        gcmd.respond_info("\n".join(lines))

    def cmd_presets(self, gcmd):
        gcmd.respond_info("\n".join("%s: %d C, %dh %02dm (up to %d C)"
                                    % (n, t, m // 60, m % 60, top)
                                    for n, t, m, top in self.presets))

    # -------------------------------------------------- firmware update
    def update_available(self):
        return (self.version is not None and self.fw_version is not None
                and self.fw_version > self.version)

    def _printing(self):
        ps = self.printer.lookup_object('print_stats', None)
        if ps is None:
            return False
        state = ps.get_status(self.reactor.monotonic()).get('state')
        return state in ('printing', 'paused')

    def cmd_update(self, gcmd):
        if self.updating:
            raise gcmd.error("VDS: a firmware update is already running")
        if self._printing():
            raise gcmd.error("VDS: not while a print is running")
        self.fw_path, self.fw_version = newest_firmware(self.firmware_dir)
        if self.fw_path is None:
            raise gcmd.error("VDS: no VDS firmware in %s" % self.firmware_dir)
        now = self.reactor.monotonic()
        if not self.connected(now):
            raise gcmd.error("VDS: no dryer answering on %s" % (self.port,))
        force = gcmd.get_int('FORCE', 0, minval=0, maxval=1)
        if not (force or self.in_boot or self.update_available()):
            raise gcmd.error("VDS: already on %s (FORCE=1 to flash %s anyway)"
                             % (version_text(self.version),
                                version_text(self.fw_version)))
        for c in ('A', 'B'):
            ch = (self.status or {}).get(c)
            if ch and ch['state'] != 'idle' and not force:
                raise gcmd.error("VDS: chamber %s is %s; stop it first"
                                 % (c, ch['state']))
        # let go of the port; the flasher has it from here
        self.queue = []
        self.waiting = None
        self._close()
        try:
            self.update_proc = subprocess.Popen(
                [self.flasher, 'flash', self.fw_path],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        except OSError as e:
            raise gcmd.error("VDS: cannot run %s: %s" % (self.flasher, e))
        os.set_blocking(self.update_proc.stdout.fileno(), False)
        self.update_out = b''
        self.updating = True
        self.update_progress = 0
        self.update_message = 'starting'
        gcmd.respond_info("VDS: updating to %s, about 30 s"
                          % version_text(self.fw_version))
        self.reactor.update_timer(self.poll_timer, self.reactor.NOW)

    def _update_poll(self, eventtime):
        proc = self.update_proc
        try:
            chunk = proc.stdout.read()
        except (OSError, ValueError):
            chunk = None
        if chunk:
            self.update_out += chunk
            while b'\n' in self.update_out:
                line, self.update_out = self.update_out.split(b'\n', 1)
                self._update_line(line.decode('ascii', 'replace').strip())
        if proc.poll() is None:
            return
        rc = proc.returncode
        self.update_proc = None
        self.updating = False
        self.version = None
        self.last_good = None
        if rc == 0:
            self.update_progress = 100
            self.update_message = 'done'
            self.last_error = ''
        else:
            self.last_error = 'firmware update failed: %s' % (
                self.update_message or 'exit %d' % rc)
        logging.info("ff_vds: update finished rc=%d %s", rc,
                     self.update_message)
        self.request('M16')

    def _update_line(self, line):
        m = PROGRESS_RE.match(line)
        if m:
            done, total = int(m.group(1)), int(m.group(2))
            self.update_progress = int(done * 100 / max(1, total))
            self.update_message = 'writing %d of %d' % (done, total)
        elif line.startswith(('OK', 'FAIL')):
            self.update_message = line
        if line:
            logging.info("ff_vds: flasher: %s", line)

    # ---------------------------------------------------------- status
    def get_status(self, eventtime):
        connected = self.connected(eventtime) and not self.updating
        chambers = {}
        for c in ('A', 'B'):
            ch = dict((self.status or {}).get(c) or {})
            run = self.started[c]
            ch['material'] = run[0] if run else ''
            ch['target'] = run[1] if run else 0
            chambers[c.lower()] = ch
        return {
            'connected': connected,
            'in_bootloader': self.in_boot,
            'version': version_text(self.version),
            'version_full': self.version_full,
            'firmware_version': version_text(self.fw_version),
            'update_available': self.update_available(),
            'updating': self.updating,
            'update_progress': self.update_progress,
            'update_message': self.update_message,
            'screen_fault': bool((self.status or {}).get('screen_fault')),
            'chamber_a': chambers['a'],
            'chamber_b': chambers['b'],
            'settings': list(self.settings or []),
            'sound': (bool(self.settings[SOUND]) if self.settings else None),
            'presets': [{'name': n, 'temp': t, 'minutes': m, 'max': top}
                        for n, t, m, top in self.presets],
            'last_error': self.last_error,
        }


def load_config(config):
    return FFVds(config)
