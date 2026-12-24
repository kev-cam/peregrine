# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The cells a twin draws for the standard cells' rows, their placement as
DEF, and the layouts of the line driver and the comparators made of them."""

import os
import re
import shutil
import struct
import tempfile
import unittest

from peregrine import engine
from peregrine.spec import LinkSpec
from peregrine.twin import cmp_sg13g2 as cmp
from peregrine.twin import drv_sg13g2 as drv
from peregrine.twin import ngspice, row_layout, rows, tree_layout

HAVE_PDK = bool(os.environ.get("PDK_ROOT")) and os.path.isdir(
    os.path.join(os.environ["PDK_ROOT"], "ihp-sg13g2"))
HAVE_LAYOUT = HAVE_PDK and tree_layout.available()
SIZE = dict(n_up=51, n_dn=16, rs=16.2, last_up=5.0, last_dn=5.5)


def hobby():
    return engine.design_link(LinkSpec(name="saker", process="sg13g2", rate=4e9, hold_ticks=4))


def boxes(cell, layer):
    return [s[1:] for s in cell.shapes if s[0] == layer]


def overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


class TestFingers(unittest.TestCase):
    def test_a_device_is_cut_into_fingers_that_fit_its_strip(self):
        self.assertEqual(rows.fingers(1e-6, "p"), (1, 1000))
        self.assertEqual(rows.fingers(3e-6, "p"), (3, 1000))
        self.assertEqual(rows.fingers(1e-6, "n"), (2, 500))
        self.assertEqual(rows.fingers(2e-6, "n"), (3, 665))

    def test_the_width_drawn_is_on_the_grid_and_near_the_one_asked_for(self):
        for w in (0.3e-6, 0.43e-6, 1.49e-6, 5.22e-6, 10.44e-6):
            for kind in "pn":
                n, each = rows.fingers(w, kind)
                self.assertEqual(each % rows.GRID, 0)
                self.assertLessEqual(each, rows.W_P_MAX if kind == "p" else rows.W_N_MAX)
                self.assertLess(abs(rows.drawn(w, kind) - w), n * 2.6e-9)

    def test_more_fingers_than_the_fewest_can_be_asked_for(self):
        self.assertEqual(rows.fingers(3e-6, "p"), (3, 1000))
        self.assertEqual(rows.fingers(3e-6, "p", 4), (4, 750))
        with self.assertRaisesRegex(ValueError, "does not fit"):
            rows.fingers(3e-6, "p", 2)
        with self.assertRaisesRegex(ValueError, "narrower"):
            rows.fingers(1e-6, "n", 4)

    def test_a_finger_narrower_than_a_contact_is_refused(self):
        with self.assertRaises(ValueError):
            rows.fingers(0.15e-6, "n")


class TestGroups(unittest.TestCase):
    def test_an_inverter_has_its_supplies_outside_and_its_output_between(self):
        g = rows.inverter("a", "y", 2e-6, 1e-6)
        self.assertEqual(g["gates"], ["a", "a"])
        self.assertEqual(g["kinds"], ["pn", "pn"])
        self.assertEqual(g["p"], ["vdd", "y", "vdd"])
        self.assertEqual(g["n"], ["vss", "y", "vss"])

    def test_an_inverter_with_more_fingers_above_than_below(self):
        g = rows.inverter("a", "y", 10.44e-6, 5.22e-6)
        self.assertEqual(g["kinds"], ["pn"] * 8 + ["p"] * 2)
        self.assertEqual(g["n"][-2:], [None, None])
        self.assertEqual((g["wp"], g["wn"]), (1045, 650))

    def test_transistors_share_a_column_where_one_ends_on_the_net_the_next_begins_on(self):
        g = rows.group(p=[(1, "da", "tl", "p"), (1, "tl", "db", "n")], wp=1000)
        self.assertEqual(g["p"], ["da", "tl", "db"])
        self.assertEqual(g["gates"], ["p", "n"])
        self.assertEqual(g["kinds"], ["p", "p"])

    def test_the_strip_is_broken_where_they_do_not(self):
        g = rows.group(n=[(1, "vss", "a", "x"), (1, "b", "vss", "y")], wn=500)
        self.assertEqual(g["n"], ["vss", "a", "b", "vss"])
        self.assertEqual(g["kinds"], ["n", "", "n"])
        self.assertEqual(g["gates"], ["x", None, "y"])

    def test_a_gate_over_both_strips_is_one_net(self):
        with self.assertRaises(ValueError):
            rows.group(p=[(1, "vdd", "y", "a")], n=[(1, "vss", "y", "b")], wp=600, wn=300)


class TestStrip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cell = rows.strip("t", [
            rows.inverter("a", "y", 2e-6, 1e-6),
            rows.group(p=[(1, "da", "tl", "p"), (1, "tl", "db", "n")], wp=1000),
            rows.group(n=[(3, "xa", "vss", "da")], wn=665),
            dict(gates=["vss", None, "vdd"], kinds=["p", "", "n"], p=["a", "bd", None, None],
                 n=[None, None, "a", "bd"], wp=600, wn=300),
            rows.group(p=[(1, "q", "vdd", "qb"), (1, "vdd", "qb", "q")], n=[(1, "q", "vss", "qb"), (1, "vss", "qb", "q")],
                       wp=300, wn=300, lp=260, ln=520)])

    def test_it_is_a_whole_number_of_sites_wide_and_a_row_high(self):
        self.assertEqual(self.cell.width % rows.SITE, 0)
        self.assertEqual(self.cell.height, rows.H)

    def test_everything_is_on_the_grid(self):
        for s in self.cell.shapes:
            self.assertTrue(all(v % rows.GRID == 0 for v in s[1:]), s)

    def test_it_has_the_rows_rails_ties_and_well(self):
        w = self.cell.width
        self.assertIn((0, -rows.RAIL, w, rows.RAIL), boxes(self.cell, "Metal1"))
        self.assertIn((0, rows.H - rows.RAIL, w, rows.H + rows.RAIL), boxes(self.cell, "Metal1"))
        self.assertIn((-240, rows.NWELL_Y, w + 240, rows.H + 390), boxes(self.cell, "NWell"))
        self.assertEqual(sorted(t[2] for t in self.cell.texts), ["VDD", "VSS"])

    def test_every_pin_is_a_strip_of_metal2_that_holds_two_of_the_routers_tracks(self):
        self.assertTrue(self.cell.pins)
        for name, shapes in self.cell.pins.items():
            self.assertEqual(len(shapes), 1, name)
            layer, x0, y0, x1, y1 = shapes[0]
            self.assertEqual(layer, "Metal2")
            self.assertEqual(x1 - x0, 200)
            self.assertGreaterEqual((x1 - x0) * (y1 - y0), 144000)        # Mn.d
            # a via of the router's on a track: 95 nm either way, the metal 50 nm past it
            tracks = [y for y in range(420, rows.H, 420) if y0 + 145 <= y <= y1 - 145]
            self.assertGreaterEqual(len(tracks), 2, name)

    def test_pins_are_far_enough_apart_for_metal2(self):
        strips = [s[0][1:] for s in self.cell.pins.values()]
        for i, a in enumerate(strips):
            for b in strips[i + 1:]:
                grown = (a[0] - 209, a[1] - 209, a[2] + 209, a[3] + 209)
                self.assertFalse(overlap(grown, b), (a, b))

    def test_each_pin_has_one_via_down_to_its_first_metal(self):
        vias = boxes(self.cell, "Via1")
        self.assertEqual(len(vias), len(self.cell.pins))
        m1 = boxes(self.cell, "Metal1")
        for v in vias:
            self.assertTrue(any(s[0][1] <= v[0] and v[2] <= s[0][3] and s[0][2] <= v[1] - 50 and v[3] + 50 <= s[0][4]
                                for s in self.cell.pins.values()), v)
            self.assertTrue(any(m[0] <= v[0] - 10 and v[2] + 10 <= m[2] and m[1] <= v[1] - 50 and v[3] + 50 <= m[3]
                                for m in m1), v)

    def test_a_pin_knows_its_net(self):
        self.assertEqual(set(self.cell.nets()), {"a", "y", "da", "db", "tl", "p", "n", "xa", "bd", "q", "qb"})
        self.assertEqual(len(self.cell.pins_of("xa")), 2)
        self.assertEqual(len(self.cell.pins_of("a")), 3)      # the inverter's gates as one, and the gate's two columns

    def test_columns_on_a_supply_reach_their_rail_and_are_not_pins(self):
        self.assertNotIn("vdd", self.cell.nets())
        self.assertNotIn("vss", self.cell.nets())
        m1 = boxes(self.cell, "Metal1")
        self.assertTrue(any(m[1] == rows.RAIL and m[2] - m[0] == 2 * rows.COL for m in m1))
        self.assertTrue(any(m[3] == rows.H - rows.RAIL and m[2] - m[0] == 2 * rows.COL for m in m1))

    def test_a_gate_on_a_rail_is_joined_to_it(self):
        m1 = boxes(self.cell, "Metal1")
        self.assertTrue(any(m[1] == rows.RAIL and m[3] == rows.PAD_Y[1] for m in m1))          # the PMOS gate on vss
        self.assertTrue(any(m[1] == rows.PAD_Y[0] and m[3] == rows.H - rows.RAIL for m in m1))  # the NMOS gate on vdd

    def test_a_longer_gate_is_drawn_longer(self):
        poly = boxes(self.cell, "GatPoly")
        self.assertTrue(any(p[2] - p[0] == 520 for p in poly))
        self.assertTrue(any(p[2] - p[0] == 260 for p in poly))

    def test_the_strips_are_as_wide_as_their_fingers(self):
        act = boxes(self.cell, "Activ")
        self.assertIn(1000, [a[3] - a[1] for a in act if a[1] == rows.P_BOT])
        self.assertIn(665, [a[3] - a[1] for a in act if a[3] == rows.N_TOP])

    def test_what_does_not_fit_is_refused(self):
        with self.assertRaises(ValueError):
            rows.strip("x", [dict(gates=["a"], kinds=["p"], p=["y", "vdd"], n=[None, None], wp=1200, wn=300)])
        with self.assertRaises(ValueError):
            rows.strip("x", [dict(gates=["a"], kinds=["p"], p=["y", None], n=[None, None], wp=600, wn=300)])
        with self.assertRaises(ValueError):       # a gate on a rail over a column of the other strip
            rows.strip("x", [dict(gates=["vss"], kinds=["p"], p=["a", "b"], n=["c", None], wp=600, wn=300)])
        with self.assertRaises(ValueError):
            rows.Cell("x", 480).box("Metal1", 0, 0, 163, 200)


class TestFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cell = rows.strip("inv", [rows.inverter("a", "y", 0.6e-6, 0.3e-6)])

    def test_gds_holds_every_rectangle_and_the_rails_names(self):
        data = rows.gds([self.cell])
        kinds, at = [], 0
        while at < len(data):
            size, kind = struct.unpack(">HH", data[at:at + 4])
            kinds.append(kind)
            at += size
        self.assertEqual(at, len(data))
        self.assertEqual(kinds.count(0x0800), len(self.cell.shapes))
        self.assertEqual(kinds.count(0x0C00), 2)
        self.assertEqual(kinds[-1], 0x0400)
        self.assertIn(b"inv", data)

    def test_lef_has_the_pins_the_rails_and_the_metal_to_keep_off(self):
        text = rows.lef([self.cell])
        self.assertIn("MACRO inv", text)
        self.assertIn("SITE CoreSite ;", text)
        self.assertIn("SIZE %.3f BY 3.780 ;" % (self.cell.width / 1000.0), text)
        for pin in self.cell.pins:
            self.assertIn("PIN %s\n" % pin, text)
        self.assertEqual(text.count("LAYER Metal2 ;"), len(self.cell.pins))
        self.assertIn("USE POWER", text)
        self.assertIn("USE GROUND", text)
        obs = text[text.index("OBS"):]
        self.assertIn("LAYER Metal1 ;", obs)
        self.assertNotIn("LAYER Metal2 ;", obs)

    def test_stack_puts_vias_between_every_two_metals(self):
        c = rows.Cell("s", 4800)
        n = rows.stack(c, 480, 480, 1440, 1440, "Metal2", "Metal5")
        self.assertEqual(n, 4)
        self.assertEqual(len(boxes(c, "Via2")), 4)
        self.assertEqual(len(boxes(c, "Via4")), 4)
        self.assertEqual(len(boxes(c, "Via1")), 0)
        self.assertEqual(len(boxes(c, "Metal3")), 1)


class TestPlacement(unittest.TestCase):
    def test_rows_are_flipped_in_turn_and_start_on_whole_sites(self):
        where, core = row_layout.place([[("a", "A"), 2, ("b", "B")], [("c", "A")]], {"A": 960, "B": 1440})
        self.assertEqual(where["a"], ("A", row_layout.MARGIN_X, row_layout.MARGIN_Y, "N"))
        self.assertEqual(where["b"][1], row_layout.MARGIN_X + 960 + 2 * rows.SITE)
        self.assertEqual(where["c"][2:], (row_layout.MARGIN_Y + rows.H, "FS"))
        self.assertEqual(core, (960 + 960 + 1440, 2 * rows.H))

    def test_a_cell_that_is_not_whole_sites_wide_is_refused(self):
        with self.assertRaises(ValueError):
            row_layout.place([[("a", "A")]], {"A": 1000})

    def test_ports_are_on_the_dies_edge_on_a_track(self):
        core = (9600, 2 * rows.H)
        layer, x, y, hx, hy = row_layout.port("left", 1000, core)
        self.assertEqual((layer, x), ("Metal3", row_layout.PIN[0] // 2))
        self.assertEqual(y % 420, 0)
        layer, x, y, hx, hy = row_layout.port("top", 1000, core)
        self.assertEqual(layer, "Metal2")
        self.assertEqual(x % 480, 0)
        self.assertEqual(y, core[1] + 2 * row_layout.MARGIN_Y - row_layout.PIN[0] // 2)

    def test_the_def_has_rows_components_pins_and_nets(self):
        where, core = row_layout.place([[("a", "A"), ("b", "B")]], {"A": 960, "B": 1440})
        text = row_layout.placed_def("top", where, core, {"n1": [("a", "y_1"), ("b", "a_1")], "in": [("a", "a_1")]},
                                     {"in": ("left", 1890)})
        self.assertIn("DESIGN top ;", text)
        self.assertIn("ROW ROW_0 CoreSite %d %d N DO 5 BY 1 STEP 480 0 ;" % (row_layout.MARGIN_X, row_layout.MARGIN_Y), text)
        self.assertIn("- a A + FIXED ( %d %d ) N ;" % (row_layout.MARGIN_X, row_layout.MARGIN_Y), text)
        self.assertIn("- n1 ( a y_1 ) ( b a_1 ) + USE SIGNAL ;", text)
        self.assertIn("- in ( PIN in ) ( a a_1 ) + USE SIGNAL ;", text)
        self.assertIn("- in + NET in + DIRECTION INOUT + USE SIGNAL + LAYER Metal3", text)

    def test_a_net_with_one_end_is_refused(self):
        where, core = row_layout.place([[("a", "A")]], {"A": 960})
        with self.assertRaises(ValueError):
            row_layout.placed_def("top", where, core, {"n1": [("a", "y_1")]}, {})

    def test_a_twins_netlist_becomes_its_transistors_alone(self):
        text = (".subckt inv a y vdd vss\nxp y a vdd vdd sg13_lv_pmos w=2e-06 l=1.3e-07 ng=2 m=1\n"
                "xn y a vss vss sg13_lv_nmos w=1e-06 l=1.3e-07 ng=2 m=1\n.ends\n"
                ".subckt top d q vdd vss\nvx r vss 0.1\nx1 d m vdd vss inv\nx2 m q vdd vss inv\n.ends\n")
        ref = row_layout.reference(text, pdk_root="/nowhere").splitlines()
        self.assertEqual(len(ref), 4)
        self.assertEqual(ref[0], "M1 m d vdd vdd sg13_lv_pmos W=2U L=0.13U")
        self.assertEqual(ref[3], "M4 q m vss vss sg13_lv_nmos W=1U L=0.13U")


class TestDriverCells(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        (cls.pre, cls.out), cls.where, cls.ends = drv.layout_cells("d", SIZE)

    def test_the_resistor_is_pieces_no_shorter_than_the_rules_allow(self):
        r = drv.resistor(16.2)
        self.assertEqual(r["pieces"], 13)
        self.assertGreaterEqual(r["l"], drv.RPPD_L_MIN)
        self.assertAlmostEqual(r["r"], 16.2, delta=0.06)
        self.assertEqual(drv.resistor(20.13)["pieces"], 10)
        self.assertAlmostEqual(round(drv.resistor(16.2)["l"] / 5e-9), drv.resistor(16.2)["l"] / 5e-9, places=6)

    def test_the_pre_driver_has_a_pin_on_every_net_of_it(self):
        self.assertEqual(set(self.pre.nets()), {"d", "a", "bu", "cu", "gu", "bd", "cd", "gd"})

    def test_the_output_stage_has_a_gate_for_every_finger(self):
        gates = [p for p in boxes(self.out, "GatPoly") if p[2] - p[0] == rows.L_MIN]
        self.assertEqual(len(gates), SIZE["n_up"] + SIZE["n_dn"])
        self.assertEqual(sorted(self.out.pins), ["gd", "gu"])
        self.assertEqual(len(boxes(self.out, "Activ")), 3)        # the two ties' and the one the fingers are on

    def test_its_resistor_is_drawn_piece_by_piece(self):
        r = drv.resistor(SIZE["rs"])
        self.assertEqual(len(boxes(self.out, "PolyRes")), r["pieces"])
        self.assertEqual(len(self.ends), r["pieces"])
        for b in boxes(self.out, "PolyRes"):
            self.assertEqual((b[2] - b[0], b[3] - b[1]), (int(round(r["w"] * 1e9)), int(round(r["l"] * 1e9))))

    def test_the_lines_current_has_metal2_to_metal5_together(self):
        for name in ("vsw", "x", "pad"):
            layer, x, y = self.where[name]
            for metal in rows.METALS[1:]:
                self.assertTrue(any(b[0] <= x <= b[2] and b[1] <= y <= b[3] for b in boxes(self.out, metal)), (name, metal))
        # at their narrowest the bars of the node between the switches are 2 x 330 nm on four layers
        bars = [b for b in boxes(self.out, "Metal5") if b[3] - b[1] == 330]
        self.assertGreaterEqual(len(bars), 4)

    def test_the_twins_netlist_carries_the_wiring_a_layout_was_found_to_have(self):
        bare = drv.netlist("d", SIZE, 0.4, dialect="ngspice")
        self.assertNotIn("rwu", bare)
        wired = drv.netlist("d", dict(SIZE, wiring=dict(r_up=5.4, r_dn=2.7, c={"pad": 9.5e-15, "gu": 2.1e-14})), 0.4,
                            dialect="ngspice")
        self.assertIn("rwu xu x 5.4", wired)
        self.assertIn("rwd xd x 2.7", wired)
        self.assertIn("cw_pad pad 0 9.5e-15", wired)
        self.assertIn("xup vsw gu xu 0", wired)
        self.assertEqual(row_layout.reference(bare, "/nowhere").count("\n"), 16)

    def test_the_pre_drivers_transistors_are_as_wide_as_they_are_drawn(self):
        for line in drv.netlist("d", SIZE, 0.4, dialect="ngspice").splitlines():
            m = re.match(r"x(\w+) .* sg13_lv_([np])mos w=(\S+) l=\S+ ng=(\d+)", line)
            if m and m.group(1) not in ("up", "dn"):
                n, each = int(m.group(4)), float(m.group(3)) / int(m.group(4)) * 1e9
                self.assertAlmostEqual(each, round(each / 5.0) * 5.0, places=3)
                self.assertLessEqual(each, rows.W_P_MAX if m.group(2) == "p" else rows.W_N_MAX)


def inverter_cell(name="i"):
    """An inverter, and beside it three PMOS with the supply all round them, for room:
    what Hand's tests wire."""
    return rows.strip(name, [dict(rows.group(p=[(1, "vdd", "y", "a")], n=[(1, "vss", "y", "a")], wp=600, wn=300),
                                  name="inv"),
                             dict(rows.group(p=[(3, "vdd", "vdd", "vss")], wp=600), name="room")], pins=False)


class TestHand(unittest.TestCase):
    """Wires drawn inside a cell by hand, and the checks on them."""

    def wired(self, cell=None):
        cell = cell or inverter_cell()
        h = rows.Hand(cell)
        y = h.column("y", h.cols("y")[0], tracks=(2, 7))
        a = h.gate("a", h.pads("a")[0], at=h.rails("inv")[0])
        return cell, h, y, a

    def test_a_cell_left_unpinned_lists_its_columns_and_pads(self):
        c = inverter_cell()
        self.assertEqual(c.pins, {})
        self.assertEqual(boxes(c, "Metal2") + boxes(c, "Via1"), [])
        self.assertEqual(sorted((k["net"], k["side"], k["rail"]) for k in c.cols if k["group"] == "inv"),
                         [("vdd", "p", True), ("vss", "n", True), ("y", "n", False), ("y", "p", False)])
        self.assertEqual([(k["net"], k["group"], len(k["at"])) for k in c.pads], [("a", "inv", 1)])
        # as drawn with pins, but for them
        pinned = rows.strip("i", [rows.group(p=[(1, "vdd", "y", "a")], n=[(1, "vss", "y", "a")], wp=600, wn=300),
                                  rows.group(p=[(3, "vdd", "vdd", "vss")], wp=600)])
        self.assertEqual(sorted(boxes(c, "Activ") + boxes(c, "GatPoly")), sorted(boxes(pinned, "Activ") + boxes(pinned, "GatPoly")))

    def test_one_strip_joins_a_net_s_column_above_and_below(self):
        cell, h, y, a = self.wired()
        strip = [w for w in h.wires if w[5] == "y"][0]
        self.assertEqual((strip[3] - strip[1], strip[0]), (200, 2))
        # from the track of the NMOS column's via to that of the PMOS column's, with room for a via on each
        self.assertEqual((strip[2], strip[4]), (2 * rows.TRACK - rows.REACH, 7 * rows.TRACK + rows.REACH))
        self.assertEqual(sorted(v[2] for v in h.vias if v[3] == "y"), [rows.VIA_N, rows.VIA_P])

    def test_a_gate_s_strip_can_stand_over_the_column_beside_its_pad(self):
        cell, h, y, a = self.wired()
        self.assertEqual(a, h.rails("inv")[0])
        self.assertGreaterEqual(abs(a - y) - 200, rows.SPACE)           # far enough from the output's strip
        pad = h.pads("a")[0]
        self.assertTrue(pad["x0"] <= a - rows.REACH and a + rows.REACH <= pad["x1"])
        # where it stood over its own gate, the two strips would be 55 nm apart
        h2 = rows.Hand(inverter_cell())
        h2.column("y", h2.cols("y")[0], tracks=(2, 7))
        h2.gate("a", h2.pads("a")[0])
        self.assertTrue(any("a and y 55 nm apart on Metal2" in f or "y and a 55 nm apart on Metal2" in f for f in h2.faults()),
                        h2.faults())

    def test_a_finished_drawing_goes_into_the_cell(self):
        cell, h, y, a = self.wired()
        h.pad("y", 5, y, pin="y")
        h.pad("a", 4, a, pin="a")
        self.assertEqual(h.faults(), [])
        h.done()
        self.assertEqual(sorted(cell.pins), ["a", "y"])
        self.assertEqual({r[0] for rs in cell.pins.values() for r in rs}, {"Metal3"})
        self.assertEqual(len(boxes(cell, "Via1")), 3)
        self.assertEqual(len(boxes(cell, "Via2")), 2)
        self.assertEqual(sorted(set(o[0] for o in cell.obs)), ["Metal2"])
        self.assertEqual(set(cell.marks), {"a", "y"})
        self.assertEqual(sorted(set(w[5] for w in cell.wires)), ["a", "y"])
        # a pad holds one of the router's Metal4 tracks with room for its via
        for rs in cell.pins.values():
            x0, x1 = rs[0][1], rs[0][3]
            self.assertGreaterEqual(x1 - x0, rows.LEAST)
            self.assertTrue(any(x0 + rows.REACH <= g <= x1 - rows.REACH for g in range(0, cell.width, rows.ACROSS)))

    def test_a_net_in_two_pieces_is_found(self):
        cell, h, y, a = self.wired()
        # the gate has its strip and the output its own, but a second piece of the output hangs alone
        h.trunk("y", 5, [], to=[y - 400, y + 400])
        self.assertTrue(any("y is in 2 pieces" in f for f in h.faults()), h.faults())
        with self.assertRaisesRegex(ValueError, "y is in 2 pieces"):
            h.done()

    def test_a_column_left_out_is_found(self):
        cell = inverter_cell()
        h = rows.Hand(cell)
        h.column("y", h.cols("y")[0], side="n")
        h.gate("a", h.pads("a")[0], at=h.rails("inv")[0])
        self.assertTrue(any("y is in 2 pieces" in f for f in h.faults()), h.faults())

    def test_a_via_needs_its_metal_around_it(self):
        cell, h, y, a = self.wired()
        h.trunk("y", 4, [y])                    # the output's strip is there on track 4
        self.assertEqual(h.faults(), [])
        h.trunk("a", 7, [a])                    # the gate's strip does not reach track 7
        self.assertTrue(any("a via of a" in f and "no Metal2 around it" in f for f in h.faults()), h.faults())

    def test_two_nets_too_near_on_a_track_are_found(self):
        cell, h, y, a = self.wired()
        h.trunk("y", 4, [y], grow=-1)
        h.trunk("a", 4, [a])
        self.assertTrue(any("on Metal3" in f for f in h.faults()), h.faults())

    def test_a_wire_keeps_half_the_rule_from_the_cells_edge(self):
        cell, h, y, a = self.wired()
        h.trunk("y", 4, [y], to=[cell.width - 50])
        self.assertTrue(any("too near the cell's edge" in f for f in h.faults()), h.faults())

    def test_metal4_joins_two_tracks_and_metal5_goes_over(self):
        cell, h, y, a = self.wired()
        x = h.on_grid(y + 600)
        far = x + 2 * rows.ACROSS
        self.assertEqual(x % rows.ACROSS, 0)
        h.trunk("y", 2, [y], to=[x])
        h.trunk("y", 7, [y], to=[x])
        h.link("y", x, (2, 7), pin="y")
        # a second piece of the net further along, joined to the first over everything between
        h.trunk("y", 4, [], to=[far - 200, far + 200])
        h.link("y", far, (4,), to=(2, 7))
        self.assertTrue(any("y is in 2 pieces" in f for f in h.faults()), h.faults())
        h.over("y", 5, [x, far])
        self.assertEqual(h.faults(), [])
        h.done()
        self.assertEqual([r[0] for r in cell.pins["y"]], ["Metal4"])
        self.assertEqual(len(boxes(cell, "Via3")), 3)
        self.assertEqual(len(boxes(cell, "Via4")), 2)
        self.assertEqual(len(boxes(cell, "Metal5")), 1)

    def test_a_cell_is_drawn_the_other_way_round(self):
        cell, h, y, a = self.wired()
        h.pad("y", 5, y, pin="y")
        h.done()
        m = rows.mirror_x(cell, "im")
        self.assertEqual((m.name, m.width), ("im", cell.width))
        self.assertEqual(sorted((s[0], cell.width - s[3], s[2], cell.width - s[1], s[4]) for s in cell.shapes), sorted(m.shapes))
        self.assertEqual(m.pins["y"][0][1], cell.width - cell.pins["y"][0][3])
        self.assertEqual(rows.mirror_x(m, cell.name).shapes, cell.shapes)
        self.assertEqual(m.marks["y"][1], cell.width - cell.marks["y"][1])


class TestComparatorCells(unittest.TestCase):
    """A comparator's cell, wired by hand."""

    @classmethod
    def setUpClass(cls):
        cls.plain = cmp.layout_cell("c")
        cls.low = cmp.layout_cell("l", None, ("rq", "vss"))
        cls.high = cmp.layout_cell("h", None, ("vss", "rq"))

    def metal(self, cell, net):
        """How much metal a net has on each layer: {layer: nm2}."""
        out = {}
        for layer, x0, y0, x1, y1, n in cell.wires:
            if n == net:
                out[layer] = out.get(layer, 0) + (x1 - x0) * (y1 - y0)
        return out

    def test_the_router_is_left_the_inputs_the_clock_the_enables_and_the_two_wires(self):
        self.assertEqual(sorted(self.plain.pins), ["ckb", "en", "enb", "n", "p", "q", "qn"])
        self.assertEqual(sorted(self.low.pins), ["ckb", "en", "enb", "n", "p", "q", "qn", "rq"])
        for c in (self.plain, self.low):
            self.assertEqual({p: c.pins[p][0][0] for p in ("q", "qn")}, {"q": "Metal4", "qn": "Metal4"})
            self.assertEqual({c.pins[p][0][0] for p in c.pins if p not in ("q", "qn")}, {"Metal3"})
            # the two wires' pins stand on the router's tracks
            self.assertEqual([(c.pins[p][0][1] + 100) % rows.ACROSS for p in ("q", "qn")], [0, 0])

    def test_every_other_net_is_drawn_in_the_cell(self):
        inside = set(w[5] for w in self.plain.wires)
        self.assertEqual(inside, {"p", "n", "ckb", "en", "enb", "q", "qn", "ck", "tl", "da", "db", "xa", "xb", "oa", "ob",
                                  "sa", "na", "sb", "nb", "vp", "vn"})
        self.assertEqual(rows.Hand(self.plain).cols("vss"), [])

    def test_each_pair_has_one_column_for_the_tails_current(self):
        for cell, pairs in ((self.plain, 1), (self.low, 2)):
            at = lambda net: sorted(c["x"] for c in cell.cols if c["net"] == net and c["group"] == "pair")
            # a pair is three columns of the PMOS strip, a contact pitch apart: da, tl, db
            self.assertEqual(len([x for x in at("tl") if x - 510 in at("da") and x + 510 in at("db")]), pairs)
            self.assertEqual((len(at("da")), len(at("tl")), len(at("db"))), (pairs,) * 3)

    def test_an_offset_comparators_reference_is_one_gate_the_other_on_the_rail(self):
        for c in (self.low, self.high):
            self.assertEqual(len(c.pins["rq"]), 1)
        self.assertNotEqual(self.low.pins["rq"], self.high.pins["rq"])
        self.assertEqual(self.low.width, self.high.width)
        self.assertGreater(self.low.width, self.plain.width)

    def test_what_hangs_on_one_side_hangs_on_the_other(self):
        # a first-stage output, the node above it, the second stage's output and the two inverters
        # after it have as much metal on each layer on one side as on the other
        for cell in (self.plain, self.low, self.high):
            for a, b in (("da", "db"), ("xa", "xb"), ("oa", "ob")):
                self.assertEqual(self.metal(cell, a), self.metal(cell, b), (cell.name, a, b))
                self.assertGreater(sum(self.metal(cell, a).values()), 0)

    def test_the_two_sides_columns_are_images_about_the_pair(self):
        for cell in (self.plain, self.low):
            core = lambda net: sorted(c["x"] for c in cell.cols if c["net"] == net and c["group"][:-1] in ("pre", "cc", "tail", "pai"))
            axis = (min(core("oa")) + max(core("ob"))) / 2.0
            for a, b in (("oa", "ob"), ("xa", "xb"), ("da", "db")):
                self.assertEqual([axis - x for x in core(a)], [x - axis for x in reversed(core(b))], (cell.name, a))

    def test_no_wire_goes_over_the_cell_above_metal4(self):
        self.assertEqual({w[0] for w in self.plain.wires}, {"Metal2", "Metal3", "Metal4"})
        self.assertEqual(sorted(w[5] for w in self.plain.wires if w[0] == "Metal4"), ["q", "qn"])

    def test_the_cells_gates_are_the_twins_fingers(self):
        for cell, text in ((self.plain, cmp.comparator("c")), (self.low, cmp.comparator("q", True))):
            gates = len([p for p in boxes(cell, "GatPoly") if p[1] != rows.PAD_Y[0] or p[3] != rows.PAD_Y[1]])
            self.assertEqual(gates, sum(int(m.group(1)) for m in re.finditer(r" ng=(\d+) ", text)))

    def test_a_size_the_cell_is_not_drawn_for_is_refused(self):
        with self.assertRaisesRegex(ValueError, "drawn for w_on in 3 fingers"):
            cmp.layout_cell("x", dict(w_on=1e-6))
        with self.assertRaisesRegex(ValueError, "as wide as each other"):
            cmp.layout_cell("x", dict(w_mid=0.5e-6))

    def test_the_keeper_is_a_cell_of_its_own_with_the_two_wires_as_pins(self):
        k = cmp.layout_keeper("k")
        self.assertEqual(sorted(k.pins), ["q", "qn"])
        self.assertEqual(k.width % rows.SITE, 0)
        self.assertLess(k.width, 3000)
        # its gates are long: weak inverters
        long_ = [p for p in boxes(k, "GatPoly") if p[2] - p[0] in (260, 520)]
        self.assertEqual(len(long_), 4)

    def test_a_group_is_mirrored_by_turning_its_lists_round(self):
        g = rows.group(p=[(1, "vdd", "y", "a")], n=[(2, "vss", "y", "a")], wp=600, wn=300, lp=[130, 260], ln=130)
        m = rows.mirror(g)
        self.assertEqual(m["n"], ["vss", "y", "vss"])
        self.assertEqual(m["p"], [None, "y", "vdd"])
        self.assertEqual(m["kinds"], ["n", "pn"])
        self.assertEqual(m["lp"], [260, 130])
        self.assertEqual(rows.mirror(m), g)

    def test_the_narrowest_transistor_is_as_wide_as_a_contact_needs(self):
        widths = [float(w) for w in re.findall(r" w=(\S+) ", cmp.comparator("c") + cmp.keeper("k"))]
        self.assertGreaterEqual(min(widths), 0.3e-6 - 1e-12)
        self.assertIn("l=5.2e-07", cmp.keeper("k"))


@unittest.skipUnless(HAVE_LAYOUT, "needs PDK_ROOT, openroad and layopt (PGRIN_LAYOPT)")
class TestDriverLayout(unittest.TestCase):
    """The line driver laid out, and the circuit extracted from it."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-drvlay-")
        cls.design = hobby()
        cls.record = drv.layout(cls.tmp, "d", SIZE, 0.4, log=lambda *a: None)
        with open(os.path.join(cls.tmp, cls.record["file"])) as f:
            cls.deck = f.read()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_it_is_wired_without_a_violation(self):
        self.assertEqual(self.record["violations"], 0)
        self.assertAlmostEqual(self.record["core"][1], 3.78e-6, places=9)
        self.assertLess(self.record["core"][0], 80e-6)

    def test_its_transistors_are_the_twins(self):
        x = self.record["extracted"]
        self.assertTrue(x["matches"])
        self.assertEqual(x["transistors"], 16)
        self.assertEqual(x["poly_resistors"], drv.resistor(SIZE["rs"])["pieces"])
        self.assertGreaterEqual(x["fingers"], SIZE["n_up"] + SIZE["n_dn"] + 14)

    def test_the_circuit_has_the_twins_ports_its_supplies_and_the_pdks_resistor(self):
        self.assertIn(".subckt d_layout d pad", self.deck)
        self.assertIn("vsw vsw 0 0.4", self.deck)
        self.assertEqual(len(re.findall(r"^xr\d+ \S+ \S+ vss rppd ", self.deck, re.M)), drv.resistor(SIZE["rs"])["pieces"])
        self.assertIn("rn_pad pad ", self.deck)

    def test_a_finger_is_its_share_of_the_whole_transistor(self):
        up = re.findall(r"sg13_lv_nmos w=(\S+)u l=0.13u ng=(\d+) m=(\S+) ", self.deck)
        self.assertIn(("102", "51", "%.12g" % (1.0 / 51)), up)
        for w, ng, m in up:
            self.assertAlmostEqual(float(m) * int(ng), 1.0, places=9)

    def test_the_wiring_of_each_net_is_known(self):
        c = self.record["extracted"]["wiring_of"]
        for net in drv.WIRED:
            self.assertGreater(c[net], 0.0, net)
        self.assertGreater(c["x"], c["gd"])

    @unittest.skipUnless(shutil.which("klayout"), "klayout not on PATH")
    def test_the_design_rules_are_kept(self):
        self.assertTrue(self.record["stream"]["drc_clean"])
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, self.record["dir"], self.record["stream"]["picture"])))

    @unittest.skipUnless(ngspice.available(), "ngspice or openvaf-r not found")
    def test_its_wiring_adds_to_the_output_resistance(self):
        bare = drv.resistance(self.design, self.tmp, "d", SIZE)
        laid = drv.resistance(self.design, self.tmp, "d", SIZE, layout=self.deck)
        self.assertGreater(laid["r_low"], bare["r_low"] + 1.0)
        self.assertGreater(laid["r_high"], bare["r_high"] + 2.0)
        self.assertLess(laid["r_high"], bare["r_high"] + 10.0)
        self.assertGreater(laid["c_low"], bare["c_low"])


@unittest.skipUnless(HAVE_LAYOUT, "needs PDK_ROOT, openroad and layopt (PGRIN_LAYOPT)")
class TestComparatorLayout(unittest.TestCase):
    """The comparators laid out: the decision circuit, and one of each kind alone."""

    @classmethod
    def setUpClass(cls):
        from peregrine.twin import stdcell_sg13g2 as sc
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-cmplay-")
        cls.design = hobby()
        cls.record = cmp.layout_(cls.tmp, "c", cls.design, sc.cell_pins(None), 0.0246, log=lambda *a: None)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_decision_circuit_is_wired_and_is_the_twins(self):
        d = self.record["decision"]
        self.assertEqual(d["violations"], 0)
        self.assertTrue(d["extracted"]["matches"])
        self.assertEqual(d["extracted"]["transistors"], d["extracted"]["reference"])
        self.assertEqual(d["extracted"]["transistors"], 4 * 31 + 8 * 33 + 6 * 4 + 176)
        self.assertAlmostEqual(d["core"][1], 6 * 3.78e-6, places=9)
        # the router has the wires between the cells only
        self.assertLess(d["wire_length"], 2e-3)

    def test_the_second_column_is_drawn_the_other_way_round(self):
        with open(os.path.join(self.tmp, self.record["decision"]["dir"], "c_placed.def")) as f:
            placed = f.read()
        at = {m.group(1): (m.group(2), int(m.group(3))) for m in re.finditer(r"- (\S+) (\S+) \+ FIXED \( (\d+) \d+ \)", placed)}
        for kind, cell in (("k", "c_cc"), ("l", "c_cl"), ("h", "c_ch")):
            for par in "eo":
                left, right = at["%s%s0" % (kind, par)], at["%s%s1" % (kind, par)]
                self.assertEqual((left[0], right[0]), (cell, cell + "m"))
                self.assertLess(left[1], right[1])
        # a row's keeper and its standard cells stand between its two comparators
        self.assertTrue(at["ke0"][1] < at["cke"][1] < at["se"][1] < at["ke1"][1])
        self.assertTrue(at["he0"][1] < at["te"][1] < at["he1"][1])

    def test_it_has_its_ports_and_the_reference_as_a_source(self):
        with open(os.path.join(self.tmp, self.record["decision"]["file"])) as f:
            deck = f.read()
        self.assertIn(".subckt c_layout d00 d01 d10 d11 hck hckb be bo ue uo vdd vss", deck)
        self.assertIn("vq rq vss 0.0246", deck)
        for net in ("cb", "ce", "cen", "se", "sen", "ka1"):
            self.assertIn("rn_%s %s " % (net, net), deck)

    def test_the_wires_between_the_cells_are_short(self):
        c = self.record["decision"]["extracted"]["wiring_of"]
        for net in ("d00", "d01", "d10", "d11"):
            self.assertLess(c[net], 9e-15, net)
        # a set's two wires, and its bit on the way to the other set's comparators
        for net in ("ce", "cen", "co", "con", "le", "he"):
            self.assertLess(c[net], 10e-15, net)
        for net in ("se", "sen", "so", "son"):
            self.assertLess(c[net], 15e-15, net)

    def test_one_comparator_of_each_kind_is_laid_out_alone(self):
        for key, count in (("c", 31), ("q", 33)):
            r = self.record[key]
            self.assertTrue(r["extracted"]["matches"], key)
            self.assertEqual(r["extracted"]["transistors"], count)
            self.assertEqual(r["violations"], 0)
        with open(os.path.join(self.tmp, self.record["q"]["file"])) as f:
            self.assertIn(".subckt c_q_layout p n ckb en enb q qn rp rn vdd vss", f.read())

    def test_a_comparators_two_sides_have_the_same_wiring(self):
        # what an extractor finds on a first-stage output, on the node above it and on the second
        # stage's output is the same on both sides, to the attofarad
        for key in ("c", "q"):
            c = self.record[key]["extracted"]["wiring_of"]
            for a, b in (("da", "db"), ("xa", "xb"), ("oa", "ob")):
                self.assertAlmostEqual(c[a], c[b], delta=1e-18, msg="%s %s %s" % (key, a, b))
                self.assertGreater(c[a], 0.5e-15)

    @unittest.skipUnless(shutil.which("klayout"), "klayout not on PATH")
    def test_the_design_rules_are_kept(self):
        for key in ("decision", "c", "q"):
            self.assertTrue(self.record[key]["stream"]["drc_clean"], key)

    @unittest.skipUnless(ngspice.available(), "ngspice or openvaf-r not found")
    def test_a_laid_out_comparator_decides(self):
        decks = {}
        for key, offset in (("c", False), ("q", True)):
            with open(os.path.join(self.tmp, self.record[key]["file"])) as f:
                decks[offset] = f.read()
        got = cmp.simulate_one(self.design, self.tmp, [0.05, -0.05, 0.05, -0.05], layout=decks)
        self.assertEqual(got["q"], [1, 0, 1, 0])
        got = cmp.simulate_one(self.design, self.tmp, [0.12, -0.05, 0.12, 0.0], offset=True, vref=0.04, layout=decks)
        self.assertEqual(got["q"], [1, 0, 1, 0])

    @unittest.skipUnless(ngspice.available(), "ngspice or openvaf-r not found")
    def test_a_laid_out_comparator_has_its_threshold_where_the_twin_has(self):
        # a router's wiring had the offset comparator 18 mV off; wired by hand it is within what its
        # last verdict leaves behind
        decks = {}
        for key, offset in (("c", False), ("q", True)):
            with open(os.path.join(self.tmp, self.record[key]["file"])) as f:
                decks[offset] = f.read()
        plain = cmp.threshold(self.design, self.tmp, 0.0, offset=False, span=0.04, steps=41, layout=decks)
        self.assertLess(abs(plain), 0.006)
        zero = cmp.threshold(self.design, self.tmp, 0.0, span=0.04, steps=41, layout=decks)
        some = cmp.threshold(self.design, self.tmp, 0.03, span=0.14, steps=57, layout=decks)
        self.assertLess(abs(zero), 0.01)
        self.assertAlmostEqual(some - zero, 0.03, delta=0.008)


@unittest.skipUnless(HAVE_LAYOUT, "needs PDK_ROOT, openroad and layopt (PGRIN_LAYOPT)")
class TestComparatorLayoutWithoutHistory(unittest.TestCase):
    """A lane whose templates have no earlier symbol: one column of comparators, nothing to select."""

    def test_it_is_one_column_with_the_enables_tied(self):
        from peregrine.twin import stdcell_sg13g2 as sc
        tmp = tempfile.mkdtemp(prefix="pgrin-cmplay-")
        self.addCleanup(shutil.rmtree, tmp, True)
        design = engine.design_link(LinkSpec(name="saker", process="sg13g2", rate=4e9, history=0, hold_ticks=4))
        d = cmp.layout_(tmp, "c", design, sc.cell_pins(None), 0.0246, log=lambda *a: None)["decision"]
        self.assertEqual(d["violations"], 0)
        self.assertTrue(d["extracted"]["matches"])
        self.assertEqual(d["extracted"]["transistors"], 2 * 31 + 4 * 33 + 6 * 4 + 172)
        self.assertLess(d["core"][0], 50e-6)
        with open(os.path.join(tmp, d["dir"], "c_placed.def")) as f:
            placed = f.read()
        # no comparator drawn the other way round, and each one's enables on the two cells that tie them
        self.assertNotIn("c_ccm", placed)
        self.assertRegex(placed, r"- hi (\( \S+ \S+ \) )+")
        self.assertEqual(len(re.findall(r"\( \w+ enb \)", re.search(r"(?m)^  - lo .*$", placed).group(0))), 6)


if __name__ == "__main__":
    unittest.main()
