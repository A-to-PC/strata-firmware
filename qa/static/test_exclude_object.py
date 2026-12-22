"""Regression tests for the multi-extruder exclude-object transform.

Upstream stores the skipped-move offset by extruder, but stores the maxima
used for retraction compensation globally. The old code therefore turns the
final XY-only move below into +99 mm of physical E after T2 -> T0.
"""
import importlib.util
import os

import pytest

from lib.klipper_pin import pinned_file

pytestmark = pytest.mark.static

# The shipped file: a commit on our Klipper fork, read from the pinned tarball.
MODULE = pinned_file("extras/exclude_object.py")
if MODULE is None:
    pytest.skip("pinned klipper tarball not fetched (make vendor)",
                allow_module_level=True)
MODULE = str(MODULE)


def load_module():
    spec = importlib.util.spec_from_file_location(
        "strata_exclude_object", MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Extruder:
    def __init__(self, name):
        self.name = name

    def get_name(self):
        return self.name


class Toolhead:
    def __init__(self, name):
        self.extruder = Extruder(name)

    def get_extruder(self):
        return self.extruder

    def select(self, name):
        self.extruder = Extruder(name)


class Downstream:
    def __init__(self, position):
        self.position = list(position)
        self.moves = []

    def get_position(self):
        return list(self.position)

    def move(self, position, speed):
        self.position = list(position)
        self.moves.append((list(position), speed))


class Reactor:
    """A clock that moves only when told, recording every pause."""
    def __init__(self, per_call=0.):
        self.now = 1000.
        self.per_call = per_call      # time each monotonic() read "costs"
        self.pauses = []

    def monotonic(self):
        self.now += self.per_call
        return self.now

    def pause(self, waketime):
        self.pauses.append((self.now, waketime))
        self.now = max(self.now, waketime)
        return self.now


def build_transform(tool="extruder2", position=(0., 0., 0., 100.),
                    reactor=None):
    module = load_module()
    eo = module.ExcludeObject.__new__(module.ExcludeObject)
    eo.reactor = reactor or Reactor()
    eo._next_yield = 0.
    eo.toolhead = Toolhead(tool)
    eo.next_transform = Downstream(position)
    eo.xyz_offset = [0., 0., 0.]
    eo.physical_xyz = None
    eo.last_excluded_xyz = [0., 0., 0.]
    eo.e_states = {}
    eo.active_extruder = None
    eo.initial_extrusion_moves = 0
    eo.last_position = [0., 0., 0., 0.]
    eo.current_object = None
    eo.excluded_objects = ["BAD"]
    eo.pause_resume = eo.print_stats = eo.toolchanger = None
    eo.get_position()
    return eo


def select(eo, name, physical_e):
    eo.toolhead.select(name)
    eo.next_transform.position[3] = physical_e
    eo.get_position()


def test_tool_change_does_not_put_old_tools_e_history_on_xy_travel():
    eo = build_transform()

    # T2's E=100 must never enter T0's retraction calculation.
    select(eo, "extruder", 0.)
    eo.move([0., 0., 0., 1.], 20.)

    eo.current_object = "BAD"
    eo.move([10., 10., 0., 2.], 20.)       # suppressed
    assert eo.next_transform.position == [0., 0., 0., 1.]

    eo.current_object = None
    eo.move([20., 20., 0., 2.], 500.)      # XY-only exit travel

    assert eo.next_transform.position == [20., 20., 0., 1.]
    assert eo.e_states["extruder2"]["max_normal"] == 100.
    # The virtual E=2 travel becomes the new normal high-water mark for T0,
    # but its downstream E correctly remains 1. It must not affect T2.
    assert eo.e_states["extruder"]["max_normal"] == 2.


def test_each_tool_keeps_its_own_pending_retraction_adjustment():
    eo = build_transform(tool="extruder", position=(0., 0., 0., 10.))
    eo.move([0., 0., 0., 8.], 20.)         # T0 retracted by 2
    eo.current_object = "BAD"
    eo.move([5., 5., 0., 7.], 20.)         # skipped retract
    eo.move([6., 6., 0., 9.], 20.)         # skipped partial unretract

    # T1 may consume the shared spatial offset, but not T0's E correction.
    eo.current_object = None
    select(eo, "extruder1", 0.)
    eo.move([20., 20., 0., 0.], 100.)
    assert eo.next_transform.position[3] == 0.

    # Returning to T0 does not put its pending correction on an XY-only move.
    # It is retained until T0's own next E change.
    select(eo, "extruder", 8.)
    eo.move([21., 20., 0., 9.], 100.)
    assert eo.next_transform.position[3] == 8.
    assert eo.e_states["extruder"]["pending_adjustment"] == -1.
    assert eo.e_states["extruder1"]["pending_adjustment"] == 0.

    eo.move([21., 20., 0., 10.], 20.)
    assert eo.next_transform.position[3] == 10.
    assert eo.e_states["extruder"]["pending_adjustment"] == 0.


def test_first_tool_state_uses_its_real_negative_e_origin():
    eo = build_transform(tool="extruder", position=(0., 0., 0., -20.))
    state = eo.e_states["extruder"]
    assert state["last_normal"] == -20.
    assert state["max_normal"] == -20.
    assert state["last_excluded"] == -20.
    assert state["max_excluded"] == -20.


def test_single_extruder_retraction_compensation_is_preserved():
    eo = build_transform(tool="extruder", position=(0., 0., 0., 10.))
    eo.move([0., 0., 0., 8.], 20.)         # normal retract: 2 mm debt
    eo.current_object = "BAD"
    eo.move([5., 5., 0., 7.], 20.)         # suppressed retract
    eo.move([6., 6., 0., 9.], 20.)         # suppressed partial unretract

    eo.current_object = None
    eo.move([20., 20., 0., 9.], 100.)      # leaving object, XY only

    # Excluded debt is 1 mm and normal debt was 2 mm, so the -1 adjustment
    # combines with the skipped net +1 and virtual E9 maps to physical E9.
    assert eo.next_transform.position == [20., 20., 0., 9.]
    assert eo.e_states["extruder"]["pending_adjustment"] == 0.


def test_initial_five_extrusions_remain_one_global_grace_period():
    eo = build_transform(tool="extruder", position=(0., 0., 0., 0.))
    eo.initial_extrusion_moves = 5
    eo.current_object = "BAD"

    for e in range(1, 6):
        eo.move([float(e), 0., 0., float(e)], 20.)
    assert len(eo.next_transform.moves) == 5

    select(eo, "extruder1", 0.)
    eo.move([6., 0., 0., 1.], 20.)
    assert len(eo.next_transform.moves) == 5


def test_large_adjustment_logs_complete_diagnostic(caplog):
    eo = build_transform(tool="extruder", position=(0., 0., 0., 0.))
    state = eo.e_states["extruder"]
    state.update(max_normal=20., last_normal=0.,
                 max_excluded=1., last_excluded=1., was_ignored=True)

    eo.move([1., 1., 0., 0.], 100.)

    messages = "\n".join(record.getMessage() for record in caplog.records)
    assert "large E correction -20.000000 mm for extruder" in messages
    assert "normal=0.000000/20.000000" in messages
    assert "xyz_offset=" in messages


# --- Cancelling an object must not starve the reactor -----------------------
# docs/notes/52-exclude-object-stall.md: discarded moves queue nothing, so the
# file reader runs unthrottled and the eboard dies with "Timer too close".

def _skip_moves(eo, count, start=0):
    eo.current_object = "BAD"
    for i in range(start, start + count):
        eo.move([float(i % 50), 1., 0.2, 1. + i * 0.01], 50.)


def test_skipped_moves_hand_the_reactor_a_turn():
    reactor = Reactor(per_call=0.001)          # each move takes ~1 ms of host
    eo = build_transform(tool="extruder", position=(0., 0., 0., 0.),
                         reactor=reactor)
    _skip_moves(eo, 500)

    assert not eo.next_transform.moves       # still nothing printed
    assert reactor.pauses, "a cancelled object never yielded"
    for at, wake in reactor.pauses:
        assert wake > at                       # a real wait, not a no-op
    # No stretch without a yield may approach the eboard's ~0.1 s deadline.
    times = [at for at, _ in reactor.pauses]
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert max(gaps) < 0.05


def test_the_starvation_window_is_bounded_however_fast_the_moves_are():
    reactor = Reactor(per_call=0.00005)        # 20,000 discarded moves/s
    eo = build_transform(tool="extruder", position=(0., 0., 0., 0.),
                         reactor=reactor)
    _skip_moves(eo, 5000)
    times = [at for at, _ in reactor.pauses]
    assert len(times) > 5
    assert max(b - a for a, b in zip(times, times[1:])) < 0.05


def test_yields_are_rate_limited_not_one_per_move():
    reactor = Reactor(per_call=0.0001)
    eo = build_transform(tool="extruder", position=(0., 0., 0., 0.),
                         reactor=reactor)
    _skip_moves(eo, 2000)
    # Pausing on every move would slow a long skip to a crawl.
    assert len(reactor.pauses) < 2000 / 10


def test_printed_moves_never_yield_from_the_transform():
    # Real moves are paced by the toolhead queue; the transform must not add
    # waits to normal printing.
    reactor = Reactor(per_call=0.01)
    eo = build_transform(tool="extruder", position=(0., 0., 0., 0.),
                         reactor=reactor)
    for i in range(200):
        eo.move([float(i), 0., 0.2, i * 0.01], 50.)
    assert len(eo.next_transform.moves) == 200
    assert reactor.pauses == []


def test_pacing_does_not_change_what_is_printed():
    def run(per_call):
        eo = build_transform(tool="extruder", position=(0., 0., 0., 10.),
                             reactor=Reactor(per_call=per_call))
        eo.move([0., 0., 0., 8.], 20.)
        _skip_moves(eo, 300)
        eo.current_object = None
        eo.move([60., 60., 0.2, 5.], 100.)
        eo.move([61., 60., 0.2, 6.], 20.)
        return eo.next_transform.moves
    assert run(0.) == run(0.01)


def test_the_module_takes_the_printers_reactor():
    src = open(MODULE, encoding="utf-8").read()
    assert "self.reactor = self.printer.get_reactor()" in src
    assert "self._yield_while_skipping()" in src


# --- Machine moves are never skipped ------------------------------------------
# 2026-12-17 on the printer: the slicer put T1's change inside the skipped
# ball's block. Every docking move was swallowed, T1 "never read as seated"
# three times, the pause park and the cancel could not move, and Klipper
# believed the head was 117 mm from where it was.

class Flag:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def _in_skipped_ball(eo):
    eo.move([0., 0., 0.2, 1.], 50.)            # printing the kept ball
    eo.current_object = "BAD"
    eo.move([120., 140., 0.2, 2.], 50.)        # skipped: head stays put
    eo.move([125., 145., 0.2, 3.], 50.)
    assert eo.next_transform.position[:2] == [0., 0.]


def test_a_tool_change_inside_a_skipped_object_still_docks():
    eo = build_transform(tool="extruder", position=(0., 0., 0.2, 0.))
    eo.toolchanger = Flag(changing=False)
    _in_skipped_ball(eo)

    eo.toolchanger.changing = True             # SELECT_TOOL running
    eo.move([300., 50., 0.2, 3.], 400.)        # to the dock
    eo.move([300., 20., 0.2, 3.], 50.)         # into it
    assert eo.next_transform.position[:2] == [300., 20.]

    eo.toolchanger.changing = False            # back in the skipped block
    before = len(eo.next_transform.moves)
    eo.move([130., 150., 0.2, 4.], 50.)
    assert len(eo.next_transform.moves) == before


def test_moves_after_the_change_land_where_the_file_says():
    eo = build_transform(tool="extruder", position=(0., 0., 0.2, 0.))
    eo.toolchanger = Flag(changing=False)
    _in_skipped_ball(eo)
    eo.toolchanger.changing = True
    eo.move([300., 20., 0.2, 3.], 400.)
    eo.toolchanger.changing = False
    eo.current_object = None                   # file moves on to a kept ball
    eo.move([60., 60., 0.2, 3.], 400.)
    assert eo.next_transform.position[:3] == [60., 60., 0.2]


def test_dock_retract_during_the_change_is_not_lost():
    eo = build_transform(tool="extruder", position=(0., 0., 0.2, 0.))
    eo.toolchanger = Flag(changing=True)
    eo.current_object = "BAD"
    eo.move([300., 20., 0.2, 0.], 400.)
    eo.move([300., 20., 0.2, -2.], 30.)        # retract at the dock
    assert eo.next_transform.position[3] == -2.


def test_the_pause_park_moves_inside_a_skipped_object():
    eo = build_transform(tool="extruder", position=(0., 0., 0.2, 0.))
    eo.pause_resume = Flag(is_paused=False)
    _in_skipped_ball(eo)
    eo.pause_resume.is_paused = True           # BASE_PAUSE has run
    eo.move([125., 145., 10.2, 3.], 10.)       # park lift
    eo.move([20., 300., 10.2, 3.], 300.)       # to the chute
    assert eo.next_transform.position[:3] == [20., 300., 10.2]


def test_a_cancelled_print_can_move_the_head():
    eo = build_transform(tool="extruder", position=(0., 0., 0.2, 0.))
    eo.print_stats = Flag(state="printing")
    _in_skipped_ball(eo)
    eo.print_stats.state = "cancelled"
    eo.move([125., 145., 10.2, 3.], 10.)
    assert eo.next_transform.position[2] == 10.2


def test_the_file_is_still_skipped_while_printing():
    eo = build_transform(tool="extruder", position=(0., 0., 0.2, 0.))
    eo.toolchanger = Flag(changing=False)
    eo.pause_resume = Flag(is_paused=False)
    eo.print_stats = Flag(state="printing")
    _in_skipped_ball(eo)                       # asserts nothing moved
