"""Creator 5 print-file metadata tests."""

import importlib.util

import pytest

from lib.paths import ROOT


MODULE = (ROOT / "pkgs" / "klipper" / "payload" / "klipper" /
          "klippy" / "extras" / "ff_print.py")


def _load_module():
    spec = importlib.util.spec_from_file_location("ff_print_test", MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_automatic_prime_tower_brim_is_resolved_from_moves(tmp_path):
    gcode = tmp_path / "automatic-brim.gcode"
    gcode.write_text(
        """T0
;TYPE:Prime tower
G1 X9.645 Y195.626
G1 X37.645
G1 Y222.646
G1 X9.645
G1 Y195.626
; WIPE_TOWER_BRIM_START
G1 X9.199 Y195.180
G1 X38.091
G1 Y223.092
G1 X7.413 Y193.394
G1 X39.877
G1 Y224.878
G1 X7.413
G1 Y193.394
; WIPE_TOWER_BRIM_END
; wipe_tower_x = 16.4744
; wipe_tower_y = 221.74
; prime_tower_width = 28
; prime_tower_brim_width = -1
; wipe_tower_rotation_angle = 0
""",
        encoding="utf-8")

    metadata = _load_module()._parse_metadata(str(gcode))

    assert metadata["prime_tower_brim"] == pytest.approx(2.232)
    assert metadata["prime_tower_outer_min_x"] == pytest.approx(7.413)
    assert metadata["prime_tower_outer_max_x"] == pytest.approx(39.877)
    assert metadata["prime_tower_outer_min_y"] == pytest.approx(193.394)
    assert metadata["prime_tower_outer_max_y"] == pytest.approx(224.878)


_TOWER_BLOCK = """;TYPE:Prime tower
G1 X9.645 Y195.626
G1 X37.645
G1 Y222.646
G1 X9.645
G1 Y195.626
; WIPE_TOWER_BRIM_START
G1 X7.413 Y193.394
G1 X39.877
G1 Y224.878
G1 X7.413
G1 Y193.394
; WIPE_TOWER_BRIM_END
"""


def _tower_file(path, filler_bytes, enabled):
    """A file whose tower outline sits past filler_bytes of moves, so only a
    streaming scan can reach it, with Orca's settings block at the end."""
    filler = "G1 X100 Y100 E0.1\n"
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("T0\n")
        fh.write(filler * (filler_bytes // len(filler) + 1))
        fh.write(_TOWER_BLOCK)
        fh.write("; enable_prime_tower = %d\n" % enabled)
        fh.write("; wipe_tower_x = 16.4744\n; wipe_tower_y = 221.74\n"
                 "; prime_tower_width = 28\n; prime_tower_brim_width = 2\n")


def test_switched_off_tower_is_not_scanned_for(tmp_path):
    module = _load_module()
    gcode = tmp_path / "single-colour.gcode"
    _tower_file(gcode, module.HEAD_BYTES * 2, enabled=0)

    metadata = module._parse_metadata(str(gcode))

    assert metadata["prime_tower_x"] == pytest.approx(16.4744)
    assert "prime_tower_depth" not in metadata


def test_switched_on_tower_past_the_head_is_still_found(tmp_path):
    module = _load_module()
    gcode = tmp_path / "multi-colour.gcode"
    _tower_file(gcode, module.HEAD_BYTES * 2, enabled=1)

    metadata = module._parse_metadata(str(gcode))

    assert metadata["prime_tower_depth"] == pytest.approx(27.02)


def test_tower_scan_stops_at_the_limit(tmp_path):
    module = _load_module()
    gcode = tmp_path / "deep-tower.gcode"
    _tower_file(gcode, module.SCAN_LIMIT_BYTES + 1024, enabled=1)

    metadata = module._parse_metadata(str(gcode))

    assert metadata["prime_tower_x"] == pytest.approx(16.4744)
    assert "prime_tower_depth" not in metadata


def test_tallest_point_and_print_order_are_read(tmp_path):
    module = _load_module()
    by_layer = tmp_path / "by-layer.gcode"
    by_layer.write_text("; HEADER_BLOCK_START\n; max_z_height: 34.02\n"
                        "; HEADER_BLOCK_END\nT0\nG1 X1\n"
                        "; print_sequence = by layer\n"
                        "; enable_prime_tower = 0\n", encoding="utf-8")
    by_object = tmp_path / "by-object.gcode"
    by_object.write_text("; max_z_height: 48.2\nT0\nG1 X1\n"
                         "; print_sequence = by object\n"
                         "; enable_prime_tower = 1\n", encoding="utf-8")

    layer = module._parse_metadata(str(by_layer))
    obj = module._parse_metadata(str(by_object))

    assert layer["max_z"] == pytest.approx(34.02)
    assert layer["by_object"] is False
    assert obj["max_z"] == pytest.approx(48.2)
    assert obj["by_object"] is True
    assert layer["prime_tower"] is False
    assert obj["prime_tower"] is True


def test_file_without_print_order_leaves_it_unknown(tmp_path):
    module = _load_module()
    gcode = tmp_path / "plain.gcode"
    gcode.write_text("T0\nG1 X1\n", encoding="utf-8")

    metadata = module._parse_metadata(str(gcode))

    assert "max_z" not in metadata
    assert "by_object" not in metadata
    assert "prime_tower" not in metadata


def _make_3mf(path,plate_gcode="M140 S60\nM104 S210\nT0\n;HEIGHT:0.2\nG1 X1\n",
              extra_plates=None, include_gcode=True):
    """Build a minimal OrcaSlicer-style .3mf (a ZIP with the plate g-code
    under Metadata/)."""
    import zipfile
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("3D/3dmodel.model", "<model/>")
        archive.writestr("Metadata/plate_1.png", b"\x89PNG")
        archive.writestr("Metadata/project_settings.config", "{}")
        if include_gcode:
            archive.writestr("Metadata/plate_1.gcode", plate_gcode)
            archive.writestr("Metadata/plate_1.gcode.md5", "deadbeef")
        for name, body in (extra_plates or {}).items():
            archive.writestr("Metadata/%s" % name, body)


def test_unwrap_3mf_extracts_plate_gcode(tmp_path):
    module = _load_module()
    src = tmp_path / "temperature_tower_PLA_55m52s.gcode.3mf"
    _make_3mf(str(src))

    out = module._unwrap_3mf(str(src))

    assert out == str(tmp_path / "temperature_tower_PLA_55m52s.gcode")
    assert "T0" in (tmp_path / "temperature_tower_PLA_55m52s.gcode").read_text()
    # The extracted plain g-code parses as real metadata.
    metadata = module._parse_metadata(out)
    assert metadata["bed"] == 60
    assert metadata["nozzle"] == 210
    assert metadata["tool"] == 0


def test_unwrap_3mf_passes_plain_gcode_through(tmp_path):
    module = _load_module()
    plain = tmp_path / "already.gcode"
    plain.write_text("T0\n")
    assert module._unwrap_3mf(str(plain)) == str(plain)


def test_unwrap_3mf_without_gcode_returns_none(tmp_path):
    module = _load_module()
    src = tmp_path / "project.3mf"
    _make_3mf(str(src), include_gcode=False)
    assert module._unwrap_3mf(str(src)) is None


def test_unwrap_3mf_reuses_up_to_date_extraction(tmp_path):
    module = _load_module()
    src = tmp_path / "x.gcode.3mf"
    _make_3mf(str(src))
    first = module._unwrap_3mf(str(src))
    target = tmp_path / "x.gcode"
    target.write_text("; hand-edited, newer than the .3mf\nT1\n")
    # Second call must not clobber the newer extraction.
    assert module._unwrap_3mf(str(src)) == first
    assert "hand-edited" in target.read_text()


def test_unwrap_3mf_bare_suffix_names_gcode(tmp_path):
    module = _load_module()
    src = tmp_path / "model.3mf"
    _make_3mf(str(src))
    out = module._unwrap_3mf(str(src))
    assert out == str(tmp_path / "model.gcode")
