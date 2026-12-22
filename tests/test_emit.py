# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The emitted model: the files, and that other tools accept them."""

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from peregrine import engine
from peregrine.cli import main
from peregrine.emit import write_all
from peregrine.emit.vams import emit_blocks, matcher_names
from peregrine.spec import LinkSpec


def analog_files(texts):
    return sorted(f for f, t in texts.items() if re.search(r"^\s*analog\b", t, re.M))


class TestEmit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        cls.design = engine.design_link(LinkSpec(name="kite"))
        cls.files = write_all(cls.design, cls.tmp)
        cls.texts = emit_blocks(cls.design)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_every_model_file_carries_the_license_tag(self):
        # as the sources of pgrin do; the tag sits in the comment at the top
        for fname, text in self.texts.items():
            top = text.split("\n`", 1)[0].split("\nmodule", 1)[0]
            self.assertIn("// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0\n", top, fname)
            self.assertIn("// SPDX-FileCopyrightText: 2026 D. Kevin Cameron\n", top, fname)
            self.assertIn("COMMERCIAL.md", top, fname)

    def test_the_repository_is_tagged_as_its_license_says(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "LICENSE")) as f:
            text = f.read()
        self.assertTrue(text.startswith("Required Notice: Copyright (c) 2026 D. Kevin Cameron\n"))
        self.assertIn("# PolyForm Noncommercial License 1.0.0\n\n"
                      "<https://polyformproject.org/licenses/noncommercial/1.0.0>", text)
        # the default terms, said the same in the notice and in COMMERCIAL.md
        with open(os.path.join(root, "COMMERCIAL.md")) as f:
            terms = f.read()
        notice = " ".join(l[len("Required Notice: "):] for l in text.splitlines() if l.startswith("Required Notice: "))
        self.assertIn("a royalty of 0.5% of Silicon Revenue if paid within one year after that revenue is "
                      "received, 2.5% if paid later.", notice)
        self.assertIn("- **0.5%** of that amount, if paid within one year", terms)
        self.assertIn("- **2.5%** of that amount, if paid later.", terms)
        self.assertNotIn("no default terms", terms)
        missing = []
        for d, _, files in os.walk(root):
            if ".git" in d.split(os.sep) or "__pycache__" in d:
                continue
            for name in files:
                if name.endswith(".py") or name in ("pgrin", "pyproject.toml"):
                    with open(os.path.join(d, name)) as f:
                        head = f.read(400)
                    if "SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0" not in head:
                        missing.append(os.path.relpath(os.path.join(d, name), root))
        self.assertEqual(missing, [])

    def test_every_name_carries_the_ip_name(self):
        for f in self.files:
            self.assertTrue(os.path.basename(f).startswith("kite") or f.startswith("vamos/"), f)
        for f, text in self.texts.items():
            for mod in re.findall(r"^module\s+(\w+)", text, re.M):
                self.assertTrue(mod.startswith("kite_"), (f, mod))

    def test_blocks_are_either_analog_or_digital(self):
        # An analog block has no digital behaviour; a digital block and a
        # structural module have no analog block.
        for f in analog_files(self.texts):
            self.assertTrue(f.endswith(".vams"))
            self.assertIsNone(re.search(r"\b(always|initial|reg)\b", self.texts[f]), f)
            self.assertIsNone(re.search(r"\b(cross|timer|transition|absdelay)\s*\(", self.texts[f]), f)
        for f in self.texts:
            if f.endswith(".v"):
                self.assertNotIn("analog", self.texts[f].split("module", 1)[1], f)

    def test_one_matcher_per_symbol_and_context(self):
        self.assertEqual([m[2] for m in matcher_names(self.design)], ["00", "01", "10", "11"])
        rx = self.texts["kite_rx.vams"]
        for sfx in ("00", "01", "10", "11"):
            self.assertIn("kite_pred%s u_pred%s" % (sfx, sfx), rx)
            self.assertIn("u_dint%s" % sfx, rx)
        # Rising edges are matched late, falling edges early, the rest on time.
        self.assertIn("u_pred01 (.ph0(ph_l[0])", rx)
        self.assertIn("u_pred10 (.ph0(ph_e[0])", rx)
        self.assertIn("u_pred00 (.ph0(ph_n[0])", rx)

    def test_record_holds_the_templates_that_were_emitted(self):
        with open(os.path.join(self.tmp, "kite.json")) as f:
            rec = json.load(f)
        self.assertEqual(rec["spec"]["name"], "kite")
        for sfx, lv in rec["templates"].items():
            text = self.texts["kite_pred%s.vams" % sfx]
            for i, v in enumerate(lv):
                m = re.search(r"parameter real l%d\s*=\s*([-+.\deE]+);" % i, text)
                self.assertAlmostEqual(float(m.group(1)), v, places=8)
        # A record can be turned back into the same design.
        again = engine.design_link(LinkSpec(**rec["spec"]))
        self.assertEqual(again.blocks["tgen"]["coarse"], rec["blocks"]["tgen"]["coarse"])

    def test_check_refuses_an_ip_from_another_design(self):
        from peregrine.check import load
        self.assertEqual(load(self.tmp)[0], "kite")
        other = os.path.join(self.tmp, "other")
        os.makedirs(other)
        with open(os.path.join(self.tmp, "kite.json")) as f:
            rec = json.load(f)
        rec["templates"]["01"][3] += 0.01
        with open(os.path.join(other, "kite.json"), "w") as f:
            json.dump(rec, f)
        with self.assertRaisesRegex(ValueError, "generate it again"):
            load(other)

    def test_harness_drives_control_inputs_hard(self):
        # Real gates on a control input need a low source resistance.
        with open(os.path.join(self.tmp, "vamos", "vcsAD.init")) as f:
            self.assertIn("map_by_node r=20 node=*;", f.read())

    def test_history_zero_has_two_matchers(self):
        texts = emit_blocks(engine.design_link(LinkSpec(name="kite", history=0)))
        self.assertEqual(sorted(f for f in texts if "_pred" in f), ["kite_pred00.vams", "kite_pred01.vams"])
        self.assertIn(".m1(d01), .m0(d00)", texts["kite_rx.vams"])

    def test_cli_gen_writes_the_same_tree(self):
        out = os.path.join(self.tmp, "cli")
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(main(["gen", "--name", "kite", "--rate", "16G", "-o", out]), 0)
        self.assertIn("estimated BER", said.getvalue())
        for f in self.files:
            self.assertTrue(os.path.isfile(os.path.join(out, f)), f)
            with open(os.path.join(out, f)) as a, open(os.path.join(self.tmp, f)) as b:
                self.assertEqual(a.read(), b.read(), f)
        with contextlib.redirect_stderr(io.StringIO()) as said:
            self.assertEqual(main(["gen", "--name", "0bad", "-o", out]), 2)
        self.assertIn("must be a Verilog identifier", said.getvalue())

    @unittest.skipUnless(shutil.which("openvaf-r"), "openvaf-r not on PATH")
    def test_analog_blocks_compile_with_openvaf(self):
        compile_analog(self, self.tmp, self.texts)

    @unittest.skipUnless(shutil.which("iverilog"), "iverilog not on PATH")
    def test_digital_and_structural_modules_elaborate(self):
        elaborate(self, self.tmp, self.texts, "kite_tb")


def compile_analog(case, tmp, texts):
    for f in analog_files(texts):
        src = os.path.join(tmp, "vams", f)
        run = subprocess.run(["openvaf-r", src, "-o", os.path.join(tmp, f + ".osdi")],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        case.assertEqual(run.returncode, 0, "%s:\n%s" % (f, run.stdout))


def elaborate(case, tmp, texts, top):
    # The analog blocks are stood in for by their port shells.
    vams = os.path.join(tmp, "vams")
    srcs = [os.path.join(vams, f) for f in sorted(texts) if f not in analog_files(texts)]
    srcs.append(os.path.join(tmp, "vamos", "shells.v"))
    links = []
    for s in srcs:
        if s.endswith(".vams"):
            link = os.path.join(tmp, os.path.basename(s)[:-5] + "_link.v")
            shutil.copy(s, link)
            links.append(link)
        else:
            links.append(s)
    run = subprocess.run(["iverilog", "-g2005", "-s", top, "-o", os.path.join(tmp, "tb.vvp")]
                         + links, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         universal_newlines=True)
    case.assertEqual(run.returncode, 0, run.stdout)


class TestEmitWithNeighbours(unittest.TestCase):
    """A lane generated with crosstalk: its channel holds the neighbouring
    lanes and its testbench drives them."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        cls.design = engine.design_link(LinkSpec(name="harrier", channel="ucie-a", xtalk_db=-23.0))
        cls.files = write_all(cls.design, cls.tmp)
        cls.texts = emit_blocks(cls.design)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_channel_has_a_neighbour_on_each_side(self):
        chan = self.texts["harrier_chan.vams"]
        self.assertIn("module harrier_chan (a, b, a1, a2);", chan)
        b = self.design.blocks["chan"]
        self.assertGreater(b["cm"], 0.0)
        self.assertGreater(b["lm"], 0.0)
        n = b["n"]
        # Every section couples the lane to both neighbours, by its
        # capacitance at both ends and by its inductance.
        self.assertEqual(len(re.findall(r"I\(\w+, \w+\) <\+ ddt\(0\.5 \* cmseg", chan)), 4 * n)
        self.assertEqual(chan.count("+ lmseg * I("), 4 * n)
        # A lane keeps its capacitance: what couples comes off what goes to ground.
        self.assertEqual(chan.count("(cseg - 2.0 * cmseg)"), 2 * n)
        self.assertEqual(chan.count("(cseg - cmseg)"), 4 * n)
        # Without neighbours the channel is the one line.
        plain = emit_blocks(engine.design_link(LinkSpec(name="harrier", channel="ucie-a")))
        self.assertIn("module harrier_chan (a, b);", plain["harrier_chan.vams"])
        self.assertNotIn("cmseg", plain["harrier_chan.vams"])
        self.assertNotIn("PGRIN_XSKEW_FS", plain["harrier_tb.vams"])

    def test_the_testbench_drives_the_neighbours(self):
        tb = self.texts["harrier_tb.vams"]
        for want in ("harrier_tx   u_tx1", "harrier_tx   u_tx2", ".a1(pad_x1), .a2(pad_x2)",
                     "`PGRIN_XSKEW_FS", "xlfsr[8] ^ xlfsr[4]", "`ifndef PGRIN_HOLD"):
            self.assertIn(want, tb)
        with open(os.path.join(self.tmp, "vamos", "cells.sp")) as f:
            self.assertIn(".subckt harrier_chan_cell a b a1 a2", f.read())

    def test_record_and_report_say_what_the_neighbours_cost(self):
        with open(os.path.join(self.tmp, "harrier.json")) as f:
            rec = json.load(f)
        self.assertAlmostEqual(rec["report"]["vtf"]["xtalk_nyq"], -23.0, places=6)
        self.assertGreater(rec["report"]["xtalk"]["v_worst"], 0.0)
        self.assertEqual(rec["spec"]["xtalk_db"], -23.0)
        self.assertGreater(rec["spec"]["xtalk_c"], 0.0)
        with open(os.path.join(self.tmp, "harrier.md")) as f:
            text = f.read()
        for want in ("Neighbouring lanes", "crosstalk -23.0 dB", "A lane may be off"):
            self.assertIn(want, text)
        # The record gives the same design again: the coupling in it stands.
        from peregrine.check import load
        name, _, again = load(self.tmp)
        self.assertEqual(name, "harrier")
        self.assertAlmostEqual(again.report["q_min"], self.design.report["q_min"], places=9)

    def test_cli_takes_a_crosstalk_level_or_a_coupling(self):
        out = os.path.join(self.tmp, "cli")
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(main(["gen", "--channel", "ucie-a", "--xtalk-db", "-23",
                                   "--lane-skew", "0.07", "-o", out]), 0)
        self.assertIn("ucie_a_nrz_16g:", said.getvalue())
        self.assertIn("crosstalk -23.0 dB", said.getvalue())
        self.assertIn("a lane may be off", said.getvalue())
        self.assertTrue(os.path.isfile(os.path.join(out, "vams", "ucie_a_nrz_16g_chan.vams")))
        with contextlib.redirect_stderr(io.StringIO()) as said:
            self.assertEqual(main(["gen", "--channel", "ucie-a", "--xtalk-db", "-23",
                                   "--xtalk-c", "10p", "-o", out]), 2)
        self.assertIn("not both", said.getvalue())

    @unittest.skipUnless(shutil.which("openvaf-r"), "openvaf-r not on PATH")
    def test_analog_blocks_compile_with_openvaf(self):
        compile_analog(self, self.tmp, self.texts)

    @unittest.skipUnless(shutil.which("iverilog"), "iverilog not on PATH")
    def test_digital_and_structural_modules_elaborate(self):
        elaborate(self, self.tmp, self.texts, "harrier_tb")


if __name__ == "__main__":
    unittest.main()
