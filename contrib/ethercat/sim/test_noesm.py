# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The controller with no state machine of its own (HW_ESM = 0): the AL registers are a
processor's, on the application bus, as in a controller that is run by a slave stack."""
import os
import struct
import unittest

from ecat import BRD, PREOP, Datagram, Master, Sim

PROG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "build", "esc_sim_noesm")
ST = 0x1001


@unittest.skipUnless(os.path.exists(PROG), "build/esc_sim_noesm is not built")
class TestProcessorRunsTheStates(unittest.TestCase):
    def setUp(self):
        self.s = Sim(prog=PROG)
        self.s.link(0, 1)
        self.s.run(400000)
        self.m = Master(self.s)
        self.m.apwr(0, 0x0010, struct.pack("<H", ST))

    def tearDown(self):
        self.s.close()

    def test_a_request_reaches_the_processor_and_its_answer_the_master(self):
        self.m.wr16(ST, 0x0120, PREOP)
        self.assertEqual(self.m.rd16(ST, 0x0130), 0x0001)                  # nobody has answered yet
        self.assertTrue(self.s.stat()["irq"])
        self.assertEqual(self.s.pdi_r(0x0220)[0] & 1, 1)
        self.assertEqual((self.s.pdi_r(0x0120)[0], self.s.pdi_r(0x0121)[0]), (PREOP, 0))
        self.assertFalse(self.s.stat()["irq"])                             # reading the request takes the event away
        self.s.pdi_w(0x0130, PREOP)
        self.assertEqual(self.m.rd16(ST, 0x0130), PREOP)

    def test_the_processor_reports_an_error(self):
        self.s.pdi_w(0x0130, 0x12)
        self.s.pdi_w(0x0134, 0x1D)
        self.assertEqual((self.m.rd16(ST, 0x0130), self.m.rd16(ST, 0x0134)), (0x0012, 0x001D))

    def test_the_master_is_told_of_a_change_of_state(self):
        self.m.fpwr(ST, 0x0200, b"\x08\x00")
        self.m.rd16(ST, 0x0130)
        self.assertEqual(self.m.xfer(Datagram(BRD, 0, 0, length=2))[0].irq, 0)
        self.s.pdi_w(0x0130, PREOP)
        self.assertEqual(self.m.xfer(Datagram(BRD, 0, 0, length=2))[0].irq, 0x0008)


if __name__ == "__main__":
    unittest.main()
