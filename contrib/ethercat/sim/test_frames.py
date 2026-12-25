# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Frames through the controller: addressing, the working counter, what is
changed on the way, and what happens to frames that are bad or not EtherCAT."""
import struct
import unittest
import zlib

from ecat import (APRD, APRW, APWR, ARMW, BRD, BRW, BWR, FPRD, FPRW, FPWR, FRMW, LRD, NOP, Datagram, Master, Sim,
                  build_frame, parse_frame, sii_image)


class Case(unittest.TestCase):
    EEPROM = None
    LINKS = (0,)
    PROG = None                                 # another build of the model than the usual one

    def setUp(self):
        self.s = Sim(self.EEPROM, prog=self.PROG)
        for p in self.LINKS:
            self.s.link(p, 1)
        self.s.run(400000)                      # the EEPROM is read at the simulation's fast I2C clock
        self.m = Master(self.s)

    def tearDown(self):
        self.s.close()


class TestIdentity(Case):
    def test_what_it_says_it_is(self):
        d, wkc = self.m.brd(0x0000, 10)
        self.assertEqual(wkc, 1)
        typ, rev, build, fmmus, sms, ram, ports, features = struct.unpack("<BBHBBBBH", d)
        self.assertEqual((fmmus, sms, ram), (4, 4, 1))
        self.assertEqual(ports, 0x0F)                       # two ports, both MII
        self.assertEqual(features & 0x0004, 0)              # no distributed clocks
        self.assertEqual(features & 0x0008, 0)              # and no 64 bit ones
        self.assertEqual(features & 0x0001, 0)              # FMMUs map bits
        self.assertEqual(features & 0x0080, 0x80)           # errors forwarded are counted apart

    def test_the_distributed_clock_registers_are_not_there(self):
        d, wkc = self.m.brd(0x0900, 0x100)
        self.assertEqual(wkc, 1)                            # the address is in the register space
        self.assertEqual(d, bytes(0x100))
        self.assertEqual(self.m.bwr(0x0910, bytes(8)), 0)   # and nothing there takes a write
        self.assertEqual(self.m.bwr(0x0981, b"\x07"), 0)
        d, wkc = self.m.brd(0x0900, 0x100)
        self.assertEqual(d, bytes(0x100))

    def test_the_eeprom_was_loaded(self):
        d, wkc = self.m.brd(0x0110, 2)
        self.assertEqual(d[0] & 1, 1)
        d, wkc = self.m.brd(0x0502, 2)
        self.assertEqual(struct.unpack("<H", d)[0] & 0x7800, 0)
        d, wkc = self.m.brd(0x0140, 2)
        self.assertEqual(d, b"\x80\x00")


class TestAddressing(Case):
    def test_position_address_is_counted_up_and_answers_at_zero(self):
        got = self.m.xfer(Datagram(APRD, 0, 0x0000, length=2))[0]
        self.assertEqual((got.adp, got.wkc), (1, 1))
        got = self.m.xfer(Datagram(APRD, 0xFFFF, 0x0000, length=2))[0]
        self.assertEqual((got.adp, got.wkc, got.data), (0, 0, b"\0\0"))
        got = self.m.xfer(Datagram(APRD, 0x00FF, 0x0000, length=2))[0]
        self.assertEqual((got.adp, got.wkc), (0x0100, 0))          # the carry into the high byte

    def test_station_address(self):
        self.assertEqual(self.m.apwr(0, 0x0010, b"\x34\x12"), 1)
        d, wkc = self.m.fprd(0x1234, 0x0010, 2)
        self.assertEqual((d, wkc), (b"\x34\x12", 1))
        got = self.m.xfer(Datagram(FPRD, 0x1234, 0x0010, length=2))[0]
        self.assertEqual(got.adp, 0x1234)                          # not changed on the way
        self.assertEqual(self.m.fprd(0x1235, 0x0010, 2), (b"\0\0", 0))

    def test_broadcast_counts_the_position_and_ors_what_it_reads(self):
        got = self.m.xfer(Datagram(BRD, 5, 0x0004, b"\x80\x01"))[0]
        self.assertEqual((got.adp, got.wkc), (6, 1))
        self.assertEqual(got.data, bytes([0x80 | 4, 0x01 | 4]))

    def test_nop_and_unknown_commands_pass_unchanged(self):
        for cmd in (NOP, 15, 200):
            got = self.m.xfer(Datagram(cmd, 0, 0x0010, b"\xaa\x55"))[0]
            self.assertEqual((got.adp, got.wkc, got.data), (0, 0, b"\xaa\x55"))

    def test_alias(self):
        s2 = Sim(sii_image(alias=0x0ABC))
        try:
            s2.link(0, 1)
            s2.run(400000)
            m = Master(s2)
            self.assertEqual(m.aprd(0, 0x0012, 2), (b"\xbc\x0a", 1))
            self.assertEqual(m.fprd(0x0ABC, 0x0012, 2)[1], 0)                 # not until it is enabled
            self.assertEqual(m.apwr(0, 0x0103, b"\x01"), 1)
            self.assertEqual(m.fprd(0x0ABC, 0x0012, 2), (b"\xbc\x0a", 1))
        finally:
            s2.close()


class TestWorkingCounter(Case):
    def setUp(self):
        Case.setUp(self)
        self.m.apwr(0, 0x0010, b"\x01\x10")

    def test_read_write_and_both(self):
        self.assertEqual(self.m.one(FPRD, 0x1001, 0x0200, length=2)[1], 1)
        self.assertEqual(self.m.one(FPWR, 0x1001, 0x0200, b"\x0c\x00")[1], 1)
        d, wkc = self.m.one(FPRW, 0x1001, 0x0200, b"\x30\x00")
        self.assertEqual((d, wkc), (b"\x0c\x00", 3))               # the old value comes back
        self.assertEqual(self.m.fprd(0x1001, 0x0200, 2)[0], b"\x30\x00")
        self.assertEqual(self.m.one(APRW, 0, 0x0200, b"\x00\x00"), (b"\x30\x00", 3))
        self.assertEqual(self.m.one(BRW, 0, 0x0200, b"\x01\x00"), (b"\x01\x00", 3))

    def test_a_write_to_what_cannot_be_written_does_not_count(self):
        self.assertEqual(self.m.fpwr(0x1001, 0x0000, b"\x00\x00"), 0)
        self.assertEqual(self.m.one(FPRW, 0x1001, 0x0000, b"\x00\x00")[1], 1)      # the read alone

    def test_the_counter_carries(self):
        d = Datagram(FPRD, 0x1001, 0x0000, length=2)
        d.wkc = 0x00FF
        got = self.m.xfer(d)[0]
        self.assertEqual(got.wkc, 0x0100)

    def test_read_multiple_write(self):
        # the station addressed reads, every other writes
        got = self.m.xfer(Datagram(FRMW, 0x1001, 0x0200, b"\x55\x55"))[0]
        self.assertEqual((got.data, got.wkc), (b"\x00\x00", 1))
        got = self.m.xfer(Datagram(FRMW, 0x2222, 0x0200, b"\x0c\x00"))[0]
        self.assertEqual((got.data, got.wkc), (b"\x0c\x00", 1))
        self.assertEqual(self.m.fprd(0x1001, 0x0200, 2)[0], b"\x0c\x00")
        got = self.m.xfer(Datagram(ARMW, 0, 0x0200, b"\xff\xff"))[0]
        self.assertEqual((got.data, got.wkc, got.adp), (b"\x0c\x00", 1, 1))

    def test_memory_that_is_not_there(self):
        self.assertEqual(self.m.fprd(0x1001, 0x1000, 4)[1], 1)
        self.assertEqual(self.m.fprd(0x1001, 0x1400, 4), (bytes(4), 0))      # past the 1 kB
        self.assertEqual(self.m.fpwr(0x1001, 0x8000, bytes(4)), 0)

    def test_process_memory_without_a_syncmanager(self):
        self.assertEqual(self.m.fpwr(0x1001, 0x1010, b"\x11\x22\x33\x44"), 1)
        self.assertEqual(self.m.fprd(0x1001, 0x1010, 4), (b"\x11\x22\x33\x44", 1))
        self.assertEqual(self.m.one(FPRW, 0x1001, 0x1011, b"\xaa\xbb"), (b"\x22\x33", 3))
        self.assertEqual(self.m.fprd(0x1001, 0x1010, 4), (b"\x11\xaa\xbb\x44", 1))


class TestFrames(Case):
    def test_source_address_is_marked(self):
        self.m.brd(0, 2)
        self.assertEqual(self.m.last_src, b"\x02\x00\x00\x00\x00\x01")
        self.s.cap()
        self.s.rx(0, build_frame([Datagram(BRD, 0, 0, length=2)], src=b"\x10\x22\x33\x44\x55\x66"))
        self.s.idle()
        f = self.s.cap()[-1][5]
        self.assertEqual(f[6:12], b"\x12\x22\x33\x44\x55\x66")
        self.assertTrue(parse_frame(f)[1])

    def test_several_datagrams_in_a_frame(self):
        got = self.m.xfer([Datagram(APWR, 0, 0x0010, b"\x01\x10"), Datagram(BRD, 0, 0x0004, length=2),
                           Datagram(APRD, 0, 0x0200, length=2), Datagram(FPWR, 0x1001, 0x0200, b"\x04\x00")])
        self.assertEqual([d.wkc for d in got], [1, 1, 1, 0])       # the address is taken at the frame's end
        self.assertEqual(got[1].data, b"\x04\x04")
        got = self.m.xfer([Datagram(FPWR, 0x1001, 0x0200, b"\x04\x00"), Datagram(FPRD, 0x1001, 0x0200, length=2)])
        self.assertEqual([d.wkc for d in got], [1, 1])
        self.assertEqual(got[1].data, b"\x00\x00")                 # and so is every register written
        self.assertEqual(self.m.fprd(0x1001, 0x0200, 2)[0], b"\x04\x00")

    def test_a_long_frame(self):
        self.m.apwr(0, 0x0010, b"\x01\x10")
        data = bytes((7 * i + 3) & 0xFF for i in range(1000))
        self.assertEqual(self.m.fpwr(0x1001, 0x1000, data), 1)
        self.assertEqual(self.m.fprd(0x1001, 0x1000, 1000), (data, 1))
        # the longest there is: 1486 bytes of data in one datagram
        got = self.m.xfer(Datagram(BRD, 0, 0x0000, length=1486))[0]
        self.assertEqual(got.wkc, 1)
        self.assertEqual(got.data[:2], b"\xc5\x01")

    def test_vlan_tag(self):
        self.s.cap()
        self.s.rx(0, build_frame([Datagram(BRD, 0, 0x0004, length=2)], vlan=True))
        self.s.idle()
        got, ok, src = parse_frame(self.s.cap()[-1][5])
        self.assertTrue(ok)
        self.assertEqual((got[0].data, got[0].wkc), (b"\x04\x04", 1))

    def test_a_frame_with_a_wrong_check_sequence_changes_nothing(self):
        self.m.apwr(0, 0x0010, b"\x01\x10")
        f = bytearray(build_frame([Datagram(FPWR, 0x1001, 0x0200, b"\x0c\x00")]))
        f[-1] ^= 0x40
        self.s.cap()
        self.s.rx(0, f)
        self.s.idle()
        port, t, nib, sfd, odd, data, t0 = self.s.cap()[-1]
        # it is sent on, with a wrong check sequence and a nibble more
        self.assertTrue(sfd and odd)
        self.assertNotEqual(zlib.crc32(data[:-4]), struct.unpack("<I", data[-4:])[0])
        self.assertEqual(self.m.fprd(0x1001, 0x0200, 2)[0], b"\x00\x00")
        d, wkc = self.m.fprd(0x1001, 0x0300, 2)
        self.assertEqual(d, b"\x01\x00")                           # an invalid frame at port 0, no receive error
        self.assertEqual(self.m.fprd(0x1001, 0x030C, 1)[0], b"\x01")

    def test_a_frame_marked_bad_by_a_station_before(self):
        self.m.apwr(0, 0x0010, b"\x01\x10")
        f = bytearray(build_frame([Datagram(FPWR, 0x1001, 0x0200, b"\x0c\x00")]))
        f[-1] ^= 0x40
        self.s.rx(0, f, drib=1)
        self.s.idle()
        self.assertEqual(self.m.fprd(0x1001, 0x0200, 2)[0], b"\x00\x00")
        self.assertEqual(self.m.fprd(0x1001, 0x0300, 2)[0], b"\x00\x00")
        self.assertEqual(self.m.fprd(0x1001, 0x0308, 1)[0], b"\x01")       # counted as forwarded

    def test_receive_error(self):
        self.m.apwr(0, 0x0010, b"\x01\x10")
        self.s.rx(0, build_frame([Datagram(FPWR, 0x1001, 0x0200, b"\x0c\x00")]), er=40)
        self.s.idle()
        self.assertEqual(self.m.fprd(0x1001, 0x0200, 2)[0], b"\x00\x00")
        self.assertEqual(self.m.fprd(0x1001, 0x0300, 2)[0], b"\x00\x01")
        # writing any of them clears them
        self.assertEqual(self.m.fpwr(0x1001, 0x0300, b"\x00"), 1)
        self.assertEqual(self.m.fprd(0x1001, 0x0300, 2)[0], b"\x00\x00")

    def test_frames_that_are_not_ethercat(self):
        self.m.apwr(0, 0x0010, b"\x01\x10")
        arp = build_frame([Datagram(NOP, length=30)], ethertype=0x0806)
        self.s.cap()
        self.s.rx(0, arp)
        self.s.idle()
        port, t, nib, sfd, odd, data, t0 = self.s.cap()[-1]
        self.assertLess(len(data), 20)                             # cut off, not sent on
        self.assertTrue(odd)
        # with the forwarding rule off they pass, the source address marked
        self.assertEqual(self.m.fpwr(0x1001, 0x0100, b"\x00"), 1)
        self.s.cap()
        self.s.rx(0, arp)
        self.s.idle()
        port, t, nib, sfd, odd, data, t0 = self.s.cap()[-1]
        self.assertFalse(odd)
        self.assertEqual(data[:6] + data[12:-4], arp[:6] + arp[12:-4])
        self.assertEqual(zlib.crc32(data[:-4]), struct.unpack("<I", data[-4:])[0])

    def test_other_ethercat_types_pass_unprocessed(self):
        f = build_frame([Datagram(BRD, 0, 0x0004, length=2)], etype=4)
        self.s.cap()
        self.s.rx(0, f)
        self.s.idle()
        data = self.s.cap()[-1][5]
        self.assertEqual(data[12:-4], f[12:-4])

    def test_short_preamble(self):
        for pre in (16, 12, 8, 4):
            got = self.m.xfer(Datagram(BRD, 0, 0x0004, length=2), pre=pre)[0]
            self.assertEqual((got.data, got.wkc), (b"\x04\x04", 1), pre)
        # what leaves always has the whole preamble
        self.s.cap()
        self.s.rx(0, build_frame([Datagram(BRD, 0, 0x0004, length=2)]), pre=6)
        self.s.idle()
        port, t, nib, sfd, odd, data, t0 = self.s.cap()[-1]
        self.assertEqual(nib, 16 + 2 * len(data))

    def test_frames_close_together(self):
        frames = [build_frame([Datagram(BRD, i, 0x0000 + 2 * i, length=2, idx=i)]) for i in range(8)]
        self.s.cap()
        for f in frames:
            self.s.rx(0, f, gap=24)                                # the least gap there may be
        self.s.idle()
        caps = self.s.cap()
        self.assertEqual(len(caps), 8)
        for i, c in enumerate(caps):
            got, ok, src = parse_frame(c[5])
            self.assertTrue(ok)
            self.assertEqual((got[0].idx, got[0].wkc, got[0].adp), (i, 1, i + 1))


class TestLogical(Case):
    def test_a_logical_read_of_nothing_mapped(self):
        got = self.m.xfer(Datagram(LRD, laddr=0x00010000, data=b"\x11\x22\x33\x44"))[0]
        self.assertEqual((got.data, got.wkc), (b"\x11\x22\x33\x44", 0))
        self.assertEqual((got.adp, got.ado), (0x0000, 0x0001))     # the address is not touched


if __name__ == "__main__":
    unittest.main()
