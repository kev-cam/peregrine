# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The expected-waveform generators' twin: a buffer, two strings of resistors
and switches (twin/pred_sg13g2.py).  What it is made of, where the link check
puts it and how a run of it is read need no simulator; the run itself on
ngspice (PDK_ROOT, ngspice, openvaf-r) is a few seconds a corner.
"""

import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from peregrine import check as check_mod
from peregrine import engine
from peregrine import twin
from peregrine.emit import write_all
from peregrine.emit.vams import matcher_names
from peregrine.pdk import sg13g2
from peregrine.spec import LinkSpec
from peregrine.twin import ngspice, pred_sg13g2 as pred, tgen_sg13g2 as tgen

HAVE_PDK = bool(os.environ.get("PDK_ROOT")) and os.path.isdir(
    os.path.join(os.environ.get("PDK_ROOT", ""), sg13g2.PDK, "libs.tech"))


def link(rate=200e6, **kw):
    return engine.design_link(LinkSpec(name="tk", process="sg13g2", rate=rate, **kw))


class TestPlan(unittest.TestCase):
    def test_a_level_is_the_tap_its_code_up(self):
        d = link()
        p = pred.plan(d)
        lsb = engine.full_scale(d.spec) / (2 ** d.spec.template_bits - 1)
        self.assertAlmostEqual(p["lsb"], lsb)
        self.assertEqual([m[0] for m in p["matchers"]], [x[2] for x in matcher_names(d)])
        for (ctx, sym, sfx), (_, cls, codes) in zip(matcher_names(d), p["matchers"]):
            np.testing.assert_allclose(np.array(codes) * lsb, d.levels[(ctx, sym)], atol=1e-9)
            self.assertEqual(cls, {"late": "l", "early": "e", "nom": "n"}[engine.timing_class(d.spec.history, ctx, sym)])
        self.assertEqual(p["used"], sorted({c for m in p["matchers"] for c in m[2]}))
        self.assertGreater(len(p["used"]), 1)

    def test_the_two_strings_are_the_dither_s_two_halves(self):
        d = link()
        p = pred.plan(d)
        eps = d.blocks["pred"]["eps"]
        # a tap of the shorter string over the same tap of the longer: (1 + eps) / (1 - eps), as whole units give it
        self.assertAlmostEqual(p["down"] / p["up"], (1 + eps) / (1 - eps), delta=0.005)
        # and the two about the level the gain control asks for: what is left the amplitude loop takes up
        self.assertAlmostEqual((p["total"] / p["up"] + p["total"] / p["down"]) / 2, 1.0, delta=0.01)
        self.assertLess(p["used"][-1], p["up"])

    def test_a_link_it_is_not_made_for(self):
        with self.assertRaisesRegex(ValueError, "made for a tick of 220 ps or more"):
            pred.plan(link(4e9))
        with self.assertRaisesRegex(ValueError, "have to be steps"):
            pred.plan(link(template_bits=0))


class TestNetlist(unittest.TestCase):
    """As a run on ngspice has it: the PDK's files are not read."""

    def setUp(self):
        self.d = link()
        self.p = pred.plan(self.d)
        self.text = pred.netlist("tk_pred_sg13g2", self.d, dialect="ngspice")
        self.lines = self.text.splitlines()

    def line(self, start):
        got = [l for l in self.lines if l.startswith(start + " ")]
        self.assertEqual(len(got), 1, start)
        return got[0].split()

    def test_its_ports(self):
        want = ["p%s_%d" % (sfx, k) for sfx, _, _ in self.p["matchers"] for k in range(8)]
        want += ["gd", "vgn"] + ["e%s" % sfx for sfx, _, _ in self.p["matchers"]]
        self.assertEqual(pred.ports(self.p), want)
        self.assertIn(".subckt tk_pred_sg13g2 " + " ".join(want), self.lines)

    def test_a_string_s_taps_are_whole_units_from_ground(self):
        for tag, n in (("u", self.p["up"]), ("d", self.p["down"])):
            at, node = 0.0, "0"
            for c in pred.level_lines(self.p) + [n]:
                name, hi, lo, value = self.line("r%s%d" % (tag, c))
                self.assertEqual(lo, node)
                self.assertEqual(hi, "vb" if c == n else "%s%d" % (tag, c))
                at += float(value)
                self.assertAlmostEqual(at, c * pred.UNIT, delta=1e-5 * at)
                node = hi
        self.assertAlmostEqual(pred.UNIT, 164.6, delta=0.1)

    def test_a_level_s_line_is_on_one_string_or_the_other(self):
        self.assertEqual(pred.level_lines(self.p), [c for c in self.p["used"] if c])
        for c in pred.level_lines(self.p):
            self.assertEqual(self.line("xsu%d" % c)[1:6], ["l%d" % c, "gd", "u%d" % c, "0", "sg13_lv_nmos"])
            self.assertEqual(self.line("xsd%d" % c)[1:6], ["l%d" % c, "gdb", "d%d" % c, "0", "sg13_lv_nmos"])
        self.assertEqual(self.line("xgp")[1:6], ["gdb", "gd", "vdd", "vdd", "sg13_lv_pmos"])
        self.assertEqual(self.line("xgn")[1:6], ["gdb", "gd", "0", "0", "sg13_lv_nmos"])

    def test_a_generator_is_a_switch_a_phase(self):
        n = 0
        for sfx, _, codes in self.p["matchers"]:
            for k, c in enumerate(codes):
                got = self.line("xg%s_%d" % (sfx, k))
                # (a level of no steps is ground itself)
                self.assertEqual(got[1:6], ["e%s" % sfx, "p%s_%d" % (sfx, k), "l%d" % c if c else "0", "0", "sg13_lv_nmos"])
                self.assertIn("w=%.6g" % pred.SWITCH_W, got)
                n += 1
        self.assertEqual(n, 8 * len(self.p["matchers"]))
        self.assertEqual(len(pred.transistors(self.p, 0.6)), 9 + 2 * len(pred.level_lines(self.p)) + n)

    def test_the_buffer(self):
        # the gain control on the side that drives the output device, the strings' top on the mirror's:
        # a top that is too high takes current from the output device
        self.assertEqual(self.line("xm1")[1:5], ["o1", "vgn", "tail", "0"])
        self.assertEqual(self.line("xm2")[1:5], ["d2", "vb", "tail", "0"])
        self.assertEqual(self.line("xm3")[1:5], ["d2", "d2", "vdd", "vdd"])
        self.assertEqual(self.line("xm4")[1:5], ["o1", "d2", "vdd", "vdd"])
        self.assertEqual(self.line("xmp")[1:5], ["vb", "o1", "vdd", "vdd"])
        self.assertEqual(self.line("cc")[1:3], ["o1", "vb"])
        self.assertEqual(self.line("ct")[1:3], ["vb", "0"])
        self.assertEqual(self.line("ib")[1:3], ["vdd", "nb"])
        # the output device is the mirror's, as many times over as the strings' current is half the pair's
        vgn1 = self.d.blocks["pred"]["vgn_unit"]
        i = vgn1 / (self.p["up"] * pred.UNIT) + vgn1 / (self.p["down"] * pred.UNIT)
        self.assertAlmostEqual(pred.currents(self.p, vgn1), i)
        k = round(i / (pred.TAIL / 2))
        self.assertGreater(k, 4)
        self.assertEqual(pred.output_device(self.p, vgn1), (pred.MIRROR[0] * k, pred.MIRROR[1], pred.MIRROR[2] * k))
        self.assertIn("l=%.6g" % pred.MIRROR[1], self.line("xmp"))
        self.assertIn("ng=%d" % (pred.MIRROR[2] * k), self.line("xmp"))

    def test_the_supply_is_inside_it(self):
        self.assertIn("vdd vdd 0 1.2", self.lines)
        self.assertIn("vdd vdd 0 1.08", pred.netlist("x", self.d, dialect="ngspice", vdd=1.08).splitlines())

    @unittest.skipUnless(HAVE_PDK, "PDK_ROOT does not point at the IHP SG13G2 PDK")
    def test_for_the_link_it_carries_its_own_cards(self):
        text = pred.netlist("tk_pred_sg13g2", self.d)
        self.assertIn('.hdl "psp103_sg13g2.va"', text)
        cards = set(re.findall(r"^\.model (\S+) psp103va$", text, re.M))
        self.assertTrue(cards)
        self.assertTrue(all(c.startswith("pr_sg13_lv_") for c in cards), cards)
        # every transistor is one of them
        used = set(re.findall(r"^x\S+ \S+ \S+ \S+ \S+ (\S+) w=", text, re.M))
        self.assertEqual(used, cards)
        self.assertIn("SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 AND Apache-2.0", text)


class TestInTheLink(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pgrin-pred-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def rx(self, d):
        write_all(d, self.tmp)
        with open(os.path.join(self.tmp, "vams", "tk_rx.vams")) as f:
            return f.read()

    def test_the_receiver_gets_the_one_block(self):
        for kw in (dict(), dict(history=0)):
            d = link(**kw)
            p = pred.plan(d)
            rx = self.rx(d)
            text, shell = pred.in_the_link(rx, "tk", d)
            self.assertEqual(len(re.findall(r"^  tk_pred\w+ u_pred\w+ \(", rx, re.M)), len(p["matchers"]))
            self.assertEqual(re.findall(r"^  tk_pred\w* u_pred\w* \(", text, re.M), ["  tk_pred u_pred ("])
            inst = re.search(r"^  tk_pred u_pred \((.*?)\);\n", text, re.M | re.S).group(1)
            conn = dict(re.findall(r"\.(\w+)\(([^()]*)\)", inst))
            self.assertEqual(list(conn), pred.ports(p))
            for sfx, cls, codes in p["matchers"]:
                for k in range(len(codes)):
                    self.assertEqual(conn["p%s_%d" % (sfx, k)], "ph_%s[%d]" % (cls, k))
                self.assertEqual(conn["e%s" % sfx], "e%s" % sfx)
            self.assertEqual((conn["gd"], conn["vgn"]), ("gd", "vgn"))
            # and nothing else of it is changed
            strip = lambda t: re.sub(r"^  tk_pred\w* u_pred\w* \(.*?\);\n", "", t, flags=re.M | re.S)
            self.assertEqual(strip(text), strip(rx))
            self.assertEqual(text.count("tk_dint u_dint"), len(p["matchers"]))
            # the block's port directions, for the simulator
            self.assertIn("module tk_pred (%s);" % ", ".join(pred.ports(p)), shell)
            self.assertEqual(re.findall(r"^  output (\w+);$", shell, re.M), ["e%s" % m[0] for m in p["matchers"]])
            self.assertEqual(re.findall(r"^  input (\w+);$", shell, re.M), pred.ports(p)[:-len(p["matchers"])])

    def test_a_receiver_that_is_not_the_design_s(self):
        d = link()
        rx = re.sub(r"^  tk_pred11 u_pred11 \(.*?\);\n", "", self.rx(d), flags=re.M | re.S)
        with self.assertRaisesRegex(ValueError, "not those of the design"):
            pred.in_the_link(rx, "tk", d)

    def test_the_link_check_takes_it_in_a_lane_alone(self):
        self.assertEqual(twin.IN_THE_LINK, ("dint", "drv", "pred"))
        self.assertIs(twin.generator("pred", "sg13g2"), pred)
        write_all(link(), self.tmp)
        with self.assertRaisesRegex(ValueError, "their twin is in their place"):
            check_mod.check(self.tmp, twins={"tk_pred": ("x.sp", "tk_pred_sg13g2")}, levels="mean")
        lanes = tempfile.mkdtemp(prefix="pgrin-pred-")
        self.addCleanup(shutil.rmtree, lanes, True)
        write_all(link(lanes=2), lanes)
        with self.assertRaisesRegex(ValueError, "tried in a lane alone"):
            check_mod.check(lanes, twins={"tk_pred": ("x.sp", "tk_pred_sg13g2")})


class TestPhases(unittest.TestCase):
    def test_they_are_the_timing_generator_s(self):
        d = link()
        w = {n: (a, b) for n, a, b in tgen.windows(d.spec)}
        got = pred.windows(d)
        self.assertEqual(len(got), 8 * len(pred.plan(d)["matchers"]))
        for sfx, cls, codes in pred.plan(d)["matchers"]:
            for k in range(len(codes)):
                self.assertEqual(got[(sfx, k)], w["ph_%s%d" % (cls, k)])

    def test_as_a_run_of_its_twin_had_them(self):
        d = link()
        edges = {"ph_%s%d" % (cls, k): (0.01 * k, 0.5 - 0.1 * k) for cls in "nle" for k in range(8)}
        plain, got = pred.windows(d), pred.windows(d, edges)
        for sfx, cls, codes in pred.plan(d)["matchers"]:
            for k in range(len(codes)):
                self.assertAlmostEqual(got[(sfx, k)][0], plain[(sfx, k)][0] + 0.01 * k)
                self.assertAlmostEqual(got[(sfx, k)][1], plain[(sfx, k)][1] + 0.5 - 0.1 * k)

    def test_the_edges_of_the_twin_beside_it(self):
        tmp = tempfile.mkdtemp(prefix="pgrin-pred-")
        self.addCleanup(shutil.rmtree, tmp, True)
        self.assertEqual(pred.timing_edges(tmp, "tk"), {})
        run = lambda x, ok=True: dict(ok=ok, edges={"ph_n0": [x, -x]})
        rec = dict(measured=dict(at_rate=run(0.1), corners=dict(slow=run(0.2), fast=run(0.3, ok=False))),
                   layout=dict(measured=dict(at_rate=run(0.4), corners=dict(slow=None))))
        with open(os.path.join(tmp, "tk_tgen_sg13g2.json"), "w") as f:
            json.dump(rec, f)
        # the layout's where it was run, the cells' elsewhere, and none of a run that did not make the ticks
        self.assertEqual(pred.timing_edges(tmp, "tk"), {"typical": ({"ph_n0": (0.4, -0.4)}, "layout"),
                                                        "slow": ({"ph_n0": (0.2, -0.2)}, "cells")})


class TestReadingARun(unittest.TestCase):
    """simulate() on waveforms made here in ngspice's place."""

    def run_with(self, make, **kw):
        d = link()
        p = pred.plan(d)
        s = d.spec
        tick, ui = d.tick, d.tick * s.ticks
        vgn = d.blocks["sync"]["vgn0"]
        ideal = pred.windows(d)
        symbols = pred.STEP_SYMBOLS if kw.get("step") else pred.SYMBOLS

        def waves(deck, signals, tstep, tstop, cache, pdk_root=None, **more):
            self.assertEqual(more.get("threads"), 1)
            t = np.arange(0.0, tstop, tick / 40.0)
            out = []
            for sfx, cls, codes in p["matchers"]:
                v = np.zeros(len(t))
                for i in range(symbols):
                    for k, c in enumerate(codes):
                        a, b = ideal[(sfx, k)]
                        m = (t >= ui + i * ui + a * tick) & (t < ui + i * ui + b * tick)
                        v[m] = make(sfx, i % 2 == 0, c * p["lsb"] * vgn / 0.6, p["eps"])
                out.append(v)
            return t, out + [np.full(len(t), vgn), np.full(len(t), -100e-6)]

        with mock.patch.object(ngspice, "waves", waves):
            return pred.simulate(d, "/nowhere", "tk_pred_sg13g2", **kw), p

    def test_outputs_that_are_the_block_s(self):
        r, p = self.run_with(lambda sfx, high, level, eps: level * (1 + eps * (1 if high else -1)))
        self.assertTrue(r["ok"])
        for o in r["outputs"].values():
            self.assertAlmostEqual(o["high"], 0.0, delta=1e-3)
            self.assertAlmostEqual(o["low"], 0.0, delta=1e-3)
        self.assertAlmostEqual(r["scale"], 1.0, delta=1e-3)
        self.assertAlmostEqual(r["dither"], p["eps"], delta=5e-4)
        self.assertAlmostEqual(r["supply"], 100e-6, delta=1e-9)
        self.assertAlmostEqual(r["power"], 120e-6, delta=1e-9)
        self.assertAlmostEqual(r["short"], 0.0, delta=1e-6)

    def test_one_output_a_tenth_low(self):
        r, p = self.run_with(lambda sfx, high, level, eps: level * (1 + eps * (1 if high else -1)) * (0.9 if sfx == "11" else 1))
        self.assertFalse(r["ok"])
        # (of the highest level, which most of that generator's are)
        self.assertLess(r["outputs"]["11"]["high"], -0.07)
        self.assertGreater(r["outputs"]["11"]["high"], -0.11)
        self.assertAlmostEqual(r["outputs"]["00"]["high"], 0.0, delta=1e-3)
        self.assertAlmostEqual(r["outputs"]["01"]["low"], 0.0, delta=1e-3)

    def test_a_dither_of_half_the_size(self):
        r, p = self.run_with(lambda sfx, high, level, eps: level * (1 + 0.5 * eps * (1 if high else -1)))
        self.assertAlmostEqual(r["dither"], 0.5 * p["eps"], delta=5e-4)
        self.assertFalse(r["ok"])

    def test_levels_all_a_hundredth_low_are_the_gain_loop_s_to_take_up(self):
        r, p = self.run_with(lambda sfx, high, level, eps: 0.99 * level * (1 + eps * (1 if high else -1)))
        self.assertTrue(r["ok"])
        self.assertAlmostEqual(r["scale"], 0.99, delta=1e-3)

    def test_a_step_of_the_gain_control(self):
        r, p = self.run_with(lambda sfx, high, level, eps: level * (1 + eps * (1 if high else -1)), step=0.03)
        self.assertTrue(r["ok"])
        self.assertIn("top_after", r)
        self.assertEqual(r["settled"], 0.0)


class TestMeasuring(unittest.TestCase):
    def measure(self, bad=(), ticks=None):
        d = link()
        tmp = tempfile.mkdtemp(prefix="pgrin-pred-")
        self.addCleanup(shutil.rmtree, tmp, True)
        if ticks:
            with open(os.path.join(tmp, "tk_tgen_sg13g2.json"), "w") as f:
                json.dump(ticks, f)
        calls = []

        def simulate(design, twins_dir, sub, corner="typical", vgn=None, edges=None, step=0.0, pdk_root=None):
            calls.append((corner, bool(edges), step))
            ok = (corner, bool(edges)) not in bad
            return dict(ok=ok, outputs={"00": dict(high=0.01, low=-0.01, worst=0.01)}, scale=0.99, dither=0.039,
                        power=1e-4, top_after=(0.59, 0.63, 0.625), settled=1e-8)

        log = []
        with mock.patch.object(pred, "simulate", simulate), mock.patch.object(pred, "follows", lambda *a, **k: (0.4, 0.9)):
            return pred.measure(d, tmp, "tk_pred_sg13g2", "tk", log=log.append), calls, log

    def test_three_corners_a_step_and_the_range(self):
        m, calls, log = self.measure()
        self.assertEqual(sorted(calls), [("fast", False, 0.0), ("slow", False, 0.0), ("typical", False, 0.0),
                                         ("typical", False, 0.03)])
        self.assertEqual(calls[0], ("typical", False, 0.0))       # alone, first: the models are compiled once
        self.assertTrue(m["ok"])
        self.assertEqual(sorted(m["corners"]), ["fast", "slow"])
        self.assertEqual(m["follows"], (0.4, 0.9))
        self.assertEqual((m["with_ticks"], m["ticks_from"]), ({}, None))
        self.assertEqual(len(log), 3)

    def test_with_the_timing_generator_s_twin_beside_it(self):
        run = dict(ok=True, edges={"ph_%s%d" % (c, k): [0.0, 0.3] for c in "nle" for k in range(8)})
        m, calls, log = self.measure(ticks=dict(measured=dict(at_rate=run, corners=dict(slow=run))))
        self.assertEqual(sorted(m["with_ticks"]), ["slow", "typical"])
        self.assertEqual(m["ticks_from"], "cells")
        self.assertIn(("slow", True, 0.0), calls)
        self.assertEqual(len(log), 5)

    def test_a_corner_that_is_not_as_the_block(self):
        self.assertFalse(self.measure(bad={("slow", False)})[0]["ok"])
        self.assertFalse(self.measure(bad={("typical", False)})[0]["ok"])

    def test_what_a_record_says(self):
        m, _, _ = self.measure()
        m["at_rate"].update(top=0.595, vgn=0.596, short=2e-4, supply=1e-4, vdd=1.2, temp=27.0)
        for c, v in (("slow", 1.08), ("fast", 1.32)):
            m["corners"][c].update(vdd=v, temp=125.0)
        d = link()
        p = pred.plan(d)
        rec = dict(subckt="tk_pred_sg13g2", measured=m,
                   size=dict(matchers=[list(x) for x in p["matchers"]], used=p["used"], up=p["up"], down=p["down"],
                             unit=pred.UNIT, c_loop=pred.C_LOOP, c_top=pred.C_TOP, output_device=[38e-6, 0.5e-6, 38]))
        text = pred.summary(rec, d)
        self.assertIn("strings           %d and %d units of 164.6 ohm" % (p["up"], p["down"]), text)
        self.assertIn("at 200 Mb/s", text)
        self.assertIn("slow corner       ss transistors, 1.08 V, 125 C: as the block", text)
        self.assertIn("followed within 1% from 400 mV to 900 mV", text)
        self.assertIn("a step of it      of 30 mV", text)
        self.assertNotIn("with the ticks", text)
        self.assertIn("not run", pred.summary(dict(rec, measured=None), d))


@unittest.skipUnless(HAVE_PDK and ngspice.available(), "needs PDK_ROOT, ngspice and openvaf-r")
class TestPredOnNgspice(unittest.TestCase):
    """The twin of a 200 Mb/s link's generators, run at the three corners: half a minute."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-pred-")
        cls.d = link()
        write_all(cls.d, cls.tmp)
        cls.log = []
        cls.rec = twin.build(cls.tmp, "pred", log=cls.log.append)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, True)

    def test_its_outputs_are_the_block_s_at_three_corners(self):
        m = self.rec["measured"]
        self.assertTrue(m["ok"], self.log)
        for r in [m["at_rate"]] + list(m["corners"].values()):
            self.assertTrue(r["ok"])
            # (this link's levels go to 50 steps and change in three of a generator's phases: at the
            # slow corner the generator of a rising edge is 2.1% off)
            for o in r["outputs"].values():
                self.assertLess(max(abs(o["high"]), abs(o["low"])), pred.OFF)
            self.assertAlmostEqual(r["scale"], 1.0, delta=0.015)
            self.assertAlmostEqual(r["dither"], 0.04, delta=pred.DITHER * 0.04)
            self.assertLess(r["power"], 200e-6)

    def test_the_buffer(self):
        m = self.rec["measured"]
        a = m["at_rate"]
        self.assertAlmostEqual(a["top"], a["vgn"], delta=0.003)
        lo, hi = m["follows"]
        self.assertLess(lo, 0.45)
        self.assertGreater(hi, 0.85)
        low, high, end = m["step"]["top_after"]
        self.assertAlmostEqual(end, a["top"] + 0.03, delta=0.002)
        self.assertLess(high, end + 0.003)                 # it does not ring
        self.assertLess(m["step"]["settled"], 40e-9)

    def test_what_is_written(self):
        with open(os.path.join(self.tmp, "twins", "tk_pred_sg13g2.sp")) as f:
            text = f.read()
        self.assertIn(".subckt tk_pred_sg13g2 ", text)
        self.assertIn("* For 'tk': 4 generators", text)
        with open(os.path.join(self.tmp, "twins", "tk_pred_sg13g2.json")) as f:
            rec = json.load(f)
        self.assertEqual((rec["block"], rec["process"], rec["layout"]), ("pred", "sg13g2", None))
        self.assertIn("as the block", pred.summary(rec, self.d))


@unittest.skipUnless(HAVE_PDK and ngspice.available() and check_mod.find_vamos(), "needs PDK_ROOT, ngspice, openvaf-r and vamos")
class TestPredInTheLink(unittest.TestCase):
    """The link with the twin in its generators' place, on vamos: some minutes a run."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-pred-")
        cls.ip = os.path.join(cls.tmp, "tk")
        cls.d = link(length=2e-3, word=8)
        write_all(cls.d, cls.ip)
        twin.build(cls.ip, "pred", log=lambda *a: None)
        cls.twins = {"tk_pred": twin.twin_paths(cls.ip, "tk", "pred", "sg13g2")}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, True)

    def run_check(self, **kw):
        res = check_mod.check(self.ip, **kw)
        self.addCleanup(shutil.rmtree, res["dir"], True)
        return res

    def timing(self, res):
        """How far the timing loop rests from where the design has it, as a part of the symbol."""
        return (res["vph"] - res["vph_expected"]) * self.d.blocks["vcdl"]["k_d"] / self.d.ui

    def test_the_link_passes_with_it(self):
        res = self.run_check(twins=self.twins)
        self.assertTrue(res["ok"], check_mod.format_result(res))
        self.assertEqual((res["errors"], res["dubious"]), (0, 0))
        self.assertLess(abs(self.timing(res)), 0.03)
        # what its levels are low by, all together, the amplitude loop takes up
        self.assertAlmostEqual(res["vgn"] / res["vgn_expected"], 1.0, delta=0.03)

    def test_phases_that_overlap_leave_it_between_two_levels(self):
        # The timing generator's twin has a phase that ends on the line's last taps most of a tick
        # after the next one has begun on the next pulse's first.  The blocks give two levels at
        # once there; the twin's switches leave the output between the two.
        late = {}
        for n, a, b in tgen.windows(self.d.spec):
            y = (a + 12) % 16 + (b - a) % 16
            late[n] = (0.0, 0.9 if y >= 16 else 0.0)
        got = self.run_check(twins=self.twins, ticks=late)
        self.assertTrue(got["ok"], check_mod.format_result(got))
        self.assertEqual((got["errors"], got["dubious"]), (0, 0))
        self.assertLess(abs(self.timing(got)), 0.03)
        summed = self.run_check(ticks=late)
        self.assertGreater(abs(self.timing(summed)), 2.0 * abs(self.timing(got)))


if __name__ == "__main__":
    unittest.main()
