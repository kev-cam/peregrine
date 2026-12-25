# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The views of a transceiver macro: that the six files agree with each other,
and that the tools a chip is built with take them and keep clear of the
inductors."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from peregrine import macro
from peregrine.cli import main

LIB = os.path.join(os.environ.get("PDK_ROOT", ""), "ihp-sg13g2", "libs.ref", "sg13g2_stdcell")
VERILATOR = shutil.which("verilator") or ("/usr/local/src/verilator/bin/verilator"
                                           if os.path.exists("/usr/local/src/verilator/bin/verilator") else None)

TOP = """module top (clk, rst_n, d, q, lock);
  input clk, rst_n; input [7:0] d; output [7:0] q; output lock;
  wire [7:0] txd, rxd; wire rxc, busy;
%s
  d2d_serdes u_serdes (.ref_clk(clk), .rst_n(rst_n), .tx_data(txd), .rx_data(rxd), .rx_clk(rxc), .lock(lock),
                       .train_req(rst_n), .train_busy(busy));
%s
endmodule
""" % ("\n".join("  sg13g2_dfrbpq_1 t%d (.CLK(clk), .D(d[%d]), .RESET_B(rst_n), .Q(txd[%d]));" % (i, i, i) for i in range(8)),
       "\n".join("  sg13g2_dfrbpq_1 r%d (.CLK(rxc), .D(rxd[%d]), .RESET_B(rst_n), .Q(q[%d]));" % (i, i, i) for i in range(8)))

PNR = """set lib %(lib)s
read_lef $lib/lef/sg13g2_tech.lef
read_lef $lib/lef/sg13g2_stdcell.lef
read_lef %(lef)s
read_liberty $lib/lib/sg13g2_stdcell_typ_1p20V_25C.lib
read_liberty %(liberty)s
read_verilog top.v
link_design top
create_clock -name clk -period 40 [get_ports clk]
initialize_floorplan -die_area {0 0 900 500} -core_area {20 20 880 480} -site CoreSite
foreach {layer xo xp yo yp} {Metal1 0 0.48 0 0.42  Metal2 0 0.48 0 0.42  Metal3 0 0.48 0 0.42
                             Metal4 0 0.48 0 0.42  Metal5 0 0.48 0 0.42
                             TopMetal1 1.64 3.28 1.64 3.28  TopMetal2 2.0 4.0 2.0 4.0} {
  make_tracks $layer -x_offset $xo -x_pitch $xp -y_offset $yo -y_pitch $yp
}
place_macro -macro_name u_serdes -location {200 120} -orientation R0
cut_rows -halo_width_x 6 -halo_width_y 6
place_pins -hor_layers Metal3 -ver_layers Metal2
add_global_connection -net VDD -pin_pattern {^VDD$} -power
add_global_connection -net VSS -pin_pattern {^VSS$} -ground
global_connect
set_voltage_domain -name CORE -power VDD -ground VSS
define_pdn_grid -name grid -voltage_domains CORE
add_pdn_stripe -grid grid -layer Metal1 -width 0.44 -followpins
add_pdn_stripe -grid grid -layer TopMetal1 -width 4.0 -pitch 60 -offset 10
add_pdn_stripe -grid grid -layer TopMetal2 -width 6.0 -pitch 60 -offset 10
add_pdn_connect -grid grid -layers {Metal1 TopMetal1}
add_pdn_connect -grid grid -layers {TopMetal1 TopMetal2}
define_pdn_grid -macro -name mgrid -instances u_serdes -halo {5 5 5 5}
add_pdn_connect -grid mgrid -layers {TopMetal1 TopMetal2}
pdngen
global_placement -density 0.3
detailed_placement
set_routing_layers -signal Metal2-Metal5
global_route
detailed_route
write_def out.def
puts "PNR DONE"
"""


def read(*path):
    with open(os.path.join(*path)) as f:
        return f.read()


def put(text, *path):
    with open(os.path.join(*path), "w") as f:
        f.write(text)


def klayout_db():
    try:
        import klayout.db as db
        return db
    except ImportError:
        return None


class TestMacroViews(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin_macro_")
        cls.ip = os.path.join(cls.tmp, "d2d")
        with open(os.devnull, "w") as null:
            import contextlib
            with contextlib.redirect_stdout(null):
                assert main(["gen", "--name", "d2d", "--process", "sg13g2", "--rate", "200M", "--length", "2m",
                             "--word", "8", "--ser", "tree", "--des", "tree", "--output", cls.ip]) == 0
        cls.rec = macro.write(cls.ip, bidir=True, inductors=[180.0])
        cls.dir = os.path.join(cls.ip, "macro")
        cls.lef = read(cls.dir, "d2d_serdes.lef")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_six_views_and_their_record(self):
        self.assertEqual(sorted(os.listdir(self.dir)), ["d2d_serdes.cdl", "d2d_serdes.gds", "d2d_serdes.json",
                                                        "d2d_serdes.lef", "d2d_serdes.lib", "d2d_serdes.sv",
                                                        "d2d_serdes_bb.v"])
        rec = json.loads(read(self.dir, "d2d_serdes.json"))
        self.assertEqual((rec["word"], rec["rate"], rec["ref_mhz"], rec["bidir"]), (8, 200e6, 25.0, True))
        self.assertEqual(rec["size_um"], [560.0, 260.0])
        # it says what it is not
        self.assertIn("not characterised", rec["status"]["liberty"])
        self.assertIn("no circuit", rec["status"]["gds"])
        self.assertTrue(any("clock multiplier" in m for m in rec["status"]["missing"]))
        for f in ("d2d_serdes.lef", "d2d_serdes.lib", "d2d_serdes_bb.v", "d2d_serdes.cdl"):
            self.assertIn("do not exist yet", read(self.dir, f))

    def test_the_views_have_the_same_pins(self):
        want = ["ref_clk", "rst_n"] + ["tx_data[%d]" % i for i in range(8)] + ["rx_data[%d]" % i for i in range(8)] + \
               ["rx_clk", "lock", "train_req", "train_busy", "pad_p", "pad_n"]
        self.assertEqual(re.findall(r"^  PIN (\S+)", self.lef, re.M), want + ["VDD", "VSS"])
        cdl = read(self.dir, "d2d_serdes.cdl")
        self.assertEqual(re.search(r"^\.SUBCKT d2d_serdes (.*)$", cdl, re.M).group(1).split(), want + ["VDD", "VSS"])
        bb = read(self.dir, "d2d_serdes_bb.v")
        for text in (bb, read(self.dir, "d2d_serdes.sv")):
            for pin in ("ref_clk", "rst_n", "tx_data", "rx_data", "rx_clk", "lock", "train_req", "train_busy",
                        "pad_p", "pad_n"):
                self.assertRegex(text, r"(input|output|inout)\s+(wire|logic)\s+(\[7:0\]\s+)?%s\b" % pin)
        lib = read(self.dir, "d2d_serdes.lib")
        for pin in ("ref_clk", "rst_n", "train_req", "rx_clk", "lock", "train_busy", "pad_p", "pad_n"):
            self.assertIn("pin (%s)" % pin, lib)
        self.assertEqual(len(re.findall(r"pin \(tx_data\[\d\]\)", lib)), 8)
        self.assertEqual(len(re.findall(r"pin \(rx_data\[\d\]\)", lib)), 8)

    def test_the_abstract_closes_every_layer_over_an_inductor(self):
        obs = self.lef[self.lef.index("  OBS"):]
        closed = dict(re.findall(r"LAYER (\S+) ;\n((?:      RECT [^\n]*\n)+)", obs))
        zone = self.rec["inductors"][0]["closed_um"]
        self.assertEqual(zone, [300.0, 0.0, 560.0, 260.0])                      # the coil and 40 um round it
        self.assertEqual(self.rec["inductors"][0]["coil_um"], [340.0, 40.0, 520.0, 220.0])
        for layer in ("Metal1", "Metal2", "Metal3", "Metal4", "Metal5", "TopMetal1"):
            self.assertIn("RECT 0.000 0.000 560.000 260.000 ;", closed[layer], layer)
        self.assertIn("RECT 300.000 0.000 560.000 260.000 ;", closed["TopMetal2"])
        self.assertEqual(closed["TopMetal2"].count("RECT"), 1)                  # and open over the circuits

    def test_no_pin_is_over_an_inductor(self):
        zone = self.rec["inductors"][0]["closed_um"]
        for x0, y0, x1, y1 in re.findall(r"        RECT (\S+) (\S+) (\S+) (\S+) ;", self.lef[:self.lef.index("  OBS")]):
            self.assertLessEqual(float(x1), zone[0])

    def test_two_inductors_and_none(self):
        two = macro.Plan("m", inductors=[180.0, 120.0], keepout=30.0)
        self.assertEqual(len(two.zones), 2)
        self.assertEqual(two.zones[0], (300000, 0, 540000, 240000))
        self.assertEqual(two.zones[1][0], 540000)                               # side by side, not overlapping
        self.assertEqual(two.w, 540000 + 180000)
        none = macro.Plan("m")
        self.assertEqual((none.zones, none.w, none.h), ([], 300000, 200000))
        self.assertNotIn("TopMetal2 ;", macro.lef(none)[macro.lef(none).index("  OBS"):])

    def test_a_pair_each_way(self):
        plan = macro.Plan("m", bidir=False)
        names = [n for n, d in plan.signal_ports()]
        self.assertEqual(names[-4:], ["tx_p", "tx_n", "rx_p", "rx_n"])
        self.assertNotIn("pad_p", macro.model(plan, 25.0))
        self.assertNotIn("replica", " ".join(macro.write(self.ip, name="oneway", bidir=False)["status"]["missing"]))
        for f in os.listdir(self.dir):
            if f.startswith("oneway"):
                os.unlink(os.path.join(self.dir, f))

    def test_the_layout_forbids_fill_over_an_inductor(self):
        boxes, texts = macro.gds_shapes(macro.Plan("d2d_serdes", bidir=True, inductors=[180.0]))
        nofill = sorted(layer for layer, dt, box in boxes if dt == 23 and box == (300000, 0, 560000, 260000))
        self.assertEqual(nofill, sorted([1, 5, 8, 10, 30, 50, 67, 126, 134]))     # every layer the PDK's fill script fills
        self.assertIn((189, 4, (0, 0, 560000, 260000)), boxes)
        self.assertIn("pad_p", [t[-1] for t in texts])
        db = klayout_db()
        if db is None:
            self.skipTest("no klayout.db to read the file back with")
        ly = db.Layout()
        ly.read(os.path.join(self.dir, "d2d_serdes.gds"))
        self.assertEqual(ly.top_cell().name, "d2d_serdes")
        self.assertEqual(ly.top_cell().bbox(), db.Box(0, 0, 560000, 260000))
        for layer in (1, 5, 8, 10, 30, 50, 67, 126, 134):
            region = db.Region(ly.top_cell().begin_shapes_rec(ly.layer(layer, 23)))
            self.assertEqual(region.bbox(), db.Box(300000, 0, 560000, 260000), layer)

    @unittest.skipUnless(VERILATOR, "verilator is not installed")
    def test_the_model_and_the_black_box_are_verilog(self):
        for f, extra in (("d2d_serdes.sv", ["--timing"]), ("d2d_serdes_bb.v", [])):
            r = subprocess.run([VERILATOR, "--lint-only", "-Wno-fatal", "-Wno-DECLFILENAME", "-Wno-UNDRIVEN",
                                "-Wno-UNUSEDSIGNAL", "-Wno-UNUSEDPARAM", "-Wno-ZERODLY", "-Wno-WIDTH"] + extra +
                               [os.path.join(self.dir, f)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               universal_newlines=True)
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertNotIn("%Error", r.stdout)

    @unittest.skipUnless(shutil.which("sta") and os.path.isdir(LIB), "OpenSTA or the PDK is not there")
    def test_opensta_times_both_ways_through_it(self):
        work = os.path.join(self.tmp, "sta")
        os.makedirs(work, exist_ok=True)
        put(TOP, work, "top.v")
        put("\n".join([
            "read_liberty %s/lib/sg13g2_stdcell_typ_1p20V_25C.lib" % LIB,
            "read_liberty %s" % os.path.join(self.dir, "d2d_serdes.lib"), "read_verilog top.v", "link_design top",
            "create_clock -name clk -period 40 [get_ports clk]",
            "create_clock -name rxc -period 40 [get_pins u_serdes/rx_clk]",
            "set_clock_groups -asynchronous -group clk -group rxc",
            "report_checks -path_delay max -to [get_pins u_serdes/tx_data[3]] -digits 2",
            "report_checks -path_delay max -through [get_pins u_serdes/rx_data[3]] -digits 2", ""]), work, "sta.tcl")
        out = subprocess.run(["sta", "-no_init", "-exit", "sta.tcl"], cwd=work, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, universal_newlines=True, timeout=120).stdout
        self.assertNotIn("Error", out)
        # the data sent: set up against the reference; the data received: from the recovered clock's falling edge
        self.assertRegex(out, r"-1\.00\s+39\.00\s+library setup time")
        self.assertRegex(out, r"20\.00\s+20\.00\s+clock rxc \(fall edge\)")
        self.assertRegex(out, r"2\.00\s+22\.00 [v^] u_serdes/rx_data\[3\]")
        self.assertEqual(out.count("slack (MET)"), 2)

    @unittest.skipUnless(shutil.which("openroad") and os.path.isdir(LIB) and klayout_db(),
                         "OpenROAD, the PDK or klayout.db is not there")
    def test_a_chip_round_it_keeps_clear_of_the_inductor(self):
        """Placed in a floorplan with power straps on both top metals and its
        pins routed: nothing of the chip's is over the inductor or its margin
        on any layer, and over the rest of the macro only what reaches its
        pins."""
        db = klayout_db()
        work = os.path.join(self.tmp, "pnr")
        os.makedirs(work, exist_ok=True)
        put(TOP, work, "top.v")
        put(PNR % dict(lib=LIB, lef=os.path.join(self.dir, "d2d_serdes.lef"),
                       liberty=os.path.join(self.dir, "d2d_serdes.lib")), work, "pnr.tcl")
        out = subprocess.run(["openroad", "-exit", "pnr.tcl"], cwd=work, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, universal_newlines=True, timeout=600).stdout
        self.assertIn("PNR DONE", out, out[-3000:])
        self.assertEqual(re.findall(r"Number of violations = (\d+)", out)[-1], "0")
        ly = db.Layout()
        opt = db.LoadLayoutOptions()
        opt.lefdef_config.lef_files = [os.path.join(LIB, "lef", "sg13g2_tech.lef"),
                                       os.path.join(LIB, "lef", "sg13g2_stdcell.lef"),
                                       os.path.join(self.dir, "d2d_serdes.lef")]
        opt.lefdef_config.read_lef_with_def = False
        ly.read(os.path.join(work, "out.def"), opt)
        top, dbu = ly.top_cell(), ly.dbu
        inst = [i for i in top.each_inst() if i.cell.name == "d2d_serdes"][0]
        ox, oy = inst.trans.disp.x * dbu, inst.trans.disp.y * dbu
        z = self.rec["inductors"][0]["closed_um"]
        zone = db.DBox(z[0] + ox, z[1] + oy, z[2] + ox, z[3] + oy)
        whole = db.DBox(ox, oy, ox + 560.0, oy + 260.0)
        everywhere, over_zone, over_macro = {}, {}, {}
        for li in ly.layer_indexes():
            name = ly.get_info(li).name
            it = ly.begin_shapes(top, li)
            while not it.at_end():
                cell = ly.cell(it.cell_index())
                if cell.name != "d2d_serdes" and not cell.name.startswith("sg13g2_") and name != "OUTLINE":
                    box = it.shape().bbox().transformed(it.trans()).to_dtype(dbu)
                    everywhere[name] = everywhere.get(name, 0) + 1
                    if box.overlaps(zone):
                        over_zone[name] = over_zone.get(name, 0) + 1
                    if box.overlaps(whole):
                        over_macro[name] = over_macro.get(name, 0) + 1
                it.next()
        # the chip does have straps on both top metals, and wires
        self.assertGreater(everywhere["TopMetal1"], 100)
        self.assertGreater(everywhere["TopMetal2"], 20)
        self.assertGreater(everywhere["Metal3"], 100)
        self.assertEqual(over_zone, {})
        # over the circuits: the wires to the pins at its edge, and the straps on
        # TopMetal2 that come down onto its supply pins
        self.assertEqual(sorted(over_macro), ["Metal3", "TopMetal1", "TopMetal2", "TopVia2"])
        self.assertEqual(over_macro["Metal3"], 21)
        self.assertLessEqual(over_macro["TopMetal1"], 4)                        # the landings of those vias


if __name__ == "__main__":
    unittest.main()
