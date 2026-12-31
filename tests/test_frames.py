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

from peregrine import engine, frames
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
        self.assertIn("32'h1edc6f41", self.out["f_frx.v"])
        # none of it without frames
        plain = emit_blocks(engine.design_link(LinkSpec(**{**BASE, "frame": 0, "spares": 0})))
        self.assertFalse([f for f in plain if re.search(r"_(ftx|frx|conn|net_tb)\.v$", f)])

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
        # the connection counts the rows it could not take: one in a hundred may be
        conn = out["f_conn.v"]
        for text in ("parameter integer PWIN = 1024;", "parameter integer PHI = 10;", "parameter integer PLO = 2;",
                     "output [3:0] swing, ask;", "reg [3:0] swing_r = 15, ask_r = 15;"):
            self.assertIn(text, conn)
        # the lanes' own testbench has no connection: its drivers stay at the swing as designed
        self.assertIn("wire [3:0] pwtop = 15;", out["f_tb.vams"])
        self.assertIn(".pw(pwtop),", out["f_tb.vams"])
        self.assertIn(".pw(sw_a),", out["f_conn_tb.vams"])
        # without it the driver is as it was, and the code stays nothing
        self.assertIn("module f_drv (d, pad);", self.out["f_drv.vams"])
        self.assertNotIn("PWIN", self.out["f_conn.v"])
        self.assertIn("reg [2:0] swing_r = 0, ask_r = 0;", self.out["f_conn.v"])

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

    def test_the_swing_comes_down_until_rows_are_sent_again(self):
        # the stand-in line has twice the wrong bits for each code the swing is down; an end counts
        # the rows it could not take over 64 and asks one code less while there are none
        ok, ends, lanes, text = self.run_it(dict(ROWS=1500, ERR=42950, PWIN=64, PHI=1, PLO=1), power=15)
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
            said = [[int(n) for n in m.groups()] for m in re.finditer(
                r"PGRIN net swing end=%s code=\d+ rows=(\d+) sent=(\d+) again=(\d+) lost=(\d+) frames=(\d+) "
                r"bad=(\d+) blocks=(\d+) repairs=(\d+)\n" % e, text)]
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
                        dict(lanes=2, spares=0, repair=8, frame=16, crc=16)):
            ok, ends, lanes, text = self.run_it(dict(ROWS=150, ERR=2147483), **changes)
            self.assertTrue(ok, "%r\n%s" % (changes, text))
            self.assertEqual(ends["a"]["wrong"] + ends["b"]["wrong"], 0, changes)


if __name__ == "__main__":
    unittest.main()
