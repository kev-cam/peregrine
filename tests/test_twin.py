"""Transistor twins: the PDK reader, the twin's netlist, and the twin in the link.

The PDK tests need $PDK_ROOT (the directory that holds ihp-sg13g2); the
simulations also need vamos.  Sizing and characterizing a twin takes about
half a minute, the link with four twins about two.
"""

import os
import re
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from peregrine import engine
from peregrine.check import check, find_vamos, format_result
from peregrine.emit import write_all
from peregrine.emit.vams import emit_blocks
from peregrine.pdk import sg13g2
from peregrine.spec import LinkSpec
from peregrine import twin
from peregrine.twin import dint_sg13g2

HAVE_PDK = bool(os.environ.get("PDK_ROOT")) and os.path.isdir(
    os.path.join(os.environ.get("PDK_ROOT", ""), sg13g2.PDK, "libs.tech"))


class TestProfile(unittest.TestCase):
    def test_process_sets_what_is_left_open(self):
        s = LinkSpec(process="sg13g2").resolved()
        self.assertEqual((s.vdd, s.reset_ticks, s.hold_ticks), (1.2, 2, 2))
        self.assertAlmostEqual(s.int_range, 0.12)
        s = LinkSpec(process="sg13g2", vdd=1.1, reset_ticks=3).resolved()
        self.assertEqual((s.vdd, s.reset_ticks), (1.1, 3))
        s = LinkSpec().resolved()
        self.assertEqual((s.vdd, s.reset_ticks, s.hold_ticks), (0.8, 1, 2))
        self.assertAlmostEqual(s.int_range, 0.48)
        with self.assertRaises(ValueError):
            LinkSpec(process="n3").resolved()

    def test_tick_limits(self):
        for kw in (dict(reset_ticks=0), dict(hold_ticks=1), dict(reset_ticks=5, hold_ticks=4),
                   dict(int_range=2.0)):
            with self.assertRaises(ValueError, msg=kw):
                LinkSpec(**kw).resolved()

    def test_timing_generator_follows_the_ticks(self):
        d = engine.design_link(LinkSpec(name="tk", process="sg13g2", rate=4e9))
        tgen = emit_blocks(d)["tk_tgen.v"]
        self.assertIn("rst_r = (w <= 1);", tgen)
        self.assertIn("en_r  = (w >= 2 && w <= 13);", tgen)
        self.assertIn("smp_r = (w == 15);", tgen)
        self.assertEqual(d.report["integrate_ticks"], 12)
        # the integration weight is 1 over exactly those ticks
        sub = d.osr // d.spec.ticks
        w = d.weights.reshape(d.spec.ticks, sub).mean(axis=1)
        self.assertTrue((w[3:14] == 1.0).all() and (w[:2] == 0.0).all() and (w[15:] == 0.0).all())

    def test_a_rate_the_process_cannot_time_is_noted(self):
        fast = engine.design_link(LinkSpec(process="sg13g2", rate=16e9)).report["notes"]
        self.assertEqual(len(fast), 1)
        self.assertIn("shorter than a gate delay", fast[0])
        self.assertEqual(engine.design_link(LinkSpec(process="sg13g2", rate=4e9)).report["notes"], [])
        self.assertEqual(engine.design_link(LinkSpec(rate=16e9)).report["notes"], [])


class TestTwinNetlist(unittest.TestCase):
    def test_ports_are_the_behavioral_block_s(self):
        d = engine.design_link(LinkSpec(name="tk", process="sg13g2", rate=4e9))
        block = emit_blocks(d)["tk_dint.vams"]
        ports = re.search(r"^module tk_dint \(([^)]*)\);", block, re.M).group(1).replace(",", " ").split()
        net = dint_sg13g2.netlist("tk_dint_sg13g2", dict(units=1, c_int=10e-15, w_rst=6e-6))
        self.assertEqual(re.search(r"^\.subckt (\S+) (.*)$", net, re.M).groups(),
                         ("tk_dint_sg13g2", " ".join(ports)))

    def test_what_the_common_level_rejection_rests_on(self):
        net = dint_sg13g2.netlist("x", dict(units=1, c_int=10e-15, w_rst=6e-6))
        # the large devices are eight copies of the small ones, wells on the supply
        for big, small in (("xa1 b inp ta", "xa2 s tpl ta"), ("xb1 b tpl tb", "xb2 s inp tb")):
            self.assertIn(big + " vdd sg13_lv_pmos w=1u l=0.13u nf=1 mult=8", net)
            self.assertIn(small + " vdd sg13_lv_pmos w=1u l=0.13u nf=1 mult=1", net)
        # the two loads are in the same ratio
        rs = float(re.search(r"^rs s 0 (\S+)$", net, re.M).group(1))
        rb = float(re.search(r"^rb b 0 (\S+)$", net, re.M).group(1))
        self.assertAlmostEqual(rs / rb, dint_sg13g2.RATIO)
        # the second pair has its own bias branch
        self.assertIn("xmto to vbq vdd", net)
        self.assertNotIn("xmto to vbp", net)

    def test_twin_needs_a_process(self):
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        write_all(engine.design_link(LinkSpec(name="np")), tmp)
        with self.assertRaisesRegex(ValueError, "without a process"):
            twin.build(tmp, "dint")
        with self.assertRaisesRegex(ValueError, "no twin generator"):
            twin.build(tmp, "cmp")


@unittest.skipUnless(HAVE_PDK, "PDK_ROOT does not point at the IHP SG13G2 PDK")
class TestPdk(unittest.TestCase):
    def test_cards_carry_the_corner(self):
        cards = sg13g2.model_cards()
        n, p = cards["sg13_lv_nmos"], cards["sg13_lv_pmos"]
        self.assertEqual((n["type"], p["type"]), (1.0, -1.0))
        # the typical corner scales these in the PDK's files (130 ohm x 0.72 ...)
        self.assertAlmostEqual(n["rsw1"], 130.0 * 0.72, places=6)
        self.assertAlmostEqual(n["ctl"], 0.015058 * 1.208, places=9)
        self.assertGreater(len(n), 300)
        # quasi-static cards: the plain PSP module has neither of these
        for card in (n, p):
            self.assertNotIn("swnqs", card)
            self.assertNotIn("munqso", card)
        with self.assertRaises(ValueError):
            sg13g2.model_cards(corner="mos_xx")

    def test_model_source_is_one_file_with_a_lower_case_module(self):
        text = sg13g2.psp_single_file()
        self.assertEqual(len(re.findall(r"^module\s+psp103va\s*\(", text, re.M)), 1)
        left = set(re.findall(r'^\s*`include\s+"([^"]+)"', text, re.M))
        self.assertLessEqual(left, {"discipline.h", "disciplines.vams", "constants.vams", "constants.h"})

    def test_missing_pdk_is_said_plainly(self):
        with self.assertRaisesRegex(ValueError, "no ihp-sg13g2/libs.tech"):
            sg13g2.pdk_root(tempfile.gettempdir())


@unittest.skipUnless(HAVE_PDK and find_vamos(), "needs PDK_ROOT and vamos")
class TestTwinOnVamos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        cls.ip = os.path.join(cls.tmp, "gyr")
        cls.design = engine.design_link(LinkSpec(name="gyr", process="sg13g2", rate=4e9))
        write_all(cls.design, cls.ip)
        cls.said = []
        cls.record = twin.build(cls.ip, "dint", log=cls.said.append)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_twin_does_what_the_block_does(self):
        m = self.record["measured"]
        self.assertTrue(os.path.isfile(os.path.join(self.ip, "twins", "gyr_dint_sg13g2.sp")))
        # the gain it was sized for, falling off for large differences
        self.assertAlmostEqual(m["gain_small"], 1.0, delta=0.15)
        self.assertGreater(m["gain_full"], 0.5)
        self.assertLess(m["gain_full"], m["gain_small"])
        # even in the difference, emptied by the reset, holding its result
        self.assertLess(m["sign_asymmetry"], 2e-3)
        self.assertLess(m["reset_residue"], 10e-3)
        self.assertLess(m["hold_droop"], 2e-3)
        self.assertLess(m["rms_difference"], 0.1 * self.design.spec.int_range)

    def test_twin_does_not_follow_the_input_level(self):
        # What the first version of this twin got wrong: its reading followed
        # the level of the line by 23 mV and the loops ran to their limits.
        m = self.record["measured"]
        self.assertLess(m["level_spread"], 2e-3)
        self.assertLess(m["level_settling"], 3e-3)
        self.assertLess(abs(m["edge_asymmetry"]), 3e-3)

    def test_link_works_with_the_twin(self):
        path, sub = twin.twin_paths(self.ip, "gyr", "dint", "sg13g2")
        res = check(self.ip, twins={"gyr_dint": (path, sub)}, keep=True)
        self.addCleanup(shutil.rmtree, res["dir"], True)
        self.assertTrue(res["ok"], format_result(res))
        self.assertEqual(res["errors"], 0)
        self.assertEqual(res["bits"], 450)
        # all four integrators are the twin
        with open(os.path.join(res["dir"], "vamos", "simv.daidir", "ams", "deck", "vamos.sim")) as f:
            deck = f.read()
        self.assertEqual(len(re.findall(r"(?m)^xv_u_rx_u_dint\d\d \(.*\) gyr_dint_sg13g2$", deck)), 4)
        # they follow the integral of what they are given, with their own gain
        self.assertGreater(res["matchers"]["gain"], 0.5)
        self.assertLess(res["matchers"]["rms"], 0.1 * self.design.spec.int_range)


if __name__ == "__main__":
    unittest.main()
