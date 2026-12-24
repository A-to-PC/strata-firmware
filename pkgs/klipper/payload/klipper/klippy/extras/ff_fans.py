# Automatic chamber and mainboard fan control for the Creator 5 / 5 Pro.
#
# Jason's design (19/12/2026):
#   - Mainboard cooling fan (chamber_fan, PE11): 30% (40% was audible), 25%
#     at or under 45 C, even steps from 50 C up to 100% at 100 C (mainboard
#     chip temperature). Not driven by G-code. OFF while the chamber heater
#     has a target, as stock (23/12/2026).
#   - Chamber fans: the intake / heater fan (chamber_heat_fan, PD12) and the
#     filtered exhaust (chamber_cool_fan PE5 + chamber_loop_fan PB10) are only
#     active to hold the chamber at its set temperature, off otherwise. The set
#     temperature is the sliced file's chamber temperature (M141/M191); with no
#     chamber temperature set they hold 35 C.
#
# The fans keep their names and sections; this module takes them over at
# klippy:connect. SET_FAN_SPEED for a fan it owns (from a file's M106 P2/P3, a
# macro or a UI) is accepted and ignored, so nothing errors and nothing fights
# the controller. FF_FANS ENABLE=0 hands them back to G-code.
#
# On the Pro the intake fan used to be a [heater_fan] on chamber_heater. It is
# a [fan_generic] now (shutdown_speed 1.0, so an MCU shutdown still drives it to
# full) and this module carries heater_fan's own rule: while the heater has a
# target, or the chamber is above heater_temp, the intake runs at
# heater_fan_speed at least. Like heater_fan, the rule runs from a reactor
# timer, below G-code, so a pause, cancel or a dead client cannot strand a hot
# element behind a stopped fan.
#
# Copyright (C) 2026 A to PC
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging

INTAKE = 'chamber_heat_fan'
EXHAUST = ('chamber_cool_fan', 'chamber_loop_fan')
BOARD = 'chamber_fan'


def ramp(temp, start, band, min_speed):
    """min_speed at or below start, rising in a straight line to 1.0 at
    start + band."""
    if temp is None or temp <= start:
        return min_speed
    if band <= 0.:
        return 1.
    frac = (temp - start) / band
    return max(min_speed, min(1., min_speed + (1. - min_speed) * frac))


def board_step(temp, steps, current, hysteresis):
    """Which step-down the mainboard fan is on (its temperature), or None.
    Down: the lowest step the temperature is at or under. Back up: only once
    the temperature is `hysteresis` over the step it is on (Jason, 19/12/2026:
    the 1 C gap), so the fan does not flick between two speeds on the line."""
    if temp is None:
        return None
    new = None
    for at, _ in sorted(steps):
        if temp <= at:
            new = at
            break
    if current is not None and (new is None or new > current) \
            and temp < current + hysteresis:
        return current
    return new


def board_speed(temp, start, band, min_speed, steps, step=None):
    """The mainboard fan. Below the base it steps down (Jason, 19/12/2026:
    "under 45c 25%"): steps is a list of
    (temperature, speed) and `step` the one board_step() chose. Otherwise
    ramp(): min_speed up to start, then to full."""
    if step is not None:
        return dict(steps)[step]
    return ramp(temp, start, band, min_speed)


def parse_steps(text):
    """'45:0.35, 40:0.30' -> [(40.0, 0.3), (45.0, 0.35)]."""
    steps = []
    for item in (text or '').split(','):
        item = item.strip()
        if not item:
            continue
        at, speed = item.split(':')
        steps.append((float(at), float(speed)))
    return sorted(steps)


def chamber_setpoint(requested, heater_target, fallback):
    """What the chamber fans hold: the file's chamber temperature (M141/M191),
    else a heater target set some other way (Mainsail, the screen), else the
    fallback."""
    if requested and requested > 0.:
        return requested
    if heater_target and heater_target > 0.:
        return heater_target
    return fallback


def chamber_cooling(temp, setpoint, was_cooling, hysteresis):
    """Whether the chamber fans should be cooling. They start once the chamber
    is hysteresis/2 over the set point and stop once it is hysteresis/2 under
    it, so they do not chatter on and off around it."""
    if temp is None:
        return False
    half = hysteresis / 2.
    if was_cooling:
        return temp > setpoint - half
    return temp >= setpoint + half


def chamber_speeds(temp, setpoint, cooling, band, min_speed,
                   heater_target, heater_fan_speed, heater_temp):
    """(intake, exhaust) speeds. Cooling: both ramp from min_speed at the set
    point to full at set point + band. Not cooling: both off. The heater rule
    then raises the intake to heater_fan_speed while the heater has a target
    or the chamber is above heater_temp."""
    if cooling:
        exhaust = ramp(temp, setpoint, band, min_speed)
        intake = exhaust
    else:
        exhaust = intake = 0.
    if ((heater_target and heater_target > 0.)
            or (temp is not None and temp > heater_temp)):
        intake = max(intake, heater_fan_speed)
    return intake, exhaust


class FFFans:
    cmd_FF_FANS_help = ("Automatic chamber and mainboard fans: report, "
                        "ENABLE=0/1, CHAMBER_TARGET=<C>")

    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.interval = config.getfloat('interval', 2., above=0.)
        # Chamber
        self.chamber_fallback = config.getfloat('chamber_fallback', 35.)
        self.chamber_band = config.getfloat('chamber_band', 5., minval=0.)
        self.chamber_min_speed = config.getfloat(
            'chamber_min_speed', .3, minval=0., maxval=1.)
        self.chamber_hysteresis = config.getfloat(
            'chamber_hysteresis', 1., minval=0.)
        self.heater_fan_speed = config.getfloat(
            'heater_fan_speed', .9, minval=0., maxval=1.)
        self.heater_temp = config.getfloat('heater_temp', 50.)
        # Stock app: chamber_loop_fan 0.3 while the chamber heater has a
        # target (docs/notes/25, 47). Jason 23/12: "add loop fan at .3".
        self.heater_loop_speed = config.getfloat(
            'heater_loop_speed', .3, minval=0., maxval=1.)
        # Mainboard
        self.board_sensor_name = config.get(
            'board_sensor', 'temperature_sensor mainboard')
        self.board_min_speed = config.getfloat(
            'board_min_speed', .30, minval=0., maxval=1.)
        self.board_target = config.getfloat('board_target', 50.)
        self.board_band = config.getfloat('board_band', 50., minval=0.)
        try:
            self.board_steps = parse_steps(
                config.get('board_steps', '45:0.25'))
        except ValueError:
            raise config.error("ff_fans: board_steps must look like "
                               "'45:0.35, 40:0.30'")
        self.board_hysteresis = config.getfloat(
            'board_hysteresis', 1., minval=0.)
        self.board_step = None
        for _, speed in self.board_steps:
            if not 0. <= speed <= 1.:
                raise config.error("ff_fans: board_steps speeds are 0 to 1")

        self.enabled = config.getboolean('enabled', True)
        self.requested = 0.
        self.cooling = False
        self.fans = {}
        self.chamber = None
        self.heater = None
        self.board_sensor = None
        self.status = {}
        self.ignored_handlers = {}
        self.told = set()
        self.timer = None

        self.gcode = self.printer.lookup_object('gcode')
        self.gcode.register_command('FF_FANS', self.cmd_FF_FANS,
                                    desc=self.cmd_FF_FANS_help)
        self.printer.register_event_handler('klippy:connect',
                                            self._handle_connect)
        self.printer.register_event_handler('klippy:ready',
                                            self._handle_ready)

    # -- setup ----------------------------------------------------------
    def _handle_connect(self):
        for name in (INTAKE,) + EXHAUST + (BOARD,):
            obj = self.printer.lookup_object('fan_generic ' + name, None)
            if obj is None:
                raise self.printer.config_error(
                    "ff_fans needs [fan_generic %s]" % name)
            self.fans[name] = obj
        self.heater = self.printer.lookup_object(
            'heater_generic chamber_heater', None)
        self.chamber = self.heater or self.printer.lookup_object(
            'temperature_sensor chamber', None)
        self.board_sensor = self.printer.lookup_object(
            self.board_sensor_name, None)
        if self.enabled:
            self._take_over()

    def _handle_ready(self):
        self.timer = self.reactor.register_timer(
            self._update, self.reactor.monotonic() + .5)

    def _take_over(self):
        """Point SET_FAN_SPEED for every owned fan at a handler that ignores
        it, keeping the originals so ENABLE=0 can give them back."""
        mux = self.gcode.mux_commands.get('SET_FAN_SPEED')
        if mux is None:
            return
        values = mux[1]
        for name in self.fans:
            if name in values and name not in self.ignored_handlers:
                self.ignored_handlers[name] = values[name]
                values[name] = self._make_ignore(name)

    def _give_back(self):
        mux = self.gcode.mux_commands.get('SET_FAN_SPEED')
        if mux is not None:
            mux[1].update(self.ignored_handlers)
        self.ignored_handlers = {}

    def _make_ignore(self, name):
        def ignore(gcmd):
            if name not in self.told:
                self.told.add(name)
                gcmd.respond_info(
                    "%s is under automatic control (FF_FANS); SET_FAN_SPEED "
                    "for it is ignored. FF_FANS ENABLE=0 hands it back." % name)
            logging.info("ff_fans: ignored SET_FAN_SPEED FAN=%s %s",
                         name, gcmd.get_commandline())
        return ignore

    # -- control --------------------------------------------------------
    def _temp(self, obj, eventtime):
        if obj is None:
            return None
        try:
            return obj.get_status(eventtime).get('temperature')
        except Exception:
            logging.exception("ff_fans: reading %s", obj)
            return None

    def compute(self, eventtime):
        chamber_temp = self._temp(self.chamber, eventtime)
        heater_target = 0.
        if self.heater is not None:
            heater_target = self.heater.get_status(eventtime).get('target', 0.)
        setpoint = chamber_setpoint(self.requested, heater_target,
                                    self.chamber_fallback)
        self.cooling = chamber_cooling(chamber_temp, setpoint, self.cooling,
                                       self.chamber_hysteresis)
        intake, exhaust = chamber_speeds(
            chamber_temp, setpoint, self.cooling, self.chamber_band,
            self.chamber_min_speed, heater_target, self.heater_fan_speed,
            self.heater_temp if self.heater is not None else 1e9)
        loop = exhaust
        if self.heater is not None and heater_target and heater_target > 0.:
            loop = max(loop, self.heater_loop_speed)
        board_temp = self._temp(self.board_sensor, eventtime)
        self.board_step = board_step(board_temp, self.board_steps,
                                     self.board_step, self.board_hysteresis)
        board = board_speed(board_temp, self.board_target, self.board_band,
                            self.board_min_speed, self.board_steps,
                            self.board_step)
        # Stock keeps chamber_fan off while the chamber heats (virtual_sdcard:
        # M141/M191 S>0 forces "M106 P3 S0", "the chamber fan would fight
        # the heater"). Proven 23/12/2026: off, the chamber reached 50 C from
        # 31.5 C in 7 min 26 s; running, it gained half as much per minute.
        if self.heater is not None and heater_target and heater_target > 0.:
            board = 0.
        self.status = {
            'enabled': self.enabled, 'chamber_temp': chamber_temp,
            'chamber_setpoint': setpoint, 'cooling': self.cooling,
            'board_temp': board_temp, 'board_target': self.board_target,
            'intake': round(intake, 3), 'exhaust': round(exhaust, 3),
            'loop': round(loop, 3), 'board': round(board, 3)}
        return intake, exhaust, loop, board

    def _set(self, name, speed):
        fan = self.fans[name].fan
        if abs(fan.last_req_value - speed) > .001:
            fan.set_speed(speed)

    def _update(self, eventtime):
        if not self.enabled or self.printer.is_shutdown():
            return eventtime + self.interval
        try:
            intake, exhaust, loop, board = self.compute(eventtime)
            self._set(INTAKE, intake)
            for name in EXHAUST:
                self._set(name, loop if name == 'chamber_loop_fan'
                          else exhaust)
            self._set(BOARD, board)
        except Exception:
            logging.exception("ff_fans: update")
        return eventtime + self.interval

    # -- G-code ---------------------------------------------------------
    def cmd_FF_FANS(self, gcmd):
        target = gcmd.get_float('CHAMBER_TARGET', None)
        if target is not None:
            self.requested = max(0., target)
        enable = gcmd.get_int('ENABLE', None, minval=0, maxval=1)
        if enable is not None and bool(enable) != self.enabled:
            self.enabled = bool(enable)
            if self.enabled:
                self._take_over()
            else:
                self._give_back()
                for name in self.fans:
                    self.fans[name].fan.set_speed(0.)
        if target is None and enable is None:
            self.compute(self.reactor.monotonic())
            s = self.status
            gcmd.respond_info(
                "ff_fans %s: chamber %s C (holds %.1f, %s), intake %.0f%%, "
                "exhaust %.0f%%; mainboard %s C (target %.1f), fan %.0f%%" % (
                    'on' if self.enabled else 'OFF',
                    _fmt(s['chamber_temp']), s['chamber_setpoint'],
                    'cooling' if s['cooling'] else 'idle',
                    s['intake'] * 100., s['exhaust'] * 100.,
                    _fmt(s['board_temp']), s['board_target'],
                    s['board'] * 100.))

    def get_status(self, eventtime):
        return dict(self.status, enabled=self.enabled,
                    chamber_requested=self.requested)


def _fmt(t):
    return '?' if t is None else '%.1f' % t


def load_config(config):
    return FFFans(config)
