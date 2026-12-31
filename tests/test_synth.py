# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The frames' logic synthesised onto the IHP SG13G2 cells (yosys), and its
netlists run in the frames' testbench beside the blocks as written (Icarus
Verilog).  Placing them and weighing them (OpenROAD) takes minutes and is not
done here: `pgrin frames` does it."""

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from peregrine import engine, frames, synth
from peregrine.emit import write_all
from peregrine.spec import LinkSpec

BASE = dict(name="f", rate=4e9, length=2e-3, word=8, lanes=3, spares=1, repair=64, frame=4, power=15)


def _have():
    if not (os.environ.get("YOSYS") or shutil.which("yosys")):
        return "no yosys"
    if not (os.environ.get("IVERILOG") or os.environ.get("VAMOS_IVERILOG") or shutil.which("iverilog")):
        return "no Icarus Verilog"
    try:
        synth._lib(None)
    except ValueError:
        return "no IHP SG13G2 PDK (PDK_ROOT)"
    return ""


class TestTheClocks(unittest.TestCase):
    def test_what_the_blocks_are_timed_at(self):
        c = synth.clocks(dict(rate=4e9, word=8, repair=64, frame=4))
        self.assertAlmostEqual(c["word"], 2.0)
        self.assertAlmostEqual(c["block"], 16.25)
        self.assertAlmostEqual(c["frame"], 65.0)
        spec = dict(rate=4e9, word=8, repair=64, frame=4, ser="shift")
        self.assertIn("-period 2 [get_ports clk]", synth._sdc("f", "ftx", spec))
        # a frame's maker behind a serializer that shifts has the bit's clock, gated: weighed with that
        self.assertIn("-period 0.25 [get_ports clk]", synth._sdc("f", "ftx", spec, power=True))
        self.assertIn("[get_ports tclk]", synth._sdc("f", "ftx", dict(spec, ser="tree")))
        self.assertIn("-period 16.25 [get_ports bclk]", synth._sdc("f", "frx", spec))
        conn = synth._sdc("f", "conn", spec)
        self.assertIn("-period 65 [get_ports soon]", conn)
        self.assertIn("set_clock_groups -asynchronous", conn)


@unittest.skipIf(_have(), _have())
class TestSynthesised(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-synth-")
        cls.ip = os.path.join(cls.tmp, "ip")
        cls.design = engine.design_link(LinkSpec(**BASE))
        write_all(cls.design, cls.ip)
        # the connection as the run below sets it: a netlist has no parameters to set
        cls.params = dict(PWIN=32, PHI=1, PLO=1, RHI=6, RLO=1)
        cls.syn = synth.synthesize(cls.ip, os.path.join(cls.tmp, "syn"), params=cls.params)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_what_they_come_to(self):
        lay = self.design.blocks["frame"]
        P, H, C = lay["payload"], lay["header"], lay["crc"]
        ftx, frx, conn = self.syn["ftx"], self.syn["frx"], self.syn["conn"]
        # a frame's maker: the payload and header held, 58 bits of scrambling, the check, a word, its count
        self.assertEqual(ftx["flops"], P + H + 58 + C + 8 + 5 + 2)
        self.assertEqual(ftx["gates"], 1)
        # its finder: 58 bits before, three blocks of the frame, the check, the last good frame's payload
        # and header, and counts
        self.assertEqual(frx["flops"], 58 + 3 * 64 + C + P + H + 21)
        self.assertEqual(frx["gates"], 0)                       # (it takes the falling edge: the library has no gate for that)
        # the connection: six rows of two payloads kept, the three lanes' payloads out and a row in
        self.assertGreater(conn["flops"], 6 * 2 * P + 3 * P + 2 * P)
        self.assertLess(conn["flops"], 6 * 2 * P + 3 * P + 2 * P + 260)
        self.assertGreater(conn["gates"], 6)
        for b in synth.BLOCKS:
            self.assertGreater(self.syn[b]["area"], 49.0 * self.syn[b]["flops"])
            self.assertLess(self.syn[b]["area"], 120.0 * self.syn[b]["flops"])
            with open(self.syn[b]["netlist"]) as f:
                text = f.read()
            self.assertNotIn("assign", text, b)                 # every output a cell's own
            self.assertNotIn("$_", text, b)                     # and nothing left that is not a cell

    def test_the_netlists_do_what_the_blocks_do(self):
        # wrong bits on the lines, blocks repaired, the swing asked by them: the same lines said
        defines = dict(ROWS=80, ERR=42950, **self.params)

        def lines(text):
            return [x for x in text.splitlines() if x.startswith("PGRIN")]
        written = lines(synth.run(self.ip, os.path.join(self.tmp, "rtl"), defines))
        self.assertIn("PGRIN PASS", written)
        self.assertTrue(any("net swing end=a" in x for x in written), written)
        gates = lines(synth.run(self.ip, os.path.join(self.tmp, "gl"), defines,
                                {b: self.syn[b]["netlist"] for b in synth.BLOCKS}))
        self.assertEqual(gates, written)


if __name__ == "__main__":
    unittest.main()
