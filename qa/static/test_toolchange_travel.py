"""The trip back to the print after a tool change, under AFC.

AFC owns the move back ([AFC] z_hop lifts; restore_pos puts the gcode state
back). During a tool change ff_toolchange aims that restore at where the head
already stands, at the hop height, so the slicer's own travel and Z move take
it down over the next start. ff_toolchange also adds the in-dock retract: the new head pulls
filament back while still seated, and gives part of it back right after
AFC's restore_pos. These run the real _retract_in_dock, _hook_afc_restore,
_unretract_at_target and _toolchange against a stand-in AFC; the dock
mechanics are substituted, so they pin the order of commands, not motion on
a printer.
"""
import importlib.util
from types import SimpleNamespace

import pytest

from lib.paths import ROOT

pytestmark = pytest.mark.static

MODULE = (ROOT / "pkgs" / "klipper" / "payload" / "klipper" / "klippy" /
          "extras" / "ff_toolchange.py")

RETRACT = ["ACTIVATE_EXTRUDER EXTRUDER=extruder2",
           "SAVE_GCODE_STATE NAME=_ff_dock_retract", "M83",
           "G1 E-0.400 F1800", "RESTORE_GCODE_STATE NAME=_ff_dock_retract"]
UNRETRACT = ["SAVE_GCODE_STATE NAME=_ff_dock_unretract", "M83",
             "G1 E0.300 F200", "RESTORE_GCODE_STATE NAME=_ff_dock_unretract"]


class CommandError(Exception):
    pass


class Extruder:
    def __init__(self, can_extrude=True):
        self.can_extrude = can_extrude

    def get_status(self, eventtime):
        return {"can_extrude": self.can_extrude}


class FakeAFC:
    """The flags, the saved position and the one method ff_toolchange
    relies on. restore_pos records where AFC was told to come back to."""

    def __init__(self, log):
        self.log = log
        self.in_toolchange = True
        self.position_saved = True
        self.fail = False
        self.z_hop = 2.
        # Where the old head left the print: X, Y, Z, E.
        self.last_gcode_position = [232.153, 125.822, 0.65, 1234.5]
        # Where the new head is when AFC moves back: out of the dock lane.
        self.gcode_move = SimpleNamespace(
            last_position=[40.0, 300.0, 2.65, 1200.0])
        self.restored_to = None

    def restore_pos(self, move_z_first=True):
        self.restored_to = (list(self.last_gcode_position), self.z_hop)
        if self.fail:
            raise CommandError("restore failed")
        self.log.append("AFC restore_pos")


@pytest.fixture
def travel(monkeypatch):
    spec = importlib.util.spec_from_file_location("strata_ff_toolchange", MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    tc = module.FFToolchange.__new__(module.FFToolchange)
    tc.log = []
    tc.changing = False
    tc.dock_retract = 0.4
    tc.dock_retract_feed = 1800
    tc.dock_unretract = 0.3
    tc.dock_unretract_feed = 200
    tc.pending_unretract = 0.
    tc.extruder = Extruder()
    tc.afc = FakeAFC(tc.log)
    tc.mounted = 0
    tc.gcode = SimpleNamespace(respond_info=tc.log.append)
    tc.reactor = SimpleNamespace(monotonic=lambda: 0.)
    toolhead = SimpleNamespace(get_extruder=lambda: tc.extruder)

    def lookup_object(name, default=None):
        if name == "AFC":
            return tc.afc
        if name == "toolhead":
            return toolhead
        return default

    tc.printer = SimpleNamespace(command_error=CommandError,
                                 lookup_object=lookup_object)
    tc.tools = [SimpleNamespace(
        extruder_name="extruder" if i == 0 else "extruder%d" % i)
        for i in range(4)]

    monkeypatch.setattr(tc, "_run", lambda script: tc.log.append(script))
    monkeypatch.setattr(tc, "_wait_moves", lambda: None)
    monkeypatch.setattr(tc, "_ensure_homed", lambda *a: None)
    monkeypatch.setattr(tc, "_derive_current_tool",
                        lambda: (tc.mounted, "sensors"))
    monkeypatch.setattr(tc, "_set_tool_frame", lambda tool: None)
    monkeypatch.setattr(tc, "_arm_runout", lambda tool: None)
    monkeypatch.setattr(tc, "_release",
                        lambda tool, next_tool=None:
                        tc.log.append("release T%d" % tool))

    def grab(tool):
        # The real _grab calls this between the lock and the withdraw.
        tc.log.append("lock T%d" % tool)
        tc._retract_in_dock(tool)
        tc.log.append("withdraw T%d" % tool)

    monkeypatch.setattr(tc, "_grab", grab)
    gcmd = SimpleNamespace(get=lambda name, default=None: default,
                           error=CommandError)
    return tc, gcmd


def afc_change(tc, gcmd, tool=2):
    """What AFC's CHANGE_TOOL does around our SELECT_TOOL."""
    tc._hook_afc_restore()
    tc._toolchange(gcmd, tool)
    tc.afc.restore_pos()
    return tc.log


def test_a_change_retracts_in_the_dock_and_gives_back_after_afcs_restore(travel):
    tc, gcmd = travel

    assert afc_change(tc, gcmd) == (
        ["release T0", "lock T2"] + RETRACT + ["withdraw T2",
         "AFC restore_pos"] + UNRETRACT)
    assert tc.pending_unretract == 0.


def test_with_no_retract_the_change_sends_nothing_extra(travel):
    tc, gcmd = travel
    tc.dock_retract = tc.dock_unretract = 0.

    assert afc_change(tc, gcmd) == [
        "release T0", "lock T2", "withdraw T2", "AFC restore_pos"]


def test_a_change_comes_back_high_where_the_head_is_not_to_the_old_spot(travel):
    """Jason 24/12/2026: the hop has to last from the end of one layer to
    the start of the next. AFC is aimed at the head's own X/Y at the saved
    Z plus z_hop, with its z_hop zeroed so the lift is not doubled; the
    saved E goes back unchanged. The slicer's next travel and Z move do the
    rest."""
    tc, gcmd = travel
    tc.dock_retract = tc.dock_unretract = 0.

    afc_change(tc, gcmd)

    target, z_hop = tc.afc.restored_to
    assert target == [40.0, 300.0, 2.65, 1234.5]
    assert z_hop == 0.
    # Put back for the next change and for a pause/resume.
    assert tc.afc.last_gcode_position == [232.153, 125.822, 0.65, 1234.5]
    assert tc.afc.z_hop == 2.


def test_a_restore_outside_a_change_is_afcs_own(travel):
    """Pause/resume and error recovery go back to the saved spot, as AFC
    does it."""
    tc, gcmd = travel
    tc._hook_afc_restore()
    tc.afc.in_toolchange = False

    tc.afc.restore_pos()

    assert tc.afc.restored_to == ([232.153, 125.822, 0.65, 1234.5], 2.)


def test_a_failed_high_restore_still_puts_afcs_values_back(travel):
    tc, gcmd = travel
    tc._hook_afc_restore()
    tc.afc.fail = True

    with pytest.raises(CommandError):
        tc.afc.restore_pos()

    assert tc.afc.last_gcode_position == [232.153, 125.822, 0.65, 1234.5]
    assert tc.afc.z_hop == 2.


def test_no_retract_for_a_change_afc_will_not_move_back_from(travel):
    """A SELECT_TOOL from the console, or a change before AFC saved a
    position: nothing would give the filament back at a target."""
    tc, gcmd = travel
    tc._hook_afc_restore()
    tc.afc.in_toolchange = False

    tc._toolchange(gcmd, 2)

    assert tc.log == ["release T0", "lock T2", "withdraw T2"]
    assert tc.pending_unretract == 0.


def test_a_cold_head_is_not_retracted_and_nothing_is_owed(travel):
    tc, gcmd = travel
    tc.extruder.can_extrude = False

    log = afc_change(tc, gcmd)

    assert not any(line.startswith("G1 E") for line in log), log
    assert any("below minimum extrusion temperature" in line for line in log)


def test_the_unretract_never_exceeds_what_was_retracted(travel):
    tc, gcmd = travel
    tc.dock_unretract = 0.4
    tc._hook_afc_restore()
    tc.pending_unretract = 0.1

    tc.afc.restore_pos()

    assert "G1 E0.100 F200" in tc.log


def test_a_failed_restore_drops_the_owed_filament(travel):
    tc, gcmd = travel
    tc._hook_afc_restore()
    tc._toolchange(gcmd, 2)
    tc.afc.fail = True

    with pytest.raises(CommandError):
        tc.afc.restore_pos()

    assert tc.pending_unretract == 0.
    assert not any(line.startswith("SAVE_GCODE_STATE NAME=_ff_dock_unretract")
                   for line in tc.log)


def test_a_new_change_drops_a_retract_still_owed_from_the_last(travel):
    tc, gcmd = travel
    tc.pending_unretract = 0.4
    tc.mounted = 2

    tc._toolchange(gcmd, 2)    # re-select: no grab, no retract

    assert tc.pending_unretract == 0.


def test_the_hook_wraps_afc_once(travel):
    tc, gcmd = travel
    tc._hook_afc_restore()
    wrapped = tc.afc.restore_pos
    tc._hook_afc_restore()

    assert tc.afc.restore_pos is wrapped
