# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""A requirement worked out into a connection: the lanes, their rate and
swing, what is repaired and what is sent again, and the lanes to spare."""

import contextlib
import io
import math
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from peregrine import engine, net
from peregrine.cli import main
from peregrine.spec import LinkSpec, PROCESS_LIMITS

SG = dict(name="n", process="sg13g2", length=2e-3, word=8)


class TestLanesToSpare(unittest.TestCase):
    def test_the_share_of_parts_with_enough_lanes(self):
        # none to spare: every lane has to work
        self.assertAlmostEqual(net.working(7, 0, 1e-3), (1 - 1e-3) ** 7)
        # one to spare: all eight, or any one of the eight out
        p = 1e-3
        self.assertAlmostEqual(net.working(7, 1, p), (1 - p) ** 8 + 8 * p * (1 - p) ** 7)
        self.assertEqual(net.working(7, 0, 0.0), 1.0)
        got = [net.working(16, k, 0.01) for k in range(5)]
        self.assertEqual(got, sorted(got))
        self.assertLessEqual(got[-1], 1.0)

    def test_the_least_number_that_gives_the_share_asked_for(self):
        self.assertEqual(net.spares(7, 0.0, 0.9999), (0, 1.0))
        extra, got = net.spares(7, 1e-3, 0.9999)
        self.assertEqual(extra, 1)
        self.assertAlmostEqual(got, 0.999972, places=6)
        self.assertLess(net.working(7, 0, 1e-3), 0.9999)
        # more lanes, or lanes that fail more often, want more
        self.assertGreater(net.spares(64, 1e-2, 0.9999)[0], net.spares(8, 1e-2, 0.9999)[0])
        self.assertGreater(net.spares(8, 5e-2, 0.9999)[0], net.spares(8, 1e-3, 0.9999)[0])
        for k in (8, 64):
            extra, got = net.spares(k, 1e-2, 0.9999)
            self.assertGreaterEqual(got, 0.9999)
            self.assertLess(net.working(k, extra - 1, 1e-2), 0.9999)

    def test_what_it_does_not_take(self):
        for defect, share in ((1.0, 0.9), (-0.1, 0.9), (0.1, 1.0), (0.1, 0.0)):
            with self.assertRaisesRegex(ValueError, "chance of not working"):
                net.spares(8, defect, share)
        # lanes that nearly all fail: no reasonable number of spares
        self.assertIsNone(net.spares(4, 0.9, 0.999999)[0])


class TestFrames(unittest.TestCase):
    def test_a_frame_s_bits(self):
        # sixteen blocks of 64 and their parity; the header (with the swing's code as a connection that
        # is written out has it) and the check in the place of data
        self.assertEqual(net.frame(64, 16, 32), (16 * 65, 16 * 64 - 17 - 32))
        # frames are made of repair blocks
        with self.assertRaisesRegex(ValueError, "no frame without a repair"):
            net.frame(0, 16, 16)
        with self.assertRaisesRegex(ValueError, "no room for data"):
            net.frame(8, 2, 16)

    def test_the_chance_a_frame_is_wrong(self):
        # a block wrong has two wrong bits: the error rate after repair times half its bits
        rep = dict(ber=2e-9, ber_raw=1e-5)
        p_block = 2e-9 * 65 / 2.0
        self.assertAlmostEqual(net.sent_again(rep, 64, 16), 1 - (1 - p_block) ** 16, delta=1e-12)
        # small rates do not vanish, and a hopeless line is one
        self.assertAlmostEqual(net.sent_again(dict(ber=1e-200, ber_raw=1e-100), 64, 16) / (16 * 65 / 2.0 * 1e-200), 1.0)
        self.assertEqual(net.sent_again(dict(ber=0.5, ber_raw=0.5), 64, 16), 1.0)


class TestALane(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = LinkSpec(**SG)
        cls.full = net.lane(cls.spec, 4e9)
        cls.low = net.lane(cls.spec, 4e9, 0.025)

    def test_a_line_with_margin_to_spare_sends_nothing_again(self):
        x = self.full
        self.assertTrue(x["ok"])
        self.assertLess(x["p_frame"], 1e-30)
        # the fewest check bits: nothing to catch
        self.assertEqual(x["crc"], net.CRCS[0])
        line, data = net.frame(net.REPAIR, net.FRAME, x["crc"])
        self.assertAlmostEqual(x["share"], data / line)
        self.assertAlmostEqual(x["data_rate"], 4e9 * data / line, delta=1.0)

    def test_at_less_swing_frames_fail_and_are_sent_again(self):
        x = self.low
        self.assertAlmostEqual(x["swing"], 0.025)
        self.assertGreater(x["ber_raw"], 1e-9)
        self.assertGreater(x["p_frame"], 1e-9)
        # what is delivered wrong is what the check does not see: more check bits for it
        self.assertGreater(x["crc"], self.full["crc"])
        line, data = net.frame(net.REPAIR, net.FRAME, x["crc"])
        # (a check shorter than a block is sure of no frame with a block wrong; half the block is counted wrong)
        if x["crc"] < 64:
            self.assertAlmostEqual(x["delivered"] / (x["p_frame"] * 2.0 ** -(x["crc"] - 1) * 32.0 / data), 1.0, delta=0.01)
        self.assertEqual(x["ok"], x["delivered"] <= self.spec.ber)
        # the failed row and the window's others go twice; a lane alone is its own row
        self.assertAlmostEqual(x["p_row"], x["p_frame"])
        again = (1 - x["p_frame"]) / (1 + (net.WINDOW - 1) * x["p_frame"])
        self.assertAlmostEqual(x["share"], again * data / line)
        # with more lanes in the row it fails the more often
        six = net.lane(self.spec, 4e9, 0.025, lanes=6)
        self.assertAlmostEqual(six["p_row"], 1 - (1 - x["p_frame"]) ** 6)
        self.assertLess(six["share"], x["share"])
        self.assertLess(x["data_rate"], self.full["data_rate"] * 1.0001)

    def test_the_other_ways(self):
        strict = net.lane(self.spec, 4e9, repair=0, resend=False)
        self.assertEqual((strict["share"], strict["crc"], strict["p_frame"]), (1.0, 0, 0.0))
        self.assertEqual(strict["delivered"], strict["ber_raw"])
        fixed = net.lane(self.spec, 4e9, resend=False)
        self.assertAlmostEqual(fixed["share"], 64 / 65.0)
        self.assertEqual(fixed["delivered"], fixed["ber_repaired"])
        # at a swing where the line alone is not good enough, the repair may be, and sending again is
        with self.assertRaisesRegex(ValueError, "nothing is sent again without a repair"):
            net.lane(self.spec, 4e9, repair=0)
        low = dict((k, net.lane(self.spec, 4e9, 0.04, **kw)) for k, kw in (
            ("strict", dict(repair=0, resend=False)), ("fixed", dict(resend=False)), ("resend", {})))
        self.assertFalse(low["strict"]["ok"])
        self.assertTrue(low["resend"]["ok"])
        # (the repair is never taken for worse than none; where the noise is the same for a block's bits it is no better)
        self.assertLessEqual(low["fixed"]["delivered"], low["strict"]["delivered"] * 1.000001)
        self.assertLess(low["resend"]["delivered"], 1e-4 * low["fixed"]["delivered"])
        self.assertLessEqual(low["resend"]["delivered"], self.spec.ber)

    def test_the_energy_for_a_bit_delivered(self):
        x = net.lane(self.spec, 4e9, lane_energy=2.4e-12)
        rep = engine.design_link(LinkSpec(**{**SG, "rate": 4e9, "repair": 64})).report
        self.assertAlmostEqual(x["energy_line"], rep["energy_line"] / x["share"])
        self.assertAlmostEqual(x["energy"], (rep["energy_line"] + 2.4e-12) / x["share"])

    def test_a_rate_the_process_does_not_make(self):
        s = self.spec.resolved()
        top = 1.0 / (s.ticks * PROCESS_LIMITS["sg13g2"]["min_tick"])
        self.assertIsNone(net.lane(self.spec, 1.2 * top))
        self.assertIsNotNone(net.lane(self.spec, 0.99 * top))
        rates = net.rates(self.spec, 32e9)
        self.assertAlmostEqual(rates[-1], top)
        self.assertEqual(rates, sorted(rates))
        self.assertAlmostEqual(rates[-1] / rates[-2], 2 ** (1.0 / net.PER_OCTAVE))
        # from what the most lanes would each have to carry, a step under at the most
        self.assertGreaterEqual(rates[0], 32e9 / net.MOST_LANES / 2 ** (1.0 / net.PER_OCTAVE))
        self.assertLessEqual(rates[0], 32e9 / net.MOST_LANES * 1.0001)


class TestAPlan(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = LinkSpec(**SG)
        cls.plan = net.plan(cls.spec, 32e9, defect=1e-3, share=0.9999)

    def test_it_delivers_what_is_asked(self):
        p = self.plan
        c = p["chosen"]
        self.assertGreaterEqual(c["delivered_rate"], 32e9)
        self.assertLessEqual(c["delivered"], self.spec.ber)
        self.assertEqual(c["lanes"], int(math.ceil(32e9 / c["data_rate"] - 1e-9)))
        self.assertIs(c, p[p["way"]])
        # one lane fewer would not do at any rate tried
        best = max(x["data_rate"] for x in p["rows"] if x["ok"])
        self.assertGreater(32e9 / best, c["lanes"] - 1)

    def test_the_three_ways_side_by_side(self):
        p = self.plan
        self.assertNotIn("resend_only", p)
        for key in ("resend", "repair_only", "strict"):
            self.assertTrue(p[key]["ok"], key)
            self.assertGreaterEqual(p[key]["delivered_rate"], 32e9)
        # sending again lets the line be wrong a million times as often, on half the swing
        self.assertGreater(p["resend"]["ber_raw"], 1e6 * p["strict"]["ber_raw"])
        self.assertLess(p["resend"]["swing"], 0.65 * p["strict"]["swing"])
        self.assertLess(p["resend"]["power_line"], 0.5 * p["strict"]["power_line"])
        # on this line the lanes' circuits are nearly all of it
        self.assertEqual(p["lane_energy"], net.LANE_ENERGY["sg13g2"])
        self.assertGreater(p["resend"]["power"], 100 * p["resend"]["power_line"])
        self.assertEqual(p["way"], "resend")
        # no more rows go again than may, and a row is a frame on every lane
        x = p["resend"]
        self.assertLessEqual(x["p_row"], net.AGAIN)
        self.assertGreater(x["p_row"], 1e-3)
        self.assertAlmostEqual(x["p_row"], 1 - (1 - x["p_frame"]) ** x["lanes"])
        # the slow noise is the same for a block's bits, so a wrong block may be wrong anyhow: a check as
        # long as a block
        self.assertEqual(x["crc"], 64)

    def test_the_integrators_are_made_smaller_as_far_as_the_errors_allow(self):
        p = self.plan
        self.assertEqual(p["sized"], net.LANE_SIZED["sg13g2"])
        c = p["chosen"]
        # on this line their noise is little of what there is: as small as is tried
        self.assertEqual(c["smaller"], net.SMALLER[-1])
        self.assertAlmostEqual(c["c_int"], self.spec.c_int / net.SMALLER[-1])
        saved = net.LANE_SIZED["sg13g2"] * (1 - 1 / net.SMALLER[-1])
        self.assertAlmostEqual(c["energy"] - c["energy_line"], (net.LANE_ENERGY["sg13g2"] - saved) / c["share"])
        self.assertIn("the integrators 8 times smaller (2.5 fF)", net.format_plan(p))
        self.assertIn("by the kT/C rule: no circuit has been made at those sizes", net.format_plan(p))
        # smaller integrators add noise of their own
        a, b = net.lane(self.spec, 4e9, 0.03), net.lane(self.spec, 4e9, 0.03, smaller=8.0)
        self.assertGreater(b["ber_raw"], a["ber_raw"])
        self.assertLess(b["q"], a["q"])
        # a lane's energy that is given has no parts that are known
        q = net.plan(self.spec, 8e9, lane_energy=2.4e-12)
        self.assertEqual((q["sized"], q["chosen"]["smaller"]), (0.0, 1.0))
        with self.assertRaisesRegex(ValueError, "not more than all of it"):
            net.plan(self.spec, 8e9, lane_energy=1e-12, sized=2e-12)

    def test_lanes_to_spare(self):
        c = self.plan["chosen"]
        self.assertEqual((c["spares"], c["total"]), net.spares(c["lanes"], 1e-3, 0.9999)[:1] + (c["lanes"] + 1,))
        self.assertGreaterEqual(c["working"], 0.9999)
        none = net.plan(self.spec, 4e9)
        self.assertEqual((none["chosen"]["spares"], none["chosen"]["working"]), (0, 1.0))

    def test_what_it_says(self):
        text = net.format_plan(self.plan)
        self.assertIn("32 Gb/s of data, no more than one bit in 1e+15 delivered wrong", text)
        self.assertIn("taken             with the repair and rows sent again: 7 lanes at 5.208 Gb/s", text)
        self.assertIn("lanes to spare    1, 8 lanes in all: with one lane in 1e+03 not working after assembly", text)
        self.assertIn("a line right by itself 7 lanes at 5.208 Gb/s", text)
        self.assertIn("the repair alone       7 lanes", text)
        self.assertNotIn("resend, no repair", text)
        self.assertIn("one row in 100 at the most", text)
        self.assertIn("not in this       what the frames' logic takes", text)

    def test_of_the_ways_the_fewest_lanes_and_then_the_least_power(self):
        p = self.plan
        have = [p[k] for k in ("resend", "repair_only", "strict") if p[k]]
        self.assertEqual((p["chosen"]["lanes"], p["chosen"]["power"]), min((x["lanes"], x["power"]) for x in have))

    def test_what_it_does_not_take(self):
        with self.assertRaisesRegex(ValueError, "more than 0"):
            net.plan(self.spec, 0.0)
        with self.assertRaisesRegex(ValueError, "whole number of words"):
            net.plan(self.spec, 4e9, repair=60)

    def test_a_requirement_nothing_meets(self):
        p = net.plan(self.spec, 4e12)
        self.assertIsNone(p["chosen"])
        self.assertIn("no rate on this channel delivers it", net.format_plan(p))


class TestTheCommand(unittest.TestCase):
    def test_it_prints_the_plan_and_a_lane_s_command(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = main(["net", "--throughput", "8G", "--process", "sg13g2", "--length", "2m", "--lane-defect", "1e-3"])
        text = out.getvalue()
        self.assertEqual(rc, 0, text)
        self.assertIn("8 Gb/s of data", text)
        self.assertIn("lanes to spare", text)
        self.assertRegex(text, r"The connection: pgrin gen --rate \S+ --swing \S+ --c-int 2.5f --repair 64 --frame 16 "
                               r"--crc \d+ --window 4 --process sg13g2 --channel interposer --length 2m --lanes 3 "
                               r"--spares 1")

    def test_it_writes_the_connection(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = main(["net", "--name", "c", "--throughput", "8G", "--process", "sg13g2", "--length", "2m",
                           "--word", "8", "--lane-defect", "1e-3", "-o", tmp])
            self.assertEqual(rc, 0, out.getvalue())
            for f in ("vams/c_conn.v", "vams/c_ftx.v", "vams/c_frx.v", "vams/c_net_tb.v", "vamos/run_frames.sh"):
                self.assertTrue(os.path.exists(os.path.join(tmp, f)), f)
            with open(os.path.join(tmp, "c.json")) as f:
                rec = json.load(f)
            spec = rec["spec"]
            self.assertEqual((spec["lanes"], spec["spares"], spec["frame"], spec["repair"]), (3, 1, 16, 64))
            self.assertAlmostEqual(spec["c_int"], 2.5e-15)
            # it is written with a swing the connection turns down itself: the plan's is three quarters of it
            self.assertEqual(spec["power"], net.POWER)
            m = re.search(r"The connection: pgrin gen --rate \S+ --swing (\S+)m ", out.getvalue())
            self.assertAlmostEqual(spec["swing"] * net.HEADROOM, float(m.group(1)) * 1e-3, delta=2e-5)
            self.assertRegex(out.getvalue(), r"Written with \S+ mV of swing and 15 steps down from it")
            self.assertTrue(os.path.exists(os.path.join(tmp, "vams/c_conn_tb.vams")))
        # or at the plan's swing, with nothing to turn it down
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = main(["net", "--name", "c", "--throughput", "8G", "--process", "sg13g2", "--length", "2m",
                           "--word", "8", "--lane-defect", "1e-3", "-o", tmp, "--fixed-swing"])
            self.assertEqual(rc, 0, out.getvalue())
            with open(os.path.join(tmp, "c.json")) as f:
                spec = json.load(f)["spec"]
            self.assertEqual(spec["power"], 0)
            self.assertNotIn("Written with", out.getvalue())

    def test_a_requirement_nothing_meets_is_an_error(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = main(["net", "--throughput", "4000G", "--process", "sg13g2", "--length", "2m"])
        self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
