# MOTOR_TONE_TEST: does this machine's X/Y motor firmware make the 198 Hz tone?
#
# FlashForge's mainboard firmware makes a fixed ~198 Hz whine on the C5's X/Y
# motors: a step event may interrupt the 20 kHz motor control loop between
# reading the time since the last step and reading the step period, so for
# one 50 us period the motor is about a microstep off. Measured on stock
# 17/12/2026 (YES); Strata's mainboard patch (tools/mainboard-patch) removes
# it (NO, 18/12/2026). This measures it.
#
# How it tells. With rotation_distance 40.4 and 16 microsteps a motor makes
# 79.2 steps per mm, so at a belt speed that is a whole multiple of 2.5 mm/s
# its step rate is a whole multiple of 198.0 Hz, and 101 x 198.0 Hz is the
# 20 kHz loop exactly. The steps then slip against the loop in a pattern that
# repeats 198 times a second: a line at 198.0 Hz that does not move with
# speed. At any other speed the pattern repeats at some other rate and the
# line moves or goes. So:
#   a peak at 198 Hz on the round speeds that is absent or elsewhere on the
#   other speeds -> the firmware has the flaw;
#   no peak on the round speeds                  -> it does not;
#   the same peak on every speed                 -> something else (a fan, a
#                                                   panel) that ignores speed.
#
# The motors' own harmonics (1, 2, 4, 6 and 8 times the electrical frequency,
# 1.24 Hz per mm/s here) land on 198 Hz near 20, 26.7, 40, 80 and 160 mm/s,
# so speeds that put one in the band are refused.
#
# Moves are along X (both CoreXY belts run at the move's speed) and along Y,
# over the bed's middle, at the [lis2dw] accelerometer's 1600 Hz. Only the
# constant-speed part of each move is used: the start and end ramps are cut
# off with a margin. Capture uses the same internal accelerometer client as
# stepper_resonance_tester.py (FlashForge's VFA calibration).
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging
import math

LINE_HZ = 198.0            # where the flaw puts its line
ROUND_STEP = 2.5           # mm/s; whole multiples give a 198 Hz step pattern
BAND = (190., 206.)        # where the peak is looked for
REFERENCE = (150., 250.)   # where the noise floor is taken
TOLERANCE_HZ = 1.0         # "at 198 Hz" means within this
PRESENT_DB = 10.           # a peak this far over the noise floor is a tone
HARMONICS = (1, 2, 4, 6, 8)
HARMONIC_GUARD = 4.        # Hz kept between a motor harmonic and the band
MARGIN = 0.1               # s cut off after the speed-up and before the stop
MIN_STEADY = 1.0           # s of constant speed a run must give
SEGMENT = 0.8              # s per FFT segment (1.25 Hz bins, zero-padded x4)
TRAVEL_SPEED = 150.        # mm/s between runs
DEFAULT_SPEEDS = (50., 51.3, 100., 98.7, 150., 148.7)


def is_round(speed):
    steps = speed / ROUND_STEP
    return abs(steps - round(steps)) < 1e-6


def electrical_hz(speed, rotation_distance, full_steps):
    # One electrical cycle is four full steps.
    return speed / rotation_distance * full_steps / 4.


def check_speed(speed, rotation_distance, full_steps, max_velocity):
    """None if the speed can be used, else why not."""
    if speed <= 0.:
        return "%.1f mm/s is not a speed" % (speed,)
    if speed > max_velocity:
        return "%.1f mm/s is over max_velocity %.0f" % (speed, max_velocity)
    fe = electrical_hz(speed, rotation_distance, full_steps)
    for k in HARMONICS:
        f = k * fe
        if BAND[0] - HARMONIC_GUARD <= f <= BAND[1] + HARMONIC_GUARD:
            return ("%.1f mm/s puts the motor's x%d harmonic at %.1f Hz, "
                    "inside the %.0f-%.0f Hz band" % (speed, k, f,
                                                     BAND[0], BAND[1]))
    return None


def steady_time(distance, speed, accel):
    """Seconds of constant speed a rest-to-rest move gives, after MARGIN is
    cut off each end."""
    cruise = distance / speed - speed / accel
    return cruise - 2. * MARGIN


def plan(axes, speeds, passes, x_span, y_span, centre, accel, max_velocity,
         rotation_distance, full_steps):
    """Every run, in order: axis, speed, pass, start and end (x, y). Raises
    ValueError naming the first speed that cannot be used."""
    runs = []
    for axis in axes:
        lo, hi = x_span if axis == 'X' else y_span
        distance = hi - lo
        for speed in speeds:
            why = check_speed(speed, rotation_distance, full_steps,
                              max_velocity)
            if why is None and steady_time(distance, speed, accel) < MIN_STEADY:
                why = ("%.1f mm/s gives under %.1f s at constant speed over "
                       "%.0f mm" % (speed, MIN_STEADY, distance))
            if why is not None:
                raise ValueError(why)
            for n in range(passes):
                a, b = (lo, hi) if n % 2 == 0 else (hi, lo)
                if axis == 'X':
                    start, end = (a, centre[1]), (b, centre[1])
                else:
                    start, end = (centre[0], a), (centre[0], b)
                runs.append(dict(axis=axis, speed=speed, run=n, start=start,
                                 end=end))
    return runs


def steady_window(t_start, t_end, speed, accel):
    ramp = speed / accel
    return t_start + ramp + MARGIN, t_end - ramp - MARGIN


def spectrum(chunks, rate):
    """Averaged power spectrum (summed over the three axes) of the chunks,
    each an (n, 3) array of one run's constant-speed samples. Returns
    (freqs, power, segments)."""
    import numpy as np
    nperseg = int(rate * SEGMENT)
    step = nperseg // 2
    nfft = 4 * nperseg
    window = np.hanning(nperseg)[:, None]
    total, count = None, 0
    for data in chunks:
        for i in range(0, len(data) - nperseg + 1, step):
            seg = data[i:i + nperseg]
            seg = (seg - seg.mean(axis=0)) * window
            power = (np.abs(np.fft.rfft(seg, n=nfft, axis=0)) ** 2).sum(axis=1)
            total = power if total is None else total + power
            count += 1
    freqs = np.fft.rfftfreq(nfft, 1. / rate)
    if not count:
        return freqs, None, 0
    return freqs, total / count, count


def find_peak(freqs, power, speed, rotation_distance, full_steps):
    """Strongest peak in BAND away from the motor's harmonics, and how far it
    stands over the median of REFERENCE. Returns (peak_hz, db)."""
    import numpy as np
    fe = electrical_hz(speed, rotation_distance, full_steps)
    # The noise floor leaves out every motor harmonic; the search leaves out
    # only the ones check_speed() keeps out of the band, so an odd harmonic
    # can never hide 198 Hz itself (it is reported as a peak elsewhere).
    any_harmonic = np.zeros(len(freqs), dtype=bool)
    for k in range(1, 17):
        any_harmonic |= np.abs(freqs - k * fe) <= 3.
    main_harmonic = np.zeros(len(freqs), dtype=bool)
    for k in HARMONICS:
        main_harmonic |= np.abs(freqs - k * fe) <= 3.
    in_band = (freqs >= BAND[0]) & (freqs <= BAND[1])
    reference = ((freqs >= REFERENCE[0]) & (freqs <= REFERENCE[1])
                 & ~((freqs >= BAND[0] - 2.) & (freqs <= BAND[1] + 2.))
                 & ~any_harmonic)
    search = in_band & ~main_harmonic
    if not search.any() or not reference.any():
        return None, None
    idx = np.flatnonzero(search)
    best = idx[np.argmax(power[idx])]
    floor = float(np.median(power[reference]))
    peak_hz = float(freqs[best])
    if 0 < best < len(freqs) - 1:
        # Parabola through the log powers either side, for a finer frequency.
        a, b, c = np.log(power[best - 1:best + 2] + 1e-30)
        denom = a - 2. * b + c
        if denom < 0.:
            peak_hz += 0.5 * (a - c) / denom * (freqs[1] - freqs[0])
    if floor <= 0.:
        return peak_hz, float('inf')
    return peak_hz, 10. * math.log10(float(power[best]) / floor)


def analyse(chunks, rate, speed, rotation_distance, full_steps):
    """One axis and speed: dict with peak_hz, db, present, segments, error."""
    freqs, power, segments = spectrum(chunks, rate)
    result = dict(round=is_round(speed), segments=segments, peak_hz=None,
                  db=None, present=False, error=None)
    if power is None:
        result['error'] = 'not enough constant-speed samples'
        return result
    peak_hz, db = find_peak(freqs, power, speed, rotation_distance,
                            full_steps)
    if peak_hz is None:
        result['error'] = 'nothing to compare'
        return result
    result.update(peak_hz=peak_hz, db=db, present=db >= PRESENT_DB)
    return result


def at_line(result):
    return (result['present'] and result['peak_hz'] is not None
            and abs(result['peak_hz'] - LINE_HZ) <= TOLERANCE_HZ)


def verdict(results):
    """(word, reason). The word is YES, NO, UNCLEAR or NO DATA."""
    good = [r for r in results if r['error'] is None]
    rounds = [r for r in good if r['round']]
    others = [r for r in good if not r['round']]
    hit_round = sum(1 for r in rounds if at_line(r))
    hit_other = sum(1 for r in others if at_line(r))
    if not rounds:
        return 'NO DATA', 'no round-speed run gave usable samples'
    if hit_round == 0:
        return 'NO', ('none of %d round-speed runs has a tone at %.0f Hz'
                      % (len(rounds), LINE_HZ))
    if hit_round * 3 < len(rounds) * 2:
        return 'UNCLEAR', ('only %d of %d round-speed runs have the %.0f Hz '
                           'tone; run it again' % (hit_round, len(rounds),
                                                    LINE_HZ))
    if not others:
        return 'UNCLEAR', ('%d of %d round-speed runs have the tone, but no '
                           'other-speed run to compare' % (hit_round,
                                                           len(rounds)))
    if hit_other * 3 > len(others):
        return 'UNCLEAR', ('the %.0f Hz tone is there at %d of %d other '
                           'speeds too, so it does not follow the step '
                           'timing: something else (a fan, a panel) makes it'
                           % (LINE_HZ, hit_other, len(others)))
    return 'YES', ('%d of %d round-speed runs have a steady %.0f Hz tone and '
                   '%d of %d other-speed runs do not' % (
                       hit_round, len(rounds), LINE_HZ,
                       len(others) - hit_other, len(others)))


def describe(axis, speed, result):
    kind = 'round' if result['round'] else 'other'
    if result['error'] is not None:
        return 'Tone %s %.1f mm/s (%s): %s' % (axis, speed, kind,
                                               result['error'])
    return 'Tone %s %.1f mm/s (%s): peak %.1f Hz, %.1f dB over noise -> %s' % (
        axis, speed, kind, result['peak_hz'], result['db'],
        'TONE' if at_line(result) else
        ('peak, not at %.0f Hz' % LINE_HZ if result['present'] else 'none'))


class FFMotorTone:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.accel_chip = config.get('accel_chip', 'lis2dw')
        self.x_span = self._pair(config, 'x_span', (30., 230.))
        self.y_span = self._pair(config, 'y_span', (30., 230.))
        self.centre = self._pair(config, 'centre', (130., 130.))
        self.z = config.getfloat('z', 50., minval=5.)
        self.accel = config.getfloat('accel', 5000., above=0.)
        stepper = config.getsection('stepper_x')
        self.rotation_distance = stepper.getfloat('rotation_distance', 40.4)
        self.full_steps = stepper.getint('full_steps_per_rotation', 200)
        self.gcode = self.printer.lookup_object('gcode')
        self.gcode.register_command(
            'MOTOR_TONE_TEST', self.cmd_MOTOR_TONE_TEST,
            desc="Measure whether the X/Y motors make the 198 Hz tone "
                 "[AXIS=XY] [SPEEDS=50,51.3,...] [PASSES=2] [Z=50] [SAVE=0]")

    @staticmethod
    def _pair(config, name, default):
        value = config.getfloatlist(name, default, count=2)
        return (float(value[0]), float(value[1]))

    def _run(self, script):
        self.gcode.run_script_from_command(script)

    def _limits(self):
        toolhead = self.printer.lookup_object('toolhead')
        status = toolhead.get_status(self.printer.get_reactor().monotonic())
        return toolhead, status

    def _capture(self, toolhead, chip, run, save):
        """One run: returns (samples in the constant-speed window, rate)."""
        sx, sy = run['start']
        ex, ey = run['end']
        self._run("G1 X%.3f Y%.3f F%.0f" % (sx, sy, TRAVEL_SPEED * 60.))
        self._run("M400")
        client = chip.start_internal_client()
        toolhead.dwell(0.2)
        t_start = toolhead.get_last_move_time()
        self._run("G1 X%.3f Y%.3f F%.3f" % (ex, ey, run['speed'] * 60.))
        t_end = toolhead.get_last_move_time()
        toolhead.dwell(0.2)
        self._run("M400")
        client.finish_measurements()
        samples = client.get_samples()
        if save:
            client.write_to_file('/tmp/motor_tone_%s_%.1f_%d.csv' % (
                run['axis'], run['speed'], run['run']))
        w0, w1 = steady_window(t_start, t_end, run['speed'], self.accel)
        kept = [s for s in samples if w0 <= s[0] <= w1]
        if len(kept) < 2:
            return None, 0.
        rate = (len(kept) - 1) / (kept[-1][0] - kept[0][0])
        # As a numpy array straight away: 24 bytes a sample instead of a
        # namedtuple's ~180, on a printer with 100 MB free.
        import numpy as np
        return np.array([s[1:4] for s in kept], dtype=float), rate

    def cmd_MOTOR_TONE_TEST(self, gcmd):
        axes = gcmd.get('AXIS', 'XY').upper()
        if not axes or any(a not in 'XY' for a in axes):
            raise gcmd.error("AXIS must be X, Y or XY")
        axes = [a for a in 'XY' if a in axes]
        try:
            speeds = [float(v) for v in
                      gcmd.get('SPEEDS', ','.join(
                          '%g' % s for s in DEFAULT_SPEEDS)).split(',')
                      if v.strip()]
        except ValueError:
            raise gcmd.error("SPEEDS must be numbers, e.g. SPEEDS=50,51.3")
        passes = gcmd.get_int('PASSES', 2, minval=1, maxval=10)
        z = gcmd.get_float('Z', self.z, minval=5.)
        save = gcmd.get_int('SAVE', 0)
        toolhead, status = self._limits()
        try:
            runs = plan(axes, speeds, passes, self.x_span, self.y_span,
                        self.centre, self.accel, status['max_velocity'],
                        self.rotation_distance, self.full_steps)
        except ValueError as e:
            raise gcmd.error(str(e))
        lo = status['axis_minimum']
        hi = status['axis_maximum']
        for run in runs:
            for x, y in (run['start'], run['end']):
                if not (lo[0] <= x <= hi[0] and lo[1] <= y <= hi[1]):
                    raise gcmd.error("X%.0f Y%.0f is outside the machine"
                                     % (x, y))
        if z > hi[2] - 5.:
            raise gcmd.error("Z=%.0f is too close to the bottom" % (z,))
        chip = self.printer.lookup_object(self.accel_chip, None)
        if chip is None:
            raise gcmd.error("No [%s] accelerometer" % (self.accel_chip,))
        gcmd.respond_info(
            "Motor tone test: %d runs, X/Y at %s mm/s. The bed goes down to "
            "Z%.0f first, so the bed must be clear." % (
                len(runs), ', '.join('%g' % s for s in speeds), z))
        # Home and put a head on, like the input-shaper commands.
        self._run("_FF_SHAPER_PREP")
        toolhead, status = self._limits()
        old_accel = status['max_accel']
        old_ratio = status['minimum_cruise_ratio']
        self._run("SAVE_GCODE_STATE NAME=_ff_motor_tone")
        chunks = {}
        try:
            self._run("G90")
            if toolhead.get_position()[2] < z:
                self._run("G1 Z%.3f F600" % (z,))
            self._run("SET_VELOCITY_LIMIT ACCEL=%.3f MINIMUM_CRUISE_RATIO=0"
                      % (self.accel,))
            for run in runs:
                kept, rate = self._capture(toolhead, chip, run, save)
                chunks.setdefault((run['axis'], run['speed']), []).append(
                    (kept, rate))
        finally:
            self._run("SET_VELOCITY_LIMIT ACCEL=%.3f MINIMUM_CRUISE_RATIO=%.3f"
                      % (old_accel, old_ratio))
            self._run("RESTORE_GCODE_STATE NAME=_ff_motor_tone")
        results = []
        for axis in axes:
            for speed in speeds:
                got = [(a, r) for a, r in chunks.get((axis, speed), [])
                       if a is not None]
                rates = [r for _, r in got]
                arrays = [a for a, _ in got]
                if not arrays:
                    result = dict(round=is_round(speed), segments=0,
                                  peak_hz=None, db=None, present=False,
                                  error='no accelerometer samples')
                else:
                    result = analyse(arrays, sum(rates) / len(rates), speed,
                                     self.rotation_distance, self.full_steps)
                results.append(result)
                line = describe(axis, speed, result)
                logging.info(line)
                gcmd.respond_info(line)
        word, reason = verdict(results)
        line = "MOTOR TONE VERDICT: %s - %s" % (word, reason)
        logging.info(line)
        gcmd.respond_info(line)


def load_config(config):
    return FFMotorTone(config)
