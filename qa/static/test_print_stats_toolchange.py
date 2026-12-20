"""Our Klipper fork: print time and filament used across tool changes.

Found 20/12/2026 on a 4-head print (mason trophy): Fluidd showed a 96 h
estimate and only 6 min of print time 46 min in. Klipper's print_stats adds
up changes in the toolhead's E position, but ACTIVATE_EXTRUDER sets that
position to the NEW head's own last E. Each tool change subtracted the old
head's filament (measured live: 616.32 -> 184.15 mm at a change to T3), and
while the total sat at or under zero, print_stats counted the time as "not
started yet", so print_duration lost 2565.7 s.

Upstream Klipper fixed this in 2dd73d043 ("print_stats: Fix for filament
statistics bug in print_stats.py for toolchangers", #6946): print_stats takes
the new head's position when the extruder changes. Our fork took that commit.
These tests run the pinned print_stats.py itself, with the event name read
from the pinned extruder.py.
"""

import importlib.util
import re

import pytest

from lib.klipper_pin import pinned_file

pytestmark = pytest.mark.static

PRINT_STATS = pinned_file("extras/print_stats.py")
EXTRUDER = pinned_file("kinematics/extruder.py")
if PRINT_STATS is None or EXTRUDER is None:
    pytest.skip("pinned klipper tarball not fetched (make vendor)",
                allow_module_level=True)


def _activate_event():
    """The event the real ACTIVATE_EXTRUDER sends after switching heads."""
    src = EXTRUDER.read_text()
    body = src[src.index("def cmd_ACTIVATE_EXTRUDER"):]
    body = body[:body.index("\nclass ")]
    assert "toolhead.set_extruder(self, self.last_position)" in body
    return re.search(r'send_event\("([^"]+)"\)', body).group(1)


class _Pos:
    def __init__(self, e):
        self.e = e


class _GcodeMove:
    """The parts of gcode_move print_stats reads: the toolhead-side E."""
    def __init__(self):
        self.e = 0.

    def get_status(self, eventtime=None):
        return {'position': _Pos(self.e), 'extrude_factor': 1.}


class _Reactor:
    def __init__(self):
        self.now = 1000.

    def monotonic(self):
        return self.now


class _Printer:
    def __init__(self):
        self.gm = _GcodeMove()
        self.reactor = _Reactor()
        self.handlers = {}

    def load_object(self, config, name):
        assert name == 'gcode_move'
        return self.gm

    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name):
        class _Gcode:
            def register_command(self, *a, **k):
                pass
        return _Gcode()

    def register_event_handler(self, event, cb):
        self.handlers.setdefault(event, []).append(cb)

    def send_event(self, event):
        for cb in self.handlers.get(event, []):
            cb()


class _Config:
    def __init__(self, printer):
        self.printer = printer

    def get_printer(self):
        return self.printer


def _stats():
    spec = importlib.util.spec_from_file_location("ps_pinned", PRINT_STATS)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    printer = _Printer()
    return printer, mod.load_config(_Config(printer))


def _switch(printer, new_head_e):
    """What ACTIVATE_EXTRUDER does: E becomes the new head's own, then the
    event goes out."""
    printer.gm.e = new_head_e
    printer.send_event(_activate_event())


def test_filament_used_keeps_adding_across_tool_changes():
    printer, ps = _stats()
    ps.note_start()
    printer.gm.e = 616.32                      # T1 prints
    ps.get_status(printer.reactor.monotonic())
    _switch(printer, 184.15)                   # T3 picked up (live numbers)
    printer.gm.e = 190.0                       # T3 prints 5.85 mm
    s = ps.get_status(printer.reactor.monotonic())
    assert s['filament_used'] == pytest.approx(616.32 + 5.85)


def test_a_fresh_head_does_not_restart_the_print_clock():
    # The trophy: heads that have not printed yet start at E 0 and park with
    # a 3 mm retraction, so the old count went under zero and print_duration
    # stopped until the total came back up.
    printer, ps = _stats()
    ps.note_start()
    printer.reactor.now += 60
    printer.gm.e = 40.0                        # T0 prints 40 mm in a minute
    ps.get_status(printer.reactor.monotonic())
    printer.gm.e = 37.0                        # park retraction
    ps.get_status(printer.reactor.monotonic())
    _switch(printer, -3.0)                     # T1, never used, parked -3
    printer.reactor.now += 300                 # Moonraker polls as T1 heats
    ps.get_status(printer.reactor.monotonic())
    printer.reactor.now += 300                 # ten minutes on T1 in all
    printer.gm.e = 25.0
    s = ps.get_status(printer.reactor.monotonic())
    assert s['filament_used'] == pytest.approx(37.0 + 28.0)
    assert s['print_duration'] == pytest.approx(s['total_duration'])
    assert s['total_duration'] == pytest.approx(660.0)
