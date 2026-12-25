# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""A small EtherCAT master for the simulated controller.

Frames are built here from the specification (datagram header, working
counter, frame check sequence) and sent nibble by nibble into the model's
port; what the model sends back is parsed here again.  This side and the
RTL were written by the same hand from the same reading of the standard, so
agreement between them says the RTL does what was meant, not that what was
meant is right: a master from somebody else is run against the model for
that (see soem/).
"""
import os
import struct
import subprocess
import tempfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
# ESC_SIM: another build of the one-controller model, e.g. the one with the PDK's SRAM (build/esc_sim_sram)
SIM = os.environ.get("ESC_SIM") or os.path.join(HERE, "..", "build", "esc_sim")

NOP, APRD, APWR, APRW, FPRD, FPWR, FPRW, BRD, BWR, BRW, LRD, LWR, LRW, ARMW, FRMW = range(15)
INIT, PREOP, BOOT, SAFEOP, OP = 1, 2, 3, 4, 8


def crc8_sii(data):
    """The checksum of the EEPROM's first seven words: x^8 + x^2 + x + 1 from 0xFF."""
    c = 0xFF
    for b in data:
        c ^= b
        for _ in range(8):
            c = ((c << 1) ^ 0x07) & 0xFF if c & 0x80 else (c << 1) & 0xFF
    return c


def sii_image(pdi_ctrl=0x0080, pdi_cfg=0, ext=0, alias=0, vendor=0x00000C5C, product=1, revision=1,
              serial=0, bad_checksum=False, size=2048):
    """An EEPROM image: the controller's configuration words, the identity, and no categories."""
    w = [0] * 64
    w[0], w[1], w[2], w[3], w[4] = pdi_ctrl, pdi_cfg, 0, ext, alias
    raw = b"".join(struct.pack("<H", x) for x in w[:7])
    w[7] = crc8_sii(raw) ^ (0x55 if bad_checksum else 0)
    w[8], w[9] = vendor & 0xFFFF, vendor >> 16
    w[10], w[11] = product & 0xFFFF, product >> 16
    w[12], w[13] = revision & 0xFFFF, revision >> 16
    w[14], w[15] = serial & 0xFFFF, serial >> 16
    w[0x3E] = size * 8 // 1024 - 1
    w[0x3F] = 1
    img = b"".join(struct.pack("<H", x) for x in w) + struct.pack("<H", 0xFFFF)
    return img + b"\xff" * (size - len(img))


class Datagram:
    def __init__(self, cmd, adp=0, ado=0, data=b"", length=None, idx=0, laddr=None, more=None, circ=0):
        self.cmd, self.idx, self.adp, self.ado, self.circ = cmd, idx, adp, ado, circ
        if laddr is not None:
            self.adp, self.ado = laddr & 0xFFFF, laddr >> 16
        self.data = bytes(data) if length is None else bytes(data) + bytes(length - len(data))
        self.wkc, self.irq = 0, 0

    def pack(self, more):
        lf = len(self.data) | (self.circ << 14) | (0x8000 if more else 0)
        return (struct.pack("<BBHHHH", self.cmd, self.idx, self.adp, self.ado, lf, self.irq) + self.data +
                struct.pack("<H", self.wkc))

    def __repr__(self):
        return "Datagram(cmd=%d adp=%04x ado=%04x data=%s wkc=%d irq=%04x)" % (
            self.cmd, self.adp, self.ado, self.data.hex(), self.wkc, self.irq)


def build_frame(dgs, vlan=False, ethertype=0x88A4, src=b"\x02\x00\x00\x00\x00\x01", etype=1, fcs=True, pad=True):
    body = b"".join(d.pack(i < len(dgs) - 1) for i, d in enumerate(dgs))
    hdr = struct.pack("<H", len(body) | (etype << 12))
    f = b"\xff" * 6 + src + (b"\x81\x00\x00\x01" if vlan else b"") + struct.pack(">H", ethertype) + hdr + body
    if pad and len(f) < 60:
        f += bytes(60 - len(f))
    return f + struct.pack("<I", zlib.crc32(f)) if fcs else f


def parse_frame(f):
    """(datagrams, the check sequence is right, the source address) of an EtherCAT frame."""
    ok = len(f) >= 18 and zlib.crc32(f[:-4]) == struct.unpack("<I", f[-4:])[0]
    off = 12
    if f[12:14] == b"\x81\x00":
        off += 4
    if f[off:off + 2] != b"\x88\xa4":
        return [], ok, f[6:12]
    off += 4
    out = []
    while True:
        cmd, idx, adp, ado, lf, irq = struct.unpack("<BBHHHH", f[off:off + 10])
        n = lf & 0x7FF
        d = Datagram(cmd, adp, ado, f[off + 10:off + 10 + n], idx=idx, circ=(lf >> 14) & 1)
        d.irq = irq
        d.wkc = struct.unpack("<H", f[off + 10 + n:off + 12 + n])[0]
        out.append(d)
        off += 12 + n
        if not lf & 0x8000:
            return out, ok, f[6:12]


class Sim:
    """The model, on a pipe."""

    def __init__(self, eeprom=None, args=(), chain=False, prog=None):
        self.tmp = tempfile.NamedTemporaryFile("w", suffix=".hex", delete=False)
        img = sii_image() if eeprom is None else eeprom
        self.tmp.write(" ".join("%02x" % b for b in img))
        self.tmp.close()
        prog = prog or (os.path.join(HERE, "..", "build", "chain_sim") if chain else SIM)
        self.p = subprocess.Popen([prog, "+ee=" + self.tmp.name] + list(args), stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, universal_newlines=True, bufsize=1)
        self._answer()

    def _answer(self):
        lines = []
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise RuntimeError("the simulator stopped")
            line = line.strip()
            if line == "ok":
                return lines
            if line.startswith("error"):
                raise RuntimeError(line)
            lines.append(line)

    def cmd(self, text):
        self.p.stdin.write(text + "\n")
        self.p.stdin.flush()
        return self._answer()

    def close(self):
        try:
            self.p.stdin.write("quit\n")
            self.p.stdin.flush()
            self.p.wait(timeout=10)
        except Exception:
            self.p.kill()
        self.p.stdout.close()
        self.p.stdin.close()
        os.unlink(self.tmp.name)

    def run(self, ns):
        self.cmd("run %g" % ns)

    def idle(self, max_ns=4e6, quiet_ns=2000):
        self.cmd("idle %g %g" % (max_ns, quiet_ns))

    def rx(self, port, frame, **opts):
        self.cmd("rx %d %s %s" % (port, bytes(frame).hex(), " ".join("%s=%d" % kv for kv in opts.items())))

    def cap(self):
        """What the ports sent: [(port, time ns, nibbles, a start delimiter was found, a nibble left over, bytes)]."""
        out = []
        for line in self.cmd("cap"):
            t = line.split()
            out.append((int(t[1]), float(t[2]), int(t[3]), t[4] == "1", t[5] == "1",
                        bytes.fromhex(t[6]) if len(t) > 7 else b"", float(t[-1])))
        return out

    def link(self, port, up):
        self.cmd("link %d %d" % (port, 1 if up else 0))

    def ppm(self, port, ppm):
        self.cmd("ppm %d %g" % (port, ppm))

    def cfg(self, out_len, in_len):
        self.cmd("cfg %d %d" % (out_len, in_len))

    def pdi_r(self, addr, die=0):
        t = self.cmd("pdi r %x %d" % (addr, die))[0].split()
        return int(t[1], 16), int(t[2])

    def pdi_w(self, addr, data, die=0):
        t = self.cmd("pdi w %x %x %d" % (addr, data, die))[0].split()
        return int(t[2])

    def die_ppm(self, die, ppm):
        self.cmd("die %d ppm %g" % (die, ppm))

    def die_reset(self, die, on):
        self.cmd("die %d reset %d" % (die, 1 if on else 0))

    def lstat(self, die):
        """A die's link: up, its state, and counts of what was seen of it."""
        t = self.cmd("lstat %d" % die)[0].split()
        return dict(up=t[1] == "1", state=int(t[2]), ups=int(t[3]), downs=int(t[4]), bursts=int(t[5]),
                    tx_in_burst=int(t[6]), rx_in_busy=int(t[7]), min_lead=int(t[8]))

    def rx_start(self, port):
        """When the last frame given to a port's receiver began, ns."""
        return float(self.cmd("rxstart %d" % port)[0].split()[1])

    def stat(self, die=0):
        t = self.cmd("stat %d" % die)[0].split()
        f = int(t[3], 16)
        return dict(t=float(t[1]), al_status=int(t[2], 16), irq=bool(f & 1), op=bool(f & 2), wd=bool(f & 4),
                    soon=bool(f & 8), sm_evts=[int(x) for x in t[4:12]], ee_writes=int(t[12]))


class Master:
    """A master on the model's port 0."""

    def __init__(self, sim, port=0):
        self.sim, self.port, self.idx = sim, port, 0

    def xfer(self, dgs, expect_back=True, **opts):
        """Send the datagrams in one frame; the datagrams as they came back, or None."""
        if isinstance(dgs, Datagram):
            dgs = [dgs]
        for d in dgs:
            self.idx = (self.idx + 1) & 0xFF
            d.idx = self.idx
        self.sim.cap()
        self.sim.rx(self.port, build_frame(dgs), **opts)
        self.sim.idle()
        back = [c for c in self.sim.cap() if c[0] == self.port]
        if not back:
            if expect_back:
                raise AssertionError("no frame came back")
            return None
        port, t, nib, sfd, odd, data, t0 = back[-1]
        got, ok, src = parse_frame(data)
        if not ok or not sfd or odd:
            raise AssertionError("the frame that came back is damaged: %s" % data.hex())
        self.last_src = src
        return got

    def one(self, cmd, adp, ado, data=b"", length=None, **kw):
        d = self.xfer(Datagram(cmd, adp, ado, data, length, **kw))[0]
        return d.data, d.wkc

    def fprd(self, station, ado, length):
        return self.one(FPRD, station, ado, length=length)

    def fpwr(self, station, ado, data):
        return self.one(FPWR, station, ado, data)[1]

    def aprd(self, pos, ado, length):
        return self.one(APRD, (-pos) & 0xFFFF, ado, length=length)

    def apwr(self, pos, ado, data):
        return self.one(APWR, (-pos) & 0xFFFF, ado, data)[1]

    def brd(self, ado, length):
        return self.one(BRD, 0, ado, length=length)

    def bwr(self, ado, data):
        return self.one(BWR, 0, ado, data)[1]

    def rd16(self, station, ado):
        data, wkc = self.fprd(station, ado, 2)
        assert wkc == 1, "no answer reading 0x%04x" % ado
        return struct.unpack("<H", data)[0]

    def wr16(self, station, ado, value):
        assert self.fpwr(station, ado, struct.pack("<H", value)) == 1, "no answer writing 0x%04x" % ado

    # the SII, as a master reads and writes it
    def ee_wait(self, station, tries=2000):
        for _ in range(tries):
            st = self.rd16(station, 0x0502)
            if not st & 0x8000:
                return st
            self.sim.run(20000)
        raise AssertionError("the EEPROM interface stayed busy")

    def ee_read(self, station, word):
        self.ee_wait(station)
        assert self.fpwr(station, 0x0502, struct.pack("<HI", 0x0100, word)) == 1
        st = self.ee_wait(station)
        data, wkc = self.fprd(station, 0x0508, 4)
        return struct.unpack("<I", data)[0], st

    def ee_write(self, station, word, value):
        self.ee_wait(station)
        assert self.fpwr(station, 0x0502, struct.pack("<HIH", 0x0201, word, value)) == 1
        return self.ee_wait(station)

    def state(self, station, state, ack=False):
        """Ask for an AL state; (AL status, AL status code) after it."""
        self.wr16(station, 0x0120, state | (0x10 if ack else 0))
        return self.rd16(station, 0x0130), self.rd16(station, 0x0134)
