# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Transistor twins: the PDK reader, the twin's netlist, and the twin in the link.

The PDK tests need $PDK_ROOT (the directory that holds ihp-sg13g2); the
simulations also need vamos.  Sizing and characterizing a twin takes about
half a minute, the link with four twins about two.
"""

import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from peregrine import engine
from peregrine.check import check, find_vamos, format_result
from peregrine.emit import write_all
from peregrine.emit.vams import emit_blocks
from peregrine.pdk import sg13g2
from peregrine.spec import LinkSpec
from peregrine import twin
from peregrine import pattern
from peregrine.twin import (bench, dint_sg13g2, dtree_sg13g2, ngspice, pat_sg13g2, stdcell_sg13g2, tree_layout,
                            tree_sg13g2)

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
        net = dint_sg13g2.netlist("tk_dint_sg13g2", dict(units=1, c_int=10e-15, w_rst=6e-6), dialect="ngspice")
        self.assertEqual(re.search(r"^\.subckt (\S+) (.*)$", net, re.M).groups(),
                         ("tk_dint_sg13g2", " ".join(ports)))

    def test_with_the_pdk_library_as_shipped(self):
        # the PDK's wrappers, and the lines that load its model source and
        # library: no card of pgrin's own
        size = dict(units=1, c_int=10e-15, w_rst=6e-6)
        root = tempfile.mkdtemp(prefix="pgrin-pdk-")
        self.addCleanup(shutil.rmtree, root, True)
        tech = os.path.join(root, "ihp-sg13g2", "libs.tech")
        os.makedirs(tech)
        net = dint_sg13g2.netlist("x", size, dialect="pdk", pdk_root=root)
        self.assertIn('.hdl "%s/verilog-a/psp103/psp103.va"' % tech, net)
        self.assertIn('.hdl "%s/verilog-a/psp103/psp103_nqs.va"' % tech, net)
        self.assertIn('.lib "%s/ngspice/models/cornerMOSlv.lib" mos_tt' % tech, net)
        self.assertNotIn(".model", net)
        # the same devices as the form for ngspice
        body = lambda t: [l for l in t.splitlines() if l.startswith("x")]
        self.assertEqual(body(net), body(dint_sg13g2.netlist("x", size, dialect="ngspice")))
        self.assertTrue(net.index(".lib ") < net.index(".subckt x "))

    def test_license_tags(self):
        size = dict(units=1, c_int=10e-15, w_rst=6e-6)
        own = dint_sg13g2.netlist("x", size, dialect="ngspice")
        self.assertIn("\n* SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0\n", own)
        self.assertNotIn("Apache", own)
        # the first line stays the SPICE title
        self.assertTrue(own.startswith("* x -- transistor twin"))

    def test_what_the_common_level_rejection_rests_on(self):
        net = dint_sg13g2.netlist("x", dict(units=1, c_int=10e-15, w_rst=6e-6), dialect="ngspice")
        # the large devices are eight copies of the small ones, wells on the supply
        for big, small in (("xa1 b inp ta", "xa2 s tpl ta"), ("xb1 b tpl tb", "xb2 s inp tb")):
            self.assertIn(big + " vdd sg13_lv_pmos w=1e-06 l=1.3e-07 ng=1 m=8", net)
            self.assertIn(small + " vdd sg13_lv_pmos w=1e-06 l=1.3e-07 ng=1 m=1", net)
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
@unittest.skipUnless(HAVE_PDK and shutil.which("klayout"), "PDK_ROOT is not set or klayout is not on PATH")
class TestWhatTheDevicesCover(unittest.TestCase):
    """The twin's devices drawn one by one by the PDK's cell generators."""

    SIZE = dict(units=1, c_int=15e-15, w_rst=6e-6)

    def test_the_devices_are_the_netlist_s(self):
        devs = dint_sg13g2.devices("x_dint_sg13g2", self.SIZE)
        text = dint_sg13g2.netlist("x_dint_sg13g2", self.SIZE, dialect="ngspice")
        mos = [d for d in devs if d["kind"] == "transistors"]
        self.assertEqual(len(mos), len(re.findall(r"^x\w+ .* sg13_lv_[np]mos ", text, re.M)))
        # The squarer: each pair one device and eight copies of it.
        self.assertEqual(sorted(d["count"] for d in mos if d["name"] in ("a1", "a2", "b1", "b2")), [1, 1, 8, 8])
        # Nine unit resistors: one, and eight side by side for an eighth of it.
        self.assertEqual(sum(d["count"] for d in devs if d["kind"] == "resistors"), 1 + dint_sg13g2.RATIO)
        caps = {d["name"]: d["params"]["C"] for d in devs if d["kind"] == "capacitors"}
        self.assertEqual(caps, {"cb": "40f", "cint": "15f"})

    def test_what_they_cover(self):
        c = dint_sg13g2.cover("x_dint_sg13g2", self.SIZE)
        # About 200 square micrometres, most of it transistors.
        self.assertGreater(c["total"], 150e-12)
        self.assertLess(c["total"], 300e-12)
        self.assertAlmostEqual(sum(c["kinds"].values()), c["total"])
        self.assertGreater(c["kinds"]["transistors"], c["kinds"]["capacitors"])
        self.assertGreater(c["kinds"]["capacitors"], c["kinds"]["resistors"])
        # A capacitor is drawn for its value: 40 fF at 1.5 fF a square micrometre, and its plate's edge.
        cb = next(x for x in c["cells"] if x["name"] == "cb")
        self.assertAlmostEqual(cb["width"] * cb["height"], 40.0, delta=3.0)
        # A larger capacitor covers more.
        more = dint_sg13g2.cover("x_dint_sg13g2", dict(self.SIZE, c_int=60e-15))
        self.assertGreater(more["total"], c["total"] + 20e-12)

    def test_the_summary_says_it_is_no_layout(self):
        c = dint_sg13g2.cover("x_dint_sg13g2", self.SIZE)
        d = engine.design_link(LinkSpec(name="x", rate=4e9, process="sg13g2"))
        rec = dict(subckt="x_dint_sg13g2", size=self.SIZE, measured=dict(
            gain_small=1.0, gain_full=1.0, gain_vs_cm={"0.2": 1.0}, baseline=0.0, out_min=0.0, out_max=0.0,
            level_spread=0.0, level_settling=0.0, edge_asymmetry=0.0, sign_asymmetry=0.0, reset_residue=0.0,
            hold_droop=0.0, rms_difference=0.0, max_difference=0.0, cover=c))
        text = dint_sg13g2.summary(rec, d)
        self.assertIn("devices cover     %.0f um^2" % (1e12 * c["total"]), text)
        self.assertIn("no layout, which will be larger", text)
        rec["measured"]["cover"] = None
        self.assertIn("devices cover     not drawn", dint_sg13g2.summary(rec, d))


class TestPdk(unittest.TestCase):
    def test_cards_carry_the_corner(self):
        cards = sg13g2.Cards()
        n = cards.params("sg13_lv_nmos", 2e-6, 0.13e-6)
        p = cards.params("sg13_lv_pmos", 2e-6, 0.13e-6)
        self.assertEqual((n["type"], p["type"]), (1.0, -1.0))
        # the typical corner scales these in the PDK's files (130 ohm x 0.72 ...)
        self.assertAlmostEqual(n["rsw1"], 130.0 * 0.72, places=6)
        self.assertAlmostEqual(n["ctl"], 0.015058 * 1.208, places=9)
        self.assertGreater(len(n), 300)
        # quasi-static cards: the plain PSP module has neither of these
        for card in (n, p):
            self.assertNotIn("swnqs", card)
            self.assertNotIn("munqso", card)
            self.assertNotIn("level", card)
        with self.assertRaises(ValueError):
            sg13g2.Cards(corner="mos_xx")
        with self.assertRaises(ValueError):
            cards.params("sg13_hv_nmos", 2e-6, 0.45e-6)

    def test_a_card_belongs_to_one_geometry(self):
        # The PDK's wrapper divides the fringe capacitance by the fingers and
        # works a gate-current term out from w and l.  One card per device
        # type gave every multi-finger switch too much capacitance.
        cards = sg13g2.Cards()
        one = cards.params("sg13_lv_nmos", 6e-6, 0.13e-6, 1)
        three = cards.params("sg13_lv_nmos", 6e-6, 0.13e-6, 3)
        self.assertAlmostEqual(one["cfrw"], 2e-16)
        self.assertAlmostEqual(three["cfrw"], 2e-16 / 3)
        self.assertNotEqual(cards.params("sg13_lv_nmos", 1e-6, 0.13e-6)["iginvlw"], one["iginvlw"])
        differ = {k for k in one if one[k] != three[k]}
        self.assertEqual(differ, {"cfrw"})
        # two instances of one geometry share a card; another geometry gets its own
        a = cards.mos("a", "d", "g", "s", "b", "sg13_lv_nmos", 6e-6, 0.13e-6, 3)
        b = cards.mos("b", "d", "g", "s", "b", "sg13_lv_nmos", 6e-6, 0.13e-6, 3)
        c = cards.mos("c", "d", "g", "s", "b", "sg13_lv_nmos", 6e-6, 0.13e-6, 1)
        self.assertEqual(a.split()[5], b.split()[5])
        self.assertNotEqual(a.split()[5], c.split()[5])
        self.assertEqual(cards.text().count(".model "), 2)

    def test_junctions_are_the_wrapper_s(self):
        # one finger: both ends z1 long; three fingers share two diffusions
        for got, want in zip(sg13g2.junctions(1e-6, 1), (0.34e-12, 0.34e-12, 2.68e-6, 2.68e-6)):
            self.assertAlmostEqual(got / want, 1.0, places=9)
        a_s, a_d, p_s, p_d = sg13g2.junctions(6e-6, 3)
        self.assertAlmostEqual(a_s, 2e-6 * 0.72e-6)
        self.assertAlmostEqual(a_d, a_s)
        a_s, a_d, _, _ = sg13g2.junctions(4e-6, 2)
        self.assertAlmostEqual(a_s, 2e-6 * 0.68e-6)
        self.assertAlmostEqual(a_d, 2e-6 * 0.38e-6)

    def test_model_source_is_one_file_with_a_lower_case_module(self):
        text = sg13g2.psp_single_file()
        self.assertEqual(len(re.findall(r"^module\s+psp103va\s*\(", text, re.M)), 1)
        left = set(re.findall(r'^\s*`include\s+"([^"]+)"', text, re.M))
        self.assertLessEqual(left, {"discipline.h", "disciplines.vams", "constants.vams", "constants.h"})

    def test_missing_pdk_is_said_plainly(self):
        with self.assertRaisesRegex(ValueError, "no ihp-sg13g2/libs.tech"):
            sg13g2.pdk_root(tempfile.gettempdir())


@unittest.skipUnless(HAVE_PDK and find_vamos() and ngspice.available(), "needs PDK_ROOT, vamos and ngspice")
class TestModelsAgainstNgspice(unittest.TestCase):
    """pgrin's cards on VACASK against the PDK's own library on ngspice."""

    def test_a_switch_leaves_the_same_charge(self):
        # A switch opening onto 26 fF: one finger and several.  With one card
        # per device type the multi-finger ones were 12 to 30 mV off.
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        va = os.path.join(tmp, "psp103_sg13g2.va")
        with open(va, "w") as f:
            f.write(sg13g2.psp_single_file())
        cases = [(2e-6, 1), (4e-6, 2), (6.73e-6, 3), (8e-6, 4)]
        cards = sg13g2.Cards()

        def body(dialect):
            lines = ["vg g0 0 pwl(0 1.2 200p 1.2 203.9p 0)", "rg g0 g 20"]
            for k, (w, ng) in enumerate(cases):
                lines += [cards.mos("s%d" % k, "o%d" % k, "g", "0", "0", "sg13_lv_nmos", w, 0.13e-6, ng, 1, dialect),
                          "c%d o%d 0 26f" % (k, k), "rl%d o%d 0 1e12" % (k, k)]
            return "\n".join(lines)

        ref = [ngspice.run(body("ngspice"), "o%d" % k, 0.2e-12, 400e-12, os.path.join(tmp, "osdi")).at("", 390e-12)
               for k in range(len(cases))]
        vamos_body = body("vamos")
        cells = ("* switch charge\n%s\n.subckt inj en flag\ne1 flag 0 en 0 1\n%s\n.ends\n"
                 ".temp 27\n.tran 0.2p 400p\n.end\n" % (cards.text(va), vamos_body))
        tb = ("`timescale 1fs/1fs\nmodule tb;\n  reg en = 0; wire flag;\n  inj u1 (.en(en), .flag(flag));\n"
              "  initial #395000 $finish;\nendmodule\n")
        waves = bench.run({"cells.sp": cells, "tb.v": tb,
                           "vcsAD.init": "choose xa cells.sp -o blk;\nd2a hiv=1.2 lov=0 node=*;\n"}, "tb", "blk")
        for k, (w, ng) in enumerate(cases):
            got = waves.at(":o%d" % k, 390e-12)
            self.assertLess(ref[k], -0.05, (w, ng))
            self.assertAlmostEqual(got / ref[k], 1.0, delta=0.02, msg="w=%g ng=%d: %g against %g" % (w, ng, got, ref[k]))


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

    @unittest.skipUnless(ngspice.available(), "ngspice not found")
    def test_ngspice_with_the_pdk_library_agrees(self):
        # another simulator and the PDK's own device wrappers
        n = self.record["measured"]["ngspice"]
        self.assertIsNotNone(n, self.said)
        self.assertLess(abs(n["mean"]), 4e-3)
        self.assertLess(n["rms"], 2e-3)

    @unittest.skipUnless(ngspice.available(), "ngspice not found")
    def test_the_twin_s_own_noise_is_about_what_the_design_takes(self):
        # A noise analysis of the twin while it integrates: its bias currents'
        # noise gathered over the window, and kT/C from the reset.
        n = self.record["measured"]["noise"]
        self.assertIsNotNone(n, self.said)
        self.assertTrue(0.7e-3 < n["reading"] < 1.4e-3, n)
        self.assertAlmostEqual(n["reading"], math.hypot(n["bias"], n["reset"]), places=9)
        self.assertAlmostEqual(n["reset"], math.sqrt(1.380649e-23 * 300.15 / n["capacitance"]), places=9)
        self.assertGreater(n["bias"], n["reset"])
        # The engine's figure for this design, from two numbers (the capacitor
        # and rx_gm), is within a quarter of it; rx_gm's default is this twin's.
        self.assertAlmostEqual(n["model"] / n["reading"], 1.0, delta=0.25)
        self.assertAlmostEqual(n["rx_gm"], 20.0, delta=5.0)
        # Flicker is less, and slow: an offset from one symbol to the next.
        self.assertLess(n["slow"], 0.5 * n["reading"])
        text = dint_sg13g2.summary(self.record, self.design)
        self.assertIn("own noise", text)
        self.assertIn("for each ampere of full scale", text)

    @unittest.skipUnless(shutil.which("ngspice"), "ngspice not found")
    def test_the_noise_analysis_gives_amperes_per_root_hertz(self):
        # A resistor's own noise current through a short: sqrt(4kT/R).
        f, dens = ngspice.noise_current("vin a 0 dc 0 ac 1\nr1 a b 1k\nvsense b 0 dc 0", "vsense", "vin",
                                        models=False)
        want = math.sqrt(4.0 * 1.380649e-23 * 300.15 / 1e3)
        self.assertAlmostEqual(dens[len(dens) // 2] / want, 1.0, places=3)
        self.assertGreater(f[-1] / f[0], 1e6)

    @unittest.skipUnless(ngspice.available(), "ngspice not found")
    def test_ngspice_is_given_paths_that_do_not_depend_on_where_it_runs(self):
        # pgrin twin DIR with a relative DIR once left ngspice without its models.
        here = os.getcwd()
        os.chdir(self.tmp)
        try:
            paths = ngspice.compile_models(os.path.join("rel", "osdi"))
        finally:
            os.chdir(here)
        self.assertTrue(all(os.path.isabs(p) and os.path.isfile(p) for p in paths), paths)

    def test_the_pdk_library_as_shipped_gives_the_same(self):
        # The twin carries model cards that pgrin worked out from the PDK's
        # files.  The same circuit with the PDK's own library and device
        # wrappers, on the same simulator, must read the same: what is left
        # against ngspice is then the simulators', not the cards'.
        d = self.design
        sub = self.record["subckt"]
        size = self.record["size"]
        sw = d.spec.swing
        pairs = [(a * sw, b * sw) for a, b in ((0.5, 0.5), (1, 0), (0, 1), (0.75, 0.25), (1, 1), (0, 0), (0.5, 0.5))]
        got = {}
        for dialect, twins in (("vamos", os.path.join(self.ip, "twins")), ("pdk", os.path.join(self.tmp, "pdk"))):
            if dialect == "pdk":
                os.makedirs(twins)
                with open(os.path.join(twins, sub + ".sp"), "w") as f:
                    f.write(dint_sg13g2.netlist(sub, size, dialect="pdk"))
            try:
                waves, starts, tick = dint_sg13g2.simulate(d, twins, sub, pairs)
            except ValueError as e:
                if dialect == "pdk" and ".if is not supported" in str(e):
                    self.skipTest("this vamos does not read the PDK's library (sv2ghdl c62c359 does)")
                raise
            got[dialect] = dint_sg13g2._readings(d, waves, starts, tick, ":ot")[1]
        self.assertLess(float(np.max(np.abs(got["pdk"] - got["vamos"]))), 50e-6)

    def test_the_twin_names_whose_work_it_holds(self):
        # the circuit is pgrin's, the parameter values the PDK's; the PDK's
        # license and the model source with its own notice lie beside it
        twins = os.path.join(self.ip, "twins")
        with open(os.path.join(twins, "gyr_dint_sg13g2.sp")) as f:
            text = f.read()
        self.assertIn("* SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 AND Apache-2.0\n", text)
        self.assertIn("Copyright 2023 IHP PDK Authors", text)
        with open(os.path.join(twins, dint_sg13g2.PDK_LICENSE_FILE)) as f:
            self.assertIn("Apache License", f.read(400))
        with open(os.path.join(twins, dint_sg13g2.VA_FILE)) as f:
            self.assertIn("(c) Copyright notice", f.read(600))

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


class TestTreeTwinReading(unittest.TestCase):
    """How the tree twin's bench reads a serializer's output: the bits, the
    eye, and whether they are the word source's words in order."""

    def line(self, bits, ui, late=None, v=1.2, edge=40e-12, at=0.3e-9):
        """Bits as a waveform with straight edges; `late` moves each bit's
        start by so much."""
        late = np.zeros(len(bits)) if late is None else late
        t, y = [0.0], [v * bits[0]]
        for i in range(1, len(bits)):
            if bits[i] != bits[i - 1]:
                x = at + i * ui + late[i]
                t += [x - edge / 2, x + edge / 2]
                y += [v * bits[i - 1], v * bits[i]]
        t.append(at + len(bits) * ui)
        y.append(v * bits[-1])
        tt = np.linspace(0.0, t[-1], 40 * len(bits))
        return tt, np.interp(tt, t, y)

    def words(self, word, n, start=0):
        w, out = start, []
        for _ in range(n):
            out += [(w >> i) & 1 for i in range(word)]
            w = tree_sg13g2.step(w, word)
        return out

    def test_the_source_goes_through_every_state_but_one(self):
        for word in (2, 4, 8, 16):
            w, seen = 0, set()
            while w not in seen:
                seen.add(w)
                w = tree_sg13g2.step(w, word)
            self.assertEqual((len(seen), w), (2 ** word - 1, 0), word)
        self.assertEqual(sorted(tree_sg13g2.TAPS), [2, 4, 8, 16, 32, 64])

    def test_bits_are_read_in_the_middle_of_the_eye(self):
        ui = 250e-12
        bits = self.words(8, 30)
        t, v = self.line(bits, ui)
        got, width, height = tree_sg13g2.read_bits(t, v, ui, 2e-9, 1.2)
        self.assertIn(tree_sg13g2.in_order(got, 8), (len(got) // 8, len(got) // 8 - 1))
        self.assertGreater(len(got), 200)
        self.assertAlmostEqual(width, ui, delta=3e-12)
        self.assertAlmostEqual(height, 1.2, delta=0.01)

    def test_edges_that_wander_narrow_the_eye(self):
        ui = 250e-12
        bits = self.words(8, 30)
        late = np.where(np.arange(len(bits)) % 2, 25e-12, -25e-12)      # every other bit late
        t, v = self.line(bits, ui, late)
        got, width, _ = tree_sg13g2.read_bits(t, v, ui, 2e-9, 1.2)
        self.assertIn(tree_sg13g2.in_order(got, 8), (len(got) // 8, len(got) // 8 - 1))
        self.assertAlmostEqual(width, ui - 50e-12, delta=4e-12)

    def test_words_out_of_order_are_not_taken(self):
        bits = self.words(8, 30)
        self.assertEqual(tree_sg13g2.in_order(bits, 8), 30)
        self.assertEqual(tree_sg13g2.in_order(bits[3:], 8), 29)         # wherever a word begins
        swapped = list(bits)
        swapped[80], swapped[81] = 1 - swapped[80], 1 - swapped[81]     # two bits of one word
        self.assertEqual(tree_sg13g2.in_order(swapped, 8), 0)
        # Bits in another order within each word: what a tree wired wrongly would send.
        mixed = [bits[8 * (i // 8) + (i % 8 ^ 1)] for i in range(len(bits))]
        self.assertEqual(tree_sg13g2.in_order(mixed, 8), 0)
        self.assertEqual(tree_sg13g2.in_order([0] * 240, 8), 0)         # nor a line that is stuck

    def test_a_line_that_does_not_move(self):
        t = np.linspace(0.0, 10e-9, 2000)
        self.assertIsNone(tree_sg13g2.read_bits(t, np.zeros(len(t)), 250e-12, 1e-9, 1.2))


@unittest.skipUnless(HAVE_PDK, "PDK_ROOT does not point at the IHP SG13G2 PDK")
class TestTreeTwinNetlist(unittest.TestCase):
    """The serializer's tree as the PDK's standard cells."""

    OUTPUTS = ("Q", "Q_N", "X", "Y", "L_HI")

    def cells(self, word):
        pins = tree_sg13g2.cell_pins()
        text, count = tree_sg13g2.netlist("t_tree_sg13g2", word, pins)
        inst = []
        for line in text.splitlines():
            if line.startswith("x"):
                f = line.split()
                inst.append((f[0], f[-1], dict(zip(pins[f[-1]], f[1:-1]))))
        return text, count, inst

    def test_a_cell_of_the_tree_is_two_flip_flops_a_latch_and_a_multiplexer(self):
        text, count, inst = self.cells(8)
        self.assertIn(".subckt t_tree_sg13g2 clk w0 w1 w2 w3 w4 w5 w6 w7 wclk d vdd vss", text)
        # Seven 2:1 cells for eight bits; a divider for each clock below the first, the first
        # divider's loop in a flip-flop of its own.
        self.assertEqual((count[tree_sg13g2.FF], count[tree_sg13g2.LATCH], count[tree_sg13g2.MUX],
                          count[tree_sg13g2.DIV], count[tree_sg13g2.INV]), (15, 7, 7, 2, 2))
        self.assertEqual(sum(count.values()), len(inst))
        for word, n in ((2, 1), (4, 3), (16, 15), (64, 63)):
            self.assertEqual(self.cells(word)[1][tree_sg13g2.MUX], n)
        with self.assertRaises(ValueError):
            tree_sg13g2.netlist("t", 12, tree_sg13g2.cell_pins())

    def test_every_net_has_one_driver(self):
        for word in (2, 8, 16):
            text, _, inst = self.cells(word)
            ports = text.split(".subckt")[1].splitlines()[0].split()[1:]
            drivers, loads = {}, set()
            for name, cell, nets in inst:
                for pin, net in nets.items():
                    if pin in ("VDD", "VSS"):
                        self.assertEqual(net, pin.lower())
                    elif pin in self.OUTPUTS:
                        drivers.setdefault(net, []).append(name)
                    else:
                        loads.add(net)
            self.assertEqual([n for n, d in drivers.items() if len(d) > 1], [])
            inputs = {"clk"} | {"w%d" % i for i in range(word)}
            self.assertEqual(loads - set(drivers), inputs)
            self.assertEqual({"wclk", "d"} - set(drivers), set())
            self.assertEqual(set(ports), inputs | {"wclk", "d", "vdd", "vss"})

    def test_the_word_goes_in_at_the_last_stage_bit_0_first(self):
        _, _, inst = self.cells(8)
        d = {name: nets for name, cell, nets in inst}
        # Stage 3's cell r has bits r and r + 4; stage 1 sends first what came by its p flip-flop.
        self.assertEqual([(d["xp3_%d" % r]["D"], d["xb3_%d" % r]["D"]) for r in range(4)],
                         [("w0", "w4"), ("w1", "w5"), ("w2", "w6"), ("w3", "w7")])
        self.assertEqual((d["xp1_0"]["D"], d["xb1_0"]["D"]), ("s2_0", "s2_1"))
        self.assertEqual((d["xm1_0"]["A0"], d["xm1_0"]["A1"], d["xm1_0"]["X"]), ("p1_0", "n1_0", "d"))

    def test_the_clock_is_taken_at_three_taps(self):
        _, _, inst = self.cells(8)
        d = {name: nets for name, cell, nets in inst}
        # The first divider has the earliest, stage 1's latch the middle one, its flip-flops and
        # multiplexer the latest; stage 2's multiplexers are switched by the divider itself.
        self.assertEqual(d["xdiv2"]["CLK"], "ck_e")
        self.assertEqual(d["xn1_0"]["GATE_N"], "ck_m")
        self.assertEqual((d["xp1_0"]["CLK"], d["xb1_0"]["CLK"], d["xm1_0"]["S"]), ("ck_l", "ck_l", "ck_l"))
        self.assertEqual((d["xm2_0"]["S"], d["xm2_1"]["S"]), ("c2q", "c2q"))
        self.assertNotEqual(d["xp2_0"]["CLK"], "c2q")
        self.assertEqual(d["xdiv3"]["CLK"], "c2q")

    def test_the_first_divider_s_loop_drives_nothing_else(self):
        _, _, inst = self.cells(8)
        d = {name: nets for name, cell, nets in inst}
        # One flip-flop goes round the loop, through its inverter; another, given the same input,
        # drives the divided clock.
        self.assertEqual((d["xdiv2"]["Q"], d["xdvn2"]["A"], d["xdvn2"]["Y"], d["xdiv2"]["D"]), ("c2t", "c2t", "c2n", "c2n"))
        self.assertEqual((d["xdrv2"]["D"], d["xdrv2"]["Q"], d["xdrv2"]["CLK"]), ("c2n", "c2q", "ck_e"))
        loads = [(name, pin) for name, nets in d.items() for pin, net in nets.items() if net == "c2t" and pin != "Q"]
        self.assertEqual(loads, [("xdvn2", "A")])
        # The later dividers have a clock period of several bits for theirs.
        self.assertEqual((d["xdiv3"]["Q"], d["xdvn3"]["A"]), ("c3q", "c3q"))
        self.assertNotIn("xdrv3", d)

    def test_what_the_cells_cover(self):
        areas = tree_sg13g2.cell_areas()
        _, count, _ = self.cells(8)
        total = sum(areas[c] * n for c, n in count.items())
        self.assertAlmostEqual(areas[tree_sg13g2.FF], 48.99e-12, delta=0.01e-12)
        self.assertTrue(1.0e-9 < total < 1.4e-9, total)

    def test_the_word_source_is_a_shift_register_with_feedback(self):
        text = tree_sg13g2.source("src", 8, tree_sg13g2.cell_pins())
        self.assertIn(".subckt src ck rstb s0 s1 s2 s3 s4 s5 s6 s7 vdd vss", text)
        self.assertEqual(len(re.findall(r"(?m)^xs\d+ .* %s$" % tree_sg13g2.FF, text)), 8)
        self.assertEqual(len(re.findall(r"xor2_1$", text, re.M)), 2)
        self.assertEqual(len(re.findall(r"xnor2_1$", text, re.M)), 1)


@unittest.skipUnless(HAVE_PDK and ngspice.available(), "needs PDK_ROOT, ngspice and openvaf-r")
class TestTreeTwinOnNgspice(unittest.TestCase):
    """The tree in cells, run with the PDK's models: a tree for words of two
    bits at 1 Gb/s, which takes a minute or two for the seven runs."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        cls.ip = os.path.join(cls.tmp, "kite")
        cls.design = engine.design_link(LinkSpec(name="kite", process="sg13g2", rate=1e9, word=2, ser="tree"))
        write_all(cls.design, cls.ip)
        cls.said = []
        cls.record = twin.build(cls.ip, "tree", log=cls.said.append)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_it_serializes_at_the_rate_and_faster(self):
        m = self.record["measured"]
        a = m["at_rate"]
        self.assertTrue(a["ok"], self.said)
        self.assertGreater(a["words"], 20)
        self.assertGreater(a["eye_width"], 0.85e-9)
        self.assertGreater(a["eye_height"], 1.1)
        self.assertAlmostEqual(a["word_clock_bits"], 2.0, delta=0.01)
        self.assertTrue(20e-6 < a["power"] < 400e-6, a["power"])
        self.assertEqual([f["ok"] for f in m["faster"]], [True] * 4)
        self.assertEqual([round(f["rate"] / 1e9, 3) for f in m["faster"]], [1.125, 1.25, 1.375, 1.5])
        self.assertTrue(m["corners"]["slow"]["ok"] and m["corners"]["fast"]["ok"])
        # More from a faster clock, and from the fast corner's higher supply.
        self.assertGreater(m["faster"][-1]["power"], a["power"])
        self.assertGreater(m["corners"]["fast"]["power"], m["corners"]["slow"]["power"])

    def test_the_twin_is_written_with_its_record(self):
        path, sub = twin.twin_paths(self.ip, "kite", "tree", "sg13g2")
        self.assertEqual(sub, "kite_tree_sg13g2")
        with open(path) as f:
            text = f.read()
        self.assertIn(".subckt kite_tree_sg13g2 clk w0 w1 wclk d vdd vss", text)
        self.assertEqual(self.record["cells"][tree_sg13g2.MUX], 1)
        self.assertTrue(150e-12 < self.record["area"] < 250e-12)
        with open(os.path.join(self.ip, "twins", sub + ".json")) as f:
            self.assertEqual(json.load(f)["measured"]["at_rate"]["ok"], True)

    def test_summary(self):
        text = tree_sg13g2.summary(self.record, self.design)
        self.assertIn("kite_tree_sg13g2", text)
        self.assertIn("as cells          at 1 Gb/s it serializes:", text)
        self.assertIn("layout            none:", text)
        self.assertIn("faster            serializes at 1.5 Gb/s", text)
        self.assertIn("slow corner       serializes", text)
        self.assertIn("(ss transistors, 1.08 V, 125 C)", text)

    def test_a_shift_register_has_no_tree_to_twin(self):
        ip = os.path.join(self.tmp, "shift")
        write_all(engine.design_link(LinkSpec(name="shift", process="sg13g2", rate=1e9, word=2)), ip)
        with self.assertRaises(ValueError):
            twin.build(ip, "tree", log=lambda *_: None)


HAVE_LAYOUT = HAVE_PDK and tree_layout.available()


@unittest.skipUnless(HAVE_LAYOUT, "needs PDK_ROOT, openroad and layopt (PGRIN_LAYOPT)")
class TestTreeLayout(unittest.TestCase):
    """The tree placed and routed, and the circuit extracted from the layout:
    a tree for words of four bits, which takes some ten seconds to lay out."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        cls.ip = os.path.join(cls.tmp, "kite")
        cls.design = engine.design_link(LinkSpec(name="kite", process="sg13g2", rate=2e9, word=4, ser="tree"))
        write_all(cls.design, cls.ip)
        cls.said = []
        cls.record = twin.build(cls.ip, "tree", log=cls.said.append, layout=True, run=False)
        cls.twins = os.path.join(cls.ip, "twins")
        with open(os.path.join(cls.twins, "kite_tree_sg13g2_layout.sp")) as f:
            cls.deck = f.read()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_it_is_placed_and_routed(self):
        p = self.record["layout"]["place_and_route"]
        self.assertEqual(p["violations"], 0, self.said)
        self.assertTrue(20e-6 < p["die"][0] < 50e-6 and 20e-6 < p["die"][1] < 50e-6, p["die"])
        self.assertTrue(p["core"][0] < p["die"][0] and p["core"][1] < p["die"][1])
        self.assertTrue(0.6 < p["utilization"] <= 1.0, p["utilization"])
        # No less than the cells themselves, and wire to join them.
        self.assertGreater(p["core"][0] * p["core"][1], self.record["area"])
        self.assertAlmostEqual(p["cells_area"], self.record["area"], delta=2e-12)
        self.assertGreater(p["wire_length"], 100e-6)
        work = os.path.join(self.twins, self.record["layout"]["dir"])
        for f in ("kite_tree_sg13g2.def", "kite_tree_sg13g2.v", "kite_tree_sg13g2_pnr.tcl"):
            self.assertTrue(os.path.isfile(os.path.join(work, f)), f)

    def test_what_is_extracted_is_the_twin_s_netlist(self):
        x = self.record["layout"]["extracted"]
        self.assertTrue(x["matches"], x)
        self.assertEqual(x["transistors"], x["reference"])
        # A finger for each gate: no fewer than the transistors.
        self.assertGreaterEqual(x["fingers"], x["transistors"])
        self.assertEqual(len(re.findall(r"(?m)^x\d+ .* sg13_lv_[np]mos ", self.deck)), x["fingers"])
        self.assertTrue(50e-15 < x["wiring"] < 400e-15, x["wiring"])
        self.assertGreater(x["idle_pieces"], 0)                # the filler cells' own metal

    def test_the_reference_is_the_cells_transistors(self):
        with open(os.path.join(self.twins, "kite_tree_sg13g2.sp")) as f:
            ref = tree_layout._reference(f.read())
        lines = ref.splitlines()
        self.assertEqual(len(lines), self.record["layout"]["extracted"]["reference"])
        self.assertTrue(all(re.match(r"M\d+ \S+ \S+ \S+ (VDD|VSS) sg13_lv_[np]mos W=\S+U L=0.13U$", l) for l in lines))

    def test_the_extracted_circuit_has_the_twin_s_ports(self):
        with open(os.path.join(self.twins, "kite_tree_sg13g2.sp")) as f:
            ports = re.search(r"(?m)^\.subckt kite_tree_sg13g2 (.*)$", f.read()).group(1)
        self.assertIn(".subckt kite_tree_sg13g2_layout " + ports, self.deck)
        # Each of the twin's nets has its name on a node of the circuit.
        for net in ("clk", "w0", "w3", "wclk", "d", "c2q", "c2n", "ck_e", "ck_m", "ck_l"):
            self.assertEqual(len(re.findall(r"(?m)^rn_%s %s z\d+_\d+ 1m$" % (net, net), self.deck)), 1, net)

    def test_every_node_has_a_path_to_a_transistor_or_a_port(self):
        kinds, parent = {}, {}

        def find(a):
            while parent.setdefault(a, a) != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a

        for line in self.deck.splitlines():
            t = line.split()
            if not t or t[0][0] not in "xrc":
                continue
            if t[0][0] == "x":
                for n in t[1:4]:
                    kinds.setdefault(n, set()).add("x")
            elif t[0][0] == "r":
                kinds.setdefault(t[1], set()).add("r")
                kinds.setdefault(t[2], set()).add("r")
                parent[find(t[1])] = find(t[2])
            else:
                kinds.setdefault(t[1], set()).add("c")
                self.assertEqual(t[2], "vss")
        self.assertEqual([n for n, k in kinds.items() if k == {"c"}], [])
        # Every net is one piece: the rectangles of a net are joined to one another.
        pieces = {}
        for n in kinds:
            m = re.match(r"z(\d+)_\d+$", n)
            if m:
                pieces.setdefault(m.group(1), set()).add(find(n))
        self.assertEqual([k for k, v in pieces.items() if len(v) > 1], [])
        self.assertEqual(len(pieces) + 2, self.record["layout"]["extracted"]["nets"])     # and the two supplies

    @unittest.skipUnless(shutil.which("klayout"), "klayout not on PATH")
    def test_the_layout_is_streamed_out_and_meets_the_design_rules(self):
        o = self.record["layout"]["stream"]
        work = os.path.join(self.twins, self.record["layout"]["dir"])
        self.assertTrue(os.path.getsize(os.path.join(work, o["gds"])) > 10000)
        self.assertTrue(os.path.getsize(os.path.join(work, o["picture"])) > 10000)
        self.assertIs(o["drc_clean"], True)

    def test_summary_and_a_later_build_keep_the_layout(self):
        text = tree_sg13g2.summary(self.record, self.design)
        self.assertIn("  layout            ", text)
        self.assertIn("routed with no violations", text)
        self.assertIn("the same as the twin's netlist", text)
        self.assertIn("from the layout   not run yet", text)
        again = twin.build(self.ip, "tree", log=lambda *_: None, run=False)
        self.assertEqual(again["layout"]["extracted"], self.record["layout"]["extracted"])
        self.assertEqual(again["layout"]["file"], "kite_tree_sg13g2_layout.sp")

    def test_only_the_tree_is_laid_out(self):
        with self.assertRaises(ValueError):
            twin.build(self.ip, "dint", log=lambda *_: None, layout=True)

    @unittest.skipUnless(ngspice.available(), "ngspice or openvaf-r not found")
    def test_the_extracted_circuit_serializes(self):
        m = tree_sg13g2.simulate("kite_tree_sg13g2_layout", self.deck, 4, 2e9, self.twins)
        self.assertTrue(m["ok"], m)
        self.assertGreater(m["words"], 20)
        self.assertGreater(m["eye_width"], 0.38e-9)
        self.assertTrue(100e-6 < m["power"] < 1.5e-3, m["power"])


class TestTreeAsVerilog(unittest.TestCase):
    """The twin's netlist as Verilog for place and route (no PDK needed: the
    cells' pins are given)."""

    PINS = {"sg13g2_buf_2": ["X", "A", "VDD", "VSS"], "sg13g2_dfrbpq_1": ["Q", "CLK", "D", "RESET_B", "VDD", "VSS"],
            "sg13g2_tiehi": ["L_HI", "VDD", "VSS"]}

    def test_cells_become_instances_and_the_supplies_are_left_out(self):
        text = (".subckt t clk w0 q vdd vss\nxtie hi vdd vss sg13g2_tiehi\nxb ck clk vdd vss sg13g2_buf_2\n"
                "xf q ck w0 hi vdd vss sg13g2_dfrbpq_1\n.ends\n")
        v = tree_sg13g2.as_verilog(text, self.PINS)
        self.assertIn("module t (clk, w0, q);", v)
        self.assertIn("  input clk;\n  input w0;\n  output q;", v)
        self.assertIn("  wire ck;\n  wire hi;", v)
        self.assertIn("  sg13g2_dfrbpq_1 f (.Q(q), .CLK(ck), .D(w0), .RESET_B(hi));", v)
        self.assertNotIn("vdd", v.lower().replace("// vdd", ""))
        self.assertTrue(v.rstrip().endswith("endmodule"))


def instances(text, pins):
    """[(name, cell, {pin: net})] of a twin's netlist."""
    out = []
    for line in text.splitlines():
        if line.startswith("x"):
            f = line.split()
            out.append((f[0], f[-1], dict(zip(pins[f[-1]], f[1:-1]))))
    return out


def one_driver_each(case, text, pins, inputs):
    """Every net of a twin's netlist is driven once, by a cell or as an input."""
    drivers = {}
    for name, cell, nets in instances(text, pins):
        for pin, net in nets.items():
            if pin in ("Q", "Q_N", "X", "Y", "L_HI"):
                drivers.setdefault(net, []).append(name)
    used = {net for _, _, nets in instances(text, pins) for pin, net in nets.items()
            if pin not in ("Q", "Q_N", "X", "Y", "L_HI", "VDD", "VSS")}
    case.assertEqual([n for n, d in drivers.items() if len(d) > 1], [])
    case.assertEqual(sorted(used - set(drivers) - set(inputs)), [])
    case.assertEqual(sorted(set(inputs) & set(drivers)), [])


@unittest.skipUnless(HAVE_PDK, "PDK_ROOT does not point at the IHP SG13G2 PDK")
class TestDtreeTwinNetlist(unittest.TestCase):
    """The deserializer's tree as the PDK's standard cells."""

    def cells(self, word):
        pins = stdcell_sg13g2.cell_pins()
        text, count = dtree_sg13g2.netlist("t_dtree_sg13g2", word, pins)
        return text, count, {name: (cell, nets) for name, cell, nets in instances(text, pins)}, pins

    def test_a_cell_of_the_tree_is_a_latch_and_two_flip_flops(self):
        text, count, d, pins = self.cells(8)
        self.assertIn(".subckt t_dtree_sg13g2 clk d wclk w0 w1 w2 w3 w4 w5 w6 w7 vdd vss", text)
        self.assertTrue(text.startswith("* The deserializer's tree as sg13g2_stdcell cells (IHP SG13G2)"))
        # Seven 1:2 cells for eight bits: a latch that is open while its clock is high and two
        # flip-flops each; a divider for each clock below the first, and the first one's loop.
        self.assertEqual(count[stdcell_sg13g2.LATCH_HIGH], 7)
        self.assertEqual(count[stdcell_sg13g2.FF], 14 + 1)
        self.assertEqual(count[stdcell_sg13g2.DIV], 2)
        self.assertEqual(sum(count.values()), 31)
        # The first cell: the line to the latch and to one flip-flop, the latch to the other.
        self.assertEqual(d["xm1_0"][0], "sg13g2_dlhq_1")
        self.assertEqual((d["xm1_0"][1]["D"], d["xm1_0"][1]["GATE"], d["xm1_0"][1]["Q"]), ("d", "ck_s", "m1_0"))
        self.assertEqual((d["xo1_0"][1]["D"], d["xe1_0"][1]["D"]), ("m1_0", "d"))
        self.assertEqual((d["xo1_0"][1]["CLK"], d["xe1_0"][1]["CLK"]), ("ck_s", "ck_s"))
        one_driver_each(self, text, pins, ["clk", "d"])

    def test_the_word_is_in_the_order_the_bits_came(self):
        _, _, d, _ = self.cells(8)
        # Stage 1's earlier stream goes to stage 2's first cell, its later one to the second; of each
        # cell's two outputs the earlier is in the first half of the next stage's streams.
        self.assertEqual((d["xm2_0"][1]["D"], d["xm2_1"][1]["D"]), ("o1_0", "e1_0"))
        self.assertEqual([d["xm3_%d" % r][1]["D"] for r in range(4)], ["o2_0", "o2_1", "e2_0", "e2_1"])
        self.assertEqual([d["xo3_%d" % r][1]["Q"] for r in range(4)], ["w0", "w1", "w2", "w3"])
        self.assertEqual([d["xe3_%d" % r][1]["Q"] for r in range(4)], ["w4", "w5", "w6", "w7"])

    def test_each_divided_clock_changes_while_the_stage_before_holds_its_outputs(self):
        _, _, d, _ = self.cells(8)
        # Stage 1 has the clock through a buffer, the first divider has it inverted from the pin.
        self.assertEqual((d["xcks"][0], d["xcks"][1]["A"], d["xcks"][1]["X"]), ("sg13g2_buf_4", "clk", "ck_s"))
        self.assertEqual((d["xckn"][0], d["xckn"][1]["A"], d["xckn"][1]["Y"]), ("sg13g2_inv_2", "clk", "ck_n"))
        self.assertEqual((d["xdiv2"][1]["CLK"], d["xdrv2"][1]["CLK"]), ("ck_n", "ck_n"))
        # The first divider's loop drives its inverter and nothing else of the first divider's loads.
        self.assertEqual((d["xdiv2"][1]["Q"], d["xdvn2"][1]["A"], d["xdvn2"][1]["Y"], d["xdiv2"][1]["D"]),
                         ("c2t", "c2t", "c2n", "c2n"))
        self.assertEqual((d["xdrv2"][1]["D"], d["xdrv2"][1]["Q"]), ("c2n", "c2q"))
        # Stage 2 is clocked by the divider itself; the next divider by the first one's inverter,
        # which rises when the divided clock falls.
        self.assertEqual({d[n][1][p] for n, p in (("xm2_0", "GATE"), ("xo2_0", "CLK"), ("xe2_1", "CLK"))}, {"c2q"})
        self.assertEqual(d["xdiv3"][1]["CLK"], "c2n")
        self.assertEqual((d["xdiv3"][1]["Q"], d["xdvn3"][1]["A"], d["xdvn3"][1]["Y"], d["xdiv3"][1]["D"]),
                         ("c3q", "c3q", "c3n", "c3n"))
        self.assertEqual(d["xwck"][1]["A"], "c3q")

    def test_a_wide_stage_has_its_clock_on_buffers(self):
        text, count, d, pins = self.cells(64)
        # Stage 6 has 32 cells: a latch's gate and two clock pins each, more than four buffers' worth.
        bufs = [n for n in d if n.startswith("xcb6_")]
        self.assertEqual(len(bufs), 5)
        self.assertEqual(count[stdcell_sg13g2.LATCH_HIGH], 63)
        one_driver_each(self, text, pins, ["clk", "d"])

    def test_a_word_of_two_bits_is_one_cell(self):
        text, count, d, pins = self.cells(2)
        self.assertEqual(sum(count.values()), 6)
        self.assertEqual((d["xo1_0"][1]["Q"], d["xe1_0"][1]["Q"], d["xwck"][1]["A"]), ("w0", "w1", "ck_s"))
        self.assertNotIn("xckn", d)
        with self.assertRaises(ValueError):
            dtree_sg13g2.netlist("t", 12, pins)

    def test_what_the_cells_cover(self):
        areas = stdcell_sg13g2.cell_areas()
        _, count, _, _ = self.cells(8)
        total = sum(areas[c] * n for c, n in count.items())
        self.assertTrue(1.0e-9 < total < 1.25e-9, total)


@unittest.skipUnless(HAVE_PDK, "PDK_ROOT does not point at the IHP SG13G2 PDK")
class TestPatTwinNetlist(unittest.TestCase):
    """The pattern generator, with the serializer's tree, as the PDK's standard cells."""

    def cells(self, word, order):
        pins = stdcell_sg13g2.cell_pins()
        text, count = pat_sg13g2.netlist("t_pat_sg13g2", word, order, pins)
        return text, count, {name: (cell, nets) for name, cell, nets in instances(text, pins)}, pins

    def test_it_is_the_tree_and_the_pattern_s_cells_in_one(self):
        text, count, d, pins = self.cells(8, 7)
        self.assertIn(".subckt t_pat_sg13g2 clk rstb wclk d vdd vss", text)
        tree, tree_count = tree_sg13g2.netlist("t", 8, pins)
        ours = [l for l in text.splitlines() if l.startswith("x")]
        theirs = [l for l in tree.splitlines() if l.startswith("x")]
        self.assertEqual(ours[:len(theirs)], theirs)
        # Eight flip-flops and eight gates more, and the inverter that clocks them.
        self.assertEqual(count[stdcell_sg13g2.FF], tree_count[stdcell_sg13g2.FF] + 8)
        self.assertEqual(count["sg13g2_xnor2_1"], 8)
        self.assertEqual(sum(count.values()), sum(tree_count.values()) + 17)
        one_driver_each(self, text, pins, ["clk", "rstb"])

    def test_the_pattern_steps_on_the_falling_edge_of_the_word_clock_and_can_be_reset(self):
        _, _, d, _ = self.cells(8, 7)
        self.assertEqual((d["xgckb"][0], d["xgckb"][1]["A"], d["xgckb"][1]["Y"]), ("sg13g2_inv_2", "wclk", "g_ckb"))
        for j in range(8):
            cell, nets = d["xga%d" % j]
            self.assertEqual((cell, nets["CLK"], nets["RESET_B"]), (stdcell_sg13g2.FF, "g_ckb", "rstb"))
        # The flip-flops are the word, the latest bit made in the last to go.
        self.assertEqual([d["xga%d" % j][1]["Q"] for j in range(8)], ["w7", "w6", "w5", "w4", "w3", "w2", "w1", "w0"])
        self.assertEqual([d["xga%d" % j][1]["D"] for j in range(8)], ["g_x%d" % (7 - j) for j in range(8)])

    def test_each_bit_of_the_next_word_is_made_of_the_two_the_pattern_names(self):
        _, _, d, _ = self.cells(8, 7)
        # Seven and six places back: from this word for the first six, from the next word's own
        # first bits for the last two.
        self.assertEqual((d["xgx0"][1]["A"], d["xgx0"][1]["B"]), ("w1", "w2"))
        self.assertEqual((d["xgx5"][1]["A"], d["xgx5"][1]["B"]), ("w6", "w7"))
        self.assertEqual((d["xgx6"][1]["A"], d["xgx6"][1]["B"]), ("w7", "g_x0"))
        self.assertEqual((d["xgx7"][1]["A"], d["xgx7"][1]["B"]), ("g_x0", "g_x1"))

    def test_a_longer_pattern_holds_more_bits_and_buffers_their_clock(self):
        text, count, d, pins = self.cells(8, 31)
        self.assertEqual(len([n for n in d if n.startswith("xga")]), 31)
        self.assertEqual(sorted(n for n in d if n.startswith("xgcb")), ["xgcb0", "xgcb1"])
        self.assertEqual({d["xga%d" % j][1]["CLK"] for j in range(31)}, {"g_ck0", "g_ck1"})
        # The bits behind the word move on a word at a time.
        self.assertEqual((d["xga8"][1]["D"], d["xga8"][1]["Q"]), ("w7", "g_a8"))
        self.assertEqual((d["xga30"][1]["D"], d["xga30"][1]["Q"]), ("g_a22", "g_a30"))
        self.assertEqual((d["xgx0"][1]["A"], d["xgx0"][1]["B"]), ("g_a30", "g_a27"))
        one_driver_each(self, text, pins, ["clk", "rstb"])

    def test_which_ips_have_one(self):
        for kw, why in ((dict(ser="tree"), "has no pattern generator"),
                        (dict(pattern=7), "sends through the serializer's tree"),
                        (dict(pattern=7, ser="tree", repair=64, lanes=2), "framer a repair puts between")):
            with self.assertRaisesRegex(ValueError, why):
                pat_sg13g2.KIND.wanted(LinkSpec(word=8, **kw))
        pat_sg13g2.KIND.wanted(LinkSpec(word=8, pattern=7, ser="tree"))
        with self.assertRaisesRegex(ValueError, "generate it with --des tree"):
            dtree_sg13g2.KIND.wanted(LinkSpec(word=8))


def gate_models(tmp):
    """The PDK's Verilog models of the cells as Icarus Verilog takes them: the
    timing blocks left out, the signals they would have delayed joined to
    their pins, and a flip-flop's or a latch's output a little after its
    clock, as a cell's is."""
    base = os.path.join(sg13g2.pdk_root(), sg13g2.PDK, "libs.ref", "sg13g2_stdcell", "verilog")
    with open(os.path.join(base, "sg13g2_stdcell.v")) as f:
        text = re.sub(r"\bspecify\b.*?\bendspecify\b", "", f.read(), flags=re.S)

    def joined(m):
        names = [x.strip() for x in m.group(1).split(",")]
        return m.group(0) + "\n" + "".join("\tassign %s = %s;\n" % (x, x[len("delayed_"):])
                                           for x in names if x.startswith("delayed_"))

    text = re.sub(r"wire\s+(delayed_[^;]*);", joined, text)
    text = re.sub(r"buf \((Q(?:_N)?), ", r"buf #0.01 (\1, ", text)
    path = os.path.join(tmp, "cells.v")
    with open(path, "w") as f:
        f.write(text)
    return [path, os.path.join(base, "sg13g2_udp.v")]


def have_vvp():
    if not (shutil.which("iverilog") and shutil.which("vvp")):
        return False
    try:
        return subprocess.run(["vvp", "-V"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    except OSError:
        return False


@unittest.skipUnless(HAVE_PDK and have_vvp(), "needs PDK_ROOT and Icarus Verilog")
class TestTwinsAsGates(unittest.TestCase):
    """The twins' netlists as gates (Icarus Verilog with the PDK's own
    Verilog models of the cells): what the cells are wired to do, before any
    transistor is simulated."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        cls.models = gate_models(cls.tmp)
        cls.pins = stdcell_sg13g2.cell_pins()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_gates(self, name, netlist, bench):
        with open(os.path.join(self.tmp, name + ".v"), "w") as f:
            # A cell and a net may have one name in the netlist: not in Verilog.
            f.write(stdcell_sg13g2.as_verilog(netlist, self.pins, "u_"))
        with open(os.path.join(self.tmp, name + "_tb.v"), "w") as f:
            f.write(bench)
        run = subprocess.run(["iverilog", "-o", name + ".vvp", "-s", "tb", name + "_tb.v", name + ".v"] + self.models,
                             cwd=self.tmp, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        self.assertEqual(run.returncode, 0, run.stdout)
        return subprocess.run(["vvp", name + ".vvp"], cwd=self.tmp, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              universal_newlines=True).stdout

    # The dividers have no reset of their own: the bench starts every flip-flop through the tie.
    START = "initial begin force u.hi = 1'b0; #100 release u.hi; end"

    def test_the_deserializer_s_words_are_the_bits_in_order(self):
        for word in (2, 8, 16):
            sent = dtree_sg13g2.stream(40 * word + 64)
            bench = """`timescale 1ps/1ps
module tb;
  reg clk = 0, d = 0; wire wclk; wire [%d:0] w;
  t u (.clk(clk), .d(d), .wclk(wclk), %s);
  reg [0:%d] bits = %d'b%s; integer i;
  %s
  initial begin for (i = 0; i < %d; i = i + 1) begin d = bits[i]; #1000; end $finish; end
  initial begin #500; forever begin clk = ~clk; #1000; end end
  always @(negedge wclk) $display("W %%b", w);
endmodule
""" % (word - 1, ", ".join(".w%d(w[%d])" % (i, i) for i in range(word)), len(sent) - 1, len(sent),
       "".join(map(str, sent)), self.START, len(sent))
            out = self.run_gates("dt%d" % word, dtree_sg13g2.netlist("t", word, self.pins)[0], bench)
            words = [l.split()[1] for l in out.splitlines() if l.startswith("W ")][4:]
            self.assertGreater(len(words), 30)
            self.assertTrue(all(c in "01" for w in words for c in w), words[:3])
            got = [int(c) for w in words for c in reversed(w)]
            self.assertGreaterEqual(dtree_sg13g2._place(got, sent), 0, "word %d" % word)

    def sent_by(self, name, netlist, word, nbits):
        bench = """`timescale 1ps/1ps
module tb;
  reg clk = 0, rstb = 0; wire wclk, d;
  t u (.clk(clk), .rstb(rstb), .wclk(wclk), .d(d));
  %s
  initial begin #20000 rstb = 1; #%d $finish; end
  initial begin #500; forever begin clk = ~clk; #1000; end end
  always @(clk) #700 $display("B %%b", d);
endmodule
""" % (self.START, 1000 * nbits)
        out = self.run_gates(name, netlist, bench)
        return [l.split()[1] for l in out.splitlines() if l.startswith("B ")]

    def test_the_pattern_generator_sends_the_pattern(self):
        for word, order in ((8, 7), (8, 31), (16, 7), (4, 9)):
            bits = self.sent_by("pg%d_%d" % (word, order), pat_sg13g2.netlist("t", word, order, self.pins)[0],
                                word, 60 * word + 400)[30 + 4 * word:]
            self.assertTrue(all(b in "01" for b in bits), "".join(bits[:60]))
            got = [int(b) for b in bits]
            good, counted = pattern.follows(got, order)
            self.assertEqual(good, counted, "word %d, order %d" % (word, order))
            self.assertGreater(counted, 300)
            # It is the pattern from its reset, not another stream that keeps the rule.
            want = "".join(map(str, pattern.bits(order, word, 4000)))
            self.assertGreaterEqual(want.find("".join(map(str, got[:200]))), 0)

    def test_the_serializer_s_tree_sends_its_words_bit_0_first(self):
        word = 8
        bench = """`timescale 1ps/1ps
module tb;
  reg clk = 0; reg [7:0] w = 8'h00; wire wclk, d; integer k = 0;
  t u (.clk(clk), %s, .wclk(wclk), .d(d));
  %s
  initial begin #500; forever begin clk = ~clk; #1000; end end
  always @(negedge wclk) begin k = k + 1; w = (k * 8'h35) ^ 8'h5a; $display("W %%b", w); end
  always @(clk) #700 $display("B %%b", d);
  initial #400000 $finish;
endmodule
""" % (", ".join(".w%d(w[%d])" % (i, i) for i in range(word)), self.START)
        out = self.run_gates("tr8", tree_sg13g2.netlist("t", word, self.pins)[0], bench)
        words = [l.split()[1] for l in out.splitlines() if l.startswith("W ")]
        bits = "".join(l.split()[1] for l in out.splitlines() if l.startswith("B "))
        want = "".join(w[::-1] for w in words[2:-4])
        self.assertGreater(len(want), 200)
        self.assertGreaterEqual(bits.find(want), 0)


class TestDtreeTwinReading(unittest.TestCase):
    """What the deserializer's bench makes of a run (no simulator)."""

    def test_the_words_must_be_the_bits_sent_each_where_the_one_before_left_off(self):
        sent = dtree_sg13g2.stream(400)
        self.assertEqual(dtree_sg13g2._place(sent[37:237], sent), 37)
        wrong = list(sent[37:237])
        wrong[100] ^= 1
        self.assertEqual(dtree_sg13g2._place(wrong, sent), -1)
        # Bits in another order within each word: what a tree wired wrongly would give.
        mixed = [sent[40 + 8 * (i // 8) + (i % 8 ^ 1)] for i in range(200)]
        self.assertEqual(dtree_sg13g2._place(mixed, sent), -1)
        self.assertEqual(dtree_sg13g2._place([0] * 64, sent), -1)        # nor outputs that are stuck

    def test_the_bench_s_stream_is_the_usual_sequence(self):
        q = dtree_sg13g2.stream(400)
        self.assertEqual(q[:127], q[127:254])
        self.assertTrue(all(q[i] == q[i - 7] ^ q[i - 6] for i in range(7, 400)))

    def test_where_the_clock_s_edge_may_be(self):
        runs = [dict(lead=l, ok=ok) for l, ok in zip(dtree_sg13g2.LEADS, (0, 1, 1, 1, 1, 1, 0, 1))]
        self.assertEqual(dtree_sg13g2.window(runs), (0.125, 0.625))
        self.assertIsNone(dtree_sg13g2.window([dict(lead=0.5, ok=False)]))
        self.assertEqual(dtree_sg13g2.window([dict(lead=0.5, ok=True)]), (0.5, 0.5))


class TestStandardCellTwins(unittest.TestCase):
    """What the standard-cell twins share (no simulator, no PDK): the runs
    that are made, one at a time or several at once, and what is said of them."""

    def kind(self, top, slow_ok=True, extra=False, brief=lambda m: None):
        made = []

        def simulate(sub, text, s, rate, twins_dir, pdk_root, corner, **more):
            made.append((round(rate / 1e9, 3), corner, tuple(sorted(more.items()))))
            ok = rate <= top and (corner != "slow" or slow_ok or rate <= 0.5 * s.rate)
            if more.get("lead") in (0.0, 0.875):
                ok = False
            return dict(ok=ok, words=24 if ok else 0, power=1e-3 * rate / 4e9, rate=rate, corner=corner,
                        vdd=1.2, temp=27.0, word_clock_bits=8.0, eye_width=180e-12, eye_height=1.1, bits=192,
                        **more)

        k = stdcell_sg13g2.Kind("dtree", "A block", "deserializes", "deserialize", lambda s: None,
                                netlist=None, simulate=simulate, said=lambda m, s: "%d words" % m["words"],
                                brief=brief, not_in_cells="wires", not_in_layout="coupling",
                                more_runs=dtree_sg13g2._more_runs if extra else None,
                                more_record=dtree_sg13g2._more_record if extra else None,
                                extra_lines=dtree_sg13g2._extra_lines if extra else None)
        return k, made

    def measure(self, jobs, **kw):
        k, made = self.kind(**kw)
        old = os.environ.get("PGRIN_JOBS")
        os.environ["PGRIN_JOBS"] = str(jobs)
        # With several at once the models are compiled first: not here.
        compile_models, ngspice.compile_models = ngspice.compile_models, lambda *a, **k: []
        try:
            said = []
            m = stdcell_sg13g2.measure(k, "sub", "text", LinkSpec(rate=4e9, word=8), "twins", None, said.append, "cells")
        finally:
            ngspice.compile_models = compile_models
            if old is None:
                del os.environ["PGRIN_JOBS"]
            else:
                os.environ["PGRIN_JOBS"] = old
        return m, made, said

    def test_one_at_a_time_it_stops_at_the_first_rate_that_fails(self):
        m, made, said = self.measure(1, top=4.6e9)
        self.assertEqual(made, [(4.0, "typical", ()), (4.5, "typical", ()), (5.0, "typical", ()),
                                (4.0, "slow", ()), (4.0, "fast", ())])
        self.assertEqual([f["ok"] for f in m["faster"]], [True, False])
        self.assertIn("  cells, 4.5 Gb/s, typical corner: deserializes", said)
        self.assertIn("  cells, 5 Gb/s, typical corner: does not deserialize", said)

    def test_several_at_once_give_the_same_record(self):
        one, _, _ = self.measure(1, top=4.6e9, slow_ok=False)
        six, made, _ = self.measure(6, top=4.6e9, slow_ok=False)
        self.assertEqual(one, six)
        # Every run was made, though the record stops at the first faster rate that failed, as
        # the runs one at a time do.
        self.assertIn((6.0, "typical", ()), made)
        self.assertIn((2.0, "fast", ()), made)
        self.assertEqual(len(made), 3 + 4 + 4)
        self.assertEqual([round(x["rate"] / 1e9, 2) for x in six["corners"]["slow"]["slower"]], [3.0, 2.0])
        self.assertEqual([x["ok"] for x in six["corners"]["slow"]["slower"]], [False, True])

    def test_a_block_that_fails_at_the_rate_is_not_tried_faster(self):
        m, made, _ = self.measure(1, top=3e9)
        self.assertFalse(m["at_rate"]["ok"])
        self.assertEqual(m["faster"], [])
        self.assertEqual(m["corners"]["slow"]["slower"], [])
        self.assertEqual(len(made), 3)

    def test_a_run_that_cannot_be_made_is_a_failure_with_its_reason(self):
        def simulate(*a, **k):
            raise ValueError("ngspice wrote no waveform:\nsomething")
        k, _ = self.kind(top=5e9)
        k.simulate = simulate
        m = stdcell_sg13g2.measure(k, "sub", "text", LinkSpec(rate=4e9, word=8), "twins", None, lambda *_: None, "cells")
        self.assertEqual((m["at_rate"]["ok"], m["at_rate"]["failed"]), (False, "ngspice wrote no waveform:"))

    def test_the_deserializer_is_also_tried_with_its_clock_s_edge_everywhere_in_the_bit(self):
        for jobs in (1, 4):
            m, made, said = self.measure(jobs, top=5e9, extra=True)
            self.assertEqual([x["lead"] for x in m["leads"]], list(dtree_sg13g2.LEADS))
            self.assertEqual([x["ok"] for x in m["leads"]], [False] + [True] * 6 + [False])
            self.assertIn("  cells, 4 Gb/s, typical corner, lead 0.25: deserializes", said)

    def record(self, m, layout=None):
        return dict(block="dtree", process="sg13g2", subckt="x_dtree_sg13g2", file="x_dtree_sg13g2.sp",
                    library="sg13g2_stdcell", cells={"sg13g2_dfrbpq_1": 15, "sg13g2_dlhq_1": 7}, area=1.1e-9,
                    measured=m, layout=layout)

    def test_summary_of_a_deserializer(self):
        at = dict(ok=True, words=24, power=1.1e-3, rate=4e9, corner="typical", vdd=1.2, temp=27.0, lead=0.5)
        m = dict(at_rate=at, faster=[dict(at, rate=4.5e9), dict(at, rate=5e9, ok=False)],
                 corners=dict(slow=dict(at, ok=False, corner="slow", slower=[dict(at, rate=3e9, corner="slow")]),
                              fast=dict(at, corner="fast", slower=[])),
                 leads=[dict(at, lead=l, ok=0.1 < l < 0.8) for l in dtree_sg13g2.LEADS])
        design = engine.design_link(LinkSpec(name="x", process="sg13g2", rate=4e9, word=8, des="tree"))
        text = dtree_sg13g2.summary(self.record(m), design)
        self.assertIn("  as cells          at 4 Gb/s it deserializes: 24 words of the bench's bits, each where the one "
                      "before left off", text)
        self.assertIn("  supply            1.1 mW at 1.2 V: 275 fJ a bit", text)
        self.assertIn("  faster            deserializes at 4.5 Gb/s; not at 5 Gb/s", text)
        self.assertIn("  clock's edge      may be from 0.125 to 0.75 of a bit after the bit begins: over 156.2 ps of "
                      "its 250 ps (tried at every eighth of a bit)", text)
        self.assertIn("  slow corner       does not deserialize at 4 Gb/s (ss transistors, 1.08 V, 125 C)", text)
        self.assertIn("                    it does at 3 Gb/s", text)
        self.assertIn("  fast corner       deserializes at 4 Gb/s (ff transistors, 1.32 V, -40 C)", text)
        self.assertIn("  not in that       wires, a clock tree beyond its own buffers, whatever makes its bits and "
                      "its clock", text)
        self.assertIn("  layout            none: `pgrin twin DIR dtree --layout` makes one (OpenROAD, layopt)", text)
        self.assertIn("as cells          not run yet: `pgrin twin DIR dtree` runs it",
                      dtree_sg13g2.summary(self.record(None), design))

    def test_summary_of_a_pattern_generator(self):
        at = dict(ok=True, words=24, bits=190, power=1.9e-3, rate=4e9, corner="typical", vdd=1.2, temp=27.0,
                  eye_width=190e-12, eye_height=1.19)
        m = dict(at_rate=at, faster=[dict(at, rate=6e9, eye_width=100e-12)],
                 corners=dict(slow=dict(at, corner="slow", slower=[]), fast=dict(at, corner="fast", slower=[])))
        design = engine.design_link(LinkSpec(name="x", process="sg13g2", rate=4e9, word=8, ser="tree", pattern=7))
        text = pat_sg13g2.summary(dict(self.record(m), block="pat", subckt="x_pat_sg13g2"), design)
        self.assertIn("  as cells          at 4 Gb/s it sends its pattern: 190 bits, each made of the two before it as "
                      "the pattern makes them, eye 190 ps of 250 ps wide, 1.19 V high", text)
        self.assertIn("  faster            sends its pattern at 6 Gb/s (eye 100 ps of 166.7 ps wide, 1.19 V high); "
                      "nothing faster was tried", text)
        self.assertIn("  slow corner       sends its pattern, eye 190 ps of 250 ps wide, 1.19 V high at 4 Gb/s", text)
        self.assertIn("  layout            none: `pgrin twin DIR pat --layout` makes one", text)

    def test_layouts_are_for_the_twins_of_standard_cells(self):
        self.assertEqual(twin.STANDARD_CELLS, ("tree", "dtree", "pat"))
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        write_all(engine.design_link(LinkSpec(name="x", process="sg13g2", rate=4e9)), tmp)
        with self.assertRaisesRegex(ValueError, "are for the twins of standard cells: tree, dtree, pat"):
            twin.build(tmp, "dint", log=lambda *_: None, run=False)

    def test_a_run_can_be_told_how_many_threads_to_use(self):
        old = os.environ.pop("PGRIN_NGSPICE_THREADS", None)
        try:
            self.assertEqual(ngspice._threads(), "")
            os.environ["PGRIN_NGSPICE_THREADS"] = "2"
            self.assertEqual(ngspice._threads(), "set num_threads=2\n")
            os.environ["PGRIN_NGSPICE_THREADS"] = "many"
            self.assertEqual(ngspice._threads(), "")
        finally:
            os.environ.pop("PGRIN_NGSPICE_THREADS", None)
            if old is not None:
                os.environ["PGRIN_NGSPICE_THREADS"] = old


@unittest.skipUnless(HAVE_PDK and ngspice.available(), "needs PDK_ROOT, ngspice and openvaf-r")
class TestDtreeTwinOnNgspice(unittest.TestCase):
    """The deserializer's tree in cells, run with the PDK's models: a tree
    for words of two bits at 1 Gb/s, fourteen short runs."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        cls.ip = os.path.join(cls.tmp, "hobby")
        cls.design = engine.design_link(LinkSpec(name="hobby", process="sg13g2", rate=1e9, word=2, des="tree"))
        write_all(cls.design, cls.ip)
        cls.said = []
        cls.record = twin.build(cls.ip, "dtree", log=cls.said.append)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_it_deserializes_at_the_rate_and_faster(self):
        m = self.record["measured"]
        a = m["at_rate"]
        self.assertTrue(a["ok"], self.said)
        self.assertGreater(a["words"], 20)
        self.assertAlmostEqual(a["word_clock_bits"], 2.0, delta=0.01)
        self.assertTrue(10e-6 < a["power"] < 400e-6, a["power"])
        self.assertEqual([f["ok"] for f in m["faster"]], [True] * 4)
        self.assertTrue(m["corners"]["slow"]["ok"] and m["corners"]["fast"]["ok"])
        self.assertGreater(m["faster"][-1]["power"], a["power"])

    def test_its_clock_s_edge_may_be_over_most_of_a_bit(self):
        leads = self.record["measured"]["leads"]
        self.assertEqual([x["lead"] for x in leads], list(dtree_sg13g2.LEADS))
        first, last = dtree_sg13g2.window(leads)
        # A bit of 1 ns is long beside a flip-flop's set-up time: all but the edge on the bit's own.
        self.assertLessEqual(first, 0.125)
        self.assertGreaterEqual(last, 0.75)
        self.assertFalse(leads[0]["ok"])

    def test_the_twin_is_written_with_its_record(self):
        path, sub = twin.twin_paths(self.ip, "hobby", "dtree", "sg13g2")
        with open(path) as f:
            self.assertIn(".subckt hobby_dtree_sg13g2 clk d wclk w0 w1 vdd vss", f.read())
        with open(os.path.join(self.ip, "twins", sub + ".json")) as f:
            self.assertEqual(json.load(f)["measured"]["at_rate"]["ok"], True)
        text = dtree_sg13g2.summary(self.record, self.design)
        self.assertIn("as cells          at 1 Gb/s it deserializes:", text)
        self.assertIn("clock's edge      may be from", text)

    def test_a_shift_register_has_no_tree_to_twin(self):
        ip = os.path.join(self.tmp, "shift")
        write_all(engine.design_link(LinkSpec(name="shift", process="sg13g2", rate=1e9, word=2)), ip)
        with self.assertRaises(ValueError):
            twin.build(ip, "dtree", log=lambda *_: None)


@unittest.skipUnless(HAVE_PDK and ngspice.available(), "needs PDK_ROOT, ngspice and openvaf-r")
class TestPatTwinOnNgspice(unittest.TestCase):
    """The pattern generator and its tree in cells, run with the PDK's
    models: words of two bits at 1 Gb/s, seven short runs."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        cls.ip = os.path.join(cls.tmp, "lanner")
        cls.design = engine.design_link(LinkSpec(name="lanner", process="sg13g2", rate=1e9, word=2, ser="tree",
                                                 pattern=7))
        write_all(cls.design, cls.ip)
        cls.said = []
        cls.record = twin.build(cls.ip, "pat", log=cls.said.append)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_it_sends_its_pattern_at_the_rate_and_faster(self):
        m = self.record["measured"]
        a = m["at_rate"]
        self.assertTrue(a["ok"], self.said)
        self.assertGreater(a["bits"], 40)
        self.assertGreater(a["eye_width"], 0.85e-9)
        self.assertAlmostEqual(a["word_clock_bits"], 2.0, delta=0.01)
        self.assertTrue(20e-6 < a["power"] < 600e-6, a["power"])
        self.assertEqual([f["ok"] for f in m["faster"]], [True] * 4)
        self.assertTrue(m["corners"]["slow"]["ok"] and m["corners"]["fast"]["ok"])

    def test_the_twin_is_written_with_its_record(self):
        path, sub = twin.twin_paths(self.ip, "lanner", "pat", "sg13g2")
        with open(path) as f:
            self.assertIn(".subckt lanner_pat_sg13g2 clk rstb wclk d vdd vss", f.read())
        # Seven flip-flops hold the pattern, with those of the tree.
        self.assertEqual(self.record["cells"][stdcell_sg13g2.FF], 2 + 7)
        text = pat_sg13g2.summary(self.record, self.design)
        self.assertIn("as cells          at 1 Gb/s it sends its pattern:", text)
        self.assertIn("slow corner       sends its pattern", text)


@unittest.skipUnless(HAVE_LAYOUT, "needs PDK_ROOT, openroad and layopt (PGRIN_LAYOPT)")
class TestDtreeAndPatLayout(unittest.TestCase):
    """The deserializer's tree and the pattern generator placed and routed,
    and the circuits extracted from the layouts: words of four bits."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        cls.ip = os.path.join(cls.tmp, "saker")
        cls.design = engine.design_link(LinkSpec(name="saker", process="sg13g2", rate=2e9, word=4, ser="tree",
                                                 des="tree", pattern=7))
        write_all(cls.design, cls.ip)
        cls.said = []
        cls.records = {b: twin.build(cls.ip, b, log=cls.said.append, layout=True, run=False) for b in ("dtree", "pat")}
        cls.twins = os.path.join(cls.ip, "twins")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def deck(self, block):
        with open(os.path.join(self.twins, "saker_%s_sg13g2_layout.sp" % block)) as f:
            return f.read()

    def test_they_are_placed_and_routed_and_what_is_extracted_is_their_netlists(self):
        for block, record in self.records.items():
            lay = record["layout"]
            self.assertEqual(lay["place_and_route"]["violations"], 0, self.said)
            self.assertTrue(lay["extracted"]["matches"], block)
            self.assertEqual(lay["extracted"]["transistors"], lay["extracted"]["reference"])
            self.assertTrue(20e-6 < lay["place_and_route"]["die"][0] < 60e-6, lay["place_and_route"]["die"])

    def test_the_extracted_circuits_have_the_twins_ports_and_say_what_they_are(self):
        self.assertIn(".subckt saker_dtree_sg13g2_layout clk d wclk w0 w1 w2 w3 vdd vss", self.deck("dtree"))
        self.assertTrue(self.deck("dtree").startswith("* The deserializer's tree as extracted from its layout"))
        self.assertIn(".subckt saker_pat_sg13g2_layout clk rstb wclk d vdd vss", self.deck("pat"))
        self.assertTrue(self.deck("pat").startswith(
            "* The pattern generator and the serializer's tree as extracted from its layout"))

    @unittest.skipUnless(shutil.which("klayout"), "klayout not on PATH")
    def test_the_layouts_meet_the_design_rules(self):
        for block, record in self.records.items():
            self.assertIs(record["layout"]["stream"]["drc_clean"], True, block)

    def test_summaries(self):
        text = dtree_sg13g2.summary(self.records["dtree"], self.design)
        self.assertIn("routed with no violations", text)
        self.assertIn("from the layout   not run yet: `pgrin twin DIR dtree` runs it", text)
        self.assertIn("from the layout   not run yet: `pgrin twin DIR pat` runs it",
                      pat_sg13g2.summary(self.records["pat"], self.design))

    @unittest.skipUnless(ngspice.available(), "ngspice or openvaf-r not found")
    def test_the_extracted_deserializer_deserializes(self):
        m = dtree_sg13g2.simulate("saker_dtree_sg13g2_layout", self.deck("dtree"), 4, 2e9, self.twins)
        self.assertTrue(m["ok"], m)
        self.assertGreater(m["words"], 20)
        self.assertTrue(100e-6 < m["power"] < 1.5e-3, m["power"])

    @unittest.skipUnless(ngspice.available(), "ngspice or openvaf-r not found")
    def test_the_extracted_pattern_generator_sends_its_pattern(self):
        m = pat_sg13g2.simulate("saker_pat_sg13g2_layout", self.deck("pat"), 4, 7, 2e9, self.twins)
        self.assertTrue(m["ok"], m)
        self.assertGreater(m["bits"], 60)
        self.assertGreater(m["eye_width"], 0.38e-9)


if __name__ == "__main__":
    unittest.main()
