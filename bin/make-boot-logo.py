#!/usr/bin/env python3
# Turn a PNG into the logo file the boot screen draws.
#
#     ./bin/make-boot-logo.py [SOURCE.png] [--height N] [--out FILE]
#
# The printer's python has no image library and the boot screen must not need
# one, so the picture is converted HERE, once, and the result is committed:
# cropped to what is not transparent, scaled to --height, blended onto the
# boot screen's own BACKGROUND (read out of ffscreen.py, so the two cannot
# drift), and written in the panel's B,G,R,X byte order. See ffscreen.LOGO_MAGIC
# for the layout. Needs Pillow; only this script does.
#
# Re-run it after changing the source picture or ffscreen.BACKGROUND, then
# ./bin/preview-boot-screen.py to look at the result.
import argparse
import importlib.util
import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE = os.path.join(ROOT, 'tools', 'branding',
                      'strata-firmware-geologic-v3.png')
OUT = os.path.join(ROOT, 'pkgs', 'strata-core', 'payload', 'etc', 'branding',
                   'boot-logo.bin')
HEIGHT = 168


def load_ffscreen():
    path = os.path.join(ROOT, 'pkgs', 'strata-core', 'payload', 'bin',
                        'ffscreen.py')
    spec = importlib.util.spec_from_file_location('ffscreen', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main(argv):
    parser = argparse.ArgumentParser(description='make the boot-screen logo')
    parser.add_argument('source', nargs='?', default=SOURCE)
    parser.add_argument('--height', type=int, default=HEIGHT)
    parser.add_argument('--out', default=OUT)
    args = parser.parse_args(argv)

    from PIL import Image

    ffscreen = load_ffscreen()
    picture = Image.open(args.source).convert('RGBA')
    box = picture.getchannel('A').getbbox()
    if box is None:
        raise SystemExit('%s is fully transparent' % args.source)
    picture = picture.crop(box)
    width = max(1, round(picture.width * args.height / picture.height))
    picture = picture.resize((width, args.height), Image.LANCZOS)

    backdrop = Image.new('RGBA', picture.size, ffscreen.BACKGROUND + (255,))
    flat = Image.alpha_composite(backdrop, picture).convert('RGB')

    rgb = flat.tobytes()
    count = len(rgb) // 3
    pixels = bytearray(count * 4)
    pixels[0::4] = rgb[2::3]
    pixels[1::4] = rgb[1::3]
    pixels[2::4] = rgb[0::3]
    pixels[3::4] = b'\xff' * count
    with open(args.out, 'wb') as fh:
        fh.write(ffscreen.LOGO_MAGIC)
        fh.write(struct.pack('<HH', width, args.height))
        fh.write(pixels)
    print('%s: %dx%d, %d bytes' % (args.out, width, args.height,
                                   8 + len(pixels)))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
