#!/usr/bin/env python3
# strata-vds-fw -- update the FlashForge VDS dryer with FlashForge's own VDS
# firmware, the way the stock application does it.
#
#     strata-vds-fw version              ask the VDS its firmware version
#     strata-vds-fw flash <VDS_V*.hex>   flash it (ff_vds runs this)
#
# Jason, 22/12/2026: "strata needs to be able to update it" -- the VDS keeps
# FlashForge's firmware; this only puts FlashForge's newer VDS firmware on it.
#
# The procedure is the stock application's (firmwareExe AppUpdateThread),
# reverse engineered 22/12/2026 and proven on a printer the same day
# (V1.0.3 -> V1.0.5, 29 frames, about 25 s, no power cycle):
#
#   1. "M17" on the VDS's text port: it answers "M17 ok." and restarts into
#      its bootloader. Skipped when it is in the bootloader already (it then
#      answers text with "Boot").
#   2. Drain what the bootloader sends as it starts (up to 3 s, until 20 ms
#      of quiet).
#   3. Sync: send 0x43 ('C'), the bootloader answers 0x06; up to 4 tries.
#      0x07 means something the stock application treats as "do nothing".
#   4. The hex, cut into 1024-byte blocks filled with 0xFF, each sent as
#      01 <seq> <len lo> <len hi> <1024 bytes> <CRC-16/XMODEM lo> <hi>
#      (no address: the bootloader writes them in order from its own base),
#      each answered 0x06; anything else, the same frame once more.
#   5. 0x04 when all are sent, answered 0x06; the VDS starts its new firmware.
#
# The first frame takes longer: on the printer it was not answered within the
# stock 5 s and went through on the resend, so the bootloader is most likely
# erasing first. It gets FIRST_FRAME_WAIT here instead.
#
# Output, one line each, for ff_vds: "PROGRESS <n>/<total>", then
# "OK <version reply>" or "FAIL <reason>". Exit 0 only on OK.
#
# Copyright (C) 2026 A to PC
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os
import select
import sys
import time

try:
    import termios
except ImportError:                       # tests on a host without termios
    termios = None

DEV = os.environ.get('VDS_PORT', '/dev/ttyS3')
FRAME_WAIT = 5.0                          # stock
FIRST_FRAME_WAIT = 15.0                   # erase (see above)
SETTLE = 0.3                              # stock: 300 ms after each frame
ACK, NAK7, SOH, EOT, SYNC = 0x06, 0x07, 0x01, 0x04, 0x43


def say(msg):
    print(msg, flush=True)


def crc16_xmodem(data):
    crc = 0
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return crc


def load_hex(path):
    """Intel hex -> (low, high, [(address, 1024-byte block, used)]).
    Refuses a bad record checksum or a gap (FlashForge's VDS image is one
    unbroken range)."""
    mem, base = {}, 0
    with open(path) as f:
        for n, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            if line[0] != ':':
                raise ValueError('line %d: not Intel hex' % n)
            raw = bytes.fromhex(line[1:])
            if len(raw) < 5 or len(raw) != raw[0] + 5:
                raise ValueError('line %d: wrong length' % n)
            if sum(raw) & 0xFF:
                raise ValueError('line %d: checksum error' % n)
            addr, typ, data = (raw[1] << 8) | raw[2], raw[3], raw[4:-1]
            if typ == 0:
                for i, b in enumerate(data):
                    mem[base + addr + i] = b
            elif typ == 4:
                base = ((data[0] << 8) | data[1]) << 16
            elif typ == 1:
                break
    if not mem:
        raise ValueError('no data in the hex')
    lo = min(mem)
    hi = max(mem) + 1
    if hi - lo != len(mem):
        raise ValueError('the image has gaps (0x%x..0x%x)' % (lo, hi))
    blocks, a = [], lo
    while a < hi:
        used = min(1024, hi - a)
        blk = bytearray(b'\xff' * 1024)
        for i in range(used):
            blk[i] = mem[a + i]
        blocks.append((a, bytes(blk), used))
        a += used
    return lo, hi, blocks


def frame(seq, blk, used):
    return (bytes([SOH, seq & 0xFF]) + used.to_bytes(2, 'little') + blk
            + crc16_xmodem(blk).to_bytes(2, 'little'))


class Port:
    def __init__(self, dev=DEV):
        self.fd = os.open(dev, os.O_RDWR | os.O_NOCTTY)
        if termios is not None:
            a = termios.tcgetattr(self.fd)
            a[0] = 0
            a[1] = 0
            a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
            a[3] = 0
            a[4] = a[5] = termios.B115200
            a[6][termios.VMIN] = 0
            a[6][termios.VTIME] = 0
            termios.tcsetattr(self.fd, termios.TCSANOW, a)
            termios.tcflush(self.fd, termios.TCIOFLUSH)

    def close(self):
        os.close(self.fd)

    def flush_in(self):
        if termios is not None:
            termios.tcflush(self.fd, termios.TCIFLUSH)

    def write(self, data):
        while data:
            n = os.write(self.fd, data)
            data = data[n:]
        if termios is not None:
            termios.tcdrain(self.fd)

    def read_some(self, timeout):
        r, _, _ = select.select([self.fd], [], [], max(0., timeout))
        return os.read(self.fd, 4096) if r else b''

    def read1(self, timeout):
        r, _, _ = select.select([self.fd], [], [], max(0., timeout))
        return os.read(self.fd, 1) if r else b''

    def line(self, timeout):
        buf, end = b'', time.time() + timeout
        while time.time() < end and b'\n' not in buf:
            buf += self.read_some(end - time.time())
        return buf.decode('ascii', 'replace').strip()

    def drain(self, first=3.0, quiet=0.02):
        got = self.read_some(first)
        while got:
            more = self.read_some(quiet)
            if not more:
                break
            got += more
        return got

    def ask(self, cmd, timeout=2.0):
        self.flush_in()
        self.write(cmd.encode('ascii') + b'\r\n')
        return self.line(timeout)


def version(port):
    for _ in range(3):
        r = port.ask('M16')
        if r:
            return r
        time.sleep(0.1)
    return ''


def flash(path, port_factory=Port, sleep=time.sleep):
    try:
        lo, hi, blocks = load_hex(path)
    except (OSError, ValueError) as e:
        say('FAIL cannot read %s: %s' % (path, e))
        return 2
    total = len(blocks)
    say('FILE %s 0x%08x..0x%08x %d bytes %d frames'
        % (os.path.basename(path), lo, hi, hi - lo, total))
    port = port_factory()
    before = version(port)
    say('BEFORE %s' % (before or '(no reply)'))
    if 'Boot' not in before:
        if not before:
            port.close()
            say('FAIL the VDS does not answer')
            return 3
        port.flush_in()
        port.write(b'M17\r\n')
        r = port.line(2.0)
        say('M17 %s' % (r or '(no reply)'))
    port.close()
    port = port_factory()
    port.drain(3.0, 0.02)
    synced = False
    for _ in range(4):
        port.flush_in()
        port.write(bytes([SYNC]))
        b = port.read1(5.0)
        if b == bytes([ACK]):
            synced = True
            break
        if b == bytes([NAK7]):
            port.close()
            say('FAIL the bootloader answered 0x07 (stock flashes nothing '
                'on that)')
            return 4
    if not synced:
        port.close()
        say('FAIL no answer from the bootloader; nothing written (run again)')
        return 4
    for seq, (_, blk, used) in enumerate(blocks):
        f = frame(seq, blk, used)
        wait = FIRST_FRAME_WAIT if seq == 0 else FRAME_WAIT
        for attempt in range(2):
            port.write(f)
            sleep(SETTLE)
            if port.read1(wait) == bytes([ACK]):
                break
        else:
            port.close()
            say('FAIL frame %d of %d not taken; the VDS stays in its '
                'bootloader, run the update again' % (seq + 1, total))
            return 5
        say('PROGRESS %d/%d' % (seq + 1, total))
    port.write(bytes([EOT]))
    sleep(SETTLE)
    ok = port.read1(FRAME_WAIT) == bytes([ACK])
    port.close()
    if not ok:
        say('FAIL the bootloader did not confirm the end; run the update '
            'again')
        return 6
    sleep(3.0)
    port = port_factory()
    port.drain(1.0, 0.05)
    after = ''
    for _ in range(5):
        after = version(port)
        if after:
            break
        sleep(1.0)
    port.close()
    if not after or 'Boot' in after:
        say('FAIL written, but the VDS did not come back (%s)'
            % (after or 'no reply'))
        return 7
    say('OK %s' % after)
    return 0


def main(argv):
    if len(argv) >= 1 and argv[0] == 'version':
        port = Port()
        v = version(port)
        port.close()
        say(v or 'FAIL the VDS does not answer')
        return 0 if v else 3
    if len(argv) == 2 and argv[0] == 'flash':
        return flash(argv[1])
    say('usage: strata-vds-fw version | flash <VDS_V*.hex>')
    return 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
