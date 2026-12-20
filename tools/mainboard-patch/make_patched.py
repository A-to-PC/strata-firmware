"""Strata's mainboard firmware, made from FlashForge's stock mainBoardGD.hex
(control 1.3.3, FlashForge 2.0.2; the same file ships in control 1.2.9).

Two changes, nothing else:
  - the 198 Hz X/Y hum fix: a branch at 0x08000e04 (hook.S) into a 62-byte
    routine at 0x0800b200 (cave.S), in flash FlashForge leaves empty
  - the version string in the firmware's data dictionary,
    "?-20260529_142047-ubuntu" -> "?-20260529_142047-strata", re-packed to
    the same compressed length, so strata-board-fw can tell the boards apart

Every stock byte the patch replaces is checked before it is replaced, and the
dictionary must re-compress to FlashForge's exact bytes first, so a different
input file stops here instead of becoming a bad firmware.

Usage: make_patched.py IN.hex OUT.hex HOOK.bin CAVE.bin  (build.sh runs it)
"""
import sys
import zlib
BASE = 0x08000000

def read_hex(path):
    mem = {}; ext = 0; start = None
    for line in open(path).read().split():
        b = bytes.fromhex(line[1:]); n, a, t = b[0], (b[1] << 8) | b[2], b[3]
        assert (sum(b) & 0xff) == 0, line
        if t == 0:
            for i in range(n): mem[ext + a + i] = b[4 + i]
        elif t == 4: ext = ((b[4] << 8) | b[5]) << 16
        elif t == 5: start = int.from_bytes(b[4:8], 'big')
        elif t == 1: break
    return mem, start

def write_hex(path, mem, start):
    out = []; ext = None
    def rec(t, a, data):
        b = bytes([len(data), (a >> 8) & 0xff, a & 0xff, t]) + data
        out.append(':' + (b + bytes([(-sum(b)) & 0xff])).hex().upper())
    addrs = sorted(mem); i = 0
    while i < len(addrs):
        a0 = addrs[i] & ~0xf
        if (a0 >> 16) != ext:
            ext = a0 >> 16; rec(4, 0, ext.to_bytes(2, 'big'))
        data = bytes(mem.get(a0 + k, 0xff) for k in range(16))
        rec(0, a0 & 0xffff, data)
        while i < len(addrs) and addrs[i] < a0 + 16: i += 1
    if start is not None: rec(5, 0, start.to_bytes(4, 'big'))
    rec(1, 0, b'')
    # CRLF, as FlashForge's own .hex files are (and the file proven on the
    # printer, 18/12/2026, sha d05feaa4...)
    with open(path, 'w', newline='\r\n') as f:
        f.write('\n'.join(out) + '\n')

def put(mem, addr, data, expect=None):
    if expect is not None:
        got = bytes(mem[addr + i] for i in range(len(expect)))
        assert got == expect, (hex(addr), got.hex(), expect.hex())
    for i, x in enumerate(data): mem[addr + i] = x

mem, start = read_hex(sys.argv[1])
hook = open(sys.argv[3], 'rb').read()
cave = open(sys.argv[4], 'rb').read()
# the 26 stock bytes the hook replaces (0x08000e04..0x08000e1d)
stock = bytes.fromhex('94f87220bab300ee101a01ee100ab4f86a20 94f85c60b4f86830'.replace(' ', ''))
put(mem, 0x08000e04, hook, stock)
assert all(a not in mem for a in range(0x0800b200, 0x0800b200 + len(cave))), 'cave not empty'
put(mem, 0x0800b200, cave)
# keep the file one unbroken block like FlashForge's (ISPCommand has only ever
# been given unbroken mainboard files): fill the gap between the image end
# and the cave with 0xff, the value erased flash already holds
END = max(a for a in mem if a < 0x0800b200) + 1
assert END == 0x0800b1f0, hex(END)
for a in range(END, 0x0800b200):
    assert a not in mem
    mem[a] = 0xff
# version string inside the zlib data dictionary, same compressed length
OFF, L = 0x0800a1b0, 1986
z = bytes(mem[OFF + i] for i in range(L))
raw = zlib.decompress(z)
old, new = b'?-20260529_142047-ubuntu', b'?-20260529_142047-strata'
assert raw.count(old) == 1
c = zlib.compressobj(9, zlib.DEFLATED, 15, 9, 0)
assert c.compress(raw) + c.flush() == z, 'cannot reproduce the stock dictionary'
c = zlib.compressobj(9, zlib.DEFLATED, 15, 9, 0)
z2 = c.compress(raw.replace(old, new)) + c.flush()
assert len(z2) == L, len(z2)
put(mem, OFF, z2)
write_hex(sys.argv[2], mem, start)
print('written', sys.argv[2])
