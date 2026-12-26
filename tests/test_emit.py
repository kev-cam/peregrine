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
from peregrine import pattern
from peregrine.emit.vams import des_latency, emit_blocks, matcher_names, ser_latency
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
            # not what .gitignore leaves out: what is built is not the repository's, and a
            # project under contrib/ may fetch other people's sources into its build directory
            if {".git", "__pycache__", "build", "dist"} & set(d.split(os.sep)):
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

    def test_the_report_says_what_the_receiver_s_own_noise_takes(self):
        with open(os.path.join(self.tmp, "kite.md")) as f:
            text = f.read()
        self.assertRegex(text, r"\| Receiver noise \| 2\.935 mV rms at a decision, \d+% of the noise for the worst "
                               r"pattern \(\d+ sigma if it were alone\): a matcher's reading 2\.045 mV "
                               r"\(455\.\d uV of reset on 20 fF at 300 K, 1\.994 mV from its bias currents\), "
                               r"the comparator 500 uV \|")
        self.assertIn("the thermal noise of the receiver's own circuits", text)
        with open(os.path.join(self.tmp, "kite.json")) as f:
            rec = json.load(f)
        self.assertEqual(rec["spec"]["c_int"], 20e-15)
        self.assertEqual(rec["blocks"]["dint"]["c"], 20e-15)
        self.assertAlmostEqual(rec["report"]["rx_noise"]["matcher"], 2.045e-3, delta=1e-6)
        # The capacitor is the block's too; the noise can be left out.
        for args, want in ((["--c-int", "5f"], "on 5 fF at 300 K"), (["--temperature", "0"], "none (temperature 0)"),
                           (["--cmp-noise", "1m", "--rx-gm", "30"], "the comparator 1 mV")):
            out = os.path.join(self.tmp, "rx")
            with contextlib.redirect_stdout(io.StringIO()) as said:
                self.assertEqual(main(["gen", "--name", "kite", "--rate", "16G", "-o", out] + args), 0)
            self.assertIn("receiver noise    ", said.getvalue())
            self.assertIn(want, said.getvalue())
        with open(os.path.join(out, "vams", "kite_dint.vams")) as f:
            self.assertIn("parameter real c     = 2e-14", f.read())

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

    def test_no_model_squares_with_pow(self):
        """A line of many sections is at a denormal number for a moment, as
        the forerunner of a first edge reaches its far pad.  pow() of the
        difference between that and a template that is exactly zero gave
        OpenVAF's model of the integrator a derivative that is not a number,
        and the simulation never got past the moment."""
        for design in (self.design, engine.design_link(LinkSpec(name="harrier", lanes=2, repair=16))):
            for fname, text in emit_blocks(design).items():
                self.assertNotIn("pow(", re.sub(r"//.*", "", text), fname)

    @unittest.skipUnless(shutil.which("openvaf-r") and shutil.which("vacask"), "openvaf-r and vacask not on PATH")
    def test_the_integrator_takes_a_denormal_input(self):
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        run = subprocess.run(["openvaf-r", os.path.join(self.tmp, "vams", "kite_dint.vams"), "-o",
                              os.path.join(tmp, "dint.osdi")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             universal_newlines=True)
        self.assertEqual(run.returncode, 0, run.stdout)
        vdd = self.design.spec.vdd
        for inp, tpl in (("tiny*tiny", "0"), ("-tiny*tiny", "0"), ("tiny*tiny", "3*tiny*tiny"), ("0", "0"), ("0.1", "0")):
            with open(os.path.join(tmp, "op.sim"), "w") as fh:
                fh.write("""the integrator with its input at %s and its template at %s
ground 0
load "dint.osdi"
load "resistor.osdi"
model r resistor
model vsrc vsource
model kite_dint kite_dint
parameters tiny=1e-160
v1 (inp 0) vsrc dc=%s
v2 (tpl 0) vsrc dc=%s
v3 (en 0) vsrc dc=%r
v4 (rst 0) vsrc dc=0
r1 (out 0) r r=1k
x1 (inp tpl en rst out) kite_dint
control
  abort always
  analysis op1 op
endc
""" % (inp, tpl, inp, tpl, vdd))
            run = subprocess.run(["vacask", "op.sim"], cwd=tmp, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 universal_newlines=True)
            self.assertEqual(run.returncode, 0, "input %s, template %s:\n%s" % (inp, tpl, run.stdout))
            self.assertNotIn("not finite", run.stdout, (inp, tpl))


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


class TestEmitModule(unittest.TestCase):
    """Three lanes on one alignment, their matchers with errors of their own."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        cls.design = engine.design_link(LinkSpec(
            name="osprey", channel="ucie-a", lanes=3, xtalk_db=-23.0, lane_skew=0.07,
            mm_offset=3e-3, mm_gain=0.02, mm_trials=20))
        cls.files = write_all(cls.design, cls.tmp)
        cls.texts = emit_blocks(cls.design)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_receiver_is_lanes_and_what_they_share(self):
        t = self.texts
        for f in ("osprey_lane.vams", "osprey_timing.vams", "osprey_loop.vams", "osprey_asmp.vams",
                  "osprey_mis0.vams", "osprey_mis1.vams", "osprey_mis2.vams"):
            self.assertIn(f, t)
        self.assertNotIn("osprey_sync.vams", t)
        self.assertNotIn("osprey_mis3.vams", t)
        rx, lane, timing = t["osprey_rx.vams"], t["osprey_lane.vams"], t["osprey_timing.vams"]
        # One delay line, one timing generator and one pair of loops...
        for block in ("osprey_vcdl", "osprey_tgen", "osprey_loop"):
            self.assertEqual(timing.count(block + " u_"), 1, block)
            self.assertNotIn(block + " u_", lane)
            self.assertNotIn(block + " u_", rx)
        self.assertEqual(rx.count("osprey_timing u_timing"), 1)
        # ...and in every lane the matchers, the decision and a sampler.
        self.assertEqual(len(re.findall(r"osprey_lane u_lane\d ", rx)), 3)
        self.assertEqual(len(re.findall(r"osprey_dint u_dint", lane)), 4)
        self.assertEqual(lane.count("osprey_des u_des"), 1)
        self.assertEqual(lane.count("osprey_asmp u_asmp"), 1)
        # A lane's share of the loop currents is a third of a lone lane's.
        sy = self.design.blocks["sync"]
        self.assertIn("gp     = %.9g " % (sy["gp"] / 3), t["osprey_asmp.vams"])
        self.assertIn("gg     = %.9g " % (sy["gg"] / 3), t["osprey_asmp.vams"])

    def test_each_lane_s_matcher_errors_are_the_ones_drawn(self):
        mod = self.design.blocks["module"]
        for lane in range(3):
            text = self.texts["osprey_mis%d.vams" % lane]
            for j, sfx in enumerate(("00", "01", "10", "11")):
                self.assertIn("parameter real o%s = %.9g;" % (sfx, mod["off"][lane][j]), text)
                self.assertIn("parameter real g%s = %.9g;" % (sfx, mod["gam"][lane][j]), text)
                self.assertIn("V(r%s) <+ (1.0 + g%s) * V(i%s) + o%s;" % ((sfx,) * 4), text)
        # The comparators and the sampler read through the errors.
        lane = self.texts["osprey_lane.vams"]
        self.assertIn("u_cmp0 (.p(r00), .n(r01)", lane)
        self.assertIn(".m1(r01), .m0(r10)", lane)
        self.assertIn("osprey_mis1 u_mis1 (.i00(d00_1)", self.texts["osprey_rx.vams"])
        # Without errors there is nothing between the integrators and the comparators.
        plain = emit_blocks(engine.design_link(LinkSpec(name="osprey", lanes=2, mm_trials=5)))
        self.assertNotIn("osprey_mis0.vams", plain)
        self.assertIn("u_cmp0 (.p(d00), .n(d01)", plain["osprey_lane.vams"])
        self.assertIn("module osprey_chan (a0, a1, b0, b1);", plain["osprey_chan.vams"])
        self.assertNotIn("cmseg", plain["osprey_chan.vams"])

    def test_the_channel_is_a_row_of_lines(self):
        chan = self.texts["osprey_chan.vams"]
        self.assertIn("module osprey_chan (a0, a1, a2, b0, b1, b2);", chan)
        n = self.design.blocks["chan"]["n"]
        # Two couplings in a row of three, at both ends of every section.
        self.assertEqual(len(re.findall(r"I\(\w+, \w+\) <\+ ddt\(0\.5 \* cmseg", chan)), 2 * 2 * n)
        # The middle line gives up twice what an end line does.
        self.assertEqual(chan.count("(cseg - 2.0 * cmseg)"), 2 * n)
        self.assertEqual(chan.count("(cseg - 1.0 * cmseg)"), 4 * n)

    def test_the_testbench_sends_each_lane_its_own_stream(self):
        from peregrine.emit.module import streams
        tb = self.texts["osprey_tb.vams"]
        st = streams(self.design.spec)
        self.assertEqual(len(st), 3)
        self.assertEqual(len(set(st)), 3)
        self.assertEqual([o for o, _, _ in st], [7, 9, 7])
        mod = self.design.blocks["module"]
        ui_fs = int(round(self.design.ui * 1e15))
        for i, (order, tap, seed) in enumerate(st):
            self.assertIn("reg [%d:0] lfsr%d = %d'h%x;" % (order - 1, i, order, seed), tb)
            self.assertIn("osprey_tx   u_tx%d " % i, tb)
            self.assertIn("#(%d + (%d)) ;" % (ui_fs // 2, int(round(mod["late"][i] * ui_fs))), tb)
            self.assertIn('PGRIN lane=%%0d bits=%%0d errors=%%0d dubious=%%0d ones=%%0d", %d,' % i, tb)
        self.assertIn(".pad0(pad_r0), .pad1(pad_r1), .pad2(pad_r2)", tb)

    def test_lanes_of_unlike_swing_have_drivers_of_their_own(self):
        d = engine.design_link(LinkSpec(name="osprey", lanes=2, mm_swing=0.05, mm_trials=5))
        t = emit_blocks(d)
        for i, swing in enumerate(d.blocks["module"]["swing"]):
            self.assertIn("module osprey_drv%d (d, pad);" % i, t["osprey_drv%d.vams" % i])
            self.assertIn("parameter real swing = %.9g from" % (0.4 * swing), t["osprey_drv%d.vams" % i])
            self.assertIn("osprey_drv%d u_drv%d " % (i, i), t["osprey_tb.vams"])
        self.assertNotEqual(*d.blocks["module"]["swing"])

    def test_a_lane_alone_with_errors_keeps_its_neighbours(self):
        d = engine.design_link(LinkSpec(name="osprey", channel="ucie-a", xtalk_db=-23.0,
                                        mm_offset=3e-3, mm_trials=5))
        t = emit_blocks(d)
        self.assertIn("module osprey_chan (a0, a1, a2, b0, b1, b2);", t["osprey_chan.vams"])
        self.assertIn(".pad0(pad_r1)", t["osprey_tb.vams"])
        self.assertEqual(len(re.findall(r"osprey_lane u_lane\d ", t["osprey_rx.vams"])), 1)
        self.assertIn("osprey_mis0.vams", t)

    def test_record_report_and_cli(self):
        from peregrine.check import load
        name, rec, again = load(self.tmp)
        self.assertEqual(again.blocks["module"]["off"], self.design.blocks["module"]["off"])
        self.assertEqual(rec["spec"]["lanes"], 3)
        with open(os.path.join(self.tmp, "osprey.md")) as f:
            text = f.read()
        for want in ("| Lanes | 3 on one timing generator", "3-lane modules on one alignment",
                     "with a loop to each lane", "## The module written out", "| 2 | "):
            self.assertIn(want, text)
        # Another draw in the record is another module: the files are not its.
        rec["blocks"]["module"]["off"][0][0] += 1e-3
        other = os.path.join(self.tmp, "other")
        shutil.copytree(self.tmp, other, ignore=shutil.ignore_patterns("other", "cli*", "*.osdi", "*.vvp", "*_link.v"))
        with open(os.path.join(other, "osprey.json"), "w") as f:
            json.dump(rec, f)
        with self.assertRaises(ValueError):
            load(other)
        out = os.path.join(self.tmp, "cli")
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(main(["gen", "--name", "osprey", "--channel", "ucie-a", "--lanes", "3",
                                   "--xtalk-db", "-23", "--lane-skew", "0.07", "--mm-offset", "3m",
                                   "--mm-gain", "0.02", "--mm-trials", "20", "-o", out]), 0)
        self.assertIn("osprey: 3 lanes of 16 Gb/s", said.getvalue())
        self.assertIn("3-lane modules on one alignment", said.getvalue())
        for f in self.files:
            with open(os.path.join(out, f)) as a, open(os.path.join(self.tmp, f)) as b:
                self.assertEqual(a.read(), b.read(), f)

    @unittest.skipUnless(shutil.which("openvaf-r"), "openvaf-r not on PATH")
    def test_analog_blocks_compile_with_openvaf(self):
        compile_analog(self, self.tmp, self.texts)

    @unittest.skipUnless(shutil.which("iverilog"), "iverilog not on PATH")
    def test_digital_and_structural_modules_elaborate(self):
        elaborate(self, self.tmp, self.texts, "osprey_tb")


class TestEmitTrim(unittest.TestCase):
    """Lanes on one alignment, each with a trim of its own skew."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        cls.design = engine.design_link(LinkSpec(
            name="merlin", channel="ucie-a", lanes=3, xtalk_db=-23.0, lane_skew=0.12,
            mm_offset=3e-3, mm_gain=0.02, trim_steps=12, mm_seed=8, mm_trials=20))
        cls.files = write_all(cls.design, cls.tmp)
        cls.texts = emit_blocks(cls.design)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_each_lane_makes_its_own_ticks_from_the_shared_clock(self):
        t = self.texts
        lane, timing, rx = t["merlin_lane.vams"], t["merlin_timing.vams"], t["merlin_rx.vams"]
        self.assertIn("merlin_tdly.v", t)
        self.assertIn("merlin_tdly u_tdly (.clk(clk_dl), .trim(trim_now), .out(clk_t));", lane)
        self.assertIn("merlin_tgen u_tgen (.clk_d(clk_t),", lane)
        # What is shared is the delayed clock and the loops, not the ticks.
        self.assertNotIn("merlin_tgen", timing)
        self.assertEqual(timing.count("merlin_vcdl u_vcdl"), 1)
        self.assertEqual(timing.count("merlin_loop u_loop"), 1)
        self.assertIn("module merlin_timing (clk, init, clk_dl, vph, vgn);", timing)
        tdly = t["merlin_tdly.v"]
        self.assertIn("parameter integer STEP = %d;" % round(self.design.spec.trim_delay * 1e15), tdly)
        self.assertIn("#(STEP * trim) out_r = 1'b1;", tdly)

    def test_each_lane_trains_its_own_trim(self):
        t, s = self.texts, self.design.spec
        lane, rx, trn, tsmp, des = (t["merlin_" + f] for f in (
            "lane.vams", "rx.vams", "trn.v", "tsmp.vams", "des.v"))
        # The trainer steps the code, the detector tells it which way.
        self.assertIn("merlin_trn  u_trn  (.smp(smp), .train(train), .up(tup), .trim(trim_now), .code(trim),", lane)
        self.assertIn("merlin_tsmp u_tsmp (.m1(r01), .m0(r10), .t1p(t1p), .t1m(t1m), .t0p(t0p), .t0m(t0m),", lane)
        self.assertIn(".train(tv), .td(td), .t1p(t1p), .t1m(t1m), .t0p(t0p), .t0m(t0m)", lane)
        for want in ("parameter integer MID   = 12;", "parameter integer LO    = 1;",
                     "parameter integer HI    = 23;", "parameter integer D     = 1;",
                     "parameter integer NAVG  = 32;", "parameter integer VOTES = 4;",
                     "tv_r <= (n % 4 >= 2);", "if (n % 4 == 0) td_r <= ~td_r;",
                     "assign trim = (train === 1'b1) ? (td_r ? code_r + D : code_r - D) : code_r;",
                     "When train falls the code stays and the dither stops."):
            self.assertIn(want, trn)
        # Late more than early is a vote for earlier; votes enough one way step the code.
        self.assertRegex(trn, r"if \(up === 1'b1\) votes = votes \+ 1;\s+else votes = votes - 1;")
        self.assertRegex(trn, r"if \(votes >= VOTES\) begin\s+votes = 0;\s+if \(code_r > LO\) code_r <= code_r - 1;")
        self.assertRegex(trn, r"else if \(votes <= -VOTES\) begin\s+votes = 0;\s+if \(code_r < HI\) code_r <= code_r \+ 1;")
        one = emit_blocks(engine.design_link(LinkSpec(name="merlin", lanes=2, trim_steps=12, trim_votes=1,
                                                      mm_trials=1)))
        self.assertIn("parameter integer VOTES = 1;", one["merlin_trn.v"])
        # Late minus early of the same matcher, gathered; offsets are in both.
        self.assertIn("- g_acc * ((V(h1p) + V(h0p)) - (V(h1m) + V(h0m)))", tsmp)
        self.assertIn("V(up) <+ 0.5 * vdd * (1.0 + tanh(V(acc) / v_lin));", tsmp)
        self.assertIn("if (train === 1'b1 && b != prev) begin", des)
        self.assertIn("if (td) q1p = 1'b1; else q1m = 1'b1;", des)
        # The module is told when to train and shows the codes.
        self.assertIn("input train;", rx)
        self.assertIn("output [14:0] trim;", rx)
        for i in range(3):
            self.assertIn(".train(train), .trim(trim[%d:%d])," % (5 * i + 4, 5 * i), rx)
            self.assertIn(".bclk(bclk[%d])," % i, rx)
        # A lane alone, or lanes without a trim, have a decision block without all this.
        plain = emit_blocks(engine.design_link(LinkSpec(name="merlin", lanes=2, mm_trials=5)))
        self.assertNotIn("train", plain["merlin_des.v"])
        self.assertNotIn("merlin_trn.v", plain)

    def test_the_testbench_trains_before_the_loops_run(self):
        mod, s = self.design.blocks["module"], self.design.spec
        self.assertEqual(sorted(set(mod["late"])), [-0.12, 0.12])       # lanes at both ends
        self.assertTrue(all(abs(c - 7.68 * (1 if l > 0 else -1)) <= 1 for c, l in zip(mod["trim"], mod["late"])))
        tb = self.texts["merlin_tb.vams"]
        ui = int(round(self.design.ui * 1e15))
        self.assertIn("`define PGRIN_TRAIN %d" % s.trim_train, tb)
        self.assertEqual(s.trim_train, 2048)
        # Training first, with the loops held; then the lanes' codes stay.
        self.assertRegex(tb, r"#\(6 \* %d\) train_r = 1'b1;\s+#\(`PGRIN_TRAIN \* %d\) train_r = 1'b0;\s+"
                             r"#\(6 \* %d\) init_r = 1'b0;" % (ui, ui, ui))
        self.assertIn(".coarse(coarse), .train(train), .trim(trim),", tb)
        for i in range(3):
            self.assertIn('$display("PGRIN lane=%%0d trim=%%0d", %d, trim[%d:%d]);' % (i, 5 * i + 4, 5 * i), tb)
            self.assertIn("always @(negedge bclk[%d])" % i, tb)
        self.assertIn("wire all_done = done0 & done1 & done2;", tb)
        with open(os.path.join(self.tmp, "merlin.md")) as f:
            text = f.read()
        for want in ("| Skew trim | a tick generator to each lane", "each lane's skew trimmed",
                     "| trim code |", "Each lane finds its code with the loops held",
                     "a verdict every 32 symbols, a step of the code when the verdicts one way are 4 more",
                     "2048 symbols in all", "the lane's loop wanders over those in brackets"):
            self.assertIn(want, text)
        # The code the engine gives a lane, and the codes its training may leave it on.
        self.assertRegex(text, r"\| 0 \| [-+]0\.120 \| [-+]\d+ \([-+]\d+ to [-+]\d+\) \|")

    def test_without_a_trim_the_ticks_are_shared(self):
        t = emit_blocks(engine.design_link(LinkSpec(name="merlin", lanes=2, mm_trials=5)))
        self.assertNotIn("merlin_tdly.v", t)
        self.assertEqual(t["merlin_timing.vams"].count("merlin_tgen u_tgen"), 1)
        self.assertNotIn("merlin_tgen", t["merlin_lane.vams"])
        self.assertIn("assign bclk = {2{smp}};", t["merlin_rx.vams"])
        self.assertNotIn("trim", t["merlin_tb.vams"].split("module merlin_tb;")[1])

    @unittest.skipUnless(shutil.which("openvaf-r"), "openvaf-r not on PATH")
    def test_analog_blocks_compile_with_openvaf(self):
        compile_analog(self, self.tmp, self.texts)

    @unittest.skipUnless(shutil.which("iverilog"), "iverilog not on PATH")
    def test_digital_and_structural_modules_elaborate(self):
        elaborate(self, self.tmp, self.texts, "merlin_tb")


class TestEmitTrack(unittest.TestCase):
    """Lanes that keep their own timing: the trim's loop left running."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        cls.design = engine.design_link(LinkSpec(
            name="kite", channel="ucie-a", lanes=3, xtalk_db=-23.0, lane_skew=0.07,
            mm_offset=3e-3, mm_gain=0.02, trim_steps=12, track=True, mm_seed=8, mm_trials=20))
        cls.files = write_all(cls.design, cls.tmp)
        cls.texts = emit_blocks(cls.design)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_module_has_no_timing_of_its_own(self):
        t = self.texts
        # No delay control and nothing that holds one: the clock goes to the lanes.
        self.assertNotIn("kite_vcdl.vams", t)
        self.assertNotIn("kite_timing.vams", t)
        lane, rx, asmp, loop = (t["kite_" + f] for f in ("lane.vams", "rx.vams", "asmp.vams", "loop.vams"))
        self.assertIn("kite_tdly u_tdly (.clk(clk), .trim(trim_now), .out(clk_t));", lane)
        self.assertIn("module kite_lane (pad, clk, coarse, train, init, sync_en, vgn,", lane)
        for i in range(3):
            self.assertIn("kite_lane u_lane%d (.pad(pad%d), .clk(clk), .coarse(coarse), .train(train)," % (i, i), rx)
        # What the lanes share is the gain loop.
        self.assertIn("kite_loop u_loop (.init(init), .vgn(vgn));", rx)
        self.assertIn("module kite_loop (init, vgn);", loop)
        self.assertIn("module kite_asmp (m1, m0, s1p, s1m, s0p, s0m, init, vgn);", asmp)
        self.assertIn("I(vgn) <+ gg * run * e_g;", asmp)
        for text in (lane, rx, asmp, loop, t["kite_tb.vams"]):
            self.assertNotIn("vph", text)
            self.assertNotIn("clk_dl", text)
        self.assertRegex(rx, r"module kite_rx \(pad0, pad1, pad2, clk, init, sync_en, coarse, train, trim, "
                             r"bitv, bclk, dub, rdata, rdub, rvalid, vgn\);")

    def test_the_trim_s_loop_is_the_lane_s_timing_loop(self):
        t = self.texts
        trn, tdly, lane = t["kite_trn.v"], t["kite_tdly.v"], t["kite_lane.vams"]
        self.assertIn("train is left high: the lane goes on following its data", trn)
        self.assertNotIn("When train falls", trn)
        self.assertIn("this delay is the lane's whole timing loop", tdly)
        self.assertIn("kite_trn  u_trn  (.smp(smp), .train(train), .up(tup), .trim(trim_now), .code(trim),", lane)
        self.assertIn("kite_tsmp u_tsmp (.m1(r01), .m0(r10),", lane)
        # The same trainer and detector as a trim that is found once.
        once = emit_blocks(engine.design_link(LinkSpec(
            name="kite", channel="ucie-a", lanes=3, xtalk_db=-23.0, lane_skew=0.07,
            mm_offset=3e-3, mm_gain=0.02, trim_steps=12, mm_seed=8, mm_trials=1)))
        body = lambda text: text.split("module kite_", 1)[1]
        self.assertEqual(body(trn), body(once["kite_trn.v"]))
        self.assertEqual(t["kite_tsmp.vams"], once["kite_tsmp.vams"])
        self.assertEqual(t["kite_des.v"], once["kite_des.v"])
        self.assertIn("kite_vcdl.vams", once)

    def test_the_testbench_leaves_the_lanes_following(self):
        tb = self.texts["kite_tb.vams"]
        ui = int(round(self.design.ui * 1e15))
        self.assertRegex(tb, r"#\(6 \* %d\) train_r = 1'b1;\s+#\(6 \* %d\) init_r = 1'b0;" % (ui, ui))
        self.assertNotIn("train_r = 1'b0;", tb.split("module kite_tb;")[1].split("initial begin", 1)[1])
        self.assertNotIn("PGRIN_TRAIN", tb)
        # The receiver's clock can be made to go later all the time.
        self.assertIn("`define PGRIN_DRIFT_FS 0", tb)
        self.assertIn("#(%d - %d + `PGRIN_DRIFT_FS) ;" % (ui, ui // 2), tb)
        # Each lane's codes while its bits count: the last, the lowest, the highest.
        for i in range(3):
            self.assertIn('$display("PGRIN lane=%%0d trim=%%0d lo=%%0d hi=%%0d", %d, trim[%d:%d], tlo%d, thi%d);'
                          % (i, 5 * i + 4, 5 * i, i, i), tb)
            self.assertIn("if (trim[%d:%d] < tlo%d) tlo%d = trim[%d:%d];" % (5 * i + 4, 5 * i, i, i, 5 * i + 4, 5 * i), tb)
        self.assertIn(".coarse(coarse), .train(train), .trim(trim),", tb)

    def test_record_report_and_cli(self):
        from peregrine.check import check, load
        name, rec, again = load(self.tmp)
        self.assertTrue(rec["spec"]["track"])
        self.assertEqual(rec["blocks"]["tgen"]["code0"], self.design.blocks["tgen"]["code0"])
        mod = rec["blocks"]["module"]
        self.assertTrue(all(a <= c <= b for c, a, b in zip(mod["trim"], mod["trim_lo"], mod["trim_hi"])))
        with open(os.path.join(self.tmp, "kite.md")) as f:
            text = f.read()
        for want in ("| Lanes | 3 on one clock and one gain loop, each keeping its own timing |",
                     "| Lane timing | a tick generator to each lane", "The module has no timing loop |",
                     "with each lane keeping its own timing", "its lanes keeping their own timing",
                     "| Lane skew allowed for | 0.0312 UI either way"):
            self.assertIn(want, text)
        self.assertNotIn("| Skew trim |", text)
        out = os.path.join(self.tmp, "cli")
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(main(["gen", "--name", "kite", "--channel", "ucie-a", "--lanes", "3",
                                   "--xtalk-db", "-23", "--lane-skew", "0.07", "--mm-offset", "3m",
                                   "--mm-gain", "0.02", "--mm-trials", "20", "--mm-seed", "8",
                                   "--trim-steps", "12", "--track", "-o", out]), 0)
        self.assertIn("3-lane modules with each lane keeping its own timing", said.getvalue())
        for f in self.files:
            with open(os.path.join(out, f)) as a, open(os.path.join(self.tmp, f)) as b:
                self.assertEqual(a.read(), b.read(), f)
        with contextlib.redirect_stderr(io.StringIO()) as said:
            self.assertEqual(main(["gen", "--name", "kite", "--track", "-o", out]), 2)
        self.assertIn("track is of a lane's skew trim", said.getvalue())
        # There is no shared alignment to hold; and only such lanes follow a drift.
        with self.assertRaises(ValueError):
            check(self.tmp, hold=True)
        once = os.path.join(self.tmp, "once")
        write_all(engine.design_link(LinkSpec(name="kite", lanes=2, trim_steps=12, mm_trials=1)), once)
        with self.assertRaises(ValueError):
            check(once, drift=3e-15)

    @unittest.skipUnless(shutil.which("openvaf-r"), "openvaf-r not on PATH")
    def test_analog_blocks_compile_with_openvaf(self):
        compile_analog(self, self.tmp, self.texts)

    @unittest.skipUnless(shutil.which("iverilog"), "iverilog not on PATH")
    def test_digital_and_structural_modules_elaborate(self):
        elaborate(self, self.tmp, self.texts, "kite_tb")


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


class TestEmitRepair(unittest.TestCase):
    """Two lanes that repair the least certain bit of each block of 16."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        cls.design = engine.design_link(LinkSpec(name="harrier", lanes=2, repair=16))
        cls.files = write_all(cls.design, cls.tmp)
        cls.texts = emit_blocks(cls.design)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_transmitter_sends_a_parity_bit_after_every_block(self):
        ser = self.texts["harrier_ser.v"]
        self.assertIn("parameter integer NDATA = 16;", ser)
        self.assertIn("par = par ^ sh[0];", ser)
        self.assertIn("d_r <= par;", ser)
        # Without a repair the serializer is the plain one.
        plain = emit_blocks(engine.design_link(LinkSpec(name="harrier")))["harrier_ser.v"]
        self.assertNotIn("par", plain)

    def test_each_lane_keeps_the_least_margin_and_repairs(self):
        t = self.texts
        for f in ("harrier_wm.vams", "harrier_fix.v", "harrier_nz.vams"):
            self.assertIn(f, t)
        lane, rx = t["harrier_lane.vams"], t["harrier_rx.vams"]
        # The keeper reads the two pairs of matchers the comparators rank.
        self.assertIn("harrier_wm  u_wm  (.p0(d00), .n0(d01), .t0(take[0]), .low0(low[0]), "
                      ".p1(d10), .n1(d11), .t1(take[1]), .low1(low[1]));", lane)
        self.assertIn("harrier_cmp   u_cmp0 (.p(d00), .n(d01), .out(c[0]));", lane)
        self.assertIn("harrier_cmp   u_cmp1 (.p(d10), .n(d11), .out(c[1]));", lane)
        self.assertEqual(lane.count("harrier_fix u_fix"), 1)
        self.assertIn("output [15:0] fdata;", lane)
        # The module gives each lane's block and its three flags.
        self.assertIn("output [31:0] fdata;", rx)
        self.assertIn("output [1:0] fvalid, fixed, flock;", rx)
        self.assertIn(".fdata(fdata[31:16]), .fvalid(fvalid[1]), .fixed(fixed[1]), .flock(flock[1])", rx)
        # The keeper's hold is the alignment samplers'.
        wm = t["harrier_wm.vams"]
        sy = self.design.blocks["sync"]
        self.assertIn("parameter real c_h   = %.9g " % sy["c_h"], wm)
        self.assertIn("parameter real g_s   = %.9g " % sy["g_s"], wm)
        self.assertEqual(wm.count("V(low"), 2)
        fix = t["harrier_fix.v"]
        self.assertIn("parameter integer NDATA = 16;", fix)
        self.assertIn("reg [16:0] sr = 0, map = 0, alive = {17{1'b1}};", fix)
        self.assertIn("if (spar) fdata_r <= sr[15:0] ^ map[15:0];", fix)

    def test_two_matchers_have_one_pair_to_keep(self):
        t = emit_blocks(engine.design_link(LinkSpec(name="harrier", repair=16, history=0)))
        self.assertIn("module harrier_wm (p0, n0, t0, low0);", t["harrier_wm.vams"])
        self.assertIn("harrier_wm  u_wm  (.p0(d00), .n0(d01), .t0(take[0]), .low0(low[0]));", t["harrier_lane.vams"])
        self.assertIn("b = c[0];", t["harrier_fix.v"])
        self.assertIn("input [0:0] c, low;", t["harrier_fix.v"])

    def test_a_lane_with_matcher_errors_keeps_the_margin_as_read(self):
        t = emit_blocks(engine.design_link(LinkSpec(name="harrier", repair=16, mm_offset=3e-3, mm_trials=5)))
        self.assertIn(".p0(r00), .n0(r01)", t["harrier_lane.vams"])

    def test_the_testbench_has_a_noise_source_on_each_lane(self):
        tb = self.texts["harrier_tb.vams"]
        for lane in (0, 1):
            self.assertIn("harrier_nz   u_nz%d (.a(pad_r%d), .b(pad_n%d), .n0(nz%d[0])," % (lane, lane, lane, lane), tb)
            self.assertIn(".pad%d(pad_n%d)" % (lane, lane), tb)
            self.assertIn('$display("PGRIN lane=%%0d blocks=%%0d data=%%0d raw=%%0d repairs=%%0d found=%%0d", %d,'
                          % lane, tb)
        self.assertIn("`define PGRIN_NOISE 0", tb)
        self.assertIn(".fdata(fdata), .fvalid(fvalid), .fixed(fixed), .flock(flock),", tb)
        nz = self.texts["harrier_nz.vams"]
        rp = self.design.blocks["repair"]
        self.assertIn("parameter real lsb = %.9g;" % rp["nz_lsb"], nz)
        self.assertEqual(rp["nz_lsb"], self.design.spec.swing / 512.0)
        self.assertEqual(nz.count("`PGRIN_S(n"), rp["nz_bits"])
        # A design without a repair has none of it.
        plain = emit_blocks(engine.design_link(LinkSpec(name="harrier", lanes=2)))
        self.assertFalse([f for f in plain if f.endswith(("_wm.vams", "_fix.v", "_nz.vams"))])
        self.assertNotIn("PGRIN_NOISE", plain["harrier_tb.vams"])
        self.assertNotIn("fdata", plain["harrier_rx.vams"])

    def test_the_harness_runs_the_new_analog_blocks_as_cells(self):
        with open(os.path.join(self.tmp, "vamos", "vcsAD.init")) as f:
            ctl = f.read()
        for block in ("harrier_wm", "harrier_nz"):
            self.assertIn("use_spice -cell %s:%s_cell;" % (block, block), ctl)
        with open(os.path.join(self.tmp, "vamos", "run.sh")) as f:
            self.assertIn("../vams/harrier_fix.v", f.read())

    def test_the_report_gives_both_error_rates(self):
        with open(os.path.join(self.tmp, "harrier.md")) as f:
            text = f.read()
        self.assertIn("| Rate | 16 Gb/s, NRZ; 15.06 Gb/s of data |", text)
        self.assertIn("for the data after repair,", text)
        self.assertIn("on the line (target 1e-15): met |", text)
        self.assertIn("| Repair | Blocks of 16 bits and their parity;", text)
        self.assertIn("for each bit of data |", text)
        with open(os.path.join(self.tmp, "harrier.json")) as f:
            record = json.load(f)
        self.assertEqual(record["spec"]["repair"], 16)
        self.assertEqual(record["report"]["repair"]["block"], 17)
        self.assertIn("nz_lsb", record["blocks"]["repair"])

    def test_cli_gen_and_swing(self):
        out = os.path.join(self.tmp, "cli")
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(main(["gen", "--name", "harrier", "--lanes", "2", "--repair", "16", "-o", out]), 0)
        self.assertIn("after repair", said.getvalue())
        for f in self.files:
            with open(os.path.join(out, f)) as a, open(os.path.join(self.tmp, f)) as b:
                self.assertEqual(a.read(), b.read(), f)
        with contextlib.redirect_stderr(io.StringIO()) as said:
            self.assertEqual(main(["gen", "--name", "harrier", "--repair", "20", "-o", out]), 2)
        self.assertIn("whole number of words", said.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(main(["swing", "--repair", "64", "--repair-common", "0"]), 0)
        text = said.getvalue()
        self.assertIn("least swing that meets 1e-15 without repair:", text)
        self.assertIn("with the repair of each block of 64:", text)

    @unittest.skipUnless(shutil.which("openvaf-r"), "openvaf-r not on PATH")
    def test_analog_blocks_compile_with_openvaf(self):
        compile_analog(self, self.tmp, self.texts)

    @unittest.skipUnless(shutil.which("iverilog"), "iverilog not on PATH")
    def test_digital_and_structural_modules_elaborate(self):
        elaborate(self, self.tmp, self.texts, "harrier_tb")


REPAIR_BENCH = r"""`timescale 1fs/1fs
// The serializer and the repair logic of '%(n)s' on their own: the bits as
// sent, some decided wrong (errm), some never seen (dropm), each with a margin
// (mgm) that a stand-in for the keeper holds the least of.
module t;
  reg clk = 0, smp = 0;
  reg [%(wm1)d:0] tdata = 0;
  reg [6:0] lfsr = 7'h5a;
  wire tnext, d;
  %(n)s_ser u_ser (.clk(clk), .tdata(tdata), .tnext(tnext), .d(d));
  reg [%(cm1)d:0] c = 0, low = 0;
  wire [%(cm1)d:0] take;
  wire [%(dm1)d:0] fdata;
  wire fvalid, fixed, flock;
  %(n)s_fix u_fix (.smp(smp), .c(c), .low(low), .take(take), .fdata(fdata), .fvalid(fvalid),
      .fixed(fixed), .flock(flock));
  reg errm [0:%(nm1)d];
  reg dropm [0:%(nm1)d];
  reg [7:0] mgm [0:%(nm1)d];
  integer i, w, h = 255, mg = 0;
  always @(posedge take[0]%(take1)s) h = mg;
  task next_word;
    begin
      for (w = 0; w < %(word)d; w = w + 1) begin
        tdata[w] = lfsr[6] ^ lfsr[5];
        lfsr = {lfsr[5:0], lfsr[6] ^ lfsr[5]};
      end
    end
  endtask
  always @(posedge clk) if (tnext) next_word;
  initial begin
    $readmemb("err.mem", errm);
    $readmemb("drop.mem", dropm);
    $readmemh("mg.mem", mgm);
    next_word;
    for (i = 0; i < %(nbits)d; i = i + 1) begin
      #1000 clk = 1;
      #100;
      mg = mgm[i];
      c = {%(nc)d{d ^ errm[i]}};
      low = {%(nc)d{mg < h}};
      if (!dropm[i]) begin
        #1000 smp = 1;
        #(%(tstb)d);
        $display("R %%0d %%b %%b %%b %%b %%h", i, d, flock, fvalid, fixed, fdata);
        smp = 0;
      end else $display("D %%0d %%b", i, d);
      clk = 0;
      #1000;
    end
    $finish;
  end
endmodule
"""


def have_vvp():
    """True when Icarus Verilog is there to compile a module and to run it."""
    if not (shutil.which("iverilog") and shutil.which("vvp")):
        return False
    try:
        return subprocess.run(["vvp", "-V"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    except OSError:
        return False


@unittest.skipUnless(have_vvp(), "iverilog and a vvp that runs are not on PATH")
class TestRepairLogic(unittest.TestCase):
    """The generated serializer and repair logic, run on their own (Icarus
    Verilog): the parity that is sent, the blocks found from it, and the bit
    that is flipped."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-test-")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def play(self, tag, spec, err, margin, drop=None):
        """(bits as sent, rows): a row for each bit the logic was given:
        (number of the bit, flock, fvalid, fixed, fdata)."""
        design = engine.design_link(spec)
        s = design.spec
        work = os.path.join(self.tmp, tag)
        write_all(design, work)
        n = len(err)
        drop = [0] * n if drop is None else drop
        for name, rows in (("err.mem", ["%d" % x for x in err]), ("drop.mem", ["%d" % x for x in drop]),
                           ("mg.mem", ["%02x" % x for x in margin])):
            with open(os.path.join(work, name), "w") as f:
                f.write("\n".join(rows) + "\n")
        with open(os.path.join(work, "t.v"), "w") as f:
            f.write(REPAIR_BENCH % dict(
                n=s.name, wm1=s.word - 1, word=s.word, cm1=s.history, nc=s.history + 1, dm1=s.repair - 1,
                nm1=n - 1, nbits=n, tstb=4 * int(round(0.75 * design.tick * 1e15)),
                take1=" or posedge take[1]" if s.history else ""))
        vams = os.path.join(work, "vams")
        run = subprocess.run(["iverilog", "-g2005", "-o", "t.vvp", "t.v", os.path.join(vams, s.name + "_ser.v"),
                              os.path.join(vams, s.name + "_fix.v")], cwd=work,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        self.assertEqual(run.returncode, 0, run.stdout)
        out = subprocess.run(["vvp", "t.vvp"], cwd=work, check=True, stdout=subprocess.PIPE,
                             universal_newlines=True).stdout
        sent, rows = [], []
        for line in out.splitlines():
            p = line.split()
            if p and p[0] in ("R", "D"):
                sent.append(int(p[2]))
            if p and p[0] == "R":
                rows.append((int(p[1]), int(p[3]), int(p[4]), int(p[5]) if p[5] in "01" else None, int(p[6], 16)))
        return sent, rows

    def run_plan(self, history):
        """Blocks with one wrong bit that is the least sure, one that is not,
        two wrong bits, a wrong parity bit and three wrong bits, in turn."""
        import numpy as np
        spec = LinkSpec(name="rep%d" % history, repair=16, history=history)
        nb, nd, first = 17, 16, 30
        n = nb * 330
        rs = np.random.RandomState(7)
        err = np.zeros(n, int)
        margin = rs.randint(40, 200, n)
        for k in range(first, 320, 4):
            base, kind = k * nb, (k // 4) % 5
            if kind == 0:
                i = base + rs.randint(nb)
                err[i], margin[i] = 1, 5
            elif kind == 1:
                i, j = base + rs.choice(nb, 2, replace=False)
                err[i], margin[i], margin[j] = 1, 9, 5
            elif kind == 2:
                i, j = base + rs.choice(nb, 2, replace=False)
                err[i] = err[j] = 1
                margin[i], margin[j] = 5, 6
            elif kind == 3:
                err[base + nd], margin[base + nd] = 1, 5
            else:
                i, j, l = base + rs.choice(nb, 3, replace=False)
                err[i] = err[j] = err[l] = 1
                margin[i], margin[j], margin[l] = 5, 7, 8
        sent, rows = self.play("plan%d" % history, spec, err, margin)
        sent = np.array(sent)
        # The serializer: every 17th bit makes the ones of its block even.
        self.assertTrue((sent.reshape(-1, nb).sum(axis=1) % 2 == 0).all())
        # The blocks are found within a dozen of them, and kept.
        found = next(r[0] for r in rows if r[1] == 1)
        self.assertLess(found, 12 * nb)
        self.assertTrue(all(r[1] == 1 for r in rows if r[0] > found))
        given = {r[0] // nb: r for r in rows if r[2] == 1}
        self.assertTrue(all((r[0] + 1) % nb == 0 for r in given.values()))
        repaired = left = 0
        for k in range(first, n // nb):
            sl = slice(k * nb, (k + 1) * nb)
            got = sent[sl] ^ err[sl]
            odd = int(got.sum() % 2)
            if odd:
                got[int(np.argmin(margin[sl]))] ^= 1        # the first of the least
            self.assertIn(k, given)
            self.assertEqual(given[k][3], odd, "block %d" % k)
            self.assertEqual(given[k][4], sum(int(b) << i for i, b in enumerate(got[:nd])), "block %d" % k)
            repaired += odd
            left += int((got[:nd] != sent[sl][:nd]).sum())
        return repaired, int(err.reshape(-1, nb)[first:, :nd].sum()), left

    def test_the_least_certain_bit_is_the_one_flipped(self):
        repaired, raw, left = self.run_plan(1)
        # Of the 73 blocks with wrong bits, the 58 with one or three of them
        # have a bit flipped (14 + 14 with one, 15 with a wrong parity bit,
        # 15 with three).
        self.assertEqual(repaired, 58)
        # Of 98 wrong bits of data, 85 are left or made: two in a block where
        # the wrong bit was not the least sure, the two the parity does not
        # see, and two of three.  (run_plan checks every block against the
        # rule; these are the plan's totals.)
        self.assertEqual((raw, left), (98, 85))

    def test_the_same_with_two_matchers(self):
        self.assertEqual(self.run_plan(0), (58, 98, 85))

    def test_blocks_lost_are_found_again(self):
        # A bit that never arrives: every block after it ends a bit late.
        spec = LinkSpec(name="slip", repair=16)
        nb, nd, n = 17, 16, 17 * 300
        drop = [0] * n
        at = nb * 100 + 5
        drop[at] = 1
        sent, rows = self.play("slip", spec, [0] * n, [100] * n, drop)
        lost = next(r[0] for r in rows if r[0] > at and r[1] == 0)
        again = next(r[0] for r in rows if r[0] > lost and r[1] == 1)
        self.assertLess(lost - at, 20 * nb)
        self.assertLess(again - lost, 20 * nb)
        tail = [r for r in rows if r[2] == 1 and r[0] > again]
        self.assertGreater(len(tail), 100)
        for r in tail:
            self.assertEqual(r[0] % nb, nb - 1)                 # it ends at a parity bit as sent
            self.assertEqual(r[4], sum(b << i for i, b in enumerate(sent[r[0] - nd:r[0]])))
            self.assertEqual(r[3], 0)


class TestEmitTree(unittest.TestCase):
    """The serializer as a tree of 2:1 multiplexers (--ser tree)."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        cls.design = engine.design_link(LinkSpec(name="hobby", word=8, ser="tree"))
        cls.texts = emit_blocks(cls.design)
        write_all(cls.design, cls.tmp)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_tree_has_a_stage_for_each_halving_of_the_word(self):
        tree = self.texts["hobby_tree.v"]
        self.assertIn("module hobby_tree (clk, w, wclk, d);", tree)
        # Stage 3 takes the word, four cells of it; stage 1 is the one cell that sends.
        self.assertIn("always @(posedge c3) begin p3 <= w[3:0]; b3 <= w[7:4]; end", tree)
        self.assertIn("always @(posedge c2) begin p2 <= s3[1:0]; b2 <= s3[3:2]; end", tree)
        self.assertIn("always @(posedge clk) begin p1 <= s2[0]; b1 <= s2[1]; end", tree)
        # A latch holds one input while the other is sent; a bit goes out on each edge of the clock.
        self.assertIn("always @(clk or b1) if (!clk) n1 = b1;", tree)
        self.assertIn("assign d = clk ? n1 : p1;", tree)
        # Each divided clock changes on the rising edges of the one before.
        self.assertIn("always @(posedge clk) c2 <= ~c2;", tree)
        self.assertIn("always @(posedge c2) c3 <= ~c3;", tree)
        self.assertIn("assign wclk = c3;", tree)
        self.assertNotIn("c4", tree)

    def test_the_serializer_gives_its_word_clock(self):
        ser = self.texts["hobby_ser.v"]
        self.assertIn("module hobby_ser (clk, tdata, tnext, tclk, d);", ser)
        self.assertIn("hobby_tree u_tree (.clk(clk), .w(tdata), .wclk(tclk), .d(d));", ser)
        self.assertIn("assign tnext = 1'b1;", ser)
        self.assertNotIn("hobby_frm.v", self.texts)
        self.assertIn("module hobby_tx (clk, tdata, tnext, tclk, pad);", self.texts["hobby_tx.vams"])

    def test_the_testbench_clocks_it_at_half_the_bit_rate(self):
        tb = self.texts["hobby_tb.vams"]
        ui = int(round(self.design.ui * 1e15))
        self.assertIn("forever begin clk_tx = ~clk_tx; #(%d) ; end" % ui, tb)
        # The words are counted from the clock's first edge, and the first is given after time 0:
        # the word clock is a net, and its coming to 0 at time 0 is no edge to give a word on.
        self.assertIn("always @(negedge tclk) if (tnext && tgo) next_word;", tb)
        self.assertIn("initial #1 next_word;", tb)
        self.assertIn("    tgo = 1'b1;\n    forever begin clk_tx", tb)
        self.assertNotIn("posedge clk_tx", tb)
        # The receiver's clock is what it was.
        self.assertIn("forever begin clk_rx = 1'b1; #(%d) clk_rx = 1'b0; #(%d - %d) ; end" % (ui // 2, ui, ui // 2), tb)

    def test_a_shift_register_is_what_it_was(self):
        texts = emit_blocks(engine.design_link(LinkSpec(name="hobby", word=8)))
        self.assertNotIn("hobby_tree.v", texts)
        self.assertIn("module hobby_ser (clk, tdata, tnext, d);", texts["hobby_ser.v"])
        self.assertIn("always @(posedge clk_tx) if (tnext) next_word;", texts["hobby_tb.vams"])
        self.assertEqual(ser_latency(LinkSpec(word=8)), 0)

    def test_the_word_is_a_power_of_two(self):
        with self.assertRaises(ValueError):
            engine.design_link(LinkSpec(word=12, ser="tree"))
        with self.assertRaises(ValueError):
            engine.design_link(LinkSpec(ser="ring"))
        for word in (2, 4, 16, 64):
            texts = emit_blocks(engine.design_link(LinkSpec(name="w", word=word, ser="tree")))
            self.assertIn("assign wclk = %s;" % ("clk" if word == 2 else "c%d" % (word.bit_length() - 1)),
                          texts["w_tree.v"])

    def test_how_long_a_word_is_in_the_tree(self):
        self.assertEqual([ser_latency(LinkSpec(word=w, ser="tree")) for w in (2, 4, 8, 16)], [1, 5, 13, 29])
        # With a repair the framer has it for a word clock first.
        self.assertEqual(ser_latency(LinkSpec(word=8, ser="tree", repair=64)), 21)

    def test_with_a_repair_a_framer_puts_in_the_parity(self):
        design = engine.design_link(LinkSpec(name="hobby", word=8, ser="tree", repair=64))
        texts = emit_blocks(design)
        frm = texts["hobby_frm.v"]
        self.assertIn("module hobby_frm (tclk, tdata, tnext, w);", frm)
        self.assertIn("parameter integer NWORDS = 8;", frm)
        ser = texts["hobby_ser.v"]
        self.assertIn("hobby_frm  u_frm  (.tclk(tclk), .tdata(tdata), .tnext(tnext), .w(w));", ser)
        self.assertIn("hobby_tree u_tree (.clk(clk), .w(w), .wclk(tclk), .d(d));", ser)
        tb = texts["hobby_tb.vams"]
        self.assertIn("hobby_tx   u_tx0 (.clk(clk_t0), .tdata(tdata0), .tnext(tnext0), .tclk(tclk0), .pad(pad_t0));", tb)
        self.assertIn("always @(negedge tclk0) if (tnext0 && tgo0) next_word0;", tb)
        self.assertIn("initial #1 next_word0;", tb)
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        write_all(design, tmp)
        if shutil.which("iverilog"):
            elaborate(self, tmp, texts, "hobby_tb")

    def test_the_report_and_the_summary_say_what_it_is(self):
        from peregrine.emit.report import report_text, ser_text
        self.assertIn("| Serializer | A tree of 2:1 multiplexers, 3 stages for words of 8 bits, on a clock of "
                      "8 GHz (half the bit rate) |", report_text(self.design))
        self.assertNotIn("| Serializer |", report_text(engine.design_link(LinkSpec(name="hobby", word=8))))
        self.assertIn("a framer before it puts in the repair's parity",
                      ser_text(LinkSpec(word=8, ser="tree", repair=64)))

    def test_cli_takes_the_serializer(self):
        out = os.path.join(self.tmp, "cli")
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            self.assertEqual(main(["gen", "--name", "hobby", "--word", "8", "--ser", "tree", "-o", out]), 0)
        self.assertIn("serializer        a tree of 2:1 multiplexers, 3 stages", said.getvalue())
        self.assertTrue(os.path.isfile(os.path.join(out, "vams", "hobby_tree.v")))
        with open(os.path.join(out, "hobby.json")) as f:
            self.assertEqual(json.load(f)["spec"]["ser"], "tree")

    def test_the_link_check_does_not_take_the_tree_s_twin(self):
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            self.assertEqual(main(["check", self.tmp, "--twin", "tree"]), 2)
        self.assertIn("run on its own bench by `pgrin twin", said.getvalue())

    @unittest.skipUnless(shutil.which("iverilog"), "iverilog not on PATH")
    def test_digital_and_structural_modules_elaborate(self):
        elaborate(self, self.tmp, self.texts, "hobby_tb")


TREE_BENCH = r"""`timescale 1fs/1fs
// The same words to a shift register and to a tree, a bit of each read in the middle of every bit.
module eq;
  reg clk1 = 1'b0, clk2 = 1'b0;
  reg [%(wm1)d:0] ta = 0, tb = 0;
  reg [6:0] la = 7'h5a, lb = 7'h5a;
  wire na, nb, tclk, da, db;
  integer i, m;
  sh_ser u_a (.clk(clk1), .tdata(ta), .tnext(na), .d(da));
  tr_ser u_b (.clk(clk2), .tdata(tb), .tnext(nb), .tclk(tclk), .d(db));
  task next_a; begin for (i = 0; i < %(w)d; i = i + 1) begin ta[i] = la[6] ^ la[5]; la = {la[5:0], la[6] ^ la[5]}; end end endtask
  task next_b; begin for (i = 0; i < %(w)d; i = i + 1) begin tb[i] = lb[6] ^ lb[5]; lb = {lb[5:0], lb[6] ^ lb[5]}; end end endtask
  reg go = 1'b0;
  initial next_a;
  initial #1 next_b;
  initial begin #500; forever begin clk1 = 1'b1; #500 clk1 = 1'b0; #500; end end
  initial begin #500; go = 1'b1; forever begin clk2 = ~clk2; #1000; end end
  always @(posedge clk1) if (na) next_a;
  always @(negedge tclk) if (nb && go) next_b;
  initial begin
    #1000;
    for (m = 0; m < %(n)d; m = m + 1) begin $display("B %%b %%b %%b", da, db, tclk); #1000; end
    $finish;
  end
endmodule
"""


@unittest.skipUnless(have_vvp(), "iverilog and a vvp that runs are not on PATH")
class TestTreeLogic(unittest.TestCase):
    """The generated tree against the generated shift register (Icarus
    Verilog): the same words in, the same bits out, the tree's later."""

    def streams(self, word, repair=0, n=2400):
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        files = []
        for name, ser in (("sh", "shift"), ("tr", "tree")):
            texts = emit_blocks(engine.design_link(LinkSpec(name=name, word=word, ser=ser, repair=repair)))
            for f in (name + "_ser.v", name + "_tree.v", name + "_frm.v"):
                if f in texts:
                    with open(os.path.join(tmp, f), "w") as out:
                        out.write(texts[f])
                    files.append(f)
        with open(os.path.join(tmp, "eq.v"), "w") as f:
            f.write(TREE_BENCH % dict(w=word, wm1=word - 1, n=n))
        run = subprocess.run(["iverilog", "-g2005", "-o", "eq.vvp", "eq.v"] + files, cwd=tmp,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        self.assertEqual(run.returncode, 0, run.stdout)
        out = subprocess.run(["vvp", "eq.vvp"], cwd=tmp, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             universal_newlines=True).stdout
        rows = [l.split()[1:] for l in out.splitlines() if l.startswith("B ")]
        self.assertEqual(len(rows), n, out[-400:])
        return [r[0] for r in rows], [r[1] for r in rows], [r[2] for r in rows]

    def same_but_later(self, word, repair=0):
        shift, tree, _ = self.streams(word, repair)
        late = ser_latency(LinkSpec(word=word, ser="tree", repair=repair))
        self.assertEqual(tree[late:], shift[:len(shift) - late], "word %d, repair %d" % (word, repair))
        # Until its first word is out the tree sends zeros, and the stream is not a stuck one.
        self.assertEqual(set(tree[:late]), {"0"})
        self.assertTrue(0.4 * len(shift) < shift.count("1") < 0.6 * len(shift))

    def test_the_tree_sends_what_the_shift_register_sends(self):
        for word in (2, 4, 8, 16, 64):
            self.same_but_later(word)

    def test_with_the_repair_s_parity_too(self):
        # Blocks of one word, of several, and of words of two bits.
        for word, repair in ((8, 64), (8, 8), (16, 64), (2, 2), (4, 64)):
            self.same_but_later(word, repair)

    def test_the_word_clock_has_one_period_for_each_word(self):
        _, _, tclk = self.streams(8, n=400)
        rises = [i for i in range(1, len(tclk)) if tclk[i - 1] == "0" and tclk[i] == "1"]
        self.assertEqual(set(b - a for a, b in zip(rises, rises[1:])), {8})


class TestEmitDesTree(unittest.TestCase):
    """The deserializer as a tree of 1:2 cells (--des tree)."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        cls.design = engine.design_link(LinkSpec(name="saker", word=8, des="tree"))
        cls.texts = emit_blocks(cls.design)
        write_all(cls.design, cls.tmp)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_tree_is_a_block_of_its_own(self):
        tree = self.texts["saker_dtree.v"]
        self.assertIn("module saker_dtree (clk, d, wclk, w);", tree)
        # Three stages for a word of eight: two divided clocks, each on the falling edge of the one before.
        self.assertIn("always @(negedge clk) c2 <= ~c2;", tree)
        self.assertIn("always @(negedge c2) c3 <= ~c3;", tree)
        self.assertNotIn("c4", tree)
        # A cell: a latch open while its clock is high, and two flip-flops on its rising edge.
        self.assertIn("always @(clk or d) if (clk) m1 <= d;", tree)
        self.assertIn("always @(posedge clk) begin o1 <= m1; e1 <= d; end", tree)
        self.assertIn("always @(posedge c3) begin o3 <= m3; e3 <= s2; end", tree)
        self.assertIn("assign wclk = c3;", tree)
        self.assertIn("assign w = s3;", tree)
        self.assertIn("The word is given 10 bits after the edge that took its\n// first bit.", tree)

    def test_the_decision_block_sends_its_bits_and_their_tags_through_a_tree_each(self):
        des = self.texts["saker_des.v"]
        self.assertIn("saker_dtree u_data (.clk(hck), .d(bitv), .wclk(rvalid), .w(rdata));", des)
        self.assertIn("saker_dtree u_dub  (.clk(hck), .d(dub), .wclk(dvalid), .w(rdub));", des)
        # Its clock: half the bit rate, an edge half a symbol (31.25 ps at 16 Gb/s) after each decision.
        self.assertIn("parameter integer THALF = 31250;", des)
        self.assertIn("always @(posedge smp) #(THALF) hck = ~hck;", des)
        # The shift register is gone, and the ports are the ones it had.
        self.assertNotIn("sr = {b, sr[7:1]};", des)
        self.assertNotIn("integer n = 0;", des)
        self.assertIn("module saker_des (smp, rst, c, ql, qh, sync_en, bitv, dub, rdata, rdub, rvalid,", des)
        self.assertIn("take\n// them on its falling edge.", des)

    def test_without_the_option_nothing_changes(self):
        texts = emit_blocks(engine.design_link(LinkSpec(name="saker", word=8)))
        self.assertNotIn("saker_dtree.v", texts)
        self.assertIn("sr = {b, sr[7:1]};", texts["saker_des.v"])
        self.assertIn("rdata <= sr; rdub <= sd; rvalid <= 1'b1; n = 0;", texts["saker_des.v"])
        self.assertNotIn("nwerr", texts["saker_tb.vams"])

    def test_a_word_of_two_bits_has_one_stage_and_the_clock_for_word_clock(self):
        tree = emit_blocks(engine.design_link(LinkSpec(name="saker", word=2, des="tree")))["saker_dtree.v"]
        self.assertIn("assign wclk = clk;", tree)
        self.assertIn("assign w = s1;", tree)
        self.assertNotIn("c2", tree)

    def test_the_word_must_be_a_power_of_two(self):
        with self.assertRaisesRegex(ValueError, "tree deserializer gives words of 2, 4, 8, 16"):
            LinkSpec(word=12, des="tree").resolved().validate()
        with self.assertRaisesRegex(ValueError, "des is shift or tree"):
            LinkSpec(des="demux").resolved().validate()
        LinkSpec(word=12).resolved().validate()

    def test_the_testbench_checks_the_words_as_well(self):
        tb = self.texts["saker_tb.vams"]
        self.assertIn("always @(negedge rvalid) if (init === 1'b0 && seen > `PGRIN_SETTLE) begin", tb)
        self.assertIn("if (wseen >= 7 && rdata[j] !== (wchk[6] ^ wchk[5])) nwerr = nwerr + 1;", tb)
        self.assertIn('$display("PGRIN words=%0d worderrors=%0d", nwords, nwerr);', tb)
        self.assertIn("3 * nones < 2 * nbits && nwerr == 0 && nwords > 0)", tb)

    def test_the_lanes_of_a_module_have_it_too(self):
        texts = emit_blocks(engine.design_link(LinkSpec(name="saker", word=8, des="tree", lanes=3, mm_offset=2e-3)))
        self.assertIn("saker_dtree.v", texts)
        self.assertIn("saker_dtree u_data (.clk(hck), .d(bitv), .wclk(rvalid), .w(rdata));", texts["saker_des.v"])
        self.assertIn("saker_des u_des", texts["saker_lane.vams"])

    def test_the_report_and_the_summary_say_what_it_is(self):
        from peregrine.emit.report import report_text
        self.assertIn("| Deserializer | A tree of 1:2 cells, 3 stages for words of 8 bits, on a clock of "
                      "8 GHz (half the bit rate); the word comes with a word clock |", report_text(self.design))
        self.assertNotIn("| Deserializer |", report_text(engine.design_link(LinkSpec(name="saker", word=8))))

    def test_cli_takes_the_deserializer(self):
        out = os.path.join(self.tmp, "cli")
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            self.assertEqual(main(["gen", "--name", "saker", "--word", "8", "--des", "tree", "-o", out]), 0)
        self.assertIn("deserializer      a tree of 1:2 cells, 3 stages", said.getvalue())
        self.assertTrue(os.path.isfile(os.path.join(out, "vams", "saker_dtree.v")))
        with open(os.path.join(out, "saker.json")) as f:
            self.assertEqual(json.load(f)["spec"]["des"], "tree")

    def test_the_link_check_does_not_take_its_twin(self):
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            self.assertEqual(main(["check", self.tmp, "--twin", "dtree"]), 2)
        self.assertIn("the deserializer tree's twin is standard cells, run on its own bench by `pgrin twin",
                      said.getvalue())

    @unittest.skipUnless(shutil.which("iverilog"), "iverilog not on PATH")
    def test_digital_and_structural_modules_elaborate(self):
        elaborate(self, self.tmp, self.texts, "saker_tb")


DES_BENCH = r"""`timescale 1fs/1fs
// Decisions to a decision block, a strobe for each: the words it gives, as it says they are to be taken.
module tb;
  reg smp = 1'b0, rst = 1'b0, sync_en = 1'b0;
  reg [1:0] c = 0, ql = 0, qh = 0;
  wire bitv, dub, rvalid, s1p, s1m, s0p, s0m, gd;
  wire [%(wm1)d:0] rdata, rdub;
  %(n)s_des u (.smp(smp), .rst(rst), .c(c), .ql(ql), .qh(qh), .sync_en(sync_en), .bitv(bitv), .dub(dub),
      .rdata(rdata), .rdub(rdub), .rvalid(rvalid), .s1p(s1p), .s1m(s1m), .s0p(s0p), .s0m(s0m), .gd(gd));
  reg [0:%(nm1)d] bits = %(nb)d'b%(bits)s;
  integer i;
  initial begin
    #(%(ui)d);
    for (i = 0; i < %(nb)d; i = i + 1) begin
      // The dubious tag is made the inverse of the bit: ql and not qh.
      c = {2{bits[i]}}; ql = {2{~bits[i]}};
      #(%(q)d) smp = 1'b1; $display("S %%0d", $time); #(%(p)d) smp = 1'b0; #(%(ui)d - %(q)d - %(p)d);
    end
    $finish;
  end
  always @(%(edge)s rvalid) $display("W %%b %%b %%0d", rdata, rdub, $time);
  always @(posedge rvalid) $display("R %%0d", $time);
endmodule
"""


@unittest.skipUnless(have_vvp(), "iverilog and a vvp that runs are not on PATH")
class TestDesTreeLogic(unittest.TestCase):
    """The generated decision block with a tree for deserializer (Icarus
    Verilog): the words are the bits decided, in order."""

    def words(self, word, des, nb=None, seed=5):
        import random
        nb = nb or 40 * word + 64
        rnd = random.Random(seed)
        bits = [rnd.randint(0, 1) for _ in range(nb)]
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        design = engine.design_link(LinkSpec(name="t", word=word, des=des))
        texts = emit_blocks(design)
        files = ["tb.v"]
        for f in ("t_des.v", "t_dtree.v"):
            if f in texts:
                with open(os.path.join(tmp, f), "w") as out:
                    out.write(texts[f])
                files.append(f)
        ui = int(round(design.ui * 1e15))
        with open(os.path.join(tmp, "tb.v"), "w") as f:
            f.write(DES_BENCH % dict(n="t", wm1=word - 1, nm1=nb - 1, nb=nb, bits="".join(map(str, bits)), ui=ui,
                                     q=ui // 4, p=ui // 16, edge="negedge" if des == "tree" else "posedge"))
        run = subprocess.run(["iverilog", "-g2005", "-o", "tb.vvp", "-s", "tb"] + files, cwd=tmp,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        self.assertEqual(run.returncode, 0, run.stdout)
        out = subprocess.run(["vvp", "tb.vvp"], cwd=tmp, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             universal_newlines=True).stdout
        rows = [l.split() for l in out.splitlines()]
        words = [(r[1], r[2], int(r[3])) for r in rows if r and r[0] == "W"]
        strobes = [int(r[1]) for r in rows if r and r[0] == "S"]
        rises = [int(r[1]) for r in rows if r and r[0] == "R"]
        return bits, words, strobes, rises, ui

    def in_order(self, word, des):
        bits, words, strobes, rises, ui = self.words(word, des)
        words = [w for w in words if "x" not in w[0]][4:]
        self.assertGreater(len(words), 20)
        got = "".join(w[0][::-1] for w in words)             # bit 0 was received first
        tags = "".join(w[1][::-1] for w in words)
        sent = "".join(map(str, bits))
        at = sent.find(got)
        self.assertGreaterEqual(at, 0, "word %d, %s: the words are not the bits in order" % (word, des))
        # The tags went the same way: each is here the inverse of its bit.
        self.assertEqual(tags, "".join("1" if b == "0" else "0" for b in got))
        return at, words, strobes, rises, ui

    def test_the_words_are_the_bits_in_order(self):
        for word in (2, 4, 8, 16, 64):
            self.in_order(word, "tree")

    def test_as_the_shift_register_s_are(self):
        for word in (2, 8, 16):
            self.in_order(word, "shift")

    def test_a_word_comes_as_many_bits_after_its_first_as_is_said(self):
        for word in (2, 8, 32):
            at, words, strobes, rises, ui = self.in_order(word, "tree")
            # The first counted word begins at bit `at`: decided at strobe `at`, taken by the tree half a
            # symbol later, and given on the word clock's rising edge before the falling one it was read on.
            taken = strobes[at] + ui // 2
            given = max(r for r in rises if r < words[0][2])
            self.assertEqual(given - taken, des_latency(LinkSpec(word=word)) * ui, "word %d" % word)

    def test_the_word_clock_has_one_period_for_each_word(self):
        _, _, _, rises, ui = self.words(8, "tree")
        self.assertEqual(set(b - a for a, b in zip(rises[2:], rises[3:])), {8 * ui})


class TestPattern(unittest.TestCase):
    """The test pattern itself (peregrine.pattern)."""

    def test_it_comes_round_after_all_its_bits_and_no_sooner(self):
        for order in (7, 9, 11):
            for word in (2, 8, 16):
                period = 2 ** order - 1
                q = pattern.bits(order, word, word + 3 * period)[word:]
                self.assertEqual(q[:period], q[period:2 * period])
                self.assertTrue(all(q[:period] != q[p:p + period] for p in range(1, period) if period % p == 0))
                # Inverted: one fewer ones than zeros in a period.
                self.assertEqual(sum(q[:period]), 2 ** (order - 1) - 1)

    def test_it_begins_with_a_word_of_zeros_and_goes_on_by_its_rule(self):
        for order in pattern.POLYNOMIALS:
            for word in (2, 8, 64):
                q = pattern.bits(order, word, 600)
                self.assertEqual(q[:word], [0] * word)
                self.assertEqual(q[word], 1)
                good, counted = pattern.follows(q[max(0, word - order):], order)
                self.assertEqual(good, counted)
                self.assertGreater(counted, 400)

    def test_a_wrong_bit_is_seen_three_times(self):
        q = pattern.bits(7, 8, 400)
        q[200] ^= 1
        good, counted = pattern.follows(q[8:], 7)
        self.assertEqual(counted - good, 3)        # itself, and the two it helps to make

    def test_the_next_word_is_made_from_the_last_bits_and_from_itself(self):
        # A word of 8 of the sequence of 7: the last two of its bits are made from its first.
        terms = pattern.terms(7, 8)
        self.assertEqual(terms[0], (("a", 6), ("a", 5)))
        self.assertEqual(terms[6], (("a", 0), ("x", 0)))
        self.assertEqual(terms[7], (("x", 0), ("x", 1)))
        # A word of 8 of the sequence of 31: all from bits made before it, and 31 of them held.
        self.assertTrue(all(a[0] == "a" and b[0] == "a" for a, b in pattern.terms(31, 8)))
        self.assertEqual(pattern.length(31, 8), 31)
        self.assertEqual(pattern.length(7, 8), 8)


class TestEmitPattern(unittest.TestCase):
    """The IP's own test pattern generator (--pattern)."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        cls.design = engine.design_link(LinkSpec(name="lanner", word=8, pattern=7))
        cls.texts = emit_blocks(cls.design)
        write_all(cls.design, cls.tmp)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_generator_is_a_block_of_its_own(self):
        pat = self.texts["lanner_pat.v"]
        self.assertIn("module lanner_pat (clk, rstb, next, w);", pat)
        self.assertIn("reg [7:0] a = 0;", pat)
        self.assertIn("assign x[0] = ~(a[6] ^ a[5]);", pat)
        self.assertIn("assign x[6] = ~(a[0] ^ x[0]);", pat)
        self.assertIn("assign x[7] = ~(x[0] ^ x[1]);", pat)
        self.assertIn("assign w = {a[0], a[1], a[2], a[3], a[4], a[5], a[6], a[7]};", pat)
        self.assertIn("always @(negedge clk or negedge rstb)\n    if (!rstb) a <= 0;\n"
                      "    else if (next) a <= {x[0], x[1], x[2], x[3], x[4], x[5], x[6], x[7]};", pat)
        self.assertIn("2**7 - 1 bits (x^7 + x^6 + 1), inverted", pat)
        self.assertIn("give it the transmitter's clock for clk", pat)

    def test_a_longer_sequence_holds_more_bits_than_the_word(self):
        pat = emit_blocks(engine.design_link(LinkSpec(name="lanner", word=8, pattern=31, ser="tree")))["lanner_pat.v"]
        self.assertIn("reg [30:0] a = 0;", pat)
        self.assertIn("assign x[0] = ~(a[30] ^ a[27]);", pat)
        self.assertIn("assign x[7] = ~(a[23] ^ a[20]);", pat)
        self.assertIn("else if (next) a <= {a[22:0], x[0], x[1], x[2], x[3], x[4], x[5], x[6],\n"
                      "                    x[7]};", pat)
        self.assertIn("give it the serializer's word clock (tclk) for clk", pat)

    def test_without_the_option_there_is_none(self):
        texts = emit_blocks(engine.design_link(LinkSpec(name="lanner", word=8)))
        self.assertNotIn("lanner_pat.v", texts)
        self.assertNotIn("PGRIN_PATTERN", texts["lanner_tb.vams"])
        self.assertIn(".tdata(tdata)", texts["lanner_tb.vams"])

    def test_the_order_is_one_of_those_it_has(self):
        with self.assertRaisesRegex(ValueError, "pattern is one of 7, 9, 11, 15, 23, 31"):
            LinkSpec(pattern=8).resolved().validate()

    def test_the_testbench_can_send_it_and_then_checks_it(self):
        tb = self.texts["lanner_tb.vams"]
        self.assertIn("`ifdef PGRIN_PATTERN\n  // The IP's own pattern in place of the testbench's words.\n"
                      "  reg [6:0] pchk = 0;\n  wire [7:0] tword;\n"
                      "  lanner_pat  u_pat  (.clk(clk_tx), .rstb(1'b1), .next(tnext), .w(tword));\n"
                      "`else\n  wire [7:0] tword = tdata;\n`endif\n", tb)
        self.assertIn(".tdata(tword)", tb)
        self.assertIn("`ifdef PGRIN_PATTERN\n      if (bitv !== ~(pchk[6] ^ pchk[5])) nerr = nerr + 1;\n`else\n"
                      "      if (bitv !== (chk[6] ^ chk[5])) nerr = nerr + 1;\n`endif\n", tb)
        self.assertIn("`ifdef PGRIN_PATTERN\n    pchk = {pchk[5:0], bitv};\n`endif\n", tb)

    def test_with_a_tree_it_steps_on_the_word_clock_once_the_clock_runs(self):
        tb = emit_blocks(engine.design_link(LinkSpec(name="lanner", word=8, pattern=31, ser="tree", des="tree")))[
            "lanner_tb.vams"]
        self.assertIn("lanner_pat  u_pat  (.clk(tclk), .rstb(1'b1), .next(tnext && tgo), .w(tword));", tb)
        self.assertIn("if (bitv !== ~(pchk[30] ^ pchk[27])) nerr = nerr + 1;", tb)
        # The words are checked by the same rule.
        self.assertIn("if (wseen >= 31 && rdata[j] !== ~(wchk[30] ^ wchk[27])) nwerr = nwerr + 1;", tb)
        self.assertIn("reg [30:0] wchk = 0;", tb)

    def test_the_report_and_the_summary_say_what_it_is(self):
        from peregrine.emit.report import report_text
        self.assertIn("| Test pattern | The pseudo-random sequence of 2^7 - 1 bits (x^7 + x^6 + 1), inverted, "
                      "made a word at a time by 8 flip-flops |", report_text(self.design))
        self.assertNotIn("| Test pattern |", report_text(engine.design_link(LinkSpec(name="lanner", word=8))))

    def test_cli_takes_the_pattern(self):
        out = os.path.join(self.tmp, "cli")
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            self.assertEqual(main(["gen", "--name", "lanner", "--word", "8", "--pattern", "31", "-o", out]), 0)
        self.assertIn("test pattern      the pseudo-random sequence of 2^31 - 1 bits (x^31 + x^28 + 1)", said.getvalue())
        self.assertTrue(os.path.isfile(os.path.join(out, "vams", "lanner_pat.v")))
        with open(os.path.join(out, "lanner.json")) as f:
            self.assertEqual(json.load(f)["spec"]["pattern"], 31)

    def test_the_link_check_asks_for_an_ip_that_has_one(self):
        from peregrine.check import check
        plain = os.path.join(self.tmp, "plain")
        write_all(engine.design_link(LinkSpec(name="lanner", word=8)), plain)
        with self.assertRaisesRegex(ValueError, "has no pattern generator: generate it with --pattern"):
            check(plain, pattern=True)
        lanes = os.path.join(self.tmp, "lanes")
        write_all(engine.design_link(LinkSpec(name="lanner", word=8, pattern=7, lanes=2, mm_offset=2e-3)), lanes)
        with self.assertRaisesRegex(ValueError, "is a module: its testbench gives each lane a stream of its own"):
            check(lanes, pattern=True)

    @unittest.skipUnless(shutil.which("iverilog"), "iverilog not on PATH")
    def test_digital_and_structural_modules_elaborate(self):
        elaborate(self, self.tmp, self.texts, "lanner_tb")


PAT_BENCH = r"""`timescale 1fs/1fs
// The pattern generator giving a serializer its words: the bits that come out, one read in each bit.
module tb;
  reg clk = 1'b0, rstb = %(rst0)s, go = 1'b0, hold = 1'b0;
  wire tnext, d;
  wire [%(wm1)d:0] w;
  %(ser)s
  t_pat u_pat (.clk(%(pclk)s), .rstb(rstb), .next(%(pnext)s && !hold), .w(w));
  initial begin #500; go = 1'b1; forever begin %(tick)s end end
  %(read)s
  initial begin %(events)s #(%(stop)d) $finish; end
endmodule
"""


@unittest.skipUnless(have_vvp(), "iverilog and a vvp that runs are not on PATH")
class TestPatternLogic(unittest.TestCase):
    """The generated pattern generator through the generated serializers
    (Icarus Verilog): what is sent is the pattern."""

    def sent(self, word, order, ser="shift", repair=0, nbits=900, rst0="1'b1", events=""):
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        spec = LinkSpec(name="t", word=word, pattern=order, ser=ser, repair=repair)
        texts = emit_blocks(engine.design_link(spec))
        files = ["tb.v"]
        for f in ("t_pat.v", "t_ser.v", "t_tree.v", "t_frm.v"):
            if f in texts:
                with open(os.path.join(tmp, f), "w") as out:
                    out.write(texts[f])
                files.append(f)
        tree = ser == "tree"
        with open(os.path.join(tmp, "tb.v"), "w") as f:
            f.write(PAT_BENCH % dict(
                wm1=word - 1, rst0=rst0, events=events, stop=1000 * nbits,
                ser=("wire tclk; t_ser u_ser (.clk(clk), .tdata(w), .tnext(tnext), .tclk(tclk), .d(d));" if tree
                     else "t_ser u_ser (.clk(clk), .tdata(w), .tnext(tnext), .d(d));"),
                pclk="tclk" if tree else "clk", pnext="tnext && go" if tree else "tnext",
                # A tree sends a bit on each edge of its clock, a shift register on each rising edge.
                tick="clk = ~clk; #1000;" if tree else "clk = 1'b1; #500 clk = 1'b0; #500;",
                read=('always @(clk) #300 if (go) $display("B %b", d);' if tree
                      else 'always @(posedge clk) #300 $display("B %b", d);')))
        run = subprocess.run(["iverilog", "-g2005", "-o", "tb.vvp", "-s", "tb"] + files, cwd=tmp,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        self.assertEqual(run.returncode, 0, run.stdout)
        out = subprocess.run(["vvp", "tb.vvp"], cwd=tmp, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             universal_newlines=True).stdout
        bits = [l.split()[1] for l in out.splitlines() if l.startswith("B ")]
        self.assertTrue(all(b in "01" for b in bits), out[-300:])
        return [int(b) for b in bits], spec

    def on_the_line(self, spec, n):
        """The first n bits the line carries: the pattern, and with a repair its blocks' parity."""
        data = pattern.bits(spec.pattern, spec.word, 2 * n)
        if not spec.repair:
            return data[:n]
        line = []
        for i in range(0, len(data) - spec.repair, spec.repair):
            block = data[i:i + spec.repair]
            line += block + [sum(block) & 1]
        return line[:n]

    def is_the_pattern(self, word, order, ser, repair=0):
        got, spec = self.sent(word, order, ser, repair)
        late = ser_latency(spec)
        want = self.on_the_line(spec, len(got) - late)
        self.assertEqual(got[late:], want, "word %d, order %d, %s, repair %d" % (word, order, ser, repair))
        self.assertEqual(set(got[:late]), {0} if late else set())

    def test_through_the_shift_register(self):
        for word, order in ((8, 7), (8, 31), (16, 7), (2, 9), (64, 15), (12, 23)):
            self.is_the_pattern(word, order, "shift")

    def test_through_the_tree(self):
        for word, order in ((8, 7), (8, 31), (16, 7), (2, 11), (64, 23)):
            self.is_the_pattern(word, order, "tree")

    def test_with_a_repair_the_blocks_have_their_parity(self):
        self.is_the_pattern(8, 9, "tree", 64)
        self.is_the_pattern(8, 7, "shift", 16)
        self.is_the_pattern(16, 31, "tree", 16)

    def test_reset_holds_it_at_its_start_and_lets_it_go_from_there(self):
        # Reset low for the first 40 bits: zeros; then the pattern from its start.
        got, spec = self.sent(8, 7, "shift", rst0="1'b0", events="#40000 rstb = 1'b1;")
        self.assertEqual(set(got[:40]), {0})
        first = got.index(1)
        self.assertEqual(got[first - 8:first - 8 + 300], pattern.bits(7, 8, 300))

    def test_it_waits_while_next_is_low(self):
        # Held from bit 100 for 64 bits: the word it had ready goes out for every word taken until it
        # may step again, nine times, and then it goes on from there.
        got, spec = self.sent(8, 7, "shift", events="#100200 hold = 1'b1; #64000 hold = 1'b0;")
        want = pattern.bits(7, 8, 400)
        self.assertEqual(got[:104], want[:104])
        self.assertEqual(got[104:176], want[104:112] * 9)
        self.assertEqual(got[176:400], want[112:336])


if __name__ == "__main__":
    unittest.main()
