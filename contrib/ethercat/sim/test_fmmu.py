# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""FMMUs that map bits: against a bit-by-bit account of what the standard asks
(fmmuref.py), for mappings drawn at random and for the ones masters make."""
import os
import random
import unittest

from ecat import FPRD, LRD, LRW, LWR, Datagram
from fmmuref import Fmmu, expect, needs
from test_pd import PD, ST, sm_set

BASE = 0x00010000                       # where the logical addresses of these tests are
MEM = 0x1000                            # and the physical ones: 80 bytes of plain process memory
SPAN = 80


class Bits(PD):
    def program(self, fmmus):
        for i in range(4):
            reg = fmmus[i].registers() if i < len(fmmus) else bytes(13)
            self.assertEqual(self.m.fpwr(ST, 0x0600 + 16 * i, reg), 1)

    def fill(self, rnd):
        data = bytes(rnd.randrange(256) for _ in range(SPAN))
        self.assertEqual(self.m.fpwr(ST, MEM, data), 1)
        return {MEM + i: b for i, b in enumerate(data)}

    def memory(self):
        data, wkc = self.m.fprd(ST, MEM, SPAN)
        self.assertEqual(wkc, 1)
        return {MEM + i: b for i, b in enumerate(data)}

    def lrw(self, cmd, laddr, data):
        got = self.m.xfer(Datagram(cmd, laddr=laddr, data=data))[0]
        return got.data, got.wkc


def draw(rnd):
    """Up to four FMMUs, each on 16 bytes of physical memory of its own, their
    logical bits anywhere in a few bytes: they may meet in a byte and overlap."""
    fmmus = []
    for i in range(rnd.randrange(1, 5)):
        kind = rnd.choice(("r", "w", "rw", "r", "w"))
        fmmus.append(Fmmu(BASE + rnd.randrange(0, 10), rnd.randrange(8), rnd.randrange(1, 41),
                          MEM + 16 * i + rnd.randrange(0, 8), rnd.randrange(8),
                          read="r" in kind, write="w" in kind, act=rnd.random() > 0.1))
    return fmmus


class TestAgainstTheBits(Bits):
    def trials(self, seed, count, cmds):
        rnd = random.Random(seed)
        done = skipped = 0
        while done < count:
            fmmus = draw(rnd)
            cmd = rnd.choice(cmds)
            laddr = BASE + rnd.randrange(-2, 9)
            data = bytes(rnd.randrange(256) for _ in range(rnd.randrange(1, 17)))
            if max(needs(fmmus, cmd, laddr, len(data))) > 2:
                skipped += 1                    # more than the controller does in a byte: tested apart
                continue
            self.program(fmmus)
            mem = self.fill(rnd)
            want, wkc, after = expect(fmmus, mem, cmd, laddr, data)
            got, got_wkc = self.lrw(cmd, laddr, data)
            where = "seed %d trial %d: cmd %d at %#x, %d bytes, FMMUs %s" % (
                seed, done, cmd, laddr, len(data),
                [(hex(f.ls), f.lsb, f.bits, hex(f.ps), f.psb, f.read, f.write, f.act) for f in fmmus])
            self.assertEqual(got.hex(), want.hex(), where)
            self.assertEqual(got_wkc, wkc, where)
            self.assertEqual(self.memory(), after, where)
            done += 1
        return skipped

    def test_reads(self):
        self.trials(1, 150, (LRD,))

    def test_writes(self):
        self.trials(2, 150, (LWR,))

    def test_both_at_once(self):
        skipped = self.trials(3, 200, (LRW,))
        self.assertLess(skipped, 200)           # what is left out is the lesser part

    def test_a_mix(self):
        self.trials(4, 150, (LRD, LWR, LRW))


    def test_several_datagrams_in_a_frame(self):
        """Each sees what the one before it wrote, and a read of the memory at
        the frame's end sees it all: the writes do not wait past a datagram."""
        rnd = random.Random(5)
        done = 0
        while done < 80:
            fmmus = draw(rnd)
            dgs = []
            for _ in range(rnd.randrange(2, 5)):
                dgs.append((rnd.choice((LRD, LWR, LRW)), BASE + rnd.randrange(-2, 9),
                            bytes(rnd.randrange(256) for _ in range(rnd.randrange(1, 13)))))
            if any(max(needs(fmmus, cmd, laddr, len(data))) > 2 for cmd, laddr, data in dgs):
                continue
            self.program(fmmus)
            mem = self.fill(rnd)
            back = self.m.xfer([Datagram(cmd, laddr=laddr, data=data, idx=i) for i, (cmd, laddr, data) in enumerate(dgs)]
                               + [Datagram(FPRD, adp=ST, ado=MEM, length=SPAN, idx=9)])
            where = "trial %d: %s, FMMUs %s" % (done, [(c, hex(a), d.hex()) for c, a, d in dgs], [
                (hex(f.ls), f.lsb, f.bits, hex(f.ps), f.psb, f.read, f.write, f.act) for f in fmmus])
            for (cmd, laddr, data), got in zip(dgs, back):
                want, wkc, mem = expect(fmmus, mem, cmd, laddr, data)
                self.assertEqual((got.data.hex(), got.wkc), (want.hex(), wkc), where)
            self.assertEqual(back[-1].wkc, 1, where)
            self.assertEqual({MEM + i: b for i, b in enumerate(back[-1].data)}, mem, where)
            done += 1


def parts(cmd, wkc):
    """(what the working counter says of the read, of the write)."""
    return (wkc & 1, wkc >> 1) if cmd == LRW else (wkc, 0) if cmd == LRD else (0, wkc)


class Honest(Bits):
    """Where the controller cannot do all a datagram asks, it may leave a
    direction undone, or half done, if it does not count it: what it counts
    is right to the bit."""

    def trial(self, rnd, fmmus, cmd, laddr, data):
        self.program(fmmus)
        mem = self.fill(rnd)
        want, wkc, after = expect(fmmus, mem, cmd, laddr, data)
        got, got_wkc = self.lrw(cmd, laddr, data)
        where = "cmd %d at %#x, data %s, FMMUs %s" % (cmd, laddr, data.hex(), [
            (hex(f.ls), f.lsb, f.bits, hex(f.ps), f.psb, f.read, f.write, f.act) for f in fmmus])
        (rd, wr), (rd_want, wr_want) = parts(cmd, got_wkc), parts(cmd, wkc)
        self.assertLessEqual(rd, rd_want, where)
        self.assertLessEqual(wr, wr_want, where)
        if rd == rd_want:
            self.assertEqual(got.hex(), want.hex(), where)
        if wr == wr_want:
            self.assertEqual(self.memory(), after, where)
        return rd < rd_want, wr < wr_want


class TestTooMuchInAByte(Honest):
    def test_what_is_not_served_is_not_counted(self):
        rnd = random.Random(6)
        done = short_r = short_w = 0
        while done < 120:
            fmmus = draw(rnd)
            cmd = rnd.choice((LRD, LWR, LRW))
            laddr = BASE + rnd.randrange(-2, 9)
            data = bytes(rnd.randrange(256) for _ in range(rnd.randrange(1, 17)))
            if max(needs(fmmus, cmd, laddr, len(data))) <= 2:
                continue
            r, w = self.trial(rnd, fmmus, cmd, laddr, data)
            short_r, short_w, done = short_r + r, short_w + w, done + 1
        self.assertGreater(short_r, 10)
        self.assertGreater(short_w, 10)


class TestAFullQueue(Honest):
    """The same controller with two places for the master's writes, where it
    has eight: writes that find the queue full are lost, and the datagram's
    working counter must not count the direction."""
    PROG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "build", "esc_sim_wq2")

    def test_writes_that_found_no_room_are_not_counted(self):
        rnd = random.Random(8)
        short = whole = 0
        for _ in range(250):
            fmmus = draw(rnd)
            cmd = rnd.choice((LWR, LRW, LRW))
            laddr = BASE + rnd.randrange(-2, 9)
            data = bytes(rnd.randrange(256) for _ in range(rnd.randrange(1, 17)))
            if max(needs(fmmus, cmd, laddr, len(data))) > 2:
                continue
            r, w = self.trial(rnd, fmmus, cmd, laddr, data)
            self.assertFalse(r)                 # the reads do not wait for anything
            short, whole = short + w, whole + (not w)
        self.assertGreater(short, 5)            # the queue was filled
        self.assertGreater(whole, 100)          # and is enough for most even so

    def test_a_long_mapping_needs_no_more_than_two_places(self):
        rnd = random.Random(9)
        f = Fmmu(BASE + 3, 5, 8 * 60 + 3, MEM + 2, 2, read=True, write=True)
        data = bytes(rnd.randrange(256) for _ in range(70))
        self.assertEqual(self.trial(rnd, [f], LRW, BASE, data), (False, False))


class TestWhatMastersMake(Bits):
    def test_the_feature_register_says_bits(self):
        self.assertEqual(self.m.fprd(ST, 0x0008, 1)[0][0] & 1, 0)

    def test_four_outputs_packed_after_another_slave_s(self):
        """Eight bits of outputs that begin at bit 4 of a logical byte, on a
        SyncManager of one byte: the two halves come in two logical bytes and
        are one write of the buffer."""
        self.assertEqual(sm_set(self.m, 0, 0x1000, 1, 0x64), 1)
        self.program([Fmmu(BASE, 4, 8, 0x1000, 0, write=True)])
        self.assertEqual(self.lrw(LWR, BASE, b"\xa5\x3c"), (b"\xa5\x3c", 1))
        self.assertEqual(self.s.stat()["sm_evts"][0], 1)
        self.assertEqual(self.s.pdi_r(0x1000), (0xCA, 0))
        self.assertEqual(self.lrw(LWR, BASE, b"\x1f\xf7"), (b"\x1f\xf7", 1))
        self.assertEqual(self.s.pdi_r(0x1000), (0x71, 0))
        self.assertEqual(self.s.stat()["sm_evts"][0], 2)

    def test_three_inputs_among_another_slave_s_bits(self):
        self.assertEqual(sm_set(self.m, 1, 0x1010, 1, 0x20), 1)
        self.program([Fmmu(BASE + 1, 2, 3, 0x1010, 0, read=True)])
        self.s.pdi_w(0x1010, 0b101)
        # the bits round them pass as they came
        self.assertEqual(self.lrw(LRD, BASE, b"\xff\xff\xff"), (bytes([0xFF, 0xFF & ~0b11100 | 0b10100, 0xFF]), 1))
        self.assertEqual(self.lrw(LRD, BASE, b"\x00\x00\x00"), (bytes([0x00, 0b10100, 0x00]), 1))
        self.assertEqual(self.lrw(LRW, BASE + 1, b"\x00"), (bytes([0b10100]), 1))

    def test_bits_written_leave_the_rest_of_the_byte(self):
        self.m.fpwr(ST, 0x1200, b"\xff\x00")
        self.program([Fmmu(BASE, 0, 3, 0x1200, 3, write=True), Fmmu(BASE, 3, 2, 0x1201, 6, write=True)])
        self.assertEqual(self.lrw(LWR, BASE, b"\x1a"), (b"\x1a", 1))            # 010 and 11
        self.assertEqual(self.m.fprd(ST, 0x1200, 2)[0], bytes([0xFF & ~0b111000 | 0b010000, 0b11000000]))

    def test_a_bit_of_a_register_in_the_process_image(self):
        """As masters map a SyncManager's status bit among the inputs."""
        sm_set(self.m, 0, 0x1000, 2, 0x64)
        self.program([Fmmu(BASE, 5, 1, 0x0805, 0, read=True)])
        self.assertEqual(self.lrw(LRD, BASE, b"\x00"), (b"\x00", 1))
        self.m.fpwr(ST, 0x1000, b"\x01\x02")                                    # written: its bit 0 is set
        self.assertEqual(self.lrw(LRD, BASE, b"\x00"), (b"\x20", 1))
        self.assertEqual(self.lrw(LRD, BASE, b"\xdf"), (b"\xff", 1))

    def test_a_register_is_not_written_bit_by_bit(self):
        self.program([Fmmu(BASE, 0, 4, 0x0200, 0, write=True)])
        self.assertEqual(self.lrw(LWR, BASE, b"\x0f"), (b"\x0f", 0))
        self.assertEqual(self.m.fprd(ST, 0x0200, 2)[0], b"\x00\x00")
        self.program([Fmmu(BASE, 0, 16, 0x0200, 0, write=True)])                # whole bytes are
        self.assertEqual(self.lrw(LWR, BASE, b"\x0c\x00"), (b"\x0c\x00", 1))
        self.assertEqual(self.m.fprd(ST, 0x0200, 2)[0], b"\x0c\x00")

    def test_more_than_a_byte_can_be_given_is_not_counted(self):
        """Three FMMUs that read, each from a physical byte of its own, meet in
        one logical byte: two are served, and the working counter says the
        read was not whole."""
        self.m.fpwr(ST, 0x1200, b"\xff\xff\xff")
        three = [Fmmu(BASE, 0, 2, 0x1200, 0, read=True), Fmmu(BASE, 2, 2, 0x1201, 0, read=True),
                 Fmmu(BASE, 4, 2, 0x1202, 0, read=True)]
        self.assertEqual(needs(three, LRD, BASE, 1), (3, 0))
        self.program(three)
        data, wkc = self.lrw(LRD, BASE, b"\x00")
        self.assertEqual((data, wkc), (b"\x0f", 0))
        # two of them are served whole
        self.program(three[:2])
        self.assertEqual(self.lrw(LRD, BASE, b"\x00"), (b"\x0f", 1))
        # and three that write
        three = [Fmmu(BASE, 0, 2, 0x1200, 0, write=True), Fmmu(BASE, 2, 2, 0x1201, 0, write=True),
                 Fmmu(BASE, 4, 2, 0x1202, 0, write=True)]
        self.program(three)
        self.m.fpwr(ST, 0x1200, b"\x00\x00\x00")
        self.assertEqual(self.lrw(LWR, BASE, b"\x3f")[1], 0)
        self.assertEqual(self.m.fprd(ST, 0x1200, 3)[0], b"\x03\x03\x00")

    def test_a_shifted_mapping_through_a_long_datagram(self):
        rnd = random.Random(7)
        f = Fmmu(BASE + 3, 5, 8 * 60 + 3, MEM + 2, 2, read=True, write=True)
        self.program([f])
        mem = self.fill(rnd)
        data = bytes(rnd.randrange(256) for _ in range(70))
        want, wkc, after = expect([f], mem, LRW, BASE, data)
        self.assertEqual(self.lrw(LRW, BASE, data), (want, 3))
        self.assertEqual(self.memory(), after)

    def test_a_syncmanager_under_shifted_bits(self):
        """Outputs of three bytes that begin at bit 3 of a logical byte, on a
        buffered SyncManager: four logical bytes carry them, the buffer is
        written once, and the application reads what was sent."""
        self.assertEqual(sm_set(self.m, 0, 0x1000, 3, 0x64), 1)
        f = Fmmu(BASE, 3, 24, 0x1000, 0, write=True)
        self.program([f])
        data = b"\x9c\x3a\xe5\x71"
        _, _, after = expect([f], {0x1000: 0, 0x1001: 0, 0x1002: 0}, LWR, BASE, data)
        self.assertEqual(self.lrw(LWR, BASE, data), (data, 1))
        self.assertEqual(self.s.stat()["sm_evts"][0], 1)
        self.assertEqual(bytes(self.s.pdi_r(0x1000 + i)[0] for i in range(3)),
                         bytes(after[0x1000 + i] for i in range(3)))
        # and inputs the same way
        self.assertEqual(sm_set(self.m, 1, 0x1010, 2, 0x20), 1)
        g = Fmmu(BASE + 8, 6, 16, 0x1010, 0, read=True)
        self.program([f, g])
        self.s.pdi_w(0x1010, 0xB7)
        self.s.pdi_w(0x1011, 0x4E)
        want, wkc, _ = expect([g], {0x1010: 0xB7, 0x1011: 0x4E}, LRD, BASE + 8, bytes(3))
        self.assertEqual(self.lrw(LRD, BASE + 8, bytes(3)), (want, 1))


if __name__ == "__main__":
    unittest.main()
