# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Both directions on one line at once: the channel with a driver at each end,
what a receiver has of its own end's drive, and what that takes of the
margin."""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from peregrine import channel, engine
from peregrine.cli import main
from peregrine.spec import LinkSpec

D2D = dict(name="d2d", rate=200e6, length=2e-3, process="sg13g2", word=8, ser="tree", des="tree")


def spec(**kw):
    return LinkSpec(**{**D2D, **kw})


class TestTheLine(unittest.TestCase):
    def test_each_pad_has_a_driver_and_a_receiver(self):
        one, both = spec().resolved(), spec(bidir=True).resolved()
        self.assertEqual((one.c_pad_tx, one.c_pad_rx), (one.c_tx, one.c_rx))
        self.assertEqual(both.c_pad_tx, both.c_tx + both.c_rx)
        self.assertEqual(both.c_pad_rx, both.c_tx + both.c_rx)
        # the other end's driver ends the line, and is at rest at mid-swing
        self.assertEqual((one.r_end, one.v_end), (one.r_term, one.v_term))
        self.assertEqual((both.r_end, both.v_end), (both.r_tx, both.swing / 2.0))

    def test_at_dc_the_pad_is_between_the_two_drivers(self):
        s = spec(bidir=True).resolved()
        f = np.array([1.0])
        far = abs(channel.responses(s, f)[0][0])
        near = abs(channel.responses(s, f, near=True)[0][0])
        r_line = s.r_per_m * s.length
        self.assertAlmostEqual(far, s.r_tx / (2 * s.r_tx + r_line), places=6)
        self.assertAlmostEqual(near, (s.r_tx + r_line) / (2 * s.r_tx + r_line), places=6)
        self.assertAlmostEqual(far + near, 1.0, places=6)        # both at one level: the pad is there too
        self.assertAlmostEqual(channel.dc_gain(s), far, places=6)
        self.assertAlmostEqual(channel.rest_level(s), s.swing / 2.0, places=9)

    def test_a_driver_s_own_symbol_is_at_its_pad_at_once_and_larger_than_the_other_s(self):
        s = spec(bidir=True, rate=4e9).resolved()
        osr, t_ctl = 128, 1.0 / s.rate / 64
        far, _, dt = channel.symbol_responses(s, osr, t_ctl)
        own, _, _ = channel.symbol_responses(s, osr, t_ctl, near=True)
        # one symbol of the driver is swing/2 for a UI: the responses' areas are their DC gains of it
        r_line = s.r_per_m * s.length
        self.assertAlmostEqual(own.sum() * dt, 0.5 * s.swing / s.rate * (s.r_tx + r_line) / (2 * s.r_tx + r_line),
                               delta=2e-3 * 0.5 * s.swing / s.rate)
        self.assertGreater(np.abs(own).max(), np.abs(far).max())
        # the far symbol comes a flight time later
        half = lambda p: int(np.argmax(np.abs(p) > 0.5 * np.abs(p).max()))
        flight = s.length * (s.l_per_m * s.c_per_m) ** 0.5
        self.assertGreater((half(far) - half(own)) * dt, 0.5 * flight)
        # and the response is not kept longer than it lasts
        self.assertLess(len(own), 8 * osr)

    def test_one_direction_is_as_it_was(self):
        s = spec(channel="organic", rate=8e9).resolved()            # a terminated line
        f = np.array([1.0, 1e9, 4e9])
        thru = channel.responses(s, f)[0]
        self.assertAlmostEqual(abs(thru[0]), s.r_term / (s.r_tx + s.r_per_m * s.length + s.r_term), places=6)
        self.assertLess(abs(thru[2]), abs(thru[1]))
        self.assertIsNone(engine.design_link(spec()).echo)

    def test_the_line_is_held_between_two_drivers(self):
        one, both = spec().resolved(), spec(bidir=True).resolved()
        e1, e2 = channel.line_energy_per_bit(one), channel.line_energy_per_bit(both)
        r_total = 2 * both.r_tx + both.r_per_m * both.length
        held = both.swing ** 2 / (4.0 * r_total) / both.rate              # half the time, half of it each way
        self.assertGreater(e2, held)
        self.assertLess(e2, 1.02 * held)                                  # at 200 Mb/s it is nearly all of it
        self.assertGreater(e2, 50 * e1)


class TestTheMargin(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.one = engine.design_link(spec())
        cls.exact = engine.design_link(spec(bidir=True, echo_gain=0.0, echo_skew=0.0))
        cls.both = engine.design_link(spec(bidir=True))

    def test_the_symbols_arrive_at_half_the_size(self):
        q1, q2 = self.one.report["q_min"], self.exact.report["q_min"]
        self.assertGreater(q2, 0.4 * q1)
        self.assertLess(q2, 0.6 * q1)
        e = self.exact.report["echo"]
        self.assertEqual((e["v_worst"], e["gain"], e["skew"]), (0.0, 0.0, 0.0))
        self.assertAlmostEqual(e["q_cancelled"], q2, places=6)
        self.assertEqual(self.exact.echo["resid"], [])

    def test_what_the_replica_leaves_comes_off_the_margin(self):
        r, x = self.both.report, self.exact.report
        self.assertLess(r["q_min"], x["q_min"])
        self.assertGreater(r["echo"]["v_worst"], 0.0)
        self.assertAlmostEqual(r["echo"]["q_cancelled"], x["q_min"], places=3)
        self.assertLess(r["v_margin_min"], x["v_margin_min"])
        # the own symbol at the pad and the other end's, as the divider has them
        s = self.both.spec
        r_line = s.r_per_m * s.length
        self.assertAlmostEqual(r["echo"]["own"], 0.5 * s.swing * (s.r_tx + r_line) / (2 * s.r_tx + r_line), delta=1e-3)
        self.assertAlmostEqual(r["echo"]["signal"], 0.5 * s.swing * s.r_tx / (2 * s.r_tx + r_line), delta=1e-3)
        self.assertTrue(r["meets_ber"])

    def test_a_worse_replica_costs_more(self):
        q = lambda **kw: engine.design_link(spec(bidir=True, **kw)).report["q_min"]
        self.assertGreater(q(echo_gain=0.01, echo_skew=0.0), q(echo_gain=0.05, echo_skew=0.0))
        self.assertGreater(q(echo_gain=0.0, echo_skew=0.01), q(echo_gain=0.0, echo_skew=0.05))
        self.assertGreater(q(echo_gain=0.02, echo_skew=0.0), q(echo_gain=0.02, echo_skew=0.02))
        self.assertGreater(q(echo_gain=0.0, echo_skew=0.02), q(echo_gain=0.02, echo_skew=0.02))

    def test_the_bound_is_the_worst_own_data_at_the_worst_place(self):
        """Against a search over every place a sample apart: the bound, taken
        at places a quarter of a tick apart, is reached by data and is not
        far under the finest search."""
        d = self.both
        ev = engine._Eval(d, int(round(d.tau / d.dt)))
        used = engine._used_templates(d, d.levels)
        wd = d.weights * (used[(0, 1)] - used[(0, 0)])
        bound = float(ev.echo(wd[None, :])[0])
        self.assertGreater(bound, 0.0)
        s = d.spec
        own = d.echo["own"]
        t = np.arange(len(own) + d.osr) * d.dt
        e = np.concatenate([own, np.zeros(d.osr)])
        finest, reached = 0.0, 0.0
        for g in (s.echo_gain, -s.echo_gain):
            for late in (s.echo_skew / s.rate, -s.echo_skew / s.rate):
                r = e - (1.0 + g) * np.interp(t - late, t, e, left=0.0, right=0.0)
                n_sym = len(r) // d.osr + 2
                for ph in range(d.osr):
                    x = np.zeros(n_sym * d.osr)
                    x[ph:ph + len(r)] = r
                    seg = x.reshape(n_sym, d.osr)
                    each = seg @ wd                              # what each own symbol adds, for a +1
                    finest = max(finest, 2.0 * d.dt * np.abs(each).sum())
                    if ph % 2 == 0:                              # the places the engine looks at
                        # data that pushes every symbol the same way
                        reached = max(reached, 2.0 * d.dt * float(np.sign(each) @ each))
        self.assertAlmostEqual(bound, reached, delta=1e-9 * bound)
        self.assertLessEqual(bound, finest * (1 + 1e-12))
        self.assertGreater(bound, 0.97 * finest)

    def test_where_the_window_sits_makes_no_difference_to_it(self):
        d = self.both
        ev = engine._Eval(d, int(round(d.tau / d.dt)))
        used = engine._used_templates(d, d.levels)
        wd = d.weights * (used[(1, 0)] - used[(1, 1)])
        self.assertEqual(float(ev.echo(wd[None, :], 0)[0]), float(ev.echo(wd[None, :], 17)[0]))
        taken = engine._echo_taken(ev, d, used)
        self.assertEqual(taken.shape, (len(ev.bits),))
        self.assertGreater(taken.min(), 0.0)

    def test_neighbours_that_drive_at_this_end_are_not_taken_off(self):
        # a long line at a high rate, strongly coupled: the neighbours' drivers at this end are heard
        kw = dict(rate=4e9, length=8e-3, xtalk_c=30e-12, xtalk_l=70e-9)
        coupled = engine.design_link(spec(bidir=True, echo_gain=0.0, echo_skew=0.0, **kw))
        self.assertEqual(len(coupled.echo["near"]), 2)
        e = coupled.report["echo"]
        self.assertGreater(e["near"], 1e-3)
        self.assertGreater(e["v_worst"], 0.0)                       # though the replica is exact
        self.assertGreater(e["q_cancelled"], coupled.report["q_min"])
        # and it is apart from what the neighbours' far drivers do
        self.assertGreater(coupled.report["xtalk"]["v_worst"], 0.0)
        self.assertLess(coupled.report["q_min"], coupled.report["xtalk"]["q_quiet"])

    def test_it_is_for_a_lane_on_its_own(self):
        for kw in (dict(lanes=2), dict(mm_offset=5e-3), dict(trim_steps=8, lane_skew=0.05), dict(repair=64)):
            with self.assertRaises(ValueError, msg=str(kw)):
                engine.design_link(spec(bidir=True, **kw))
        with self.assertRaises(ValueError):
            engine.design_link(spec(bidir=True, echo_gain=0.6))
        with self.assertRaises(ValueError):
            engine.design_link(spec(bidir=True, echo_skew=0.3))


class TestGenerated(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin_bidir_")
        cls.ip = os.path.join(cls.tmp, "d2d")
        cls.out = io.StringIO()
        with contextlib.redirect_stdout(cls.out):
            assert main(["gen", "--name", "d2d", "--process", "sg13g2", "--rate", "200M", "--length", "2m",
                         "--word", "8", "--ser", "tree", "--des", "tree", "--bidir", "--output", cls.ip]) == 0

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def read(self, *path):
        with open(os.path.join(self.ip, *path)) as f:
            return f.read()

    def test_the_summary_and_the_record_say_what_it_costs(self):
        text = self.out.getvalue()
        self.assertIn("both directions   this end's own symbols are 117.5 mV at its pad beside 82.48 mV of the "
                      "other end's; a replica 2% off in size and 0.02 UI off in time leaves at most 10.73 mV of "
                      "them at a decision (21.1 sigma if it were exact)", text)
        self.assertIn("79.16 mV at the integrators, 18.8 sigma", text)
        self.assertIn("line energy       2.073 pJ per bit", text)
        rec = json.loads(self.read("d2d.json"))
        self.assertTrue(rec["spec"]["bidir"])
        self.assertAlmostEqual(rec["report"]["echo"]["q_cancelled"], 21.06, places=1)
        md = self.read("d2d.md")
        self.assertIn("| Termination | the other end's driver, 40 ohm to its level |", md)
        self.assertIn("| Both directions | on the one line at once:", md)
        self.assertIn("both at each end", md)

    def test_the_model_s_line_ends_in_the_other_driver_at_rest(self):
        chan = self.read("vams", "d2d_chan.vams")
        s = LinkSpec(**json.loads(self.read("d2d.json"))["spec"])
        num = lambda v: float(v)
        import re
        par = dict(re.findall(r"parameter real (\w+)\s*=\s*([-+0-9.eE]+);", chan))
        self.assertAlmostEqual(num(par["ctx"]), s.c_tx + s.c_rx)
        self.assertAlmostEqual(num(par["crx"]), s.c_tx + s.c_rx)
        self.assertAlmostEqual(num(par["rterm"]), s.r_tx)
        self.assertAlmostEqual(num(par["vterm"]), s.swing / 2.0)
        self.assertIn("V(b) - vterm) / rterm", chan)
        self.assertIn("This\n  // model is of one direction with the other quiet.", chan)

    def test_a_record_read_again_gives_the_same_design(self):
        from peregrine.check import load
        name, rec, design = load(self.ip)
        self.assertTrue(design.spec.bidir)
        self.assertAlmostEqual(design.report["q_min"], rec["report"]["q_min"], places=9)

    def test_its_macro_has_one_pair(self):
        from peregrine import macro
        rec = macro.write(self.ip)
        self.assertTrue(rec["bidir"])
        self.assertIn(["pad_p", "INOUT"], rec["ports"])
        self.assertTrue(any("the macro's own drive" in m for m in rec["status"]["missing"]))

    def test_the_other_commands_take_it(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["rate", "--process", "sg13g2", "--length", "2m", "--bidir"]), 0)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["gen", "--name", "x", "--bidir", "--lanes", "2", "--output",
                                   os.path.join(self.tmp, "x")]), 2)


if __name__ == "__main__":
    unittest.main()
