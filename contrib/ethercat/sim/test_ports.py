# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The ports: which way frames go, what a port without a link does, and how
far the two clocks at a port may differ."""
import struct
import unittest

from ecat import BRD, BWR, Datagram, Master, Sim, build_frame, parse_frame
from test_frames import Case


def dl_status(m):
    return struct.unpack("<H", m.brd(0x0110, 2)[0])[0]


class TestWay(Case):
    LINKS = (0, 1)

    def test_out_at_port_1_and_back_at_port_0(self):
        f = build_frame([Datagram(BRD, 0, 0x0004, length=2)])
        self.s.cap()
        self.s.rx(0, f)
        self.s.idle()
        caps = self.s.cap()
        self.assertEqual([c[0] for c in caps], [1])                # it left at port 1, processed
        got, ok, src = parse_frame(caps[0][5])
        self.assertTrue(ok)
        self.assertEqual((got[0].data, got[0].wkc, got[0].adp), (b"\x04\x04", 1, 1))
        # what comes in at port 1 leaves at port 0 as it is
        self.s.rx(1, caps[0][5])
        self.s.idle()
        caps2 = self.s.cap()
        self.assertEqual([c[0] for c in caps2], [0])
        self.assertEqual(caps2[0][5], caps[0][5])

    def test_dl_status(self):
        self.s.link(1, 0)
        self.s.run(2000)
        st = dl_status(self.m)
        self.assertEqual(st & 0x00F0, 0x0010)                      # a link at port 0 only
        self.assertEqual((st >> 8) & 0xFF, 0b01010110)             # port 0 open and talking, the rest closed
        self.s.link(1, 1)
        self.s.run(2000)
        self.s.cap()
        self.s.rx(0, build_frame([Datagram(BRD, 0, 0x0110, length=2)]))
        self.s.idle()
        got, ok, src = parse_frame(self.s.cap()[-1][5])
        st = struct.unpack("<H", got[0].data)[0]
        self.assertEqual(st & 0x00F0, 0x0030)
        self.assertEqual((st >> 8) & 0xFF, 0b01011010)

    def test_a_port_that_loses_its_link_closes(self):
        self.s.link(1, 0)
        self.s.run(2000)
        d, wkc = self.m.brd(0x0004, 2)                             # comes back at port 0 now
        self.assertEqual((d, wkc), (b"\x04\x04", 1))
        self.assertEqual(self.m.brd(0x0310, 4)[0], b"\x00\x01\x00\x00")    # a link lost at port 1, once
        self.assertEqual(self.m.bwr(0x0310, b"\x00"), 1)
        self.assertEqual(self.m.brd(0x0310, 4)[0], bytes(4))

    def test_loop_control_by_the_master(self):
        self.s.cap()
        self.s.rx(0, build_frame([Datagram(BWR, 0, 0x0101, b"\x0c")]))        # port 1 closed
        self.s.idle()
        self.assertEqual([c[0] for c in self.s.cap()], [1])                   # the frame that says so still leaves there
        d, wkc = self.m.brd(0x0111, 1)                                        # and the next one turns round
        self.assertEqual(d[0] & 0x0C, 0x04)
        self.assertEqual(self.m.bwr(0x0101, b"\x00"), 1)
        self.s.cap()
        self.s.rx(0, build_frame([Datagram(BRD, 0, 0x0004, length=2)]))
        self.s.idle()
        self.assertEqual([c[0] for c in self.s.cap()], [1])

    def test_a_port_set_to_stay_closed_after_a_lost_link(self):
        self.s.rx(0, build_frame([Datagram(BWR, 0, 0x0101, b"\x04")]))        # port 1: closes itself, opened by the master
        self.s.idle()
        self.s.link(1, 0)
        self.s.run(2000)
        self.assertEqual(self.m.brd(0x0111, 1)[0][0] & 0x0C, 0x04)
        self.s.link(1, 1)
        self.s.run(2000)
        self.assertEqual(self.m.brd(0x0111, 1)[0][0] & 0x0C, 0x04)            # the link is back, the port still closed
        # a good frame arriving there opens it
        self.s.rx(1, build_frame([Datagram(BRD, 0, 0, length=2)]))
        self.s.idle()
        self.s.cap()
        self.s.rx(0, build_frame([Datagram(BRD, 0, 0x0004, length=2)]))
        self.s.idle()
        self.assertEqual([c[0] for c in self.s.cap()], [1])

    def test_events_reach_the_master(self):
        self.s.link(1, 0)
        self.s.run(2000)
        got = self.m.xfer(Datagram(BRD, 0, 0x0200, length=2))[0]
        self.assertEqual(got.irq, 0)                               # nothing is asked for yet
        self.assertEqual(self.m.bwr(0x0200, b"\x04\x00"), 1)       # ask for changes of DL status
        got = self.m.xfer(Datagram(BRD, 0, 0x0200, length=2))[0]
        self.assertEqual(got.irq, 0x0004)
        self.m.brd(0x0110, 2)                                      # reading DL status takes it away
        got = self.m.xfer(Datagram(BRD, 0, 0x0200, length=2))[0]
        self.assertEqual(got.irq, 0)


class TestDelay(Case):
    LINKS = (0, 1)

    def test_how_long_a_frame_takes_through_the_controller(self):
        f = build_frame([Datagram(BRD, 0, 0x0000, length=2)])
        self.s.cap()
        self.s.rx(0, f)
        self.s.idle()
        through = self.s.cap()[-1][6] - self.s.rx_start(0)
        self.s.rx(1, f)
        self.s.idle()
        past = self.s.cap()[-1][6] - self.s.rx_start(1)
        self.assertLess(through, 800)                              # ns: 19 clock periods and a part of one
        self.assertLess(past, through)
        self.assertGreater(past, 600)


class TestCirculating(Case):
    LINKS = (1,)

    def test_a_frame_that_passes_closed_port_0_twice_is_removed(self):
        f = build_frame([Datagram(BRD, 0, 0x0004, length=2)])
        self.s.cap()
        self.s.rx(1, f)
        self.s.idle()
        caps = self.s.cap()
        self.assertEqual([c[0] for c in caps], [1])
        got, ok, src = parse_frame(caps[0][5])
        self.assertTrue(ok)
        self.assertEqual((got[0].circ, got[0].wkc), (1, 1))        # processed, and marked
        self.s.rx(1, caps[0][5])
        self.s.idle()
        caps = self.s.cap()
        self.assertEqual(len(caps), 1)
        self.assertLess(len(caps[0][5]), 30)                       # cut off at the mark
        self.assertTrue(caps[0][4])


class TestClocks(unittest.TestCase):
    """A port's clock against the controller's: the elastic buffer must neither
    run empty nor full within the longest frame."""

    def frames_pass(self, ppm, lag=None, n=6):
        s = Sim()
        try:
            s.link(0, 1)
            s.ppm(0, ppm)
            s.run(400000)
            m = Master(s)
            if lag is not None:
                assert m.bwr(0x0102, bytes([lag])) == 1
            frames = [build_frame([Datagram(BRD, 0, 0x0000, length=1486, idx=i)]) for i in range(n)]
            s.cap()
            for f in frames:
                s.rx(0, f, gap=24)
            s.idle(max_ns=2e7)
            caps = s.cap()
            good = 0
            for c in caps:
                got, ok, src = parse_frame(c[5]) if c[3] and not c[4] and len(c[5]) > 1500 else ([], False, b"")
                good += bool(ok and got and got[0].wkc == 1)
            errs = m.brd(0x0300, 2)[0]
            return good, errs
        finally:
            s.close()

    def test_longest_frames_at_the_clock_tolerance(self):
        for ppm in (0, 100, -100, 200, -200):
            good, errs = self.frames_pass(ppm)
            self.assertEqual((good, errs), (6, b"\x00\x00"), ppm)

    def test_how_far_it_goes(self):
        # far past any crystal: the default lag has this much in hand
        for ppm in (1000, -1000):
            good, errs = self.frames_pass(ppm)
            self.assertEqual((good, errs), (6, b"\x00\x00"), ppm)

    def test_with_no_lag_a_slow_clock_runs_the_buffer_empty(self):
        good, errs = self.frames_pass(-1500, lag=0)
        self.assertLess(good, 6)
        self.assertNotEqual(errs[0], 0)


if __name__ == "__main__":
    unittest.main()
