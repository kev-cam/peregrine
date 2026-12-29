# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The alignment loops' twin: holds and two switched-capacitor integrators
(twin/sync_sg13g2.py).  What it is made of, how its runs are read and what
the link check does with it need no simulator; the runs on ngspice
(PDK_ROOT, ngspice, openvaf-r) are some minutes.
"""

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

from peregrine import check as check_mod
from peregrine import engine
from peregrine import twin
from peregrine.emit import write_all
from peregrine.pdk import sg13g2
from peregrine.spec import LinkSpec
from peregrine.twin import ngspice, rows, sync_sg13g2 as sync

HAVE_PDK = bool(os.environ.get("PDK_ROOT")) and os.path.isdir(
    os.path.join(os.environ.get("PDK_ROOT", ""), sg13g2.PDK, "libs.tech"))
SIZE = dict(c_p=180e-15, c_g=90e-15, v_p=0.2, v_g=0.21)


def link(rate=200e6, **kw):
    return engine.design_link(LinkSpec(name="tk", process="sg13g2", rate=rate, **kw))


class TestNetlist(unittest.TestCase):
    def setUp(self):
        self.lines = sync.netlist("tk_sync_sg13g2", SIZE, dialect="ngspice").splitlines()
        self.c = sync.circuit(SIZE)

    def line(self, start):
        got = [l for l in self.lines if l.startswith(start + " ")]
        self.assertEqual(len(got), 1, start)
        return got[0].split()

    def test_its_ports_are_the_block_s_and_the_symbols_strobe(self):
        self.assertEqual(sync.PORTS, ("m1", "m0", "s1p", "s1m", "s0p", "s0m", "init", "smp", "vph", "vgn"))
        self.assertIn(".subckt tk_sync_sg13g2 " + " ".join(sync.PORTS), self.lines)
        names = [m[0] for m in self.c.mos]
        self.assertEqual(len(names), len(set(names)))

    def test_a_hold_is_a_capacitor_and_one_switch_on_its_strobe(self):
        for h in sync.HOLDS:
            self.assertEqual(self.line("xsh" + h)[1:5], ["m" + h[0], "s" + h, "h" + h, "0"])
            self.assertEqual(self.line("ch" + h), ["ch" + h, "h" + h, "0", "%.6g" % sync.C_HOLD])
            # and is emptied at the start
            self.assertEqual(self.line("xsi" + h)[1:4], ["h" + h, "rst", "0"])

    def test_a_loop_s_two_capacitors_and_what_they_are_between(self):
        # the timing: the falling edges' holds less the rising ones'; the gain: the dither's lower
        # half's less its upper's.  Each hold is the first of one follower and the second of another,
        # or of two of a kind
        self.assertEqual(sync.PAIRS["p"], (("pa", "0p", "1p"), ("pb", "0m", "1m")))
        self.assertEqual(sync.PAIRS["g"], (("ga", "1m", "1p"), ("gb", "0m", "0p")))
        for loop, key in (("p", "c_p"), ("g", "c_g")):
            for name, first, second in sync.PAIRS[loop]:
                self.assertEqual(self.line("xm1" + name)[1:4], ["h" + first, "mf", "g" + name])
                self.assertEqual(self.line("xm2" + name)[1:4], ["h" + second, "ms", "g" + name])
                # one follower for both, its well on its own source
                self.assertEqual(self.line("xff" + name)[1:5], ["0", "g" + name, "a" + name, "a" + name])
                # and each hold on a gate that goes nowhere while the follower is on the other
                self.assertEqual(self.line("xn1" + name)[1:4], ["h" + first, "ms", "j1" + name])
                self.assertEqual(self.line("xn2" + name)[1:4], ["h" + second, "mf", "j2" + name])
                for k in "12":
                    self.assertEqual(self.line("xj%s%s" % (k, name))[1:5], ["vdd", "j%s%s" % (k, name), "vdd", "vdd"])
                self.assertEqual(self.line("ci" + name), ["ci" + name, "a" + name, "x" + loop, "%.6g" % SIZE[key]])

    def test_a_hold_is_on_as_many_gates_one_half_of_a_round_as_the_other(self):
        for h in sync.HOLDS:
            on = {"mf": 0, "ms": 0}
            for name, kind, d, g, src, b, w, l, ng in self.c.mos:
                if d == "h" + h and g in on:
                    on[g] += 1
                    self.assertEqual((w, l), sync.SWITCH_G[:2])
            self.assertEqual(on, {"mf": 2, "ms": 2}, h)

    def test_an_integrator_s_capacitor_goes_either_way_round(self):
        for loop in "pg":
            x, o, u, w = "x" + loop, "o" + loop, "u" + loop, "w" + loop
            self.assertEqual(self.line("cf" + loop), ["cf" + loop, u, w, "%.6g" % sync.C_INT[loop]])
            self.assertEqual(self.line("xia" + loop)[1:4], [x, "fa", u])
            self.assertEqual(self.line("xic" + loop)[1:4], [w, "fa", o])
            self.assertEqual(self.line("xib" + loop)[1:4], [x, "fb", w])
            self.assertEqual(self.line("xid" + loop)[1:4], [u, "fb", o])
            # nothing else switches on the integrator's input: the amplifier's gate, the two
            # capacitor switches and the input capacitors
            on_x = [l.split()[0] for l in self.lines if " %s " % x in l + " "]
            self.assertEqual(sorted(on_x), sorted(["xa1" + loop, "xia" + loop, "xib" + loop]
                                                  + ["ci" + n for n, _, _ in sync.PAIRS[loop]]))
            # the amplifier: the pair into two sinks, then cascodes to a mirror, the input on the
            # mirror's own side and the reference on the other; and a second stage
            self.assertEqual(self.line("xa1" + loop)[1:4], ["n" + loop, x, "t" + loop])
            self.assertEqual(self.line("xa2" + loop)[1:4], ["r" + loop, "vx" + loop, "t" + loop])
            self.assertEqual(self.line("xa3" + loop)[1:4], ["n" + loop, "nb", "0"])
            self.assertEqual(self.line("xa4" + loop)[1:4], ["r" + loop, "nb", "0"])
            self.assertEqual(self.line("xa7" + loop)[1:4], ["d" + loop, "nc", "n" + loop])
            self.assertEqual(self.line("xa8" + loop)[1:4], ["e" + loop, "nc", "r" + loop])
            self.assertEqual(self.line("xa9" + loop)[1:4], ["d" + loop, "d" + loop, "vdd"])
            self.assertEqual(self.line("xa0" + loop)[1:4], ["e" + loop, "d" + loop, "vdd"])
            self.assertEqual(self.line("xa5" + loop)[1:4], [o, "e" + loop, "0"])
            # the output goes to the control through a switch and a follower
            self.assertEqual(self.line("xxo" + loop)[1:4], [o, "sh", "k" + loop])
            self.assertEqual(self.line("xof" + loop)[1:5], ["0", "k" + loop, sync.PORT[loop], sync.PORT[loop]])

    def test_the_two_lines_of_a_pair_are_made_alike(self):
        # each rises only when the other has been low for two gates' time: the same gap both ways
        # and both from the edge of an inverter that drives that one gate and is driven by one that
        # drives two inverters
        self.assertEqual(self.line("xtap")[1:3], ["tb0", "t"])
        self.assertEqual(self.line("xtcp")[1:3], ["tt0", "tb0"])
        self.assertEqual(self.line("xtep")[1:3], ["tt", "tb0"])
        self.assertEqual(self.line("xtfp")[1:3], ["tb", "tt0"])
        self.assertEqual(self.line("xtgp")[1:3], ["tz", "tt0"])
        for sig, out, other in (("tt", "mf", "ms"), ("tb", "ms", "mf")):
            self.assertEqual(self.line("x%sd0p" % out)[1:3], [out + "_0", other])
            self.assertEqual(self.line("x%sd1p" % out)[1:3], [out + "_1", out + "_0"])
            self.assertEqual({self.line("x%sana" % out)[2], self.line("x%sanb" % out)[2]}, {sig, out + "_1"})
            # slow edges: a capacitor on the line, and the other line's gate looks for it well down
            self.assertEqual(self.line("c" + out), ["c" + out, out, "0", "%.6g" % sync.C_SLOW])
            self.assertIn("w=%.6g" % (4 * sync.GATE_N[0]), self.line("x%sd0n" % out))
            self.assertIn("w=%.6g" % sync.SWITCH[0], self.line("x%sd0p" % out))

    def test_the_ring_and_the_wait(self):
        # four flip-flops on the strobe, the last one's inverse back to the first: eight states
        self.assertEqual(sync.STATES, 8)
        # the flip-flops' clock is the strobe's inverse: the ring steps when the strobe falls, by
        # when a hold is off its matcher
        self.assertEqual(self.line("xkcp")[1:3], ["c", "smp"])
        self.assertEqual(self.line("xkdp")[1:3], ["cb", "c"])
        # (a clock that every flip-flop hangs on: inverters of four times the logic's)
        self.assertIn("w=%.6g" % (sync.GATE_P[0] * sync.CLOCK), self.line("xkcp"))
        # which way round a round is: one flip-flop turns over as a round begins (the ring's last
        # falls), the capacitors' switches follow it, and a second takes it half a round later (the
        # ring's last rises) for the followers
        self.assertEqual(self.line("xfkt1n")[1], "kb")
        self.assertEqual(self.line("xfkt1n")[2], "qd")       # (its first gate is open while its clock, the last's inverse, is low)
        self.assertEqual(self.line("xftt1n")[1], "k")
        self.assertEqual(self.line("xftt1n")[2], "qdb")
        for name, d in (("a", "qdb"), ("b", "qa"), ("c", "qb"), ("d", "qc")):
            self.assertEqual(self.line("xf%st1n" % name)[1], d)
        # the counter of rounds stops itself: its first stage's clock is the ring's last and not `go`
        self.assertEqual({self.line("xwkna")[2], self.line("xwknb")[2]}, {"qdb", "go"})
        self.assertEqual(2 ** (sync.WAIT - 1) * sync.STATES, 256)
        self.assertEqual(len(self.c.mos), 415)

    def test_when_the_outputs_are_taken(self):
        # the ring's second high and its fourth low: the third and fourth states of a round, in
        # the rounds in which the capacitors are the second way round, and all through the wait
        self.assertEqual(self.line("xohp")[1:3], ["qbb", "qb"])
        self.assertEqual({self.line("xobna")[2], self.line("xobnb")[2]}, {"qbb", "qd"})
        self.assertEqual({self.line("xocna")[2], self.line("xocnb")[2]}, {"sh_x", "k"})
        self.assertEqual({self.line("xodna")[2], self.line("xodnb")[2]}, {"sh_y", "go"})
        for loop in "pg":
            self.assertIn("w=%.6g" % sync.SWITCH[0], self.line("xxo" + loop))
            self.assertEqual(self.line("co" + loop), ["co" + loop, "k" + loop, "0", "%.6g" % sync.C_OUT])

    def test_each_loop_s_reference_is_a_divider_of_its_own(self):
        for loop in "pg":
            top, bottom = float(self.line("rrt" + loop)[3]), float(self.line("rrb" + loop)[3])
            self.assertAlmostEqual(1.2 * bottom / (top + bottom), SIZE["v_" + loop], places=6)
            self.assertEqual(self.line("rrb" + loop)[1:3], ["vx" + loop, "0"])
            self.assertEqual(self.line("crf" + loop)[1:3], ["vx" + loop, "0"])

    @unittest.skipUnless(HAVE_PDK, "PDK_ROOT does not point at the IHP SG13G2 PDK")
    def test_for_the_link_it_carries_its_own_cards(self):
        text = sync.netlist("tk_sync_sg13g2", SIZE)
        cards = set(re.findall(r"^\.model (\S+) psp103va$", text, re.M))
        self.assertTrue(cards and all(c.startswith("sy_sg13_lv_") for c in cards), cards)
        self.assertEqual(set(re.findall(r"^x\S+ \S+ \S+ \S+ \S+ (\S+) w=", text, re.M)), cards)


class TestInTheLink(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pgrin-sync-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        write_all(link(), self.tmp)
        with open(os.path.join(self.tmp, "vams", "tk_rx.vams")) as f:
            self.rx = f.read()
        with open(os.path.join(self.tmp, "vamos", "shells.v")) as f:
            self.shells = f.read()

    def test_the_receiver_gives_it_the_symbols_strobe(self):
        rx, shells = sync.in_the_link(self.rx, self.shells, "tk")
        inst = re.search(r"^  tk_sync u_sync \((.*?)\);\n", rx, re.M | re.S).group(1)
        conn = dict(re.findall(r"\.(\w+)\(([^()]*)\)", inst))
        self.assertEqual(sorted(conn), sorted(sync.PORTS))
        self.assertEqual(conn["smp"], "smp")
        # and nothing else of the receiver is changed
        self.assertEqual(rx.replace(".init(init), .smp(smp),", ".init(init),"), self.rx)
        shell = re.search(r"^module tk_sync \((.*?)\);\n(.*?)^endmodule\n", shells, re.M | re.S)
        self.assertEqual(shell.group(1).split(", "), list(sync.PORTS))
        self.assertEqual(re.findall(r"^  output (\w+);$", shell.group(2), re.M), ["vph", "vgn"])
        self.assertIn("  input smp;\n", shell.group(2))
        self.assertEqual(shells.count("module "), self.shells.count("module "))
        with self.assertRaisesRegex(ValueError, "no alignment block"):
            sync.in_the_link(self.rx.replace("u_sync", "u_other"), self.shells, "tk")

    def test_a_subckt_that_has_the_strobe_among_its_ports(self):
        path = os.path.join(self.tmp, "x.sp")
        with open(path, "w") as f:
            f.write(sync.netlist("tk_sync_sg13g2", SIZE, dialect="ngspice")
                    + "\n.subckt plain m1 m0 s1p s1m s0p s0m init vph vgn\n.ends\n")
        self.assertTrue(sync.wants_strobe(path, "tk_sync_sg13g2"))
        self.assertFalse(sync.wants_strobe(path, "plain"))
        self.assertFalse(sync.wants_strobe(path, "absent"))

    def test_the_link_check_takes_it(self):
        self.assertIn("sync", twin.IN_THE_LINK)
        self.assertIs(twin.generator("sync", "sg13g2"), sync)

    def record(self, block="sync", size=None):
        os.makedirs(os.path.join(self.tmp, "twins"), exist_ok=True)
        sub = "tk_%s_sg13g2" % block
        with open(os.path.join(self.tmp, "twins", sub + ".json"), "w") as f:
            json.dump(dict(block=block, subckt=sub, size=dict(SIZE, c_hold=6e-14) if size is None else size), f)
        return sub

    @unittest.skipUnless(HAVE_PDK, "PDK_ROOT does not point at the IHP SG13G2 PDK")
    def test_a_twin_with_its_parts_errors_drawn_for_the_link(self):
        with self.assertRaisesRegex(ValueError, "run `pgrin twin .* sync` first"):
            twin.drawn(self.tmp, "sync", 1005)
        sub = self.record()
        path, name = twin.drawn(self.tmp, "sync", 1005)
        self.assertEqual((path, name), (os.path.join(self.tmp, "twins", "tk_sync_sg13g2_drawn1005.sp"), sub))
        with open(path) as f:
            text = f.read()
        # the twin of the record's size with that seed's errors, under the twin's own name
        self.assertEqual(text, sync.netlist(sub, SIZE, "* Every part's error drawn, with seed 1005.",
                                            cards=sg13g2.Cards(tag=sync.CARD_TAG), seed=1005))
        self.assertIn(".subckt tk_sync_sg13g2 ", text)
        self.assertEqual(text.count(" delvto="), 415)
        self.assertTrue(sync.wants_strobe(path, sub))
        # another seed is another file, and the twin's own is left as it is
        self.assertNotEqual(twin.drawn(self.tmp, "sync", 1006)[0], path)
        self.assertEqual(sorted(os.listdir(os.path.join(self.tmp, "twins"))),
                         ["tk_sync_sg13g2.json", "tk_sync_sg13g2_drawn1005.sp", "tk_sync_sg13g2_drawn1006.sp"])
        # the delay's and the generators' too; the integrator's generator draws none
        self.record("vcdl", dict(c=8e-14))
        self.record("pred", {})
        for block, count in (("vcdl", 21), ("pred", None)):
            path, name = twin.drawn(self.tmp, block, 1005)
            with open(path) as f:
                text = f.read()
            self.assertIn(".subckt tk_%s_sg13g2 " % block, text)
            self.assertEqual(text.count(" delvto="), text.count("\nx"))
            if count:
                self.assertEqual(text.count(" delvto="), count)
        with self.assertRaisesRegex(ValueError, r"can be drawn \(have: pred, sync, vcdl\)"):
            twin.drawn(self.tmp, "dint", 1005)

    @unittest.skipUnless(HAVE_PDK, "PDK_ROOT does not point at the IHP SG13G2 PDK")
    def test_a_start_that_the_simulator_does_not_find_is_said(self):
        class Ran:
            returncode, pid = 1, 0

            def __init__(self, *args, **kw):
                pass

            def communicate(self, timeout=None):
                return "vamos: tools\n** Fatal: VACASK initialize failed for netlist /x/vamos.sim\n", None

        with mock.patch.object(check_mod, "find_vamos", return_value="/bin/true"), \
                mock.patch.object(check_mod.subprocess, "Popen", Ran):
            res = check_mod.check(self.tmp)
        self.addCleanup(shutil.rmtree, res["dir"], True)        # a run that fails is kept
        self.assertFalse(res["ok"])
        said = check_mod.format_result(res)
        self.assertIn("VACASK initialize failed for netlist /x/vamos.sim", said)
        self.assertIn("operating point at the start was not found", said)
        # and another failure is left as it is
        Ran.communicate = lambda self, timeout=None: ("vamos: error: no such file\n", None)
        with mock.patch.object(check_mod, "find_vamos", return_value="/bin/true"), \
                mock.patch.object(check_mod.subprocess, "Popen", Ran):
            res = check_mod.check(self.tmp)
        self.addCleanup(shutil.rmtree, res["dir"], True)
        self.assertNotIn("operating point", check_mod.format_result(res))
        self.assertIn("no such file", check_mod.format_result(res))

    def test_the_check_is_given_the_drawn_twin(self):
        from peregrine import cli
        sub = self.record()
        with open(os.path.join(self.tmp, "twins", sub + ".sp"), "w") as f:
            f.write(sync.netlist(sub, SIZE))
        asked = {}

        def check(ip, **kw):
            asked.update(kw)
            return dict(ok=True)

        with mock.patch("peregrine.check.check", check), mock.patch("peregrine.check.format_result", lambda r: "ok"), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(cli.main(["check", self.tmp, "--twin", "sync", "--drawn", "1007"]), 0)
            self.assertEqual(asked["twins"], {"tk_sync": (os.path.join(self.tmp, "twins", "tk_sync_sg13g2_drawn1007.sp"), sub)})
            self.assertIn("the sync twin with every part's error drawn, seed 1007", out.getvalue())
            self.assertEqual(cli.main(["check", self.tmp, "--twin", "sync"]), 0)
            self.assertEqual(asked["twins"], {"tk_sync": (os.path.join(self.tmp, "twins", "tk_sync_sg13g2.sp"), sub)})
            self.assertEqual(asked["timeout"], 900.0)
            # a long run of a link with twins is given the time it takes
            self.assertEqual(cli.main(["check", self.tmp, "--twin", "sync", "--symbols", "1800", "--timeout", "3600"]), 0)
            self.assertEqual((asked["timeout"], asked["symbols"]), (3600.0, 1800))


class TestReadingTheRuns(unittest.TestCase):
    def three(self, slope):
        """slope(dp, dg) -> the two controls' volts a symbol."""
        d = link()
        sy = d.blocks["sync"]
        step = (1.0 / d.spec.rate) / sy["c_loop"]

        def simulate(design, twins_dir, sub, size, corner="typical", dp=0.0, dg=0.0, symbols=sync.SYMBOLS, pdk_root=None,
                     keep=None):
            return dict(corner=corner, dp=dp, dg=dg, start=(0.59, 0.6), slope=slope(dp, dg), ripple=(1e-4, 2e-4),
                        model=(sy["gp"] * step * 2 * dp, -sy["gg"] * step * 2 * dg), supply=2e-4, power=2.4e-4)

        with mock.patch.object(sync, "simulate", simulate):
            return sync._three(d, "/nowhere", "x", SIZE, "typical", None), (sy["gp"] * step, sy["gg"] * step)

    def test_loops_as_the_block_s(self):
        r, (kp, kg) = self.three(lambda dp, dg: (0.0, 0.0))
        self.assertEqual(r["offset"], (float("inf"), float("inf")))       # a twin that does not move at all
        d = link()
        sy = d.blocks["sync"]
        step = (1.0 / d.spec.rate) / sy["c_loop"]
        r, _ = self.three(lambda dp, dg: (sy["gp"] * step * 2 * dp, -sy["gg"] * step * 2 * dg))
        self.assertAlmostEqual(r["rate"][0], 1.0)
        self.assertAlmostEqual(r["rate"][1], 1.0)
        self.assertEqual(r["offset"], (0.0, 0.0))
        self.assertEqual(r["cross"], (0.0, 0.0))
        self.assertTrue(sync._good(r))

    def test_a_loop_at_half_the_rate_and_one_that_moves_with_nothing_to_find(self):
        d = link()
        sy = d.blocks["sync"]
        step = (1.0 / d.spec.rate) / sy["c_loop"]
        # the timing at half the block's rate; the gain's control moving as for 0.3 mV of error,
        # which is a loop that stands still with its error 0.3 mV the other way
        r, _ = self.three(lambda dp, dg: (0.5 * sy["gp"] * step * 2 * dp, -sy["gg"] * step * (2 * dg + 0.3e-3)))
        self.assertAlmostEqual(r["rate"][0], 0.5)
        self.assertAlmostEqual(r["rate"][1], 1.0)
        self.assertAlmostEqual(r["offset"][0], 0.0)
        self.assertAlmostEqual(r["offset"][1], -0.3e-3, delta=1e-9)
        # a slow loop comes in later and is not failed for it; one that moves by itself as for more
        # than half a millivolt is, and so is one that goes the wrong way or twice as fast
        self.assertTrue(sync._good(r))
        r, _ = self.three(lambda dp, dg: (0.9 * sy["gp"] * step * 2 * dp, -sy["gg"] * step * (2 * dg + 0.7e-3)))
        self.assertFalse(sync._good(r))
        r, _ = self.three(lambda dp, dg: (-0.5 * sy["gp"] * step * 2 * dp, -sy["gg"] * step * 2 * dg))
        self.assertFalse(sync._good(r))
        r, _ = self.three(lambda dp, dg: (2.0 * sy["gp"] * step * 2 * dp, -sy["gg"] * step * 2 * dg))
        self.assertFalse(sync._good(r))

    def test_what_one_loop_s_difference_does_to_the_other(self):
        d = link()
        sy = d.blocks["sync"]
        step = (1.0 / d.spec.rate) / sy["c_loop"]
        r, _ = self.three(lambda dp, dg: (sy["gp"] * step * 2 * (dp + 0.1 * dg), -sy["gg"] * step * 2 * dg))
        self.assertAlmostEqual(r["cross"][0], 0.1)
        self.assertAlmostEqual(r["cross"][1], 0.0)

    def test_what_a_record_says(self):
        d = link()
        r = dict(corner="typical", start=(0.595, 0.596), rate=(1.01, 0.98), offset=(4e-5, -6e-5), cross=(0.0, 0.0),
                 ripple=(2e-4, 3e-4), supply=2.3e-4, power=2.76e-4)
        rec = dict(subckt="tk_sync_sg13g2", size=dict(SIZE, c_hold=sync.C_HOLD, c_int=[150e-15, 250e-15], transistors=415,
                                                       states=8, wait=256),
                   measured=dict(rate=200e6, at_rate=r, corners=dict(slow=dict(r, corner="slow")),
                                 reach=((0.47, 0.72), (0.48, 0.71))))
        text = sync.summary(rec, d)
        self.assertIn("holds             four of 60 fF", text)
        self.assertIn("415 transistors; the loops are let go 256 symbols after the start", text)
        self.assertIn("integrators       two: 150 fF and 250 fF, with input capacitors of 180 fF (timing) and 90 fF (gain)", text)
        self.assertIn("the loops move at 1.01 and 0.98 of the block's rates", text)
        self.assertIn("they stand still at 40 uV and -60 uV of the block's error", text)
        self.assertIn("slow corner       ss transistors, 1.08 V, 125 C: ", text)
        self.assertIn("the controls      can go from 470 mV to 720 mV (timing) and from 480 mV to 710 mV (gain)", text)
        # a record without the draws says so; one with them says what they gave
        self.assertIn("not in that       parts that are not alike, a layout, the bias current", text)
        self.assertNotIn("rms (timing)", text)
        dr = dict(corner="typical", draws=32, lost=0, mean=(2e-4, -1e-4), sigma=(7.5e-4, 6.9e-4), worst=(2.3e-3, 1.3e-3),
                  start=(4.6e-3, 4.4e-3), each=[])
        rec["measured"]["drawn"] = dict(typical=dr, fast=dict(dr, corner="fast", draws=30, lost=2, sigma=(8.9e-4, 8.3e-4)))
        text = sync.summary(rec, d)
        self.assertIn("  not alike         transistors, capacitors and resistors with errors of their own, from the PDK's models: "
                      "the loops stand still at 750 uV rms (timing) and 690 uV rms (gain) of the block's error, at the most "
                      "2.3 mV and 1.3 mV, over 32 twins\n", text)
        self.assertIn("    fast corner     the loops stand still at 890 uV rms (timing) and 830 uV rms (gain)", text)
        self.assertIn("over 30 twins; 2 more did not run", text)
        self.assertIn("not in that       a layout, the bias current and the supply as circuits", text)


class TestSizing(unittest.TestCase):
    def size(self, rate_of):
        """rate_of(size) -> the two loops' rates over the block's."""
        d = link()
        sy = d.blocks["sync"]
        tried = []

        def simulate(design, twins_dir, sub, size, corner="typical", dp=0.0, dg=0.0, symbols=sync.SYMBOLS, pdk_root=None,
                     keep=None):
            # each control starts a follower's 0.4 V above its reference
            return dict(start=(size["v_p"] + 0.4, size["v_g"] + 0.41))

        def three(design, twins_dir, sub, size, corner, pdk_root):
            tried.append(dict(size))
            return dict(corner=corner, rate=rate_of(size), offset=(0.0, 0.0), cross=(0.0, 0.0), ripple=(0.0, 0.0),
                        start=(0.6, 0.6), supply=2e-4, power=2.4e-4)

        with mock.patch.object(sync, "simulate", simulate), mock.patch.object(sync, "_three", three):
            size, m = sync.size_twin(d, "/nowhere", "x", log=lambda *a: None)
        return size, m, tried, (sy["vph0"], sy["vgn0"])

    def test_each_reference_puts_its_control_where_the_design_s_loop_rests(self):
        size, m, tried, want = self.size(lambda z: (1.0, 1.0))
        self.assertAlmostEqual(size["v_p"] + 0.4, want[0], places=6)
        self.assertAlmostEqual(size["v_g"] + 0.41, want[1], places=6)
        self.assertEqual(len(tried), 1)

    def test_capacitors_for_the_block_s_rates(self):
        # a loop's rate goes as its input capacitor: a second run confirms the size
        size, m, tried, _ = self.size(lambda z: (0.8 * z["c_p"] / sync.C_IN["p"], 1.25 * z["c_g"] / sync.C_IN["g"]))
        self.assertAlmostEqual(size["c_p"], sync.C_IN["p"] / 0.8)
        self.assertAlmostEqual(size["c_g"], sync.C_IN["g"] / 1.25)
        self.assertEqual(len(tried), 2)
        # what comes back is the size that was run last, and that run
        self.assertEqual(tried[-1], size)
        self.assertAlmostEqual(m["rate"][0], 1.0)

    def test_a_loop_too_slow_for_any_capacitor_is_left_at_the_most(self):
        size, m, tried, _ = self.size(lambda z: (0.3 * z["c_p"] / sync.C_IN["p"], 1.0))
        self.assertAlmostEqual(size["c_p"], sync.C_MOST)
        self.assertEqual(tried[-1], size)
        self.assertAlmostEqual(m["rate"][0], 0.3 * sync.C_MOST / sync.C_IN["p"])

    def test_a_loop_that_goes_the_wrong_way(self):
        with self.assertRaisesRegex(ValueError, "the wrong way"):
            self.size(lambda z: (-0.5, 1.0))


class TestTransistorsNotAlike(unittest.TestCase):
    def test_every_transistor_is_of_one_part(self):
        part = sync.parts()
        c = sync.circuit(SIZE)
        self.assertEqual(sorted(part), sorted(t[0] for t in c.mos))
        count = {k: sum(v == k for v in part.values()) for k in sync.PARTS}
        self.assertEqual(count, dict(holds=8, gates=24, followers=8, amplifiers=27, turn=8, outputs=6, logic=334))
        self.assertEqual(part["sh1p"], "holds")
        self.assertEqual(part["m1pa"], "gates")
        self.assertEqual(part["j2gb"], "gates")
        self.assertEqual(part["ffpa"], "followers")
        self.assertEqual(part["a1g"], "amplifiers")
        self.assertEqual(part["bn"], "amplifiers")
        self.assertEqual(part["icp"], "turn")
        self.assertEqual(part["ofg"], "outputs")
        self.assertEqual(part["fat1n"], "logic")

    def mos(self, **kw):
        return {l.split()[0][1:]: l for l in sync.netlist("x", SIZE, dialect="ngspice", **kw).splitlines()
                if l.startswith("x")}

    def test_with_a_seed_every_transistor_has_errors_of_its_own(self):
        # as it is written: the PDK's own wrappers, and nothing drawn
        plain = self.mos()
        self.assertEqual(len(plain), 415)
        self.assertTrue(all(" sg13_lv_" in l and "own_" not in l for l in plain.values()))
        a = self.mos(seed=1001)
        self.assertEqual(a, self.mos(seed=1001))
        self.assertNotEqual(a, self.mos(seed=1002))
        for name, l in a.items():
            f = plain[name].split()
            kind = f[5][len("sg13_lv_")]
            w, length = float(f[6][2:]), float(f[7][2:])
            # the wrapper that takes its errors, the geometry as drawn, and the errors the PDK's figures give
            self.assertEqual(l.split()[:10], f[:5] + ["pg_lv_%smos" % kind] + f[6:])
            self.assertEqual(l, sg13g2.mos_line(name, f[1], f[2], f[3], f[4], f[5], w, length, int(f[8][3:]), 1,
                                                sg13g2.mos_errors(kind, w, length, 1001, "sync." + name)), name)
        # a switch on a follower's gate, 0.15 um by 0.13 um: its threshold is tens of millivolts off
        vt = [float(re.search(r"own_vt=(\S+)", a[n]).group(1)) for n, p in sync.parts().items() if p == "gates"
              and " pg_lv_nmos " in a[n]]
        self.assertEqual(len(vt), 16)
        self.assertGreater(np.std(vt), 0.012)
        self.assertLess(np.std(vt), 0.05)

    def test_errors_in_some_of_the_parts_only(self):
        plain, a = self.mos(), self.mos(seed=1001)
        some = self.mos(seed=1001, drawn=("holds", "turn"))
        part = sync.parts()
        # those parts' transistors have the errors they have when all are drawn; the others are as written
        for name, l in some.items():
            self.assertEqual(l, a[name] if part[name] in ("holds", "turn") else plain[name], name)
        self.assertEqual(sum(" pg_lv_" in l for l in some.values()), 16)
        with self.assertRaisesRegex(ValueError, "drawn"):
            sync.netlist("x", SIZE, dialect="ngspice", seed=1001, drawn=("hold",))

    @unittest.skipUnless(HAVE_PDK, "PDK_ROOT does not point at the IHP SG13G2 PDK")
    def test_the_link_s_file_has_the_same_errors(self):
        a = self.mos(seed=1001)
        text = sync.netlist("x", SIZE, seed=1001)
        link_s = {l.split()[0][1:]: l for l in text.splitlines() if l.startswith("x")}
        self.assertEqual(sorted(link_s), sorted(a))
        for name in ("m1pa", "sh1p", "a1g", "fat1n"):
            f = a[name].split()
            own = [float(x.split("=")[1]) for x in f[10:]]
            got = dict(x.split("=") for x in link_s[name].split()[6:])
            self.assertAlmostEqual(float(got["w"]), float(f[6][2:]) + own[0], delta=1e-15)
            self.assertAlmostEqual(float(got["l"]), float(f[7][2:]) + own[1], delta=1e-15)
            self.assertEqual((float(got["delvto"]), float(got["factuo"])), (own[2], own[3]))
        # the cards are those of the geometries as drawn: no more of them than without a seed
        self.assertEqual(text.count(".model "), sync.netlist("x", SIZE).count(".model "))
        # and the capacitors
        cap = lambda t: re.search(r"^ch1p h1p 0 (\S+)$", t, re.M).group(1)
        self.assertEqual(cap(text), cap(sync.netlist("x", SIZE, dialect="ngspice", seed=1001)))
        self.assertNotIn("delvto", sync.netlist("x", SIZE))

    def test_with_a_seed_its_capacitors_and_resistors_are_not_what_they_were_drawn_to_be(self):
        def passive(**kw):
            net = sync.netlist("x", SIZE, dialect="ngspice", **kw)
            return ({k: float(v) for k, v in re.findall(r"^([cr]\w+) \S+ \S+ (\S+)$", net, re.M)},
                    [l for l in net.splitlines() if not re.match(r"[cr]\w+ \S+ \S+ \S+$", l)])

        exact, rest = passive()
        # four holds, four input capacitors, two integrators', and what else there is; the two dividers
        self.assertEqual(sum(k.startswith("c") for k in exact), 18)
        self.assertEqual(sorted(k for k in exact if k.startswith("r")), ["rrbg", "rrbp", "rrtg", "rrtp", "rzg", "rzp"])
        a, rest_a = passive(seed=1001)
        self.assertEqual(a, passive(seed=1001)[0])
        self.assertNotEqual(a, passive(seed=1002)[0])
        for k, v in exact.items():
            self.assertNotEqual(a[k], v, k)
            # a capacitor: a hundredth for a square micron; a resistor: a piece of polysilicon half a micron wide
            sigma = rows.mim_spread(v) if k.startswith("c") else rows.rppd_spread(0.5e-6, rows.rppd_length(v, 0.5e-6))
            self.assertLess(abs(a[k] / v - 1.0), 5 * sigma, k)
        self.assertAlmostEqual(rows.mim_spread(exact["ch1p"]), 0.0016, delta=0.0001)        # a hold of 60 fF
        self.assertAlmostEqual(rows.rppd_spread(0.5e-6, rows.rppd_length(exact["rrbp"], 0.5e-6)), 0.0022, delta=0.0002)
        # one kind only: the others as they are drawn, and that kind's errors the same as with both
        c_only, rest_c = passive(seed=1001, drawn=("capacitors",))
        r_only, _ = passive(seed=1001, drawn=("resistors",))
        for k, v in exact.items():
            self.assertEqual(c_only[k], a[k] if k.startswith("c") else v, k)
            self.assertEqual(r_only[k], a[k] if k.startswith("r") else v, k)
        # and the transistors then as written
        self.assertEqual(rest_c, rest)
        self.assertNotEqual(rest_a, rest)
        # with transistors' parts named, the passive ones are exact unless named too
        self.assertEqual(passive(seed=1001, drawn=("gates",))[0], exact)
        self.assertEqual(passive(seed=1001, drawn=("gates", "capacitors"))[0], c_only)

    def test_a_drawn_run_is_at_its_corner_with_the_errors_in_its_deck(self):
        d = link()
        asked = []

        def waves(netlist, signals, tstep, tstop, cache_dir, pdk_root=None, **kw):
            asked.append((kw, netlist))
            t = np.linspace(0.0, tstop, 4000)
            return t, [0.6 + 0.0 * t, 0.6 + 0.0 * t, -2e-4 + 0.0 * t]

        with mock.patch.object(ngspice, "waves", waves):
            sync.simulate(d, "/nowhere", "x", SIZE, symbols=40)
            sync.simulate(d, "/nowhere", "x", SIZE, "slow", symbols=40, seed=1003, drawn=("gates",))
        # the corner is the PDK's plain one either way: the errors are in the deck, not the simulator's to draw
        self.assertEqual(asked[0][0]["corner"], "mos_tt")
        self.assertNotIn(" pg_lv_", asked[0][1])
        self.assertEqual(asked[1][0]["corner"], "mos_ss")
        self.assertIsNone(asked[1][0].get("seed"))
        self.assertEqual(asked[1][1].count(" pg_lv_"), 24)
        self.assertEqual(asked[1][1].count(" sg13_lv_"), 415 - 24)
        # the capacitors and the resistors are drawn with the run's seed, where they are not left out
        hold = lambda net: re.search(r"^ch1p h1p 0 (\S+)$", net, re.M).group(1)
        self.assertEqual(hold(asked[0][1]), "6e-14")
        self.assertEqual(hold(asked[1][1]), "6e-14")
        with mock.patch.object(ngspice, "waves", waves):
            sync.simulate(d, "/nowhere", "x", SIZE, "slow", symbols=40, seed=1003)
        self.assertEqual(asked[2][1].count(" pg_lv_"), 415)
        self.assertNotEqual(hold(asked[2][1]), "6e-14")
        self.assertEqual(hold(asked[2][1]), hold(sync.netlist("x", SIZE, dialect="ngspice", seed=1003)))

    def spread(self, slope, draws=6, **kw):
        """slope(seed) -> the two controls' volts a symbol with nothing to find, or None for a run that fails."""
        d = link()
        sy = d.blocks["sync"]
        step = (1.0 / d.spec.rate) / sy["c_loop"]
        seen = []

        def simulate(design, twins_dir, sub, size, corner="typical", dp=0.0, dg=0.0, symbols=sync.SYMBOLS, pdk_root=None,
                     keep=None, seed=None, drawn=None):
            seen.append((corner, dp, dg, seed, drawn))
            got = slope(seed)
            if got is None:
                raise ValueError("ngspice stopped")
            return dict(corner=corner, slope=got, start=(0.59 + 1e-3 * (seed % 3), 0.6))

        at = dict(corner="fast", rate=(0.5, 2.0))
        with mock.patch.object(sync, "simulate", simulate):
            return sync.spread(d, "/nowhere", "x", SIZE, at, draws=draws, **kw), (sy["gp"] * step, sy["gg"] * step), seen

    def test_what_the_loops_are_off_by_over_the_draws(self):
        d = link()
        sy = d.blocks["sync"]
        step = (1.0 / d.spec.rate) / sy["c_loop"]
        # a twin at half the block's rate (timing) and twice it (gain) whose loops stand still at these errors
        errs = {1001: (1e-3, 0.0), 1002: (-1e-3, 2e-3), 1003: (3e-3, -2e-3), 1004: (-3e-3, 0.0)}
        r, _, seen = self.spread(lambda seed: (-0.5 * sy["gp"] * step * errs[seed][0], 2.0 * sy["gg"] * step * errs[seed][1]),
                                 draws=4)
        # (the draws go several at once, in no order)
        self.assertEqual(sorted(x[3] for x in seen), [1001, 1002, 1003, 1004])
        self.assertTrue(all(x[:3] == ("fast", 0.0, 0.0) and x[4] is None for x in seen))
        self.assertEqual((r["corner"], r["draws"], r["lost"]), ("fast", 4, 0))
        for k in (0, 1):
            v = [errs[seed][k] for seed in sorted(errs)]
            self.assertAlmostEqual(r["mean"][k], np.mean(v), delta=1e-9)
            self.assertAlmostEqual(r["sigma"][k], np.std(v, ddof=1), delta=1e-9)
            self.assertAlmostEqual(r["worst"][k], np.max(np.abs(v)), delta=1e-9)
            for got, want in zip(r["each"], v):
                self.assertAlmostEqual(got[k], want, delta=1e-9)
        self.assertGreater(r["start"][0], 0.0)
        self.assertEqual(r["start"][1], 0.0)

    def measured(self, sigma, draws=32):
        d = link()
        three = lambda corner: dict(corner=corner, rate=(1.0, 1.0), offset=(0.0, 0.0), cross=(0.0, 0.0), ripple=(1e-3, 1e-3),
                                    start=(0.6, 0.6), supply=2e-4, power=2.4e-4)
        asked = []

        def spread(design, twins_dir, sub, size, at, draws=None, pdk_root=None, only=None):
            asked.append(at["corner"])
            return dict(corner=at["corner"], draws=sync.DRAWS, lost=0, mean=(0.0, 0.0), sigma=sigma(at["corner"]),
                        worst=(2e-3, 2e-3), start=(4e-3, 4e-3), each=[])

        log = []
        with mock.patch.object(sync, "_three", lambda design, tw, sub, size, corner, pdk_root: three(corner)), \
                mock.patch.object(sync, "reach", lambda *a, **k: ((0.44, 0.76), (0.43, 0.8))), \
                mock.patch.object(sync, "spread", spread), mock.patch.object(sync, "DRAWS", draws):
            return sync.measure(d, "/nowhere", "x", SIZE, three("typical"), log=log.append), asked, log

    def test_a_twin_is_drawn_at_each_corner(self):
        m, asked, log = self.measured(lambda corner: (0.7e-3, 0.8e-3))
        self.assertEqual(asked, ["typical", "slow", "fast"])
        self.assertEqual(sorted(m["drawn"]), ["fast", "slow", "typical"])
        self.assertTrue(m["ok"])
        self.assertTrue(any("32 twins at each corner" in l for l in log))
        self.assertTrue(any("fast corner: the loops stand still at 700 uV rms (timing)" in l for l in log))
        # one loop's offset too widely spread at one corner, and the twin is not good
        m, _, _ = self.measured(lambda corner: (0.7e-3, 1.6e-3 if corner == "slow" else 0.8e-3))
        self.assertFalse(m["ok"])
        # no draws: nothing said of them, and the verdict is of the twin with its transistors alike
        m, asked, log = self.measured(lambda corner: (9.0, 9.0), draws=0)
        self.assertEqual((asked, m["drawn"]), ([], {}))
        self.assertTrue(m["ok"])

    def test_draws_that_do_not_run(self):
        r, _, seen = self.spread(lambda seed: None if seed == 1002 else (1e-6 * (seed - 1003), 0.0), only=("gates",))
        self.assertEqual((r["draws"], r["lost"]), (5, 1))
        self.assertIsNone(r["each"][1])
        self.assertTrue(all(x[4] == ("gates",) for x in seen))
        with self.assertRaisesRegex(ValueError, "2 of 6 draws"):
            self.spread(lambda seed: (0.0, 0.0) if seed < 1003 else None)


@unittest.skipUnless(HAVE_PDK and ngspice.available(), "needs PDK_ROOT, ngspice and openvaf-r")
class TestSyncOnNgspice(unittest.TestCase):
    """The twin of a 200 Mb/s link's alignment loops, sized and run at the three corners, and six of it
    with its transistors' errors drawn at each: half an hour on six runs at a time."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-sync-")
        cls.d = link()
        write_all(cls.d, cls.tmp)
        cls.log = []
        # six twins drawn at each corner, not the thirty-two of a build: that the draws run and are read
        with mock.patch.object(sync, "DRAWS", 6):
            cls.rec = twin.build(cls.tmp, "sync", log=cls.log.append)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, True)

    def test_its_loops_are_the_block_s(self):
        m = self.rec["measured"]
        self.assertTrue(m["ok"], self.log)
        a = m["at_rate"]
        sy = self.d.blocks["sync"]
        self.assertAlmostEqual(a["start"][0], sy["vph0"], delta=0.01)
        self.assertAlmostEqual(a["start"][1], sy["vgn0"], delta=0.01)
        for r in [a] + list(m["corners"].values()):
            for k in (0, 1):
                # (this link's block is quicker than the twin's capacitors are let make it)
                self.assertGreater(r["rate"][k], sync.RATE[0])
                self.assertLess(r["rate"][k], sync.RATE[1])
                self.assertLess(abs(r["offset"][k]), sync.OFFSET)
                self.assertLess(abs(r["cross"][k]), 0.2)
            self.assertLess(r["power"], 0.5e-3)

    def test_with_transistors_that_are_not_alike(self):
        m = self.rec["measured"]
        self.assertEqual(sorted(m["drawn"]), ["fast", "slow", "typical"])
        for corner, d in m["drawn"].items():
            self.assertEqual((d["corner"], d["draws"], d["lost"]), (corner, 6, 0))
            for k in (0, 1):
                # tenths of a millivolt to a millivolt or so (of six twins: a build draws thirty-two), where the
                # twin with its transistors alike has hundredths
                self.assertGreater(d["sigma"][k], 0.05e-3)
                self.assertLess(d["sigma"][k], sync.DRAWN)
                self.assertLess(d["worst"][k], 4e-3)
                # the controls start some millivolts from where the references put them
                self.assertGreater(d["start"][k], 1e-3)
                self.assertLess(d["start"][k], 15e-3)
        self.assertIn("not alike", sync.summary(self.rec, self.d))

    def test_what_is_written(self):
        with open(os.path.join(self.tmp, "twins", "tk_sync_sg13g2.sp")) as f:
            text = f.read()
        self.assertIn(".subckt tk_sync_sg13g2 " + " ".join(sync.PORTS), text)
        self.assertTrue(sync.wants_strobe(os.path.join(self.tmp, "twins", "tk_sync_sg13g2.sp"), "tk_sync_sg13g2"))
        self.assertIn("the loops are let go 256 symbols", sync.summary(self.rec, self.d))


@unittest.skipUnless(HAVE_PDK and ngspice.available() and check_mod.find_vamos(), "needs PDK_ROOT, ngspice, openvaf-r and vamos")
class TestSyncInTheLink(unittest.TestCase):
    """The link with the twin in the alignment block's place, on vamos: the twin's own runs and
    then some minutes of the link."""

    def test_the_link_passes_with_it(self):
        tmp = tempfile.mkdtemp(prefix="pgrin-sync-")
        self.addCleanup(shutil.rmtree, tmp, True)
        ip = os.path.join(tmp, "tk")
        d = link(length=2e-3, word=8)
        write_all(d, ip)
        with mock.patch.object(sync, "DRAWS", 0):         # (the link takes the twin as it is written)
            twin.build(ip, "sync", log=lambda *a: None)
        res = check_mod.check(ip, twins={"tk_sync": twin.twin_paths(ip, "tk", "sync", "sg13g2")}, timeout=3600.0)
        self.addCleanup(shutil.rmtree, res["dir"], True)
        self.assertTrue(res["ok"], check_mod.format_result(res))
        self.assertEqual((res["errors"], res["dubious"]), (0, 0))
        self.assertLess(abs(res["vph"] - res["vph_expected"]) * d.blocks["vcdl"]["k_d"] / d.ui, 0.03)
        self.assertAlmostEqual(res["vgn"] / res["vgn_expected"], 1.0, delta=0.03)


if __name__ == "__main__":
    unittest.main()
