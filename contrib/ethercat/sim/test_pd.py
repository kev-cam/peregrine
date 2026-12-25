# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Process data: SyncManagers in both modes from both sides, and FMMUs."""
import struct
import unittest

from ecat import BWR, FPRD, FPRW, FPWR, LRD, LRW, LWR, Datagram, build_frame
from test_frames import Case

ST = 0x1001


def sm_set(m, n, start, length, ctrl, act=1):
    return m.fpwr(ST, 0x0800 + 8 * n, struct.pack("<HHBBB", start, length, ctrl, 0, act))


def fmmu_set(m, n, lstart, length, pstart, typ, lsb=0, lstop=7, psb=0, act=1):
    return m.fpwr(ST, 0x0600 + 16 * n, struct.pack("<IHBBHBBB", lstart, length, lsb, lstop, pstart, psb, typ, act))


class PD(Case):
    def setUp(self):
        Case.setUp(self)
        self.m.apwr(0, 0x0010, struct.pack("<H", ST))

    def pdi_rd(self, addr, n):
        got = [self.s.pdi_r(addr + i) for i in range(n)]
        return bytes(v for v, e in got), [e for v, e in got]

    def pdi_wr(self, addr, data):
        return [self.s.pdi_w(addr + i, b) for i, b in enumerate(data)]

    def sm_status(self, n):
        return self.m.fprd(ST, 0x0805 + 8 * n, 1)[0][0]


class TestBuffered(PD):
    def setUp(self):
        PD.setUp(self)
        self.assertEqual(sm_set(self.m, 0, 0x1000, 4, 0x64), 1)        # outputs: the master writes
        self.assertEqual(sm_set(self.m, 1, 0x1010, 2, 0x20), 1)        # inputs: the master reads

    def test_outputs_reach_the_application(self):
        self.assertEqual(self.pdi_rd(0x1000, 1)[1], [1])               # nothing written yet: refused
        self.assertEqual(self.sm_status(0) & 0x30, 0x30)
        self.assertEqual(self.m.fpwr(ST, 0x1000, b"\x11\x22\x33\x44"), 1)
        self.assertEqual(self.s.stat()["sm_evts"][0], 1)
        self.assertEqual(self.sm_status(0) & 0x31, 0x01)               # the first buffer, written
        self.assertTrue(self.s.stat()["irq"])                          # and the application is told
        self.assertEqual(self.s.pdi_r(0x0221), (0x01, 0))
        self.assertEqual(self.pdi_rd(0x1000, 4), (b"\x11\x22\x33\x44", [0, 0, 0, 0]))
        self.assertFalse(self.s.stat()["irq"])
        self.assertEqual(self.sm_status(0) & 0x03, 0x02)               # read: the master may know
        self.assertEqual(self.pdi_rd(0x1000, 4)[0], b"\x11\x22\x33\x44")       # the same again until new ones come

    def test_inputs_reach_the_master(self):
        self.assertEqual(self.m.fprd(ST, 0x1010, 2), (b"\0\0", 0))     # the application has written none yet
        self.assertEqual(self.pdi_wr(0x1010, b"\xa5\x5a"), [0, 0])
        self.assertEqual(self.m.fprd(ST, 0x1010, 2), (b"\xa5\x5a", 1))
        self.assertEqual(self.m.fprd(ST, 0x1010, 2), (b"\xa5\x5a", 1))
        self.pdi_wr(0x1010, b"\x01\x02")
        self.pdi_wr(0x1010, b"\x03\x04")
        self.assertEqual(self.m.fprd(ST, 0x1010, 2), (b"\x03\x04", 1))

    def test_a_read_in_progress_keeps_its_buffer(self):
        self.m.fpwr(ST, 0x1000, b"\x01\x01\x01\x01")
        self.assertEqual(self.s.pdi_r(0x1000), (0x01, 0))              # the application begins to read
        self.m.fpwr(ST, 0x1000, b"\x02\x02\x02\x02")
        self.m.fpwr(ST, 0x1000, b"\x03\x03\x03\x03")
        self.m.fpwr(ST, 0x1000, b"\x04\x04\x04\x04")
        self.assertEqual(self.pdi_rd(0x1001, 3)[0], b"\x01\x01\x01")   # and gets the rest of what it began
        self.assertEqual(self.pdi_rd(0x1000, 4)[0], b"\x04\x04\x04\x04")       # then the newest
        # the same the other way round
        self.pdi_wr(0x1010, b"\x10\x10")
        self.assertEqual(self.s.pdi_w(0x1010, 0x20), 0)                # half of a new one written
        self.assertEqual(self.m.fprd(ST, 0x1010, 2), (b"\x10\x10", 1))
        self.assertEqual(self.s.pdi_w(0x1011, 0x20), 0)
        self.assertEqual(self.m.fprd(ST, 0x1010, 2), (b"\x20\x20", 1))

    def test_what_is_refused(self):
        self.pdi_wr(0x1010, b"\x01\x02")
        self.assertEqual(self.m.fprd(ST, 0x1000, 4)[1], 0)             # reading the outputs
        self.assertEqual(self.m.fpwr(ST, 0x1010, b"\0\0"), 0)          # writing the inputs
        self.assertEqual(self.m.fpwr(ST, 0x1001, b"\x09\x09\x09"), 0)  # not from the first byte
        self.assertEqual(self.m.fprd(ST, 0x1011, 1)[1], 0)
        self.assertEqual(self.m.fpwr(ST, 0x1004, b"\x09" * 8), 0)      # the two buffers behind the range
        self.assertEqual(self.m.fprd(ST, 0x1004, 8)[1], 0)
        self.assertEqual(self.pdi_wr(0x1000, b"\x09"), [1])            # and the application the wrong way
        self.assertEqual(self.pdi_rd(0x1010, 1)[1], [1])
        self.assertEqual(self.s.pdi_w(0x1005, 0x09), 1)
        self.m.fpwr(ST, 0x1000, b"\x11\x22\x33\x44")
        self.assertEqual(self.pdi_rd(0x1000, 4)[0], b"\x11\x22\x33\x44")

    def test_a_write_that_stops_short_is_not_taken(self):
        self.m.fpwr(ST, 0x1000, b"\x11\x22\x33\x44")
        self.assertEqual(self.m.fpwr(ST, 0x1000, b"\x55\x66"), 1)      # the bytes are written, the buffer not ended
        self.assertEqual(self.pdi_rd(0x1000, 4)[0], b"\x11\x22\x33\x44")
        self.assertEqual(self.s.stat()["sm_evts"][0], 1)

    def test_a_bad_frame_does_not_change_the_buffer(self):
        self.m.fpwr(ST, 0x1000, b"\x11\x22\x33\x44")
        f = bytearray(build_frame([Datagram(FPWR, ST, 0x1000, b"\x99\x99\x99\x99")]))
        f[-2] ^= 1
        self.s.rx(0, f)
        self.s.idle()
        self.assertEqual(self.pdi_rd(0x1000, 4)[0], b"\x11\x22\x33\x44")
        self.assertEqual(self.s.stat()["sm_evts"][0], 1)
        self.m.fpwr(ST, 0x1000, b"\x55\x66\x77\x88")
        self.assertEqual(self.pdi_rd(0x1000, 4)[0], b"\x55\x66\x77\x88")

    def test_settings_hold_while_it_is_enabled(self):
        self.assertEqual(self.m.fpwr(ST, 0x0800, struct.pack("<HH", 0x1200, 8)), 0)
        self.assertEqual(self.m.fprd(ST, 0x0800, 4)[0], struct.pack("<HH", 0x1000, 4))
        self.assertEqual(self.m.fpwr(ST, 0x0806, b"\x00"), 1)
        self.assertEqual(self.m.fpwr(ST, 0x0800, struct.pack("<HH", 0x1200, 8)), 1)
        self.assertEqual(self.m.fprd(ST, 0x0800, 4)[0], struct.pack("<HH", 0x1200, 8))

    def test_the_application_can_switch_it_off(self):
        self.m.fpwr(ST, 0x1000, b"\x11\x22\x33\x44")
        self.assertEqual(self.s.pdi_w(0x0807, 0x01), 0)
        self.assertEqual(self.m.fprd(ST, 0x0807, 1)[0], b"\x01")
        self.assertEqual(self.sm_status(0), 0x30)                      # no buffer written, nothing pending
        # it is plain memory now
        self.assertEqual(self.m.fpwr(ST, 0x1001, b"\x77"), 1)
        self.s.pdi_w(0x0807, 0x00)
        self.assertEqual(self.pdi_rd(0x1000, 1)[1], [1])               # and starts empty again


class TestMailbox(PD):
    def setUp(self):
        PD.setUp(self)
        self.assertEqual(sm_set(self.m, 2, 0x1100, 8, 0x26), 1)        # to the application
        self.assertEqual(sm_set(self.m, 3, 0x1180, 8, 0x22), 1)        # from it

    def test_to_the_application(self):
        self.assertEqual(self.pdi_rd(0x1100, 1)[1], [1])               # empty
        self.assertEqual(self.m.fpwr(ST, 0x1100, b"ABCDEFGH"), 1)
        self.assertEqual(self.sm_status(2) & 0x09, 0x09)               # full
        self.assertEqual(self.m.fpwr(ST, 0x1100, b"abcdefgh"), 0)      # not until it has been read
        self.assertEqual(self.pdi_rd(0x1100, 7)[0], b"ABCDEFG")
        self.assertEqual(self.m.fpwr(ST, 0x1100, b"abcdefgh"), 0)
        self.assertEqual(self.s.pdi_r(0x1107), (ord("H"), 0))
        self.assertEqual(self.sm_status(2) & 0x0A, 0x02)               # empty, and read
        self.assertEqual(self.m.fpwr(ST, 0x1100, b"abcdefgh"), 1)
        self.assertEqual(self.pdi_rd(0x1100, 8)[0], b"abcdefgh")

    def test_from_the_application(self):
        self.assertEqual(self.m.fprd(ST, 0x1180, 8)[1], 0)             # empty
        self.assertEqual(self.pdi_wr(0x1180, b"12345678"), [0] * 8)
        self.assertEqual(self.s.pdi_w(0x1180, 0x39), 1)                # full now
        self.assertEqual(self.m.fprd(ST, 0x1180, 8), (b"12345678", 1))
        self.assertEqual(self.m.fprd(ST, 0x1180, 8)[1], 0)
        self.assertEqual(self.pdi_wr(0x1180, b"87654321"), [0] * 8)
        self.assertEqual(self.m.fprd(ST, 0x1180, 8), (b"87654321", 1))

    def test_a_mailbox_read_in_a_bad_frame_is_not_lost(self):
        self.pdi_wr(0x1180, b"12345678")
        f = bytearray(build_frame([Datagram(FPRD, ST, 0x1180, length=8)]))
        f[-1] ^= 0x80
        self.s.rx(0, f)
        self.s.idle()
        self.assertEqual(self.m.fprd(ST, 0x1180, 8), (b"12345678", 1))

    def test_repeat_request_and_its_answer(self):
        self.assertEqual(self.m.fpwr(ST, 0x081E, b"\x03"), 1)          # enabled, repeat requested
        self.assertEqual(self.s.pdi_r(0x0220)[0] & 0x10, 0x10)         # the application is told
        self.assertEqual(self.s.pdi_r(0x081E), (0x03, 0))
        self.assertEqual(self.s.pdi_r(0x0220)[0] & 0x10, 0x00)
        self.s.pdi_w(0x081F, 0x02)
        self.assertEqual(self.m.fprd(ST, 0x081F, 1)[0], b"\x02")


class TestFmmu(PD):
    def setUp(self):
        PD.setUp(self)
        sm_set(self.m, 0, 0x1000, 4, 0x64)
        sm_set(self.m, 1, 0x1010, 2, 0x20)
        self.pdi_wr(0x1010, b"\xa5\x5a")

    def lrw(self, cmd, laddr, data):
        got = self.m.xfer(Datagram(cmd, laddr=laddr, data=data))[0]
        return got.data, got.wkc

    def test_outputs_then_inputs(self):
        self.assertEqual(fmmu_set(self.m, 0, 0x00010000, 4, 0x1000, 2), 1)
        self.assertEqual(fmmu_set(self.m, 1, 0x00010004, 2, 0x1010, 1), 1)
        self.assertEqual(self.lrw(LRW, 0x00010000, b"\x01\x02\x03\x04\x00\x00"), (b"\x01\x02\x03\x04\xa5\x5a", 3))
        self.assertEqual(self.pdi_rd(0x1000, 4)[0], b"\x01\x02\x03\x04")
        self.assertEqual(self.lrw(LRD, 0x00010000, bytes(6)), (b"\0\0\0\0\xa5\x5a", 1))
        self.assertEqual(self.lrw(LWR, 0x00010000, b"\x05\x06\x07\x08\xff\xff"), (b"\x05\x06\x07\x08\xff\xff", 1))
        self.assertEqual(self.pdi_rd(0x1000, 4)[0], b"\x05\x06\x07\x08")
        # a datagram that begins before the mapping and ends after it
        self.assertEqual(self.lrw(LRW, 0x0000FFFE, b"\xee\xee\x11\x12\x13\x14\x00\x00\xee"),
                         (b"\xee\xee\x11\x12\x13\x14\xa5\x5a\xee", 3))
        self.assertEqual(self.pdi_rd(0x1000, 4)[0], b"\x11\x12\x13\x14")

    def test_outputs_and_inputs_at_one_address(self):
        fmmu_set(self.m, 0, 0x00010000, 4, 0x1000, 2)
        fmmu_set(self.m, 1, 0x00010000, 2, 0x1010, 1)
        self.assertEqual(self.lrw(LRW, 0x00010000, b"\x01\x02\x03\x04"), (b"\xa5\x5a\x03\x04", 3))
        self.assertEqual(self.pdi_rd(0x1000, 4)[0], b"\x01\x02\x03\x04")

    def test_a_logical_access_keeps_to_the_syncmanagers_rules(self):
        fmmu_set(self.m, 0, 0x00010000, 4, 0x1000, 2)
        fmmu_set(self.m, 1, 0x00010004, 2, 0x1010, 1)
        self.assertEqual(self.lrw(LWR, 0x00010001, b"\x09\x09\x09"), (b"\x09\x09\x09", 0))
        self.assertEqual(self.lrw(LRD, 0x00010005, b"\x00"), (b"\x00", 0))
        self.assertEqual(self.lrw(LRW, 0x00010004, b"\x00\x00"), (b"\xa5\x5a", 1))     # the inputs alone

    def test_a_mapping_that_is_off_or_not_by_the_byte(self):
        fmmu_set(self.m, 0, 0x00010000, 4, 0x1000, 2, act=0)
        self.assertEqual(self.lrw(LWR, 0x00010000, bytes(4))[1], 0)
        fmmu_set(self.m, 0, 0x00010000, 4, 0x1000, 2, lsb=4)
        self.assertEqual(self.lrw(LWR, 0x00010000, bytes(4))[1], 0)
        fmmu_set(self.m, 0, 0x00010000, 4, 0x1000, 2)
        self.assertEqual(self.lrw(LWR, 0x00010000, bytes(4))[1], 1)

    def test_a_register_mapped_into_the_process_image(self):
        fmmu_set(self.m, 2, 0x00020000, 1, 0x0805, 1)                  # the outputs' SyncManager status
        self.assertEqual(self.lrw(LRD, 0x00020000, b"\x00")[1], 1)
        self.m.fpwr(ST, 0x1000, b"\x01\x02\x03\x04")
        data, wkc = self.lrw(LRD, 0x00020000, b"\x00")
        self.assertEqual((data[0] & 0x01, wkc), (1, 1))


class TestApplicationBus(PD):
    def test_registers_from_the_application_side(self):
        self.assertEqual(self.s.pdi_r(0x0000), (0xC5, 0))
        self.assertEqual(self.s.pdi_r(0x0010), (0x01, 0))
        self.assertEqual(self.s.pdi_r(0x0011), (0x10, 0))
        self.s.pdi_w(0x0010, 0x77)                                     # not the application's to write
        self.assertEqual(self.s.pdi_r(0x0010), (0x01, 0))
        self.s.pdi_w(0x0012, 0x34)
        self.s.pdi_w(0x0013, 0x12)
        self.assertEqual(self.m.fprd(ST, 0x0012, 2)[0], b"\x34\x12")
        self.s.pdi_w(0x0204, 0x00)
        self.assertEqual(self.m.fprd(ST, 0x0204, 4)[0], b"\x00\xff\xff\x00")

    def test_memory_from_both_sides(self):
        self.assertEqual(self.s.pdi_w(0x1200, 0x5A), 0)
        self.assertEqual(self.m.fprd(ST, 0x1200, 1), (b"\x5a", 1))
        self.m.fpwr(ST, 0x1201, b"\xc3")
        self.assertEqual(self.s.pdi_r(0x1201), (0xC3, 0))
        self.assertEqual(self.s.pdi_r(0x2000)[1], 1)                   # no memory there

    def test_the_eeprom_handed_to_the_application(self):
        self.assertEqual(self.m.fpwr(ST, 0x0500, b"\x01"), 1)
        self.s.pdi_w(0x0501, 0x01)
        self.assertEqual(self.m.fprd(ST, 0x0501, 1)[0], b"\x01")
        self.assertEqual(self.m.fpwr(ST, 0x0504, struct.pack("<I", 8)), 0)     # the master's writes are shut out
        for i, b in enumerate(struct.pack("<I", 8)):
            self.s.pdi_w(0x0504 + i, b)
        self.s.pdi_w(0x0503, 0x01)
        self.s.run(200000)
        self.assertEqual(bytes(self.s.pdi_r(0x0508 + i)[0] for i in range(4)), struct.pack("<I", 0x00000C5C))
        # the master takes it back
        self.assertEqual(self.m.fpwr(ST, 0x0500, b"\x02"), 1)
        self.assertEqual(self.m.fprd(ST, 0x0501, 1)[0], b"\x00")
        self.assertEqual(self.m.fpwr(ST, 0x0500, b"\x00"), 1)
        self.assertEqual(self.m.ee_read(ST, 10)[0], 1)


if __name__ == "__main__":
    unittest.main()
