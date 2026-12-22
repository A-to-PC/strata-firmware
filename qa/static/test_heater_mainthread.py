"""Our Klipper fork: no heater is switched off by the stats timer.

Found 22/12/2026 in the PID baseline log before MPC: the bed and T0 both
read power 0 for ~1 s at the same instants every 6 s (4.1, 10.1, 16.1 s ...)
while 30-150 C below target. heaters.py forces a heater to 0 once read_time
passes verify_mainthread_time, a deadline MAX_MAINTHREAD_TIME (5 s) ahead
that only Heater.stats() renews. statistics.py calls the stats callbacks from
one timer, which FlashForge slowed from 1 s to 6 s to log less (fe5bbe068),
so every heater lost ~1 s in every 6.

These tests run the pinned heaters.py and statistics.py themselves: a heater
asked for full power every temperature report (0.3 s) for a minute must never
be forced off, and the Stats log line stays at FlashForge's one per 6 s.
"""

import importlib.util
import logging
import threading

import pytest

from lib.klipper_pin import pinned_file

pytestmark = pytest.mark.static

HEATERS = pinned_file("extras/heaters.py")
STATISTICS = pinned_file("extras/statistics.py")
if HEATERS is None or STATISTICS is None:
    pytest.skip("pinned klipper tarball not fetched (make vendor)",
                allow_module_level=True)


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Mcu:
    """The MCU's print clock = the host clock here (same as eventtime)."""
    def estimated_print_time(self, eventtime):
        return eventtime


class _Pwm:
    def __init__(self):
        self.sent = []

    def get_mcu(self):
        return _Mcu()

    def set_pwm(self, print_time, value):
        self.sent.append((print_time, value))


class _Printer:
    def __init__(self, objects):
        self.objects = objects

    def is_shutdown(self):
        return False

    def lookup_objects(self):
        return list(self.objects.items())

    def get_start_args(self):
        return {}

    def get_reactor(self):
        return _Reactor()

    def register_event_handler(self, name, cb):
        pass


class _Reactor:
    NOW = 0.

    def register_timer(self, cb, when=None):
        return cb

    def update_timer(self, timer, when):
        pass


def _heater(mod):
    """A real heaters.Heater with only what set_pwm and stats touch."""
    h = mod.Heater.__new__(mod.Heater)
    h.short_name = "heater_bed"
    h.printer = _Printer({})
    h.lock = threading.Lock()
    h.target_temp = 60.
    h.last_temp = 30.
    h.last_pwm_value = 0.
    h.next_pwm_time = 0.
    h.pwm_delay = .3
    h.verify_mainthread_time = -999.
    h.mcu_pwm = _Pwm()
    return h


class _Config:
    def __init__(self, printer):
        self.printer = printer

    def get_printer(self):
        return self.printer


def _run(seconds=60.):
    """Stats timer and 0.3 s temperature reports, in time order."""
    heaters = _load(HEATERS, "strata_test_heaters")
    statistics = _load(STATISTICS, "strata_test_statistics")
    heater = _heater(heaters)
    printer = _Printer({"heater_bed": heater})
    stats = statistics.PrinterStats(_Config(printer))
    stats.handle_ready()
    logged = []

    class _Log(logging.Handler):
        def emit(self, record):
            if record.getMessage().startswith("Stats "):
                logged.append(record)
    handler = _Log()
    root = logging.getLogger()
    level = root.level
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    try:
        next_stats, read_time, report_times = 0., 0., []
        while read_time < seconds:
            if next_stats <= read_time:
                next_stats = stats.generate_stats(next_stats)
                continue
            heater.set_pwm(read_time, 1.)
            report_times.append(read_time)
            read_time = round(read_time + .3, 6)
    finally:
        root.removeHandler(handler)
        root.setLevel(level)
    return heater, report_times, logged


def test_a_heater_at_full_power_is_never_switched_off():
    heater, _, _ = _run()
    offs = [t for t, v in heater.mcu_pwm.sent if v == 0.]
    assert offs == [], (
        "heater forced off %d times in 60 s, first at %.1f s (the stats "
        "timer renews the 5 s main-thread deadline too late)"
        % (len(offs), offs[0] - .3))


def test_the_heater_deadline_always_stays_ahead_of_the_reports():
    heaters = _load(HEATERS, "strata_test_heaters2")
    statistics = _load(STATISTICS, "strata_test_statistics2")
    heater = _heater(heaters)
    stats = statistics.PrinterStats(_Config(_Printer({"b": heater})))
    stats.handle_ready()
    t, gaps = 0., []
    while t < 60.:
        nxt = stats.generate_stats(t)
        gaps.append(nxt - t)
        t = nxt
    assert max(gaps) < heaters.MAX_MAINTHREAD_TIME - 1.


def test_the_stats_log_line_stays_one_per_six_seconds():
    _, _, logged = _run(60.)
    assert 9 <= len(logged) <= 11
