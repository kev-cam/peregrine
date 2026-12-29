# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The twin of the delay ahead of the timing generator: a ramp and a
comparator (twin/vcdl_sg13g2.py).  What it is made of, how its runs are
read and what the link check does with it need no simulator; the runs on
ngspice (PDK_ROOT, ngspice, openvaf-r) are a quarter of a minute.
"""

import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from peregrine import check as check_mod
from peregrine import engine
from peregrine import twin
from peregrine.emit import write_all
from peregrine.pdk import sg13g2
from peregrine.spec import LinkSpec
from peregrine.twin import ngspice, vcdl_sg13g2 as vcdl

HAVE_PDK = bool(os.environ.get("PDK_ROOT")) and os.path.isdir(
    os.path.join(os.environ.get("PDK_ROOT", ""), sg13g2.PDK, "libs.tech"))


def link(rate=200e6, **kw):
    return engine.design_link(LinkSpec(name="tk", process="sg13g2", rate=rate, **kw))


class TestNetlist(unittest.TestCase):
    def setUp(self):
        self.lines = vcdl.netlist("tk_vcdl_sg13g2", dict(c=80e-15), dialect="ngspice").splitlines()

    def line(self, start):
        got = [l for l in self.lines if l.startswith(start + " ")]
        self.assertEqual(len(got), 1, start)
        return got[0].split()

    def test_its_ports_are_the_block_s(self):
        self.assertIn(".subckt tk_vcdl_sg13g2 clk vctl out", self.lines)
        self.assertIn("vdd vdd 0 1.2", self.lines)
        self.assertIn("vdd vdd 0 1.08", vcdl.netlist("x", dict(c=1e-14), dialect="ngspice", vdd=1.08).splitlines())

    def test_the_ramp(self):
        # a current into the capacitor all the time; an NMOS takes it, and the capacitor's charge, while the clock is low
        self.assertEqual(self.line("xmsp")[1:5], ["x", "vbp", "vdd", "vdd"])
        self.assertEqual(self.line("xmbp")[1:5], ["vbp", "vbp", "vdd", "vdd"])
        self.assertEqual(self.line("ir")[1:5], ["vbp", "0", "dc", "%.6g" % (vcdl.RAMP_I / vcdl.RAMP_BIAS)])
        self.assertEqual(self.line("xmr")[1:5], ["x", "clkb", "0", "0"])
        self.assertEqual(self.line("xip")[1:4], ["clkb", "clk", "vdd"])
        self.assertEqual(self.line("xin")[1:4], ["clkb", "clk", "0"])
        self.assertEqual(self.line("cx"), ["cx", "x", "0", "8e-14"])
        # the source is its bias device so many times over
        self.assertIn("w=%.6g" % (vcdl.SOURCE[0] / vcdl.RAMP_BIAS), self.line("xmbp"))
        self.assertIn("ng=%d" % (vcdl.SOURCE[2] // vcdl.RAMP_BIAS), self.line("xmbp"))

    def test_the_comparator(self):
        # the ramp on the mirror's diode side, the control on the output's: an even number of
        # inverters, and the output rises when the ramp is the higher
        self.assertEqual(self.line("xm1")[1:5], ["d1", "x", "tail", "0"])
        self.assertEqual(self.line("xm2")[1:5], ["o1", "vcb", "tail", "0"])
        self.assertEqual(self.line("xm3")[1:5], ["d1", "d1", "vdd", "vdd"])
        self.assertEqual(self.line("xm4")[1:5], ["o1", "d1", "vdd", "vdd"])
        self.assertEqual(vcdl.INVERTERS % 2, 0)
        self.assertEqual(self.line("xp0")[1:3], ["o2", "o1"])
        self.assertEqual(self.line("xn%d" % (vcdl.INVERTERS - 1))[1], "out")
        # a mirror that carries the pair's whole current with little voltage: at least a quarter the pair's width
        self.assertGreaterEqual(vcdl.MIRROR[0], vcdl.PAIR[0] / 4)
        self.assertEqual(len(vcdl.transistors()), 17 + 2 * vcdl.INVERTERS)

    def test_the_control_goes_through_a_follower(self):
        # the loop's control on one small gate and nothing else: what the comparator's gate gives up
        # when its current changes sides goes to a capacitor on the follower's output
        self.assertEqual([l.split()[0] for l in self.lines if " vctl " in l and l.startswith("x")], ["xf1"])
        self.assertEqual(self.line("xf1")[1:5], ["fd", "vctl", "ftail", "0"])
        self.assertEqual(self.line("xf2")[1:5], ["vcb", "vcb", "ftail", "0"])
        self.assertEqual(self.line("xf3")[1:5], ["fd", "fd", "vdd", "vdd"])
        self.assertEqual(self.line("xf4")[1:5], ["vcb", "fd", "vdd", "vdd"])
        self.assertEqual(self.line("ch"), ["ch", "vcb", "0", "%.6g" % vcdl.C_HOLD])
        self.assertLess(vcdl.FOLLOW_PAIR[0] * vcdl.FOLLOW_PAIR[1], 0.6 * vcdl.PAIR[0] * vcdl.PAIR[1])

    def test_with_a_seed_its_capacitors_are_not_what_they_were_drawn_to_be(self):
        def caps(seed):
            net = vcdl.netlist("x", dict(c=80e-15), dialect="ngspice", seed=seed)
            return {k: float(v) for k, v in re.findall(r"^(c\w+) \S+ \S+ (\S+)$", net, re.M)}

        self.assertEqual(caps(None), {"cx": 80e-15, "ch": vcdl.C_HOLD})
        a = caps(1001)
        self.assertEqual(a, caps(1001))
        self.assertNotEqual(a, caps(1002))
        # the PDK's figure: a hundredth for a square micron, so some thousandths of 80 fF and less of 2 pF
        self.assertNotEqual(a["cx"], 80e-15)
        self.assertLess(abs(a["cx"] / 80e-15 - 1.0), 5 * 0.01 / (80e-15 / 1.5e-15) ** 0.5)
        self.assertLess(abs(a["ch"] / vcdl.C_HOLD - 1.0), 5 * 0.01 / (vcdl.C_HOLD / 1.5e-15) ** 0.5)
        # the bias currents and the supply are as they are
        strip = lambda net: [l for l in net.splitlines() if not l.startswith(("cx ", "ch ", "x"))]
        self.assertEqual(strip(vcdl.netlist("x", dict(c=80e-15), dialect="ngspice", seed=1001)),
                         strip(vcdl.netlist("x", dict(c=80e-15), dialect="ngspice")))

    def test_with_a_seed_every_transistor_has_errors_of_its_own(self):
        mos = lambda **kw: {l.split()[0][1:]: l for l in
                            vcdl.netlist("x", dict(c=80e-15), dialect="ngspice", **kw).splitlines() if l.startswith("x")}
        plain, a = mos(), mos(seed=1001)
        self.assertEqual(len(plain), 21)
        self.assertTrue(all("own_" not in l for l in plain.values()))
        self.assertEqual(a, mos(seed=1001))
        self.assertNotEqual(a, mos(seed=1002))
        for t in vcdl.transistors():
            name, kind, w, length, ng = t[0], t[1], t[5], t[6], t[7]
            f = plain[name].split()
            self.assertEqual(a[name], sg13g2.mos_line(name, f[1], f[2], f[3], f[4], f[5], w, length, ng, 1,
                                                      sg13g2.mos_errors(kind, w, length, 1001, "vcdl." + name)))
        # the comparator's pair, 16 um by 0.13 um: millivolts
        vt = float(re.search(r"own_vt=(\S+)", a["m1"]).group(1))
        self.assertLess(abs(vt), 5 * 3.9e-3 / (16 * 0.13) ** 0.5)
        self.assertNotEqual(vt, 0.0)

    @unittest.skipUnless(HAVE_PDK, "PDK_ROOT does not point at the IHP SG13G2 PDK")
    def test_the_link_s_file_has_the_same_errors(self):
        a = vcdl.netlist("x", dict(c=80e-15), dialect="ngspice", seed=1001)
        v = vcdl.netlist("x", dict(c=80e-15), seed=1001)
        own = dict(x.split("=") for x in re.search(r"^xm1 .*$", a, re.M).group(0).split()[10:])
        got = dict(x.split("=") for x in re.search(r"^xm1 .*$", v, re.M).group(0).split()[6:])
        self.assertEqual((float(got["delvto"]), float(got["factuo"])), (float(own["own_vt"]), float(own["own_uo"])))
        self.assertAlmostEqual(float(got["w"]), 16e-6 + float(own["own_w"]), delta=1e-15)
        self.assertEqual(re.search(r"^cx x 0 \S+$", a, re.M).group(0), re.search(r"^cx x 0 \S+$", v, re.M).group(0))
        self.assertEqual(v.count("delvto="), 21)
        self.assertNotIn("delvto", vcdl.netlist("x", dict(c=80e-15)))

    @unittest.skipUnless(HAVE_PDK, "PDK_ROOT does not point at the IHP SG13G2 PDK")
    def test_for_the_link_it_carries_its_own_cards(self):
        text = vcdl.netlist("tk_vcdl_sg13g2", dict(c=80e-15))
        cards = set(re.findall(r"^\.model (\S+) psp103va$", text, re.M))
        self.assertTrue(cards and all(c.startswith("vd_sg13_lv_") for c in cards), cards)
        self.assertEqual(set(re.findall(r"^x\S+ \S+ \S+ \S+ \S+ (\S+) w=", text, re.M)), cards)


class TestReadingARun(unittest.TestCase):
    """simulate() on waveforms made here in ngspice's place."""

    def run_with(self, delay, high, every=1, seen=None, **how):
        import numpy as np
        d = link()
        ui = 1.0 / d.spec.rate

        def waves(deck, signals, tstep, tstop, cache, pdk_root=None, **more):
            if seen is not None:
                seen.update(more, deck=deck)
            t = np.arange(0.0, tstop, tstep)
            clk = np.where((t % ui) < ui / 2, 1.2, 0.0) * (t >= ui)
            out = np.zeros(len(t))
            for i in range(1, vcdl.CYCLES):
                if i % every == 0:
                    out[(t >= i * ui + delay) & (t < i * ui + delay + high)] = 1.2
            return t, [clk, out, np.full(len(t), -1e-4), np.full(len(t), 0.6)]

        with mock.patch.object(ngspice, "waves", waves):
            return vcdl.simulate(d, "/nowhere", "tk_vcdl_sg13g2", dict(c=80e-15), 0.6, **how)

    def test_an_edge_for_each_clock(self):
        r = self.run_with(1.5e-9, 0.8e-9)
        self.assertAlmostEqual(r["delay"], 1.5e-9, delta=5e-12)
        self.assertAlmostEqual(r["high"], 0.8e-9, delta=5e-12)
        self.assertAlmostEqual(r["supply"], 1e-4)
        self.assertAlmostEqual(r["power"], 1.2e-4)

    def test_an_edge_for_every_other_clock_is_none(self):
        self.assertIsNone(self.run_with(1.5e-9, 0.8e-9, every=2)["delay"])

    def test_a_run_with_the_parts_errors_drawn(self):
        seen = {}
        self.run_with(1.5e-9, 0.8e-9, seen=seen, corner="fast", seed=1005)
        # the corner as it is, and the errors in the deck: the transistors' and the capacitors'
        self.assertEqual(seen["corner"], "mos_ff")
        self.assertIsNone(seen.get("seed"))
        self.assertEqual(seen["deck"].count(" pg_lv_"), 21)
        self.assertNotIn("cx x 0 8e-14", seen["deck"])
        self.assertEqual(seen["deck"].splitlines()[:40],
                         vcdl.netlist("tk_vcdl_sg13g2", dict(c=80e-15), dialect="ngspice", vdd=1.32, seed=1005).splitlines()[:40])
        seen = {}
        self.run_with(1.5e-9, 0.8e-9, seen=seen, corner="fast")
        self.assertEqual(seen["corner"], "mos_ff")
        self.assertNotIn(" pg_lv_", seen["deck"])
        self.assertIn("cx x 0 8e-14", seen["deck"])


class _Measure:
    def measure(self, law, high=lambda v, corner: 1e-9, draws=0, drawn=lambda seed, corner: (0.0, 1.0)):
        """measure() with simulate() by a law here.  drawn: for a seed, seconds
        its edge is late by and what its slope is of the law's (None: no edge)."""
        d = link()
        k_d = d.blocks["vcdl"]["k_d"]

        def simulate(design, twins_dir, sub, size, vctl, corner="typical", pdk_root=None, c_ctl=None, seed=None):
            dl = law(vctl, corner)
            if seed is not None and dl is not None:
                own = drawn(seed, corner)
                dl = None if own is None else dl + own[0] + (own[1] - 1.0) * k_d * vctl
            return dict(corner=corner, vctl=vctl, delay=dl, high=None if dl is None else high(vctl, corner),
                        supply=1e-4, power=1.2e-4, moves=2e-3 if c_ctl else None)

        log = []
        with mock.patch.object(vcdl, "simulate", simulate), mock.patch.object(vcdl, "DRAWS", draws):
            return vcdl.measure(d, "/nowhere", "tk_vcdl_sg13g2", dict(c=80e-15), log=log.append), d, log


class TestMeasuring(_Measure, unittest.TestCase):
    def test_a_delay_as_the_block_s_and_a_third_of_a_nanosecond_more(self):
        k_d = link().blocks["vcdl"]["k_d"]
        m, d, log = self.measure(lambda v, corner: 0.3e-9 + k_d * v)
        self.assertTrue(m["ok"])
        a = m["at_rate"]
        self.assertAlmostEqual(a["slope"], k_d, delta=1e-3 * k_d)
        self.assertAlmostEqual(a["extra"], 0.3e-9, delta=1e-12)
        self.assertEqual(a["works"], (0.3, 1.05))
        self.assertEqual(len(a["curve"]), 16)
        # a corner's controls stop a tenth of a volt under its supply
        self.assertEqual(m["corners"]["slow"]["works"][1], 0.95)
        self.assertEqual(len(log), 3)

    def test_where_it_works(self):
        k_d = link().blocks["vcdl"]["k_d"]
        # no edge under 0.4 V, twice the slope above 0.8 V, and too short a pulse above 0.9 V
        law = lambda v, corner: None if v < 0.4 else 0.3e-9 + k_d * v + (k_d * (v - 0.8) if v > 0.8 else 0.0)
        m, d, log = self.measure(law, high=lambda v, corner: 1e-9 if v <= 0.9 else 1e-10)
        self.assertEqual(m["at_rate"]["works"], (0.4, 0.8))
        self.assertTrue(m["ok"])

    def test_a_corner_at_which_the_loop_s_control_is_out_of_it(self):
        k_d = link().blocks["vcdl"]["k_d"]
        law = lambda v, corner: None if (corner == "slow" and v < 0.7) else 0.3e-9 + k_d * v
        m, d, log = self.measure(law)
        self.assertFalse(m["ok"])
        self.assertIn("no edge", log[1])

    def test_what_a_record_says_and_what_the_link_is_given(self):
        k_d = link().blocks["vcdl"]["k_d"]
        m, d, log = self.measure(lambda v, corner: 0.3e-9 + k_d * v)
        rec = dict(subckt="tk_vcdl_sg13g2", measured=m, size=dict(c=80e-15, ramp=vcdl.RAMP_I, tail=vcdl.TAIL_I, transistors=21))
        text = vcdl.summary(rec, d)
        self.assertIn("ramp              48 uA into 80 fF", text)
        self.assertIn("slow corner       ss transistors, 1.08 V, 125 C: ", text)
        self.assertIn("in the link       the receiver's clock 300 ps earlier", text)
        self.assertIn("the control       as a capacitor of 50 fF, the loop's: it moves over 2 mV in a symbol", text)
        # no draws were made
        self.assertEqual(m["drawn"], {})
        self.assertNotIn("  not alike  ", text)
        self.assertIn("not in that       parts that are not alike, its own noise", text)
        tmp = tempfile.mkdtemp(prefix="pgrin-vcdl-")
        self.addCleanup(shutil.rmtree, tmp, True)
        self.assertIsNone(vcdl.extra(tmp, "tk"))
        os.makedirs(os.path.join(tmp, "twins"))
        with open(os.path.join(tmp, "twins", "tk_vcdl_sg13g2.json"), "w") as f:
            json.dump(rec, f)
        self.assertAlmostEqual(vcdl.extra(tmp, "tk"), 0.3e-9, delta=1e-12)


class TestPartsNotAlike(_Measure, unittest.TestCase):
    """measure() with draws: twins whose parts have errors of their own."""

    def setUp(self):
        self.k_d = link().blocks["vcdl"]["k_d"]
        self.law = lambda v, corner: 0.3e-9 + self.k_d * v

    def test_the_edge_s_place_and_the_slope_over_the_draws(self):
        # four twins: their edges 30 ps and 10 ps either side, their slopes 2% and 4% either side
        own = {1001: (-30e-12, 0.96), 1002: (-10e-12, 0.98), 1003: (10e-12, 1.02), 1004: (30e-12, 1.04)}
        m, d, log = self.measure(self.law, draws=4, drawn=lambda seed, corner: own[seed])
        self.assertTrue(m["ok"])
        self.assertEqual(sorted(m["drawn"]), ["fast", "slow", "typical"])
        v0 = d.blocks["sync"]["vph0"]
        for corner, r in m["drawn"].items():
            self.assertEqual((r["corner"], r["draws"], r["lost"]), (corner, 4, 0))
            mean, sigma, least, most = r["slope"]
            self.assertAlmostEqual(mean / self.k_d, 1.0, delta=1e-6)
            self.assertAlmostEqual(sigma / self.k_d, (0.004 / 3) ** 0.5, delta=1e-6)
            self.assertAlmostEqual(least / self.k_d, 0.96, delta=1e-6)
            self.assertAlmostEqual(most / self.k_d, 1.04, delta=1e-6)
            # the delay where the design's loop rests: the law's, and each twin's own
            each = [self.law(v0, corner) + s + (g - 1.0) * self.k_d * v0 for s, g in own.values()]
            self.assertAlmostEqual(r["delay"][0], sum(each) / 4, delta=1e-15)
            self.assertAlmostEqual(r["delay"][2], min(each), delta=1e-15)
            self.assertAlmostEqual(r["delay"][3], max(each), delta=1e-15)
            self.assertGreater(r["delay"][1], 20e-12)
            self.assertAlmostEqual(r["high"], 1e-9)
        # the three corners, then the draws at each
        self.assertEqual(len(log), 7)
        self.assertIn("4 twins at each corner, every transistor and capacitor with an error of its own", log[3])
        self.assertEqual(log[4], "  typical corner: the edge 75.32 ps rms about 1.66 ns (1.5% of a symbol; 36.16 mV of the "
                                 "control), from 1.576 ns to 1.745 ns; 2.083 ns a volt, 3.7% rms, from 2 ns to 2.167 ns; "
                                 "over 4 twins")
        text = vcdl.summary(dict(subckt="tk_vcdl_sg13g2", measured=m,
                                 size=dict(c=80e-15, ramp=vcdl.RAMP_I, tail=vcdl.TAIL_I, transistors=21)), d)
        self.assertIn("  not alike         transistors and capacitors with errors of their own, from the PDK's models: "
                      "the edge ", text)
        self.assertIn("\n    slow corner     the edge ", text)
        self.assertIn("\n    fast corner     the edge ", text)
        self.assertIn("not in that       its own noise", text)

    def test_a_twin_that_gives_no_edge(self):
        m, d, log = self.measure(self.law, draws=4,
                                 drawn=lambda seed, corner: None if (seed, corner) == (1003, "slow") else (0.0, 1.0))
        self.assertFalse(m["ok"])
        self.assertEqual((m["drawn"]["slow"]["draws"], m["drawn"]["slow"]["lost"]), (3, 1))
        self.assertEqual(m["drawn"]["typical"]["lost"], 0)
        self.assertIn("over 3 twins; 1 more gave no edge", log[5])

    def test_a_twin_whose_slope_is_far_from_the_block_s(self):
        m, d, log = self.measure(self.law, draws=4, drawn=lambda seed, corner: (0.0, 1.6 if seed == 1002 else 1.0))
        self.assertFalse(m["ok"])
        m, d, log = self.measure(self.law, draws=4, drawn=lambda seed, corner: (0.0, 1.4 if seed == 1002 else 1.0))
        self.assertTrue(m["ok"])

    def test_twins_whose_output_is_not_high_for_long(self):
        m, d, log = self.measure(self.law, draws=4)
        self.assertTrue(m["ok"])
        with mock.patch.object(vcdl, "WIDTH", 2e-9):
            # (the twin as drawn is then said not to work anywhere, and that is not the draws')
            self.assertFalse(self.measure(self.law, draws=4)[0]["ok"])

    def test_draws_of_which_few_give_an_edge(self):
        with self.assertRaisesRegex(ValueError, r"no edge with its parts' errors drawn \(1 of 4 draws did\)"):
            self.measure(self.law, draws=4, drawn=lambda seed, corner: (0.0, 1.0) if seed == 1001 else None)


class TestInTheLink(unittest.TestCase):
    def test_the_link_check_takes_it_and_moves_the_receiver_s_clock(self):
        self.assertIn("vcdl", twin.IN_THE_LINK)
        self.assertIs(twin.generator("vcdl", "sg13g2"), vcdl)
        tmp = tempfile.mkdtemp(prefix="pgrin-vcdl-")
        self.addCleanup(shutil.rmtree, tmp, True)
        write_all(link(lanes=2), tmp)
        with self.assertRaisesRegex(ValueError, "taken up for a lane alone"):
            check_mod.check(tmp, early=0.3e-9)
        one = tempfile.mkdtemp(prefix="pgrin-vcdl-")
        self.addCleanup(shutil.rmtree, one, True)
        write_all(link(), one)
        with self.assertRaisesRegex(ValueError, "half a symbol"):
            check_mod.check(one, early=2.6e-9)


@unittest.skipUnless(HAVE_PDK and ngspice.available(), "needs PDK_ROOT, ngspice and openvaf-r")
class TestVcdlOnNgspice(unittest.TestCase):
    """The twin of a 200 Mb/s link's delay, sized and run at the three corners."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-vcdl-")
        cls.d = link()
        write_all(cls.d, cls.tmp)
        cls.log = []
        with mock.patch.object(vcdl, "DRAWS", 8):
            cls.rec = twin.build(cls.tmp, "vcdl", log=cls.log.append)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, True)

    def test_with_parts_that_are_not_alike(self):
        m = self.rec["measured"]
        k_d, ui = self.d.blocks["vcdl"]["k_d"], 1.0 / self.d.spec.rate
        self.assertEqual(sorted(m["drawn"]), ["fast", "slow", "typical"])
        for corner, r in m["drawn"].items():
            self.assertEqual((r["draws"], r["lost"]), (8, 0), corner)
            # the edge tens of picoseconds from one twin to the next, under a hundredth of a symbol or so
            self.assertGreater(r["delay"][1], 5e-12)
            self.assertLess(r["delay"][1], 0.012 * ui)
            # and how it grows with the control within a few parts in a hundred of the block's
            self.assertAlmostEqual(r["slope"][0] / k_d, 1.0, delta=0.15)
            self.assertLess(r["slope"][1] / k_d, 0.05)
            self.assertGreater(r["high"], 1e-9)
        self.assertIn("not alike", vcdl.summary(self.rec, self.d))

    def test_its_delay_grows_as_the_block_s(self):
        m = self.rec["measured"]
        k_d, v0 = self.d.blocks["vcdl"]["k_d"], self.d.blocks["sync"]["vph0"]
        self.assertTrue(m["ok"], self.log)
        self.assertAlmostEqual(m["at_rate"]["slope"] / k_d, 1.0, delta=0.03)
        for r in [m["at_rate"]] + list(m["corners"].values()):
            self.assertAlmostEqual(r["slope"] / k_d, 1.0, delta=0.15)
            lo, hi = r["works"]
            self.assertLessEqual(lo, v0 - 0.1)
            self.assertGreaterEqual(hi, v0 + 0.15)
            # what the comparator adds: under a nanosecond, and less than the half symbol the clock starts in
            self.assertGreater(r["extra"], 0.0)
            self.assertLess(r["extra"], 1e-9)
            self.assertLess(r["power"], 250e-6)

    def test_what_is_written(self):
        with open(os.path.join(self.tmp, "twins", "tk_vcdl_sg13g2.sp")) as f:
            text = f.read()
        self.assertIn(".subckt tk_vcdl_sg13g2 clk vctl out", text)
        self.assertIn("* Sized for 'tk': 48 uA into ", text)
        self.assertAlmostEqual(vcdl.extra(self.tmp, "tk"), self.rec["measured"]["at_rate"]["extra"])
        self.assertIn("in the link", vcdl.summary(self.rec, self.d))


@unittest.skipUnless(HAVE_PDK and ngspice.available() and check_mod.find_vamos(), "needs PDK_ROOT, ngspice, openvaf-r and vamos")
class TestVcdlInTheLink(unittest.TestCase):
    """The link with the twin in the delay's place, on vamos: some minutes."""

    def test_the_link_passes_with_it(self):
        tmp = tempfile.mkdtemp(prefix="pgrin-vcdl-")
        self.addCleanup(shutil.rmtree, tmp, True)
        ip = os.path.join(tmp, "tk")
        d = link(length=2e-3, word=8)
        write_all(d, ip)
        with mock.patch.object(vcdl, "DRAWS", 0):
            twin.build(ip, "vcdl", log=lambda *a: None)
        res = check_mod.check(ip, twins={"tk_vcdl": twin.twin_paths(ip, "tk", "vcdl", "sg13g2")},
                              early=round(vcdl.extra(ip, "tk") * 1e15) * 1e-15)
        self.addCleanup(shutil.rmtree, res["dir"], True)
        self.assertTrue(res["ok"], check_mod.format_result(res))
        self.assertEqual((res["errors"], res["dubious"]), (0, 0))
        self.assertLess(abs(res["vph"] - res["vph_expected"]) * d.blocks["vcdl"]["k_d"] / d.ui, 0.03)


if __name__ == "__main__":
    unittest.main()
