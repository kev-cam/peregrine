# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Frames: what they are, what they make of a lane's errors, the blocks that
are written for them, and two ends of a connection run in logic (on Icarus
Verilog, where there is one)."""

import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from peregrine import engine, frames, repair
from peregrine.emit import write_all
from peregrine.emit.vams import emit_blocks
from peregrine.emit.vamos import emit_harness
from peregrine.spec import LinkSpec

BASE = dict(name="f", rate=4e9, length=2e-3, word=8, lanes=3, spares=1, repair=64, frame=4)


def _bits(data):
    return [(b >> (7 - i)) & 1 for b in data for i in range(8)]


def _number(bits):
    return int("".join(str(b) for b in bits), 2)


class TestAFrame(unittest.TestCase):
    def test_its_sizes(self):
        lay = frames.layout(64, 16, 32, 4)
        self.assertEqual((lay["bits"], lay["line"]), (1024, 1040))
        # six rows are kept; a number tells twelve rows apart and more
        self.assertEqual((lay["kept"], lay["seq"], lay["numbers"]), (6, 4, 16))
        self.assertGreaterEqual(lay["numbers"], 2 * lay["kept"] + 1)
        self.assertEqual(lay["header"], 2 * 4 + 8)
        self.assertEqual(lay["payload"], 1024 - 16 - 32)
        # a longer window wants more numbers
        self.assertEqual(frames.layout(64, 16, 32, 8)["seq"], 5)
        self.assertEqual(frames.layout(64, 16, 32, 8)["header"], 18)

    def test_its_header_s_fields_do_not_overlap(self):
        lay = frames.layout(64, 16, 32, 4)
        f = frames.fields(lay)
        used = []
        for lo, n in f.values():
            used += list(range(lo, lo + n))
        self.assertEqual(len(used), len(set(used)))
        self.assertEqual(sorted(used), list(range(lay["header"])))
        self.assertEqual(f["seq"], (0, 4))
        self.assertEqual(f["st"][1], 2)
        # the swing's code has three bits at the least, and as many as its steps want
        self.assertEqual(f["pw"][1], 3)
        more = frames.layout(64, 16, 32, 4, power=15)
        self.assertEqual((more["pw"], more["header"], frames.fields(more)["pw"][1]), (4, 17, 4))
        self.assertEqual(frames.layout(64, 16, 32, 4, power=7)["header"], 16)

    def test_the_swing_at_a_code(self):
        self.assertEqual(frames.swing_at(15, 15), 1.0)
        self.assertAlmostEqual(frames.swing_at(0, 15), frames.LOWEST)
        # every step the same ratio
        r = [frames.swing_at(c + 1, 15) / frames.swing_at(c, 15) for c in range(15)]
        self.assertAlmostEqual(max(r), min(r))
        self.assertAlmostEqual(r[0], frames.LOWEST ** (-1 / 15.0))
        self.assertEqual(frames.swing_at(3, 0), 1.0)

    def test_what_is_not_a_frame(self):
        with self.assertRaisesRegex(ValueError, "16, 24, 32 or 64"):
            frames.layout(64, 16, 48, 4)
        with self.assertRaisesRegex(ValueError, "no frame without a repair"):
            frames.layout(0, 16, 32, 4)
        with self.assertRaisesRegex(ValueError, "no room for data"):
            frames.layout(8, 4, 32, 4)

    def test_the_check_is_the_usual_crc(self):
        # the catalogue's values for "123456789": CRC-16/GENIBUS and CRC-64/WE are these polynomials
        # with the register begun all ones and its complement sent
        text = _bits(b"123456789")
        self.assertEqual(_number(frames.crc_bits(text, 16)), 0xD64E)
        self.assertEqual(_number(frames.crc_bits(text, 64)), 0x62EC59E3F1A4F00A)
        for c in frames.CRCS:
            self.assertEqual(len(frames.crc_bits(text, c)), c)
            # a frame of nothing does not pass
            self.assertNotEqual(_number(frames.crc_bits([0] * 200, c)), 0)

    def test_how_many_wrong_bits_a_check_is_sure_of(self):
        self.assertEqual(frames.distance(16, 1024), 4)
        self.assertEqual(frames.distance(24, 1024), 6)
        self.assertEqual(frames.distance(32, 1024), 6)
        self.assertEqual(frames.distance(64, 1024), 6)
        # past its polynomial's period the 24-bit check passes two wrong bits
        self.assertEqual(frames.distance(24, 4096), 2)
        # what is found is so: a pattern of that many wrong bits that passes, by looking for one
        import itertools
        syn, r, full = [], 1, frames.POLYS[16] | (1 << 16)
        for _ in range(64):
            syn.append(r)
            r <<= 1
            if r >> 16:
                r ^= full
        self.assertFalse(any(a ^ b ^ c == 0 for a, b, c in itertools.combinations(syn, 3)))
        self.assertFalse(any(a == b for a, b in itertools.combinations(syn, 2)))

    def test_no_two_lanes_start_their_scrambling_alike(self):
        seeds = [frames.seed(k) for k in range(128)]
        self.assertEqual(len(set(seeds)), 128)
        self.assertTrue(all(0 < x < 2 ** 23 for x in seeds))


class TestWhatTheFramesMakeOfALane(unittest.TestCase):
    lay = frames.layout(64, 16, 64, 4)

    def test_the_chance_a_frame_and_a_row_arrive_wrong(self):
        p_block = 2e-9 * 65 / 2.0
        self.assertAlmostEqual(frames.p_frame(2e-9, 64, 16), 1 - (1 - p_block) ** 16, delta=1e-15)
        self.assertEqual(frames.p_frame(0.5, 64, 16), 1.0)
        part, p_row = frames.share(1e-3, 6, 4)
        self.assertAlmostEqual(p_row, 1 - (1 - 1e-3) ** 6)
        self.assertAlmostEqual(part, (1 - p_row) / (1 + 3 * p_row))
        self.assertEqual(frames.share(0.0, 6, 4), (1.0, 0.0))
        self.assertEqual(frames.share(1.0, 6, 4)[0], 0.0)

    def test_what_the_check_does_not_see(self):
        # a check as long as a block is sure of a frame with one block wrong: two must be
        lam = 16 * 1e-6 * 65 / 2.0
        chance, bits = frames.unseen(1e-6, self.lay)
        self.assertEqual(bits, 64)
        self.assertAlmostEqual(chance / (lam ** 2 / 2.0 * 2.0 ** -63), 1.0, delta=1e-3)
        # a shorter one is sure of none
        short = frames.layout(64, 16, 32, 4)
        chance, bits = frames.unseen(1e-6, short)
        self.assertEqual(bits, 32)
        self.assertAlmostEqual(chance / (lam * 2.0 ** -31), 1.0, delta=1e-3)
        # with wrong bits two to a block, three blocks must be wrong for a check that sees five bits
        chance, bits = frames.unseen(1e-6, short, pairs=True)
        self.assertEqual(bits, 6)
        self.assertAlmostEqual(chance / (lam ** 3 / 6.0 * 2.0 ** -31), 1.0, delta=1e-3)
        self.assertEqual(frames.unseen(0.0, short)[0], 0.0)

    def test_where_a_right_frame_leaves_the_check(self):
        import random
        rnd = random.Random(7)
        for crc in frames.CRCS:
            poly, top, mask = frames.POLYS[crc], 1 << (crc - 1), (1 << crc) - 1
            for n in (1, 40, 224):
                bits = [rnd.randint(0, 1) for _ in range(n)]
                reg = mask
                for b in bits + frames.crc_bits(bits, crc):
                    fb = bool(reg & top) ^ bool(b)
                    reg = (reg << 1) & mask
                    if fb:
                        reg ^= poly
                self.assertEqual(reg, frames.residue(crc), (crc, n))
        self.assertEqual(frames.residue(16), 0x1D0F)            # the CCITT check's own, as everyone has it

    def test_where_a_lane_s_scrambling_starts(self):
        a = [frames.start(k) for k in range(64)]
        self.assertEqual(len(set(a)), 64)
        self.assertTrue(all(0 < x < 2 ** 58 for x in a))
        # the first of the 58 bits is the first the lane's own 23 give
        s = frames.seed(3)
        self.assertEqual(frames.start(3) & 1, ((s >> 22) ^ (s >> 17)) & 1)

    def test_what_a_lane_may_do(self):
        for lanes, again in ((1, 0.01), (7, 0.01), (7, 0.001)):
            ber = frames.lane_target(1e-15, self.lay, lanes, again)
            got = frames.reckon(ber, self.lay, lanes)
            self.assertLessEqual(got["p_row"], again)
            self.assertLessEqual(got["delivered"], 1e-15)
            more = frames.reckon(1.01 * ber, self.lay, lanes)
            self.assertTrue(more["p_row"] > again or more["delivered"] > 1e-15)
        # more lanes to a row, less for each
        self.assertLess(frames.lane_target(1e-15, self.lay, 7, 0.01), frames.lane_target(1e-15, self.lay, 1, 0.01))

    def test_the_rows_on_their_way(self):
        # frames of sixteen blocks, the ends a few words apart: four rows
        self.assertEqual(frames.rows_needed(self.lay, 40), 4)
        # ends a frame's time apart: more
        self.assertGreater(frames.rows_needed(self.lay, 1040), 4)
        # short frames are a block ahead for a quarter of their time
        self.assertEqual(frames.rows_needed(frames.layout(64, 4, 32, 4), 40), 4)
        self.assertGreater(frames.rows_needed(frames.layout(64, 1, 16, 8), 40), 4)


class TestTheSpecification(unittest.TestCase):
    def test_what_frames_want(self):
        with self.assertRaisesRegex(ValueError, "they want a repair"):
            LinkSpec(**{**BASE, "repair": 0}).resolved()
        with self.assertRaisesRegex(ValueError, "they want frames"):
            LinkSpec(**{**BASE, "frame": 0}).resolved()
        with self.assertRaisesRegex(ValueError, "not all of them"):
            LinkSpec(**{**BASE, "spares": 3}).resolved()
        with self.assertRaisesRegex(ValueError, "16, 24, 32 or 64"):
            LinkSpec(**{**BASE, "crc": 20}).resolved()
        with self.assertRaisesRegex(ValueError, "two repair blocks or more"):
            LinkSpec(**{**BASE, "frame": 1, "crc": 16, "window": 6}).resolved()
        with self.assertRaisesRegex(ValueError, "under a half"):
            LinkSpec(**{**BASE, "again": 0.6}).resolved()
        with self.assertRaisesRegex(ValueError, "0 \\(it does not\\) to 31"):
            LinkSpec(**{**BASE, "power": 32}).resolved()
        with self.assertRaisesRegex(ValueError, "it wants frames"):
            LinkSpec(**{**BASE, "frame": 0, "spares": 0, "power": 15}).resolved()
        with self.assertRaisesRegex(ValueError, "swings of their own"):
            LinkSpec(**{**BASE, "power": 15, "mm_swing": 0.02}).resolved()

    def test_a_window_too_short_for_the_line(self):
        with self.assertRaisesRegex(ValueError, "window must be at least"):
            engine.design_link(LinkSpec(**{**BASE, "window": 2}))

    def test_a_lane_s_target_is_what_the_frames_allow(self):
        s = LinkSpec(**BASE).resolved()
        self.assertGreater(s.lane_ber, 1e6 * s.ber)
        self.assertEqual(LinkSpec(**{**BASE, "frame": 0, "spares": 0}).resolved().lane_ber, s.ber)
        # noise that is new for every bit: wrong bits come two to a block
        self.assertFalse(s.pairs)
        self.assertTrue(LinkSpec(**{**BASE, "repair_common": 0.0}).resolved().pairs)

    def test_the_blocks_repaired_on_a_lane_that_is_as_bad_as_it_may_be(self):
        # by the rule for noise that is new for every bit: (n - 1) Q(root 2 q) after the repair where
        # Q(q) is on the line, and a bit turned over in every block with an odd number wrong
        for ber in (1e-10, 1e-7, 4e-5):
            share = repair.repaired(65, ber)
            raw = share / 65.0                                  # nearly: few blocks have three wrong
            q = float(repair.sure(raw))
            self.assertAlmostEqual(64 * float(repair.qfunc(math.sqrt(2.0) * q)) / ber, 1.0, delta=0.05)
            # many blocks are repaired for each that comes out wrong (which has two wrong bits):
            # fifteen where a row in a hundred is lost, hundreds on a lane held more tightly
            self.assertGreater(share, (10 if ber > 1e-6 else 200) * ber * 65 / 2.0)
            # and more swing leaves fewer
            self.assertLess(repair.repaired(65, ber, 1.05), share)
        self.assertGreater(repair.repaired(65, 1e-7), repair.repaired(65, 1e-10))

    def test_what_an_end_goes_by_for_the_swing_it_asks(self):
        # the error rate to deliver is what holds these lanes (a check of 32 bits): a row is then lost
        # three times in 100 000, far too seldom to count, and a block in a thousand is repaired
        s = LinkSpec(**{**BASE, "power": 15}).resolved()
        g = frames.gauge(s)
        self.assertEqual(g["repaired"], repair.repaired(65, s.lane_ber))
        self.assertAlmostEqual(g["repaired"], 0.00094, delta=0.00002)
        self.assertLess(frames.reckon(s.lane_ber, frames.layout(64, 4, 32, 4, 15), 2)["p_row"], 1e-4)
        # so the rows are counted over 4096, where 31 repairs are too many and fewer than 7 too few
        self.assertEqual((g["rows"], g["blocks"], g["rhi"], g["rlo"]), (4096, 4096 * 2 * 4, 31, 7))
        self.assertEqual((g["phi"], g["plo"]), (41, 10))
        # with a check of 64 bits it is the rows sent again that hold them: one in a hundred lost
        # goes with a block in fifty repaired, and 1024 rows are enough to count over
        s = LinkSpec(**{**BASE, "power": 15, "crc": 64}).resolved()
        g = frames.gauge(s)
        self.assertAlmostEqual(frames.reckon(s.lane_ber, frames.layout(64, 4, 64, 4, 15), 2)["p_row"], 0.01, delta=1e-4)
        self.assertAlmostEqual(g["repaired"], 0.019, delta=0.0005)
        self.assertEqual((g["rows"], g["rhi"], g["rlo"], g["phi"], g["plo"]), (1024, 156, 39, 10, 2))
        # a code more swing leaves 1.5 times fewer repairs there: a quarter is room enough
        self.assertAlmostEqual(g["step"], 1.55, delta=0.02)
        # with four large steps one leaves six times fewer, and the lower count is half of that
        g = frames.gauge(LinkSpec(**{**BASE, "power": 4, "crc": 64}).resolved())
        self.assertGreater(g["step"], 6.0)
        self.assertEqual((g["rhi"], g["rlo"]), (156, int(156 / (2 * g["step"]))))
        # a stricter requirement is counted over more rows, never fewer repairs
        g = frames.gauge(LinkSpec(**{**BASE, "power": 15, "ber": 1e-18}).resolved())
        self.assertGreater(g["rows"], 4096)
        self.assertGreaterEqual(g["rhi"], frames.REPAIRS)


class TestGenerated(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.design = engine.design_link(LinkSpec(**BASE))
        cls.out = emit_blocks(cls.design)

    def test_the_blocks(self):
        for f in ("f_ftx.v", "f_frx.v", "f_conn.v", "f_net_tb.v"):
            self.assertIn(f, self.out)
        lay = self.design.blocks["frame"]
        self.assertEqual((lay["payload"], lay["header"], lay["crc"]), (4 * 64 - 16 - 32, 16, 32))
        self.assertEqual(lay["data_lanes"], 2)
        conn = self.out["f_conn.v"]
        self.assertIn("parameter integer HOLD = 3;", conn)
        self.assertIn("input [415:0] sdata;", conn)             # two lanes' payloads
        self.assertIn("output [623:0] tpay;", conn)             # three lanes'
        self.assertIn("32'h1edc6f41", self.out["f_ftx.v"])
        # the receiver's check runs over the whole frame and is right where it ends at one value
        self.assertIn("ok = (c == 32'h1c2d19ed);", self.out["f_frx.v"])
        # none of it without frames
        plain = emit_blocks(engine.design_link(LinkSpec(**{**BASE, "frame": 0, "spares": 0})))
        self.assertFalse([f for f in plain if re.search(r"_(ftx|frx|conn|net_tb)\.v$", f)])

    def test_the_blocks_are_written_as_hardware(self):
        # every register with its width and a reset, nothing set at the start but by that
        for b in ("f_ftx.v", "f_frx.v", "f_conn.v"):
            text = self.out[b]
            self.assertNotIn("initial", text.split("module ")[1], b)
            self.assertIn("negedge rstb)", text, b)
            # an integer is a loop's count and nothing else
            for names in re.findall(r"^\s*integer ([^;]+);", text, re.M):
                self.assertTrue(set(n.strip() for n in names.split(",")) <= {"i", "k", "ri", "rk"}, (b, names))
            self.assertNotRegex(text, r"reg [^;]*= ")
        # a frame is made a word at a time and its check is a tree of XORs.  A word's bits of the payload
        # and header are picked while the word before it is made: the first two words' from pay and hdr
        # as they are when the frame begins, the others' from what is held of them
        ftx = self.out["f_ftx.v"]
        self.assertIn("module f_ftx (clk, rstb, tnext, tdata, pay, hdr, start, soon);", ftx)
        self.assertIn("input [57:0] start;", ftx)
        for text in ("wire [223:0] now = {hdr, pay};", "reg [223:16] hp;", "        dw = now[7:0];",
                     "        dn = now[15:8];", "        hp <= now[223:16];", "        dw = dq;",
                     "          1: dn = hp[23:16];", "          26: dn = hp[223:216];", "      dq <= dn;"):
            self.assertIn(text, ftx)
        self.assertNotIn("27: dn", ftx)
        # the check takes a word in when the next is made, from where it stands in the output: its first
        # bits are of the register and that word together
        self.assertRegex(ftx, r"cp\[31\] = \^\(\{td, crc\} & 40'h[0-9a-f]+\);")
        self.assertIn("for (i = 0; i < 8; i = i + 1) word[i] = ~cp[31 - i];", ftx)
        self.assertIn("for (i = 0; i < 8; i = i + 1) word[i] = ~crc[31 - i];", ftx)
        # where the check begins inside a word, of that word's own bits as well
        mixed = emit_blocks(engine.design_link(LinkSpec(**{**BASE, "word": 16, "crc": 24})))["f_ftx.v"]
        self.assertRegex(mixed, r"cm\[23\] = \^\(\{ba\[7:0\], td, crc\} & 48'h[0-9a-f]+\);")
        self.assertIn("          13: dn[7:0] = hp[231:224];", mixed)
        self.assertIn("for (i = 8; i < 16; i = i + 1) word[i] = ~cm[23 + 8 - i];", mixed)
        self.assertRegex(self.out["f_frx.v"], r"c\[0\] = \^\(\{fdata, c0\} & 96'h[0-9a-f]+\);")
        # the rows kept are six registers, and a lane's payload its own place in the row or the one before
        conn = self.out["f_conn.v"]
        self.assertIn("reg [415:0] keep0, keep1, keep2, keep3, keep4, keep5;", conn)
        self.assertIn("        if (slot == 1) tpay_r[623:416] = row[415:208];", conn)
        self.assertNotIn("if (slot == 0) tpay_r[623:416]", conn)
        # the receiving half's clock is the word's: a frame and a half of it before a row is looked at
        self.assertIn("parameter integer TMO = 49;", conn)
        tb = self.out["f_net_tb.v"]
        self.assertIn(".start(58'h%x)" % frames.start(0), tb)
        self.assertIn("#(`PGRIN_T0 - 1) rstb = 1'b1;", tb)
        self.assertIn("forever begin bck_a = 1'b1; #(2000000 / 2) bck_a = 1'b0;", tb)

    def test_what_the_report_says(self):
        r = self.design.report
        x = r["frames"]
        self.assertEqual((x["lanes"], x["spares"]), (2, 1))
        self.assertAlmostEqual(x["data_rate"], 2 * 4e9 * x["data"])
        self.assertTrue(x["meets_ber"])
        self.assertEqual(r["ber_target"], self.design.spec.lane_ber)
        from peregrine.emit.report import frames_text
        text = frames_text(self.design)
        self.assertIn("frames of 4 repair blocks: 208 bits of payload, a header of 16 and a check of 32", text)
        self.assertIn("each of the 2 lanes that carry data, with 1 more to spare", text)

    def test_a_swing_the_connection_turns_down(self):
        d = engine.design_link(LinkSpec(**{**BASE, "power": 15}))
        out = emit_blocks(d)
        # the driver's swing by a code, through the transmitter
        self.assertIn("module f_drv (d, pw0, pw1, pw2, pw3, pad);", out["f_drv.vams"])
        self.assertIn("swing * exp(-kstep * (15.0 - code))", out["f_drv.vams"])
        k = float(re.search(r"kstep = ([0-9.e-]+);", out["f_drv.vams"]).group(1))
        self.assertAlmostEqual(math.exp(-15 * k), frames.LOWEST, places=6)
        self.assertIn("module f_tx (clk, tdata, tnext, pw, pad);", out["f_tx.vams"])
        self.assertIn(".pw0(pw[0]), .pw1(pw[1]), .pw2(pw[2]), .pw3(pw[3]),", out["f_tx.vams"])
        # the connection counts the blocks repaired and the rows it could not take (frames.gauge)
        conn = out["f_conn.v"]
        for text in ("parameter integer PWIN = 4096;", "parameter integer PHI = 41;", "parameter integer PLO = 10;",
                     "parameter integer RHI = 31;", "parameter integer RLO = 7;",
                     "output [3:0] swing, ask;", "swing_r <= 15; ask_r = 15;",
                     "input [8:0] rfix;", "0.094% of their blocks, 32768 in PWIN rows"):
            self.assertIn(text, conn)
        # a row is looked at in one clock, counted in the next (cq, lq, fq) and the counts weighed in the one
        # after (wq), a lane lost a clock behind (kq); neither count goes on past what is too many
        for text in ("cq <= 1'b1;", "lq <= !ok && miss && !nak;", "kq <= (kick != kicked);",
                     "if (prow >= PWIN) wq = 1'b1;", "if (lq && plost <= PHI) plost = plost + 1'b1;",
                     "if (pfix <= RHI) pfix = pfix + fs;", "LB = $clog2(PHI + 2), XB = $clog2(RHI + 8 + 2),",
                     "reg [LB-1:0] plost;", "reg [XB-1:0] pfix;"):
            self.assertIn(text, conn)
        # each lane's frames say how many of their blocks were repaired: up to four, three bits
        self.assertIn("module f_frx (bclk, rstb, fdata, fvalid, fixed, flock, pay, hdr, good, sync, done, nfix);",
                      out["f_frx.v"])
        self.assertIn("output [2:0] nfix;", out["f_frx.v"])
        for tb in ("f_net_tb.v", "f_conn_tb.vams"):
            self.assertIn(".RHI(`PGRIN_RHI), .RLO(`PGRIN_RLO))", out[tb])
            self.assertIn(" `define PGRIN_RHI 31\n", out[tb])
            self.assertIn(".nfix(rfix_b[8:6]));", out[tb])
        self.assertIn(".fixed(fixed[2]), .flock(flock[2]),", out["f_conn_tb.vams"])
        # the lanes' own testbench has no connection: its drivers stay at the swing as designed
        self.assertIn("wire [3:0] pwtop = 15;", out["f_tb.vams"])
        self.assertIn(".pw(pwtop),", out["f_tb.vams"])
        self.assertIn(".pw(sw_a),", out["f_conn_tb.vams"])
        # without it the driver is as it was, and the code stays nothing
        self.assertIn("module f_drv (d, pad);", self.out["f_drv.vams"])
        self.assertNotIn("PWIN", self.out["f_conn.v"])
        self.assertNotIn("RHI", self.out["f_net_tb.v"])
        self.assertIn("swing_r <= 0; ask_r = 0;", self.out["f_conn.v"])
        self.assertIn("is not looked at", self.out["f_conn.v"])

    def test_how_they_are_run(self):
        h = emit_harness(self.design, sorted(self.out), self.out)
        self.assertIn("run_frames.sh", h)
        self.assertIn("-s f_net_tb", h["run_frames.sh"][0])
        for f in ("f_ftx.v", "f_frx.v", "f_conn.v", "f_ser.v", "f_fix.v"):
            self.assertIn("../vams/" + f, h["run_frames.sh"][0])
        # the model's own run does not take the frames' testbench
        self.assertNotIn("f_net_tb.v", h["run.sh"][0])
        self.assertNotIn("f_conn", h["run.sh"][0])
        # through the model's lanes: its own top, and a run that keeps two waveforms and no more
        self.assertIn("f_conn_tb.vams", self.out)
        run = h["run_conn.sh"][0]
        self.assertIn("-top f_conn_tb", run)
        self.assertIn("-ad=vcsAD_conn.init", run)
        # ... and that keeps no analog waveform unless it is asked to (a gigabyte a microsecond)
        self.assertIn("WAVES=--vamos-no-analog-waves\n", run)
        self.assertIn('if [ -n "$PGRIN_WAVES" ]; then WAVES=; fi\n', run)
        self.assertIn('"$VAMOS" -vcs-ams $WAVES -ad=vcsAD_conn.init -sverilog "$@"', run)
        self.assertNotIn("WAVES", h["run.sh"][0])
        self.assertNotIn("f_tb.v", run)
        for f in ("f_conn.v", "f_ftx.v", "f_frx.v", "f_net_line.v", "f_conn_tb.v", "f_rx.v"):
            self.assertIn(f, run)
        self.assertIn("choose xa cells.sp -c kept_conn.cfg -o f;", h["vcsAD_conn.init"][0])
        self.assertEqual(h["kept_conn.cfg"][0], "probe_waveform_voltage *.vph\nprobe_waveform_voltage *.vgn\n")
        self.assertIn("choose xa cells.sp -o f;", h["vcsAD.init"][0])
        # lanes with trims of their own have no such testbench yet
        from peregrine.emit.frames import model_testbench
        self.assertTrue(model_testbench(self.design.spec))
        self.assertFalse(model_testbench(LinkSpec(**{**BASE, "trim_steps": 4}).resolved()))


def _icarus():
    exe = os.environ.get("IVERILOG") or os.environ.get("VAMOS_IVERILOG") or shutil.which("iverilog")
    if not exe or not os.path.exists(exe):
        return None, None
    vvp = os.environ.get("VVP") or os.path.join(os.path.dirname(exe), "vvp")
    if not os.path.exists(vvp):
        vvp = shutil.which("vvp")
    return exe, vvp


@unittest.skipUnless(all(_icarus()), "no Icarus Verilog")
class TestTwoEndsInLogic(unittest.TestCase):
    """The frames' testbench: each end's data must arrive at the other row for
    row, whatever the lines do."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-frames-")
        cls.dirs = {}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_it(self, defines, **changes):
        key = tuple(sorted(changes.items()))
        if key not in self.dirs:
            d = os.path.join(self.tmp, "ip%d" % len(self.dirs))
            write_all(engine.design_link(LinkSpec(**{**BASE, **changes})), d)
            self.dirs[key] = d
        exe, vvp = _icarus()
        env = dict(os.environ, IVERILOG=exe, VVP=vvp)
        r = subprocess.run([os.path.join(self.dirs[key], "vamos", "run_frames.sh")]
                           + ["-DPGRIN_%s=%s" % kv for kv in defines.items()],
                           capture_output=True, text=True, env=env, timeout=600)
        text = r.stdout + r.stderr
        ends = {}
        for m in re.finditer(r"PGRIN net from=(\w) rows=(\d+) wrong_bits=(\d+) sent=(\d+) taken=(\d+) again=(\d+) "
                             r"lost=(\d+) up=(\d+) map=(\d+) swing=(\d+)", text):
            ends[m.group(1)] = dict(zip(("rows", "wrong", "sent", "taken", "again", "lost", "up"),
                                        (int(x) for x in m.groups()[1:8])), map=m.group(9), swing=int(m.group(10)),
                                    codes=[int(c) for c in re.findall(r"PGRIN net swing end=%s code=(\d+)"
                                                                      % m.group(1), text)])
        lanes = {}
        for m in re.finditer(r"PGRIN net from=(\w) lane=(\d+) frames=(\d+) bad=(\d+) blocks=(\d+) repairs=(\d+)", text):
            lanes[(m.group(1), int(m.group(2)))] = dict(zip(("frames", "bad", "blocks", "repairs"),
                                                            (int(x) for x in m.groups()[2:])))
        return "PGRIN PASS" in text, ends, lanes, text

    def test_lines_that_are_right(self):
        ok, ends, lanes, text = self.run_it(dict(ROWS=120))
        self.assertTrue(ok, text)
        for e in "ab":
            self.assertGreaterEqual(ends[e]["rows"], 120)
            self.assertEqual((ends[e]["wrong"], ends[e]["again"], ends[e]["lost"], ends[e]["up"]), (0, 0, 0, 1))
            self.assertEqual(ends[e]["map"], "111")
            # every row sent was a new one
            self.assertEqual(ends[e]["taken"], ends[e]["sent"])

    def test_wrong_bits_on_the_lines(self):
        # one bit in a thousand wrong, each known for its block's least sure: the repair has most
        # of them, a block with two is a frame wrong and its row sent again
        ok, ends, lanes, text = self.run_it(dict(ROWS=1500, ERR=4294967))
        self.assertTrue(ok, text)
        for e in "ab":
            x = ends[e]
            self.assertEqual(x["wrong"], 0)
            self.assertGreater(x["again"], 8)
            # for each time it went back, three or four rows were sent twice
            self.assertGreater((x["sent"] - x["taken"]) / float(x["again"]), 2.9)
            self.assertLess((x["sent"] - x["taken"]) / float(x["again"]), 4.1)
            # which is what is reckoned with, from the rows that failed (a row that fails again when it is
            # sent again is one more time it goes back)
            self.assertGreaterEqual(x["again"], x["lost"])
            p_row = x["again"] / float(x["sent"])
            got = x["taken"] / float(x["sent"])
            self.assertLessEqual(got, (1 - p_row) / (1 + 2 * p_row) + 0.004)
            self.assertGreaterEqual(got, (1 - p_row) / (1 + 3 * p_row) - 0.004)
        for (e, k), x in lanes.items():
            # a block in fifteen or so is repaired (65 bits at one in a thousand)
            self.assertAlmostEqual(x["repairs"] / float(x["blocks"]), 0.063, delta=0.012)
            # a block has two wrong bits twice in a thousand, a frame of four eight times; and the frame
            # after a wrong one is not taken
            self.assertGreater(x["bad"] / float(x["frames"]), 0.006)
            self.assertLess(x["bad"] / float(x["frames"]), 0.03)

    def test_wrong_bits_the_matchers_do_not_know_for_unsure(self):
        # the repair then turns another bit over: two wrong bits, which the check must see
        ok, ends, lanes, text = self.run_it(dict(ROWS=600, ERR=429496, MARK=128))
        self.assertTrue(ok, text)
        for e in "ab":
            self.assertEqual(ends[e]["wrong"], 0)
            self.assertGreater(ends[e]["again"], 3)

    def test_a_lane_that_does_not_work_has_its_place_taken(self):
        ok, ends, lanes, text = self.run_it(dict(ROWS=100, DEAD_A=1))
        self.assertTrue(ok, text)
        self.assertEqual((ends["a"]["map"], ends["b"]["map"]), ("110", "110"))
        ok, ends, lanes, text = self.run_it(dict(ROWS=100, DEAD_B=2))
        self.assertTrue(ok, text)
        self.assertEqual((ends["a"]["map"], ends["b"]["map"]), ("101", "101"))
        self.assertEqual(ends["a"]["wrong"] + ends["b"]["wrong"], 0)

    def test_more_lanes_out_than_there_are_to_spare(self):
        ok, ends, lanes, text = self.run_it(dict(ROWS=20, DEAD_A=1, DEAD_B=4))
        self.assertFalse(ok)
        self.assertIn("PGRIN TIMEOUT", text)
        self.assertEqual((ends["a"]["rows"], ends["b"]["rows"], ends["a"]["up"]), (0, 0, 0))

    def test_a_lane_that_stops_working_loses_nothing(self):
        # with wrong bits on the lines as well: the lanes are chosen again and the rows go on
        ok, ends, lanes, text = self.run_it(dict(ROWS=200, KILL=1, KILL_AT=60, ERR=4294967))
        self.assertTrue(ok, text)
        for e in "ab":
            self.assertEqual(ends[e]["wrong"], 0)
            self.assertEqual(ends[e]["up"], 2)
            self.assertEqual(ends[e]["map"], "101")

    def test_ends_whose_clocks_differ(self):
        ok, ends, lanes, text = self.run_it(dict(ROWS=400, ERR=4294967, SLOW_B=40, LATE_B=130))
        self.assertTrue(ok, text)
        self.assertEqual(ends["a"]["wrong"] + ends["b"]["wrong"], 0)

    def said(self, text, end):
        """The counts with each change of an end's swing: [rows, sent, again, lost, frames, bad,
        blocks, repairs] for each."""
        return [[int(n) for n in m.groups()] for m in re.finditer(
            r"PGRIN net swing end=%s code=\d+ rows=(\d+) sent=(\d+) again=(\d+) lost=(\d+) frames=(\d+) "
            r"bad=(\d+) blocks=(\d+) repairs=(\d+)\n" % end, text)]

    def test_the_swing_comes_down_until_the_repairs_climb(self):
        # the stand-in line has twice the wrong bits for each code the swing is down; an end counts
        # over 64 rows (512 blocks of its two lanes): more than ten blocks repaired and it asks a code
        # more, fewer than two and no row lost and it asks one less
        how = dict(ROWS=1500, ERR=42950, PWIN=64, PHI=1, PLO=1)
        ok, ends, lanes, text = self.run_it(dict(how, RHI=10, RLO=2), power=15)
        self.assertTrue(ok, text)
        # with the rows alone to go by it comes further down, to where they are lost
        ok, rows, _, alone = self.run_it(dict(how, RHI=1000000, RLO=1000000), power=15)
        self.assertTrue(ok, alone)
        for e in "ab":
            x = ends[e]
            self.assertEqual(x["wrong"], 0)
            self.assertEqual(x["codes"][:3], [14, 13, 12])
            # it stops where one block in a hundred or so is repaired, and stays within a code of there
            self.assertGreaterEqual(min(x["codes"]), 10)
            self.assertLessEqual(max(x["codes"][4:] + [x["swing"]]), 12)
            said = self.said(text, e)
            total = [x["rows"], x["sent"], x["again"], x["lost"]] + [
                sum(v[k] for (end, _), v in lanes.items() if end == e) for k in ("frames", "bad", "blocks", "repairs")]
            per = {}
            for code, p, q in zip(x["codes"], said, said[1:] + [total]):
                per[code] = [n + j - i for n, i, j in zip(per.get(code, [0] * 8), p, q)]
            most = max(per, key=lambda c: per[c][6])
            self.assertGreater(per[most][6], total[6] // 2)     # most of the run is spent at one code,
            self.assertGreater(per[most][7] / float(per[most][6]), 1.5 / 512.0)     # with the repairs between
            self.assertLess(per[most][7] / float(per[most][6]), 11 / 512.0)         # the two counts
            # a code more follows more than ten repairs since the change before
            steps = [b - a for a, b in zip(x["codes"], x["codes"][1:])]
            self.assertTrue(set(steps) <= {-1, 1, 2}, steps)
            for a, b, step in zip(said, said[1:], steps):
                if step == 1:
                    self.assertGreater(b[7] - a[7], 10)
            # few rows are lost there: a fifth, at the most, of those lost with the rows alone to go by
            self.assertLessEqual(x["lost"], 4)
            self.assertGreater(rows[e]["lost"], 5 * max(1, x["lost"]))
            self.assertLess(min(rows[e]["codes"]), min(x["codes"]))
            # and more of the rows sent are new ones
            self.assertGreater(x["taken"] / float(x["sent"]), rows[e]["taken"] / float(rows[e]["sent"]) + 0.02)

    def test_the_swing_comes_down_until_rows_are_sent_again(self):
        # the repairs left out of it (counts no window reaches): an end counts the rows it could not
        # take over 64 and asks one code less while there are none
        ok, ends, lanes, text = self.run_it(dict(ROWS=1500, ERR=42950, PWIN=64, PHI=1, PLO=1, RHI=1000000,
                                                 RLO=1000000), power=15)
        self.assertTrue(ok, text)
        for e in "ab":
            x = ends[e]
            self.assertEqual(x["wrong"], 0)
            # down a code at a time from the swing as designed
            self.assertEqual(x["codes"][:6], [14, 13, 12, 11, 10, 9])
            # and held where rows begin to be lost: one bit in a few hundred to a few thousand wrong
            self.assertGreaterEqual(min(x["codes"]), 3)
            self.assertLessEqual(x["swing"], 10)
            self.assertGreater(x["lost"], 0)
            # it goes up again by two when it has gone too far
            steps = [b - a for a, b in zip(x["codes"], x["codes"][1:])]
            self.assertIn(2, steps)
            self.assertTrue(set(steps) <= {-1, 2}, steps)
            # each change is said with the counts so far, so that what came of a code can be read
            # from a run: they only grow, and end no higher than the run's own
            said = self.said(text, e)
            self.assertEqual(len(said), len(x["codes"]))
            for a, b in zip(said, said[1:]):
                self.assertTrue(all(p <= q for p, q in zip(a, b)), (a, b))
            total = [x["rows"], x["sent"], x["again"], x["lost"]] + [
                sum(v[k] for (end, _), v in lanes.items() if end == e) for k in ("frames", "bad", "blocks", "repairs")]
            self.assertTrue(all(p <= q for p, q in zip(said[-1], total)), (said[-1], total))
            self.assertGreater(said[-1][7], 0)
            # two codes up follows rows that could not be taken
            for a, b, step in zip(said, said[1:], steps):
                if step == 2:
                    self.assertGreater(b[3], a[3])

    def test_lines_that_are_right_take_the_swing_all_the_way_down(self):
        ok, ends, lanes, text = self.run_it(dict(ROWS=700, PWIN=32, PHI=1, PLO=1), power=15)
        self.assertTrue(ok, text)
        for e in "ab":
            self.assertEqual(ends[e]["codes"], list(range(14, -1, -1)))
            self.assertEqual((ends[e]["swing"], ends[e]["wrong"], ends[e]["lost"]), (0, 0, 0))

    def test_other_frames_and_serializers(self):
        for changes in (dict(ser="tree", des="tree", lanes=2, spares=0),
                        dict(word=16, history=0, lanes=2, spares=0, frame=8, crc=16),
                        dict(lanes=1, spares=0, frame=16, crc=64, window=6),
                        dict(lanes=2, spares=0, repair=8, frame=16, crc=16),
                        # a check that begins inside a word: after others, and in a frame's last
                        dict(word=16, lanes=2, spares=0, crc=24),
                        dict(word=32, lanes=2, spares=0, crc=16, window=5)):
            ok, ends, lanes, text = self.run_it(dict(ROWS=150, ERR=2147483), **changes)
            self.assertTrue(ok, "%r\n%s" % (changes, text))
            self.assertEqual(ends["a"]["wrong"] + ends["b"]["wrong"], 0, changes)


# A frame's maker alone: it is given rows as the connection gives them (a new one when soon rises) and
# every word it hands its serializer is said.
MAKER = r"""`timescale 1ns/1ps
module f_maker;
  reg ck = 1'b0, rstb = 1'b1, tnext = 1'b0;
  reg [%(phm1)d:0] rows [0:%(n)d];
  reg [%(phm1)d:0] row;
  wire [%(wm1)d:0] td;
  wire soon;
  integer at = 0, words = 0, gap = 0;
  f_ftx dut (.%(ck)s(ck), .rstb(rstb), .tnext(tnext), .tdata(td), .pay(row[%(pm1)d:0]), .hdr(row[%(phm1)d:%(p)d]),
             .start(58'h%(start)x), .soon(soon));
  always #5 ck = ~ck;
  initial begin
    $readmemh("%(file)s", rows);
    row = rows[0];
    #1 rstb = 1'b0;                           // an edge, for the registers' resets
    #11 rstb = 1'b1;
  end
  always @(posedge soon) begin
    at = at + 1;
    row <= #3 rows[at];
  end
  // a word is taken now and then, as a serializer that shifts takes them
  always @(%(other)s ck) if (rstb && $time > 15) begin
    gap = (gap == 2) ? 0 : gap + 1;
    tnext = (gap != 1);
  end
  always @(%(edge)s ck) if (rstb && tnext) begin
    #1 $display("WORD %%h", td);
    words = words + 1;
    if (words == %(words)d) $finish;
  end
endmodule
"""


@unittest.skipUnless(all(_icarus()), "no Icarus Verilog")
class TestAFramesMakerAlone(unittest.TestCase):
    """What a frame's maker sends is the frame of frames.py, bit for bit."""

    def sent(self, spec, rows, words):
        """The words the maker of `spec` sends when it is given `rows` (each the payload and
        header as one number, the payload's first bit the lowest)."""
        tmp = tempfile.mkdtemp(prefix="pgrin-maker-")
        try:
            design = engine.design_link(spec)
            ftx = emit_blocks(design)["f_ftx.v"]
            lay = design.blocks["frame"]
            P, H, w = lay["payload"], lay["header"], spec.word
            tree = "tclk" in ftx.split("module f_ftx")[1].split(")")[0]
            with open(os.path.join(tmp, "f_ftx.v"), "w") as h:
                h.write(ftx)
            with open(os.path.join(tmp, "rows.hex"), "w") as h:
                h.write("".join("%x\n" % r for r in rows))
            with open(os.path.join(tmp, "tb.v"), "w") as h:
                h.write(MAKER % dict(phm1=P + H - 1, pm1=P - 1, p=P, wm1=w - 1, n=len(rows) - 1,
                                     ck="tclk" if tree else "clk", edge="negedge" if tree else "posedge",
                                     other="posedge" if tree else "negedge", start=frames.start(1),
                                     file=os.path.join(tmp, "rows.hex"), words=words))
            exe, vvp = _icarus()
            out = os.path.join(tmp, "tb.vvp")
            r = subprocess.run([exe, "-g2012", "-o", out, os.path.join(tmp, "tb.v"), os.path.join(tmp, "f_ftx.v")],
                               capture_output=True, text=True, timeout=300)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            text = subprocess.run([vvp, out], capture_output=True, text=True, timeout=300).stdout
            return [int(x, 16) for x in re.findall(r"^WORD ([0-9a-f]+)$", text, re.M)], lay
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_its_words_are_the_frame(self):
        import random
        for changes in (dict(), dict(word=16, crc=24), dict(word=32, crc=16, window=5), dict(ser="tree", des="tree"),
                        dict(word=32, repair=32, frame=2, crc=16, window=9)):
            spec = LinkSpec(**{**BASE, "lanes": 2, "spares": 0, **changes}).resolved()
            rnd = random.Random(5)
            n, w = 12, spec.word
            nw = spec.frame * spec.repair // w
            lay = frames.layout(spec.repair, spec.frame, spec.crc, spec.window, spec.power)
            P, H, C = lay["payload"], lay["header"], lay["crc"]
            rows = [rnd.getrandbits(P + H) for _ in range(n + 2)]
            got, _ = self.sent(spec, rows, nw * (n + 1) - 1)
            # the line as frames.py has it: a frame's time of the scrambling alone (less the word the
            # reset stands for), then the frames; each bit of payload and header XORed with those sent
            # 39 and 58 before it, the first 58 the lane's own, and the check of the bits as sent
            line = [(frames.start(1) >> i) & 1 for i in range(58)]
            for _ in range((nw - 1) * w):
                line.append(line[-39] ^ line[-58])
            for row in rows[1:n + 1]:                           # the row given at the first soon is the first sent
                first = len(line)
                for i in range(P + H):
                    line.append(((row >> i) & 1) ^ line[-39] ^ line[-58])
                line += frames.crc_bits(line[first:], C)
            want = [sum(b << i for i, b in enumerate(line[58 + j * w:58 + (j + 1) * w])) for j in range(len(got))]
            self.assertEqual(len(got), nw * (n + 1) - 1, changes)
            self.assertEqual(got, want, changes)


# One end's connection block alone.  Rows come as close as a clock apart (the two ends' own
# testbench never has them so), a lane is lost while the rows are counted, rows come out of
# turn, and rows time out.  Beside the block the rule for the swing is applied all at once to
# what the block passes from a row's clock to the next (cq: a row to count, lq: it was not
# taken, fq: its lanes' blocks repaired) and to the lanes lost (kick), and at quiet moments
# the two must hold the same; the rows taken must be the ones sent in turn, with their data.
ALONE = r"""`timescale 1ns/1ps
module f_alone;
  parameter integer P = 5, D = 2, RH = 9, RL = 7, SEED = 1, NROWS = 20000, NF = 7;
  localparam integer PHI = 2, PLO = 1, TOP = %(top)d;
  reg clk = 1'b0, soon = 1'b0, rstb = 1'b1;
  reg [%(npm1)d:0] sdata = 0, rpay = 0;
  reg [%(nhm1)d:0] rhdr = 0;
  reg [1:0] rgood = 0, rsync = 0, rdone = 0;
  reg [%(nfbm1)d:0] rfix = 0;
  wire [%(npm1)d:0] ddata, tpay;
  wire [%(nhm1)d:0] thdr;
  wire stake, dvalid, up, again, lost;
  wire [1:0] map;
  wire [%(pwm1)d:0] swing, ask;
  f_conn #(.PWIN(P), .PHI(PHI), .PLO(PLO), .RHI(RH), .RLO(RL), .PDEAD(D)) dut (
    .soon(soon), .clk(clk), .rstb(rstb), .sdata(sdata), .stake(stake), .ddata(ddata), .dvalid(dvalid),
    .tpay(tpay), .thdr(thdr), .rpay(rpay), .rhdr(rhdr), .rgood(rgood), .rsync(rsync), .rdone(rdone),
    .rfix(rfix), .up(up), .map(map), .again(again), .lost(lost), .swing(swing), .ask(ask));

  function [%(hm1)d:0] hdr;                 // the other end's header: it is in data, on this lane
    input [%(sm1)d:0] seq;
    begin
      hdr = 0;
      hdr[%(sm1)d:0] = seq;
      hdr[%(lok)d] = 1'b1;
      hdr[%(act)d] = 1'b1;
      hdr[%(st_hi)d:%(st_lo)d] = 2'd2;
      hdr[%(pw_hi)d:%(pw_lo)d] = 9;
    end
  endfunction

  integer seed, n, r, r2, phase, gap, quiet, ep, tochk, late1, idle, calm, fin;
  integer ndv = 0, ntake = 0, nlost = 0, nwrong = 0, nchk = 0, nwin = 0, nkick = 0, nboth = 0, nkw = 0, ntmo = 0;
  integer rask, rprow, rdead, rlost, rfx, rnot;
  reg [%(sm1)d:0] exp, sq;
  reg [15:0] codes;
  reg good, take, take1, pend, llost, pendchk, rkick;
  always #5 clk = ~clk;

  // the rule, all at once: a lane lost, then the row, and the window's end with its last row
  always @(negedge clk) if (rstb && $time > 15) begin
    if (dut.cq && dut.wq) nboth = nboth + 1;
    if (dut.kick !== rkick && dut.wq) nkw = nkw + 1;
    calm = (dut.cq || dut.kick !== rkick || dut.wq) ? 0 : calm + 1;
    if (dut.kick !== rkick) begin
      rkick = dut.kick;
      nkick = nkick + 1;
      rask = (rask + 2 > TOP) ? TOP : rask + 2;
      rprow = 0; rdead = D; rlost = 0; rfx = 0;
    end
    if (dut.cq) begin
      if (dut.lq) rnot = rnot + 1;
      if (rdead != 0) rdead = rdead - 1;
      else begin
        if (dut.lq) rlost = rlost + 1;
        rfx = rfx + dut.fq[%(fbm1)d:0] + dut.fq[%(nfbm1)d:%(fb)d];
        rprow = rprow + 1;
      end
      if (rprow >= P) begin
        nwin = nwin + 1;
        if (rlost > PHI) rask = (rask + 2 > TOP) ? TOP : rask + 2;
        else if (rfx > RH) rask = (rask < TOP) ? rask + 1 : TOP;
        else if (rlost < PLO && rfx < RL && rask > 0) rask = rask - 1;
        rprow = 0; rdead = D; rlost = 0; rfx = 0;
      end
    end
  end

  // a row is taken in the clock it is whole in, if it is the one in turn, and no other
  always @(posedge clk) begin
    #1;
    if (dvalid !== pend) begin
      nwrong = nwrong + 1;
      $display("WRONG at %%0t: taken %%b, in turn %%b", $time, dvalid, pend);
    end
    if (dvalid) begin
      ndv = ndv + 1;
      if (ddata !== rpay) begin
        nwrong = nwrong + 1;
        $display("WRONG at %%0t: not the row's data", $time);
      end
    end
    pend = 1'b0;
    if (lost !== llost) begin
      nlost = nlost + 1;
      llost = lost;
    end
  end

  initial begin
    seed = SEED;
    n = 0; phase = 0; gap = 3; quiet = 0; ep = 0; tochk = 12; exp = 0; late1 = 0; idle = 0; calm = 0;
    rask = TOP; rprow = 0; rdead = 0; rlost = 0; rfx = 0; rnot = 0; codes = 0; fin = 0;
    llost = 1'b0; pendchk = 1'b0; pend = 1'b0; take1 = 1'b0; rkick = 1'b0;
    #1 rstb = 1'b0;                           // an edge, for the registers' resets
    #11 rstb = 1'b1;
    rsync = 2'b11;
  end

  always @(negedge clk) if (rstb && $time > 15) begin
    phase = (phase + 1) %% NF;
    if (phase == NF - 1) begin               // this end's own frames: a row made a quarter of a clock on
      soon <= #2.5 1'b1;
      soon <= #6 1'b0;
      sdata = {%(rep)d{$random(seed)}};
    end
    if (ep > 0) begin                        // the lane that was lost is back
      ep = ep - 1;
      if (ep == 0) rsync[1] = 1'b1;
    end
    if (late1) begin
      // the second lane's frame, a clock after the first's
      rdone[1] = ~rdone[1];
      late1 = 0;
      pend = take1;
    end else if (fin > 0) begin
      // the rows are all sent: what came of it, once the last is through
      fin = fin - 1;
      if (fin == 0) begin
        if (rnot != nlost) begin
          nwrong = nwrong + 1;
          $display("WRONG: %%0d rows passed on as not taken, %%0d said so", rnot, nlost);
        end
        $write("ALONE rows=%%0d taken=%%0d sent_in_turn=%%0d lost=%%0d wrong=%%0d looks=%%0d ", n, ndv, ntake, nlost,
               nwrong, nchk);
        $display("windows=%%0d kicks=%%0d row_at_end=%%0d kick_at_end=%%0d timeouts=%%0d codes=%%b", nwin, nkick,
                 nboth, nkw, ntmo, codes);
        $finish;
      end
    end else if (idle > 0) idle = idle - 1;
    else if (pendchk) begin
      quiet = quiet + 1;
      if (quiet >= 3 && calm >= 3) begin
        // a quiet moment: the block and the rule hold the same
        if (ask !== rask || dut.prow !== rprow || dut.pdead !== rdead
            || dut.plost !== ((rlost > PHI) ? PHI + 1 : rlost)
            || ((rfx > RH) ? (dut.pfix <= RH) : (dut.pfix !== rfx)) || dut.e !== exp) begin
          nwrong = nwrong + 1;
          $display("WRONG at row %%0d: code %%0d (%%0d), rows %%0d (%%0d), dead %%0d (%%0d), lost %%0d (%%0d), "
                   , n, ask, rask, dut.prow, rprow, dut.pdead, rdead, dut.plost, rlost);
          $display("  repaired %%0d (%%0d), waits for %%0d (%%0d)", dut.pfix, rfx, dut.e, exp);
        end
        codes[ask] = 1'b1;
        nchk = nchk + 1;
        pendchk = 1'b0;
        tochk = 6 + ($random(seed) & 15);
        gap = 0;
      end
    end else if (gap > 0) gap = gap - 1;
    else if (phase != NF - 1) begin
      // a row: most are the one in turn and good on both lanes
      n = n + 1;
      r = $random(seed) & 255;
      good = 1'b0;
      sq = exp;
      rgood = 2'b11;
      if (r < 226) good = 1'b1;
      else if (r < 236) rgood[0] = 1'b0;                      // a frame that did not check
      else if (r < 244) sq = exp + 1 + (r & 3);               // a row ahead
      else if (r < 250) sq = exp - 1 - (r & 1);               // one taken already
      rhdr = {hdr(sq), hdr(sq)};
      r2 = $random(seed) & 255;
      rfix = 0;
      rfix[%(fbm1)d:0] = ((r2 & 3) == 0) ? 1 + ((r2 >> 2) & 3) : 0;
      rfix[%(nfbm1)d:%(fb)d] = ((r2 & 48) == 0) ? 1 + ((r2 >> 6) & 3) : 0;
      rpay = {%(rep)d{$random(seed)}};
      take = good && rsync[1] && dut.st == 2'd2;
      rdone[0] = ~rdone[0];
      if (!rsync[1]) rgood[1] = 1'b0;                         // the lane is lost: it gives nothing
      else if (r >= 250) begin                                // it gives nothing this once
        take = 1'b0;
        if (r >= 253) begin                                   // and the row is left to time out
          idle = 60;
          ntmo = ntmo + 1;
        end
      end else if (phase != NF - 2 && ($random(seed) & 15) == 0) late1 = 1;
      else rdone[1] = ~rdone[1];
      if (take) begin
        exp = exp + 1'b1;
        ntake = ntake + 1;
      end
      take1 = take;
      pend = take && !late1;
      // the clocks to the next row: most often it is the very next
      r = $random(seed) & 15;
      gap = (r < 7) ? 0 : (r < 10) ? 1 : (r < 12) ? 2 : (r < 14) ? 4 : 8;
      if (late1 && gap == 0) gap = 1;
      if (rsync[1] && ep == 0 && !late1 && dut.st == 2'd2 && ($random(seed) & 255) < 3) begin
        rsync[1] = 1'b0;                                      // a lane lost for a few frames' time
        ep = (2 + ($random(seed) & 3)) * NF + ($random(seed) & 7);
      end
      tochk = tochk - 1;
      if (tochk <= 0 && idle == 0) begin
        pendchk = 1'b1;
        quiet = 0;
      end
      if (n >= NROWS) fin = 6;
    end
  end
endmodule
"""


@unittest.skipUnless(all(_icarus()), "no Icarus Verilog")
class TestOneEndAlone(unittest.TestCase):
    """The connection's block alone: what it counts for the swing over three clocks is what the
    rule counts all at once, whatever comes in one clock."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-alone-")
        design = engine.design_link(LinkSpec(**{**BASE, "lanes": 2, "spares": 0, "power": 15}))
        write_all(design, os.path.join(cls.tmp, "ip"))
        lay = design.blocks["frame"]
        f = frames.fields(lay)
        fb = int(design.spec.frame).bit_length()
        with open(os.path.join(cls.tmp, "alone.v"), "w") as h:
            h.write(ALONE % dict(
                top=lay["power"], npm1=2 * lay["payload"] - 1, nhm1=2 * lay["header"] - 1, hm1=lay["header"] - 1,
                nfbm1=2 * fb - 1, fbm1=fb - 1, fb=fb, pwm1=lay["pw"] - 1, sm1=lay["seq"] - 1, lok=f["lok"][0],
                act=f["act"][0], st_lo=f["st"][0], st_hi=f["st"][0] + 1, pw_lo=f["pw"][0],
                pw_hi=f["pw"][0] + lay["pw"] - 1, rep=-(-2 * lay["payload"] // 32)))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_it(self, conn=None, **params):
        exe, vvp = _icarus()
        out = os.path.join(self.tmp, "alone.vvp")
        r = subprocess.run([exe, "-g2012", "-o", out] + ["-Pf_alone.%s=%d" % kv for kv in sorted(params.items())]
                           + [os.path.join(self.tmp, "alone.v"),
                              conn or os.path.join(self.tmp, "ip", "vams", "f_conn.v")],
                           capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = subprocess.run([vvp, out], capture_output=True, text=True, timeout=600).stdout
        m = re.search(r"ALONE rows=(\d+) taken=(\d+) sent_in_turn=(\d+) lost=(\d+) wrong=(\d+) looks=(\d+) "
                      r"windows=(\d+) kicks=(\d+) row_at_end=(\d+) kick_at_end=(\d+) timeouts=(\d+) "
                      r"codes=([01]+)", text)
        self.assertTrue(m, text[-2000:])
        got = dict(zip(("rows", "taken", "turn", "lost", "wrong", "looks", "windows", "kicks", "row_at_end",
                        "kick_at_end", "timeouts"), (int(x) for x in m.groups()[:11])), codes=m.group(12).count("1"))
        return got, text

    def test_rows_a_clock_apart_and_lanes_lost_while_it_counts(self):
        # windows of 5 rows, 1 and 16; with rows not counted after a change and without
        for how, windows in ((dict(P=5, D=2, RH=9, RL=7), 1500), (dict(P=1, D=0, RH=1, RL=1, NF=13), 10000),
                             (dict(P=16, D=4, RH=26, RL=18, SEED=2), 400), (dict(P=3, D=0, RH=5, RL=3, SEED=3), 2500)):
            got, text = self.run_it(**how)
            self.assertEqual(got["wrong"], 0, "%r\n%s" % (how, "\n".join(text.splitlines()[:12])))
            # every row sent in turn was taken, and no other
            self.assertEqual(got["taken"], got["turn"], how)
            self.assertGreater(got["taken"], 9000, how)
            self.assertGreater(got["lost"], 500, how)
            # it was looked at often, with the windows' ends, the lanes lost and the rows timed out among it
            self.assertGreater(got["looks"], 1000, how)
            self.assertGreater(got["windows"], windows, how)
            self.assertGreater(got["kicks"], 100, how)
            self.assertGreater(got["timeouts"], 100, how)
            # a row to count in the clock of a window's end, which the two ends' testbench never has
            self.assertGreater(got["row_at_end"], windows // 5, how)
        # and the swing went all the way down and up
        got, _ = self.run_it(P=5, D=2, RH=9, RL=7)
        self.assertEqual(got["codes"], 16)
        self.assertGreater(got["kick_at_end"], 0)

    def test_it_sees_a_count_that_is_wrong(self):
        # the same block with one thing changed, three times: each is seen
        with open(os.path.join(self.tmp, "ip", "vams", "f_conn.v")) as h:
            conn = h.read()
        for old, new in (("if (PDEAD != 0) pdead = PDEAD - 1;", "if (PDEAD != 0) pdead = PDEAD;"),
                         ("if (lq && plost <= PHI) plost = plost + 1'b1;",
                          "if (lq && plost < PHI) plost = plost + 1'b1;"),
                         ("      kq <= (kick != kicked);", "      kq <= 1'b0;")):
            self.assertEqual(conn.count(old), 1, old)
            path = os.path.join(self.tmp, "changed.v")
            with open(path, "w") as h:
                h.write(conn.replace(old, new))
            got, _ = self.run_it(conn=path, P=5, D=2, RH=9, RL=7)
            self.assertGreater(got["wrong"], 0, old)


if __name__ == "__main__":
    unittest.main()
