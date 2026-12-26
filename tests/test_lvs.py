# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The PDK's own layout-versus-schematic check of a twin's layout
(peregrine/twin/pdk_lvs.py): what it is given, and that it tells a layout
that is the twin from one that is not."""

import json
import os
import re
import shutil
import stat
import tempfile
import unittest
from unittest import mock

from peregrine import twin
from peregrine.cli import main
from peregrine.twin import dint_sg13g2 as dint
from peregrine.twin import drv_sg13g2 as drv
from peregrine.twin import pdk_lvs, tree_layout

HAVE_PDK = bool(os.environ.get("PDK_ROOT")) and os.path.isdir(os.path.join(os.environ["PDK_ROOT"], "ihp-sg13g2"))
HAVE_LAYOUT = HAVE_PDK and tree_layout.available()
CAN_RUN = HAVE_LAYOUT and pdk_lvs.available() is None
DINT = dict(units=1, c_int=5e-15, w_rst=5.574e-6, pieces=3, c_b=55e-15)

try:
    import klayout.db as kdb
except ImportError:
    kdb = None


class TestReference(unittest.TestCase):
    """What the PDK's check is told the twin is."""

    M = "M1 out in 0 0 sg13_lv_nmos W=1U L=0.13U\nM2 out in vdd vdd sg13_lv_pmos W=2U L=0.13U\n"

    def test_the_pins_are_the_defs_and_the_two_supplies(self):
        text = pdk_lvs.reference("t", ["in", "out"], self.M)
        self.assertIn(".SUBCKT t in out vdd vss\n", text)
        self.assertTrue(text.endswith(".ENDS\n"))
        # a supply that the DEF has as a pin is not there twice
        self.assertIn(".SUBCKT t in vdd vss\n", pdk_lvs.reference("t", ["in", "VDD", "vss"], self.M))

    def test_the_twins_ground_is_the_layouts_lower_supply(self):
        text = pdk_lvs.reference("t", ["in", "out"], self.M)
        self.assertIn("M1 out in vss vss sg13_lv_nmos W=1U L=0.13U\n", text)
        self.assertIn("M2 out in vdd vdd sg13_lv_pmos W=2U L=0.13U\n", text)
        # a twin that names its ground has no net 0 to rename
        self.assertIn("M1 out in 0 0 sg13_lv_nmos", pdk_lvs.reference("t", [], self.M, ground="gnd"))

    def test_resistors_and_capacitors_are_the_pdks_devices_piece_by_piece(self):
        text = pdk_lvs.reference("t", [], self.M, [
            dict(kind="rppd", a="0", b="x", w=0.5e-6, l=1.55e-6),
            dict(kind="cap_cmim", top="out", bottom="0", w=2.3e-6, l=16.415e-6)])
        self.assertIn("R1 vss x vss rppd w=0.5u l=1.55u m=1\n", text)
        self.assertIn("C2 out vss cap_cmim w=2.3u l=16.415u m=1\n", text)
        with self.assertRaises(ValueError):
            pdk_lvs.reference("t", [], self.M, [dict(kind="rhigh", a="a", b="b", w=1e-6, l=1e-6)])

    def test_a_defs_pins(self):
        text = "COMPONENTS 1 ;\n - u1 x ;\nEND COMPONENTS\nPINS 2 ;\n - in + NET in ;\n  - out + NET out ;\nEND PINS\nNETS 1 ;\n - n1 ;\n"
        self.assertEqual(pdk_lvs.pins(text), ["in", "out"])
        self.assertEqual(pdk_lvs.pins("no pins here"), [])

    def test_the_integrators_passives(self):
        p = dint.lvs_passives(DINT)
        r = [x for x in p if x["kind"] == "rppd"]
        c = [x for x in p if x["kind"] == "cap_cmim"]
        # a unit on s and eight on b, three pieces each, and a piece at each end of the bank
        self.assertEqual(len(r), 2 + (1 + dint.RATIO) * 3)
        self.assertEqual([(x["a"], x["b"]) for x in r[:2]], [("0", "end_1"), ("0", "end_2")])
        self.assertEqual([(x["a"], x["b"]) for x in r[2:5]], [("0", "s_1_1"), ("s_1_1", "s_1_2"), ("s_1_2", "s")])
        self.assertEqual(r[-1]["b"], "b")
        self.assertEqual([(x["top"], x["bottom"]) for x in c], [("b", "0"), ("out", "0")])
        self.assertAlmostEqual(c[0]["w"], 2.3e-6)

    def test_the_drivers_resistor(self):
        p = drv.lvs_passives(dict(rs=16.2))
        self.assertEqual(len(p), drv.resistor(16.2)["pieces"])
        self.assertEqual({(x["kind"], x["a"], x["b"]) for x in p}, {("rppd", "x", "pad")})

    def test_what_a_record_says(self):
        self.assertEqual(pdk_lvs.text(dict(lvs_clean=True)), "the layout is the twin's netlist")
        self.assertEqual(pdk_lvs.text(dict(lvs_clean=False)), "the layout is NOT the twin's netlist")
        self.assertEqual(pdk_lvs.text(dict(lvs_clean=None, lvs_note="no klayout")), "not run (no klayout)")
        self.assertEqual(pdk_lvs.text(dict(drc_clean=True)), "not run")              # a record from before

    def test_a_twins_layouts(self):
        one = dict(layout=dict(dir="a_layout", stream={}))
        three = dict(layout=dict(decision=dict(dir="b_layout", stream={}), c=dict(dir="b_c_layout", stream={}),
                                 measured=dict(x=1)))
        self.assertEqual([k for k, _ in twin.layouts(one)], [None])
        self.assertEqual([k for k, _ in twin.layouts(three)], ["c", "decision"])
        self.assertEqual(twin.layouts(dict(block="drv")), [])


class TestWhichKlayout(unittest.TestCase):
    """The PDK's runner asks for KLayout 0.30.2: an older one is not used."""

    def fake(self, says):
        d = tempfile.mkdtemp(prefix="pgrin-fake-klayout-")
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        path = os.path.join(d, "klayout")
        with open(path, "w") as f:
            f.write("#!/bin/sh\necho '%s'\n" % says)
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
        return d

    def test_its_version(self):
        self.assertEqual(pdk_lvs.klayout_version(self.fake("KLayout 0.30.14")), (0, 30, 14))
        self.assertEqual(pdk_lvs.klayout_version(self.fake("KLayout 0.29")), (0, 29, 0))
        self.assertIsNone(pdk_lvs.klayout_version(self.fake("nothing of the kind")))
        self.assertIsNone(pdk_lvs.klayout_version("/no/such/directory"))

    def test_the_one_named_is_used_and_not_the_paths(self):
        d = self.fake("KLayout 0.30.2")
        with mock.patch.dict(os.environ, {"PGRIN_LVS_KLAYOUT": d}):
            self.assertEqual(pdk_lvs.klayout_dir(), d)
        with mock.patch.dict(os.environ, {"PGRIN_LVS_KLAYOUT": "/no/such/directory"}):
            self.assertIsNone(pdk_lvs.klayout_dir())

    @unittest.skipUnless(HAVE_PDK, "needs PDK_ROOT")
    def test_an_older_one_is_refused_and_the_record_says_why(self):
        with mock.patch.dict(os.environ, {"PGRIN_LVS_KLAYOUT": self.fake("KLayout 0.30.1")}):
            why = pdk_lvs.available()
            self.assertIn("KLayout 0.30.1 is older than the PDK's LVS takes (0.30.2)", why)
            work = tempfile.mkdtemp(prefix="pgrin-lvs-")
            self.addCleanup(shutil.rmtree, work, ignore_errors=True)
            for name in ("t.gds", "t.def", "t_ref.cir"):
                open(os.path.join(work, name), "w").close()
            self.assertEqual(pdk_lvs.check(work, "t"), dict(lvs_clean=None, lvs_note=why))
        with mock.patch.dict(os.environ, {"PGRIN_LVS_KLAYOUT": self.fake("KLayout 0.30.2")}):
            self.assertIsNone(pdk_lvs.available())

    @unittest.skipUnless(kdb and shutil.which("klayout"), "needs klayout and its Python module")
    def test_a_standard_cells_own_pin_names_are_not_left_for_the_blocks(self):
        """The deck is run flat: a text inside a cell would name a net of the block."""
        work = tempfile.mkdtemp(prefix="pgrin-lvs-")
        self.addCleanup(shutil.rmtree, work, ignore_errors=True)
        ly = kdb.Layout()
        m1, pin = ly.layer(8, 0), ly.layer(8, 25)
        cell, top = ly.create_cell("sg13g2_inv_1"), ly.create_cell("blk")
        cell.shapes(m1).insert(kdb.Box(0, 0, 500, 200))
        for name, x in (("A", 100), ("Y", 300), ("VDD", 400), ("vss", 450)):
            cell.shapes(pin).insert(kdb.Text(name, kdb.Trans(x, 100)))
        top.insert(kdb.CellInstArray(cell.cell_index(), kdb.Trans(0, 0)))
        top.insert(kdb.CellInstArray(cell.cell_index(), kdb.Trans(1000, 0)))
        top.shapes(m1).insert(kdb.Box(0, 300, 1500, 500))
        top.shapes(pin).insert(kdb.Text("clk", kdb.Trans(700, 400)))
        ly.write(os.path.join(work, "blk.gds"))
        self.assertTrue(pdk_lvs.view(work, "blk", os.path.join(work, "blk.gds"), os.path.join(work, "blk_lvs.gds")))
        out = kdb.Layout()
        out.read(os.path.join(work, "blk_lvs.gds"))
        texts = lambda c: sorted(s.text.string for li in out.layer_indexes() for s in c.shapes(li).each(kdb.Shapes.STexts))
        self.assertEqual(texts(out.cell("blk")), ["clk"])
        self.assertEqual(texts(out.cell("sg13g2_inv_1")), ["VDD", "vss"])
        # and nothing else is changed
        for layer in ((8, 0),):
            self.assertTrue((kdb.Region(out.cell("blk").begin_shapes_rec(out.layer(*layer)))
                             ^ kdb.Region(top.begin_shapes_rec(ly.layer(*layer)))).is_empty())

    def test_a_layout_that_is_not_there(self):
        work = tempfile.mkdtemp(prefix="pgrin-lvs-")
        self.addCleanup(shutil.rmtree, work, ignore_errors=True)
        out = pdk_lvs.check(work, "t")
        self.assertIsNone(out["lvs_clean"])
        self.assertIn("t.gds", out["lvs_note"])


@unittest.skipUnless(CAN_RUN, "needs PDK_ROOT, openroad, layopt (PGRIN_LAYOPT) and a KLayout the PDK's LVS takes: %s"
                     % (pdk_lvs.available() if HAVE_PDK else "no PDK"))
class TestOnTheIntegrator(unittest.TestCase):
    """The difference integrator laid out: transistors, the two loads of
    polysilicon and the two capacitors, by the PDK's own check."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-lvs-")
        cls.record = dint.layout(cls.tmp, "i", DINT, log=lambda *a: None)
        cls.work = os.path.join(cls.tmp, cls.record["dir"])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def again(self, passives=None, ref=None, deff=None):
        """The check on a copy of the layout, with other passives, or with the
        twin's transistors or the DEF changed by a function of their text."""
        d = tempfile.mkdtemp(prefix="pgrin-lvs-copy-")
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        for name in ("i.gds", "i.def", "i_ref.cir"):
            shutil.copy(os.path.join(self.work, name), d)
        for name, change in (("i_ref.cir", ref), ("i.def", deff)):
            if change:
                with open(os.path.join(d, name)) as f:
                    was = f.read()
                now = change(was)
                self.assertNotEqual(now, was, "the change changed nothing")
                with open(os.path.join(d, name), "w") as f:
                    f.write(now)
        out = pdk_lvs.check(d, "i", passives=dint.lvs_passives(DINT) if passives is None else passives)
        self.assertIsNone(out["lvs_note"])
        return out["lvs_clean"]

    def test_the_layout_is_the_twin(self):
        s = self.record["stream"]
        self.assertIs(s["lvs_clean"], True, s["lvs_note"])
        for name in ("i_lvs.cdl", "i_lvs.gds", "i_lvs.log"):
            self.assertTrue(os.path.getsize(os.path.join(self.work, name)) > 0, name)
        with open(os.path.join(self.work, "i_lvs.cdl")) as f:
            text = f.read()
        self.assertIn(".SUBCKT i en inp out rst tpl vbp vbq vdd vss\n", text)
        self.assertEqual(len(re.findall(r"^M\d+ ", text, re.M)), 18)
        self.assertEqual(len(re.findall(r"^R\d+ \S+ \S+ vss rppd w=0.5u l=1.55u m=1$", text, re.M)), 29)
        self.assertEqual(len(re.findall(r"^C\d+ \S+ vss cap_cmim ", text, re.M)), 2)
        with open(os.path.join(self.work, "i_lvs.log")) as f:
            self.assertIn("Netlists match", f.read())
        self.assertTrue(self.again())                       # and a copy of it, as the others below are

    def test_the_summary_says_so(self):
        self.assertEqual(pdk_lvs.text(self.record["stream"]), "the layout is the twin's netlist")

    @unittest.skipUnless(kdb, "needs the klayout Python module")
    def test_what_is_checked_has_every_shape_of_the_layout(self):
        """Only texts are taken out, and only those inside the cells."""
        a, b = kdb.Layout(), kdb.Layout()
        a.read(os.path.join(self.work, "i.gds"))
        b.read(os.path.join(self.work, "i_lvs.gds"))
        layers = {(i.layer, i.datatype) for i in a.layer_infos()}
        self.assertEqual(layers, {(i.layer, i.datatype) for i in b.layer_infos()})
        shapes = 0
        for layer, datatype in sorted(layers):
            ra = kdb.Region(a.top_cell().begin_shapes_rec(a.layer(layer, datatype)))
            rb = kdb.Region(b.top_cell().begin_shapes_rec(b.layer(layer, datatype)))
            self.assertTrue((ra ^ rb).is_empty(), (layer, datatype))
            shapes += ra.count()
        self.assertGreater(shapes, 500)

        def texts(ly, cell):
            return sorted(s.text.string for li in ly.layer_indexes() for s in cell.shapes(li).each(kdb.Shapes.STexts))
        top = b.top_cell()
        self.assertEqual(texts(b, top), texts(a, a.top_cell()))
        self.assertEqual(sorted(set(texts(b, top))), ["en", "inp", "out", "rst", "tpl", "vbp", "vbq"])
        inside = {t.upper() for c in b.each_cell() if c.cell_index() != top.cell_index() for t in texts(b, c)}
        self.assertEqual(inside, {"VDD", "VSS"})

    def test_a_transistor_of_another_width_is_found(self):
        self.assertIs(self.again(ref=lambda t: t.replace("M5 b inp ta vdd sg13_lv_pmos W=8U", "M5 b inp ta vdd sg13_lv_pmos W=7U")), False)

    def test_a_transistor_of_another_length_is_found(self):
        self.assertIs(self.again(ref=lambda t: re.sub(r"(?m)^(M12 q b to vdd sg13_lv_pmos W=\S+ L=)0\.13U$", r"\g<1>0.15U", t)),
                      False)

    def test_two_nets_exchanged_are_found(self):
        self.assertIs(self.again(ref=lambda t: t.replace("M5 b inp ta vdd", "M5 b tpl ta vdd")), False)

    def test_a_load_with_a_unit_too_few_is_found(self):
        p = dint.lvs_passives(DINT)
        last = [x for x in p if x["kind"] == "rppd"][-DINT["pieces"]:]
        self.assertIs(self.again(passives=[x for x in p if not any(x is y for y in last)]), False)

    def test_a_resistor_of_another_width_is_found(self):
        p = dint.lvs_passives(DINT)
        p[2] = dict(p[2], w=0.6e-6)
        self.assertIs(self.again(passives=p), False)

    def test_a_capacitor_of_another_size_is_found(self):
        p = dint.lvs_passives(DINT)
        p[-1] = dict(p[-1], l=2 * p[-1]["l"])
        self.assertIs(self.again(passives=p), False)

    def test_a_capacitor_on_another_net_is_found(self):
        p = dint.lvs_passives(DINT)
        p[-1] = dict(p[-1], top="q")
        self.assertIs(self.again(passives=p), False)

    def test_a_layout_without_the_resistors_and_capacitors_said_is_found(self):
        self.assertIs(self.again(passives=[]), False)

    def test_two_pins_under_each_others_names_are_found(self):
        """The same circuit, net for net, with the names of two of its pins exchanged."""
        swap = lambda t: re.sub(r"\b(en|rst)\b", lambda m: {"en": "rst", "rst": "en"}[m.group(1)], t)
        self.assertIs(self.again(ref=swap), False)

    def test_a_pin_the_layout_does_not_have_is_found(self):
        self.assertIs(self.again(deff=lambda t: re.sub(r"(?m)^(\s*-\s+)rst\b", r"\1reset", t, count=1),
                                 ref=lambda t: re.sub(r"\brst\b", "reset", t)), False)

    def test_pgrin_lvs_checks_the_layouts_an_ip_has_and_writes_it_in_their_records(self):
        ip = tempfile.mkdtemp(prefix="pgrin-lvs-ip-")
        self.addCleanup(shutil.rmtree, ip, ignore_errors=True)
        twins = os.path.join(ip, "twins")
        shutil.copytree(self.tmp, twins)
        layout = {k: v for k, v in self.record.items()}
        layout["stream"] = dict(gds="i.gds", picture="i.png", drc_clean=True)           # as a record from before has it
        with open(os.path.join(twins, "i.json"), "w") as f:
            json.dump(dict(block="dint", process="sg13g2", size=DINT, layout=layout), f)
        with open(os.path.join(twins, "other.json"), "w") as f:
            json.dump(dict(block="drv", process="sg13g2", size=dict(rs=16.2)), f)      # a twin that was not laid out
        lines = []
        with mock.patch("builtins.print", lambda *a: lines.append(" ".join(str(x) for x in a))):
            self.assertEqual(main(["lvs", ip]), 0)
        self.assertEqual(len(lines), 2)
        self.assertRegex(lines[0], r"^  i +the PDK's LVS: the layout is the twin's netlist$")
        self.assertEqual(lines[-1], "The PDK's LVS: 1 of 1 layouts are their twins' netlists.")
        with open(os.path.join(twins, "i.json")) as f:
            self.assertIs(json.load(f)["layout"]["stream"]["lvs_clean"], True)
        # a layout that is not its twin: the command says so and fails
        with open(os.path.join(twins, "i_layout", "i_ref.cir")) as f:
            was = f.read()
        with open(os.path.join(twins, "i_layout", "i_ref.cir"), "w") as f:
            f.write(was.replace("W=8U", "W=9U", 1))
        with mock.patch("builtins.print", lambda *a: lines.append(" ".join(str(x) for x in a))):
            self.assertEqual(main(["lvs", ip]), 1)
        self.assertEqual(lines[-1], "The PDK's LVS: 0 of 1 layouts are their twins' netlists.")
        with open(os.path.join(twins, "i.json")) as f:
            self.assertIs(json.load(f)["layout"]["stream"]["lvs_clean"], False)

    def test_pgrin_lvs_on_an_ip_without_layouts(self):
        ip = tempfile.mkdtemp(prefix="pgrin-lvs-ip-")
        self.addCleanup(shutil.rmtree, ip, ignore_errors=True)
        os.makedirs(os.path.join(ip, "twins"))
        lines = []
        with mock.patch("builtins.print", lambda *a: lines.append(" ".join(str(x) for x in a))):
            self.assertEqual(main(["lvs", ip]), 1)
        self.assertIn("No twin of", lines[-1])


if __name__ == "__main__":
    unittest.main()
