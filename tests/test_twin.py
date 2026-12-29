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
from unittest import mock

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
from peregrine.twin import (bench, cmp_sg13g2, dint_sg13g2, drv_sg13g2, dtree_sg13g2, ngspice, pat_sg13g2, pdk_lvs, rows,
                            stdcell_sg13g2, tree_layout, tree_sg13g2)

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
        # beside each small device one that does nothing, as every copy of a large one has a neighbour
        self.assertIn("xa0 ta ta ta vdd sg13_lv_pmos w=1e-06 l=1.3e-07 ng=1 m=1", net)
        self.assertIn("xb0 tb tb tb vdd sg13_lv_pmos w=1e-06 l=1.3e-07 ng=1 m=1", net)
        # the two loads are in the same ratio, each so many pieces of the PDK's resistor as a row has room for
        rs = float(re.search(r"^rs s 0 (\S+)$", net, re.M).group(1))
        rb = float(re.search(r"^rb b 0 (\S+)$", net, re.M).group(1))
        self.assertAlmostEqual(rs / rb, dint_sg13g2.RATIO, places=4)
        self.assertAlmostEqual(rs, 2 * rows.rppd_value(0.5e-6, 1.55e-6), places=2)
        # the second pair's wells are on the supply too
        self.assertIn("xo1 q b to vdd sg13_lv_pmos", net)
        self.assertIn("xo2 0 s to vdd sg13_lv_pmos", net)
        # the second pair has its own bias branch
        self.assertIn("xmto to vbq vdd", net)
        self.assertNotIn("xmto to vbp", net)

    def test_its_transistors_are_as_wide_as_their_fingers_in_a_row(self):
        t = {x[0]: x for x in dint_sg13g2.transistors(dict(units=1, c_int=10e-15, w_rst=5.574e-6))}
        # a mirror's fingers are alike: the squarer's branch and its tails 8 of 1 um each; the second
        # pair's branch 5 of 0.8 um and its tail 4
        self.assertEqual({t[k][5:8] for k in ("mb1", "mta", "mtb")}, {(8, 1000, 500)})
        self.assertEqual((t["mb2"][5:8], t["mto"][5:8]), ((5, 800, 500), (4, 800, 500)))
        # the reset switch in as many fingers as its strip asks for: its width is what they come to
        self.assertEqual(t["rs"][5:7], (8, 695))
        self.assertIn("xrs out rst 0 0 sg13_lv_nmos w=5.56e-06 l=1.3e-07 ng=8 m=1",
                      dint_sg13g2.netlist("x", dict(units=1, c_int=10e-15, w_rst=5.574e-6), dialect="ngspice"))
        # the second pair's other output goes to ground
        self.assertEqual(t["o2"][2:5], ("vss", "s", "to"))

    def test_a_size_from_a_layout_says_what_the_layout_has(self):
        size = dict(units=1, c_int=5e-15, w_rst=5.574e-6, pieces=3, pair=2, c_b=55e-15,
                    wiring=dict(s=3e-15, b=12e-15, out=4e-15), load=12.5e-15)
        net = dint_sg13g2.netlist("x", size, dialect="ngspice")
        r = dint_sg13g2.passives(size)
        # loads of three pieces a unit; the capacitors as they are drawn
        self.assertAlmostEqual(float(re.search(r"^rs s 0 (\S+)$", net, re.M).group(1)), 3 * rows.rppd_value(0.5e-6, 1.55e-6), places=2)
        self.assertEqual((r["pieces"], r["cb"][:2]), (3, rows.mim_size(55e-15)))
        self.assertIn("cb b 0 %.6g" % r["cb"][2], net)
        self.assertIn("cint out 0 %.6g" % r["cint"][2], net)
        # the second pair and its tail twice a unit's
        self.assertIn("xmto to vbq vdd vdd sg13_lv_pmos w=6.4e-06 l=5e-07 ng=8 m=1", net)
        self.assertIn("xo1 q b to vdd sg13_lv_pmos w=8e-06 l=1.3e-07 ng=8 m=1", net)
        # each net's wiring, and what it was drawn to drive
        for line in ("cw_s s 0 3e-15", "cw_b b 0 1.2e-14", "cw_out out 0 4e-15", "cload out 0 1.25e-14"):
            self.assertIn(line, net)
        bare = dint_sg13g2.netlist("x", dict(units=1, c_int=5e-15, w_rst=5.574e-6), dialect="ngspice")
        self.assertNotIn("cw_", bare)
        self.assertNotIn("cload", bare)
        # the devices drawn one by one are the same
        devs = {d["name"]: d for d in dint_sg13g2.devices("x", size)}
        self.assertEqual((devs["rs"]["count"], devs["rb"]["count"]), (3, 24))

    def test_the_capacitor_is_the_smaller_by_what_the_integrator_drives(self):
        from unittest import mock
        d = engine.design_link(LinkSpec(name="tk", process="sg13g2", rate=4e9, hold_ticks=4))
        k = d.blocks["dint"]["k_int"]
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)

        def gain(design, twins_dir, sub):
            # a circuit of 100 uA/V2 with 9 fF of its own, on the capacitor its file has
            with open(os.path.join(twins_dir, sub + ".sp")) as f:
                c = float(re.search(r"^cint out 0 (\S+)$", f.read(), re.M).group(1))
            return 100e-6 / (c + 9e-15), 0.0

        with mock.patch.object(dint_sg13g2, "_gain", gain), mock.patch.object(sg13g2, "Cards", lambda *a, **kw: None), \
                mock.patch.object(dint_sg13g2, "netlist", lambda sub, size, **kw: "cint out 0 %.6g\n" % dint_sg13g2.passives(size)["cint"][2]):
            size, gm2, c_par = dint_sg13g2.size_twin(d, tmp, "x", log=lambda *a: None)
            self.assertAlmostEqual(gm2, 100e-6, delta=1e-9)
            self.assertAlmostEqual(c_par, 9e-15, delta=1e-18)
            self.assertAlmostEqual(size["c_int"], 100e-6 / k - 9e-15, delta=1e-18)
            self.assertNotIn("load", size)
            # with something on its output it has that much less of its own
            said = []
            less, _, _ = dint_sg13g2.size_twin(d, tmp, "x", log=said.append, given=dict(load=5e-15, pieces=3))
            self.assertAlmostEqual(less["c_int"], size["c_int"] - 5e-15, delta=1e-18)
            self.assertEqual((less["load"], less["pieces"]), (5e-15, 3))
            # more than there is: the least capacitor, and it says what gain that leaves
            most, _, _ = dint_sg13g2.size_twin(d, tmp, "x", log=said.append, given=dict(load=30e-15))
            self.assertEqual(most["c_int"], dint_sg13g2.C_MIN)
            self.assertTrue(any("of the behavioral gain" in line for line in said))

    def test_a_layout_is_made_again_until_its_capacitors_are_those_it_asks_for(self):
        from unittest import mock
        d = engine.design_link(LinkSpec(name="tk", process="sg13g2", rate=4e9, hold_ticks=4))
        k = d.blocks["dint"]["k_int"]
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        made = []

        def layout(twins_dir, sub, size, pdk_root=None, log=print):
            made.append(dict(size))
            with open(os.path.join(twins_dir, "x_layout.sp"), "w") as f:
                f.write("* a layout\n")
            wires = {n: 2e-15 for n in dint_sg13g2.WIRED}
            wires.update(s=3e-15, b=12e-15)
            return dict(file="x_layout.sp", extracted=dict(matches=True, passives_match=True, wiring_of=wires))

        def sized(design, twins_dir, sub, log=print, pdk_root=None, given=None):
            # 60 uA/V2 for each piece of resistor and each multiple of the second pair; 15 fF of its own
            gm2 = 30e-6 * given["pieces"] * given["pair"]
            c = max(dint_sg13g2.C_MIN, gm2 / k - 15e-15 - given["load"])
            return dict(given, units=1, c_int=c, w_rst=5e-6), gm2, 15e-15

        with mock.patch.multiple(dint_sg13g2, layout=layout, size_twin=sized, netlist=lambda *a, **kw: ""), \
                mock.patch.object(sg13g2, "Cards", lambda *a, **kw: None):
            size, gm2, c_par, record, deck = dint_sg13g2.size_on_layout(
                d, tmp, "x", dict(units=1, c_int=10e-15, w_rst=5e-6), 12e-15, log=lambda *a: None)
        # the first layout: the capacitor the smaller by what the comparators put there, the other as a unit has it
        self.assertAlmostEqual(made[0]["c_int"], dint_sg13g2.C_MIN, delta=1e-18)
        self.assertIsNone(made[0].get("c_b"))
        # too little gain with the least capacitor: the second pair is made larger, until there is room
        self.assertEqual([m.get("pair", 1) for m in made][:3], [1, 2, 3])
        self.assertEqual(size["pair"], made[-1]["pair"])
        self.assertGreaterEqual(gm2 / (dint_sg13g2.C_MIN + c_par + 12e-15) / k, dint_sg13g2.LAYOUT_GAIN)
        # the capacitor on the larger load makes up what the wiring is out of the loads' ratio
        self.assertAlmostEqual(size["c_b"], dint_sg13g2.UNIT_CB + 8 * 3e-15 - 12e-15, delta=1e-18)
        # the last layout was drawn with the capacitors the twin now has, and the twin has its wiring
        self.assertAlmostEqual(made[-1]["c_int"], size["c_int"], delta=dint_sg13g2.LAYOUT_NEAR)
        self.assertAlmostEqual(made[-1]["c_b"], size["c_b"], delta=dint_sg13g2.LAYOUT_NEAR)
        self.assertEqual((size["wiring"]["s"], size["load"]), (3e-15, 12e-15))
        self.assertLessEqual(record["near"], dint_sg13g2.LAYOUT_NEAR)
        self.assertEqual(deck, "* a layout\n")
        # a layout whose devices are not the twin's is refused
        bad = lambda *a, **kw: dict(file="x_layout.sp", extracted=dict(matches=True, passives_match=False, wiring_of={}))
        with mock.patch.multiple(dint_sg13g2, layout=bad, size_twin=sized):
            with self.assertRaisesRegex(ValueError, "resistors and capacitors are not the twin's"):
                dint_sg13g2.size_on_layout(d, tmp, "x", dict(units=1, c_int=10e-15, w_rst=5e-6), 0.0, log=lambda *a: None)

    def test_what_the_comparators_put_on_an_integrator_is_read_from_their_record(self):
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        self.assertEqual(dint_sg13g2.comparators_load(tmp, "x"), 0.0)
        rec = dict(measured=dict(lane=dict(c_load=5.9e-15)), layout=None)
        path = os.path.join(tmp, "x_cmp_sg13g2.json")
        with open(path, "w") as f:
            json.dump(rec, f)
        self.assertEqual(dint_sg13g2.comparators_load(tmp, "x"), 5.9e-15)
        # their layout's, with the wires to them, where they have one
        rec["layout"] = dict(measured=dict(lane=dict(c_load=12.5e-15)))
        with open(path, "w") as f:
            json.dump(rec, f)
        self.assertEqual(dint_sg13g2.comparators_load(tmp, "x"), 12.5e-15)

    def test_the_circuit_from_a_layout_takes_the_twins_place_on_ngspice(self):
        size = dict(units=1, c_int=5e-15, w_rst=5.574e-6)
        deck = "* extracted\n.subckt x_layout inp tpl en rst out\nvdd vdd 0 1.2\n.ends\n"
        text = dint_sg13g2.circuit("dint", size, deck, load=12e-15)
        # under the name asked for, with the PDK's resistors and capacitors, and what it drives on its output
        self.assertTrue(text.startswith(".lib cornerRES.lib res_typ\n.lib cornerCAP.lib cap_typ\n"))
        self.assertIn(".subckt dint inp tpl en rst out\n", text)
        self.assertIn("cload out vss 1.2e-14\n.ends", text)
        self.assertNotIn("cload", dint_sg13g2.circuit("dint", size, deck))
        self.assertEqual(dint_sg13g2.circuit("dint", size), dint_sg13g2.netlist("dint", size, dialect="ngspice"))
        with self.assertRaisesRegex(ValueError, "not the difference integrator's"):
            dint_sg13g2.circuit("dint", size, ".subckt x a b\n.ends\n")

    def test_twin_needs_a_process(self):
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        write_all(engine.design_link(LinkSpec(name="np")), tmp)
        with self.assertRaisesRegex(ValueError, "without a process"):
            twin.build(tmp, "dint")
        with self.assertRaisesRegex(ValueError, "no twin generator"):
            twin.build(tmp, "chan")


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
        # Nine unit resistors of two pieces each: one unit, and eight side by side for an eighth of it.
        self.assertEqual(sum(d["count"] for d in devs if d["kind"] == "resistors"), 2 * (1 + dint_sg13g2.RATIO))
        caps = {d["name"]: float(d["params"]["C"][:-1]) for d in devs if d["kind"] == "capacitors"}
        self.assertAlmostEqual(caps["cb"], 40.0, delta=0.05)
        self.assertAlmostEqual(caps["cint"], 15.0, delta=0.05)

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

    def test_a_transistor_s_errors_are_drawn_as_the_pdk_draws_them(self):
        # the figures are the PDK's
        models = os.path.join(sg13g2.pdk_root(), sg13g2.PDK, "libs.tech", "ngspice", "models")
        with open(os.path.join(models, "sg13g2_moslv_mismatch.lib")) as f:
            got = {k: float(v) for k, v in re.findall(r"^\.param\s+(\w+)\s*=\s*([-+.\deE]+)", f.read(), re.M)}
        for kind in "np":
            self.assertEqual(sg13g2.MOS_MM[kind], tuple(got["sg13g2_lv_%smos_%s_mm" % (kind, k)]
                                                        for k in ("delvto", "factuo", "dw", "dl")))
        # and so is how they go with the size: its wrapper has the threshold's and the gain's over the
        # root of the gate's area in square microns, and the width's and the length's as they are
        with open(os.path.join(models, "sg13g2_moslv_mod_mismatch.lib")) as f:
            text = f.read()
        self.assertIn("delvto='agauss(0, sg13g2_lv_nmos_delvto_mm/sqrt(m*l*w*1e12), (mm_ok != 1 ? 0 : 1))'", text)
        self.assertIn("factuo='agauss(1, sg13g2_lv_pmos_factuo_mm/sqrt(m*l*w*1e12), (mm_ok != 1 ? 0 : 1))'", text)
        self.assertIn("w='agauss(w, sg13g2_lv_nmos_dw_mm, (mm_ok != 1 ? 0 : 1))'", text)
        self.assertIn("l='agauss(l, sg13g2_lv_pmos_dl_mm, (mm_ok != 1 ? 0 : 1))'", text)
        # a switch of the least size: 28 mV of threshold, 3.6% of gain, 4 nm and 2 nm
        e = np.array([sg13g2.mos_errors("n", 0.15e-6, 0.13e-6, 7, "t%d" % k) for k in range(4000)])
        want = (4e-9, 2e-9, 3.9e-3 / (0.15 * 0.13) ** 0.5, 5e-3 / (0.15 * 0.13) ** 0.5)
        for k in range(4):
            self.assertAlmostEqual(e[:, k].std() / want[k], 1.0, delta=0.05)
            self.assertAlmostEqual(e[:, k].mean(), 1.0 if k == 3 else 0.0, delta=0.06 * want[k])
        self.assertAlmostEqual(want[2], 0.0279, places=4)
        # a device of 4 um by 0.5 um, PMOS: 1.6 mV
        e = np.array([sg13g2.mos_errors("p", 4e-6, 0.5e-6, 7, "t%d" % k)[2] for k in range(4000)])
        self.assertAlmostEqual(e.std(), 2.2e-3 / 2.0 ** 0.5, delta=0.1e-3)
        # a part's errors are its own for the seed, whatever else is drawn and in whatever order
        a = sg13g2.mos_errors("n", 1e-6, 0.13e-6, 1001, "sync.m1pa")
        self.assertEqual(a, sg13g2.mos_errors("n", 1e-6, 0.13e-6, 1001, "sync.m1pa"))
        self.assertNotEqual(a, sg13g2.mos_errors("n", 1e-6, 0.13e-6, 1002, "sync.m1pa"))
        self.assertNotEqual(a, sg13g2.mos_errors("n", 1e-6, 0.13e-6, 1001, "sync.m2pa"))
        self.assertNotEqual(a, sg13g2.mos_errors("n", 1e-6, 0.13e-6, 1001, "pred.m1pa"))

    def test_a_transistor_with_its_errors_given(self):
        own = (4e-9, -2e-9, 0.0125, 0.97)
        # for ngspice: the wrapper that takes them, the geometry as it was drawn
        self.assertEqual(sg13g2.mos_line("a", "d", "g", "s", "b", "sg13_lv_nmos", 2e-6, 0.13e-6, 2),
                         "xa d g s b sg13_lv_nmos w=2e-06 l=1.3e-07 ng=2 m=1")
        self.assertEqual(sg13g2.mos_line("a", "d", "g", "s", "b", "sg13_lv_pmos", 2e-6, 0.13e-6, 2, own=own),
                         "xa d g s b pg_lv_pmos w=2e-06 l=1.3e-07 ng=2 m=1 own_w=4e-09 own_l=-2e-09 own_vt=0.0125 own_uo=0.97")
        cards = sg13g2.Cards()
        self.assertEqual(cards.mos("a", "d", "g", "s", "b", "sg13_lv_pmos", 2e-6, 0.13e-6, 2, dialect="ngspice", own=own),
                         sg13g2.mos_line("a", "d", "g", "s", "b", "sg13_lv_pmos", 2e-6, 0.13e-6, 2, own=own))
        # for VACASK: the card and the junctions of the geometry as drawn, as in the PDK's wrapper; the
        # width and the length it has, the threshold's shift and the gain's factor on the instance
        plain = cards.mos("a", "d", "g", "s", "b", "sg13_lv_pmos", 2e-6, 0.13e-6, 2).split()
        mine = cards.mos("a", "d", "g", "s", "b", "sg13_lv_pmos", 2e-6, 0.13e-6, 2, own=own).split()
        self.assertEqual(mine[:6], plain[:6])
        self.assertEqual(plain[6:8], ["w=2e-06", "l=1.3e-07"])
        self.assertEqual(mine[6:8], ["w=2.004e-06", "l=1.28e-07"])
        self.assertEqual(mine[8:len(plain)], plain[8:])
        self.assertEqual(mine[len(plain):], ["delvto=0.0125", "factuo=0.97"])
        self.assertEqual(cards.text().count(".model "), 1)

    def test_the_wrappers_that_are_given_the_errors_are_the_pdk_s_but_for_them(self):
        text = sg13g2.own_wrappers()
        self.assertEqual(re.findall(r"^\.subckt (\S+) d g s b$", text, re.M), ["pg_lv_nmos", "pg_lv_pmos"])
        self.assertNotIn("agauss", text)
        self.assertEqual(text.count("own_w=0 own_l=0 own_vt=0 own_uo=1 "), 2)
        with open(os.path.join(sg13g2.pdk_root(), sg13g2.PDK, "libs.tech", "ngspice", "models",
                               "sg13g2_moslv_mod_mismatch.lib")) as f:
            pdk = f.read()
        pdk = pdk[pdk.index(".subckt sg13_lv_nmos"):pdk.index(".subckt nmoscl_2")]
        # every line of them is the PDK's, but the subckts' names, the four parameters and the four expressions
        theirs = set(pdk.splitlines())
        new = [l for l in text.splitlines() if l not in theirs]
        self.assertEqual(sorted(set(l.strip() for l in new)), sorted([
            ".subckt pg_lv_nmos d g s b", ".subckt pg_lv_pmos d g s b",
            "+ own_w=0 own_l=0 own_vt=0 own_uo=1 w=0.35u l=0.34u ng=1 m=1 mm_ok=1 as=0 ad=0 pd=0 ps=0 trise=0 z1=0.34e-6 "
            "z2=0.38e-6 wmin=0.15e-6 rfmode=0 pre_layout=1",
            "+ own_w=0 own_l=0 own_vt=0 own_uo=1 w=0.35u l=0.28u ng=1 m=1 mm_ok=1 as=0 ad=0 pd=0 ps=0 trise=0 z1=0.34e-6 "
            "z2=0.38e-6 wmin=0.15e-6 rfmode=0 pre_layout=1",
            "+ w='w+own_w'", "+ l='l+own_l'", "+ delvto='own_vt'", "+ factuo='own_uo'"]))
        # (and those two lines of parameters are the PDK's with the four ahead)
        for l in new:
            if l.startswith("+ own_w=0"):
                self.assertIn("+ " + l[len("+ own_w=0 own_l=0 own_vt=0 own_uo=1 "):], theirs)
        self.assertEqual(text.count("delvto='own_vt'"), 12)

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


    def test_transistors_with_errors_given_are_the_same_on_both(self):
        # The same errors given to the PDK's wrappers on ngspice and, on the instance, to pgrin's
        # cards on VACASK: a current into a resistor, and for the NMOS a switch opening onto 26 fF.
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        va = os.path.join(tmp, "psp103_sg13g2.va")
        with open(va, "w") as f:
            f.write(sg13g2.psp_single_file())
        # (kind, w, l, fingers, its errors: width, length, threshold, gain)
        cases = [("n", 0.15e-6, 0.13e-6, 1, None), ("n", 0.15e-6, 0.13e-6, 1, (4e-9, -2e-9, 0.02, 0.97)),
                 ("n", 0.15e-6, 0.13e-6, 1, (-6e-9, 3e-9, -0.03, 1.04)), ("n", 2e-6, 0.5e-6, 2, (5e-9, 2e-9, 0.004, 1.01)),
                 ("p", 2e-6, 0.5e-6, 2, None), ("p", 2e-6, 0.5e-6, 2, (-4e-9, 2e-9, -0.003, 0.99))]
        cards = sg13g2.Cards()

        def body(dialect):
            lines = ["vg g0 0 pwl(0 1.2 200p 1.2 203.9p 0)", "rg g0 g 20", "vdd vdd 0 1.2", "vb b 0 0.7", "vpb pb 0 0.5"]
            for k, (kind, w, l, ng, own) in enumerate(cases):
                card = "sg13_lv_%smos" % kind
                if kind == "n":
                    lines += [cards.mos("s%d" % k, "o%d" % k, "g", "0", "0", card, w, l, ng, 1, dialect, own=own),
                              "c%d o%d 0 26f" % (k, k), "rl%d o%d 0 1e12" % (k, k),
                              cards.mos("i%d" % k, "i%d" % k, "b", "0", "0", card, w, l, ng, 1, dialect, own=own),
                              "ri%d vdd i%d 20k" % (k, k)]
                else:
                    lines += [cards.mos("i%d" % k, "i%d" % k, "pb", "vdd", "vdd", card, w, l, ng, 1, dialect, own=own),
                              "ri%d i%d 0 20k" % (k, k)]
            return "\n".join(lines)

        nodes = ["o%d" % k for k, c in enumerate(cases) if c[0] == "n"] + ["i%d" % k for k in range(len(cases))]
        t, ws = ngspice.waves(body("ngspice"), ["v(%s)" % n for n in nodes], 0.2e-12, 400e-12, os.path.join(tmp, "osdi"))
        ref = {n: float(w[-1]) for n, w in zip(nodes, ws)}
        vamos_body = body("vamos")
        cells = ("* errors given\n%s\n.subckt inj en flag\ne1 flag 0 en 0 1\n%s\n.ends\n"
                 ".temp 27\n.tran 0.2p 400p\n.end\n" % (cards.text(va), vamos_body))
        tb = ("`timescale 1fs/1fs\nmodule tb;\n  reg en = 0; wire flag;\n  inj u1 (.en(en), .flag(flag));\n"
              "  initial #399000 $finish;\nendmodule\n")
        waves = bench.run({"cells.sp": cells, "tb.v": tb,
                           "vcsAD.init": "choose xa cells.sp -o blk;\nd2a hiv=1.2 lov=0 node=*;\n"}, "tb", "blk")
        for n in nodes:
            got, k = waves.at(":" + n, 398e-12), int(n[1:])
            if n[0] == "i":
                # a current: to five figures
                self.assertAlmostEqual(got / ref[n], 1.0, delta=1e-5, msg="%s: %g against %g" % (cases[k], got, ref[n]))
            else:
                # what a switch leaves: as without errors, within a hundredth
                self.assertLess(ref[n], -0.003)
                self.assertAlmostEqual(got / ref[n], 1.0, delta=0.01, msg="%s: %g against %g" % (cases[k], got, ref[n]))
        # and the errors do something: the same device with them gives another current
        self.assertGreater(abs(ref["i1"] / ref["i0"] - 1.0), 0.03)
        self.assertGreater(abs(ref["i2"] / ref["i0"] - 1.0), 0.05)
        self.assertGreater(abs(ref["i5"] / ref["i4"] - 1.0), 0.001)


class TestNgspiceDeck(unittest.TestCase):
    """What a deck for ngspice is given, with ngspice itself stood in for."""

    def deck(self, has, **kw):
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        os.makedirs(os.path.join(tmp, sg13g2.PDK, "libs.tech"))
        seen = {}

        class Ran:
            pid = 0

            def __init__(self, argv, cwd=None, **_):
                with open(os.path.join(cwd, "deck.cir")) as f:
                    seen["deck"] = f.read()
                with open(os.path.join(cwd, "w.txt"), "w") as f:
                    f.write("0 0\n1e-9 1\n")

            def communicate(self, timeout=None):
                return "", None

        with mock.patch.object(ngspice, "compile_models", lambda *a: []), \
                mock.patch.object(ngspice, "has_klu", lambda: has), \
                mock.patch.object(ngspice.subprocess, "Popen", Ran):
            got = ngspice.batch("r1 a 0 1k", "tran 1e-12 1e-9\nwrdata w.txt v(a)\n", tmp, tmp, **kw)
        self.assertEqual(got["w"].shape, (2, 2))
        return seen["deck"]

    def test_a_large_circuit_is_solved_with_klu_where_ngspice_has_it(self):
        self.assertIn("\n.options klu\n", self.deck(True, large=True))
        # the option is ahead of the circuit
        text = self.deck(True, large=True)
        self.assertLess(text.index(".options klu"), text.index("r1 a 0 1k"))
        self.assertNotIn("klu", self.deck(False, large=True))
        # a small one is left to ngspice's own solver: its runs are what they were
        self.assertNotIn("klu", self.deck(True))

    def test_a_run_for_waveforms_with_errors_drawn_is_given_its_seed(self):
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        os.makedirs(os.path.join(tmp, sg13g2.PDK, "libs.tech"))
        seen = {}

        class Ran:
            pid = 0

            def __init__(self, argv, cwd=None, **_):
                for name in ("deck.cir", "run.sp"):
                    with open(os.path.join(cwd, name)) as f:
                        seen[name] = f.read()
                with open(os.path.join(cwd, "out.txt"), "w") as f:
                    f.write("".join("%g %g\n" % (k * 1e-10, k) for k in range(11)))

            def communicate(self, timeout=None):
                return "", None

        with mock.patch.object(ngspice, "compile_models", lambda *a: []), \
                mock.patch.object(ngspice.subprocess, "Popen", Ran):
            t, (v,) = ngspice.waves("r1 a 0 1k", ["v(a)"], 1e-12, 1e-9, tmp, tmp, corner="mos_ff_mismatch", seed=1007)
            self.assertEqual((len(t), v[-1]), (11, 10.0))
            self.assertIn(".lib cornerMOSlv.lib mos_ff_mismatch\n", seen["deck.cir"])
            # (the command, ahead of the circuit: the errors are drawn as it is read)
            self.assertIn("\nsetseed 1007\n", seen["run.sp"])
            self.assertLess(seen["run.sp"].index("setseed"), seen["run.sp"].index("source deck.cir"))
            ngspice.waves("r1 a 0 1k", ["v(a)"], 1e-12, 1e-9, tmp, tmp)
            self.assertNotIn("setseed", seen["run.sp"])
            self.assertIn(".lib cornerMOSlv.lib mos_tt\n", seen["deck.cir"])

    def test_a_deck_with_transistors_whose_errors_are_given_has_the_wrappers_that_take_them(self):
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        os.makedirs(os.path.join(tmp, sg13g2.PDK, "libs.tech"))
        seen = {}

        class Ran:
            pid = 0

            def __init__(self, argv, cwd=None, **_):
                with open(os.path.join(cwd, "deck.cir")) as f:
                    seen["deck"] = f.read()
                with open(os.path.join(cwd, "out.txt"), "w") as f:
                    f.write("".join("%g %g\n" % (k * 1e-10, k) for k in range(11)))

            def communicate(self, timeout=None):
                return "", None

        line = sg13g2.mos_line("m1", "a", "g", "0", "0", "sg13_lv_nmos", 1e-6, 0.13e-6, own=(1e-9, 0.0, 0.003, 1.01))
        with mock.patch.object(ngspice, "compile_models", lambda *a: []), \
                mock.patch.object(ngspice.subprocess, "Popen", Ran), \
                mock.patch.object(sg13g2, "own_wrappers", lambda root=None: ".subckt pg_lv_nmos d g s b\n.ends"):
            ngspice.waves("r1 a 0 1k\n" + line, ["v(a)"], 1e-12, 1e-9, tmp, tmp, corner="mos_ss")
            # at the corner asked for, ahead of the circuit
            self.assertIn(".lib cornerMOSlv.lib mos_ss\n", seen["deck"])
            self.assertEqual(seen["deck"].count(".subckt pg_lv_nmos d g s b"), 1)
            self.assertLess(seen["deck"].index(".subckt pg_lv_nmos"), seen["deck"].index("r1 a 0 1k"))
            ngspice.waves("r1 a 0 1k\n" + sg13g2.mos_line("m1", "a", "g", "0", "0", "sg13_lv_nmos", 1e-6, 0.13e-6),
                          ["v(a)"], 1e-12, 1e-9, tmp, tmp)
            self.assertNotIn("pg_lv_nmos", seen["deck"])

    def test_whether_ngspice_has_klu_is_read_from_its_version(self):
        said = lambda text: mock.patch.object(
            ngspice.subprocess, "run", lambda *a, **kw: mock.Mock(stdout=text))
        with mock.patch.object(ngspice.shutil, "which", lambda name: "/x/" + name):
            with mock.patch.dict(ngspice._KLU, clear=True), said("** ngspice-45\n** Compiled with KLU Direct Linear Solver\n"):
                self.assertTrue(ngspice.has_klu())
            with mock.patch.dict(ngspice._KLU, clear=True), said("** ngspice-38\n"):
                self.assertFalse(ngspice.has_klu())
        # no ngspice at all: not a crash
        with mock.patch.object(ngspice.shutil, "which", lambda name: None), mock.patch.dict(ngspice._KLU, clear=True):
            self.assertFalse(ngspice.has_klu())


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

    @unittest.skipIf(pdk_lvs.available(), "the PDK's LVS cannot be run here: %s" % pdk_lvs.available())
    def test_the_pdks_own_lvs_finds_the_twin(self):
        o = self.record["layout"]["stream"]
        self.assertIs(o["lvs_clean"], True, o["lvs_note"])

    def test_summary_and_a_later_build_keep_the_layout(self):
        text = tree_sg13g2.summary(self.record, self.design)
        self.assertIn("  layout            ", text)
        self.assertIn("routed with no violations", text)
        self.assertIn("the same as the twin's netlist", text)
        self.assertIn("from the layout   not run yet", text)
        again = twin.build(self.ip, "tree", log=lambda *_: None, run=False)
        self.assertEqual(again["layout"]["extracted"], self.record["layout"]["extracted"])
        self.assertEqual(again["layout"]["file"], "kite_tree_sg13g2_layout.sp")

    def test_every_twin_can_be_laid_out(self):
        self.assertEqual(set(twin.LAID_OUT), {"tree", "dtree", "pat", "tgen", "drv", "cmp", "dint"})
        # the integrator's twin is sized by running it: it is not written without
        with self.assertRaisesRegex(ValueError, "sized by running"):
            twin.build(self.ip, "dint", log=lambda *_: None, run=False)
        with self.assertRaisesRegex(ValueError, "no twin generator"):
            twin.build(self.ip, "sync", log=lambda *_: None, layout=True)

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
        # (with $PGRIN_JOBS above one the models would be compiled first, into ./twins: not here)
        with mock.patch.object(ngspice, "compile_models", lambda *a, **k: []):
            m = stdcell_sg13g2.measure(k, "sub", "text", LinkSpec(rate=4e9, word=8), "twins", None, lambda *_: None,
                                       "cells")
        self.assertEqual((m["at_rate"]["ok"], m["at_rate"]["failed"]), (False, "ngspice wrote no waveform:"))

    def test_a_kind_may_leave_the_other_rates_out(self):
        # a loop locks or it does not: the timing generator is run at the rate and the corners
        k, made = self.kind(top=9e9)
        k.ladder = False
        with mock.patch.object(ngspice, "compile_models", lambda *a, **k: []):
            m = stdcell_sg13g2.measure(k, "sub", "text", LinkSpec(rate=4e9, word=8), "twins", None, lambda *_: None,
                                       "cells")
        self.assertEqual(sorted(made), [(4.0, "fast", ()), (4.0, "slow", ()), (4.0, "typical", ())])
        self.assertEqual(m["faster"], [])
        self.assertTrue(m["at_rate"]["ok"])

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

    def test_layouts_are_for_the_twins_that_have_one(self):
        self.assertEqual(twin.STANDARD_CELLS, ("tree", "dtree", "pat", "tgen"))
        # every twin has one now: the integrator's was the last of the first six
        self.assertEqual(twin.LAID_OUT, ("tree", "dtree", "pat", "tgen", "drv", "cmp", "dint"))
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        write_all(engine.design_link(LinkSpec(name="x", process="sg13g2", rate=4e9)), tmp)
        # the integrator is sized by running it, as the line driver is
        with self.assertRaisesRegex(ValueError, "sized by running it"):
            twin.build(tmp, "dint", log=lambda *_: None, run=False)
        # the line driver is sized by running it
        with self.assertRaisesRegex(ValueError, "--no-run is not for it"):
            twin.build(tmp, "drv", log=lambda *_: None, run=False)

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

    @unittest.skipIf(pdk_lvs.available(), "the PDK's LVS cannot be run here: %s" % pdk_lvs.available())
    def test_the_pdks_own_lvs_finds_the_twins(self):
        for block, record in self.records.items():
            o = record["layout"]["stream"]
            self.assertIs(o["lvs_clean"], True, (block, o["lvs_note"]))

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


DRV_SIZE = dict(n_up=47, n_dn=17, rs=20.0, last_up=6.0, last_dn=7.0)


class TestDrvTwinNetlist(unittest.TestCase):
    """The line driver's twin as text: no simulator needed."""

    def setUp(self):
        self.net = drv_sg13g2.netlist("x", DRV_SIZE, 0.4, dialect="ngspice")

    def test_ports_are_the_behavioral_block_s(self):
        d = engine.design_link(LinkSpec(name="tk", process="sg13g2", rate=4e9))
        block = emit_blocks(d)["tk_drv.vams"]
        ports = re.search(r"^module tk_drv \(([^)]*)\);", block, re.M).group(1).replace(",", " ").split()
        self.assertEqual(re.search(r"^\.subckt (\S+) (.*)$", self.net, re.M).groups(), ("x", " ".join(ports)))

    def test_the_output_stage_is_two_nmos_and_a_resistor(self):
        # one from a supply at the swing, with its source on the output; one to ground
        self.assertIn("vsw vsw 0 0.4", self.net)
        self.assertIn("xup vsw gu x 0 sg13_lv_nmos w=9.4e-05 l=1.3e-07 ng=47 m=1", self.net)
        self.assertIn("xdn x gd 0 0 sg13_lv_nmos w=3.4e-05 l=1.3e-07 ng=17 m=1", self.net)
        self.assertIn("rs x pad 20", self.net)
        self.assertNotIn("pmos w=9.4e-05", self.net)

    def test_both_phases_have_the_same_number_of_stages(self):
        gate = lambda name: re.search(r"^x%s (\S+) (\S+) (\S+) \S+ sg13_lv_" % name, self.net, re.M).groups()
        # the data inverted once, then three inverters to the upper switch's gate
        self.assertEqual(gate("i1n")[:2], ("a", "d"))
        self.assertEqual([gate(n)[:2] for n in ("u2n", "u3n", "u4n")], [("bu", "a"), ("cu", "bu"), ("gu", "cu")])
        # and a transmission gate that is always open and two inverters to the lower one's
        self.assertEqual(gate("tn"), ("a", "vdd", "bd"))
        self.assertEqual(gate("tp"), ("a", "0", "bd"))
        self.assertEqual([gate(n)[:2] for n in ("d3n", "d4n")], [("cd", "bd"), ("gd", "cd")])

    def test_each_stage_drives_a_few_times_its_own_input(self):
        w = drv_sg13g2.stages(DRV_SIZE)
        # a stage's input is three times its NMOS width: the last ones as the size says
        self.assertAlmostEqual(47 * drv_sg13g2.FINGER / (3.0 * w["f_up"]), 6.0, delta=0.02)
        self.assertAlmostEqual(17 * drv_sg13g2.FINGER / (3.0 * w["f_dn"]), 7.0, delta=0.05)
        self.assertAlmostEqual(w["f_up"] / w["m_up"], drv_sg13g2.TAPER, delta=0.05)
        self.assertGreaterEqual(min(w.values()), drv_sg13g2.W_LEAST)
        # a PMOS is twice its NMOS, each as wide as its fingers in the cells' rows are drawn
        self.assertIn("xu4p gu cu vdd vdd sg13_lv_pmos w=%.6g l=1.3e-07 ng=10" % rows.drawn(2.0 * w["f_up"], "p"), self.net)
        self.assertIn("xu4n gu cu 0 0 sg13_lv_nmos w=%.6g l=1.3e-07 ng=8" % rows.drawn(w["f_up"], "n"), self.net)
        self.assertAlmostEqual(rows.drawn(2.0 * w["f_up"], "p"), 2.0 * w["f_up"], delta=3e-8)

    def test_a_corner_moves_the_supply_and_the_resistor_but_not_the_swing(self):
        net = drv_sg13g2.netlist("x", DRV_SIZE, 0.4, dialect="ngspice", vdd=1.08, r_scale=1.1)
        self.assertIn("vdd vdd 0 1.08", net)
        self.assertIn("vsw vsw 0 0.4", net)
        self.assertIn("rs x pad 22", net)

    def test_license_tags_and_what_is_not_a_circuit(self):
        self.assertIn("\n* SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0\n", self.net)
        self.assertTrue(self.net.startswith("* x -- transistor twin of the line driver"))
        self.assertIn("ideal sources inside the twin", self.net)
        self.assertIn("no protection device on the pad", self.net)

    def test_the_devices_are_the_netlist_s(self):
        devs = drv_sg13g2.devices("x", DRV_SIZE, 0.4)
        mos = [d for d in devs if d["kind"] == "transistors"]
        self.assertEqual(len(mos), len(re.findall(r"(?m)^x\w+ .* sg13_lv_[np]mos ", self.net)))
        self.assertEqual(len(mos), 16)
        res, = [d for d in devs if d["kind"] == "resistors"]
        # 20 ohm as ten pieces of 200 side by side, each as long as the 5 nm grid lets it be
        self.assertEqual((res["cell"], res["count"]), ("rppd", 10))
        self.assertAlmostEqual(res["params"]["R"], 200.0, delta=0.7)
        self.assertIn("rs x pad %.6g" % (res["params"]["R"] / 10.0), self.net)

    def test_the_bench_s_line_is_the_ip_s_channel(self):
        d = engine.design_link(LinkSpec(name="tk", process="sg13g2", rate=4e9))
        lines = drv_sg13g2.line(d, "a", "b", "w")
        n = d.blocks["chan"]["n"]
        self.assertEqual(len([l for l in lines if l.startswith("lw")]), n)
        self.assertEqual(len([l for l in lines if l.startswith("rw")]), n)       # unterminated: no more
        self.assertIn("cwtx a 0 1e-13", lines)
        self.assertIn("cwrx b 0 1e-13", lines)
        ended = drv_sg13g2.line(engine.design_link(LinkSpec(name="tk", channel="organic", rate=4e9)), "a", "b", "w")
        self.assertIn("rwterm b wvt 50", ended)
        # the block: a control ramp, the first-order edge, the output resistance
        block = drv_sg13g2.block(d, [0, 1, 1, 0], 1e-9, "p", "z")
        self.assertIn("rzo zb p 40", block)
        # the times are whole femtoseconds: sources meant to move together do, to the last digit
        self.assertIn("pwl(0 0 1.25e-09 0 1.253906e-09 0.4 1.75e-09 0.4 1.753906e-09 0)", block[0])
        self.assertEqual(ngspice.at(6 * 5e-10), ngspice.at(2.5e-10 + 5 * 5e-10 + 2.5e-10))
        self.assertEqual(ngspice.at(3.0000000000000004e-09), "3e-09")

    def test_the_stream_is_the_usual_sequence(self):
        got = drv_sg13g2.stream(254)
        self.assertEqual(got[:127], got[127:])
        self.assertEqual(sum(got[:127]), 64)

    def test_the_resistor_s_corners_are_read_from_the_pdk(self):
        root = tempfile.mkdtemp(prefix="pgrin-pdk-")
        self.addCleanup(shutil.rmtree, root, True)
        models = os.path.join(root, "ihp-sg13g2", "libs.tech", "ngspice", "models")
        os.makedirs(models)
        with open(os.path.join(models, "cornerRES.lib"), "w") as f:
            f.write(".LIB res_typ\n  .param rsh_rppd  = 260.0\n.ENDL res_typ\n"
                    ".LIB res_wcs\n  .param rsh_rppd  = 286.0\n.ENDL res_wcs\n"
                    ".LIB res_bcs\n  .param rsh_rppd  = 234.0\n.ENDL res_bcs\n")
        got = drv_sg13g2.resistor_corners(root)
        self.assertAlmostEqual(got["res_typ"], 1.0)
        self.assertAlmostEqual(got["res_wcs"], 1.1)
        self.assertAlmostEqual(got["res_bcs"], 0.9)

    def test_the_link_check_takes_it_and_not_the_comparators(self):
        self.assertEqual(twin.IN_THE_LINK, ("dint", "drv", "pred", "vcdl", "sync"))
        self.assertEqual(twin.ON_A_BENCH, ("tree", "dtree", "pat", "tgen", "cmp"))


@unittest.skipUnless(HAVE_PDK and ngspice.available(), "needs PDK_ROOT, ngspice and openvaf-r")
class TestDrvTwinOnNgspice(unittest.TestCase):
    """The line driver sized and measured for a 4 Gb/s link: about a minute."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        cls.ip = os.path.join(cls.tmp, "lanner")
        cls.design = engine.design_link(LinkSpec(name="lanner", process="sg13g2", rate=4e9))
        write_all(cls.design, cls.ip)
        cls.said = []
        cls.record = twin.build(cls.ip, "drv", log=cls.said.append)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_its_output_resistance_is_the_block_s(self):
        m, s = self.record["measured"], self.design.spec
        self.assertAlmostEqual(m["r_low"], s.r_tx, delta=0.1 * s.r_tx)
        self.assertAlmostEqual(m["r_high"], s.r_tx, delta=0.1 * s.r_tx)
        # the two switches are half of it between them, the resistor the rest
        self.assertAlmostEqual(self.record["size"]["rs"], 0.5 * s.r_tx, delta=0.1 * s.r_tx)
        self.assertGreater(self.record["size"]["n_up"], 2 * self.record["size"]["n_dn"])
        # it reaches both levels
        self.assertAlmostEqual(m["v_low"], 0.0, delta=0.005)
        self.assertAlmostEqual(m["v_high"], s.swing, delta=0.005)

    def test_its_line_is_the_block_s_but_for_a_delay(self):
        m, s = self.record["measured"], self.design.spec
        self.assertLess(m["rms"], 0.04 * s.swing, self.said)
        self.assertTrue(50e-12 < m["delay"] < 400e-12, m["delay"])
        # the two edges come the same time after the block's, to a few picoseconds
        self.assertLess(abs(m["delay_rise"] - m["delay_fall"]), 15e-12)
        self.assertTrue(0.5 * m["rise_block"] < m["rise_twin"] < 1.5 * m["rise_block"])
        self.assertTrue(0.5 * m["rise_block"] < m["fall_twin"] < 1.5 * m["rise_block"])
        self.assertAlmostEqual(m["low"], 0.0, delta=0.01)
        self.assertAlmostEqual(m["high"], s.swing, delta=0.01)

    def test_what_it_takes(self):
        m, s = self.record["measured"], self.design.spec
        # the line's own energy from the supply at the swing, the pre-driver's from the other
        from peregrine import channel
        line = channel.line_energy_per_bit(s) * s.rate
        self.assertTrue(0.8 * line < m["power_swing"] < 1.5 * line, (m["power_swing"], line))
        self.assertTrue(0.1e-3 < m["power_vdd"] < 1e-3, m["power_vdd"])
        self.assertTrue(2e-15 < m["c_in"] < 15e-15, m["c_in"])
        self.assertTrue(5e-15 < m["c_low"] < s.c_tx and 5e-15 < m["c_high"] < s.c_tx)

    def test_the_corners_move_it(self):
        c = self.record["measured"]["corners"]
        self.assertEqual(sorted(c), ["fast", "slow", "typical"])
        self.assertGreater(c["slow"]["r_high"], c["typical"]["r_high"])
        self.assertLess(c["fast"]["r_low"], c["typical"]["r_low"])
        self.assertGreater(c["slow"]["delay"], c["typical"]["delay"])
        self.assertLess(c["fast"]["delay"], c["typical"]["delay"])

    def test_the_twin_is_written_with_its_record(self):
        path, sub = twin.twin_paths(self.ip, "lanner", "drv", "sg13g2")
        with open(path) as f:
            text = f.read()
        self.assertIn(".subckt lanner_drv_sg13g2 d pad", text)
        self.assertIn("SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 AND Apache-2.0", text)
        self.assertIn(".model", text)
        self.assertAlmostEqual(drv_sg13g2.delay(self.ip, "lanner"), self.record["measured"]["delay"])
        self.assertIsNone(drv_sg13g2.delay(self.tmp, "nothing"))
        said = drv_sg13g2.summary(self.record, self.design)
        self.assertIn("output resistance", said)
        self.assertIn("slow corner", said)
        self.assertIn("once the block's is taken", said)

    @unittest.skipUnless(find_vamos(), "vamos not found")
    def test_link_works_with_the_twin(self):
        path, sub = twin.twin_paths(self.ip, "lanner", "drv", "sg13g2")
        late = round(self.record["measured"]["delay"] * 1e15) * 1e-15
        res = check(self.ip, twins={"lanner_drv": (path, sub)}, late=late)
        self.assertTrue(res["ok"], format_result(res))
        self.assertEqual(res["errors"], 0)
        self.assertEqual(res["bits"], 450)
        self.assertLess(res["line_rms"], 0.04 * self.design.spec.swing)
        self.assertIn("later", format_result(res))

    def test_a_delay_is_for_a_lane_alone(self):
        ip = os.path.join(self.tmp, "mod")
        write_all(engine.design_link(LinkSpec(name="mod", process="sg13g2", rate=4e9, lanes=2)), ip)
        with self.assertRaisesRegex(ValueError, "a lane alone"):
            check(ip, late=1e-10)


@unittest.skipUnless(HAVE_PDK and shutil.which("klayout"), "PDK_ROOT is not set or klayout is not on PATH")
class TestWhatTheDriverAndTheComparatorsCover(unittest.TestCase):
    """Their devices drawn by the PDK's cell generators: not layouts."""

    def test_the_driver_is_mostly_its_two_switches(self):
        got = drv_sg13g2.cover("x", DRV_SIZE, 0.4)
        self.assertEqual(sorted(got["kinds"]), ["resistors", "transistors"])
        self.assertTrue(100e-12 < got["total"] < 200e-12, got["total"])
        by = {c["name"]: c for c in got["cells"]}
        switches = sum(by[k]["width"] * by[k]["height"] for k in ("up", "dn")) * 1e-12
        self.assertGreater(switches, 0.5 * got["kinds"]["transistors"])
        self.assertEqual(by["rs"]["count"], 10)

    def test_the_comparators_and_their_standard_cells(self):
        d = engine.design_link(LinkSpec(name="tk", process="sg13g2", rate=4e9, hold_ticks=4))
        _, count, many = cmp_sg13g2.netlist("s", d, stdcell_sg13g2.cell_pins(), 0.02)
        got = cmp_sg13g2.cover("s", many, count)
        areas = stdcell_sg13g2.cell_areas()
        self.assertAlmostEqual(got["kinds"]["cells"], sum(areas[c] * n for c, n in count.items()))
        # twelve comparators of some 33 small transistors each, and six keepers of four
        self.assertTrue(400e-12 < got["kinds"]["transistors"] < 1200e-12, got["kinds"]["transistors"])
        self.assertAlmostEqual(got["total"], got["kinds"]["cells"] + got["kinds"]["transistors"])


class TestCmpTwinNetlist(unittest.TestCase):
    """A comparator as text: no simulator needed."""

    def devices(self, text):
        return {m.group(1): m.groups()[1:] for m in re.finditer(
            r"(?m)^x(\w+) (\S+) (\S+) (\S+) (\S+) sg13_lv_([np])mos w=(\S+) l=(\S+)", text)}

    def test_a_comparator_is_two_stages_and_what_puts_its_verdict_out(self):
        text = cmp_sg13g2.comparator("c")
        self.assertTrue(text.startswith(".subckt c p n ckb en enb q qn t3 t2 t1 t0 vdd vss\n"))
        d = self.devices(text)
        self.assertEqual(len(d), 31 + 4)
        # the inputs are PMOS under a clocked tail; the first stage's outputs are emptied to ground
        self.assertEqual(d["1"][:3] + d["1"][4:5], ("da", "p", "tl", "p"))
        self.assertEqual(d["2"][:3] + d["2"][4:5], ("db", "n", "tl", "p"))
        self.assertEqual(d["t"][:3], ("tl", "ckb", "vdd"))
        self.assertEqual((d["ea"][:3], d["eb"][:3]), (("da", "ckb", "vss"), ("db", "ckb", "vss")))
        # they turn on the NMOS the cross-coupled inverters stand on
        self.assertEqual((d["5"][:3], d["6"][:3]), (("xa", "da", "vss"), ("xb", "db", "vss")))
        self.assertEqual((d["7"][:3], d["8"][:3]), (("oa", "ob", "xa"), ("ob", "oa", "xb")))
        self.assertEqual((d["9"][:3], d["10"][:3]), (("oa", "ob", "vdd"), ("ob", "oa", "vdd")))
        # the second stage is brought back to the supply by the comparator's own inverted clock
        self.assertEqual((d["cp"][:2], d["cn"][:2]), (("ck", "ckb"), ("ck", "ckb")))
        self.assertEqual({d[k][1] for k in ("11", "12", "13", "14")}, {"ck"})
        # wells on the supply, substrate on ground
        self.assertEqual({v[3] for v in d.values() if v[4] == "p"}, {"vdd"})
        self.assertEqual({v[3] for v in d.values() if v[4] == "n"}, {"vss"})

    def test_the_second_stage_has_the_same_on_both_its_outputs(self):
        d = self.devices(cmp_sg13g2.comparator("c"))
        on = lambda node: sorted(k for k, v in d.items() if v[1] == node)
        # each output of the second stage drives the other side's pair and one inverter
        self.assertEqual(on("oa"), sorted(["10", "8", "bap", "ban"]))
        self.assertEqual(on("ob"), sorted(["9", "7", "bbp", "bbn"]))

    def test_a_verdict_goes_onto_the_two_wires_through_what_the_enables_switch(self):
        d = self.devices(cmp_sg13g2.comparator("c"))
        # p above n: the second stage's ob falls, q is raised and qn lowered; the other way round for oa
        self.assertEqual((d["sp"][:3], d["sn"][:3]), (("q", "nb", "vp"), ("q", "sa", "vn")))
        self.assertEqual((d["tp"][:3], d["tn"][:3]), (("qn", "na", "vp"), ("qn", "sb", "vn")))
        # only with en high and enb low: the comparator the bit before selects
        self.assertEqual((d["hp"][:3], d["fn"][:3]), (("vp", "enb", "vdd"), ("vn", "en", "vss")))
        # and nothing in the comparator keeps the wires
        self.assertEqual(sorted(k for k, v in d.items() if v[1] in ("q", "qn")), [])

    def test_what_keeps_the_wires_is_one_latch_of_two_weak_inverters(self):
        text = cmp_sg13g2.keeper("k")
        self.assertTrue(text.startswith(".subckt k q qn vdd vss\n"))
        d = self.devices(text)
        self.assertEqual(len(d), 4)
        self.assertEqual({(v[0], v[1]) for v in d.values()}, {("q", "qn"), ("qn", "q")})
        # weak by their length: longer than the comparators' gates
        self.assertTrue(all(float(v[6]) > 0.2e-6 for v in d.values()))

    def test_the_tail_is_in_four_fingers_two_each_side_of_the_pair(self):
        self.assertRegex(cmp_sg13g2.comparator("c"), r"(?m)^xt tl ckb vdd vdd sg13_lv_pmos w=3e-06 l=1.3e-07 ng=4 m=1$")

    def test_an_offset_comparator_has_a_second_pair(self):
        text = cmp_sg13g2.comparator("q", offset=True)
        self.assertTrue(text.startswith(".subckt q p n ckb en enb q qn t3 t2 t1 t0 rp rn vdd vss\n"))
        d = self.devices(text)
        self.assertEqual(len(d), 33 + 4)
        self.assertEqual((d["1r"][:3], d["2r"][:3]), (("da", "rp", "tl"), ("db", "rn", "tl")))
        self.assertEqual(d["1r"][5:], d["1"][5:])

    def test_the_trim_is_transistors_that_are_capacitors_under_the_second_stage(self):
        d = self.devices(cmp_sg13g2.comparator("c"))
        # each bit's transistor: its gate on the node under an output of the second stage, its source
        # and drain on the bit; two on one side and two on the other
        got = {k: d["v%d" % k] for k in range(4)}
        self.assertEqual([got[k][:3] for k in (3, 2, 1, 0)],
                         [("t3", "xb", "t3"), ("t2", "xa", "t2"), ("t1", "xa", "t1"), ("t0", "xb", "t0")])
        self.assertEqual({v[4] for v in got.values()}, {"n"})
        # nothing else of the trim: none that is always a capacitor
        self.assertEqual(sorted(k for k in d if k.startswith("v")), ["v0", "v1", "v2", "v3"])
        self.assertEqual(len(d), 31 + 4)
        # a bit's effect goes with its transistor's gate length: longest first, and as much gate on
        # one node as on the other, about
        lengths = [float(got[k][6]) for k in (3, 2, 1, 0)]
        self.assertEqual(lengths, sorted(lengths, reverse=True))
        self.assertLess(abs((lengths[0] + lengths[3]) - (lengths[1] + lengths[2])), 0.05e-6)
        # with every bit high nothing is switched in: that is the code of no offset
        self.assertEqual(cmp_sg13g2.TRIM_ZERO, 15)
        for offset in (False, True):
            nominal = cmp_sg13g2.trim_nominal(offset)
            self.assertEqual(nominal[15], 0.0)
            self.assertEqual(cmp_sg13g2.trim_zero(nominal, offset), 15)
            # effects as 5 and 1 on one side, 4 and 2 on the other: thirteen thresholds a step apart,
            # six either way
            step = nominal[0b1110]
            self.assertGreater(step, 0.008)
            for code, units in ((0b0111, 5), (0b1011, -4), (0b1101, -2), (0b1110, 1), (0b0110, 6), (0b1001, -6)):
                self.assertAlmostEqual(nominal[code] / step, units, delta=0.2, msg=code)
            order = cmp_sg13g2.trim_order(nominal, offset)
            self.assertEqual(len(order), 13)
            steps = np.diff([nominal[c] for c in order])
            self.assertTrue(0.9 * step < steps.min() and steps.max() < 1.1 * step, steps)
            self.assertEqual(order[6], 15)
            # of two codes that give one threshold, the one with less switched in is the one to try
            # (all of them switched in is no offset too, and is not tried)
            self.assertNotIn(0, order)
            self.assertEqual(cmp_sg13g2.trim_load(15, offset), 0.0)
        self.assertLess(max(cmp_sg13g2.trim_nominal()), 0.07)
        # the comparator with the second pair has smaller ones, each: the same capacitor moves it further
        q = self.devices(cmp_sg13g2.comparator("q", offset=True))
        for k in range(4):
            self.assertLess(float(q["v%d" % k][6]), float(d["v%d" % k][6]), k)
        plain, wide = cmp_sg13g2.trim_nominal(), cmp_sg13g2.trim_nominal(offset=True)
        self.assertGreater(max(wide) - min(wide), 1.4 * (max(plain) - min(plain)))
        # nothing of the trim is on an input or on a first-stage output
        on = lambda node: [k for k, v in d.items() if node in v[:3] and k.startswith("v")]
        self.assertEqual([on(x) for x in ("p", "n", "da", "db")], [[], [], [], []])

    def test_codes_that_give_one_threshold_are_tried_once(self):
        # a table with two codes 1 mV apart: the one with less of the trim switched in is kept
        table = [None] * 16
        for code, v in ((15, 0.0), (0, 0.001), (14, 0.010), (11, -0.040), (7, 0.050), (6, 0.060), (9, -0.060)):
            table[code] = v
        self.assertEqual(cmp_sg13g2.trim_order(table), [9, 11, 15, 14, 7, 6])
        self.assertEqual(cmp_sg13g2.trim_zero(table), 15)
        # what is switched in at a code: metres of gate
        self.assertEqual(cmp_sg13g2.trim_load(15), 0.0)
        self.assertAlmostEqual(cmp_sg13g2.trim_load(0), sum(l for _, l in cmp_sg13g2.TRIM), places=12)
        self.assertAlmostEqual(cmp_sg13g2.trim_load(0b0111), cmp_sg13g2.TRIM[0][1], places=12)
        self.assertAlmostEqual(cmp_sg13g2.trim_load(0b1110, offset=True), cmp_sg13g2.TRIM_Q[3][1], places=12)
        with self.assertRaises(ValueError):
            cmp_sg13g2.trim_zero([None] * 16)

    def test_a_bit_of_the_trim_is_kept_by_two_inverters_and_written_from_both_sides(self):
        text = cmp_sg13g2.bit_cell("m")
        self.assertTrue(text.startswith(".subckt m d dn w q vdd vss\n"))
        d = self.devices(text)
        self.assertEqual(len(d), 6)
        self.assertEqual((d["bqp"][:3], d["bqn"][:3]), (("q", "qn", "vdd"), ("q", "qn", "vss")))
        self.assertEqual((d["bqnp"][:3], d["bqnn"][:3]), (("qn", "q", "vdd"), ("qn", "q", "vss")))
        self.assertEqual((d["bd"][:3], d["be"][:3]), (("d", "w", "q"), ("dn", "w", "qn")))
        # what holds a side high is weak by its length: an NMOS writes against it
        self.assertEqual({d[k][6] for k in ("bqp", "bqnp")}, {"2.6e-07"})
        self.assertEqual({d[k][6] for k in ("bqn", "bqnn", "bd", "be")}, {"1.3e-07"})

    def test_a_calibration_takes_the_first_code_at_which_the_verdict_changes(self):
        from unittest import mock
        table = [0.0075 * (c - 6) for c in (5, 0, 9, 3, 12, 7, 1, 14, 2, 10, 4, 15, 13, 11, 8, 6)]
        order = cmp_sg13g2.trim_order(table)
        self.assertEqual([table[c] for c in order], sorted(table))
        self.assertEqual(table[cmp_sg13g2.trim_zero(table)], 0.0)
        self.assertEqual(cmp_sg13g2.trim_zero(table), 15)
        asked = {}

        def run(design, twins_dir, diffs, codes=None, **kw):
            # a comparator 20 mV off: its verdict is 1 until the code's threshold has made that up
            asked.update(diffs=diffs, codes=codes, kw=kw)
            return dict(q=[int(table[c] + 0.020 < 0.0) for c in codes])

        with mock.patch.object(cmp_sg13g2, "simulate_one", run):
            code = cmp_sg13g2.calibrate(None, "/nowhere", order, seed=7)
        # nothing between the inputs; every code in the order of its threshold, twice, up and down again
        self.assertEqual(set(asked["diffs"]), {0.0})
        up = [c for c in order for _ in range(2)]
        self.assertEqual(asked["codes"], up + up[::-1])
        self.assertEqual(asked["kw"]["seed"], 7)
        # the first code whose threshold is past what the comparator has of its own: within a step of it
        self.assertTrue(0.0 <= table[code] + 0.020 < 0.0075 + 1e-12, table[code])

        def sticky(off, h):
            """A comparator `off` volts off that keeps its last verdict within h of its threshold."""
            def run(design, twins_dir, diffs, codes=None, **kw):
                q, last = [], 1
                for c in codes:
                    x = table[c] + off
                    last = 0 if x > h else 1 if x < -h else last
                    q.append(last)
                return dict(q=q)
            return run

        # a verdict that leaves 3 mV behind: a code within that of the offset is told from its
        # neighbours by the way down, and is the one taken
        for off in (0.0205, 0.0165, 0.0, -0.0325):
            with mock.patch.object(cmp_sg13g2, "simulate_one", sticky(off, 0.003)):
                code = cmp_sg13g2.calibrate(None, "/nowhere", order)
            self.assertLess(abs(table[code] + off), 0.003, off)
        # and where no code is, the first one past it
        with mock.patch.object(cmp_sg13g2, "simulate_one", sticky(0.01875, 0.003)):
            code = cmp_sg13g2.calibrate(None, "/nowhere", order)
        self.assertAlmostEqual(table[code] + 0.01875, 0.00375, places=9)
        # an offset beyond the trim's range is not found
        with mock.patch.object(cmp_sg13g2, "simulate_one", lambda *a, codes=None, **k: dict(q=[1] * len(codes))):
            self.assertIsNone(cmp_sg13g2.calibrate(None, "/nowhere", order))

    def test_a_comparator_alone_has_its_ports_on_nodes_of_their_names(self):
        for offset in (False, True):
            text = cmp_sg13g2.comparator("cmp", offset)
            line = cmp_sg13g2._alone(text).split()
            # a bit of its trim is on what a memory cell keeps, not on a source
            want = "xc p n ckb vdd 0 q qn m3 m2 m1 m0 %svdd 0 cmp" % ("rp rn " if offset else "")
            self.assertEqual(line, want.split())
        # a circuit from before the trim has no bits to connect
        self.assertEqual(cmp_sg13g2._alone(".subckt cmp p n ckb en enb q qn vdd vss\n.ends"),
                         "xc p n ckb vdd 0 q qn vdd 0 cmp")

    def test_a_comparator_alone_has_its_bits_held_by_memory_cells(self):
        lines = cmp_sg13g2._bits(0b1010, 1.2)
        # the cell, as the block has it
        self.assertEqual(lines[0], cmp_sg13g2.bit_cell("trimbit"))
        # each bit: its data line a source at the code, the opposite line another, and a cell that
        # keeps it on m<k>
        self.assertEqual([l for l in lines if re.match(r"vt\d ", l)],
                         ["vt0 t0_ 0 0", "vt1 t1_ 0 1.2", "vt2 t2_ 0 0", "vt3 t3_ 0 1.2"])
        self.assertEqual([l for l in lines if re.match(r"vtn\d ", l)],
                         ["vtn0 tn0_ 0 1.2", "vtn1 tn1_ 0 0", "vtn2 tn2_ 0 1.2", "vtn3 tn3_ 0 0"])
        # every line comes through a little resistance, as the clock does
        self.assertIn("rt2 t2_ t2 %g" % cmp_sg13g2.CTL_R, lines)
        self.assertIn("rtn2 tn2_ tn2 %g" % cmp_sg13g2.CTL_R, lines)
        self.assertEqual(sum(l.startswith("r") for l in lines), 9)
        self.assertIn("xm2 t2 tn2 tw m2 vdd 0 trimbit", lines)
        self.assertEqual(sum(l.startswith("xm") for l in lines), 4)
        # the cells' line is high as the run begins and low after: the bits are kept, not driven
        self.assertEqual(lines[-2:], ["vtw tw_ 0 pwl(0 1.2 2.5e-10 1.2 2.6e-10 0)", "rtw tw_ tw %g" % cmp_sg13g2.CTL_R])
        self.assertEqual(cmp_sg13g2._bits(3, 1.2, 5e-10)[-2], "vtw tw_ 0 pwl(0 1.2 2e-10 1.2 2.1e-10 0)")
        # a code for each cycle: the data lines move as a cycle begins, and the cells are written
        # again in each, before the comparator decides in its second half
        moving = cmp_sg13g2._bits(0, 1.2, 5e-10, [0, 1, 1, 0])
        data = [l for l in moving if re.match(r"vtn?\d ", l)]
        self.assertTrue(data[0].startswith("vt0 t0_ 0 pwl(0 0 "))
        self.assertTrue(data[1].startswith("vtn0 tn0_ 0 pwl(0 1.2 "))
        self.assertEqual(data[2:4], ["vt1 t1_ 0 pwl(0 0)", "vtn1 tn1_ 0 pwl(0 1.2)"])
        word = [float(x) for x in re.search(r"pwl\((.*)\)", moving[-2]).group(1).split()]
        times, levels = word[0::2], word[1::2]
        self.assertEqual(times, sorted(times))
        self.assertEqual(levels[0], 1.2)
        self.assertEqual(levels[-1], 0.0)
        # low over the second half of every cycle
        for k in range(4):
            at = (k + 0.5) * 5e-10
            self.assertEqual(float(np.interp(at, times, levels)), 0.0, k)
            self.assertEqual(float(np.interp((k + 0.3) * 5e-10, times, levels)), 1.2, k)

    def test_a_size_can_be_given(self):
        d = self.devices(cmp_sg13g2.comparator("c", size=dict(w_in=2e-6)))
        self.assertEqual(d["1"][5], "2e-06")
        self.assertEqual(d["t"][5], "3e-06")

    def test_the_selections_bench_sets_the_two_contexts_against_each_other(self):
        d = engine.design_link(LinkSpec(name="tk", process="sg13g2", rate=4e9, hold_ticks=4))
        pat = cmp_sg13g2.select_pattern(d, 64)
        v_q = cmp_sg13g2.design_vq(d)
        self.assertEqual(pat["bits"], drv_sg13g2.stream(64))
        opposite = other_tag = 0
        for n in range(1, 64):
            right, wrong = pat["bits"][n - 1], 1 - pat["bits"][n - 1]
            # the comparators that belong to the bit before see the bit, large or (to be tagged) small
            self.assertEqual(pat["diff"][right][n] > 0, bool(pat["bits"][n]))
            self.assertEqual(abs(pat["diff"][right][n]) < v_q, bool(pat["tags"][n]))
            opposite += (pat["diff"][wrong][n] > 0) != (pat["diff"][right][n] > 0)
            other_tag += (abs(pat["diff"][wrong][n]) < v_q) != (abs(pat["diff"][right][n]) < v_q)
        # the others the opposite, more often than not
        self.assertEqual(opposite, sum(pat["opposite"][1:]))
        self.assertGreater(opposite, 30)
        self.assertGreater(other_tag, 20)
        # and it is the same every time
        self.assertEqual(pat, cmp_sg13g2.select_pattern(d, 64))

    def test_a_run_of_the_selection_is_right_with_no_bit_and_no_tag_wrong(self):
        ok = dict(wrong=0, tags_wrong=0, counted=52)
        self.assertTrue(cmp_sg13g2.chosen(ok))
        self.assertFalse(cmp_sg13g2.chosen(dict(ok, tags_wrong=1)))
        self.assertFalse(cmp_sg13g2.chosen(dict(ok, wrong=2)))
        self.assertFalse(cmp_sg13g2.chosen(dict(failed="no result")))

    def test_the_strobes_tried_are_a_tick_apart_and_early(self):
        # the clock buffers take several ticks: every strobe is sent before the integrators stop
        d = engine.design_link(LinkSpec(name="tk", process="sg13g2", rate=4e9, hold_ticks=4))
        at = cmp_sg13g2.strobes(d)
        self.assertEqual(len(at), 16)
        self.assertLess(at[0], -d.ui)
        self.assertLess(at[-1], 0.0)
        self.assertAlmostEqual(at[1] - at[0], d.tick)

    def test_a_row_of_good_runs(self):
        run = lambda at, wrong=0, tags=0: dict(at=at, wrong=wrong, counted=60, tags_wrong=tags, arrive=96e-12)
        runs = [run(-150e-12, 3), run(-135e-12), run(-120e-12), run(-105e-12), run(-90e-12, 0, 2),
                run(-75e-12, 9), dict(at=-60e-12, failed="no result")]
        first, last = cmp_sg13g2.span(runs)
        self.assertAlmostEqual(first, -39e-12)
        self.assertAlmostEqual(last, -9e-12)
        # the bits alone go further than the bits with their tags
        self.assertAlmostEqual(cmp_sg13g2.span(runs, tags=False)[1], 6e-12)
        self.assertIsNone(cmp_sg13g2.span([run(0.0, 1)]))
        self.assertFalse(cmp_sg13g2.good(dict(at=0.0, failed="x")))

    def test_a_lane_that_was_not_simulated_is_not_reported_as_one_that_decides_wrong(self):
        run = lambda at, wrong=0: dict(at=at, wrong=wrong, counted=60, tags_wrong=0, arrive=96e-12, margin=0.05,
                                       margin_median=0.07, tagged=0, expected=0, power=3e-3)
        lane = lambda runs: dict(runs=runs, driver="twin", c_int=2e-15, c_load=11e-15, integrators="layout")
        lost = lambda at: dict(at=at, failed="ngspice gave no result after 10800 s")
        said = lambda runs: "\n".join(cmp_sg13g2._lane_lines(lane(runs), 4e9, True))
        # every run lost: nothing is known of where the strobe may be
        text = said([lost(-150e-12), lost(-135e-12)])
        self.assertIn("not found: none of the 2 runs gave a result (ngspice gave no result after 10800 s)", text)
        self.assertNotIn("no position", text)
        # runs that were made, and decided wrong
        text = said([run(-150e-12, 3), run(-135e-12, 1)])
        self.assertIn("no position at which every bit and tag is right", text)
        self.assertNotIn("gave no result", text)
        # some lost beside good ones: the window, and how many it was not found from
        text = said([run(-150e-12), run(-135e-12), lost(-120e-12)])
        self.assertIn("every bit and tag right", text)
        self.assertIn("1 of the 3 runs gave no result", text)
        self.assertIn("not run", "\n".join(cmp_sg13g2._lane_lines(None, 4e9)))

    def test_a_run_ngspice_gives_up_on_is_made_again_with_looser_tolerances(self):
        d = engine.design_link(LinkSpec(name="tl", process="sg13g2", rate=4e9, hold_ticks=4))
        asked = []

        def batch(netlist, control, *a, **kw):
            asked.append(netlist.splitlines()[0])
            if len(asked) < 2:
                raise ValueError("ngspice stopped at 4e-14 s of 1e-09: doAnalyses: TRAN:  Timestep too small")
            t = np.linspace(0.0, 1.5 * 2.0 * d.ui, 301)
            cols = [t, np.zeros_like(t)] * (4 + cmp_sg13g2.TRIM_BITS)
            for b in range(cmp_sg13g2.TRIM_BITS):
                cols[9 + 2 * b] = np.full_like(t, d.spec.vdd)        # every bit of the zero code is high
            return {"w": np.array(cols).T}

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(cmp_sg13g2.ngspice, "batch", batch):
            before = dict(cmp_sg13g2._RUNS)
            got = cmp_sg13g2.simulate_one(d, tmp, [0.01])
            self.assertEqual(got["tolerance"], 1)
            self.assertEqual(asked, [".options " + x for x in cmp_sg13g2.TOLERANCES[:2]])
            # counted as one run, and as one that took looser tolerances
            self.assertEqual({k: cmp_sg13g2._RUNS[k] - before[k] for k in before}, dict(made=1, looser=1))
            # anything else that goes wrong is not tried again
            asked.clear()

            def broken(netlist, control, *a, **kw):
                asked.append(netlist.splitlines()[0])
                raise ValueError("ngspice wrote no w")

            with mock.patch.object(cmp_sg13g2.ngspice, "batch", broken):
                with self.assertRaisesRegex(ValueError, "wrote no w"):
                    cmp_sg13g2.simulate_one(d, tmp, [0.01])
            self.assertEqual(len(asked), 1)
            # and with the last of them it is given up on
            asked.clear()

            def never(netlist, control, *a, **kw):
                asked.append(netlist.splitlines()[0])
                raise ValueError("ngspice stopped at 4e-14 s of 1e-09: doAnalyses: TRAN:  Timestep too small")

            with mock.patch.object(cmp_sg13g2.ngspice, "batch", never):
                with self.assertRaisesRegex(ValueError, "Timestep too small"):
                    cmp_sg13g2.simulate_one(d, tmp, [0.01])
            self.assertEqual(len(asked), len(cmp_sg13g2.TOLERANCES))


@unittest.skipUnless(HAVE_PDK, "PDK_ROOT does not point at the IHP SG13G2 PDK")
class TestCmpTwinDecision(unittest.TestCase):
    """The lane's decision circuit as text: the PDK's cell library is read for its pins."""

    @classmethod
    def setUpClass(cls):
        cls.pins = stdcell_sg13g2.cell_pins()
        cls.design = engine.design_link(LinkSpec(name="tk", process="sg13g2", rate=4e9, hold_ticks=4))
        cls.text, cls.count, cls.many = cmp_sg13g2.netlist("tk_cmp_sg13g2", cls.design, cls.pins, 0.02)

    def test_two_sets_of_three_for_each_earlier_symbol(self):
        self.assertEqual(self.many, 12)
        self.assertIn(".subckt tk_cmp_sg13g2 d00 d01 d10 d11 hck hckb be bo ue uo td3 td2 td1 td0 "
                      "wke0 wle0 whe0 wke1 wle1 whe1 wko0 wlo0 who0 wko1 wlo1 who1 vdd vss", self.text)
        self.assertEqual(len(re.findall(r"(?m)^xk\w+ .* tk_cmp_sg13g2_c$", self.text)), 4)
        self.assertEqual(len(re.findall(r"(?m)^x[lh]\w+ .* tk_cmp_sg13g2_q$", self.text)), 8)
        self.assertEqual(self.count, {"sg13g2_buf_8": 2, "sg13g2_tiehi": 1, "sg13g2_inv_2": 4, "sg13g2_buf_1": 4,
                                      "sg13g2_nor2b_1": 2, "sg13g2_dfrbpq_1": 4, "sg13g2_inv_1": 4})
        # the file holds what it uses
        self.assertIn(".subckt tk_cmp_sg13g2_c p n ckb en enb q qn t3 t2 t1 t0 vdd vss", self.text)
        self.assertIn(".subckt tk_cmp_sg13g2_q p n ckb en enb q qn t3 t2 t1 t0 rp rn vdd vss", self.text)
        self.assertIn(".subckt tk_cmp_sg13g2_k q qn vdd vss", self.text)
        self.assertIn(".subckt tk_cmp_sg13g2_m d dn w q vdd vss", self.text)
        self.assertTrue(self.text.startswith("* tk_cmp_sg13g2 -- the comparators of a lane"))
        self.assertIn("SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0\n", self.text)

    def test_a_set_decides_on_one_phase_and_is_taken_on_the_other(self):
        t = self.text
        # even symbols: comparators on cb (hckb buffered), their flip-flops on ca (hck buffered)
        self.assertRegex(t, r"(?m)^xke0 d00 d01 cb \S+ \S+ ce cen tke0_3 tke0_2 tke0_1 tke0_0 vdd vss tk_cmp_sg13g2_c$")
        self.assertRegex(t, r"(?m)^xko1 d10 d11 ca \S+ \S+ co con tko1_3 tko1_2 tko1_1 tko1_0 vdd vss tk_cmp_sg13g2_c$")
        ff = {m.group(1): m.group(2) for m in re.finditer(r"(?m)^xf(\w+) (\S+) .* sg13g2_dfrbpq_1$", t)}
        order = self.pins["sg13g2_dfrbpq_1"]
        pin = lambda name, p: re.search(r"(?m)^xf%s (.*) sg13g2_dfrbpq_1$" % name, t).group(1).split()[order.index(p)]
        # on the clock the other set decides on (its own next decision begins then): the bit's a
        # buffer later, the tag's, whose gate takes its time too, two
        self.assertEqual([pin(x, "CLK") for x in ("be", "ue", "bo", "uo")], ["ka1", "ka2", "kb1", "kb2"])
        self.assertRegex(t, r"(?m)^xdka1 ka1 ca vdd vss sg13g2_buf_1$")
        self.assertRegex(t, r"(?m)^xdka2 ka2 ka1 vdd vss sg13g2_buf_1$")
        self.assertRegex(t, r"(?m)^xdkb1 kb1 cb vdd vss sg13g2_buf_1$")
        self.assertEqual(sorted(ff), ["be", "bo", "ue", "uo"])
        # a flip-flop takes its set's wire as it is, two symbols after the strobe
        self.assertEqual([pin(x, "D") for x in ("be", "bo", "ue", "uo")], ["ce", "co", "te", "to"])

    def test_the_two_comparators_of_a_kind_share_two_wires_and_one_keeper(self):
        t = self.text
        for kind in "klh":
            for par in "eo":
                wire = ("c" if kind == "k" else kind) + par
                # its ports in turn: p n ckb en enb, then the two wires
                got = [tuple(m.split()[6:8]) for m in re.findall(r"(?m)^x%s%s\d .*$" % (kind, par), t)]
                self.assertEqual(got, [(wire, wire + "n")] * 2)
                self.assertIn("x%sk%s %s %sn vdd vss tk_cmp_sg13g2_k" % (wire[0], par, wire, wire), t)
        self.assertEqual(len(re.findall(r"(?m)^x\wk\w .* tk_cmp_sg13g2_k$", t)), 6)

    def test_a_set_s_comparators_are_let_on_by_the_other_set_s_bit(self):
        t = self.text
        en = lambda inst: tuple(re.search(r"(?m)^x%s \S+ \S+ \S+ (\S+) (\S+) " % inst, t).groups())
        # the even set's, by the odd set's bit: those for an earlier 1 while it is 1 (en high, enb low)
        for kind in "klh":
            self.assertEqual(en(kind + "e1"), ("so", "son"))
            self.assertEqual(en(kind + "e0"), ("son", "so"))
            self.assertEqual(en(kind + "o1"), ("se", "sen"))
            self.assertEqual(en(kind + "o0"), ("sen", "se"))
        # the bit both ways, each from the wire that is its opposite: no flip-flop and no multiplexer between
        order = self.pins["sg13g2_inv_2"]
        inv = lambda name: [re.search(r"(?m)^x%s (.*) sg13g2_inv_2$" % name, t).group(1).split()[order.index(p)] for p in "AY"]
        self.assertEqual((inv("se"), inv("sen")), (["cen", "se"], ["ce", "sen"]))
        self.assertEqual((inv("so"), inv("son")), (["con", "so"], ["co", "son"]))
        self.assertNotIn("mux", t)

    def test_a_decision_is_tagged_between_the_two_offset_comparators(self):
        # low: above minus the reference; high: above plus it
        self.assertRegex(self.text, r"(?m)^xle0 d00 d01 cb son so le len( tle0_\d){4} rq vss vdd vss tk_cmp_sg13g2_q$")
        self.assertRegex(self.text, r"(?m)^xhe0 d00 d01 cb son so he hen( the0_\d){4} vss rq vdd vss tk_cmp_sg13g2_q$")
        self.assertIn("vq rq vss 0.02", self.text)
        order = self.pins["sg13g2_nor2b_1"]
        got = re.search(r"(?m)^xte (.*) sg13g2_nor2b_1$", self.text).group(1).split()
        self.assertEqual((got[order.index("A")], got[order.index("B_N")], got[order.index("Y")]), ("he", "le", "te"))

    def test_without_a_history_there_is_nothing_to_select(self):
        d = engine.design_link(LinkSpec(name="tk", process="sg13g2", rate=4e9, history=0, hold_ticks=4))
        text, count, many = cmp_sg13g2.netlist("s", d, self.pins, 0.02)
        self.assertEqual(many, 6)
        self.assertNotIn("sg13g2_inv_2", count)
        self.assertEqual(count["sg13g2_tielo"], 1)
        self.assertIn(".subckt s d00 d01 hck hckb be bo ue uo td3 td2 td1 td0 wke0 wle0 whe0 wko0 wlo0 who0 vdd vss", text)
        # every comparator is always let onto its wires: its enables on the two cells that tie them
        self.assertIn("xke0 d00 d01 cb hi lo ce cen tke0_3 tke0_2 tke0_1 tke0_0 vdd vss s_c", text)

    def test_every_comparator_has_its_own_code_and_a_line_that_makes_it_take_one(self):
        t = self.text
        # four bits to a comparator, each a cell on the data line of its weight, that line's opposite
        # and the comparator's own line; what it keeps is the comparator's bit
        cells = re.findall(r"(?m)^xm(\w+)_(\d) td(\d) tn(\d) w(\w+) t(\w+)_(\d) vdd vss tk_cmp_sg13g2_m$", t)
        self.assertEqual(len(cells), 12 * 4)
        for inst, k, d, dn, w, line, bit in cells:
            self.assertEqual((k, d, dn, bit), (k,) * 4)
            self.assertEqual((w, line), (inst, inst))
        self.assertEqual(len(set(c[0] for c in cells)), 12)
        # a data line's opposite is made once, for all of them
        order = self.pins["sg13g2_inv_1"]
        for k in range(4):
            got = re.search(r"(?m)^xtn%d (.*) sg13g2_inv_1$" % k, t).group(1).split()
            self.assertEqual((got[order.index("A")], got[order.index("Y")]), ("td%d" % k, "tn%d" % k))

    def test_a_bench_gives_every_comparator_one_code_as_a_run_begins(self):
        lines = cmp_sg13g2._decide("tk_cmp_sg13g2", self.text, 1.2, 0b0110)
        self.assertEqual(lines[:4], ["vtd3 td3 0 0", "vtd2 td2 0 1.2", "vtd1 td1 0 1.2", "vtd0 td0 0 0"])
        # every comparator's own line on one source, high as the run begins and low before a symbol is counted
        self.assertRegex(lines[4], r"^vtwk twk 0 pwl\(0 1.2 \S+ 1.2 \S+ 0\)$")
        inst = lines[5].split()
        self.assertEqual(inst[0], "xdec")
        self.assertEqual(inst.count("twk"), 12)
        self.assertEqual(inst[-3:], ["vdd", "0", "tk_cmp_sg13g2"])
        self.assertEqual(inst[1:11], "d00 d01 d10 d11 hck hckb be bo ue uo".split())
        self.assertLess(cmp_sg13g2.TRIM_WRITE, 2.0 * self.design.ui)
        # the code that is given if none is: the one that leaves the twin's comparator without an offset
        self.assertEqual(cmp_sg13g2._decide("tk_cmp_sg13g2", self.text, 1.2)[:4],
                         cmp_sg13g2._decide("tk_cmp_sg13g2", self.text, 1.2, cmp_sg13g2.TRIM_ZERO)[:4])
        # a code for the plain comparators and another for those with the second pair: one after the other
        two = cmp_sg13g2._decide("tk_cmp_sg13g2", self.text, 1.2, (0b0110, 0b0101))
        self.assertEqual(two[0], "vtd3 td3 0 0")
        self.assertRegex(two[1], r"^vtd2 td2 0 1.2$")
        self.assertRegex(two[2], r"^vtd1 td1 0 pwl\(0 1.2 \S+ 1.2 \S+ 0\)$")
        self.assertRegex(two[3], r"^vtd0 td0 0 pwl\(0 0 \S+ 0 \S+ 1.2\)$")
        inst = two[-1].split()
        self.assertEqual((inst.count("twk"), inst.count("twq")), (4, 8))
        when = lambda line: [float(x) for x in re.findall(r" (\d\S*e-\d+) ", line + " ")]
        # the first lines are low before the data moves, the second ones high only after
        self.assertLess(max(when(two[4])), min(when(two[2])) + 1e-15)
        self.assertGreater(min(when(two[5])), max(when(two[2])) - 1e-15)
        self.assertLess(2 * cmp_sg13g2.TRIM_WRITE, 4.0 * self.design.ui)
        # a circuit from before the trim has neither
        old = ".subckt x d00 d01 hck hckb be bo ue uo vdd vss\n.ends"
        self.assertEqual(cmp_sg13g2._decide("x", old, 1.2), ["xdec d00 d01 hck hckb be bo ue uo vdd 0 x"])

    def test_the_transistors_counted_are_the_comparators_the_keepers_and_the_bits(self):
        devs = cmp_sg13g2.devices("s", 12)
        self.assertEqual(sum(d["count"] for d in devs), 4 * 35 + 8 * 37 + 6 * 4 + 48 * 6)
        self.assertEqual(sum(d["count"] for d in cmp_sg13g2.devices("s", 6, contexts=1)), 2 * 35 + 4 * 37 + 6 * 4 + 24 * 6)

    def test_the_link_check_does_not_take_it(self):
        from peregrine import cli
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        write_all(self.design, tmp)
        import contextlib, io
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["check", tmp, "--twin", "cmp"]), 2)
        self.assertIn("clocked", err.getvalue())

    def test_the_reference_is_set_for_the_middle_of_the_two_thresholds(self):
        from unittest import mock
        asked = []

        def found(design, twins_dir, vref, fall=False, **kw):
            # a threshold of 1.1 times the reference, 4 mV more going up and 6 mV less coming down
            asked.append(fall)
            return 1.1 * vref + (-0.006 if fall else 0.004)

        want = self.design.blocks["qor"]["v_q"]
        with mock.patch.object(cmp_sg13g2, "threshold", found):
            vref, mid, half = cmp_sg13g2.reference(self.design, "/nowhere")
        self.assertAlmostEqual(mid, want, delta=0.03 * want)
        self.assertAlmostEqual(mid, 1.1 * vref - 0.001, places=9)
        self.assertAlmostEqual(half, 0.005, places=9)
        self.assertEqual(sorted(set(asked)), [False, True])
        # set for the threshold going up it would be 5 mV lower, and the one coming down 10 mV under the block's
        self.assertLess(want / 1.1 - 0.004 / 1.1, vref)
        # a comparator whose verdict never changes has no threshold
        with mock.patch.object(cmp_sg13g2, "threshold", lambda *a, **k: None):
            self.assertEqual(cmp_sg13g2.reference(self.design, "/nowhere")[1:], (None, None))

    def test_a_comparator_s_record_says_how_far_apart_its_two_thresholds_are(self):
        from unittest import mock

        def mid(design, twins_dir, vref, level=None, corner="typical", **kw):
            # at the slow corner the two are far apart, about the same middle
            return (vref, 0.040) if corner == "slow" else (vref + (0.001 if level else 0.0), 0.005)

        given = []
        fakes = dict(resolution=lambda *a, **k: dict(least=0.005, delay=2e-10, power=2e-4, gain=1.6, t_first=4e-11),
                     reference=lambda *a, **k: (0.0246, 0.0252, 0.0049), middle=mid,
                     memory=lambda *a, **k: given.append(k.get("trim")) or (0.0, 0.00275),
                     input_capacitance=lambda *a, **k: 2.6e-15,
                     noise_estimate=lambda *a, **k: None, offsets=lambda *a, **k: None,
                     trim_table=lambda *a, **k: [0.0075 * (c - 5) for c in range(16)] + [],
                     trimmed=lambda *a, **k: None, drift=lambda *a, **k: None)
        with mock.patch.multiple(cmp_sg13g2, **fakes):
            m = cmp_sg13g2.alone(self.design, "/nowhere", log=lambda *a: None)
        # the trim's table first: everything after is measured at the code that leaves no offset
        self.assertEqual(m["trim"]["code"], 5)
        self.assertEqual(given, [5, 5])
        self.assertAlmostEqual(m["trim"]["step"], 0.0075, places=9)
        self.assertAlmostEqual(m["trim"]["high"] - m["trim"]["low"], 15 * 0.0075, places=9)
        self.assertEqual((m["vref"], m["threshold"], m["threshold_half"]), (0.0246, 0.0252, 0.0049))
        # the middle alone would say the slow corner's threshold is where it should be
        self.assertEqual(m["threshold_corners"], {"slow": 0.0246, "fast": 0.0246})
        self.assertEqual(sorted(m["threshold_apart"]), ["fast", "higher", "lower", "slow"])
        self.assertAlmostEqual(m["threshold_apart"]["slow"], 0.080, places=9)
        self.assertAlmostEqual(m["threshold_apart"]["higher"], 0.010, places=9)
        # one that was not found has none
        with mock.patch.multiple(cmp_sg13g2, **dict(fakes, middle=lambda *a, **k: (None, None))):
            m = cmp_sg13g2.alone(self.design, "/nowhere", log=lambda *a: None)
        self.assertEqual(set(m["threshold_apart"].values()), {None})


@unittest.skipUnless(HAVE_PDK and ngspice.available(), "needs PDK_ROOT, ngspice and openvaf-r")
class TestCmpTwinOnNgspice(unittest.TestCase):
    """A comparator on its own, and the decision path of a lane for one strobe
    position, with the PDK's models: three or four minutes."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        cls.ip = os.path.join(cls.tmp, "saker")
        cls.design = engine.design_link(LinkSpec(name="saker", process="sg13g2", rate=4e9, hold_ticks=4))
        write_all(cls.design, cls.ip)
        cls.twins = os.path.join(cls.ip, "twins")
        os.makedirs(cls.twins)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_it_decides_either_way_after_either_verdict(self):
        seq = [0.05, -0.05, -0.05, 0.05, 0.05, -0.015, 0.015]
        got = cmp_sg13g2.simulate_one(self.design, self.twins, seq)
        self.assertEqual(got["q"], [1, 0, 0, 1, 1, 0, 1])
        # within its half of the clock, and the first stage well before that
        self.assertTrue(50e-12 < got["delay"][1] < self.design.ui, got["delay"])
        self.assertTrue(10e-12 < got["t_first"][1] < 80e-12, got["t_first"])
        self.assertTrue(1.0 < got["gain"][1] < 4.0, got["gain"])
        self.assertTrue(50e-6 < got["power"] < 400e-6, got["power"])

    def test_an_offset_comparator_s_threshold_is_about_its_reference(self):
        got = cmp_sg13g2.threshold(self.design, self.twins, 0.025)
        self.assertAlmostEqual(got, 0.025, delta=0.01)
        # and a plain one's is at nothing
        self.assertAlmostEqual(cmp_sg13g2.threshold(self.design, self.twins, 0.0, offset=False, span=0.04), 0.0,
                               delta=0.004)

    def test_the_threshold_coming_down_is_little_under_the_one_going_up(self):
        mid, half = cmp_sg13g2.middle(self.design, self.twins, 0.025)
        self.assertAlmostEqual(mid, 0.025, delta=0.01)
        # what a verdict leaves behind: under a millivolt in the twin, and a step of this search is 1.6 mV
        self.assertTrue(0.0 <= half < 0.003, half)

    def test_the_selection_is_right_where_the_two_contexts_disagree(self):
        pins = stdcell_sg13g2.cell_pins()
        text = cmp_sg13g2.netlist("saker_cmp_sg13g2", self.design, pins, 0.0246)[0]
        got = cmp_sg13g2.selection(self.design, self.twins, "saker_cmp_sg13g2", text, symbols=40)
        self.assertGreater(got["opposite"], 10)
        self.assertGreater(got["near"], 5)
        self.assertEqual((got["wrong"], got["tags_wrong"], got["counted"]), (0, 0, 28), got)
        # a set's bit is on its wires within a symbol or so of its clock, with the other set's
        # comparators a little later, and before those can have a verdict of their own
        self.assertTrue(100e-12 < got["verdict"] < 1.6 * self.design.ui, got["verdict"])
        self.assertGreater(got["selects"], got["verdict"])
        self.assertGreater(got["spare"], 0.0)
        self.assertTrue(cmp_sg13g2.chosen(got))

    def test_an_input_is_a_femtofarad_or_so(self):
        c = cmp_sg13g2.input_capacitance(self.design, self.twins)
        self.assertTrue(0.2e-15 < c < 3e-15, c)

    def test_a_draw_of_the_transistors_errors_moves_the_threshold(self):
        got = [cmp_sg13g2.threshold(self.design, self.twins, 0.0, seed=k, offset=False, span=0.16, steps=33)
               for k in (11, 12, 13, 11)]
        self.assertTrue(all(g is not None for g in got), got)
        self.assertGreater(max(got) - min(got), 2e-3)
        # and a seed draws the same comparator again
        self.assertEqual(got[0], got[3])

    def test_the_lane_decides_its_bits(self):
        # an integrator's twin of about the size this link's comes out at, without the run that sizes it
        with open(os.path.join(self.twins, "saker_dint_sg13g2.json"), "w") as f:
            json.dump(dict(size=dict(units=1, c_int=11.5e-15, w_rst=5.6e-6)), f)
        pins = stdcell_sg13g2.cell_pins()
        text, _, many = cmp_sg13g2.netlist("saker_cmp_sg13g2", self.design, pins, 0.03)
        lane = cmp_sg13g2.Lane(self.design, self.ip, "saker", bits=40, c_load=3.6e-15)
        self.assertAlmostEqual(lane.c_int, 7.9e-15)
        run = lane.run("saker_cmp_sg13g2", text, -7 * self.design.tick, self.twins)
        self.assertEqual((run["wrong"], run["counted"]), (0, 28), run)
        self.assertEqual(run["tags_wrong"], 0, run)
        # the clock buffers take their time; a right template and a wrong one are tens of millivolts apart
        self.assertTrue(40e-12 < run["arrive"] < 200e-12, run["arrive"])
        self.assertGreater(run["margin"], 0.03)
        self.assertTrue(1e-3 < run["power"] < 5e-3, run["power"])
        self.assertTrue(cmp_sg13g2.good(run))

    def test_the_lane_takes_the_integrator_s_twin(self):
        other = os.path.join(self.tmp, "none")
        os.makedirs(os.path.join(other, "twins"))
        with self.assertRaisesRegex(ValueError, "integrator's twin"):
            cmp_sg13g2.Lane(self.design, other, "saker")


if __name__ == "__main__":
    unittest.main()
