#!/usr/bin/env python3
# The first-start wizard: the three "start here" steps on the touchscreen,
# at the first power-ons after a USB install (Jason, 19/12/2026).
#
#   STEP 1  quiet motor firmware: RUN or SKIP, with what it does and the risks.
#           RUN queues it (strata-board-fw install) and asks for a power cycle;
#           the boards are flashed while the printer starts.
#   STEP 2  only after RUN: the power-on after the flash, "bed clear?" CONFIRM
#           or CANCEL, then the motion checks (strata-board-fw verify --motion).
#           SKIP at step 1 skips this too.
#   STEP 3  calibrate all: a description and CONTINUE; "take the build plate
#           off" CONFIRM or CANCEL; every plate-off calibration with its own
#           title and bar; "put the build plate on" CONFIRM or CANCEL; the rest;
#           then old against new with SAVE ALL or DISCARD.
#
# CANCEL anywhere: nothing is saved and the wizard comes back at the next
# power-on, for the first 3 power-ons after the install. The power-on that only
# flashes the boards after RUN carries on where it was and does not count.
#
# WHERE IT RUNS: from the screen service (etc/s6-rc/source/ui/run), before
# HelixScreen starts, so this program owns the panel. Klipper and Moonraker are
# already up (the screen service waits on ff-startup), so the calibrations run
# and save exactly as from Mainsail. It draws with ffscreen.py, the same code
# as the boot screen, and reads taps straight from the touch panel.
#
# WHAT IT DRIVES: the same commands as AC_CALIBRATE_ALL (ff-calibrate.cfg),
# sent one calibration at a time so each gets its own title and bar.
# qa/static/test_first_start.py holds the two lists against the macros, so
# they cannot drift apart.
#
# STATE: /usr/data/strata-data/first-start.json, written by the USB installer
# ({"boots": 0, "stage": "motor"}) and removed when the wizard is finished or
# has been shown 3 times. No file, no wizard: that is every normal boot, and
# the check costs one stat.
#
# IT NEVER STOPS THE SCREEN FROM STARTING on an error of its own: anything
# unexpected is logged and HelixScreen starts. The one deliberate wait is the
# "switch the printer off and on" screen after RUN.
import json
import os
import select
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

MODDIR = os.environ.get('MODDIR', '/usr/data/strata')
STATE = '/usr/data/strata-data/first-start.json'
BOARD_MARKER = '/usr/data/strata-data/board-firmware/marker.json'
BOARD_FW = os.path.join(MODDIR, 'bin', 'strata-board-fw')
MOONRAKER = 'http://127.0.0.1:7125'
MAX_BOOTS = 3
BED = 60.0
NOZZLE = 230.0
HEATERS = ('extruder', 'extruder1', 'extruder2', 'extruder3')
CHECKS_AUTO = ('versions', 'klipper_ready')   # strata-board-fw's own names
LOGO = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir,
                    'etc', 'branding', 'boot-logo.bin')
KEEP_POWER = 'DO NOT TURN THE PRINTER OFF'


def log(msg):
    sys.stdout.write('first-start: %s\n' % msg)
    sys.stdout.flush()


# --------------------------------------------------------------------------
# What runs: the same commands as AC_CALIBRATE_ALL, one calibration a step.
# Each step is (title, G-code, expected minutes). The minutes only move the
# bar while a step runs (measured on Jason's printer, 18/12/2026); the bar
# stops short of full until the step has really finished.

def setup_commands(bed, nozzle):
    """AC_CALIBRATE_ALL's own set-up lines (the chain's state)."""
    lines = ['SET_GCODE_VARIABLE MACRO=_CAL_STATE VARIABLE=bed VALUE=%s' % bed,
             'SET_GCODE_VARIABLE MACRO=_CAL_STATE VARIABLE=nozzle VALUE=%s'
             % nozzle]
    lines += ['SET_GCODE_VARIABLE MACRO=_CAL_STATE VARIABLE=pa_t%d VALUE=None'
              % t for t in range(4)]
    lines.append('SET_GCODE_VARIABLE MACRO=_CAL_STATE VARIABLE=pa_skipped '
                 'VALUE="\'\'"')
    return lines


def plate_off_steps():
    """_CAL_PART1, one step per calibration."""
    return [
        ('BELT CHECK, FIRST DIAGONAL', 'TEST_RESONANCES AXIS=1,1', 2.5),
        ('BELT CHECK, SECOND DIAGONAL', 'TEST_RESONANCES AXIS=1,-1', 2.5),
        ('MOTOR TABLES', 'STEPPER_RESONANCE_FACTORY_CALIBRATE', 16.0),
        ('MOTOR TABLES, FINE PASS X',
         'STEPPER_RESONANCE_REFINE_CALIBRATE STEPPER=stepper_x', 8.0),
        ('MOTOR TABLES, FINE PASS Y',
         'STEPPER_RESONANCE_REFINE_CALIBRATE STEPPER=stepper_y', 8.0),
        ('INPUT SHAPER', 'SHAPER_CALIBRATE', 4.0),
        ('NOZZLE OFFSETS', 'CALIBRATE_TOOL_OFFSETS', 10.0),
    ]


def plate_on_steps(printer, bed, nozzle):
    """_CAL_PART2, one step per calibration, for the heaters, heads and
    filament this printer has (`printer` shaped like Klipper's status)."""
    heaters = [h for h in HEATERS if h in printer]
    steps = [('HEATER PID, BED', 'PID_CALIBRATE HEATER=heater_bed TARGET=%s'
              % bed, 19.0)]
    for h in heaters:
        steps.append(('HEATER PID, T%d' % HEATERS.index(h),
                      'PID_CALIBRATE HEATER=%s TARGET=%s' % (h, nozzle), 3.0))
    steps.append(('BED MESH, HOT',
                  'M190 S%s\nG28\nBED_MESH_CALIBRATE\n'
                  'BED_MESH_PROFILE SAVE=MESH_DATA' % bed, 12.0))
    tools = (printer.get('toolchanger') or {}).get('tool_numbers') or []
    for t in tools:
        sensor = printer.get('filament_switch_sensor fd_ex%d' % t)
        if sensor and not sensor.get('filament_detected'):
            steps.append(('PRESSURE ADVANCE, T%d: NO FILAMENT, SKIPPED' % t,
                          '_CAL_PA_SKIP TOOL=%d' % t, 0.1))
        else:
            steps.append(('PRESSURE ADVANCE, T%d' % t,
                          'FF_PA_CALIBRATE TOOL=%d TEMP=%s\n_CAL_PA_KEEP TOOL=%d'
                          % (t, nozzle, t), 4.0))
    off = ['SET_HEATER_TEMPERATURE HEATER=%s TARGET=0' % h for h in heaters]
    off.append('SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=0')
    steps.append(('HEATERS OFF', '\n'.join(off), 0.1))
    return steps


def table_from_store(store):
    """The old -> new lines _CAL_REPORT QUIET=1 wrote to the console, from
    Moonraker's G-code store (one entry for the whole message, or one per
    line: both are handled)."""
    head = 'AC_CALIBRATE_ALL: old -> new'

    def clean(text):
        return text[3:] if text.startswith('// ') else text.lstrip('/ ')
    start = None
    for index, entry in enumerate(store):
        if head in (entry.get('message') or ''):
            start = index
    if start is None:
        return []
    lines = [clean(ln) for ln in store[start]['message'].splitlines()]
    lines = [ln for ln in lines if ln and head not in ln]
    if not lines:
        for entry in store[start + 1:]:
            text = clean(entry.get('message') or '')
            if not (text.startswith('[') or text.startswith('Pressure')
                    or text.startswith('Belt')):
                break
            lines.append(text)
    return lines


# --------------------------------------------------------------------------
# Words on the screens (written for a printer owner, not a Klipper user)

STEP1 = 'STEP 1 OF 3: QUIET MOTOR FIRMWARE'
STEP1_TEXT = [
    "INSTALLS STRATA'S MOTOR FIRMWARE: FLASHFORGE'S LATEST STOCK BOARD "
    "FIRMWARE WITH OUR FIX FOR THE 198 HZ MOTOR WHINE.",
    '',
    'RISKS:',
    '- YOU SWITCH THE PRINTER OFF AND ON ONCE. ALL FOUR BOARDS ARE FLASHED '
    'WHILE IT STARTS: DO NOT SWITCH IT OFF DURING THAT.',
    "- IF A BOARD WILL NOT TAKE IT, OR A CHECK FAILS, FLASHFORGE'S STOCK BOARD "
    'FIRMWARE GOES BACK ON BY ITSELF. AFTER 3 FAILED TRIES IT STOPS AND SAYS '
    'WHY.',
    '- NEW MOTOR FIRMWARE MEANS CALIBRATING AGAIN (STEP 3).',
    '',
    'SKIP KEEPS THE BOARD FIRMWARE YOU HAVE AND SKIPS STEP 2.',
]
STEP2 = 'STEP 2 OF 3: CHECK THE MOTOR FIRMWARE'
STEP2_TEXT = [
    'THE NEW MOTOR FIRMWARE IS ON. THIS CHECK HOMES THE PRINTER, MOVES X AND '
    'Y AND RUNS A SHORT MOTOR TEST.',
    '',
    'MAKE SURE THE BED IS CLEAR, THEN PRESS CONFIRM.',
    'CANCEL: NOTHING MOVES. THIS COMES BACK AT THE NEXT POWER-ON.',
]
STEP3 = 'STEP 3 OF 3: CALIBRATE ALL'
STEP3_TEXT = [
    'RUNS EVERY CALIBRATION THE PRINTER HAS, ONE AFTER THE OTHER: ABOUT '
    '1 HOUR 35 MINUTES.',
    'THE BUILD PLATE COMES OFF FIRST: BELT CHECK, MOTOR TABLES, INPUT SHAPER, '
    'NOZZLE OFFSETS.',
    'THEN IT GOES BACK ON: HEATER PID, THE HOT BED MESH, PRESSURE ADVANCE FOR '
    'EACH HEAD.',
    'NOTHING IS SAVED UNTIL THE END: YOU SEE OLD AGAINST NEW AND CHOOSE SAVE '
    'ALL OR DISCARD.',
    'LOAD FILAMENT IN EVERY HEAD FIRST. A HEAD WITH NO FILAMENT IS SKIPPED '
    'FOR PRESSURE ADVANCE.',
]
PLATE_OFF = 'TAKE THE BUILD PLATE OFF'
PLATE_OFF_TEXT = [
    'TAKE THE BUILD PLATE OFF THE BED, THEN PRESS CONFIRM. NOTHING MOVES '
    'UNTIL YOU DO.',
    '',
    'CANCEL: NOTHING RUNS. THIS COMES BACK AT THE NEXT POWER-ON.',
]
PLATE_ON = 'PUT THE BUILD PLATE ON'
PLATE_ON_TEXT = [
    'THE PLATE-OFF CALIBRATIONS ARE DONE. PUT THE BUILD PLATE BACK ON, THEN '
    'PRESS CONFIRM.',
    '',
    'CANCEL: NOTHING IS SAVED. CALIBRATION RUNS AGAIN AT THE NEXT POWER-ON.',
]
POWER_CYCLE = 'SWITCH THE PRINTER OFF AND ON'


# --------------------------------------------------------------------------
# Moonraker

class Moonraker:
    def __init__(self, base=MOONRAKER):
        self.base = base.rstrip('/')

    def get(self, path, timeout=10.0):
        try:
            with urllib.request.urlopen(self.base + path, timeout=timeout) as fh:
                return json.loads(fh.read().decode('utf-8', 'replace')).get(
                    'result')
        except Exception:
            return None

    def gcode(self, script, timeout=None):
        """Run a script and wait for it, however long (a calibration can take
        twenty minutes). (ok, detail): detail is Klipper's error message."""
        payload = json.dumps({'script': script}).encode('utf-8')
        request = urllib.request.Request(
            self.base + '/printer/gcode/script', data=payload,
            headers={'Content-Type': 'application/json'}, method='POST')
        try:
            with urllib.request.urlopen(request, timeout=timeout) as fh:
                fh.read()
            return True, 'ok'
        except urllib.error.HTTPError as exc:
            try:
                body = json.loads(exc.read().decode('utf-8', 'replace'))
                return False, body.get('error', {}).get('message') or str(exc)
            except Exception:
                return False, str(exc)
        except Exception as exc:
            return False, '%s: %s' % (type(exc).__name__, exc)

    def state(self):
        info = self.get('/printer/info', timeout=5.0)
        return info.get('state') if info else None

    def wait_ready(self, timeout):
        end = time.time() + timeout
        while time.time() < end:
            if self.state() == 'ready':
                return True
            time.sleep(2.0)
        return False

    def query(self, objects):
        result = self.get('/printer/objects/query?' + '&'.join(objects))
        return (result or {}).get('status') or {}

    def print_state(self):
        return (self.query(['print_stats=state']).get('print_stats') or {}).get(
            'state')

    def printer_status(self):
        """What plate_on_steps needs, shaped like Klipper's printer object."""
        names = (self.get('/printer/objects/list') or {}).get('objects') or []
        wanted = ['toolchanger=tool_numbers']
        sensors = [n for n in names
                   if n.startswith('filament_switch_sensor fd_ex')]
        wanted += [n.replace(' ', '%20') + '=filament_detected'
                   for n in sensors]
        status = self.query(wanted)
        printer = {'toolchanger': status.get('toolchanger') or {}}
        for name in sensors:
            printer[name] = status.get(name) or {}
        for h in HEATERS:
            if h in names:
                printer[h] = {}
        return printer

    def save_pending(self):
        cfg = self.query(['configfile=save_config_pending']).get('configfile')
        return bool((cfg or {}).get('save_config_pending'))

    def pa_measured(self):
        st = self.query(['gcode_macro%20_CAL_STATE']).get(
            'gcode_macro _CAL_STATE') or {}
        return any(st.get('pa_t%d' % t) is not None for t in range(4))

    def gcode_store(self, count=200):
        result = self.get('/server/gcode_store?count=%d' % count)
        return (result or {}).get('gcode_store') or []


# --------------------------------------------------------------------------
# Touch

EV_SYN, EV_KEY, EV_ABS = 0, 1, 3
BTN_TOUCH = 330
ABS_X, ABS_Y = 0x00, 0x01
ABS_MT_POSITION_X, ABS_MT_POSITION_Y, ABS_MT_TRACKING_ID = 0x35, 0x36, 0x39
EVENT = struct.Struct('llHHi')        # struct input_event, this machine's size


def hit(rects, point):
    x, y = point
    for index, (rx, ry, rw, rh) in enumerate(rects):
        if rx <= x < rx + rw and ry <= y < ry + rh:
            return index
    return None


def make_touch(screen, device, flip=''):
    """The touch reader for this screen: same size, same turn."""
    return Touch(device, size=(screen.width, screen.height),
                 flip_x='x' in flip, flip_y='y' in flip,
                 rotate=getattr(screen, 'rotate', 0),
                 buffer=(getattr(screen, 'buf_w', 0), getattr(screen, 'buf_h', 0)))


def find_touch_device():
    """The goodix panel's /dev/input/eventN, by name (event2 on the C5 Pro)."""
    try:
        with open('/proc/bus/input/devices') as fh:
            blocks = fh.read().split('\n\n')
    except OSError:
        return None
    for block in blocks:
        if 'goodix' in block.lower() or '-ts"' in block.lower():
            for word in block.split():
                if word.startswith('event'):
                    return '/dev/input/' + word
    return None


def abs_max(fd, code, default):
    """EVIOCGABS: the axis maximum the panel reports (800 x 480 measured)."""
    try:
        import array
        import fcntl
        # _IOR('E', 0x40 + code, struct input_absinfo): MIPS keeps the read
        # direction (2) at bit 29, the rest of Linux at bit 30. Measured on
        # the printer: 0x40184540 + code answers, 0x80184540 + code is EINVAL.
        shift = 29 if os.uname().machine.startswith('mips') else 30
        request = (2 << shift) | (24 << 16) | (ord('E') << 8) | (0x40 + code)
        buf = array.array('i', [0] * 6)
        fcntl.ioctl(fd, request, buf)
        return buf[2] or default
    except Exception:
        return default


class Touch:
    """Taps from the touch panel, in screen (landscape) coordinates.

    ON A ROTATED PANEL (rotate 90/270, the Creator 5) the panel reports in the
    portrait framebuffer's own pixels, x 0-480 and y 0-800, even though its
    reported limits say 800 x 480 (measured on the printer 19/12: CONFIRM
    tapped at raw ~(414, 520), the top-left corner at raw (36, 762)). So the
    point is turned back with the same right angle ffscreen draws with, and
    the reported limits are not used. Unrotated, the reported limits scale
    the point. The flips are there in case a printer's panel is mounted the
    other way round (STRATA_TOUCH_FLIP=x,y)."""

    def __init__(self, device, size=(800, 480), raw_max=None, flip_x=False,
                 flip_y=False, rotate=0, buffer=None):
        self.size = size
        self.rotate = rotate
        self.buffer = buffer             # (buf_w, buf_h), portrait
        self.flip_x, self.flip_y = flip_x, flip_y
        self.fd = None
        self.pending = b''
        self.x = self.y = None
        self.down = False
        if device:
            try:
                self.fd = os.open(device, os.O_RDONLY | os.O_NONBLOCK)
            except OSError as exc:
                log('touch panel %s: %s' % (device, exc))
        if raw_max is None:
            raw_max = (abs_max(self.fd, ABS_MT_POSITION_X, size[0]),
                       abs_max(self.fd, ABS_MT_POSITION_Y, size[1]))
        self.raw_max = raw_max

    def _point(self):
        if self.rotate == 90 and self.buffer:
            # ffscreen: display(x, y) lives at buffer(y, buf_h - 1 - x)
            x, y = self.buffer[1] - 1 - self.y, self.x
        elif self.rotate == 270 and self.buffer:
            # ffscreen: display(x, y) lives at buffer(buf_w - 1 - y, x)
            x, y = self.y, self.buffer[0] - 1 - self.x
        else:
            x = self.x * self.size[0] // max(1, self.raw_max[0])
            y = self.y * self.size[1] // max(1, self.raw_max[1])
        if self.flip_x:
            x = self.size[0] - x
        if self.flip_y:
            y = self.size[1] - y
        return (max(0, min(self.size[0] - 1, x)),
                max(0, min(self.size[1] - 1, y)))

    def feed(self, data):
        """Raw event bytes -> the taps (finger lifted) they contain."""
        taps = []
        data = self.pending + data
        whole = len(data) - len(data) % EVENT.size
        self.pending = data[whole:]
        for offset in range(0, whole, EVENT.size):
            _, _, etype, code, value = EVENT.unpack_from(data, offset)
            if etype == EV_ABS:
                if code in (ABS_MT_POSITION_X, ABS_X):
                    self.x = value
                elif code in (ABS_MT_POSITION_Y, ABS_Y):
                    self.y = value
                elif code == ABS_MT_TRACKING_ID:
                    if value < 0:
                        taps += self._release()
                    else:
                        self.down = True
            elif etype == EV_KEY and code == BTN_TOUCH:
                if value:
                    self.down = True
                else:
                    taps += self._release()
        return taps

    def _release(self):
        if not self.down or self.x is None or self.y is None:
            self.down = False
            return []
        self.down = False
        return [self._point()]

    def drain(self):
        """Forget taps made before the screen they would answer was shown."""
        if self.fd is None:
            return
        try:
            while os.read(self.fd, 4096):
                pass
        except OSError:
            pass
        self.pending, self.down = b'', False

    def wait_tap(self, rects, timeout=None):
        """The index of the button tapped, or None after `timeout` seconds."""
        if self.fd is None:
            if timeout is None:
                while True:              # no panel: nobody can answer
                    time.sleep(3600)
            time.sleep(timeout)
            return None
        end = None if timeout is None else time.time() + timeout
        while True:
            left = None if end is None else max(0.0, end - time.time())
            ready, _, _ = select.select([self.fd], [], [], left)
            if not ready:
                return None
            try:
                data = os.read(self.fd, 4096)
            except OSError:
                data = b''
            for point in self.feed(data):
                index = hit(rects, point)
                if index is not None:
                    return index


# --------------------------------------------------------------------------
# The screens

class Ui:
    def __init__(self, screen, touch):
        self.screen = screen
        self.touch = touch

    def ask(self, title, lines, buttons, status=''):
        """Show a dialog and wait for one of its buttons; returns its label.
        A text longer than the screen gets a MORE button that pages it."""
        wrapped = self.screen.wrap_body(lines)
        room = self.screen.body_room(progress=False, buttons=True)
        pages = [wrapped[i:i + room] for i in range(0, max(1, len(wrapped)),
                                                     room)] or [[]]
        page = 0
        while True:
            shown = list(buttons)
            if len(pages) > 1:
                shown = [('MORE %d/%d' % (page + 1, len(pages)), 'secondary')] \
                    + shown
            rects = self.screen.dialog(title, status, pages[page], shown)
            self.touch.drain()
            index = self.touch.wait_tap(rects)
            label = shown[index][0]
            if label.startswith('MORE '):
                page = (page + 1) % len(pages)
                continue
            return label

    def show_progress(self, title, status, fraction, lines=(), note=KEEP_POWER):
        self.screen.dialog(title, status, self.screen.wrap_body(lines), (),
                           progress=fraction, note=note)

    def message(self, title, lines, status=''):
        self.screen.dialog(title, status, self.screen.wrap_body(lines), ())

    def clear(self):
        self.screen.clear()


# --------------------------------------------------------------------------
# The wizard

def sync_dir(path):
    """fsync the folder holding `path`, so a rename or removal in it is on
    the disk too."""
    try:
        fd = os.open(os.path.dirname(path) or '.', os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


class Wizard:
    def __init__(self, ui, moonraker, state_path=STATE,
                 marker_path=BOARD_MARKER, board_fw=None,
                 wait_power_off=None, sleep=time.sleep, clock=time.time):
        self.ui = ui
        self.mr = moonraker
        self.state_path = state_path
        self.marker_path = marker_path
        self.board_fw = board_fw or run_board_fw
        self.wait_power_off = wait_power_off or wait_forever
        self.sleep = sleep
        self.clock = clock
        self.state = None

    # state ------------------------------------------------------------------
    def load(self):
        try:
            with open(self.state_path) as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return None

    def save(self):
        # On the disk before anything else happens: the owner switches the
        # printer off seconds after RUN, and the kernel holds unwritten data
        # for up to 30 s (vm.dirty_expire_centisecs), so a plain write was
        # lost and the next power-on showed step 1 again (real K3M, 25/12).
        tmp = self.state_path + '.tmp'
        with open(tmp, 'w') as fh:
            json.dump(self.state, fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.state_path)
        sync_dir(self.state_path)

    def finish(self, why):
        log('finished: %s' % why)
        try:
            os.remove(self.state_path)
        except OSError:
            pass
        sync_dir(self.state_path)

    def marker(self):
        try:
            with open(self.marker_path) as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return None

    def status_line(self):
        return 'FIRST START: POWER-ON %d OF %d' % (
            min(self.state.get('boots', 1), MAX_BOOTS), MAX_BOOTS)

    # the run ----------------------------------------------------------------
    def run(self):
        self.state = self.load()
        if self.state is None:
            return 0
        if not self.mr.wait_ready(300):
            log('Klipper is not ready -- the wizard waits for the next power-on')
            return 0
        if self.mr.print_state() in ('printing', 'paused'):
            log('a print is running -- not now')
            return 0
        self.state.setdefault('boots', 0)
        stage = self.state.setdefault('stage', 'motor')
        if self.state.pop('continue', False):
            log('carrying on after the motor firmware power cycle')
        else:
            self.state['boots'] += 1
            if self.state['boots'] > MAX_BOOTS:
                self.finish('shown on %d power-ons' % MAX_BOOTS)
                return 0
        self.save()
        log('power-on %d of %d, stage %s'
            % (self.state['boots'], MAX_BOOTS, stage))
        try:
            if stage == 'motor':
                stage = self.step_motor()
            if stage == 'check':
                stage = self.step_check()
            if stage == 'calibrate':
                self.step_calibrate()
        finally:
            self.ui.clear()
        return 0

    def power_cycle(self, lines):
        os.sync()       # the state and the log on the disk before "switch off"
        self.ui.message(POWER_CYCLE, lines, self.status_line())
        self.wait_power_off()

    # step 1 -------------------------------------------------------------------
    def step_motor(self):
        answer = self.ui.ask(STEP1, STEP1_TEXT,
                             [('RUN', 'primary'), ('SKIP', 'secondary')],
                             self.status_line())
        if answer == 'SKIP':
            log('motor firmware skipped (step 2 skipped too)')
            self.state['stage'] = 'calibrate'
            self.save()
            return 'calibrate'
        self.ui.message(STEP1, ['QUEUING THE MOTOR FIRMWARE...'],
                        self.status_line())
        rc, out = self.board_fw(['install'], timeout=120)
        m = self.marker()
        if not m or m.get('phase') != 'flash':
            detail = (out or '').strip().splitlines()
            detail = detail[-1] if detail else 'no reason given'
            log('install did not queue: %s' % detail)
            self.ui.ask(STEP1, ['THE MOTOR FIRMWARE COULD NOT BE QUEUED:',
                                detail, '',
                                'YOUR BOARD FIRMWARE IS UNCHANGED. ON TO '
                                'STEP 3.'], [('OK', 'primary')],
                        self.status_line())
            self.state['stage'] = 'calibrate'
            self.save()
            return 'calibrate'
        self.state['stage'] = 'check'
        self.state['continue'] = True
        self.save()
        self.power_cycle([
            'THE MOTOR FIRMWARE IS QUEUED. SWITCH THE PRINTER OFF AND ON '
            'AGAIN, WITH A FEW SECONDS BETWEEN.',
            'ALL FOUR BOARDS ARE FLASHED WHILE IT STARTS. DO NOT SWITCH IT OFF '
            'DURING THAT. STEP 2 COMES UP WHEN IT IS DONE.'])
        return 'off'

    # step 2 -------------------------------------------------------------------
    def wait_auto_checks(self, timeout=240.0):
        """The power-on checks strata-board-fw runs by itself after a flash
        (the boards report the new version, Klipper ready): wait for them."""
        end = self.clock() + timeout
        start = self.clock()
        while True:
            m = self.marker() or {}
            phase = m.get('phase')
            passed = m.get('passed') or []
            if phase == 'verify' and all(c in passed for c in CHECKS_AUTO):
                return 'ready', m
            if phase in ('done', 'rollback', 'stuck', 'flash'):
                return phase, m
            if self.clock() >= end:
                return 'timeout', m
            self.ui.show_progress(STEP2, self.status_line(),
                                  min(0.95, (self.clock() - start) / 90.0),
                                  ['CHECKING THE BOARDS AFTER THE FLASH...'])
            self.sleep(2.0)

    def step_check(self):
        result, m = self.wait_auto_checks()
        if result == 'done':
            if m.get('result') == 'strata':
                return self.to_calibrate()
            self.ui.ask(STEP2, ["THE MOTOR FIRMWARE DID NOT GO ON. FLASHFORGE'S "
                                'STOCK BOARD FIRMWARE IS BACK ON.',
                                'ON TO STEP 3.'], [('OK', 'primary')],
                        self.status_line())
            return self.to_calibrate()
        if result == 'stuck':
            self.ui.ask(STEP2, [m.get('advice') or 'BOARD FIRMWARE STUCK.'],
                        [('OK', 'primary')], self.status_line())
            self.finish('board firmware stuck')
            return 'end'
        if result == 'flash':
            why = (m.get('why') or {}).get('detail') or 'no reason given'
            self.state['continue'] = True
            self.save()
            self.power_cycle(['A BOARD DID NOT TAKE THE MOTOR FIRMWARE: %s' % why,
                              'SWITCH THE PRINTER OFF AND ON TO TRY AGAIN. AFTER '
                              '3 TRIES THE STOCK BOARD FIRMWARE GOES BACK ON BY '
                              'ITSELF.'])
            return 'off'
        if result == 'rollback':
            return self.rolled_back(m)
        if result == 'timeout':
            self.ui.ask(STEP2, ['THE BOARD CHECKS AFTER THE FLASH DID NOT FINISH.',
                                'THIS COMES BACK AT THE NEXT POWER-ON.'],
                        [('OK', 'primary')], self.status_line())
            return 'cancel'
        answer = self.ui.ask(STEP2, STEP2_TEXT,
                             [('CONFIRM', 'primary'), ('CANCEL', 'secondary')],
                             self.status_line())
        if answer == 'CANCEL':
            log('step 2 cancelled')
            return 'cancel'
        done = self.run_with_bar(
            STEP2, 'HOME, X AND Y MOVES, MOTOR TEST', 2.0,
            lambda: self.board_fw(['verify', '--motion'], timeout=900),
            ['THE PRINTER MOVES. KEEP CLEAR.'])
        m = self.marker() or {}
        if m.get('phase') == 'done' and m.get('result') == 'strata':
            log('motor firmware checked: %r' % (done,))
            return self.to_calibrate()
        return self.rolled_back(m)

    def rolled_back(self, m):
        why = (m.get('why') or {}).get('detail') or 'no reason given'
        self.state['stage'] = 'calibrate'
        self.save()
        self.power_cycle(['THE MOTOR FIRMWARE CHECK FAILED: %s' % why,
                          "FLASHFORGE'S STOCK BOARD FIRMWARE IS QUEUED. SWITCH "
                          'THE PRINTER OFF AND ON TO PUT IT BACK. STEP 3 COMES '
                          'UP AFTER THAT.'])
        return 'off'

    def to_calibrate(self):
        self.state['stage'] = 'calibrate'
        self.save()
        return 'calibrate'

    # step 3 -------------------------------------------------------------------
    def run_with_bar(self, title, status, minutes, work, lines=(),
                     note=KEEP_POWER):
        """Run `work` (blocking) while the bar creeps with the time it is
        expected to take; full only once it has finished."""
        result = []
        thread = threading.Thread(target=lambda: result.append(work()))
        thread.daemon = True
        start = self.clock()
        thread.start()
        while thread.is_alive():
            elapsed = self.clock() - start
            self.ui.show_progress(title, status,
                                  min(0.95, elapsed / max(1.0, minutes * 60.0)),
                                  lines, note)
            thread.join(1.0)
        self.ui.show_progress(title, status, 1.0, lines, note)
        return result[0] if result else (False, 'no result')

    def discard(self):
        """Throw away whatever this run measured: heaters off, and the staged
        values dropped by a firmware restart (as _CAL_DISCARD)."""
        self.mr.gcode('TURN_OFF_HEATERS', timeout=30)
        if self.mr.save_pending():
            self.mr.gcode('FIRMWARE_RESTART', timeout=30)
            self.mr.wait_ready(180)

    def steps(self, steps, offset, total, note):
        for index, (title, command, minutes) in enumerate(steps):
            status = 'CALIBRATION %d OF %d' % (offset + index + 1, total)
            ok, detail = self.run_with_bar(
                title, status, minutes,
                lambda command=command: self.mr.gcode(command), (), note)
            if not ok:
                log('%s failed: %s' % (title, detail))
                self.ui.ask('CALIBRATION STOPPED', [
                    '%s DID NOT FINISH:' % title, detail, '',
                    'NOTHING WAS SAVED. CALIBRATION RUNS AGAIN AT THE NEXT '
                    'POWER-ON.'], [('OK', 'primary')], self.status_line())
                self.discard()
                return False
        return True

    def step_calibrate(self):
        self.ui.ask(STEP3, STEP3_TEXT, [('CONTINUE', 'primary')],
                    self.status_line())
        answer = self.ui.ask(PLATE_OFF, PLATE_OFF_TEXT,
                             [('CONFIRM', 'primary'), ('CANCEL', 'secondary')],
                             self.status_line())
        if answer == 'CANCEL':
            log('plate off cancelled -- nothing ran')
            return 'cancel'
        for line in setup_commands(BED, NOZZLE):
            self.mr.gcode(line, timeout=30)
        off = plate_off_steps()
        # The plate-on list depends on the heads; read it now for the count.
        on = plate_on_steps(self.mr.printer_status(), BED, NOZZLE)
        total = len(off) + len(on)
        if not self.steps(off, 0, total, 'PLATE OFF. ' + KEEP_POWER):
            return 'cancel'
        answer = self.ui.ask(PLATE_ON, PLATE_ON_TEXT,
                             [('CONFIRM', 'primary'), ('CANCEL', 'secondary')],
                             self.status_line())
        if answer == 'CANCEL':
            log('plate on cancelled -- throwing the results away')
            self.discard()
            return 'cancel'
        if not self.steps(on, len(off), total, 'PLATE ON. ' + KEEP_POWER):
            return 'cancel'
        self.mr.gcode('_CAL_REPORT QUIET=1', timeout=60)
        table = table_from_store(self.mr.gcode_store())
        anything = self.mr.save_pending() or self.mr.pa_measured()
        if anything:
            lines = ['OLD -> NEW:'] + table + [
                '', 'SAVE ALL KEEPS EVERY NEW VALUE (KLIPPER RESTARTS). '
                'DISCARD PUTS BACK WHAT YOU HAD.']
            answer = self.ui.ask('CALIBRATION DONE', lines,
                                 [('SAVE ALL', 'primary'),
                                  ('DISCARD', 'error')], self.status_line())
        else:
            answer = self.ui.ask('CALIBRATION DONE', table + [
                '', 'NOTHING NEW TO SAVE.'], [('CLOSE', 'primary')],
                self.status_line())
        if answer == 'SAVE ALL':
            self.ui.message('SAVING', ['WRITING THE NEW VALUES. KLIPPER '
                                       'RESTARTS.'], self.status_line())
            self.mr.gcode('_CAL_SAVE', timeout=120)
            self.mr.wait_ready(180)
        elif answer == 'DISCARD':
            self.ui.message('DISCARDING', ['PUTTING BACK WHAT YOU HAD.'],
                            self.status_line())
            self.mr.gcode('_CAL_DISCARD', timeout=60)
            self.mr.wait_ready(180)
        self.finish('calibration %s' % answer.lower())
        return 'done'


def run_board_fw(args, timeout=None):
    try:
        out = subprocess.run([BOARD_FW] + list(args), stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, timeout=timeout)
        return out.returncode, out.stdout.decode('utf-8', 'replace')
    except Exception as exc:
        return 1, str(exc)


def wait_forever():
    while True:
        time.sleep(3600)


def main(argv):
    import argparse
    parser = argparse.ArgumentParser(description='first-start wizard')
    parser.add_argument('--state', default=STATE)
    parser.add_argument('--marker', default=BOARD_MARKER)
    parser.add_argument('--moonraker', default=MOONRAKER)
    args = parser.parse_args(argv)
    if not os.path.exists(args.state):
        return 0                    # every normal boot ends here
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import ffscreen
        screen = ffscreen.Screen(logo=None)
        if not screen.ok:
            log('no screen -- the wizard waits for the next power-on')
            return 0
        flip = os.environ.get('STRATA_TOUCH_FLIP', '')
        touch = make_touch(screen, find_touch_device(), flip)
        wizard = Wizard(Ui(screen, touch), Moonraker(args.moonraker),
                        args.state, args.marker)
        return wizard.run()
    except Exception as exc:
        # Never keep the touchscreen from starting.
        log('stopped on an error (%s: %s) -- starting the screen'
            % (type(exc).__name__, exc))
        return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
