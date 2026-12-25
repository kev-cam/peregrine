# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Two dies joined die to die: the link comes up, carries frames between
clocks that differ, retrains only between frames, and a link that loses lock
closes its port."""
import os
import struct
import subprocess
import sys
import unittest

from ecat import BRD, FPRD, FPWR, LRW, Datagram, Master, Sim, build_frame, parse_frame
from test_pd import fmmu_set, sm_set

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import d2dcode                                                      # noqa: E402


class Chain(unittest.TestCase):
    PPM_B = 0

    def setUp(self):
        self.s = Sim(chain=True)
        self.s.link(0, 1)
        self.s.die_ppm(1, self.PPM_B)
        self.wait_up()
        self.m = Master(self.s)

    def tearDown(self):
        self.s.close()

    def wait_up(self, want=True, limit=40):
        for _ in range(limit):
            self.s.run(50000)
            if self.s.lstat(0)["up"] == want and self.s.lstat(1)["up"] == want:
                return
        self.fail("the link did not come %s" % ("up" if want else "down"))

    def address(self):
        self.assertEqual(self.m.apwr(0, 0x0010, struct.pack("<H", 0x1001)), 1)
        self.assertEqual(self.m.apwr(1, 0x0010, struct.pack("<H", 0x1002)), 1)

    def no_errors(self):
        for st in (0x1001, 0x1002):
            self.assertEqual(self.m.fprd(st, 0x0300, 12)[0], bytes(12), "error counters of %04x" % st)
        for die in (0, 1):
            ls = self.s.lstat(die)
            self.assertEqual((ls["tx_in_burst"], ls["rx_in_busy"]), (0, 0), "a burst met a frame at die %d" % die)


class TestCode(unittest.TestCase):
    def test_the_verilog_table_is_the_generators(self):
        with open(os.path.join(HERE, "..", "rtl", "d2d_code.vh")) as f:
            self.assertEqual(f.read(), d2dcode.verilog())

    def test_the_code(self):
        words = d2dcode.DATA + [d2dcode.IDLE, d2dcode.SYNC, d2dcode.TREQ] + d2dcode.TRAINS
        self.assertEqual(len(set(words)), 55)
        self.assertTrue(all(d2dcode.ones(w) == 4 for w in words))           # no DC on the line
        for w in words:                                                     # one wrong bit is always seen
            for b in range(8):
                self.assertEqual(d2dcode.decode(w ^ (1 << b))[0], "bad")
        for er in (0, 1):
            for dv in (0, 1):
                for d in range(16):
                    kind, e2, v2, d2 = d2dcode.decode(d2dcode.encode(er, dv, d))
                    self.assertEqual((kind, e2, v2, d2), ("data", er, dv, d) if (er or dv) else ("idle", 0, 0, 0))
        self.assertLessEqual(d2dcode.longest_run(), 5)
        for k in (d2dcode.IDLE, d2dcode.SYNC, d2dcode.TREQ):                # one bit position each
            self.assertEqual([r for r in range(8) if d2dcode.rot(k, r) in (d2dcode.IDLE, d2dcode.SYNC, d2dcode.TREQ)], [0])


class TestLink(Chain):
    def test_two_controllers_answer(self):
        self.assertEqual(self.m.brd(0x0000, 2), (b"\xc5\x01", 2))
        self.address()
        self.assertEqual(self.m.rd16(0x1001, 0x0110) & 0xFF30, 0x5A30)      # A: both ports open
        self.assertEqual(self.m.rd16(0x1002, 0x0110) & 0xFF30, 0x5610)      # B: its second port closed
        got = self.m.xfer([Datagram(FPRD, 0x1001, 0x0010, length=2), Datagram(FPRD, 0x1002, 0x0010, length=2)])
        self.assertEqual([(d.data, d.wkc) for d in got], [(b"\x01\x10", 1), (b"\x02\x10", 1)])
        self.no_errors()

    def test_every_nibble_crosses(self):
        self.address()
        data = bytes(range(256)) + bytes(255 - i for i in range(256))
        self.assertEqual(self.m.fpwr(0x1002, 0x1000, data), 1)
        self.assertEqual(self.m.fprd(0x1002, 0x1000, len(data)), (data, 1))
        self.no_errors()

    def test_process_data_on_the_far_die(self):
        self.address()
        m = self.m
        global_st = 0x1002
        import test_pd
        old, test_pd.ST = test_pd.ST, global_st
        try:
            sm_set(m, 0, 0x1000, 4, 0x64)
            sm_set(m, 1, 0x1010, 2, 0x20)
            fmmu_set(m, 0, 0x00010000, 4, 0x1000, 2)
            fmmu_set(m, 1, 0x00010004, 2, 0x1010, 1)
        finally:
            test_pd.ST = old
        for i, b in enumerate(b"\x5a\xa5"):
            self.s.pdi_w(0x1010 + i, b, die=1)
        got = m.xfer(Datagram(LRW, laddr=0x00010000, data=b"\x01\x02\x03\x04\x00\x00"))[0]
        self.assertEqual((got.data, got.wkc), (b"\x01\x02\x03\x04\x5a\xa5", 3))
        self.assertEqual(bytes(self.s.pdi_r(0x1000 + i, die=1)[0] for i in range(4)), b"\x01\x02\x03\x04")


class TestTraffic(Chain):
    def traffic(self, n=40, length=1486, gap=24):
        self.address()
        frames = [build_frame([Datagram(BRD, 0, 0x0000, length=length, idx=i & 0xFF)]) for i in range(n)]
        self.s.cap()
        for f in frames:
            self.s.rx(0, f, gap=gap)
        self.s.idle(max_ns=1e8)
        caps = [c for c in self.s.cap() if c[0] == 0]
        good = 0
        for c in caps:
            got, ok, src = parse_frame(c[5]) if c[3] and not c[4] and len(c[5]) > 60 else ([], False, b"")
            good += bool(ok and got and got[0].wkc == 2)
        return good

    def test_longest_frames_with_the_least_gap(self):
        before = self.s.lstat(0)["bursts"] + self.s.lstat(1)["bursts"]
        self.assertEqual(self.traffic(), 40)
        self.no_errors()
        # training went on in the gaps: 40 frames are 5 ms, and a burst is due every 41 us
        self.assertGreater(self.s.lstat(0)["bursts"] + self.s.lstat(1)["bursts"], before + 20)

    def test_short_frames_with_the_least_gap(self):
        self.assertEqual(self.traffic(n=400, length=10), 400)
        self.no_errors()
        self.assertEqual((self.s.lstat(0)["downs"], self.s.lstat(1)["downs"]), (0, 0))


class TestBurstsKeepClear(Chain):
    def lead(self, lag):
        self.address()
        self.m.bwr(0x0102, bytes([lag]))
        for i in range(60):
            self.s.rx(0, build_frame([Datagram(BRD, 0, 0, length=10 + 7 * i, idx=i)]), gap=24 + (i % 5))
        self.s.idle(max_ns=1e8)
        self.no_errors()
        return min(self.s.lstat(0)["min_lead"], self.s.lstat(1)["min_lead"])

    def test_a_frame_cannot_reach_a_transmitter_before_a_burst_is_over(self):
        # a burst and the words after it are 6 + 4, and one cycle to begin
        self.assertGreaterEqual(self.lead(3), 14)

    def test_nor_with_the_least_lag(self):
        self.assertGreaterEqual(self.lead(0), 11)


class TestClocksFast(TestTraffic):
    PPM_B = 200

    def test_short_frames_with_the_least_gap(self):
        pass


class TestClocksSlow(TestTraffic):
    PPM_B = -200

    def test_short_frames_with_the_least_gap(self):
        pass


class TestLossOfLock(Chain):
    def test_the_far_die_goes_away_and_comes_back(self):
        self.address()
        self.assertEqual(self.m.brd(0x0000, 2)[1], 2)
        self.s.die_reset(1, True)
        for _ in range(40):
            self.s.run(5000)
            if not self.s.lstat(0)["up"]:
                break
        self.assertFalse(self.s.lstat(0)["up"])
        self.s.run(20000)
        # the port is closed and frames turn round in front of it
        self.assertEqual(self.m.brd(0x0000, 2)[1], 1)
        self.assertEqual(self.m.rd16(0x1001, 0x0110) & 0xFF30, 0x5610)
        self.assertEqual(self.m.fprd(0x1001, 0x0310, 2)[0], b"\x00\x01")        # one link lost, at port 1
        self.s.die_reset(1, False)
        self.wait_up()
        self.assertEqual(self.m.brd(0x0000, 2)[1], 2)
        self.assertEqual(self.m.rd16(0x1001, 0x0110) & 0xFF30, 0x5A30)
        self.assertEqual(self.s.lstat(0)["downs"], 1)

    def test_the_near_die_goes_away(self):
        self.s.die_reset(0, True)
        for _ in range(40):
            self.s.run(5000)
            if not self.s.lstat(1)["up"]:
                break
        self.assertFalse(self.s.lstat(1)["up"])
        self.assertEqual(self.s.stat(1)["al_status"], 1)
        self.s.die_reset(0, False)
        self.wait_up()
        self.s.run(400000)                                  # die A reads its EEPROM again
        self.assertEqual(self.m.brd(0x0000, 2)[1], 2)

    def test_a_frame_under_way_when_the_link_goes(self):
        self.address()
        self.s.cap()
        self.s.rx(0, build_frame([Datagram(BRD, 0, 0x0000, length=1486)]))
        self.s.run(60000)                                   # the frame is half through
        self.s.die_reset(1, True)
        self.s.idle(max_ns=3e6)
        self.s.cap()
        # nothing is stuck: the next frame turns round at die A
        self.assertEqual(self.m.brd(0x0000, 2)[1], 1)


if __name__ == "__main__":
    unittest.main()
