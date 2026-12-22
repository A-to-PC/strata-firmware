# Power-loss recovery for the Creator 5 / 5 Pro.
#
# What it does, the way the stock touchscreen app did it (its sequence is
# written up in docs/notes/55-power-loss-recovered.md):
#   * while a print runs, where the print has got to is saved to a small file
#     about once a second;
#   * when the printer starts again with that file present, a dialog on the
#     touchscreen (and in Mainsail / Fluidd) asks whether to carry on:
#     POWER_LOSS_RESUME or POWER_LOSS_DISCARD, macros in ff-print-macros.cfg;
#   * a print that finishes, is cancelled, fails or is paused deletes the file
#     (the stock app clears its flag at a pause too).
#
# WHERE THE PRINT IS. virtual_sdcard reads and runs G-code up to ~2 s ahead of
# the nozzle (the toolhead's lookahead), so its file position and gcode_move's
# position say where the PLANNER is, not where the nozzle is. Saving those
# would restart a print up to 2 s past the point the nozzle reached: a gap in
# the part. This module sits at the top of the move-transform chain and, at
# most every checkpoint_spacing seconds, at the first move of a new file line
# notes
#   - the file offset just after the previous line that moved the head (the
#     restart point: every line after it, moves or not, runs again);
#   - where that line left the head, in the file's own coordinates and in
#     machine coordinates;
# and asks the toolhead (register_lookahead_callback) for the print time at
# which the head gets there. The writer saves the newest of these whose time
# has passed on the MCU clock. A power cut then restarts at most about
# interval + checkpoint_spacing seconds of printing early (a short overlap),
# never late.
#
# THE BED. The resume sets Z from the saved machine position without homing:
# the eddy probe homes at the middle of the bed, on the print. The bed holds
# its height with the motors off (tested 21/12/2026: 2 min with every motor
# off moved it 0.006 mm, under half a motor step).

import collections
import json
import logging
import math
import os
import threading
import time

RECORD_VERSION = 1
# print_stats states that end a job. 'paused' deletes the record too, but is
# not an end: RESUME carries on and the record comes back.
ENDED_STATES = ('complete', 'cancelled', 'error', 'standby')
EXTRUDERS = ('extruder', 'extruder1', 'extruder2', 'extruder3')
LANES = ('e0', 'e1', 'e2', 'e3')


def write_atomic(path, text):
    """The new record replaces the old one whole or not at all, and is on
    the eMMC before this returns: a power cut mid-write leaves the previous
    record, never half of one."""
    tmp = path + '.tmp'
    data = text.encode('utf-8')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    try:
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, path)
    try:
        dir_fd = os.open(os.path.dirname(path) or '.', os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    except OSError:
        pass
    finally:
        os.close(dir_fd)


def remove_record(path):
    for name in (path, path + '.tmp'):
        try:
            os.remove(name)
        except OSError:
            pass


def read_record(path):
    """The saved record, or None when there is none or it cannot be used."""
    try:
        with open(path, 'r') as fh:
            record = json.load(fh)
    except (OSError, IOError):
        return None
    except ValueError:
        logging.exception("ff_power_loss: %s is not readable", path)
        return None
    if not isinstance(record, dict) or record.get('version') != RECORD_VERSION:
        logging.warning("ff_power_loss: %s has an unknown layout", path)
        return None
    return record


def pick_checkpoint(checkpoints, print_time):
    """The newest checkpoint the head has physically reached by print_time
    (MCU clock); None if it has reached none yet."""
    for checkpoint in reversed(checkpoints):
        reached = checkpoint.get('time')
        if reached is not None and reached <= print_time:
            return checkpoint
    return None


def check_resumable(record, getsize=os.path.getsize):
    """(True, '') when the saved print can be carried on, else (False, why)."""
    if not record:
        return False, "no print to carry on"
    path = record.get('file')
    if not path:
        return False, "the record names no file"
    try:
        size = getsize(path)
    except OSError:
        return False, "%s is no longer on the printer" % os.path.basename(path)
    if record.get('file_size') is not None and size != record['file_size']:
        return False, ("%s has changed since it was printed"
                       % os.path.basename(path))
    position = record.get('position')
    if position is None or not 0 <= position < size:
        return False, "the saved place is outside the file"
    for key in ('gcode', 'machine'):
        if len(record.get(key) or ()) < 3:
            return False, "the record has no %s position" % key
    return True, ''


def prompt_lines(record):
    """The touchscreen dialog (Klipper's action:prompt, as ff-door.cfg)."""
    name = os.path.basename(record.get('file') or '?')
    layer = record.get('layer')
    total = record.get('total_layers')
    z = (record.get('gcode') or [0., 0., 0.])[2]
    where = 'layer %s of %s' % (layer, total) if layer and total else \
        'layer %s' % layer if layer else 'Z %.2f mm' % z
    if layer:
        where += ' (Z %.2f mm)' % z
    bed = float(record.get('bed') or 0.)
    held = ' The bed is held at %.0f C until you choose.' % bed if bed > 0 \
        else ''
    lines = [
        "action:prompt_begin Power loss",
        "action:prompt_text %s stopped at %s when the power went off."
        % (name, where),
        "action:prompt_text Continue printing?%s Resume heats the heads,"
        " homes X and Y, primes at the chute and carries on from there."
        " Discard frees the nozzle from the part and drops the job."
        % held,
        "action:prompt_footer_button Resume|POWER_LOSS_RESUME|primary",
        "action:prompt_footer_button Discard|POWER_LOSS_DISCARD|error",
        "action:prompt_show",
    ]
    return [line.replace(';', ',') for line in lines]


def not_seated_lines(tools):
    """The dialog when the head on the carriage cannot be locked (Jason,
    21/12/2026: "report unable to resume as tool head is not seated, user
    pushes it in and clicks try again or cancel"). The saved print is kept:
    Try again runs the resume again; Cancel drops the print."""
    names = ', '.join('T%d' % t for t in tools) or 'the tool head'
    head = 'tool head %s is' % names if len(tools) < 2 else \
        'tool heads %s are' % names
    lines = [
        "action:prompt_begin Unable to resume",
        "action:prompt_text Unable to resume: %s not seated. Push it in,"
        " then press Try again. Cancel drops the print." % head,
        "action:prompt_footer_button Try again|POWER_LOSS_RESUME|primary",
        "action:prompt_footer_button Cancel|POWER_LOSS_DISCARD|error",
        "action:prompt_show",
    ]
    return [line.replace(';', ',') for line in lines]


# ---------------------------------------------------------------------------
# Where the nozzle really stopped (Jason, 21/12/2026): "log nozzle location at
# power returned look at last saved code and usually add some as save is
# always a few seconds behind, so it would look forward for that counts coords
# in the next for seconds". The resume counts the X/Y motor steps to the home
# corner, which gives where the nozzle sat when the power came back (a head
# this size does not coast when the power goes, Jason). find_resume then reads
# the file forward from the saved point, a few seconds of printing, for the
# move that passes closest to that spot, and the print starts from there.

STOP_WORDS = ('M600', 'M0', 'M1', 'PAUSE', 'M601')
# mm: a pass this close to the best match counts as the same spot. Four motor
# steps (one is 40.4 / 3200 = 0.0126 mm), far under a line width.
SAME_SPOT = .05


def _params(code):
    out = {}
    for word in code.split()[1:]:
        key, value = word[:1].upper(), word[1:]
        try:
            out[key] = float(value)
        except ValueError:
            pass
    return out


def _nearest_on_segment(p0, p1, q):
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    length2 = dx * dx + dy * dy
    t = 0. if length2 <= 0. else max(0., min(1., (
        (q[0] - p0[0]) * dx + (q[1] - p0[1]) * dy) / length2))
    px, py = p0[0] + t * dx, p0[1] + t * dy
    return t, (px, py), ((q[0] - px) ** 2 + (q[1] - py) ** 2) ** .5


def _arc_points(x, y, nx, ny, i, j, clockwise, piece=.5):
    cx, cy = x + i, y + j
    radius = (i * i + j * j) ** .5
    a0 = math.atan2(y - cy, x - cx)
    a1 = math.atan2(ny - cy, nx - cx)
    sweep = a1 - a0
    if clockwise and sweep >= 0.:
        sweep -= 2. * math.pi
    elif not clockwise and sweep <= 0.:
        sweep += 2. * math.pi
    pieces = max(1, int(math.ceil(abs(sweep) * radius / piece)))
    points = [(x, y)]
    for k in range(1, pieces):
        a = a0 + sweep * k / pieces
        points.append((cx + radius * math.cos(a), cy + radius * math.sin(a)))
    points.append((nx, ny))
    return points


def find_resume(lines, record, nozzle, window=5., tolerance=2.):
    """Read the file forward from the saved point for where the nozzle is.

    lines: the file's raw lines (bytes) from record['position'] on.
    nozzle: where the nozzle sat, in the file's own X/Y.
    Looks through `window` seconds of printing (at the file's feed rates),
    stops early at a tool change or a pause. Returns None when no move
    passes within `tolerance` mm, else the record fields to carry on from:
    position, gcode, speed, the two modes, current_object, lead_in (a move
    that finishes the line the nozzle stopped on, or None) and found (how
    far off, how far on)."""
    x, y, z, e = [float(v) for v in record['gcode'][:4]]
    absolute = bool(record.get('absolute_coordinates', True))
    absolute_e = bool(record.get('absolute_extrude', False))
    feed = float(record.get('speed') or 3000.)
    factor = float(record.get('speed_factor') or 1.) or 1.
    excluded = set(record.get('excluded') or ())
    current = record.get('current_object')
    offset = int(record['position'])
    elapsed = 0.

    def state(position, at, lead_in, distance):
        return {'position': position, 'gcode': list(at), 'speed': feed,
                'absolute_coordinates': absolute,
                'absolute_extrude': absolute_e,
                'current_object': current, 'lead_in': lead_in,
                'found': {'distance': distance, 'seconds': elapsed,
                          'bytes': position - int(record['position'])}}

    first = ((nozzle[0] - x) ** 2 + (nozzle[1] - y) ** 2) ** .5
    found = [(first, state(offset, (x, y, z, e), None, first))]
    for raw in lines:
        start = offset
        offset += len(raw)
        code = raw.decode('utf-8', 'replace').split(';', 1)[0].strip()
        if not code:
            continue
        word = code.split()[0].upper()
        if word in ('G0', 'G1', 'G2', 'G3'):
            p = _params(code)
            line_feed = feed
            if 'F' in p and p['F'] > 0.:
                feed = p['F']
            nx = (p['X'] if absolute else x + p['X']) if 'X' in p else x
            ny = (p['Y'] if absolute else y + p['Y']) if 'Y' in p else y
            nz = (p['Z'] if absolute else z + p['Z']) if 'Z' in p else z
            ne = (p['E'] if absolute_e else e + p['E']) if 'E' in p else e
            if current is None or current not in excluded:
                arc = word in ('G2', 'G3') and ('I' in p or 'J' in p)
                if arc:
                    # 0.05 mm pieces: the chord sits under 0.002 mm off
                    # the arc down to a 0.2 mm radius, finer than a step.
                    points = _arc_points(x, y, nx, ny, p.get('I', 0.),
                                         p.get('J', 0.), word == 'G2', .05)
                else:
                    points = [(x, y), (nx, ny)]
                pieces = [((q[0] - o[0]) ** 2 + (q[1] - o[1]) ** 2) ** .5
                          for o, q in zip(points, points[1:])]
                length = sum(pieces)
                # The closest point of this move (the first of equals).
                hit = None
                for k, (a, b) in enumerate(zip(points, points[1:])):
                    t, near, distance = _nearest_on_segment(a, b, nozzle)
                    if hit is None or distance < hit[4]:
                        hit = (k, b, t, near, distance)
                if hit is not None and hit[4] <= tolerance:
                    k, b, t, near, distance = hit
                    left = pieces[k] * (1. - t) + sum(pieces[k + 1:])
                    if nz != z or length <= 0. or left >= length - 1e-9:
                        # From the start of this line, nozzle at its start.
                        saved_feed, feed = feed, line_feed
                        found.append((distance, state(
                            start, (x, y, z, e), None, distance)))
                        feed = saved_feed
                    elif left <= 1e-9:
                        # At the end of this line: the next line on.
                        found.append((distance, state(
                            offset, (nx, ny, nz, ne), None, distance)))
                    else:
                        # Finish this line from the nozzle (the rest of an
                        # arc as straight moves of about 0.5 mm), then the
                        # next line.
                        de = (ne - e) * left / length
                        e_at = ne - de
                        lead, run, given, last = [], 0., 0., 0.
                        tail = [(near, b)] + list(zip(points[k + 1:-1],
                                                      points[k + 2:]))
                        for n, (o, q) in enumerate(tail):
                            run += ((q[0] - o[0]) ** 2
                                    + (q[1] - o[1]) ** 2) ** .5
                            if n < len(tail) - 1 and run - last < .5:
                                continue
                            last = run
                            move = 'G1 X%.4f Y%.4f' % q
                            if 'E' in p:
                                part = de * run / left
                                move += ' E%.5f' % (
                                    e_at + part if absolute_e else
                                    part - given)
                                given = part
                            lead.append(move + ' F%.1f' % feed)
                        at = (near[0], near[1], nz, e_at)
                        found.append((distance, state(
                            offset, at, '\n'.join(lead), distance)))
                if length <= 0. and 'Z' in p:
                    length = abs(nz - z)
                elapsed += length / (feed / 60. * factor)
            x, y, z, e = nx, ny, nz, ne
        elif word == 'G90':
            absolute = True
        elif word == 'G91':
            absolute = False
        elif word == 'M82':
            absolute_e = True
        elif word == 'M83':
            absolute_e = False
        elif word == 'G92':
            p = _params(code)
            x, y, z = p.get('X', x), p.get('Y', y), p.get('Z', z)
            e = p.get('E', e)
        elif word == 'G4':
            p = _params(code)
            elapsed += p.get('P', 0.) / 1000. + p.get('S', 0.)
        elif word == 'EXCLUDE_OBJECT_START':
            names = [w[5:] for w in code.split() if w.upper().startswith(
                'NAME=')]
            current = names[0] if names else None
        elif word == 'EXCLUDE_OBJECT_END':
            current = None
        elif (word[:1] == 'T' and word[1:].isdigit()) or word in STOP_WORDS:
            break
        if elapsed > window:
            break
    # The first pass after the save that is as close as the closest one
    # (to SAME_SPOT): the save is only a second or so behind, and a small
    # layer, or a travel, can bring the nozzle back over the same spot later
    # in the window.
    if not found or min(c[0] for c in found) > tolerance:
        return None
    best = min(c[0] for c in found)
    return [c for c in found if c[0] <= best + SAME_SPOT][0][1]


def _number_list(values):
    return ','.join(('%.4f' % v).rstrip('0').rstrip('.') for v in values)


def object_commands(objects, excluded, current):
    """G-code that puts exclude_object back the way the print had it. M23
    clears it, and the file's EXCLUDE_OBJECT_DEFINE lines sit at the top,
    before any restart point."""
    lines = []
    for obj in objects or ():
        name = obj.get('name')
        if not name:
            continue
        line = 'EXCLUDE_OBJECT_DEFINE NAME=%s' % name
        center = obj.get('center')
        if center:
            line += ' CENTER=%s' % _number_list(center)
        polygon = obj.get('polygon')
        if polygon:
            line += ' POLYGON=%s' % json.dumps(
                [[float('%.4f' % v) for v in point] for point in polygon],
                separators=(',', ':'))
        lines.append(line)
    for name in excluded or ():
        lines.append('EXCLUDE_OBJECT NAME=%s' % name)
    if current:
        lines.append('EXCLUDE_OBJECT_START NAME=%s' % current)
    return lines


class _Writer:
    """Saves the record off the reactor: an fsync on the eMMC can take
    hundreds of milliseconds and the reactor must not stop for it. Only the
    newest request matters; a delete wins over any write queued before it."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Condition()
        self.job = None
        self.thread = threading.Thread(target=self._run,
                                       name='ff_power_loss')
        self.thread.daemon = True
        self.thread.start()

    def write(self, record):
        text = json.dumps(record, sort_keys=True)
        with self.lock:
            self.job = ('write', text)
            self.lock.notify()

    def delete(self):
        with self.lock:
            self.job = ('delete', None)
            self.lock.notify()

    def _run(self):
        while True:
            with self.lock:
                while self.job is None:
                    self.lock.wait()
                job, self.job = self.job, None
            try:
                if job[0] == 'write':
                    write_atomic(self.path, job[1])
                else:
                    remove_record(self.path)
            except Exception:
                logging.exception("ff_power_loss: %s of %s failed",
                                  job[0], self.path)


class FFPowerLoss:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.path = config.get('path',
                               '/usr/data/strata-data/power-loss.json')
        self.interval = config.getfloat('interval', 1., minval=.2)
        self.spacing = config.getfloat('checkpoint_spacing', .2, minval=.02)
        # The dialog has to reach a running HelixScreen: it shows only the
        # prompts that arrive while it is connected, and it starts after
        # Klipper. Same wait as strata-board-fw's dialog.
        self.screen_process = config.get('screen_process', 'helix-screen')
        self.screen_wait = config.getfloat('screen_wait', 180., minval=0.)
        self.screen_settle = config.getfloat('screen_settle', 20., minval=0.)
        # Where the nozzle stopped: seconds of printing read forward from
        # the save, and how close (mm) a move has to pass to be the one.
        self.search_window = config.getfloat('search_window', 5., minval=0.)
        self.match_tolerance = config.getfloat('match_tolerance', 2.,
                                               minval=0.)
        # At power-on with a saved print (Jason, 22/12/2026): lock check,
        # then the bed back to its print temperature, held until Resume or
        # Discard. Seconds after klippy:ready, so the toolchanger has read
        # its sensors.
        self.power_on_delay = config.getfloat('power_on_delay', 2.,
                                              minval=0.)
        self.power_on_done = False
        self.power_on_locked = False
        self.power_on_unseated = None
        self.power_on_timer = None
        self.step_mark = None
        # When the first Resume press of this recovery started (monotonic),
        # and how many power cuts this print has come back from: both go
        # into print_stats / the record so times stay right across cuts.
        self.resume_started = None
        self.power_cuts = 0
        self.writer = None
        self.next_transform = None
        # NOT self.stats: klippy's statistics.py calls the .stats of every
        # loaded object once a second, so an attribute by that name that is
        # not a function shuts Klipper down (it did, 21/12/2026).
        self.vsd = self.gcode_move = self.toolhead = self.print_stats = None
        self.toolchange = None
        self.checkpoints = collections.deque(maxlen=256)
        self.last = None
        self.line = None
        self.line_end = None
        self.next_checkpoint = 0.
        self.written = None
        self.on_disk = False
        self.pending = None
        self.resuming = False
        self.state = None
        self.tool_peak = {}
        self.screen_deadline = None
        self.write_timer = self.prompt_timer = None
        self.gcode.register_command(
            '_POWER_LOSS_BEGIN', self.cmd_BEGIN,
            desc="Power-loss recovery: put Z and the print's Z frame back"
                 " without homing")
        self.gcode.register_command(
            '_POWER_LOSS_LOCK', self.cmd_LOCK,
            desc="Power-loss recovery, first step: lock the head on the"
                 " carriage where it is")
        self.gcode.register_command(
            '_POWER_LOSS_MARK_XY', self.cmd_MARK_XY,
            desc="Power-loss recovery: note the X/Y motor step counts before"
                 " the home")
        self.gcode.register_command(
            '_POWER_LOSS_FIND', self.cmd_FIND,
            desc="Power-loss recovery: where the nozzle sat, and the place in"
                 " the file it stopped")
        self.gcode.register_command(
            '_POWER_LOSS_RESTORE_OBJECTS', self.cmd_RESTORE_OBJECTS,
            desc="Power-loss recovery: put the print's objects back after M23")
        self.gcode.register_command(
            '_POWER_LOSS_STATS', self.cmd_STATS,
            desc="Power-loss recovery: put the print time, filament used and"
                 " layer back into print_stats before M24")
        self.gcode.register_command(
            '_POWER_LOSS_CLEAR', self.cmd_CLEAR,
            desc="Power-loss recovery: delete the saved print")
        self.gcode.register_command(
            '_POWER_LOSS_POWER_ON', self.cmd_POWER_ON,
            desc="Power-loss recovery at power-on: check the lock, then hold"
                 " the bed at its print temperature")
        self.gcode.register_command(
            'POWER_LOSS_PROMPT', self.cmd_PROMPT,
            desc="Show the power-loss dialog again")
        self.printer.register_event_handler('klippy:ready', self._ready)

    # ---------------------------------------------------------------------
    # Start-up

    def _ready(self):
        lookup = self.printer.lookup_object
        self.vsd = lookup('virtual_sdcard', None)
        self.gcode_move = lookup('gcode_move')
        self.toolhead = lookup('toolhead')
        self.print_stats = lookup('print_stats', None)
        self.toolchange = lookup('ff_toolchange', None)
        self.next_transform = self.gcode_move.set_move_transform(
            self, force=True)
        self.writer = _Writer(self.path)
        self.pending = read_record(self.path)
        self.on_disk = self.pending is not None
        if self.pending is not None:
            ok, why = check_resumable(self.pending)
            logging.info("ff_power_loss: saved print found: %s (%s)",
                         self.pending.get('file'),
                         'resumable' if ok else why)
            self.screen_deadline = self.reactor.monotonic() + self.screen_wait
            if ok:
                self.power_on_timer = self.reactor.register_timer(
                    self._power_on_tick,
                    self.reactor.monotonic() + self.power_on_delay)
            self.prompt_timer = self.reactor.register_timer(
                self._prompt_tick, self.reactor.NOW)
        self.write_timer = self.reactor.register_timer(
            self._write_tick, self.reactor.monotonic() + self.interval)

    def _power_on_tick(self, eventtime):
        try:
            self.gcode.run_script("_POWER_LOSS_POWER_ON")
        except Exception:
            logging.exception("ff_power_loss: power-on step failed")
        return self.reactor.NEVER

    def _screen_running(self):
        try:
            names = os.listdir('/proc')
        except OSError:
            return True
        wanted = self.screen_process.encode()
        for pid in names:
            if not pid.isdigit():
                continue
            try:
                with open('/proc/%s/cmdline' % pid, 'rb') as fh:
                    if wanted in fh.read():
                        return True
            except (OSError, IOError):
                pass
        return False

    def _prompt_tick(self, eventtime):
        if self.pending is None:
            return self.reactor.NEVER
        if self.screen_deadline is not None:
            if self._screen_running() or eventtime >= self.screen_deadline:
                self.screen_deadline = None
                return eventtime + self.screen_settle
            return eventtime + 2.
        self._show_prompt()
        return self.reactor.NEVER

    def _show_prompt(self):
        record = self.pending
        if record is None:
            return
        ok, why = check_resumable(record)
        if not ok:
            self.gcode.respond_info(
                "Power-loss recovery: a print was cut off, but it cannot be"
                " carried on: %s. POWER_LOSS_DISCARD drops it." % why)
        lines = prompt_lines(record)
        if self.power_on_unseated:
            lines = not_seated_lines(self.power_on_unseated)
        for line in lines:
            self.gcode.respond_raw('// ' + line)

    # ---------------------------------------------------------------------
    # Where the print is: the move transform

    def get_position(self):
        return self.next_transform.get_position()

    def move(self, newpos, speed):
        vsd = self.vsd
        if vsd is not None and vsd.cmd_from_sd:
            start = vsd.file_position
            if start != self.line:
                if (self.line is not None and self.last is not None
                        and self.reactor.monotonic() >= self.next_checkpoint):
                    self._checkpoint()
                self.line = start
            self.line_end = vsd.next_file_position
        self.next_transform.move(newpos, speed)
        self.last = list(newpos)

    def _checkpoint(self):
        toolchange = self.toolchange
        if toolchange is not None and toolchange.changing:
            return
        self.next_checkpoint = self.reactor.monotonic() + self.spacing
        gcode_move = self.gcode_move
        base = gcode_move.base_position
        status = gcode_move.get_status()
        checkpoint = {
            'position': self.line_end,
            'gcode': [self.last[i] - base[i] for i in range(4)],
            'machine': list(self.toolhead.get_position()[:3]),
            'extruder': self.toolhead.get_extruder().get_name(),
            'speed': status['speed'],
            'speed_factor': status['speed_factor'],
            'extrude_factor': status['extrude_factor'],
            'absolute_coordinates': status['absolute_coordinates'],
            'absolute_extrude': status['absolute_extrude'],
            'time': None,
        }
        self.checkpoints.append(checkpoint)
        self.toolhead.register_lookahead_callback(
            lambda print_time, cp=checkpoint: cp.__setitem__(
                'time', print_time))

    # ---------------------------------------------------------------------
    # Saving and deleting the record

    def _print_state(self, eventtime):
        if self.print_stats is None:
            return None, {}
        status = self.print_stats.get_status(eventtime)
        return status.get('state'), status

    def _write_tick(self, eventtime):
        try:
            self._update(eventtime)
        except Exception:
            logging.exception("ff_power_loss: update failed")
        return eventtime + self.interval

    def _update(self, eventtime):
        state, status = self._print_state(eventtime)
        previous, self.state = self.state, state
        if state == 'printing' and previous != 'printing':
            # A new job, or the same one carrying on: forget the last one's
            # checkpoints. A record left from before, nobody answered, is
            # dropped when a different print starts.
            self.checkpoints.clear()
            self.line = self.last = None
            self.written = None
            if not self.resuming:
                self.power_cuts = 0
            if self.pending is not None and not self.resuming:
                self.pending = None
                self._delete()
        if state in ENDED_STATES or state == 'paused':
            if not self.resuming:
                self.tool_peak = {}
                if self.pending is None:
                    self._delete()
            return
        if state != 'printing' or self.vsd is None or \
                not self.vsd.is_active():
            return
        self._note_tool_peaks(eventtime)
        layer = (status.get('info') or {}).get('current_layer')
        if layer is not None and layer < 1:
            return
        toolchange = self.toolchange
        if toolchange is not None and toolchange.changing:
            return
        now = self.toolhead.mcu.estimated_print_time(eventtime)
        checkpoint = pick_checkpoint(self.checkpoints, now)
        if checkpoint is None or checkpoint is self.written:
            return
        record = self._record(checkpoint, status, eventtime)
        self.writer.write(record)
        self.written = checkpoint
        self.on_disk = True
        if self.resuming:
            self.resuming = False
            self.pending = None

    def _delete(self):
        if self.on_disk and self.writer is not None:
            self.writer.delete()
        self.on_disk = False
        self.written = None

    def _note_tool_peaks(self, eventtime):
        # The stock app keeps the highest temperature the mounted head was
        # set to; ours keeps it as a fall-back for a head saved at 0.
        for name in EXTRUDERS:
            extruder = self.printer.lookup_object(name, None)
            if extruder is None:
                continue
            target = extruder.get_heater().get_status(eventtime)['target']
            if target > self.tool_peak.get(name, 0.):
                self.tool_peak[name] = target

    def _status(self, name, eventtime):
        obj = self.printer.lookup_object(name, None)
        if obj is None or not hasattr(obj, 'get_status'):
            return {}
        try:
            return obj.get_status(eventtime)
        except Exception:
            logging.exception("ff_power_loss: %s get_status failed", name)
            return {}

    def _tool_of(self, extruder_name):
        toolchange = self.toolchange
        if toolchange is None:
            return -1
        for index, tool in enumerate(toolchange.tools):
            if tool.extruder_name == extruder_name:
                return index
        return -1

    def _record(self, checkpoint, stats, eventtime):
        temps = {}
        for name in EXTRUDERS:
            extruder = self.printer.lookup_object(name, None)
            if extruder is not None:
                temps[name] = extruder.get_heater().get_status(
                    eventtime)['target']
        bed = self._status('heater_bed', eventtime).get('target', 0.)
        fans = self._status('ff_fans', eventtime)
        chamber = fans.get('chamber_requested')
        if chamber is None:
            chamber = self._status('heater_generic chamber_heater',
                                   eventtime).get('target', 0.)
        fan = self._status('fan_generic fanM106', eventtime).get('speed', 0.)
        mesh = self._status('bed_mesh', eventtime).get('profile_name', '')
        objects = self._status('exclude_object', eventtime)
        job = self._status('ff_print', eventtime)
        toolhead = self._status('toolhead', eventtime)
        homing = self.gcode_move.get_status()['homing_origin']
        maps = {}
        for lane in LANES:
            lane_status = self._status('AFC_lane %s' % lane, eventtime)
            if lane_status:
                maps[lane] = lane_status.get('map')
        info = stats.get('info') or {}
        toolchange = self.toolchange
        file_path = self.vsd.file_path() if self.vsd is not None else None
        file_rel = None
        if file_path:
            file_rel = os.path.relpath(file_path, self.vsd.sdcard_dirname)
        extruder = checkpoint['extruder']
        record = dict(checkpoint)
        record.pop('time', None)
        record.update({
            'version': RECORD_VERSION,
            'saved': time.strftime('%Y-%m-%d %H:%M:%S'),
            'file': file_path,
            'file_rel': file_rel,
            'file_size': self.vsd.file_size if self.vsd is not None else None,
            'tool': self._tool_of(extruder),
            'temps': temps,
            'tool_peak': dict(self.tool_peak),
            'bed': bed,
            'chamber': chamber or 0.,
            'fan': fan,
            'mesh': mesh or '',
            'objects': objects.get('objects') or [],
            'excluded': objects.get('excluded_objects') or [],
            'current_object': objects.get('current_object'),
            'job_z': toolchange.job_z if toolchange is not None else 0.,
            'homing_origin': [homing[0], homing[1], homing[2]],
            'afc_maps': maps,
            'by_object': job.get('by_object'),
            'max_z': job.get('max_z'),
            'prime_tower': job.get('prime_tower'),
            'layer': info.get('current_layer'),
            'total_layers': info.get('total_layer'),
            'print_duration': stats.get('print_duration'),
            'total_duration': stats.get('total_duration'),
            'filament_used': stats.get('filament_used'),
            'power_cuts': self.power_cuts,
            'max_velocity': toolhead.get('max_velocity'),
            'max_accel': toolhead.get('max_accel'),
            'square_corner_velocity': toolhead.get('square_corner_velocity'),
            'minimum_cruise_ratio': toolhead.get('minimum_cruise_ratio'),
        })
        return record

    # ---------------------------------------------------------------------
    # Status for the macros, and the commands

    def get_status(self, eventtime):
        record = self.pending
        ok, why = check_resumable(record)
        return {'record': record, 'resumable': ok, 'reason': why,
                'saving': self.on_disk and record is None,
                'resuming': self.resuming}

    def cmd_BEGIN(self, gcmd):
        """Z and the print's Z frame back as they were, without homing.

        Z: SET_KINEMATIC_POSITION with the saved machine Z. X and Y stay
        unhomed: the macro homes them next. Then the two print-wide Z terms
        that are not part of a tool's own frame: the job term of
        TOOLCHANGE_SET_PRINT_OFFSET and Klipper's G-code offset (the
        operator's babystep), neither of which survives a restart."""
        record = self.pending
        ok, why = check_resumable(record)
        if not ok:
            raise gcmd.error("Power-loss recovery: %s" % why)
        self.resuming = True
        machine_z = record['machine'][2]
        self.gcode.run_script_from_command(
            "SET_KINEMATIC_POSITION Z=%.4f SET_HOMED=Z" % machine_z)
        origin = record.get('homing_origin') or [0., 0., 0.]
        self.gcode.run_script_from_command(
            "SET_GCODE_OFFSET X=%.4f Y=%.4f Z=%.4f"
            % (origin[0], origin[1], origin[2]))
        toolchange = self.toolchange
        if toolchange is not None:
            toolchange.job_z = float(record.get('job_z') or 0.)
            toolchange._reset_gcode_position()
        gcmd.respond_info(
            "Power-loss recovery: Z set to %.3f (machine) without homing,"
            " print Z offset %+.3f" % (machine_z, record.get('job_z') or 0.))

    def cmd_LOCK(self, gcmd):
        """Step one of the resume, before anything heats or moves (Jason,
        21/12/2026). Lock the head on the carriage where it is; if it is not
        seated, keep the saved print, show the dialog and stop."""
        record = self.pending
        ok, why = check_resumable(record)
        if not ok:
            raise gcmd.error("Power-loss recovery: %s" % why)
        if self.resume_started is None:
            self.resume_started = self.reactor.monotonic()
        toolchange = self.toolchange
        if toolchange is None or not hasattr(toolchange, 'lock_in_place'):
            return
        # Locked at power-on: check it still holds, do not drive the cam
        # again. Try again after a failed check drives it.
        drive = not self.power_on_locked
        self.power_on_locked = False
        self.power_on_unseated = None
        try:
            result = toolchange.lock_in_place(drive=drive)
        except Exception as err:
            raise gcmd.error("Power-loss recovery: %s" % err)
        frame = result.get('frame_before')
        logging.info("ff_power_loss: lock in place: %s", result)
        if result['unseated']:
            for line in not_seated_lines(result['unseated']):
                self.gcode.respond_raw('// ' + line)
            raise gcmd.error(
                "Power-loss recovery: unable to resume, %s not seated"
                " (lock switch %s)" % (
                    ', '.join('T%d' % t for t in result['unseated']),
                    {None: 'not read', True: 'open stop',
                     False: 'off the open stop'}[result['gear_open']]))
        if result['tool'] >= 0:
            gcmd.respond_info(
                "Power-loss recovery: T%d locked in place (tool frame before:"
                " %s)" % (result['tool'],
                          'none' if frame is None else 'T%d' % frame))

    def cmd_POWER_ON(self, gcmd):
        """At power-on with a saved print, before anyone presses anything
        (Jason, 22/12/2026: "yes check lock, set bed to last temp, which is
        either going to work or it is not, it comes down to time with no
        power and whether modelled cooled and released on its own, no
        recovery is guarenteed"). 1: lock the head on the carriage where it
        is (only the lock gear moves). 2: the bed back to the temperature it
        was printing at, held there (idle timeout off) until Resume or
        Discard. The bed is held whatever the lock found: the part does not
        care about the head, and the dialog asks to push an unseated head
        in."""
        record = self.pending
        if self.power_on_done or record is None:
            return
        ok, _why = check_resumable(record)
        if not ok:
            return
        self.power_on_done = True
        toolchange = self.toolchange
        if toolchange is not None and hasattr(toolchange, 'lock_in_place'):
            try:
                result = toolchange.lock_in_place()
            except Exception as err:
                logging.exception("ff_power_loss: power-on lock check")
                gcmd.respond_info("Power-loss recovery: lock check failed:"
                                  " %s" % err)
            else:
                logging.info("ff_power_loss: power-on lock: %s", result)
                if result['unseated']:
                    self.power_on_unseated = list(result['unseated'])
                    gcmd.respond_info(
                        "Power-loss recovery: %s not seated at power-on"
                        % ', '.join('T%d' % t for t in result['unseated']))
                elif result['tool'] >= 0:
                    self.power_on_locked = True
                    gcmd.respond_info("Power-loss recovery: T%d locked at"
                                      " power-on" % result['tool'])
        bed = float(record.get('bed') or 0.)
        if bed > 0:
            self.gcode.run_script_from_command(
                "SET_IDLE_TIMEOUT TIMEOUT=864000")
            self.gcode.run_script_from_command(
                "SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=%.1f" % bed)
            gcmd.respond_info("Power-loss recovery: bed held at %.0f C"
                              " until Resume or Discard" % bed)

    def _xy_steppers(self):
        kin = self.toolhead.get_kinematics()
        return kin, kin.get_steppers()

    def cmd_MARK_XY(self, gcmd):
        """Before the X/Y home: the motor step counters. Nothing has moved X
        or Y since the power came back, so they hold where the nozzle sat."""
        self.toolhead.wait_moves()
        _kin, steppers = self._xy_steppers()
        self.step_mark = {s.get_name(): s.get_mcu_position()
                          for s in steppers}

    def cmd_FIND(self, gcmd):
        """After the X/Y home: where the nozzle sat, from the steps counted
        to the home corner, then the place in the file it stopped (read
        forward from the save, which is always a little behind)."""
        record = self.pending
        if record is None or self.step_mark is None:
            return
        self.toolhead.wait_moves()
        kin, steppers = self._xy_steppers()
        positions = {}
        for stepper in steppers:
            name = stepper.get_name()
            mark = self.step_mark.get(name, stepper.get_mcu_position())
            positions[name] = stepper.mcu_to_commanded_position(mark)
        self.step_mark = None
        sat = kin.calc_position(positions)
        machine, saved = record['machine'], record['gcode']
        nozzle = (sat[0] - (machine[0] - saved[0]),
                  sat[1] - (machine[1] - saved[1]))
        off = ((nozzle[0] - saved[0]) ** 2 + (nozzle[1] - saved[1]) ** 2) ** .5
        record['nozzle'] = [sat[0], sat[1]]
        message = ("Power-loss recovery: the nozzle was at X%.3f Y%.3f"
                   " (machine) when the power came back; the save is"
                   " %.2f mm from there" % (sat[0], sat[1], off))
        logging.info("ff_power_loss: %s", message)
        gcmd.respond_info(message)
        found = None
        try:
            with open(record['file'], 'rb') as fh:
                fh.seek(int(record['position']))
                found = find_resume(fh, record, nozzle, self.search_window,
                                    self.match_tolerance)
        except (OSError, IOError, KeyError, ValueError) as err:
            logging.exception("ff_power_loss: reading the file failed")
            gcmd.respond_info("Power-loss recovery: could not read the file"
                              " (%s); carrying on from the save" % err)
            return
        if found is None:
            gcmd.respond_info(
                "Power-loss recovery: no move within %.1f mm of the nozzle in"
                " the next %.0f s of the file; carrying on from the save"
                % (self.match_tolerance, self.search_window))
            return
        info = found.pop('found')
        record.update(found)
        record['found'] = info
        gcmd.respond_info(
            "Power-loss recovery: carrying on from byte %d, %.2f mm from the"
            " nozzle, %.1f s after the save%s" % (
                found['position'], info['distance'], info['seconds'],
                ' (finishing the line it stopped on)' if found['lead_in']
                else ''))

    def cmd_RESTORE_OBJECTS(self, gcmd):
        record = self.pending
        if record is None:
            return
        for line in object_commands(record.get('objects'),
                                    record.get('excluded'),
                                    record.get('current_object')):
            self.gcode.run_script_from_command(line)

    def cmd_STATS(self, gcmd):
        """After M23 (which resets print_stats), before M24: the print's
        time and filament as they were at the save, so every screen's time
        left and the job history stay right (Jason, 22/12/2026: "time, time
        printing so far etc, the more the better"). Printing time carries on
        from the saved print time; the total also counts the resume sequence
        (lock, heat, home, prime), the way a pause counts. The time the power
        was off is not known, so it is not counted. Works whether
        virtual_sdcard's note_start runs before or after this: note_start
        leaves a start time that is already set alone."""
        record = self.pending
        stats = self.print_stats
        if record is None or stats is None:
            return
        now = self.reactor.monotonic()
        printed = float(record.get('print_duration') or 0.)
        total = float(record.get('total_duration') or printed)
        filament = float(record.get('filament_used') or 0.)
        resume = 0.
        if self.resume_started is not None:
            resume = max(0., now - self.resume_started)
        stats.print_start_time = now - (total + resume)
        stats.prev_pause_duration = max(0., total - printed) + resume
        stats.last_pause_time = None
        stats.init_duration = 0.
        stats.filament_used = filament
        layer = record.get('layer')
        layers = record.get('total_layers')
        if layers:
            self.gcode.run_script_from_command(
                "SET_PRINT_STATS_INFO TOTAL_LAYER=%d CURRENT_LAYER=%d"
                % (int(layers), int(layer or 0)))
        self.power_cuts = int(record.get('power_cuts') or 0) + 1
        self.resume_started = None
        minutes, seconds = divmod(int(round(printed)), 60)
        hours, minutes = divmod(minutes, 60)
        clock = ('%dh%02dm%02ds' % (hours, minutes, seconds) if hours
                 else '%dm%02ds' % (minutes, seconds))
        where = (' and layer %d of %d' % (int(layer or 0), int(layers))
                 if layers else '')
        gcmd.respond_info(
            "Power-loss recovery: print time %s, filament %.2f m%s put back"
            " (power cut %d of this print)"
            % (clock, filament / 1000., where, self.power_cuts))

    def cmd_CLEAR(self, gcmd):
        self.pending = None
        self.resuming = False
        self.resume_started = None
        self.on_disk = True
        self._delete()
        gcmd.respond_info("Power-loss recovery: saved print deleted")

    def cmd_PROMPT(self, gcmd):
        if self.pending is None:
            gcmd.respond_info("Power-loss recovery: no print to carry on")
            return
        self._show_prompt()


def load_config(config):
    return FFPowerLoss(config)
