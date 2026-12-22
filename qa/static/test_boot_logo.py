"""The boot-screen logo: drawn the right way up, and never at the text's cost.

ffscreen.py copies the logo into the framebuffer as pre-cut strips of bytes,
turned for the panel's rotation. A wrong offset there is invisible in the
code and obvious on the panel -- a mirrored or sideways picture, or bytes
written past a strip into the next row. These tests draw a picture whose
every pixel is different, read the buffer back the way the panel shows it,
and compare.
"""
import importlib.util
import struct
import sys

import pytest

from lib.paths import ROOT

pytestmark = pytest.mark.static

BIN = ROOT / "pkgs" / "strata-core" / "payload" / "bin"
SHIPPED_LOGO = (ROOT / "pkgs" / "strata-core" / "payload" / "etc" /
                "branding" / "boot-logo.bin")


def _load(name, path):
    sys.path.insert(0, str(BIN))
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.pop(0)


@pytest.fixture(scope="module")
def ffscreen():
    return _load("strata_ffscreen", BIN / "ffscreen.py")


def _logo_file(path, ffscreen, width, height):
    """A logo whose every pixel is distinct: (index, index>>8, 0x5A)."""
    pixels = bytearray()
    colours = []
    for index in range(width * height):
        rgb = (index & 0xFF, (index >> 8) & 0xFF, 0x5A)
        colours.append(rgb)
        pixels += bytes((rgb[2], rgb[1], rgb[0], 0xFF))
    path.write_bytes(ffscreen.LOGO_MAGIC + struct.pack("<HH", width, height)
                     + bytes(pixels))
    return colours


def _displayed(buf, screen, x, y):
    """The RGB the panel shows at LANDSCAPE (x, y) -- the inverse of _rect."""
    if screen.rotate == 90:
        bx, by = y, screen.buf_h - 1 - x
    elif screen.rotate == 270:
        bx, by = screen.buf_w - 1 - y, x
    else:
        bx, by = x, y
    offset = by * screen.stride + bx * 4
    blue, green, red = buf[offset], buf[offset + 1], buf[offset + 2]
    return red, green, blue


def _logo_origin(ffscreen, screen, height):
    """Where show() puts the logo on a frame with a bar and a note."""
    shift = max(0, ffscreen.LOGO_TOP + height + ffscreen.LOGO_GAP
                - int(screen.height * 0.30))
    title_y = int(screen.height * 0.30) + shift
    return title_y - ffscreen.LOGO_GAP - height


@pytest.mark.parametrize("rotate", [0, 90, 270])
def test_logo_lands_upright_on_every_rotation(ffscreen, tmp_path, rotate):
    width, height = 7, 5
    colours = _logo_file(tmp_path / "logo.bin", ffscreen, width, height)
    fb = tmp_path / "fb"
    fb.write_bytes(b"")
    screen = ffscreen.Screen(str(fb), geometry=(480, 800, 32), rotate=rotate,
                             logo=str(tmp_path / "logo.bin"))
    assert screen.ok and screen._logo is not None
    screen.show("STRATA FIRMWARE", "STARTING", "PLEASE WAIT", 0.5)
    buf = fb.read_bytes()
    assert len(buf) == screen.stride * screen.buf_h, "the frame changed size"

    left = (screen.width - width) // 2
    top = _logo_origin(ffscreen, screen, height)
    for row in range(height):
        for col in range(width):
            assert (_displayed(buf, screen, left + col, top + row)
                    == colours[row * width + col]), (rotate, col, row)
    # Nothing spills past the picture's edges.
    background = ffscreen.BACKGROUND
    for col in (-1, width):
        for row in range(height):
            assert _displayed(buf, screen, left + col, top + row) == background
    for row in (-1, height):
        for col in range(width):
            assert _displayed(buf, screen, left + col, top + row) == background


def test_the_logo_moves_the_text_down_not_over_it(ffscreen, tmp_path):
    _logo_file(tmp_path / "logo.bin", ffscreen, 100, 168)
    frames = {}
    for name, logo in (("with", str(tmp_path / "logo.bin")), ("without", None)):
        fb = tmp_path / name
        fb.write_bytes(b"")
        screen = ffscreen.Screen(str(fb), geometry=(480, 800, 32), logo=logo)
        screen.show("STRATA FIRMWARE", "STARTING", "PLEASE WAIT", 0.5)
        frames[name] = (screen, fb.read_bytes())

    def first_title_row(screen, buf):
        for y in range(screen.height):
            if any(_displayed(buf, screen, x, y) == ffscreen.TITLE
                   for x in range(0, screen.width, 2)):
                return y
        return None

    with_y = first_title_row(*frames["with"])
    without_y = first_title_row(*frames["without"])
    assert without_y is not None and with_y is not None
    assert with_y > without_y
    # The logo sits wholly above the title.
    screen = frames["with"][0]
    assert _logo_origin(ffscreen, screen, 168) + 168 <= with_y


@pytest.mark.parametrize("content", [
    b"",                                    # empty
    b"NOPE\x01\x00\x01\x00\x00\x00\x00\xff",  # wrong magic
    b"FFL1\x02\x00\x02\x00\x00\x00\x00\xff",  # says 2x2, holds one pixel
])
def test_a_broken_logo_file_means_no_logo_and_the_text_still_draws(
        ffscreen, tmp_path, content):
    (tmp_path / "logo.bin").write_bytes(content)
    fb = tmp_path / "fb"
    fb.write_bytes(b"")
    screen = ffscreen.Screen(str(fb), geometry=(480, 800, 32),
                             logo=str(tmp_path / "logo.bin"))
    assert screen.ok and screen._logo is None
    screen.show("STRATA FIRMWARE", "STARTING", "PLEASE WAIT", 0.5)
    assert len(fb.read_bytes()) == screen.stride * screen.buf_h


def test_a_missing_logo_file_is_no_logo(ffscreen, tmp_path):
    fb = tmp_path / "fb"
    fb.write_bytes(b"")
    screen = ffscreen.Screen(str(fb), geometry=(480, 800, 32),
                             logo=str(tmp_path / "absent.bin"))
    assert screen.ok and screen._logo is None


def test_a_short_panel_drops_the_logo_not_the_text(ffscreen, tmp_path):
    _logo_file(tmp_path / "logo.bin", ffscreen, 100, 168)
    fb = tmp_path / "fb"
    fb.write_bytes(b"")
    # Landscape 320x240: no room for 168 rows of logo above the column.
    screen = ffscreen.Screen(str(fb), geometry=(240, 320, 32),
                             logo=str(tmp_path / "logo.bin"))
    screen.show("STRATA FIRMWARE", "STARTING", "PLEASE WAIT", 0.5)
    buf = fb.read_bytes()
    assert len(buf) == screen.stride * screen.buf_h
    seen = {_displayed(buf, screen, x, y)
            for y in range(screen.height) for x in range(screen.width)}
    assert ffscreen.TITLE in seen
    # Every logo pixel has blue 0x5A; nothing in the palette does.
    assert not any(colour[2] == 0x5A for colour in seen)


def test_a_16_bit_panel_draws_without_the_logo(ffscreen, tmp_path):
    _logo_file(tmp_path / "logo.bin", ffscreen, 7, 5)
    fb = tmp_path / "fb"
    fb.write_bytes(b"")
    screen = ffscreen.Screen(str(fb), geometry=(480, 800, 16),
                             logo=str(tmp_path / "logo.bin"))
    assert screen.ok and screen._logo is None
    screen.show("STRATA FIRMWARE", "STARTING", "PLEASE WAIT", 0.5)
    assert len(fb.read_bytes()) == screen.stride * screen.buf_h


def test_the_shipped_logo_loads_and_is_blended_onto_the_background(ffscreen):
    logo = ffscreen.load_logo(str(SHIPPED_LOGO))
    assert logo is not None, "%s does not load" % SHIPPED_LOGO
    width, height, pixels = logo
    assert 0 < width <= 800 and 0 < height <= 200
    # The corners of the source are transparent, so they must come out as
    # exactly the screen's background -- if BACKGROUND changes, re-run
    # bin/make-boot-logo.py, or the logo sits in a visible box.
    blue, green, red = pixels[0], pixels[1], pixels[2]
    assert (red, green, blue) == ffscreen.BACKGROUND


def test_ff_startup_draws_the_shipped_logo(tmp_path):
    startup = _load("strata_ff_startup_logo", BIN / "ff-startup.py")
    assert startup.TITLE == "STRATA FIRMWARE"
    from pathlib import Path
    assert Path(startup.LOGO).resolve() == SHIPPED_LOGO.resolve()


def test_the_first_frame_matches_ff_startups(tmp_path):
    """firmwareExe paints the very first frame of every boot; ff-startup.py
    takes over seconds later. A different title or a missing logo there is
    the screen visibly changing its mind."""
    startup = _load("strata_ff_startup_first", BIN / "ff-startup.py")
    text = (ROOT / "pkgs" / "strata-core" / "payload" / "prog" /
            "firmwareExe").read_text()
    call = text[text.index("\nsplash --title"):]
    call = call[:call.index("\n\n")]
    assert '--title "%s"' % startup.TITLE in call, call
    assert "--logo $MODDIR/etc/branding/boot-logo.bin" in call, call
