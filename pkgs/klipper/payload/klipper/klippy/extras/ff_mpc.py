# Model-based heater control (MPC) for the Creator 5 / 5 Pro.
#
# Jason (22/12/2026): "our own". Each heater gets a small heat model:
#
#   block:   C * dTb/dt = P - k(fan) * (Tb - Ta) - filament heat
#   sensor:  dTs/dt     = r * (Tb - Ts)
#
# C is the heater block's heat capacity (J/K), k the heat it loses to the air
# per degree (W/K, more with the part fan on), r how quickly the thermistor
# follows the block (1/s). Ta is the air round it: the chamber sensor plus the
# offset measured at calibration. Every temperature reading corrects the model
# (observer), then the heater gets the power that brings the block to the
# target in target_reach_time, plus what the block is losing right now to the
# air and to the filament going through it. A small, slow trim takes up what
# the model gets wrong.
#
# [ff_mpc <heater>] sections, one per heater (extruder..extruder3,
# heater_bed). heaters.py is not changed: the control is swapped with
# Heater.set_control() at klippy:connect, and only for a heater that has been
# calibrated. Until then the heater keeps the PID it has.
#
# FF_MPC_CALIBRATE HEATER=<name> [TARGET=<C>] measures C, r and k on the
# printer (MPC_CALIBRATE_TOOL in ff-mpc.cfg parks a head over the purge chute
# first). The results are put live and stored for SAVE_CONFIG.
#
# heater_power is the heater's real wattage. FlashForge publishes none; the
# shipped values (50 W hotends, 300 W bed) are placeholders. A wrong figure
# scales C and k by the same ratio, so holding temperature is not affected;
# only the filament feed-forward (real watts) is off by that ratio.
#
# Copyright (C) 2026 A to PC
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging
import math

CALIBRATED_KEYS = ('block_heat_capacity', 'sensor_responsiveness',
                   'ambient_transfer')


def parse_list(text):
    """'0.1, 0.2,0.3' -> [0.1, 0.2, 0.3]."""
    out = []
    for item in (text or '').split(','):
        item = item.strip()
        if item:
            out.append(float(item))
    return out


def fan_transfer(base, by_fan, fan_speed):
    """Heat loss per degree (W/K) at this part-fan speed. by_fan holds the
    loss measured at evenly spaced fan speeds (0 .. 100%); in between it is
    the straight line between the two nearest. No list: base."""
    if not by_fan:
        return base
    if len(by_fan) == 1:
        return by_fan[0]
    s = max(0., min(1., fan_speed or 0.)) * (len(by_fan) - 1)
    i = min(int(s), len(by_fan) - 2)
    frac = s - i
    return by_fan[i] + (by_fan[i + 1] - by_fan[i]) * frac


def filament_watts(flow_mm3, density, heat_capacity, block_temp, fil_temp):
    """Power taken by filament flowing through the block: flow (mm3/s) ->
    cm3/s x g/cm3 x J/gK x the rise from fil_temp to block_temp."""
    if flow_mm3 <= 0.:
        return 0.
    return (flow_mm3 / 1000.) * density * heat_capacity * max(
        0., block_temp - fil_temp)


class Model:
    """The heat model and the power it asks for. Pure arithmetic, no klippy,
    so the tests drive it directly."""

    def __init__(self, heater_power, max_power, C, r, k, by_fan=None,
                 reach_time=2., observer_gain=.5, trim_gain=.002,
                 trim_limit=.1, trim_band=3., density=1.2,
                 heat_capacity=1.8):
        self.heater_power = heater_power
        self.max_power = max_power
        self.C, self.r, self.k = C, r, k
        self.by_fan = list(by_fan or [])
        self.reach_time = reach_time
        self.observer_gain = observer_gain
        self.trim_gain = trim_gain
        self.trim_limit = trim_limit
        self.trim_band = trim_band
        self.density = density
        self.heat_capacity = heat_capacity
        self.block = self.sensor = None
        self.trim = 0.
        self.last_time = None
        self.last_watts = 0.
        self.loss_air = self.loss_filament = 0.
        self.last_duty = 0.

    def reset(self, temp):
        self.block = self.sensor = temp
        self.last_time = None

    def update(self, read_time, temp, target, ambient, fan_speed=0.,
               flow_mm3=0.):
        """One temperature reading in, the heater duty (0..max_power) out."""
        if self.block is None:
            self.reset(temp)
        dt = .3 if self.last_time is None else read_time - self.last_time
        if dt <= 0. or dt > 2.:
            dt = .3
        self.last_time = read_time
        k = fan_transfer(self.k, self.by_fan, fan_speed)
        # Predict: the power given last time, less what was lost. The trim
        # stands for loss the model is missing, so it counts as lost here;
        # left out, the model would see the trim as heat and cancel it.
        lost = k * (self.block - ambient) + filament_watts(
            flow_mm3, self.density, self.heat_capacity, self.block,
            ambient) + self.trim
        self.block += (self.last_watts - lost) * dt / self.C
        self.sensor += (self.block - self.sensor) * (
            1. - math.exp(-self.r * dt))
        # Correct: pull the model toward the reading.
        fix = (temp - self.sensor) * (1. - math.exp(-self.observer_gain * dt))
        self.block += fix
        self.sensor += fix
        if target <= 0.:
            self.last_watts = self.last_duty = 0.
            self.loss_air = self.loss_filament = 0.
            return 0.
        # Ask: bring the block to target in reach_time, plus the losses.
        self.loss_air = k * (self.block - ambient)
        self.loss_filament = filament_watts(
            flow_mm3, self.density, self.heat_capacity, self.block, ambient)
        want = ((target - self.block) * self.C / self.reach_time
                + self.loss_air + self.loss_filament + self.trim)
        top = self.max_power * self.heater_power
        watts = max(0., min(top, want))
        # Trim: only near the target and only while not saturated, so it
        # never winds up during a heat-up.
        err = target - temp
        if abs(err) < self.trim_band and 0. < want < top:
            limit = self.trim_limit * self.heater_power
            self.trim = max(-limit, min(limit, self.trim + self.trim_gain
                                        * self.heater_power * err * dt))
        self.last_watts = watts
        self.last_duty = watts / self.heater_power
        return self.last_duty


# --------------------------------------------------------------------------
# Calibration arithmetic (pure)


def decimate(samples, most):
    """At most `most` evenly picked samples, first and last kept."""
    if len(samples) <= most:
        return list(samples)
    step = (len(samples) - 1) / float(most - 1)
    return [samples[int(round(i * step))] for i in range(most)]


def heatup_error(samples, watts, C, r, k, ambient):
    """Sum of squared differences between the readings of a full-power
    heat-up and the model's sensor run over the same times."""
    block = sensor = samples[0][1]
    err = 0.
    for i in range(1, len(samples)):
        dt = samples[i][0] - samples[i - 1][0]
        block += (watts - k * (block - ambient)) * dt / C
        sensor += (block - sensor) * (1. - math.exp(-r * dt))
        d = sensor - samples[i][1]
        err += d * d
    return err


def steepest_rise(samples, span=5):
    """Fastest rise in the readings (K/s), over `span` sample steps."""
    best = 0.
    for i in range(span, len(samples)):
        dt = samples[i][0] - samples[i - span][0]
        if dt > 0.:
            best = max(best, (samples[i][1] - samples[i - span][1]) / dt)
    return best


def _logspace(lo, hi, n):
    a, b = math.log(lo), math.log(hi)
    return [math.exp(a + (b - a) * i / (n - 1)) for i in range(n)]


def fit_heatup(samples, watts, k, ambient, pause=None, grid=15, rounds=3):
    """Find C and r so the model's heat-up matches the readings best.
    Searches a grid of C and r, then a finer grid round the best point,
    `rounds` times. `pause` is called after each row (the printer gives the
    reactor a turn there). Returns (C, r, rms error in K)."""
    samples = decimate(samples, 300)
    rise = steepest_rise(samples)
    if rise <= 0.:
        raise ValueError("the temperature did not rise")
    C0 = watts / rise
    c_lo, c_hi = C0 * .5, C0 * 3.
    r_lo, r_hi = .01, 10.
    best = (None, None, float('inf'))
    for _ in range(rounds):
        for C in _logspace(c_lo, c_hi, grid):
            for r in _logspace(r_lo, r_hi, grid):
                e = heatup_error(samples, watts, C, r, k, ambient)
                if e < best[2]:
                    best = (C, r, e)
            if pause is not None:
                pause()
        C, r = best[0], best[1]
        cs = (c_hi / c_lo) ** (1. / (grid - 1))
        rs = (r_hi / r_lo) ** (1. / (grid - 1))
        c_lo, c_hi = C / cs ** 2, C * cs ** 2
        r_lo, r_hi = r / rs ** 2, r * rs ** 2
    return best[0], best[1], math.sqrt(best[2] / max(1, len(samples) - 1))


def steady(samples, window, spread):
    """True once the last `window` seconds of (time, temp) readings stay
    inside `spread` K."""
    if not samples or samples[-1][0] - samples[0][0] < window:
        return False
    end = samples[-1][0]
    temps = [t for (at, t) in samples if at >= end - window]
    return max(temps) - min(temps) <= spread


def average_duty(samples, window):
    """Mean duty over the last `window` seconds of (time, temp, duty)."""
    end = samples[-1][0]
    duties = [d for (at, _t, d) in samples if at >= end - window]
    return sum(duties) / len(duties)


# --------------------------------------------------------------------------
# The klippy side


class _FullPower:
    """Calibration control: a fixed duty, every reading logged."""

    def __init__(self, heater, duty):
        self.heater, self.duty = heater, duty
        self.log = []

    def temperature_update(self, read_time, temp, target_temp):
        self.log.append((read_time, temp))
        self.heater.set_pwm(read_time, self.duty if target_temp > 0. else 0.)

    def check_busy(self, eventtime, smoothed_temp, target_temp):
        return True


class _Recorder:
    """Calibration control: the heater's own control holds the target, every
    reading and the duty it gave logged."""

    def __init__(self, heater, inner):
        self.heater, self.inner = heater, inner
        self.log = []

    def temperature_update(self, read_time, temp, target_temp):
        self.inner.temperature_update(read_time, temp, target_temp)
        self.log.append((read_time, temp, self.heater.last_pwm_value))

    def check_busy(self, eventtime, smoothed_temp, target_temp):
        return self.inner.check_busy(eventtime, smoothed_temp, target_temp)


class MpcControl:
    """What Heater.control calls. Runs on the heater's (serial) thread; the
    flow, fan speed and air temperature it needs are read on the reactor
    thread after each reading and used on the next."""

    def __init__(self, owner, model):
        self.owner, self.model = owner, model
        self.heater = owner.heater
        self.flow = self.fan_speed = 0.
        self.ambient = None

    def temperature_update(self, read_time, temp, target_temp):
        ambient = self.ambient if self.ambient is not None else temp
        if target_temp <= 0. and self.ambient is None:
            self.model.reset(temp)
        duty = self.model.update(read_time, temp, target_temp, ambient,
                                 self.fan_speed, self.flow)
        self.heater.set_pwm(read_time, duty)
        self.owner.reactor.register_async_callback(
            lambda e, rt=read_time: self.owner.refresh(self, rt))

    def check_busy(self, eventtime, smoothed_temp, target_temp):
        return abs(target_temp - smoothed_temp) > self.owner.settle_delta


class FFMpc:
    cmd_FF_MPC_help = ("Model heater control: report, ENABLE=0/1, "
                       "FILAMENT_DENSITY=, FILAMENT_HEAT_CAPACITY=")
    cmd_FF_MPC_CALIBRATE_help = ("Measure the heat model of a heater: "
                                 "HEATER=<name> [TARGET=<C>]")

    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.name = config.get_name().split()[-1]
        self.section = config.get_name()
        self.heater_power = config.getfloat('heater_power', above=0.)
        self.enabled = config.getboolean('enabled', True)
        self.reach_time = config.getfloat('target_reach_time', 2., above=0.)
        self.observer_gain = config.getfloat('observer_gain', .5, above=0.)
        self.trim_gain = config.getfloat('trim_gain', .002, minval=0.)
        self.trim_limit = config.getfloat('trim_limit', .1, minval=0.,
                                          maxval=1.)
        self.settle_delta = config.getfloat('settle_delta', 2., above=0.)
        self.density = config.getfloat('filament_density', 1.2, above=0.)
        self.heat_capacity = config.getfloat('filament_heat_capacity', 1.8,
                                             above=0.)
        self.ambient_name = config.get('ambient_sensor', None)
        self.ambient_default = config.getfloat('ambient_temp', 25.)
        self.fan_name = config.get('cooling_fan', None)
        self.C = config.getfloat('block_heat_capacity', None, above=0.)
        self.r = config.getfloat('sensor_responsiveness', None, above=0.)
        self.k = config.getfloat('ambient_transfer', None, minval=0.)
        try:
            self.by_fan = parse_list(config.get('fan_ambient_transfer', ''))
        except ValueError:
            raise config.error("%s: fan_ambient_transfer must look like "
                               "'0.05, 0.08, 0.10'" % self.section)
        self.ambient_offset = config.getfloat('ambient_offset', 0.)
        self.heater = self.original = self.control = None
        self.ambient_obj = self.fan_obj = self.extruder = None
        self.toolhead = None
        self.gcode = self.printer.lookup_object('gcode')
        self.gcode.register_mux_command(
            'FF_MPC', 'HEATER', self.name, self.cmd_FF_MPC,
            desc=self.cmd_FF_MPC_help)
        self.gcode.register_mux_command(
            'FF_MPC_CALIBRATE', 'HEATER', self.name, self.cmd_FF_MPC_CALIBRATE,
            desc=self.cmd_FF_MPC_CALIBRATE_help)
        self.printer.register_event_handler('klippy:connect',
                                            self._handle_connect)

    # -- setup ----------------------------------------------------------
    def calibrated(self):
        return None not in (self.C, self.r, self.k)

    def _handle_connect(self):
        pheaters = self.printer.lookup_object('heaters')
        try:
            self.heater = pheaters.lookup_heater(self.name)
        except self.printer.config_error:
            raise self.printer.config_error(
                "[%s]: no heater called %s" % (self.section, self.name))
        self.original = self.heater.control
        if self.ambient_name:
            self.ambient_obj = self.printer.lookup_object(self.ambient_name,
                                                          None)
        if self.fan_name:
            self.fan_obj = self.printer.lookup_object(self.fan_name, None)
            if self.fan_obj is None:
                raise self.printer.config_error(
                    "[%s]: no %s" % (self.section, self.fan_name))
        for i in range(8):
            ext = self.printer.lookup_object(
                'extruder' if i == 0 else 'extruder%d' % i, None)
            if ext is not None and hasattr(ext, 'get_heater') \
                    and ext.get_heater() is self.heater:
                self.extruder = ext
        self.toolhead = self.printer.lookup_object('toolhead', None)
        if self.enabled and self.calibrated():
            self._activate()

    def _make_model(self):
        return Model(self.heater_power, self.heater.get_max_power(),
                     self.C, self.r, self.k, self.by_fan,
                     reach_time=self.reach_time,
                     observer_gain=self.observer_gain,
                     trim_gain=self.trim_gain, trim_limit=self.trim_limit,
                     density=self.density, heat_capacity=self.heat_capacity)

    def _activate(self):
        self.control = MpcControl(self, self._make_model())
        self.refresh(self.control, None)
        self.heater.set_control(self.control)

    def _deactivate(self):
        self.heater.set_control(self.original)
        self.control = None

    def active(self):
        return (self.control is not None
                and self.heater.control is self.control)

    # -- reactor-side readings -------------------------------------------
    def air_temp(self, eventtime):
        if self.ambient_obj is not None:
            try:
                t = self.ambient_obj.get_status(eventtime).get('temperature')
            except Exception:
                logging.exception("ff_mpc %s: reading %s", self.name,
                                  self.ambient_name)
                t = None
            if t:
                return t + self.ambient_offset
        return self.ambient_default + self.ambient_offset

    def refresh(self, control, read_time):
        eventtime = self.reactor.monotonic()
        control.ambient = self.air_temp(eventtime)
        if self.fan_obj is not None:
            control.fan_speed = self.fan_obj.get_status(eventtime).get(
                'speed', 0.)
        control.flow = 0.
        if read_time is None or self.extruder is None:
            return
        try:
            if self.toolhead.get_extruder() is not self.extruder:
                return
            dt = self.heater.get_pwm_delay()
            moved = (self.extruder.find_past_position(read_time + dt)
                     - self.extruder.find_past_position(read_time))
            control.flow = max(0., moved / dt) * self.extruder.filament_area
        except Exception:
            logging.exception("ff_mpc %s: reading the extruder", self.name)

    # -- G-code ---------------------------------------------------------
    def cmd_FF_MPC(self, gcmd):
        density = gcmd.get_float('FILAMENT_DENSITY', None, above=0.)
        cap = gcmd.get_float('FILAMENT_HEAT_CAPACITY', None, above=0.)
        if density is not None:
            self.density = density
        if cap is not None:
            self.heat_capacity = cap
        if self.control is not None:
            self.control.model.density = self.density
            self.control.model.heat_capacity = self.heat_capacity
        enable = gcmd.get_int('ENABLE', None, minval=0, maxval=1)
        if enable is not None:
            if self.heater.target_temp > 0.:
                raise gcmd.error("%s is heating (target %.0f C); switch it "
                                 "off first" % (self.name,
                                                self.heater.target_temp))
            self.enabled = bool(enable)
            if self.enabled:
                if not self.calibrated():
                    raise gcmd.error("%s is not calibrated: run "
                                     "FF_MPC_CALIBRATE HEATER=%s"
                                     % (self.name, self.name))
                self._activate()
            elif self.active():
                self._deactivate()
        gcmd.respond_info(self.report())

    def report(self):
        if not self.calibrated():
            return ("ff_mpc %s: not calibrated, the heater uses its PID "
                    "(FF_MPC_CALIBRATE HEATER=%s)" % (self.name, self.name))
        line = ("ff_mpc %s: %s; heater %.0f W, block %.3g J/K, sensor %.3g "
                "1/s, air loss %.3g W/K" % (
                    self.name, 'ON' if self.active() else 'off (PID)',
                    self.heater_power, self.C, self.r, self.k))
        if self.by_fan:
            line += " (fan %s)" % ", ".join("%.3g" % v for v in self.by_fan)
        if self.active():
            m = self.control.model
            line += ("; now %.0f W (air %.1f W, filament %.1f W, trim %.1f W)"
                     % (m.last_watts, m.loss_air, m.loss_filament, m.trim))
        return line

    def get_status(self, eventtime):
        s = {'calibrated': self.calibrated(), 'active': self.active(),
             'heater_power': self.heater_power}
        if self.active():
            m = self.control.model
            s.update({'block_temp': m.block, 'sensor_temp': m.sensor,
                      'ambient': self.control.ambient,
                      'watts': m.last_watts, 'loss_air': m.loss_air,
                      'loss_filament': m.loss_filament, 'trim': m.trim})
        return s

    # -- calibration ----------------------------------------------------
    def _wait(self, gcmd, until, timeout, what):
        start = self.reactor.monotonic()
        now = start
        while not until():
            if self.printer.is_shutdown():
                raise gcmd.error("%s: printer shut down" % what)
            if now - start > timeout:
                raise gcmd.error("%s: gave up after %.0f s" % (what, timeout))
            now = self.reactor.pause(now + .3)

    def _set_fan(self, speed):
        if self.fan_obj is not None:
            self.fan_obj.fan.set_speed(speed)

    def cmd_FF_MPC_CALIBRATE(self, gcmd):
        # A print, not idle_timeout: idle_timeout says 'Printing' whenever
        # gcode is running, which inside MPC_CALIBRATE_TOOL is always.
        stats = self.printer.lookup_object('print_stats', None)
        if stats is not None:
            state = stats.get_status(self.reactor.monotonic()).get('state')
            if state in ('printing', 'paused'):
                raise gcmd.error("FF_MPC_CALIBRATE: a print is running")
        default = 70. if self.name == 'heater_bed' else 210.
        target = gcmd.get_float('TARGET', default, minval=40.)
        fans = gcmd.get('FAN_SPEEDS', '0, 0.5, 1' if self.fan_obj else '0')
        try:
            fan_speeds = parse_list(fans)
        except ValueError:
            raise gcmd.error("FAN_SPEEDS must look like '0, 0.5, 1'")
        heater = self.heater
        was = heater.control if heater.control is not self.original \
            else self.original
        try:
            result = self._calibrate(gcmd, target, fan_speeds)
        finally:
            heater.set_control(was)
            heater.set_temp(0.)
            self._set_fan(0.)
        self.C, self.r, self.k = result['C'], result['r'], result['k']
        self.by_fan = result['by_fan']
        self.ambient_offset = result['ambient_offset']
        configfile = self.printer.lookup_object('configfile')
        configfile.set(self.section, 'block_heat_capacity',
                       '%.6g' % self.C)
        configfile.set(self.section, 'sensor_responsiveness',
                       '%.6g' % self.r)
        configfile.set(self.section, 'ambient_transfer', '%.6g' % self.k)
        if len(self.by_fan) > 1:
            configfile.set(self.section, 'fan_ambient_transfer',
                           ', '.join('%.6g' % v for v in self.by_fan))
        configfile.set(self.section, 'ambient_offset',
                       '%.2f' % self.ambient_offset)
        if self.enabled:
            self._activate()
        gcmd.respond_info(
            "ff_mpc %s calibrated at %.0f C (heater_power %.0f W): block "
            "%.4g J/K, sensor %.4g 1/s, air loss %.4g W/K%s, air offset "
            "%+.1f C, model fit %.2f C rms. %s. SAVE_CONFIG keeps it." % (
                self.name, target, self.heater_power, self.C, self.r, self.k,
                (" (fan " + ", ".join("%.4g" % v for v in self.by_fan) + ")")
                if len(self.by_fan) > 1 else "", self.ambient_offset,
                result['rms'],
                "Now in use" if self.active() else "Not switched on"))

    def _calibrate(self, gcmd, target, fan_speeds):
        heater = self.heater
        heater.set_temp(0.)
        self._set_fan(0.)
        # 1. Settled: off and changing less than 1 C in 30 s.
        gcmd.respond_info("ff_mpc %s: waiting for the heater to settle"
                          % self.name)
        settle = []

        def settled():
            now = self.reactor.monotonic()
            settle.append((now, heater.get_temp(now)[0]))
            while settle and settle[0][0] < now - 40.:
                settle.pop(0)
            return steady(settle, 30., 1.)
        self._wait(gcmd, settled, 1800., "settling")
        now = self.reactor.monotonic()
        start_temp = heater.get_temp(now)[0]
        air = self.air_temp(now) - self.ambient_offset
        offset = start_temp - air if self.ambient_obj is not None else 0.
        # 2. Full power to the target, every reading logged.
        gcmd.respond_info("ff_mpc %s: heating at full power to %.0f C "
                          "(from %.1f C)" % (self.name, target, start_temp))
        full = _FullPower(heater, heater.get_max_power())
        heater.set_control(full)
        heater.set_temp(target)
        self._wait(gcmd, lambda: bool(full.log) and full.log[-1][1] >= target,
                   1800., "heat-up")
        heatup = list(full.log)
        # 3. Held at the target by the heater's own control, at each fan
        #    speed: the duty it needs = the heat lost.
        rec = _Recorder(heater, self.original)
        heater.set_control(rec)
        heater.set_temp(target)
        by_fan = []
        for speed in fan_speeds:
            self._set_fan(speed)
            gcmd.respond_info("ff_mpc %s: holding %.0f C, part fan %.0f%%"
                              % (self.name, target, speed * 100.))
            mark = len(rec.log)

            def held():
                log = [(t, temp) for (t, temp, _d) in rec.log[mark:]]
                return steady(log, 40., 1.5)
            self._wait(gcmd, held, 900., "holding %.0f%%" % (speed * 100.))
            end = rec.log[-1][0]
            window = [s for s in rec.log if s[0] >= end - 40.]
            temp = sum(s[1] for s in window) / len(window)
            watts = average_duty(window, 40.) * self.heater_power
            by_fan.append(watts / max(1., temp - start_temp))
        heater.set_temp(0.)
        self._set_fan(0.)
        k = by_fan[0]
        # 4. C and r: the model's heat-up fitted to the readings.
        gcmd.respond_info("ff_mpc %s: fitting the model" % self.name)
        watts = heater.get_max_power() * self.heater_power
        C, r, rms = fit_heatup(
            heatup, watts, k, start_temp,
            pause=lambda: self.reactor.pause(self.reactor.monotonic() + .01))
        logging.info("ff_mpc %s: start %.2f air %.2f heat-up %d readings, "
                     "C %.5g r %.5g k %s rms %.3f", self.name, start_temp,
                     air, len(heatup), C, r, by_fan, rms)
        return {'C': C, 'r': r, 'k': k,
                'by_fan': by_fan if len(by_fan) > 1 else [],
                'ambient_offset': offset, 'rms': rms}


def load_config_prefix(config):
    return FFMpc(config)
