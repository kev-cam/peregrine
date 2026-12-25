# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The application layer state machine and the watchdog of the outputs."""
import struct
import unittest

from ecat import BOOT, BRD, INIT, OP, PREOP, SAFEOP, Datagram, Master, Sim, sii_image
from test_pd import PD, ST, sm_set


class AL(PD):
    OUT, IN = 4, 2

    def setUp(self):
        PD.setUp(self)
        self.s.cfg(self.OUT, self.IN)
        self.s.run(200)

    def configure(self):
        if self.OUT:
            self.assertEqual(sm_set(self.m, 0, 0x1000, self.OUT, 0x64), 1)
        if self.IN:
            self.assertEqual(sm_set(self.m, 1, 0x1010, self.IN, 0x20), 1)
            self.pdi_wr(0x1010, bytes(self.IN))

    def to_op(self):
        self.configure()
        self.assertEqual(self.m.state(ST, PREOP), (PREOP, 0))
        self.assertEqual(self.m.state(ST, SAFEOP), (SAFEOP, 0))
        self.m.fpwr(ST, 0x1000, bytes(self.OUT))
        self.assertEqual(self.m.state(ST, OP), (OP, 0))


class TestStates(AL):
    def test_init_and_pre_operational(self):
        self.assertEqual(self.m.rd16(ST, 0x0130), INIT)
        self.assertEqual(self.m.state(ST, PREOP), (PREOP, 0))
        self.assertEqual(self.m.state(ST, PREOP), (PREOP, 0))
        self.assertEqual(self.m.state(ST, INIT), (INIT, 0))

    def test_requests_that_are_refused(self):
        self.assertEqual(self.m.state(ST, SAFEOP), (INIT | 0x10, 0x0011))
        self.assertEqual(self.m.state(ST, INIT, ack=True), (INIT, 0))
        self.assertEqual(self.m.state(ST, OP), (INIT | 0x10, 0x0011))
        self.assertEqual(self.m.state(ST, INIT), (INIT, 0))                    # Init needs no acknowledge
        self.assertEqual(self.m.state(ST, BOOT), (INIT | 0x10, 0x0013))
        self.assertEqual(self.m.state(ST, INIT, ack=True), (INIT, 0))
        self.assertEqual(self.m.state(ST, 5), (INIT | 0x10, 0x0012))
        self.assertEqual(self.m.state(ST, PREOP), (INIT | 0x10, 0x0012))       # not until it is acknowledged
        self.assertEqual(self.m.state(ST, PREOP, ack=True), (PREOP, 0))
        self.assertEqual(self.m.state(ST, OP), (PREOP | 0x10, 0x0011))
        self.assertEqual(self.m.state(ST, BOOT, ack=True), (PREOP | 0x10, 0x0011))

    def test_safe_operational_needs_the_syncmanagers(self):
        self.m.state(ST, PREOP)
        self.assertEqual(self.m.state(ST, SAFEOP), (PREOP | 0x10, 0x001D))
        sm_set(self.m, 0, 0x1000, 3, 0x64)                                     # one byte short
        self.assertEqual(self.m.state(ST, SAFEOP, ack=True), (PREOP | 0x10, 0x001D))
        self.m.fpwr(ST, 0x0806, b"\x00")
        sm_set(self.m, 0, 0x1000, 4, 0x64)
        self.assertEqual(self.m.state(ST, SAFEOP, ack=True), (PREOP | 0x10, 0x001E))
        sm_set(self.m, 1, 0x1010, 2, 0x24)                                     # the wrong way round
        self.assertEqual(self.m.state(ST, SAFEOP, ack=True), (PREOP | 0x10, 0x001E))
        self.m.fpwr(ST, 0x080E, b"\x00")
        sm_set(self.m, 1, 0x1010, 2, 0x20)
        self.assertEqual(self.m.state(ST, SAFEOP, ack=True), (SAFEOP, 0))

    def test_operational_waits_for_the_first_outputs(self):
        self.configure()
        self.m.state(ST, PREOP)
        self.m.state(ST, SAFEOP)
        self.assertEqual(self.m.state(ST, OP), (SAFEOP, 0))
        self.assertFalse(self.s.stat()["op"])
        self.m.fpwr(ST, 0x1000, bytes(4))
        self.assertEqual((self.m.rd16(ST, 0x0130), self.m.rd16(ST, 0x0134)), (OP, 0))
        st = self.s.stat()
        self.assertTrue(st["op"] and st["wd"])

    def test_operational_without_outputs_gives_up(self):
        self.configure()
        self.m.state(ST, PREOP)
        self.m.state(ST, SAFEOP)
        self.assertEqual(self.m.state(ST, OP), (SAFEOP, 0))
        self.s.run(800000)                                                     # the wait is 0.66 ms in this bench
        self.assertEqual((self.m.rd16(ST, 0x0130), self.m.rd16(ST, 0x0134)), (SAFEOP | 0x10, 0x001B))

    def test_the_watchdog_takes_it_out_of_operational(self):
        self.m.wr16(ST, 0x0420, 3)                                             # 0.3 ms
        self.to_op()
        for _ in range(5):                                                     # outputs keep it alive
            self.s.run(150000)
            self.m.fpwr(ST, 0x1000, bytes(4))
            self.assertEqual(self.m.rd16(ST, 0x0130), OP)
        self.assertEqual(self.m.rd16(ST, 0x0440) & 1, 1)
        self.s.run(400000)
        self.assertEqual((self.m.rd16(ST, 0x0130), self.m.rd16(ST, 0x0134)), (SAFEOP | 0x10, 0x001B))
        self.assertEqual(self.m.rd16(ST, 0x0440) & 1, 0)
        self.assertEqual(self.m.fprd(ST, 0x0442, 1)[0], b"\x01")
        self.assertFalse(self.s.stat()["op"])
        self.assertEqual(self.s.pdi_r(0x0220)[0] & 0x40, 0x40)                 # the application is told
        self.s.pdi_r(0x0440)
        self.assertEqual(self.s.pdi_r(0x0220)[0] & 0x40, 0x00)
        # acknowledged, and with outputs again, it goes back
        self.assertEqual(self.m.state(ST, SAFEOP, ack=True), (SAFEOP, 0))
        self.m.fpwr(ST, 0x1000, bytes(4))
        self.assertEqual(self.m.state(ST, OP), (OP, 0))
        self.assertEqual(self.m.fpwr(ST, 0x0442, b"\x00"), 1)
        self.assertEqual(self.m.fprd(ST, 0x0442, 1)[0], b"\x00")

    def test_with_the_watchdog_off_operational_is_at_once(self):
        self.m.wr16(ST, 0x0420, 0)
        self.configure()
        self.m.state(ST, PREOP)
        self.m.state(ST, SAFEOP)
        self.assertEqual(self.m.state(ST, OP), (OP, 0))
        self.s.run(1000000)
        self.assertEqual(self.m.rd16(ST, 0x0130), OP)

    def test_down_again(self):
        self.to_op()
        self.assertEqual(self.m.state(ST, SAFEOP), (SAFEOP, 0))
        self.assertEqual(self.m.state(ST, PREOP), (PREOP, 0))
        self.to_op_again = self.m.state(ST, SAFEOP)
        self.assertEqual(self.to_op_again, (SAFEOP, 0))
        self.assertEqual(self.m.state(ST, INIT), (INIT, 0))

    def test_the_master_sees_a_change_of_state(self):
        self.assertEqual(self.m.fpwr(ST, 0x0200, b"\x08\x00"), 1)
        got = self.m.xfer(Datagram(BRD, 0, 0x0000, length=2))[0]
        self.assertEqual(got.irq, 0)
        self.m.wr16(ST, 0x0120, PREOP)
        got = self.m.xfer(Datagram(BRD, 0, 0x0000, length=2))[0]
        self.assertEqual(got.irq, 0x0008)
        self.m.rd16(ST, 0x0130)
        got = self.m.xfer(Datagram(BRD, 0, 0x0000, length=2))[0]
        self.assertEqual(got.irq, 0)


class TestInputsOnly(AL):
    OUT, IN = 0, 2

    def test_a_device_with_inputs_alone(self):
        self.m.state(ST, PREOP)
        sm_set(self.m, 0, 0x1000, 4, 0x64)                                     # outputs it does not have
        sm_set(self.m, 1, 0x1010, 2, 0x20)
        self.assertEqual(self.m.state(ST, SAFEOP), (PREOP | 0x10, 0x001D))
        self.m.fpwr(ST, 0x0806, b"\x00")
        self.assertEqual(self.m.state(ST, SAFEOP, ack=True), (SAFEOP, 0))
        self.assertEqual(self.m.state(ST, OP), (OP, 0))                        # nothing to wait for


class TestEmulation(unittest.TestCase):
    def test_al_status_follows_al_control(self):
        s = Sim(sii_image(pdi_ctrl=0x0180))
        try:
            s.link(0, 1)
            s.run(400000)
            m = Master(s)
            m.apwr(0, 0x0010, struct.pack("<H", ST))
            self.assertEqual(m.fprd(ST, 0x0140, 2)[0], b"\x80\x01")
            for state in (PREOP, SAFEOP, OP, INIT, OP):
                self.assertEqual(m.state(ST, state), (state, 0))
        finally:
            s.close()


class TestEeprom(unittest.TestCase):
    def boot(self, image):
        s = Sim(image)
        s.link(0, 1)
        s.run(400000)
        m = Master(s)
        m.apwr(0, 0x0010, struct.pack("<H", ST))
        return s, m

    def test_a_wrong_checksum_is_reported_and_can_be_repaired(self):
        s, m = self.boot(sii_image(alias=0x0123, bad_checksum=True))
        try:
            self.assertEqual(m.rd16(ST, 0x0110) & 1, 0)                        # not loaded
            self.assertEqual(m.rd16(ST, 0x0502) & 0x1800, 0x1800)              # checksum wrong, nothing loaded
            self.assertEqual(m.fprd(ST, 0x0012, 2)[0], b"\x00\x00")
            # the master can still read and write it, and so repair it
            word7, st = m.ee_read(ST, 7)
            good = sii_image(alias=0x0123)
            m.ee_write(ST, 7, struct.unpack("<H", good[14:16])[0])
            self.assertEqual(m.fpwr(ST, 0x0502, struct.pack("<H", 0x0400)), 1)             # load again
            st = m.ee_wait(ST)
            self.assertEqual(st & 0x7800, 0)
            self.assertEqual(m.rd16(ST, 0x0110) & 1, 1)
            self.assertEqual(m.fprd(ST, 0x0012, 2)[0], b"\x23\x01")
        finally:
            s.close()

    def test_words_read_and_written(self):
        s, m = self.boot(sii_image(product=0x12345678, serial=0x0BADCAFE))
        try:
            self.assertEqual(m.ee_read(ST, 10)[0], 0x12345678)
            self.assertEqual(m.ee_read(ST, 14)[0], 0x0BADCAFE)
            self.assertEqual(m.ee_write(ST, 0x30, 0xA55A) & 0x7800, 0)
            self.assertEqual(m.ee_read(ST, 0x30)[0] & 0xFFFF, 0xA55A)
            self.assertEqual(m.ee_read(ST, 0x2F)[0], 0xA55A0000)
            # a write command without the enable written with it is refused
            self.assertEqual(m.fpwr(ST, 0x0502, struct.pack("<HIH", 0x0200, 0x31, 0x1111)), 1)
            self.assertEqual(m.ee_wait(ST) & 0x4000, 0x4000)
            self.assertEqual(m.ee_read(ST, 0x31)[0] & 0xFFFF, 0x0000)
        finally:
            s.close()


if __name__ == "__main__":
    unittest.main()
