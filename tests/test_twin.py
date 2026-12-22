# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Transistor twins: the PDK reader, the twin's netlist, and the twin in the link.

The PDK tests need $PDK_ROOT (the directory that holds ihp-sg13g2); the
simulations also need vamos.  Sizing and characterizing a twin takes about
half a minute, the link with four twins about two.
"""

import math
import os
import re
import shutil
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
from peregrine.twin import bench, dint_sg13g2, ngspice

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


if __name__ == "__main__":
    unittest.main()
