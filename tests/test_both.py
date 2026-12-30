# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Both ends sending: the model in which the receiver's own end drives the
line too, the expected waveforms with their levels for that end's driver low
and for it high, the check's options for it, and the generators' twin with
its own end's data."""

import contextlib
import io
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

from peregrine import channel, engine
from peregrine import check as check_mod
from peregrine import twin
from peregrine.cli import main
from peregrine.emit import write_all
from peregrine.emit.vams import matcher_names
from peregrine.pdk import sg13g2
from peregrine.spec import LinkSpec
from peregrine.twin import ngspice, pred_sg13g2 as pred, rows

D2B = dict(name="d2b", rate=200e6, length=2e-3, process="sg13g2", word=8, ser="tree", des="tree", bidir=True,
           t_edge=50e-12)
HAVE_PDK = bool(os.environ.get("PDK_ROOT")) and os.path.isdir(
    os.path.join(os.environ.get("PDK_ROOT", ""), sg13g2.PDK, "libs.tech"))


def link(**kw):
    return engine.design_link(LinkSpec(**{**D2B, "both": True, **kw}))


class TestTheLevels(unittest.TestCase):
    def test_it_is_for_a_line_that_carries_both_directions(self):
        with self.assertRaisesRegex(ValueError, "is for a line that carries both directions"):
            engine.design_link(LinkSpec(**{**D2B, "bidir": False, "both": True}))

    def test_the_own_drive_is_what_the_line_and_the_other_driver_divide_it_to(self):
        s = LinkSpec(**D2B).resolved()
        r_line = s.r_per_m * s.length
        self.assertAlmostEqual(channel.own_level(s), 0.5 * s.swing * (r_line + s.r_tx) / (2 * s.r_tx + r_line))
        # with the other end's symbol, half the swing either way: the two drivers divide all of it
        self.assertAlmostEqual(channel.own_level(s) + (s.swing / 2.0) * channel.dc_gain(s), s.swing / 2.0)
        # and it is what the engine's response to a symbol of the own driver comes to
        d = link()
        self.assertAlmostEqual(float(np.abs(d.echo["own"]).max()), channel.own_level(s), delta=0.01 * s.swing)

    def test_each_expected_waveform_has_its_levels_twice(self):
        d = link()
        s = d.spec
        lsb = engine.full_scale(s) / (2 ** s.template_bits - 1)
        v_own = channel.own_level(s)
        self.assertEqual(sorted(d.levels_own), sorted(d.levels))
        for key, (low, high) in d.levels_own.items():
            # each set is in whole steps, and half a step at the most from the level at rest less or plus the own drive
            for lv in (low, high):
                np.testing.assert_allclose(lv / lsb, np.round(lv / lsb), atol=1e-9)
            np.testing.assert_allclose(low, d.levels[key] - v_own, atol=1.01 * lsb)
            np.testing.assert_allclose(high, d.levels[key] + v_own, atol=1.01 * lsb)
            self.assertTrue((low >= 0).all() and (high <= s.swing + lsb).all())
        steps = np.concatenate([h - l for l, h in d.levels_own.values()])
        self.assertAlmostEqual(float(steps.mean()), 2 * v_own, delta=0.5 * lsb)
        self.assertEqual(d.blocks["pred"]["own"], dict(v=v_own, tau=s.t_edge))

    def test_a_model_of_one_end_has_one_set(self):
        d = engine.design_link(LinkSpec(**D2B))
        self.assertEqual(d.levels_own, {})
        self.assertNotIn("own", d.blocks["pred"])
        # the design itself is the same: the levels at rest, the margin, where the loops rest
        b = link()
        for key in d.levels:
            np.testing.assert_allclose(b.levels[key], d.levels[key])
        self.assertAlmostEqual(b.report["q_min"], d.report["q_min"], places=9)
        self.assertEqual(b.blocks["sync"], d.blocks["sync"])


class TestGenerated(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin_both_")
        cls.ip = os.path.join(cls.tmp, "d2b")
        with contextlib.redirect_stdout(io.StringIO()):
            assert main(["gen", "--name", "d2b", "--process", "sg13g2", "--rate", "200M", "--length", "2m",
                         "--word", "8", "--ser", "tree", "--des", "tree", "--bidir", "--both", "--t-edge", "50p",
                         "--output", cls.ip]) == 0

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def read(self, *path):
        with open(os.path.join(self.ip, *path)) as f:
            return f.read()

    def test_a_generator_takes_its_own_end_s_data(self):
        d = link()
        for ctx, sym, sfx in matcher_names(d):
            text = self.read("vams", "d2b_pred%s.vams" % sfx)
            par = {k: float(v) for k, v in re.findall(r"parameter real (\w+)\s*=\s*([-+0-9.eE]+)", text)}
            low, high = d.levels_own[(ctx, sym)]
            np.testing.assert_allclose([par["l%d" % i] for i in range(len(low))], low, rtol=1e-8)
            np.testing.assert_allclose([par["h%d" % i] for i in range(len(high))], high, rtol=1e-8)
            self.assertEqual(par["tau"], d.spec.t_edge)
            self.assertEqual(par["gown"], 1.0)
            self.assertRegex(text, r"module d2b_pred%s \(ph0, .*, own, gd, vgn, out\);" % sfx)
            # its drive, shaped as the driver shapes it, takes each level from the one set to the other
            self.assertIn("I(x) <+ ddt(1.0e-3 * tau * V(x)) + 1.0e-3 * (V(x) - `PGRIN_S(own));", text)
            self.assertIn("(l0 + (h0 - l0) * (0.5 + gown * (V(x) - 0.5))) * `PGRIN_S(ph0)", text)

    def test_the_receiver_gives_it_to_every_generator(self):
        rx = self.read("vams", "d2b_rx.vams")
        self.assertIn("module d2b_rx (pad, clk, init, sync_en, coarse, own, bitv,", rx)
        self.assertIn("input clk, init, sync_en, own;", rx)
        self.assertEqual(rx.count(".own(own), .gd(gd)"), 4)

    def test_the_line_ends_in_the_driver_the_testbench_puts_there(self):
        chan = self.read("vams", "d2b_chan.vams")
        self.assertNotIn("/ rterm", chan)
        self.assertIn("the driver there, which is not in this block", chan)
        tb = self.read("vams", "d2b_tb.vams")
        self.assertIn("d2b_ser  u_sero (.clk(clk_own), .tdata(odata), .tnext(onext), .tclk(oclk), .d(d_own));", tb)
        self.assertIn("d2b_drv  u_drvo (.d(d_drv), .pad(pad_rx));", tb)
        self.assertIn(".coarse(coarse), .own(d_rep),", tb)
        # the driver and the receiver have the data after the same delay, unless the run says otherwise
        self.assertIn("always @(d_own) d_drv <= #(1250000) d_own;", tb)
        self.assertIn("always @(d_own) d_rep <= #(1250000 + `PGRIN_OWN_LATE_FS) d_own;", tb)
        self.assertIn("`define PGRIN_OWN_FS 1250000", tb)
        self.assertIn("`define PGRIN_OWN_LATE_FS 0", tb)
        # a stream of its own, which nothing checks
        self.assertIn("odata[i] = olfsr[8] ^ olfsr[4];", tb)

    def test_the_record_has_both_sets_and_reads_back(self):
        rec = json.loads(self.read("d2b.json"))
        self.assertTrue(rec["spec"]["both"])
        name, _, design = check_mod.load(self.ip)
        for (ctx, sym), (low, high) in design.levels_own.items():
            np.testing.assert_allclose(rec["templates_own"]["%d%d" % (ctx, sym)], [low, high])

    def test_without_it_the_model_is_of_one_end(self):
        ip = os.path.join(self.tmp, "one")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["gen", "--name", "one", "--process", "sg13g2", "--rate", "200M", "--length", "2m",
                                   "--word", "8", "--ser", "tree", "--des", "tree", "--bidir", "--output", ip]), 0)
        with open(os.path.join(ip, "vams", "one_pred01.vams")) as f:
            self.assertNotIn("own", f.read())
        with open(os.path.join(ip, "vams", "one_tb.vams")) as f:
            self.assertNotIn("u_drvo", f.read())
        with open(os.path.join(ip, "one.json")) as f:
            self.assertNotIn("templates_own", json.load(f))
        for kw, what in ((dict(own_at=0.3), "own_at"), (dict(own_late=1e-10), "own_late"), (dict(own_size=1.02), "own_size")):
            with self.assertRaisesRegex(ValueError, "one end sending: generate it with --bidir --both", msg=what):
                check_mod.check(ip, **kw)

    def test_what_the_check_takes_for_the_own_end(self):
        with self.assertRaisesRegex(ValueError, "own_at is a fraction of a symbol"):
            check_mod.check(self.ip, own_at=1.0)
        with self.assertRaisesRegex(ValueError, "own_late is under a quarter of a symbol"):
            check_mod.check(self.ip, own_late=1.3e-9)
        with self.assertRaisesRegex(ValueError, "own_size is a multiple, 0 or more"):
            check_mod.check(self.ip, own_size=-0.1)
        with self.assertRaisesRegex(ValueError, "own_size is for the generators' blocks: their twin is in their place"):
            check_mod.check(self.ip, own_size=1.02, twins={"d2b_pred": ("no.sp", "x")})

    def test_the_mean_of_levels_takes_the_block(self):
        text = check_mod.mean_levels(self.read("vams", "d2b_pred01.vams"))
        self.assertIn("* `PGRIN_S(ph7))\n              / max(0.5, `PGRIN_S(ph0) + ", text)


class TestTheTwin(unittest.TestCase):
    def test_the_levels_of_both_sets_are_taps(self):
        d = link()
        p = pred.plan(d)
        lsb = p["lsb"]
        for (ctx, sym, sfx), (_, _, codes) in zip(matcher_names(d), p["matchers"]):
            low, high = d.levels_own[(ctx, sym)]
            np.testing.assert_allclose(np.array(codes) * lsb, low, atol=1e-9)
            np.testing.assert_allclose(np.array(p["high"][sfx]) * lsb, high, atol=1e-9)
        self.assertEqual(p["used"], sorted({c for m in p["matchers"] for c in m[2]}
                                           | {c for h in p["high"].values() for c in h}))
        self.assertLess(p["used"][-1], p["up"])
        # twice the lines: the strings' units are twice as wide
        self.assertEqual(p["res_w"], pred.RES_W_BOTH)
        self.assertAlmostEqual(p["unit"], rows.rppd_value(pred.RES_W_BOTH, pred.RES_L))
        self.assertLess(p["unit"], 0.6 * pred.UNIT)

    def test_a_link_of_one_end_has_the_twin_it_had(self):
        d = engine.design_link(LinkSpec(**D2B))
        p = pred.plan(d)
        self.assertEqual(p["high"], {})
        self.assertEqual((p["res_w"], p["unit"]), (pred.RES_W, pred.UNIT))
        self.assertNotIn("own", pred.ports(p))
        names = [t[0] for t in pred.transistors(p, 0.6)]
        self.assertFalse([n for n in names if n[0] in "hok"])

    def test_a_generator_has_its_switches_twice_and_two_for_its_own_end(self):
        d = link()
        p = pred.plan(d)
        ports = pred.ports(p)
        self.assertEqual(ports[ports.index("own") + 1:ports.index("own") + 3], ["gd", "vgn"])
        t = {x[0]: x for x in pred.transistors(p, d.blocks["pred"]["vgn_unit"])}
        for sfx, _, codes in p["matchers"]:
            for k, (c, h) in enumerate(zip(codes, p["high"][sfx])):
                low, top = t["g%s_%d" % (sfx, k)], t["h%s_%d" % (sfx, k)]
                # the same phase on both, from each set's line to that set's node
                self.assertEqual((low[2], low[3], low[4]), ("a" + sfx, "p%s_%d" % (sfx, k), "l%d" % c if c else "vss"))
                self.assertEqual((top[2], top[3], top[4]), ("b" + sfx, "p%s_%d" % (sfx, k), "l%d" % h))
            # the data puts the output on the high set's node, its inverse on the low set's
            self.assertEqual(t["oa" + sfx][2:6], ("e" + sfx, "ownb", "a" + sfx, pred.OWN_W))
            self.assertEqual(t["ob" + sfx][2:6], ("e" + sfx, "own", "b" + sfx, pred.OWN_W))
        self.assertEqual((t["op"][2], t["op"][3], t["kp"][2], t["kp"][3]), ("ownb", "own", "ownk", "ownb"))

    def test_a_capacitor_carries_each_output_from_one_set_to_the_other(self):
        d = link()
        p = pred.plan(d)
        vgn = d.blocks["pred"]["vgn_unit"]
        ck = pred.kick(p, vgn)
        steps = [h - c for sfx, _, codes in p["matchers"] for c, h in zip(codes, p["high"][sfx])]
        dv = float(np.mean(steps)) * p["lsb"]
        # with what is on the output it divides the supply to the step between the sets
        self.assertAlmostEqual(sg13g2.VDD * ck / (ck + pred.C_NODE), dv, delta=1e-6)
        self.assertAlmostEqual(dv, 2 * channel.own_level(d.spec), delta=p["lsb"])
        text = pred.netlist("x", d, dialect="ngspice")
        for sfx, _, _ in p["matchers"]:
            self.assertRegex(text, r"(?m)^ck%s ownk e%s %s$" % (sfx, sfx, re.escape("%.6g" % ck)))
        # a part of its own where the parts' errors are drawn
        drawn = pred.netlist("x", d, dialect="ngspice", seed=1003)
        got = [float(x) for x in re.findall(r"(?m)^ck\d+ ownk e\d+ (\S+)$", drawn)]
        self.assertEqual(len(set(got)), 4)
        self.assertTrue(all(abs(x / ck - 1.0) < 0.05 and x != ck for x in got))

    @unittest.skipUnless(HAVE_PDK, "PDK_ROOT does not point at the IHP SG13G2 PDK")
    def test_the_file_has_the_twin_with_what_a_link_s_outputs_lack(self):
        d = link()
        p = pred.plan(d)
        text = pred.netlist("x", d)
        ports = " ".join(pred.ports(p))
        self.assertEqual((pred.wired("x", True), pred.wired("x", False)), ("x_wired", "x_loaded"))
        for sub, c in (("x_wired", pred.LOAD - pred.DINT_IN), ("x_loaded", pred.LOAD)):
            body = re.search(r"(?ms)^\.subckt %s %s\n(.*?)^\.ends" % (sub, re.escape(ports)), text).group(1)
            self.assertIn("x1 %s x\n" % ports, body)
            for sfx, _, _ in p["matchers"]:
                self.assertIn("cw%s e%s 0 %.6g\n" % (sfx, sfx, c), body)
        # what the capacitors were sized for: an integrator's input, the wire to it and the switches' own
        self.assertGreater(pred.C_NODE, pred.LOAD)
        self.assertLess(pred.DINT_IN, pred.LOAD)
        # a link with one end sending has the twin alone
        one = pred.netlist("x", engine.design_link(LinkSpec(**D2B)))
        self.assertEqual(re.findall(r"(?m)^\.subckt (\S+)", one), ["x"])

    def test_the_own_drive_as_the_block_has_it(self):
        t = np.linspace(0.0, 4e-9, 4001)
        ramp, tau = 156.25e-12, 50e-12
        x = pred.own_drive(t, [1e-9, 3e-9], ramp, tau)
        self.assertEqual(float(x[t < 1e-9 - ramp / 2].max()), 0.0)
        self.assertAlmostEqual(float(np.interp(2.5e-9, t, x)), 1.0, places=6)
        self.assertAlmostEqual(float(x[-1]), 0.0, delta=1e-6)
        # a first-order edge behind a ramp: its area is short of a step's by the time constant
        up = t <= 2.5e-9
        self.assertAlmostEqual(float(np.trapezoid(1.0 - x[up], t[up])) - 1e-9, tau, delta=2e-12)
        # and it is the block's own equation: tau dx/dt = (the ramp) - x
        dx = np.gradient(x, t)
        r = np.clip((t - (1e-9 - ramp / 2)) / ramp, 0, 1) - np.clip((t - (3e-9 - ramp / 2)) / ramp, 0, 1)
        np.testing.assert_allclose(tau * dx + x, r, atol=0.02)

    def test_in_the_link_the_one_block_has_the_data(self):
        tmp = tempfile.mkdtemp(prefix="pgrin_both_")
        self.addCleanup(shutil.rmtree, tmp, True)
        d = link()
        write_all(d, tmp)
        with open(os.path.join(tmp, "vams", "d2b_rx.vams")) as f:
            text, shell = pred.in_the_link(f.read(), "d2b", d)
        self.assertEqual(text.count("u_pred"), 1)
        self.assertIn(".own(own)", text)
        self.assertIn("  input own;\n", shell)

    def test_what_a_record_says(self):
        d = link()
        p = pred.plan(d)
        run = dict(corner="typical", vdd=1.2, temp=27.0, vgn=0.596, top=0.595, supply=2.1e-4, power=2.5e-4,
                   outputs={m[0]: dict(high=-0.01, low=0.003, worst=0.02, own=0.001) for m in p["matchers"]},
                   scale=0.994, dither=0.035, short=0.01, ok=True,
                   own_data=dict(lag=15e-12, least=-6e-12, most=41e-12, worst=0.14))
        rec = dict(block="pred", process="sg13g2", subckt="d2b_pred_sg13g2", file="x.sp", layout=None,
                   size=dict(matchers=[list(m) for m in p["matchers"]], used=p["used"], up=p["up"], down=p["down"],
                             unit=p["unit"], res_w=p["res_w"], transistors=101, resistors=p["up"] + p["down"],
                             c_loop=pred.C_LOOP, c_top=pred.C_TOP, output_device=[8e-6, 0.5e-6, 8],
                             high=p["high"], kick=pred.kick(p, 0.6)),
                   measured=dict(at_rate=run, corners={}, follows=None, step=None, with_ticks={}, rate=200e6,
                                 ticks_from=None, drawn={}, ok=True))
        text = pred.summary(rec, d)
        self.assertIn("each a switch a phase, twice over: for its own end's driver low and for it high: 64 switches", text)
        self.assertIn("(a piece of polysilicon 4 um wide and 1 um long)", text)
        self.assertIn("its own end       that end's data puts each output on the one set of levels or the other, "
                      "two switches 2 um wide, and carries it there through 5.825 fF from a gate's output", text)
        self.assertIn("as its end sends  the outputs are behind the block's in going from one set to the other by "
                      "15 ps (-6 ps to 41 ps) at the typical corner", text)
        self.assertIn("; 15 ps behind it as its own end's data changes; 250 uW", text)


@unittest.skipUnless(check_mod.find_vamos(), "needs vamos")
class TestBothOnVamos(unittest.TestCase):
    """The link of blocks with both ends sending, on vamos: ten seconds a run."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-both-")
        cls.ip = os.path.join(cls.tmp, "d2b")
        cls.d = link()
        write_all(cls.d, cls.ip)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, True)

    def run_check(self, **kw):
        res = check_mod.check(self.ip, **kw)
        self.addCleanup(shutil.rmtree, res["dir"], True)
        return res

    def test_every_bit_is_right_with_the_own_end_sending(self):
        res = self.run_check()
        self.assertTrue(res["ok"], check_mod.format_result(res))
        self.assertEqual((res["bits"], res["errors"], res["dubious"]), (450, 0, 0))
        # the line is the engine's: the other end's symbols and this end's own drive, which is the larger
        self.assertLess(res["line_rms"], 0.005 * self.d.spec.swing)
        self.assertAlmostEqual(res["own_rms"], channel.own_level(self.d.spec), delta=0.003)
        self.assertGreater(res["own_rms"], float(np.abs(self.d.pulse).max()))
        self.assertIn("this end's own drive in it is 116.8 mV rms", check_mod.format_result(res))

    def test_wherever_in_the_symbol_its_edges_fall(self):
        for at in (0.0, 0.25, 0.75):
            res = self.run_check(own_at=at)
            self.assertTrue(res["ok"], "own_at %g\n%s" % (at, check_mod.format_result(res)))
            self.assertEqual(res["errors"], 0)

    def test_generators_that_take_no_notice_of_it_get_the_bits_wrong(self):
        res = self.run_check(own_size=0.0)
        self.assertFalse(res["ok"])
        self.assertGreater(res["errors"], 50)

    def test_a_copy_a_little_off_is_still_right_and_one_far_off_is_not(self):
        res = self.run_check(own_size=1.05, own_late=250e-12)
        self.assertEqual(res["errors"], 0, check_mod.format_result(res))
        res = self.run_check(own_late=-600e-12)
        self.assertGreater(res["errors"], 0)


@unittest.skipUnless(HAVE_PDK and ngspice.available(), "needs PDK_ROOT, ngspice and openvaf-r")
class TestTheTwinOnNgspice(unittest.TestCase):
    """The twin of the both-ends link's generators at the three corners: a minute."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-both-")
        cls.d = link()
        write_all(cls.d, cls.tmp)
        cls.log = []
        with mock.patch.object(pred, "DRAWS", 4):
            cls.rec = twin.build(cls.tmp, "pred", log=cls.log.append)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, True)

    def test_it_is_as_the_block_at_the_three_corners(self):
        m = self.rec["measured"]
        self.assertTrue(m["ok"], "\n".join(self.log))
        for r in [m["at_rate"]] + list(m["corners"].values()):
            self.assertTrue(r["ok"])
            # in the windows in which its own end's data does not change
            self.assertLess(max(max(abs(o["high"]), abs(o["low"])) for o in r["outputs"].values()), pred.OFF)

    def test_the_capacitors_carry_the_outputs_between_the_sets(self):
        m = self.rec["measured"]
        # a line alone would take a third of a nanosecond
        self.assertLess(abs(m["at_rate"]["own_data"]["lag"]), 60e-12)
        for r in m["corners"].values():
            self.assertLess(abs(r["own_data"]["lag"]), 120e-12)
        self.assertIn("as its end sends  the outputs are behind the block's", pred.summary(self.rec, self.d))

    def test_with_parts_that_are_not_alike(self):
        for d in self.rec["measured"]["drawn"].values():
            self.assertEqual(d["lost"], 0)
            self.assertLess(d["lag"][1], 30e-12)


@unittest.skipUnless(HAVE_PDK and ngspice.available() and check_mod.find_vamos(), "needs PDK_ROOT, ngspice, openvaf-r and vamos")
class TestTheTwinInTheLink(unittest.TestCase):
    """The both-ends link with the twin in its generators' place, on vamos: some minutes."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-both-")
        cls.ip = os.path.join(cls.tmp, "d2b")
        cls.d = link()
        write_all(cls.d, cls.ip)
        with mock.patch.object(pred, "DRAWS", 0):
            twin.build(cls.ip, "pred", log=lambda *a: None)
        cls.twins = {"d2b_pred": twin.twin_paths(cls.ip, "d2b", "pred", "sg13g2")}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, True)

    def test_the_link_passes_with_it(self):
        res = check_mod.check(self.ip, twins=self.twins, nodes="read", keep=True)
        self.addCleanup(shutil.rmtree, res["dir"], True)
        self.assertTrue(res["ok"], check_mod.format_result(res))
        self.assertEqual((res["errors"], res["dubious"]), (0, 0))
        # beside the integrators' blocks, which take nothing: the twin with their inputs and the wire on its outputs
        with open(os.path.join(res["dir"], "vamos", "vcsAD.init")) as f:
            self.assertIn("use_spice -cell d2b_pred:d2b_pred_sg13g2_loaded;", f.read())
        # the loops rest near where the link of blocks has them
        k_d = self.d.blocks["vcdl"]["k_d"]
        self.assertLess(abs((res["vph"] - res["vph_expected"]) * k_d / self.d.ui), 0.03)
        self.assertAlmostEqual(res["vgn"] / res["vgn_expected"], 1.0, delta=0.04)


if __name__ == "__main__":
    unittest.main()
