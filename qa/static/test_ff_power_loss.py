"""Power-loss recovery (ff_power_loss.py + POWER_LOSS_RESUME/DISCARD).

Jason, 21/12/2026: "lets start on the firmware updates 1 by 1, power loss
recovery first". Our own code; the stock app's sequence (docs/notes/55) is the
reference for what it does.

The rules are plain functions, tested directly. The Klipper layer is tested
against a small fake printer: where a checkpoint is taken, which one is saved
(only one the head has physically reached), and when the record is deleted.
The two macros are rendered as klippy would, as the PAUSE/RESUME tests do.
"""

import importlib.util
import json

import pytest

from lib.paths import ROOT

import test_klipper_config as kc

pytestmark = pytest.mark.static

MODULE = (ROOT / "pkgs" / "klipper" / "payload" / "klipper" /
          "klippy" / "extras" / "ff_power_loss.py")


def _module():
    spec = importlib.util.spec_from_file_location("ff_power_loss_test",
                                                  MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


m = _module()


# --------------------------------------------------------------------------
# The rules


def test_the_saved_checkpoint_is_the_newest_the_head_has_reached():
    cps = [{'time': 1.0, 'n': 1}, {'time': 2.0, 'n': 2},
           {'time': 3.0, 'n': 3}, {'time': None, 'n': 4}]
    assert m.pick_checkpoint(cps, 2.5)['n'] == 2
    assert m.pick_checkpoint(cps, 3.0)['n'] == 3
    assert m.pick_checkpoint(cps, 99.)['n'] == 3     # 4 not flushed yet
    assert m.pick_checkpoint(cps, 0.5) is None


def _record(**kw):
    rec = {'version': 1, 'file': '/g/part.gcode', 'file_rel': 'part.gcode',
           'file_size': 1000, 'position': 500,
           'gcode': [120., 100., 12.4, 0.], 'machine': [121., 99., 15.7]}
    rec.update(kw)
    return rec


def test_a_record_can_be_resumed_when_its_file_is_unchanged():
    assert m.check_resumable(_record(), getsize=lambda p: 1000) == (True, '')


def test_the_module_has_no_stats_attribute_for_klippy_to_call():
    """klippy's statistics.py calls o.stats(eventtime) once a second for every
    loaded object that has a .stats. This module once kept print_stats there
    and shut Klipper down on its first restart (21/12/2026)."""
    plr, objs = _plr()
    objs['gcode_move'].set_move_transform = \
        lambda transform, force=False: FakeNext(objs['toolhead'])
    plr._ready()                  # what klippy:ready runs on the printer
    assert plr.print_stats is objs['print_stats']
    assert not hasattr(plr, 'stats')


@pytest.mark.parametrize("record,size,why", [
    (None, 1000, "no print to carry on"),
    (_record(file=None), 1000, "the record names no file"),
    (_record(), None, "part.gcode is no longer on the printer"),
    (_record(), 999, "part.gcode has changed since it was printed"),
    (_record(position=1000), 1000, "the saved place is outside the file"),
    (_record(machine=[1., 2.]), 1000, "the record has no machine position"),
], ids=["none", "no-file", "deleted", "changed", "past-end", "no-machine"])
def test_a_record_that_cannot_be_resumed_says_why(record, size, why):
    def getsize(path):
        if size is None:
            raise OSError("gone")
        return size
    assert m.check_resumable(record, getsize=getsize) == (False, why)


def test_the_dialog_asks_to_continue_with_resume_and_discard():
    lines = m.prompt_lines(_record(layer=81, total_layers=1845))
    assert lines[0] == "action:prompt_begin Power loss"
    assert "part.gcode stopped at layer 81 of 1845 (Z 12.40 mm)" in lines[1]
    assert "Continue printing?" in lines[2]
    assert "action:prompt_footer_button Resume|POWER_LOSS_RESUME|primary" \
        in lines
    assert "action:prompt_footer_button Discard|POWER_LOSS_DISCARD|error" \
        in lines
    assert lines[-1] == "action:prompt_show"
    assert not [ln for ln in lines if ';' in ln]   # ';' starts a comment


def test_the_dialog_without_layer_numbers_gives_the_height():
    lines = m.prompt_lines(_record())
    assert "part.gcode stopped at Z 12.40 mm" in lines[1]


def test_objects_come_back_defined_excluded_and_current():
    objects = [{'name': 'CUBE_1', 'center': [10.0, 20.5],
                'polygon': [[0, 0], [20, 0], [20, 41.0]]},
               {'name': 'CUBE_2'}]
    assert m.object_commands(objects, ['CUBE_2'], 'CUBE_1') == [
        'EXCLUDE_OBJECT_DEFINE NAME=CUBE_1 CENTER=10,20.5 '
        'POLYGON=[[0.0,0.0],[20.0,0.0],[20.0,41.0]]',
        'EXCLUDE_OBJECT_DEFINE NAME=CUBE_2',
        'EXCLUDE_OBJECT NAME=CUBE_2',
        'EXCLUDE_OBJECT_START NAME=CUBE_1']
    assert m.object_commands([], [], None) == []


def test_the_record_is_written_whole_and_read_back(tmp_path):
    path = str(tmp_path / "power-loss.json")
    m.write_atomic(path, json.dumps(_record()))
    assert m.read_record(path) == _record()
    assert not (tmp_path / "power-loss.json.tmp").exists()
    m.remove_record(path)
    assert m.read_record(path) is None


def test_a_damaged_or_foreign_record_is_not_used(tmp_path):
    path = tmp_path / "power-loss.json"
    path.write_text("{not json")
    assert m.read_record(str(path)) is None
    path.write_text(json.dumps(dict(_record(), version=99)))
    assert m.read_record(str(path)) is None


# --------------------------------------------------------------------------
# The Klipper layer, against a fake printer


class FakeReactor:
    NOW = 0.
    NEVER = 9e99

    def __init__(self):
        self.now = 100.

    def monotonic(self):
        return self.now

    def register_timer(self, callback, when):
        return callback


class FakeGcode:
    def __init__(self):
        self.commands = {}
        self.ran = []
        self.raw = []

    def register_command(self, name, func, desc=None):
        self.commands[name] = func

    def run_script_from_command(self, script):
        self.ran.append(script)

    def respond_raw(self, msg):
        self.raw.append(msg)

    def respond_info(self, msg):
        self.raw.append(msg)


class FakeVSD:
    sdcard_dirname = '/usr/data/gcodes'

    def __init__(self):
        self.cmd_from_sd = True
        self.file_position = 0
        self.next_file_position = 0
        self.file_size = 5000
        self.active = True

    def is_active(self):
        return self.active

    def file_path(self):
        return '/usr/data/gcodes/part.gcode'


class FakeExtruder:
    def __init__(self, name, target=0.):
        self.name = name
        self.target = target

    def get_name(self):
        return self.name

    def get_heater(self):
        return self

    def get_status(self, eventtime):
        return {'target': self.target}


class FakeMcu:
    def __init__(self):
        self.print_time = 0.

    def estimated_print_time(self, eventtime):
        return self.print_time


class FakeToolhead:
    def __init__(self):
        self.position = [0., 0., 0., 0.]
        self.extruder = FakeExtruder('extruder1')
        self.callbacks = []
        self.mcu = FakeMcu()

    def get_position(self):
        return list(self.position)

    def get_extruder(self):
        return self.extruder

    def register_lookahead_callback(self, callback):
        self.callbacks.append(callback)

    def get_status(self, eventtime):
        return {'max_velocity': 500., 'max_accel': 20000.,
                'square_corner_velocity': 9., 'minimum_cruise_ratio': .5}


class FakeGcodeMove:
    def __init__(self):
        self.base_position = [0., 0., 0., 0.]

    def get_status(self, eventtime=None):
        return {'speed': 6000., 'speed_factor': 1., 'extrude_factor': 1.,
                'absolute_coordinates': True, 'absolute_extrude': False,
                'homing_origin': (0., 0., -0.02)}


class FakeNext:
    def __init__(self, toolhead, offset_z=3.2):
        self.toolhead = toolhead
        self.offset_z = offset_z
        self.moves = []

    def move(self, newpos, speed):
        self.moves.append(list(newpos))
        machine = list(newpos)
        machine[2] += self.offset_z
        self.toolhead.position = machine

    def get_position(self):
        pos = list(self.toolhead.position)
        pos[2] -= self.offset_z
        return pos


class FakeTool:
    def __init__(self, extruder_name):
        self.extruder_name = extruder_name


class FakeToolchange:
    def __init__(self):
        self.changing = False
        self.job_z = 0.05
        self.tools = [FakeTool(n) for n in m.EXTRUDERS]
        self.resets = 0

    def _reset_gcode_position(self):
        self.resets += 1


class FakeStats:
    def __init__(self):
        self.state = 'standby'
        self.layer = None

    def get_status(self, eventtime):
        return {'state': self.state, 'print_duration': 60.,
                'total_duration': 75., 'filament_used': 812.5,
                'info': {'current_layer': self.layer, 'total_layer': 100}}


class FakeGcmd:
    def __init__(self):
        self.info = []

    def respond_info(self, msg):
        self.info.append(msg)

    def error(self, msg):
        return RuntimeError(msg)


class FakeWriter:
    def __init__(self):
        self.writes = []
        self.deletes = 0

    def write(self, record):
        self.writes.append(json.loads(json.dumps(record)))

    def delete(self):
        self.deletes += 1


class FakePrinter:
    def __init__(self, objects):
        self.objects = objects
        self.reactor = FakeReactor()

    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def register_event_handler(self, name, func):
        pass


class FakeConfig:
    def __init__(self, printer):
        self.printer = printer

    def get_printer(self):
        return self.printer

    def get(self, name, default=None):
        return default

    def getfloat(self, name, default=None, minval=None):
        return default


def _plr():
    gcode = FakeGcode()
    toolhead = FakeToolhead()
    objects = {
        'gcode': gcode, 'toolhead': toolhead, 'gcode_move': FakeGcodeMove(),
        'virtual_sdcard': FakeVSD(), 'print_stats': FakeStats(),
        'ff_toolchange': FakeToolchange(),
        'extruder': FakeExtruder('extruder', 0.),
        'extruder1': FakeExtruder('extruder1', 230.),
        'extruder2': FakeExtruder('extruder2', 170.),
        'extruder3': FakeExtruder('extruder3', 0.),
    }
    printer = FakePrinter(objects)
    plr = m.FFPowerLoss(FakeConfig(printer))
    plr.vsd = objects['virtual_sdcard']
    plr.gcode_move = objects['gcode_move']
    plr.toolhead = toolhead
    plr.print_stats = objects['print_stats']
    plr.toolchange = objects['ff_toolchange']
    plr.next_transform = FakeNext(toolhead)
    plr.writer = FakeWriter()
    return plr, objects


def _line(plr, start, end, *moves):
    """One file line from start to end that moves the head through `moves`."""
    vsd = plr.vsd
    vsd.file_position, vsd.next_file_position = start, end
    for pos in moves:
        plr.move(list(pos), 100.)


def _print(plr):
    """A print running: first _update sees it start."""
    plr.print_stats.state = 'printing'
    plr._update(plr.printer.reactor.now)


def test_a_checkpoint_restarts_after_the_last_line_that_moved():
    plr, objs = _plr()
    _print(plr)
    _line(plr, 100, 130, (10., 10., .2, 1.))
    _line(plr, 130, 150)                         # a line that does not move
    plr.printer.reactor.now += 1.
    _line(plr, 150, 180, (20., 10., .2, 2.), (30., 10., .2, 3.))
    assert len(plr.checkpoints) == 1
    cp = plr.checkpoints[0]
    assert cp['position'] == 130                 # after the line that moved
    assert cp['gcode'] == [10., 10., .2, 1.]     # where that line left it
    assert cp['machine'] == pytest.approx([10., 10., 3.4])
    assert cp['extruder'] == 'extruder1'
    assert cp['time'] is None                    # not reached yet
    objs['toolhead'].callbacks[0](12.5)
    assert cp['time'] == 12.5


def test_an_arc_split_into_many_moves_is_one_line():
    plr, objs = _plr()
    _print(plr)
    _line(plr, 100, 130, (10., 10., .2, 1.))
    plr.printer.reactor.now += 1.
    _line(plr, 130, 160, (11., 11., .2, 1.1), (12., 13., .2, 1.2),
          (12.5, 15., .2, 1.3))
    assert len(plr.checkpoints) == 1


def test_checkpoints_are_spaced_out():
    plr, objs = _plr()
    _print(plr)
    pos = 0
    for i in range(10):
        _line(plr, pos, pos + 20, (float(i), 0., .2, 0.))
        pos += 20
    assert len(plr.checkpoints) == 1             # all inside 0.2 s
    plr.printer.reactor.now += .25
    _line(plr, pos, pos + 20, (50., 0., .2, 0.))
    assert len(plr.checkpoints) == 2


def test_the_file_coordinates_take_off_the_g92_offsets():
    plr, objs = _plr()
    _print(plr)
    _line(plr, 100, 130, (10., 10., .2, 7.))
    objs['gcode_move'].base_position = [0., 0., 0., 5.]
    plr.printer.reactor.now += 1.
    _line(plr, 130, 150, (11., 10., .2, 8.))
    assert plr.checkpoints[0]['gcode'][3] == 2.


def test_no_checkpoint_from_moves_that_are_not_the_files():
    plr, objs = _plr()
    _print(plr)
    plr.vsd.cmd_from_sd = False
    plr.printer.reactor.now += 1.
    plr.move([1., 1., 1., 0.], 100.)
    plr.move([2., 1., 1., 0.], 100.)
    assert not plr.checkpoints


def test_no_checkpoint_during_a_tool_change():
    plr, objs = _plr()
    _print(plr)
    _line(plr, 100, 130, (10., 10., .2, 1.))
    objs['ff_toolchange'].changing = True
    plr.printer.reactor.now += 1.
    _line(plr, 130, 150, (11., 10., .2, 1.))
    assert not plr.checkpoints


def _run_to_saved(plr, objs, layer=5):
    _print(plr)
    plr.print_stats.layer = layer
    _line(plr, 100, 130, (10., 10., .2, 1.))
    plr.printer.reactor.now += 1.
    _line(plr, 130, 150, (20., 10., .2, 2.))
    plr.printer.reactor.now += 1.
    _line(plr, 150, 170, (30., 10., .2, 3.))
    objs['toolhead'].callbacks[0](10.)
    objs['toolhead'].callbacks[1](11.)


def test_only_a_point_the_head_has_reached_is_saved():
    plr, objs = _plr()
    _run_to_saved(plr, objs)
    objs['toolhead'].mcu.print_time = 10.5
    plr._update(plr.printer.reactor.now)
    assert len(plr.writer.writes) == 1
    rec = plr.writer.writes[0]
    assert rec['position'] == 130
    assert rec['gcode'] == [10., 10., .2, 1.]
    assert rec['file'] == '/usr/data/gcodes/part.gcode'
    assert rec['file_rel'] == 'part.gcode'
    assert rec['tool'] == 1
    assert rec['temps'] == {'extruder': 0., 'extruder1': 230.,
                            'extruder2': 170., 'extruder3': 0.}
    assert rec['job_z'] == .05
    assert rec['homing_origin'] == [0., 0., -.02]
    assert 'time' not in rec
    plr._update(plr.printer.reactor.now)         # nothing new: no rewrite
    assert len(plr.writer.writes) == 1
    objs['toolhead'].mcu.print_time = 11.
    plr._update(plr.printer.reactor.now)
    assert plr.writer.writes[-1]['position'] == 150


def test_nothing_is_saved_before_the_first_layer():
    plr, objs = _plr()
    _run_to_saved(plr, objs, layer=0)
    objs['toolhead'].mcu.print_time = 20.
    plr._update(plr.printer.reactor.now)
    assert not plr.writer.writes


def test_a_file_without_layer_numbers_is_saved_from_the_start():
    plr, objs = _plr()
    _run_to_saved(plr, objs, layer=None)
    objs['toolhead'].mcu.print_time = 20.
    plr._update(plr.printer.reactor.now)
    assert plr.writer.writes


def test_nothing_is_saved_during_a_tool_change():
    plr, objs = _plr()
    _run_to_saved(plr, objs)
    objs['toolhead'].mcu.print_time = 20.
    objs['ff_toolchange'].changing = True
    plr._update(plr.printer.reactor.now)
    assert not plr.writer.writes


@pytest.mark.parametrize("state", ["complete", "cancelled", "error",
                                   "standby", "paused"])
def test_the_record_goes_when_the_print_ends_or_pauses(state):
    plr, objs = _plr()
    _run_to_saved(plr, objs)
    objs['toolhead'].mcu.print_time = 20.
    plr._update(plr.printer.reactor.now)
    assert plr.on_disk
    plr.print_stats.state = state
    plr._update(plr.printer.reactor.now)
    assert plr.writer.deletes == 1
    assert not plr.on_disk


def test_a_print_found_at_start_up_is_kept_until_answered():
    plr, objs = _plr()
    plr.pending = _record()
    plr.on_disk = True
    for _ in range(3):
        plr._update(plr.printer.reactor.now)     # standby: kept
    assert plr.writer.deletes == 0
    assert plr.get_status(0)['record'] == _record()


def test_a_new_print_drops_an_unanswered_one():
    plr, objs = _plr()
    plr.pending = _record()
    plr.on_disk = True
    _print(plr)
    assert plr.pending is None
    assert plr.writer.deletes == 1


def test_the_resumed_print_keeps_its_record_until_it_saves_a_new_one(
        monkeypatch):
    plr, objs = _plr()
    monkeypatch.setattr(m, 'check_resumable', lambda rec: (True, ''))
    plr.pending = _record()
    plr.on_disk = True
    plr.cmd_BEGIN(FakeGcmd())
    assert plr.resuming
    plr.print_stats.state = 'standby'                  # M23 resets print_stats
    plr._update(plr.printer.reactor.now)
    _print(plr)                                  # M24
    assert plr.writer.deletes == 0
    assert plr.pending is not None
    _line(plr, 500, 530, (120., 100., 12.4, 0.))
    plr.printer.reactor.now += 1.
    _line(plr, 530, 560, (121., 100., 12.4, .1))
    objs['toolhead'].callbacks[-1](30.)
    objs['toolhead'].mcu.print_time = 31.
    plr._update(plr.printer.reactor.now)
    assert plr.writer.writes[-1]['position'] == 530
    assert plr.pending is None and not plr.resuming


def test_begin_sets_z_from_the_machine_position_without_homing(monkeypatch):
    plr, objs = _plr()
    monkeypatch.setattr(m, 'check_resumable', lambda rec: (True, ''))
    plr.pending = _record(job_z=.07, homing_origin=[0., 0., -.02])
    gcmd = FakeGcmd()
    plr.cmd_BEGIN(gcmd)
    gcode = objs['gcode']
    assert gcode.ran[0] == "SET_KINEMATIC_POSITION Z=15.7000 SET_HOMED=Z"
    assert gcode.ran[1] == "SET_GCODE_OFFSET X=0.0000 Y=0.0000 Z=-0.0200"
    assert objs['ff_toolchange'].job_z == .07
    assert objs['ff_toolchange'].resets == 1
    assert "Z set to 15.700 (machine) without homing" in gcmd.info[0]


def test_begin_refuses_a_record_that_cannot_be_resumed():
    plr, objs = _plr()
    plr.pending = _record(file='/nowhere/part.gcode')
    with pytest.raises(RuntimeError, match="no longer on the printer"):
        plr.cmd_BEGIN(FakeGcmd())
    assert not objs['gcode'].ran


def test_objects_are_put_back_after_m23():
    plr, objs = _plr()
    plr.pending = _record(objects=[{'name': 'A'}, {'name': 'B'}],
                          excluded=['B'], current_object='A')
    plr.cmd_RESTORE_OBJECTS(None)
    assert objs['gcode'].ran == ['EXCLUDE_OBJECT_DEFINE NAME=A',
                                 'EXCLUDE_OBJECT_DEFINE NAME=B',
                                 'EXCLUDE_OBJECT NAME=B',
                                 'EXCLUDE_OBJECT_START NAME=A']


# --------------------------------------------------------------------------
# The macros


def _saved(**kw):
    rec = {
        'version': 1, 'file': '/usr/data/gcodes/part.gcode',
        'file_rel': 'part.gcode', 'file_size': 5000, 'position': 1234,
        'gcode': [120.5, 100.25, 12.4, 0.], 'machine': [121.0, 99.0, 15.7],
        'tool': 1, 'extruder': 'extruder1',
        'temps': {'extruder': 220., 'extruder1': 230., 'extruder2': 0.,
                  'extruder3': 240.},
        'tool_peak': {'extruder1': 240.},
        'bed': 60., 'chamber': 0., 'fan': .5, 'mesh': 'MESH_DATA',
        'objects': [], 'excluded': [], 'current_object': None,
        'job_z': .05, 'homing_origin': [0., 0., 0.],
        'afc_maps': {'e0': 'T0', 'e1': 'T1', 'e2': 'T2', 'e3': 'T3'},
        'by_object': False, 'max_z': 40.0, 'prime_tower': False,
        'speed': 3000., 'speed_factor': 1., 'extrude_factor': 1.,
        'absolute_coordinates': True, 'absolute_extrude': False,
        'max_velocity': 500., 'max_accel': 20000.,
        'square_corner_velocity': 9., 'minimum_cruise_ratio': .5,
    }
    rec.update(kw)
    return rec


def _macro_printer(record, mounted=1, docked=(0, 2, 3), resumable=True,
                   reason='', state_ok=True):
    printer = {
        "ff_power_loss": {"record": record, "resumable": resumable,
                          "reason": reason},
        "ff_toolchange": {"current_tool": mounted, "state_ok": state_ok,
                          "state_reason": "" if state_ok else "head lost",
                          "docked_tools": list(docked)},
        "toolhead": {"axis_maximum": {"z": 270.0}},
    }
    for n, name in enumerate(m.EXTRUDERS):
        printer["tool T%d" % n] = {"extruder": name}
    for n in range(4):
        printer["AFC_lane e%d" % n] = {"map": "T%d" % n}
    return printer


def _resume(record=None, find=None, **kw):
    """POWER_LOSS_RESUME's lines with its second half, _POWER_LOSS_CONTINUE,
    rendered in place, as klippy runs them. `find` stands in for
    _POWER_LOSS_FIND: it may change the record before the second half."""
    cp = kc._parse("Creator5Pro")
    printer = _macro_printer(record or _saved(), **kw)
    lines, info = kc._render(cp, "POWER_LOSS_RESUME", {}, printer)
    calls = [ln for ln in lines if ln.startswith("_POWER_LOSS_CONTINUE")]
    if not calls:
        return lines, info
    at = lines.index(calls[0])
    params = dict(w.split('=', 1) for w in calls[0].split()[1:])
    if find is not None:
        find(printer["ff_power_loss"]["record"])
    more, info2 = kc._render(cp, "_POWER_LOSS_CONTINUE", params, printer)
    return lines[:at] + more + lines[at + 1:], info + info2


def test_resume_frees_the_nozzle_before_anything_moves_sideways():
    lines, info = _resume()
    begin = lines.index("_POWER_LOSS_BEGIN")
    heat = lines.index("SET_HEATER_TEMPERATURE HEATER=extruder1 TARGET=230.0")
    wait = lines.index("TEMPERATURE_WAIT SENSOR=extruder1 MINIMUM=226.0")
    lift = lines.index("G1 Z5.0 F300")
    off = lines.index("SET_HEATER_TEMPERATURE HEATER=extruder1 TARGET=0")
    home = lines.index("G28 X Y NOPARK=1")
    assert begin < heat < wait < lift < off < home
    assert lines[lift - 1] == "G91" and lines[lift + 1] == "G90"
    assert info == ["action:prompt_end"]


def test_resume_homes_only_x_and_y():
    lines, _ = _resume()
    homes = [ln for ln in lines if ln.startswith("G28")]
    assert homes == ["G28 X Y NOPARK=1"]


def test_resume_heats_at_the_chute_bed_first_then_heads_two_at_a_time():
    lines, _ = _resume()
    chute = lines.index("G1 X273.0 F2400")       # T1's chute nudge (-2, 0)
    bed_wait = lines.index("M190 S60.0")
    t0 = lines.index("SET_HEATER_TEMPERATURE HEATER=extruder TARGET=220.0")
    t1_wait = lines.index("TEMPERATURE_WAIT SENSOR=extruder1 MINIMUM=227.0")
    t3 = lines.index("SET_HEATER_TEMPERATURE HEATER=extruder3 TARGET=240.0")
    assert chute < lines.index("M140 S60.0") < bed_wait < t0 < t1_wait < t3
    assert "SET_HEATER_TEMPERATURE HEATER=extruder2 TARGET=0.0" not in lines


def test_resume_primes_at_the_chute_then_goes_back_and_carries_on():
    lines, _ = _resume()
    prime = lines.index("G1 E15.0 F240")
    pull = lines.index("G1 E-3.0 F1800")
    over = lines.index("G1 X120.5000 Y100.2500 F12000")
    down = lines.index("G1 Z12.4000 F300")
    give = lines.index("G1 E3.0 F1800")
    m23 = lines.index("M23 /part.gcode")
    assert prime < pull < over < down < give < m23
    assert lines[m23 + 1:] == ["_POWER_LOSS_RESTORE_OBJECTS", "M26 S1234",
                               "_POWER_LOSS_STATS", "M24",
                               "UPDATE_DELAYED_GCODE ID=_power_loss_ramp"
                               " DURATION=1.5"]
    assert "BED_MESH_PROFILE LOAD=MESH_DATA" in lines
    assert lines.index("BED_MESH_PROFILE LOAD=MESH_DATA") < over


def test_resume_puts_the_print_modes_back_before_the_file():
    lines, _ = _resume(_saved(speed_factor=1.1, fan=.5))
    m23 = lines.index("M23 /part.gcode")
    for line in ("M220 S110.0", "M221 S100.0", "M106 S128", "M83",
                 "G1 F3000.0", "FF_RUNOUT_ARM",
                 # Staggered handover: hand over at the gentle cap, not the
                 # saved limits, and stash the saved limits as the ramp targets
                 # (the ramp climbs back to them after M24).
                 "SET_VELOCITY_LIMIT VELOCITY=40 ACCEL=400"
                 " SQUARE_CORNER_VELOCITY=2",
                 "SET_GCODE_VARIABLE MACRO=_POWER_LOSS_RAMP VARIABLE=vel"
                 " VALUE=500.0",
                 "SET_GCODE_VARIABLE MACRO=_POWER_LOSS_RAMP VARIABLE=accel"
                 " VALUE=20000.0"):
        assert lines.index(line) < m23, line
    # The saved limits are no longer slammed on directly before the file.
    assert ("SET_VELOCITY_LIMIT VELOCITY=500.0 ACCEL=20000.0"
            " SQUARE_CORNER_VELOCITY=9.0 MINIMUM_CRUISE_RATIO=0.5") \
        not in lines


def test_resume_ramps_the_limits_back_up_after_the_handover():
    # The handover caps velocity/accel low and kicks the ramp off AFTER M24,
    # so the MCU eases from idle into full-rate printing instead of jumping
    # straight to the saved limits (the eboard 'Timer too close' fix, 21/12).
    lines, _ = _resume()
    cap = lines.index("SET_VELOCITY_LIMIT VELOCITY=40 ACCEL=400"
                      " SQUARE_CORNER_VELOCITY=2")
    m24 = lines.index("M24")
    kick = lines.index("UPDATE_DELAYED_GCODE ID=_power_loss_ramp DURATION=1.5")
    assert cap < m24 < kick
    assert lines[kick - 1] == "M24"


def test_resume_of_an_absolute_e_file_sets_e_back():
    lines, _ = _resume(_saved(absolute_extrude=True,
                              gcode=[120.5, 100.25, 12.4, 812.3]))
    assert lines.index("M82") < lines.index("G92 E812.30000") < \
        lines.index("M23 /part.gcode")


def test_resume_picks_up_the_saved_head_when_another_is_on():
    lines, _ = _resume(mounted=0, docked=(1, 2, 3))
    # T0 is on: it frees the nozzle at its own temperature, then T1 is
    # picked up after the XY home.
    assert "SET_HEATER_TEMPERATURE HEATER=extruder TARGET=220.0" in lines
    assert lines.index("G28 X Y NOPARK=1") < lines.index("SELECT_TOOL T=1")
    assert lines.index("SELECT_TOOL T=1") < lines.index("G1 X273.0 F2400")


def test_resume_with_no_head_on_picks_it_up_cold():
    lines, _ = _resume(mounted=-1, docked=(0, 1, 2, 3))
    assert "SELECT_TOOL T=1" in lines
    assert lines.index("G91") < lines.index("G1 Z5.0 F300")
    before_home = lines[:lines.index("G28 X Y NOPARK=1")]
    assert not [ln for ln in before_home if "TEMPERATURE_WAIT" in ln]


def test_resume_uses_the_highest_temperature_if_the_head_read_0():
    lines, _ = _resume(_saved(temps={'extruder1': 0.}))
    assert "SET_HEATER_TEMPERATURE HEATER=extruder1 TARGET=240.0" in lines


def test_resume_of_a_print_by_object_clears_the_tallest_object_first():
    lines, _ = _resume(_saved(by_object=True, max_z=40.0))
    clear = lines.index("G1 Z50.000 F600")
    assert lines.index("G1 Z5.0 F300") < clear < \
        lines.index("G28 X Y NOPARK=1")


def test_resume_puts_a_changed_afc_map_back():
    rec = _saved(afc_maps={'e0': 'T1', 'e1': 'T0', 'e2': 'T2', 'e3': 'T3'})
    lines, _ = _resume(rec)
    assert "SET_MAP LANE=e0 MAP=T1" in lines
    assert "SET_MAP LANE=e1 MAP=T0" in lines
    assert not [ln for ln in lines if "LANE=e2" in ln]


def test_resume_refuses_what_cannot_be_resumed():
    with pytest.raises(AssertionError, match="no longer on the printer"):
        _resume(resumable=False, reason="part.gcode is no longer on the printer")


def _first_command(lines):
    return [ln for ln in lines if not ln.startswith(';')][0]


def test_resume_locks_the_head_before_anything_else():
    """Jason, 21/12/2026: "on resume it should be first and always first,
    lock". Nothing heats, sets Z or moves before _POWER_LOSS_LOCK."""
    lines, _ = _resume()
    assert _first_command(lines) == "_POWER_LOSS_LOCK"
    lock = lines.index("_POWER_LOSS_LOCK")
    assert lock < lines.index("_POWER_LOSS_BEGIN")
    assert lock < lines.index(
        "SET_HEATER_TEMPERATURE HEATER=extruder1 TARGET=230.0")
    assert not [ln for ln in lines[:lock] if ln.startswith(('G', 'M'))]


def test_a_missing_head_goes_to_the_lock_not_a_render_error():
    """A head off its dock and not on the carriage used to stop the macro
    before it ran. Now the lock finds it and shows the not-seated dialog."""
    lines, _ = _resume(mounted=-1, docked=(0, 2, 3))
    assert _first_command(lines) == "_POWER_LOSS_LOCK"


def test_resume_counts_the_xy_home_and_finds_the_spot_before_going_on():
    lines, _ = _resume()
    lift = lines.index("G1 Z5.0 F300")
    mark = lines.index("_POWER_LOSS_MARK_XY")
    home = lines.index("G28 X Y NOPARK=1")
    find = lines.index("_POWER_LOSS_FIND")
    assert lift < mark < home < find
    assert lines[mark + 1] == "G28 X Y NOPARK=1"
    assert lines[home + 1] == "_POWER_LOSS_FIND"
    assert find < lines.index("M23 /part.gcode")
    assert not [ln for ln in lines if ln.startswith("_POWER_LOSS_CONTINUE")]


def test_the_second_half_carries_on_from_the_spot_find_picked():
    def found(record):
        record.update(position=1300, gcode=[121.0, 101.0, 12.4, 0.],
                      lead_in="G1 X122.0000 Y101.0000 E0.05000 F3000.0")
    lines, _ = _resume(find=found)
    assert "M26 S1300" in lines and "M26 S1234" not in lines
    over = lines.index("G1 X121.0000 Y101.0000 F12000")
    lead = lines.index("G1 X122.0000 Y101.0000 E0.05000 F3000.0")
    assert over < lines.index("G92 E0", over) < lead
    assert lead < lines.index("FF_RUNOUT_ARM") < lines.index(
        "M23 /part.gcode")


def test_a_relative_file_gets_its_lead_in_before_g91():
    def found(record):
        record.update(lead_in="G1 X122.0000 Y101.0000 E0.05000 F3000.0")
    lines, _ = _resume(_saved(absolute_coordinates=False), find=found)
    lead = lines.index("G1 X122.0000 Y101.0000 E0.05000 F3000.0")
    assert lead < lines.index("G91", lead)


def test_no_lead_in_when_find_left_the_save():
    lines, _ = _resume()
    assert not [ln for ln in lines if "finish the line" in ln]


def test_resume_keeps_the_warm_in_before_m24():
    lines, _ = _resume()
    warm = lines.index("G1 E0.4 F150")
    assert lines.count("G1 E0.4 F150") == 6
    assert lines[warm - 1] == "M83"
    assert warm < lines.index("M24")


def test_resume_refuses_when_the_toolchanger_is_not_ok():
    with pytest.raises(AssertionError, match="toolchanger state not ok"):
        _resume(state_ok=False)


def _discard(record, **kw):
    cp = kc._parse("Creator5Pro")
    return kc._render(cp, "POWER_LOSS_DISCARD", {},
                      _macro_printer(record, **kw))


def test_discard_frees_the_nozzle_then_motors_off_and_deletes():
    lines, info = _discard(_saved())
    assert lines == [
        "SET_KINEMATIC_POSITION Z=15.7 SET_HOMED=Z",
        "SET_HEATER_TEMPERATURE HEATER=extruder1 TARGET=230.0",
        "TEMPERATURE_WAIT SENSOR=extruder1 MINIMUM=226.0",
        "G91", "G1 Z5.0 F300", "G90",
        "SET_HEATER_TEMPERATURE HEATER=extruder1 TARGET=0",
        "SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=0",
        "SET_IDLE_TIMEOUT TIMEOUT=600",
        "M18", "_POWER_LOSS_CLEAR"]
    assert info == ["action:prompt_end"]


def test_discard_with_no_head_on_lets_the_bed_go_and_deletes():
    """The bed was held hot from power-on (22/12/2026): Discard lets it go."""
    lines, _ = _discard(_saved(), mounted=-1)
    assert lines == ["SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=0",
                     "SET_IDLE_TIMEOUT TIMEOUT=600",
                     "M18", "_POWER_LOSS_CLEAR"]


def test_the_power_loss_section_ships_on_both_models():
    for model in kc.MODELS:
        assert kc._parse(model).has_section("ff_power_loss")


# --------------------------------------------------------------------------
# Lock first (Jason, 21/12/2026): the not-seated dialog and _POWER_LOSS_LOCK


def test_the_not_seated_dialog_offers_try_again_and_cancel():
    lines = m.not_seated_lines([1])
    assert lines[0] == "action:prompt_begin Unable to resume"
    assert "tool head T1 is not seated" in lines[1]
    assert "Push it in" in lines[1]
    assert "action:prompt_footer_button Try again|POWER_LOSS_RESUME|primary" \
        in lines
    assert "action:prompt_footer_button Cancel|POWER_LOSS_DISCARD|error" \
        in lines
    assert lines[-1] == "action:prompt_show"


def _lock_plr(result):
    plr, objs = _plr()
    plr.pending = _record()
    tc = objs['ff_toolchange']
    calls = objs.setdefault('lock_calls', [])
    if isinstance(result, Exception):
        def lock(drive=True):
            calls.append(drive)
            raise result
    else:
        def lock(drive=True):
            calls.append(drive)
            return result
    tc.lock_in_place = lock
    return plr, objs


@pytest.fixture
def resumable(monkeypatch):
    monkeypatch.setattr(m, 'check_resumable', lambda rec: (True, ''))


def test_lock_stops_the_resume_and_keeps_the_print_when_not_seated(resumable):
    plr, objs = _lock_plr({'tool': 1, 'unseated': [1], 'frame_before': None,
                           'gear_open': True})
    with pytest.raises(RuntimeError, match="unable to resume, T1 not seated"):
        plr.cmd_LOCK(FakeGcmd())
    raw = objs['gcode'].raw
    assert "// action:prompt_begin Unable to resume" in raw
    assert ("// action:prompt_footer_button Try again|POWER_LOSS_RESUME|"
            "primary") in raw
    assert plr.pending is not None and not plr.resuming
    assert not objs['gcode'].ran


def test_lock_reports_the_head_it_locked(resumable):
    plr, _ = _lock_plr({'tool': 1, 'unseated': [], 'frame_before': None,
                        'gear_open': False})
    gcmd = FakeGcmd()
    plr.cmd_LOCK(gcmd)
    assert gcmd.info == ["Power-loss recovery: T1 locked in place (tool"
                         " frame before: none)"]


def test_lock_with_every_head_docked_says_nothing(resumable):
    plr, _ = _lock_plr({'tool': -1, 'unseated': [], 'frame_before': None,
                        'gear_open': None})
    gcmd = FakeGcmd()
    plr.cmd_LOCK(gcmd)
    assert gcmd.info == []


def test_lock_turns_a_sensor_fault_into_an_error(resumable):
    plr, _ = _lock_plr(ValueError("cannot identify the mounted tool"))
    with pytest.raises(RuntimeError, match="cannot identify"):
        plr.cmd_LOCK(FakeGcmd())


# At power-on (Jason, 22/12/2026: "yes check lock, set bed to last temp, which
# is either going to work or it is not ... no recovery is guarenteed"): with a
# saved print waiting, the lock is checked first, then the bed goes back to
# the temperature it was printing at and is held there until Resume or
# Discard, so the part has the best chance of staying stuck down.


def _power_on(result, bed=65., resumable=True, monkeypatch=None):
    plr, objs = _lock_plr(result)
    plr.pending = _record(bed=bed)
    if monkeypatch is not None:
        monkeypatch.setattr(m, 'check_resumable',
                            lambda rec: (resumable, '' if resumable else 'gone'))
    gcmd = FakeGcmd()
    plr.cmd_POWER_ON(gcmd)
    return plr, objs, gcmd


SEATED = {'tool': 1, 'unseated': [], 'frame_before': None, 'gear_open': False}
UNSEATED = {'tool': 1, 'unseated': [1], 'frame_before': None,
            'gear_open': True}


def test_power_on_checks_the_lock_then_holds_the_bed(monkeypatch):
    plr, objs, gcmd = _power_on(SEATED, monkeypatch=monkeypatch)
    assert objs['lock_calls'] == [True]
    assert objs['gcode'].ran == [
        "SET_IDLE_TIMEOUT TIMEOUT=864000",
        "SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=65.0"]
    assert plr.power_on_locked
    assert any("T1 locked" in i for i in gcmd.info)
    assert any("bed held at 65" in i for i in gcmd.info)


def test_power_on_holds_the_bed_even_when_the_head_is_not_seated(monkeypatch):
    """The part on the bed does not care about the head: hold it anyway, and
    the dialog asks to push the head in."""
    plr, objs, _ = _power_on(UNSEATED, monkeypatch=monkeypatch)
    assert "SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=65.0" \
        in objs['gcode'].ran
    assert not plr.power_on_locked
    plr._show_prompt()
    assert "// action:prompt_begin Unable to resume" in objs['gcode'].raw
    assert "// action:prompt_begin Power loss" not in objs['gcode'].raw


def test_power_on_with_a_sensor_fault_still_holds_the_bed(monkeypatch):
    plr, objs, gcmd = _power_on(ValueError("cannot identify the mounted tool"),
                                monkeypatch=monkeypatch)
    assert "SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=65.0" \
        in objs['gcode'].ran
    assert not plr.power_on_locked
    assert any("cannot identify" in i for i in gcmd.info)


def test_power_on_with_a_cold_bed_heats_nothing(monkeypatch):
    plr, objs, _ = _power_on(SEATED, bed=0., monkeypatch=monkeypatch)
    assert objs['gcode'].ran == []
    assert objs['lock_calls'] == [True]


def test_power_on_does_nothing_for_a_print_that_cannot_be_resumed(
        monkeypatch):
    plr, objs, _ = _power_on(SEATED, resumable=False, monkeypatch=monkeypatch)
    assert objs['lock_calls'] == [] and objs['gcode'].ran == []


def test_power_on_runs_once(monkeypatch):
    plr, objs, _ = _power_on(SEATED, monkeypatch=monkeypatch)
    plr.cmd_POWER_ON(FakeGcmd())
    assert objs['lock_calls'] == [True]


def test_the_resume_does_not_drive_a_cam_locked_at_power_on(resumable):
    """Jason, 21/12/2026: "you can not drive a cam further on next try unless
    1st did not do the job". Locked at power-on: the resume only checks."""
    plr, objs = _lock_plr(SEATED)
    plr.power_on_locked = True
    plr.cmd_LOCK(FakeGcmd())
    assert objs['lock_calls'] == [False]
    assert not plr.power_on_locked


def test_try_again_after_a_failed_check_drives_the_lock(resumable):
    plr, objs = _lock_plr(UNSEATED)
    plr.power_on_locked = True
    with pytest.raises(RuntimeError):
        plr.cmd_LOCK(FakeGcmd())
    with pytest.raises(RuntimeError):
        plr.cmd_LOCK(FakeGcmd())
    assert objs['lock_calls'] == [False, True]


def test_ready_with_a_saved_print_runs_the_power_on_step(monkeypatch):
    plr, objs = _plr()
    objs['gcode_move'].set_move_transform = \
        lambda transform, force=False: FakeNext(objs['toolhead'])
    monkeypatch.setattr(m, 'read_record', lambda path: _record(bed=60.))
    monkeypatch.setattr(m, 'check_resumable', lambda rec: (True, ''))
    scripts = []
    objs['gcode'].run_script = scripts.append
    plr._ready()
    assert plr.power_on_timer is not None
    plr._power_on_tick(200.)
    assert scripts == ["_POWER_LOSS_POWER_ON"]


def test_the_dialog_says_the_bed_is_held():
    lines = m.prompt_lines(_record(bed=60.))
    assert "The bed is held at 60" in lines[2]
    assert "Continue printing?" in lines[2]


# The toolchanger side: lock_in_place, on the real ff_toolchange.py with the
# sensors and the lock switch faked.

TC_MODULE = (ROOT / "pkgs" / "klipper" / "payload" / "klipper" /
             "klippy" / "extras" / "ff_toolchange.py")


class FakeEndstop:
    def __init__(self, state):
        self.state = state

    def query_endstop(self, print_time):
        return self.state


def _toolchange(mounted=0, docked=None, gear_before=False, gear_after=False,
                grab_after=True):
    from types import SimpleNamespace
    spec = importlib.util.spec_from_file_location("ff_toolchange_lock",
                                                  TC_MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    tc = module.FFToolchange.__new__(module.FFToolchange)
    n = module.EXTRUDER_COUNT
    if docked is None:
        docked = [i for i in range(n) if i != mounted]
    sensors = {'dock%d' % i: i in docked for i in range(n)}
    sensors.update({'grab%d' % i: i == mounted for i in range(n)})
    switch = FakeEndstop(gear_before)
    query = SimpleNamespace(endstops=[(FakeEndstop(False), 'stepper_x'),
                                      (switch, 'manual_stepper gear_stepper')])
    toolhead = SimpleNamespace(get_last_move_time=lambda: 1.)
    objs = {'query_endstops': query, 'toolhead': toolhead}
    tc.printer = SimpleNamespace(
        lookup_object=lambda name, default=None: objs.get(name, default))
    tc.dock_sensors = ['dock%d' % i for i in range(n)]
    tc.grab_sensors = ['grab%d' % i for i in range(n)]
    tc.release_macro, tc.grab_macro = 'FF_MOTOR_RELEASE', 'FF_MOTOR_GRAB'
    tc.grab2_macro = 'FF_MOTOR_GRAB2'
    tc.gear_endstop = 'manual_stepper gear_stepper'
    tc.lock_finish_wait = 0.
    tc.gcode_transform = SimpleNamespace(tool=None)
    ran, frames, armed = [], [], []

    def run(script):
        ran.append(script)
        if script == 'FF_MOTOR_GRAB2':
            switch.state = gear_after
            if not grab_after:
                for i in range(n):
                    sensors['grab%d' % i] = False

    tc._sensor = lambda name, eventtime=None: sensors[name]
    tc._run = run
    tc._wait_moves = lambda: None
    tc._sleep = lambda seconds: None
    tc._poll_until = lambda check, timeout: bool(check())
    tc._extruder_name = lambda tool: ['extruder', 'extruder1', 'extruder2',
                                      'extruder3'][tool]
    tc._set_tool_frame = frames.append
    tc._arm_runout = armed.append
    return module, tc, ran, frames, armed


def test_lock_in_place_locks_the_head_where_it_is_and_puts_its_frame_on():
    _, tc, ran, frames, armed = _toolchange(mounted=0)
    result = tc.lock_in_place()
    assert result['tool'] == 0 and result['unseated'] == []
    assert result['frame_before'] is None and result['gear_open'] is False
    assert ran == ['FF_MOTOR_GRAB', 'FF_MOTOR_GRAB2',
                   'ACTIVATE_EXTRUDER EXTRUDER=extruder']
    assert frames == [0] and armed == [0]


def test_lock_in_place_waits_for_stage_1_before_sending_stage_2():
    """FF_MOTOR_GRAB no longer ends in M400 (the dock speed patch); the
    hold-current timer FF_MOTOR_GRAB2 starts must start with stage 2."""
    _, tc, ran, _, _ = _toolchange(mounted=0)
    tc._wait_moves = lambda: ran.append('WAIT')
    tc.lock_in_place()
    assert ran[:4] == ['WAIT', 'FF_MOTOR_GRAB', 'WAIT', 'FF_MOTOR_GRAB2']


def test_lock_in_place_never_releases_first():
    """A fully released head falls off the carriage (21/12/2026)."""
    for gear in (False, True):
        _, tc, ran, _, _ = _toolchange(mounted=2, gear_before=gear)
        tc.lock_in_place()
        assert 'FF_MOTOR_RELEASE' not in ran
        assert ran[0] == 'FF_MOTOR_GRAB'


def test_lock_in_place_is_not_seated_when_the_cam_stays_open():
    _, tc, ran, frames, armed = _toolchange(mounted=1, gear_before=True,
                                            gear_after=True)
    result = tc.lock_in_place()
    assert result['unseated'] == [1] and result['gear_open'] is True
    assert ran == ['FF_MOTOR_GRAB', 'FF_MOTOR_GRAB2']
    assert frames == [] and armed == []


def test_lock_in_place_is_not_seated_when_the_head_lets_go():
    _, tc, ran, frames, _ = _toolchange(mounted=1, grab_after=False)
    result = tc.lock_in_place()
    assert result['unseated'] == [1]
    assert frames == []


def test_a_head_off_its_dock_and_not_held_is_not_seated_and_nothing_moves():
    _, tc, ran, frames, _ = _toolchange(mounted=-1, docked=[0, 2, 3])
    result = tc.lock_in_place()
    assert result['tool'] == -1 and result['unseated'] == [1]
    assert ran == [] and frames == []


def test_every_head_docked_needs_no_lock():
    _, tc, ran, _, _ = _toolchange(mounted=-1, docked=[0, 1, 2, 3])
    result = tc.lock_in_place()
    assert result == {'tool': -1, 'unseated': [], 'frame_before': None,
                      'gear_open': None}
    assert ran == []


def test_lock_in_place_without_driving_only_checks_and_sets_the_frame():
    _, tc, ran, frames, armed = _toolchange(mounted=0)
    result = tc.lock_in_place(drive=False)
    assert result['unseated'] == []
    assert ran == ['ACTIVATE_EXTRUDER EXTRUDER=extruder']
    assert frames == [0] and armed == [0]


def test_lock_in_place_without_driving_reports_a_head_that_let_go():
    _, tc, ran, frames, _ = _toolchange(mounted=1, gear_before=True)
    result = tc.lock_in_place(drive=False)
    assert result['unseated'] == [1] and ran == [] and frames == []


def test_lock_in_place_refuses_a_state_it_cannot_explain():
    module, tc, ran, _, _ = _toolchange(mounted=0, docked=[0, 1, 2, 3])
    with pytest.raises(module.FFToolchangeError, match="impossible"):
        tc.lock_in_place()
    assert ran == []


def test_the_lock_switch_reads_none_when_it_is_not_configured():
    _, tc, _, _, _ = _toolchange()
    tc.gear_endstop = 'manual_stepper nothing'
    assert tc.gear_open() is None


# --------------------------------------------------------------------------
# Where the nozzle stopped: find_resume (Jason, 21/12/2026: "look at last
# saved code and usually add some as save is always a few seconds behind, so
# it would look forward for that counts coords in the next for seconds")


def _find(lines, nozzle, window=5., tolerance=2., **kw):
    rec = {'gcode': [10., 10., .2, 0.], 'position': 0, 'speed': 3000.,
           'speed_factor': 1., 'absolute_coordinates': True,
           'absolute_extrude': False, 'excluded': [], 'current_object': None}
    rec.update(kw)
    data = [ln.encode() + b'\n' for ln in lines]
    return m.find_resume(data, rec, nozzle, window, tolerance), data


LINE3 = ["G1 X20 Y10 E1", "G1 X30 Y10 E1", "G1 X30 Y20 E1"]


def test_find_finishes_the_line_the_nozzle_stopped_on():
    found, data = _find(LINE3, (25., 10.))
    assert found['position'] == len(data[0]) + len(data[1])
    assert found['gcode'] == pytest.approx([25., 10., .2, 1.5])
    assert found['lead_in'] == "G1 X30.0000 Y10.0000 E0.50000 F3000.0"
    assert found['found']['distance'] == pytest.approx(0.)


def test_find_stays_at_the_save_when_the_nozzle_is_there():
    found, _ = _find(LINE3, (10., 10.))
    assert found['position'] == 0 and found['lead_in'] is None


def test_find_at_the_end_of_a_line_starts_the_next():
    found, data = _find(LINE3, (30., 10.))
    assert found['position'] == len(data[0]) + len(data[1])
    assert found['lead_in'] is None
    assert found['gcode'] == pytest.approx([30., 10., .2, 2.])


def test_find_gives_up_when_nothing_passes_close():
    found, _ = _find(LINE3, (50., 50.))
    assert found is None


def test_find_in_an_absolute_e_file():
    found, _ = _find(["G1 X20 Y10 E6", "G1 X30 Y10 E7"], (25., 10.),
                     absolute_extrude=True, gcode=[10., 10., .2, 5.])
    assert found['gcode'][3] == pytest.approx(6.5)
    assert found['lead_in'] == "G1 X30.0000 Y10.0000 E7.00000 F3000.0"


def test_find_looks_only_a_few_seconds_ahead():
    slow = ["G1 X20 Y10 E1 F600", "G1 X30 Y10 E1", "G1 X30 Y20 E1"]
    assert _find(slow, (30., 15.), window=1.5)[0] is None
    assert _find(slow, (30., 15.), window=5.)[0] is not None


def test_find_does_not_look_past_a_tool_change():
    found, _ = _find(["G1 X20 Y10 E1", "T1", "G1 X20 Y30 E1"], (20., 20.))
    assert found is None


def test_find_skips_moves_of_an_excluded_object():
    lines = ["EXCLUDE_OBJECT_START NAME=B", "G1 X50 Y10 E1",
             "EXCLUDE_OBJECT_END NAME=B", "G1 X50 Y30 E1"]
    assert _find(lines, (40., 10.), excluded=['B'])[0] is None
    assert _find(lines, (40., 10.))[0] is not None


def test_find_finishes_an_arc_with_short_moves():
    # Clockwise from (10,10) to (30,10) round (20,10): over the top, (20,20).
    found, data = _find(["G2 X30 Y10 I10 J0 E1"], (20., 20.))
    assert found['position'] == len(data[0])
    assert found['gcode'][:2] == pytest.approx([20., 20.], abs=.05)
    lead = found['lead_in'].split('\n')
    assert len(lead) > 3
    assert lead[-1].startswith("G1 X30.0000 Y10.0000 ")
    given = sum(float(ln.split(' E')[1].split()[0]) for ln in lead)
    assert given == pytest.approx(.5, abs=.02)


def test_find_starts_a_layer_change_move_from_its_start():
    found, data = _find(["G1 X20 Y10 E1", "G1 X30 Y10 Z0.4 E1"], (25., 10.))
    assert found['position'] == len(data[0])
    assert found['lead_in'] is None
    assert found['gcode'] == pytest.approx([20., 10., .2, 1.])


def test_find_follows_a_relative_coordinate_file():
    found, data = _find(["G1 X10 E1", "G1 X10 E1"], (25., 10.),
                        absolute_coordinates=False)
    assert found['position'] == len(data[0]) + len(data[1])
    assert found['gcode'][:2] == pytest.approx([25., 10.])


def test_find_takes_the_first_pass_when_a_layer_up_crosses_the_same_spot():
    # A small layer: the next one runs over (25,10) again inside the window,
    # a hair closer to the count. The first pass wins; the save is behind.
    lines = ["G1 X30 Y10 E1", "G1 X10 Y10 Z0.4", "G1 X30 Y10.01 E1"]
    found, data = _find(lines, (25., 10.004))
    assert found['position'] == len(data[0])
    assert found['gcode'][2] == pytest.approx(.2)


def test_find_does_not_take_an_earlier_pass_that_is_only_near():
    # The wall before passes 0.1 mm off the nozzle: it is a different line,
    # the one the nozzle sits on wins.
    lines = ["G1 X30 Y10.1 E1", "G1 X30 Y10 F30000", "G1 X10 Y10 E1"]
    found, data = _find(lines, (20., 10.), gcode=[10., 10.1, .2, 0.])
    assert found['position'] == sum(len(d) for d in data)
    assert found['gcode'][:2] == pytest.approx([20., 10.])


def test_find_matches_a_tight_arc_closely():
    # Radius 0.5 mm: half-millimetre chords would sit 0.06 mm off the arc.
    found, _ = _find(["G2 X11 Y10 I0.5 J0 E1"], (10.5, 10.5))
    assert found['found']['distance'] < .005


# The count: _POWER_LOSS_MARK_XY before the X/Y home, _POWER_LOSS_FIND after.


class FakeStepper:
    def __init__(self, name, step_dist=.0125):
        self.name = name
        self.step_dist = step_dist
        self.mcu = 0
        self.offset = 0.

    def get_name(self):
        return self.name

    def get_mcu_position(self):
        return self.mcu

    def mcu_to_commanded_position(self, mcu_pos):
        return mcu_pos * self.step_dist - self.offset


class FakeCoreXY:
    def __init__(self):
        self.steppers = [FakeStepper('stepper_x'), FakeStepper('stepper_y'),
                         FakeStepper('stepper_z', .0004)]

    def get_steppers(self):
        return self.steppers

    def calc_position(self, positions):
        a, b = positions['stepper_x'], positions['stepper_y']
        return [.5 * (a + b), .5 * (a - b), positions['stepper_z']]


def test_find_counts_where_the_nozzle_sat_and_carries_on_from_there(tmp_path):
    plr, objs = _plr()
    kin = FakeCoreXY()
    toolhead = objs['toolhead']
    toolhead.get_kinematics = lambda: kin
    toolhead.wait_moves = lambda: None
    gcode_file = tmp_path / 'part.gcode'
    gcode_file.write_bytes(b"G1 X130.5 Y100.25 E1\nG1 X130.5 Y110 E1\n")
    plr.pending = _record(file=str(gcode_file), position=0,
                          gcode=[120.5, 100.25, 12.4, 0.],
                          machine=[121.0, 99.0, 15.7], speed=3000.,
                          speed_factor=1., absolute_coordinates=True,
                          absolute_extrude=False)
    # The nozzle sat at machine X126 Y99 when the power came back: in
    # step counts from wherever the counters stood (boot = 0 here).
    # The counters stand anywhere at power-on (777 / -333 here).
    sat_x, sat_y = 126.0, 99.0
    a, b = kin.steppers[0], kin.steppers[1]
    a.mcu = 777 + round((sat_x + sat_y) / a.step_dist)
    b.mcu = -333 + round((sat_x - sat_y) / b.step_dist)
    plr.cmd_MARK_XY(FakeGcmd())
    # The home drives the head to X0 Y0 (a = b = 0 in the homed frame) and
    # Klipper re-zeroes the frame there: the counters keep counting.
    a.mcu, b.mcu = 777, -333
    a.offset, b.offset = 777 * a.step_dist, -333 * b.step_dist
    gcmd = FakeGcmd()
    plr.cmd_FIND(gcmd)
    rec = plr.pending
    assert rec['nozzle'] == pytest.approx([126.0, 99.0])
    assert "the nozzle was at X126.000 Y99.000" in gcmd.info[0]
    assert rec['position'] == len(b"G1 X130.5 Y100.25 E1\n")
    assert rec['gcode'] == pytest.approx([125.5, 100.25, 12.4, .5])
    assert rec['lead_in'] == "G1 X130.5000 Y100.2500 E0.50000 F3000.0"
    assert "carrying on from byte 21" in gcmd.info[1]


def test_find_keeps_the_save_when_the_nozzle_is_nowhere_near(tmp_path):
    plr, objs = _plr()
    kin = FakeCoreXY()
    objs['toolhead'].get_kinematics = lambda: kin
    objs['toolhead'].wait_moves = lambda: None
    gcode_file = tmp_path / 'part.gcode'
    gcode_file.write_bytes(b"G1 X130.5 Y100.25 E1\n")
    plr.pending = _record(file=str(gcode_file), position=0,
                          gcode=[120.5, 100.25, 12.4, 0.],
                          machine=[121.0, 99.0, 15.7])
    a, b = kin.steppers[0], kin.steppers[1]
    a.mcu = round((50. + 50.) / a.step_dist)
    b.mcu = 0
    plr.cmd_MARK_XY(FakeGcmd())
    gcmd = FakeGcmd()
    plr.cmd_FIND(gcmd)
    assert plr.pending['position'] == 0
    assert 'lead_in' not in plr.pending
    assert "carrying on from the save" in gcmd.info[1]


# --------------------------------------------------------------------------
# Print time, filament and layer carried across the power cut (Jason,
# 22/12/2026: "time, time printing so far etc, the more the better, if it can
# do what it just did repeatedly we need all info"). Seen on the first good
# resume: the print clock started again at 0 while the progress counted the
# whole file, so every screen said 14 min left with ~40 to go.

from lib.klipper_pin import pinned_file  # noqa: E402

_PRINT_STATS = pinned_file("extras/print_stats.py")


class _E:
    def __init__(self, e):
        self.e = e


class _PSGcodeMove:
    """What print_stats reads from gcode_move: the toolhead-side E."""
    def __init__(self):
        self.e = 0.

    def get_status(self, eventtime=None):
        return {'position': _E(self.e), 'extrude_factor': 1.}


class _PSPrinter:
    def __init__(self, reactor):
        self.reactor = reactor
        self.gm = _PSGcodeMove()
        self.gcode = FakeGcode()

    def load_object(self, config, name):
        return self.gm

    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name):
        return self.gcode

    def register_event_handler(self, event, cb):
        pass


class _PSConfig:
    def __init__(self, printer):
        self.printer = printer

    def get_printer(self):
        return self.printer


def _with_real_stats(record):
    """The module with Klipper's own print_stats (the pinned file)."""
    if _PRINT_STATS is None:
        pytest.skip("pinned klipper tarball not fetched (make vendor)")
    spec = importlib.util.spec_from_file_location("ps_pinned_plr",
                                                  _PRINT_STATS)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    plr, objs = _plr()
    ps = mod.load_config(_PSConfig(_PSPrinter(plr.printer.reactor)))
    plr.print_stats = ps
    plr.pending = record
    return plr, ps


def _cut_record(**kw):
    rec = _record(print_duration=603., total_duration=640.,
                  filament_used=1500., layer=55, total_layers=399,
                  power_cuts=0)
    rec.update(kw)
    return rec


def test_the_record_keeps_the_print_time_filament_and_cuts():
    plr, objs = _plr()
    _run_to_saved(plr, objs)
    objs['toolhead'].mcu.print_time = 10.5
    plr._update(plr.printer.reactor.now)
    rec = plr.writer.writes[0]
    assert rec['print_duration'] == 60.
    assert rec['total_duration'] == 75.
    assert rec['filament_used'] == 812.5
    assert rec['power_cuts'] == 0


def test_the_resume_clock_starts_at_the_first_resume_press(monkeypatch):
    plr, objs = _plr()
    monkeypatch.setattr(m, 'check_resumable', lambda rec: (True, ''))
    plr.pending = _cut_record()
    reactor = plr.printer.reactor
    plr.cmd_LOCK(FakeGcmd())
    started = reactor.now
    reactor.now += 30.                           # Try again later
    plr.cmd_LOCK(FakeGcmd())
    assert plr.resume_started == started


@pytest.mark.parametrize("sd_first", [False, True])
def test_the_resume_carries_the_print_time_and_filament_on(sd_first):
    # sd_first: virtual_sdcard's work timer (print_stats.note_start) ran
    # before _POWER_LOSS_STATS instead of after; the answer is the same.
    plr, ps = _with_real_stats(_cut_record())
    reactor = plr.printer.reactor
    plr.resume_started = reactor.now
    reactor.now += 300.                          # lock, heat, home, prime
    ps.set_current_file('part.gcode')            # M23
    if sd_first:
        ps.note_start()
    plr.cmd_STATS(FakeGcmd())
    if not sd_first:
        ps.note_start()                          # M24's work timer
    reactor.now += 60.
    ps.gcode_move.e = 20.                        # 20 mm printed since
    s = ps.get_status(reactor.now)
    assert s['print_duration'] == pytest.approx(603. + 60.)
    assert s['total_duration'] == pytest.approx(640. + 300. + 60.)
    assert s['filament_used'] == pytest.approx(1520.)
    assert s['state'] == 'printing'


def test_the_resume_puts_the_layer_count_back():
    plr, ps = _with_real_stats(_cut_record())
    plr.resume_started = plr.printer.reactor.now
    ps.set_current_file('part.gcode')
    plr.cmd_STATS(FakeGcmd())
    assert ("SET_PRINT_STATS_INFO TOTAL_LAYER=399 CURRENT_LAYER=55"
            in plr.gcode.ran)


def test_the_resume_says_what_it_put_back():
    plr, ps = _with_real_stats(_cut_record())
    plr.resume_started = plr.printer.reactor.now
    ps.set_current_file('part.gcode')
    gcmd = FakeGcmd()
    plr.cmd_STATS(gcmd)
    assert gcmd.info == ["Power-loss recovery: print time 10m03s, filament"
                         " 1.50 m and layer 55 of 399 put back (power cut 1"
                         " of this print)"]


def test_a_second_cut_saves_both_print_times_and_counts_two():
    plr, ps = _with_real_stats(_cut_record())
    reactor = plr.printer.reactor
    plr.resume_started = reactor.now
    plr.resuming = True
    ps.set_current_file('part.gcode')
    plr.cmd_STATS(FakeGcmd())
    ps.note_start()
    assert plr.power_cuts == 1
    reactor.now += 120.
    ps.gcode_move.e = 30.
    s = ps.get_status(reactor.now)
    rec = plr._record({'position': 9, 'gcode': [0., 0., 7., 0.],
                       'machine': [0., 0., 10.], 'extruder': 'extruder'},
                      s, reactor.now)
    assert rec['print_duration'] == pytest.approx(603. + 120.)
    assert rec['filament_used'] == pytest.approx(1530.)
    assert rec['power_cuts'] == 1


def test_a_new_print_starts_the_cut_count_again():
    plr, objs = _plr()
    plr.power_cuts = 2
    _print(plr)
    assert plr.power_cuts == 0


def test_no_print_time_to_put_back_without_a_saved_print():
    plr, ps = _with_real_stats(None)
    ps.set_current_file('part.gcode')
    gcmd = FakeGcmd()
    plr.cmd_STATS(gcmd)
    assert ps.print_start_time is None
    assert not gcmd.info
