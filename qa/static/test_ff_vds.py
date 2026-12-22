"""The VDS filament dryer (ff_vds.py, ff-vds.cfg, strata-vds-fw).

Jason, 22/12/2026: "leave it stock and add presets to strata"; "strata needs
to be able to update it". Our own code. The protocol was read out of
FlashForge's VDS firmware and the stock application, and the replies used
below are the ones a real VDS gave on Jason's printer (22/12/2026): its
version before and after the update, its status and its settings.
"""

import importlib.util

import pytest

from lib.paths import ROOT

pytestmark = pytest.mark.static

EXTRA = (ROOT / "pkgs" / "klipper" / "payload" / "klipper" / "klippy" /
         "extras" / "ff_vds.py")
FLASHER = ROOT / "pkgs" / "board-firmware" / "payload" / "bin" / "strata-vds-fw.py"
CFG = ROOT / "pkgs" / "klipper-config" / "payload" / "config" / "ff-vds.cfg"
BASE = ROOT / "pkgs" / "klipper-config" / "payload" / "config" / "printer.base.cfg"
RECIPE = ROOT / "pkgs" / "board-firmware" / "build.sh"


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


v = _load(EXTRA, "ff_vds_test")
fw = _load(FLASHER, "strata_vds_fw_test")

# What Jason's VDS said, 22/12/2026
M16_OLD = "M16 ok. V1.0.3_2026.9.28_Alpha"
M16_NEW = "M16 ok. V1.0.5_2026.10.22_Alpha"
M14_IDLE = "M14 ok. 0 A:0 0 31 28 0 0 60 0 0 0 0 B:0 0 33 30 0 0 60 0 0 0 0 "
M22 = "M22 ok. 50 30 1 1 50 480 60 480 80 480 "


# --------------------------------------------------------------------------
# Replies


def test_the_real_status_reply_reads_both_chambers():
    st = v.parse_status(M14_IDLE)
    assert st['screen_fault'] is False
    assert st['A'] == {'state': 'idle', 'run_type': 'none', 'humidity': 31,
                       'temperature': 28, 'remaining': 0, 'keep_dry': False,
                       'lifetime_minutes': 60, 'faults': []}
    assert st['B']['humidity'] == 33 and st['B']['temperature'] == 30


def test_a_drying_chamber_with_a_fan_fault():
    st = v.parse_status("M14 ok. 0 A:2 2 20 65 431 0 70 0 0 0 1 "
                        "B:3 2 25 40 120 1 60 0 0 0 0")
    assert st['A']['state'] == 'drying' and st['A']['remaining'] == 431
    assert st['A']['faults'] == ['fan']
    assert st['B']['state'] == 'paused' and st['B']['keep_dry'] is True


@pytest.mark.parametrize("line", [
    "", "M14 ok.Boot", "Boot", "M16 ok. V1.0.5",
    "M14 ok. 0 A:0 0 31 28 0 0 60 0 0 0 B:0 0 33 30 0 0 60 0 0 0 0",  # 10 in A
    "M14 ok. 0 A:0 0 31 28 0 0 60 0 0 0 0",                           # no B
    "M14 ok. x A:0 0 31 28 0 0 60 0 0 0 0 B:0 0 33 30 0 0 60 0 0 0 0",
])
def test_anything_but_a_whole_status_reply_is_refused(line):
    assert v.parse_status(line) is None


def test_versions_and_settings():
    assert v.parse_version(M16_OLD) == (1, 0, 3)
    assert v.parse_version(M16_NEW) == (1, 0, 5)
    assert v.parse_version("M16 ok. V1.0.2") == (1, 0, 2)
    assert v.parse_version("M14 ok.Boot") is None
    assert v.parse_settings(M22) == [50, 30, 1, 1, 50, 480, 60, 480, 80, 480]
    assert v.parse_settings("M22 ok. 1 2 3") is None


# --------------------------------------------------------------------------
# Presets


class FakeConfigError(Exception):
    pass


class FakeConfig:
    error = FakeConfigError

    def __init__(self, opts=None, printer=None):
        self.opts = dict(opts or {})
        self.printer = printer

    def get_printer(self):
        return self.printer

    def get(self, name, default=None):
        return self.opts.get(name, default)

    def getfloat(self, name, default=None, **kw):
        return float(self.opts.get(name, default))

    def get_prefix_options(self, prefix):
        return [o for o in self.opts if o.startswith(prefix)]


def test_flashforges_25_presets_are_the_defaults():
    p = v.FFVds._load_presets(FakeConfig())
    assert len(p) == 25
    names = [x[0] for x in p]
    assert names[:3] == ['PLA', 'PETG', 'TPU'] and names[-1] == 'Other'
    d = dict((x[0], x[1:]) for x in p)
    assert d['PLA'] == (50, 480, 55)
    assert d['PETG'] == (65, 480, 75)
    assert d['TPU'] == (70, 720, 80)
    assert d['ABS'] == (80, 720, 85)
    assert d['PPS-CF'] == (85, 720, 85)


def test_printer_cfg_changes_a_preset_and_adds_one():
    p = v.FFVds._load_presets(FakeConfig({
        'preset_petg': '60, 360, 75', 'preset_pla-cf': '55,500',
        'preset_my_nylon': '75, 720, 85'}))
    d = dict((x[0], x[1:]) for x in p)
    assert d['PETG'] == (60, 360, 75)
    assert d['PLA-CF'] == (55, 500, 85)      # max defaults to the VDS's 85
    assert d['MY_NYLON'] == (75, 720, 85)
    assert len(p) == 26


@pytest.mark.parametrize("text", [
    "90, 480, 85", "50, 480, 90", "44, 480", "60, 59", "60, 2881",
    "60, 480, 55", "60", "a, b"])
def test_a_preset_outside_what_the_vds_takes_is_refused(text):
    with pytest.raises((FakeConfigError, ValueError)):
        v.FFVds._load_presets(FakeConfig({'preset_x': text}))


def test_the_newest_vds_firmware_in_the_folder_is_picked(tmp_path):
    for n in ("VDS_V1.0.2_0.hex", "VDS_V1.0.5_0.hex", "VDS_V1.0.10.hex",
              "notes.txt", "VDS_V1.hex"):
        (tmp_path / n).write_text("")
    path, ver = v.newest_firmware(str(tmp_path))
    assert ver == (1, 0, 10) and path.endswith("VDS_V1.0.10.hex")
    assert v.newest_firmware(str(tmp_path / "none")) == (None, None)


# --------------------------------------------------------------------------
# The G-code layer, against a fake printer and a fake VDS


class FakeGcmdError(Exception):
    pass


class FakeGcmd:
    error = FakeGcmdError

    def __init__(self, **params):
        self.params = dict((k.upper(), str(x)) for k, x in params.items())
        self.info = []

    def get(self, name, default=None):
        return self.params.get(name, default)

    def _num(self, conv, name, default, minval=None, maxval=None, above=None):
        if name not in self.params:
            return default
        val = conv(self.params[name])
        if minval is not None and val < minval:
            raise FakeGcmdError("%s below %s" % (name, minval))
        if maxval is not None and val > maxval:
            raise FakeGcmdError("%s above %s" % (name, maxval))
        if above is not None and val <= above:
            raise FakeGcmdError("%s not above %s" % (name, above))
        return val

    def get_int(self, name, default=None, **kw):
        return self._num(int, name, default, **kw)

    def get_float(self, name, default=None, **kw):
        return self._num(float, name, default, **kw)

    def respond_info(self, msg):
        self.info.append(msg)


class FakeReactor:
    NOW = 0.
    NEVER = 9e15

    def __init__(self):
        self.t = 100.

    def monotonic(self):
        return self.t

    def pause(self, waketime):
        self.t = max(self.t, waketime)

    def register_timer(self, cb, waketime=NEVER):
        class T:
            pass
        t = T()
        t.waketime = waketime
        return t

    def update_timer(self, t, waketime):
        t.waketime = waketime


class FakePrintStats:
    state = 'standby'

    def get_status(self, eventtime):
        return {'state': self.state}


class FakePrinter:
    def __init__(self):
        self.reactor = FakeReactor()
        self.commands = {}
        self.print_stats = FakePrintStats()
        printer = self

        class Gcode:
            def register_command(self, name, fn, desc=None):
                printer.commands[name] = fn
        self.gcode = Gcode()

    def get_reactor(self):
        return self.reactor

    def register_event_handler(self, *a):
        pass

    def lookup_object(self, name, default=None):
        return {'gcode': self.gcode,
                'print_stats': self.print_stats}.get(name, default)


def _vds(replies, opts=None):
    """An FFVds whose transact() answers from `replies` (command -> reply or
    a list of replies in turn) and records what was sent."""
    printer = FakePrinter()
    d = v.FFVds(FakeConfig(opts or {}, printer))
    d.sent = []

    def transact(cmd):
        d.sent.append(cmd)
        word = cmd.split()[0]
        r = replies.get(word)
        if isinstance(r, list):
            r = r.pop(0) if r else None
        if word == 'M14' and r:
            d.status = v.parse_status(r)
        return r
    d.transact = transact
    d.last_good = printer.reactor.t
    d.version = (1, 0, 5)
    return d


DRYING_A = "M14 ok. 0 A:2 2 30 60 480 0 60 0 0 0 0 B:0 0 33 30 0 0 60 0 0 0 0"
DRYING_AB = "M14 ok. 0 A:2 2 30 60 480 0 60 0 0 0 0 B:2 2 33 60 480 0 60 0 0 0 0"


def test_dry_with_a_preset_sends_m10_and_checks_it_started():
    d = _vds({'M10': 'M10 ok.', 'M14': DRYING_A})
    g = FakeGcmd(chamber='A', material='petg')
    d.cmd_dry(g)
    assert d.sent == ['M10 C0 L65 S480', 'M14']
    assert d.started['A'] == ('PETG', 65, 480) and d.started['B'] is None
    assert 'PETG at 65 C for 8h 00m' in g.info[0]


def test_dry_both_chambers_with_own_temp_and_hours():
    d = _vds({'M10': 'M10 ok.', 'M14': DRYING_AB})
    d.cmd_dry(FakeGcmd(chamber='AB', temp=60, hours=6))
    assert d.sent[0] == 'M10 C2 L60 S360'
    assert d.started['A'] == d.started['B'] == ('custom', 60, 360)


def test_a_temperature_above_the_materials_highest_is_refused():
    d = _vds({'M10': 'M10 ok.'})
    with pytest.raises(FakeGcmdError):
        d.cmd_dry(FakeGcmd(chamber='A', material='PLA', temp=60))   # PLA max 55
    assert d.sent == []


@pytest.mark.parametrize("params", [
    dict(chamber='C', material='PLA'), dict(chamber='A'),
    dict(chamber='A', material='WOOD'), dict(chamber='A', temp=60, minutes=30),
    dict(chamber='A', temp=90, hours=4)])
def test_bad_dry_commands_send_nothing(params):
    d = _vds({'M10': 'M10 ok.'})
    with pytest.raises(FakeGcmdError):
        d.cmd_dry(FakeGcmd(**params))
    assert d.sent == []


def test_an_ok_start_that_did_not_start_is_reported_with_its_fault():
    """The VDS says "M10 ok." even when a fault blocks the start."""
    d = _vds({'M10': 'M10 ok.',
              'M14': "M14 ok. 0 A:0 0 30 25 0 0 60 0 1 0 0 "
                     "B:0 0 33 30 0 0 60 0 0 0 0"})
    with pytest.raises(FakeGcmdError) as e:
        d.cmd_dry(FakeGcmd(chamber='A', material='PLA'))
    assert 'chamber A did not start (fault: temperature sensor)' in str(e.value)
    assert d.last_error


def test_resume_restarts_with_the_minutes_left_at_the_started_temperature():
    paused = "M14 ok. 0 A:3 2 30 50 200 0 60 0 0 0 0 B:0 0 33 30 0 0 60 0 0 0 0"
    d = _vds({'M10': 'M10 ok.', 'M14': [paused, DRYING_A]})
    d.started['A'] = ('PETG', 65, 480)
    d.cmd_resume(FakeGcmd(chamber='A'))
    assert d.sent == ['M14', 'M10 C0 L65 S200', 'M14']


def test_resume_never_asks_the_vds_for_under_60_minutes():
    paused = "M14 ok. 0 A:3 2 30 50 12 0 60 0 0 0 0 B:0 0 33 30 0 0 60 0 0 0 0"
    d = _vds({'M10': 'M10 ok.', 'M14': [paused, DRYING_A]})
    d.started['A'] = ('PLA', 50, 480)
    d.cmd_resume(FakeGcmd(chamber='A'))
    assert 'M10 C0 L50 S60' in d.sent


def test_stop_pause_and_keep_dry():
    d = _vds({'M11': 'M11 ok.', 'M12': 'M12 ok.', 'M13': 'M13 ok.'})
    d.cmd_pause(FakeGcmd(chamber='B'))
    d.cmd_stop(FakeGcmd(chamber='AB'))
    d.cmd_keep_dry(FakeGcmd(chamber='A', enable=1))
    assert d.sent == ['M12 C1', 'M11 C2', 'M13 C0 L1']


SETTINGS = "M22 ok. 50 30 1 1 50 480 60 480 80 480"     # Jason's VDS, 22/12


def test_sound_off_writes_every_setting_back_with_only_the_buzzer_changed():
    """M21 needs all ten letters or the VDS ignores it; C is the tune played
    when drying finishes (FlashForge's own screen toggles the same letter)."""
    d = _vds({'M21': 'M21 ok.',
              'M22': [SETTINGS, "M22 ok. 50 30 0 1 50 480 60 480 80 480"]})
    g = FakeGcmd(enable=0)
    d.cmd_sound(g)
    assert d.sent == ['M22', 'M21 A50 B30 C0 D1 E50 F480 G60 H480 I80 J480',
                      'M22']
    assert d.settings == [50, 30, 0, 1, 50, 480, 60, 480, 80, 480]
    assert d.get_status(0)['sound'] is False
    assert 'sound off' in g.info[0]


def test_sound_on_and_the_status_shows_it():
    d = _vds({'M21': 'M21 ok.',
              'M22': ["M22 ok. 50 30 0 1 50 480 60 480 80 480", SETTINGS]})
    d.cmd_sound(FakeGcmd(enable=1))
    assert d.sent[1] == 'M21 A50 B30 C1 D1 E50 F480 G60 H480 I80 J480'
    assert d.get_status(0)['sound'] is True


def test_sound_is_an_error_when_the_vds_did_not_keep_it():
    d = _vds({'M21': 'M21 ok.', 'M22': [SETTINGS, SETTINGS]})
    with pytest.raises(FakeGcmdError):
        d.cmd_sound(FakeGcmd(enable=0))


def test_sound_sends_nothing_when_the_settings_cannot_be_read():
    d = _vds({'M21': 'M21 ok.'})
    with pytest.raises(FakeGcmdError):
        d.cmd_sound(FakeGcmd(enable=0))
    assert 'M21' not in ' '.join(d.sent)


def test_sound_is_unknown_until_the_settings_are_read():
    d = _vds({})
    assert d.get_status(0)['sound'] is None


def test_no_reply_is_an_error_not_a_silent_success():
    d = _vds({})
    with pytest.raises(FakeGcmdError):
        d.cmd_stop(FakeGcmd(chamber='A'))


def test_commands_refuse_when_no_vds_answers():
    d = _vds({'M11': 'M11 ok.'})
    d.last_good = None
    with pytest.raises(FakeGcmdError) as e:
        d.cmd_stop(FakeGcmd(chamber='A'))
    assert 'no dryer answering' in str(e.value)


def test_the_update_refuses_while_printing_and_when_current(tmp_path):
    (tmp_path / "VDS_V1.0.5_0.hex").write_text("")
    d = _vds({}, {'firmware_dir': str(tmp_path)})
    d.printer.print_stats.state = 'printing'
    with pytest.raises(FakeGcmdError) as e:
        d.cmd_update(FakeGcmd())
    assert 'print' in str(e.value)
    d.printer.print_stats.state = 'standby'
    d.version = (1, 0, 5)
    with pytest.raises(FakeGcmdError) as e:
        d.cmd_update(FakeGcmd())
    assert 'already on V1.0.5' in str(e.value)


def test_an_older_vds_shows_the_update():
    d = _vds({})
    d.fw_version = (1, 0, 5)
    d.version = (1, 0, 3)
    assert d.update_available()
    st = d.get_status(d.reactor.t)
    assert st['update_available'] and st['version'] == 'V1.0.3'
    assert st['firmware_version'] == 'V1.0.5'
    assert len(st['presets']) == 25


def test_the_flashers_progress_lines_drive_the_status():
    d = _vds({})
    d._update_line("PROGRESS 10/29")
    assert d.update_progress == 34 and 'writing 10 of 29' in d.update_message
    d._update_line("OK M16 ok. V1.0.5_2026.10.22_Alpha")
    assert d.update_message.startswith('OK')


# --------------------------------------------------------------------------
# The flasher (FlashForge's procedure)


def test_crc_is_crc16_xmodem():
    assert fw.crc16_xmodem(b"123456789") == 0x31C3


def _hex(path, base, data):
    lines = [":02000004%04X" % (base >> 16)]
    lines[0] += "%02X" % ((-sum(bytes.fromhex(lines[0][1:]))) & 0xFF)
    for off in range(0, len(data), 16):
        chunk = data[off:off + 16]
        a = (base + off) & 0xFFFF
        rec = bytes([len(chunk), a >> 8, a & 0xFF, 0]) + chunk
        lines.append(":" + rec.hex().upper() + "%02X" % ((-sum(rec)) & 0xFF))
    lines.append(":00000001FF")
    path.write_text("\n".join(lines) + "\n")


def test_frames_are_flashforges_layout(tmp_path):
    """The VDS_V1.0.5 image is 0x08005000..0x0800C070: 29 frames of 1030
    bytes, the last carrying 0x70."""
    data = bytes((i * 7) & 0xFF for i in range(0xC070 - 0x5000))
    h = tmp_path / "VDS_V1.0.5_0.hex"
    _hex(h, 0x08005000, data)
    lo, hi, blocks = fw.load_hex(str(h))
    assert (lo, hi, len(blocks)) == (0x08005000, 0x0800C070, 29)
    assert blocks[-1][2] == 0x70
    f = fw.frame(28, blocks[-1][1], blocks[-1][2])
    assert len(f) == 1030 and f[0] == 0x01 and f[1] == 28
    assert f[2:4] == (0x70).to_bytes(2, 'little')
    assert f[4:4 + 0x70] == data[-0x70:]
    assert set(f[4 + 0x70:1028]) == {0xFF}
    assert f[1028:1030] == fw.crc16_xmodem(blocks[-1][1]).to_bytes(2, 'little')


def test_a_bad_hex_is_refused_before_anything_is_sent(tmp_path):
    h = tmp_path / "bad.hex"
    h.write_text(":10500000FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF00\n")
    with pytest.raises(ValueError):
        fw.load_hex(str(h))


class FakeVdsPort:
    """The VDS as it behaved on 22/12/2026: answers M16 and M17, the
    bootloader ACKs the sync, takes longer than 5 s over the first frame, ACKs
    the rest and the end, then the new firmware answers M16."""
    log = []
    stage = ['app']

    def __init__(self):
        self.out = []
        self.pending = b''

    def close(self):
        pass

    def flush_in(self):
        self.pending = b''

    def write(self, data):
        FakeVdsPort.log.append(data)
        if data == b'M16\r\n':
            self.pending = (b'M16 ok. V1.0.5_2026.10.22_Alpha\r\n'
                            if FakeVdsPort.stage[0] == 'new'
                            else b'M16 ok. V1.0.3_2026.9.28_Alpha\r\n')
        elif data == b'M17\r\n':
            self.pending = b'M17 ok.\r\n'
            FakeVdsPort.stage[0] = 'boot'
        elif data == b'C':
            self.pending = b'\x06'
        elif data[:1] == b'\x01' and len(data) == 1030:
            self.pending = b'\x06'
        elif data == b'\x04':
            self.pending = b'\x06'
            FakeVdsPort.stage[0] = 'new'

    def read1(self, timeout):
        FakeVdsPort.waits.append(timeout)
        r, self.pending = self.pending[:1], self.pending[1:]
        return r

    def line(self, timeout):
        r, self.pending = self.pending, b''
        return r.decode().strip()

    def drain(self, first=3.0, quiet=0.02):
        self.pending = b''
        return b''

    def ask(self, cmd, timeout=2.0):
        self.flush_in()
        self.write(cmd.encode('ascii') + b'\r\n')
        return self.line(timeout)


def test_the_flasher_runs_flashforges_sequence(tmp_path, capsys):
    data = bytes(range(256)) * 9                    # 2304 bytes -> 3 frames
    h = tmp_path / "VDS_V1.0.5_0.hex"
    _hex(h, 0x08005000, data)
    FakeVdsPort.log = []
    FakeVdsPort.waits = []
    FakeVdsPort.stage = ['app']
    rc = fw.flash(str(h), port_factory=FakeVdsPort, sleep=lambda s: None)
    out = capsys.readouterr().out
    assert rc == 0, out
    log = FakeVdsPort.log
    assert log[0] == b'M16\r\n' and log[1] == b'M17\r\n' and log[2] == b'C'
    frames = [x for x in log if len(x) == 1030]
    assert [f[1] for f in frames] == [0, 1, 2]
    assert b'\x04' in log
    assert 'PROGRESS 3/3' in out and 'OK M16 ok. V1.0.5' in out
    # the first frame gets the long wait (the bootloader erases first)
    frame_waits = [w for w in FakeVdsPort.waits if w in (fw.FIRST_FRAME_WAIT,
                                                          fw.FRAME_WAIT)]
    assert frame_waits[1] == fw.FIRST_FRAME_WAIT


def test_the_flasher_stops_when_the_vds_does_not_answer(tmp_path, capsys):
    h = tmp_path / "VDS_V1.0.5_0.hex"
    _hex(h, 0x08005000, b'\x00' * 32)

    class Dead(FakeVdsPort):
        def write(self, data):
            FakeVdsPort.log.append(data)
    FakeVdsPort.log = []
    FakeVdsPort.waits = []
    rc = fw.flash(str(h), port_factory=Dead, sleep=lambda s: None)
    assert rc != 0
    assert b'M17\r\n' not in FakeVdsPort.log
    assert 'FAIL the VDS does not answer' in capsys.readouterr().out


# --------------------------------------------------------------------------
# Wiring


def test_the_config_is_included_and_declares_ff_vds():
    assert "[include ff-vds.cfg]" in BASE.read_text()
    assert "\n[ff_vds]\n" in CFG.read_text().replace("\r\n", "\n")


def test_the_package_carries_flashforges_pinned_vds_firmware():
    s = RECIPE.read_text()
    assert "VDS_HEX=VDS_V1.0.5_0.hex" in s
    assert ("VDS_SHA256=0f9804bd78b3fc15a17ac0915a994e1f542963caf5bb6463dd0f3e"
            "883f3b55b6") in s
    assert 'pkg_stage "$PWD/$PKG_WORK/vds" "board-firmware/vds"' in s


def test_the_driver_looks_where_the_package_puts_things():
    s = EXTRA.read_text()
    assert "'/usr/data/strata/board-firmware/vds'" in s
    assert "'/usr/data/strata/bin/strata-vds-fw'" in s


def test_the_next_command_waits_a_gap_after_a_reply(monkeypatch):
    """On the printer (22/12/2026) an M22 sent the instant the M16 reply ended
    was never answered: the VDS drops a reply while its last one is still
    going out. The next command now waits command_gap after a reply."""
    printer = FakePrinter()
    d = v.FFVds(FakeConfig({}, printer))
    sent = []
    monkeypatch.setattr(v.os, 'write', lambda fd, b: sent.append(b) or len(b))
    d._open = lambda: True
    d.fd = 99
    t = printer.reactor.t
    d.request('M16')
    d.request('M22')
    assert sent == [b'M16\r\n']
    d._line('M16 ok. V1.0.5_2026.10.22_Alpha', t + .01)
    assert sent == [b'M16\r\n']                  # not straight after the reply
    d._poll(t + .05)
    assert sent == [b'M16\r\n']
    d._poll(t + .12)
    assert sent == [b'M16\r\n', b'M22\r\n']
    d._line(M22.strip(), t + .2)
    assert d.settings == [50, 30, 1, 1, 50, 480, 60, 480, 80, 480]


def test_settings_missed_on_connect_are_asked_for_again(monkeypatch):
    printer = FakePrinter()
    d = v.FFVds(FakeConfig({}, printer))
    sent = []
    monkeypatch.setattr(v.os, 'write', lambda fd, b: sent.append(b) or len(b))
    d._open = lambda: True
    d.fd = 99
    t = printer.reactor.t
    d.last_good = t
    d._poll(t)
    assert sent == [b'M22\r\n']                  # then M14 after the reply
