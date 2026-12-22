# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The specification parser, the channel and the design engine."""

import math
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from peregrine import channel, engine
from peregrine.spec import LinkSpec, parse_si


class TestSpec(unittest.TestCase):
    def test_parse_si(self):
        for text, unit, want in (("16G", "b/s", 16e9), ("16Gb/s", "b/s", 16e9), ("16Gbps", "", 16e9),
                                 ("2m", "m", 2e-3), ("2mm", "m", 2e-3), ("2", "m", 2.0),
                                 ("100f", "F", 100e-15), ("100fF", "F", 100e-15), ("0.4V", "V", 0.4),
                                 ("40ohm", "ohm", 40.0), ("5ps", "s", 5e-12), ("1M", "", 1e6),
                                 ("3.5e-7", "H", 3.5e-7), ("150UI", "UI", 150.0)):
            self.assertAlmostEqual(parse_si(text, unit) / want, 1.0, places=12, msg=text)
        for bad in ("fast", "16Q", ""):
            with self.assertRaises(ValueError):
                parse_si(bad)

    def test_validation(self):
        for kw in (dict(name="9lives"), dict(signalling="pam4"), dict(history=2),
                   dict(ticks=16, steps=5), dict(skew_ticks=4), dict(channel="backplane"),
                   dict(rate=-1.0)):
            with self.assertRaises(ValueError, msg=kw):
                LinkSpec(**kw).resolved()

    def test_preset_fills_only_what_is_missing(self):
        s = LinkSpec(channel="organic", length=5e-3).resolved()
        self.assertEqual(s.length, 5e-3)
        self.assertEqual(s.r_term, 50.0)
        self.assertAlmostEqual(s.t_edge, 0.1 / s.rate)


class TestChannel(unittest.TestCase):
    def test_pulse_area_is_the_dc_gain(self):
        # The area of the response to one symbol is swing/2 * UI * DC gain.
        for kw in (dict(), dict(channel="organic"), dict(rate=32e9)):
            s = LinkSpec(**kw).resolved()
            p, dt = channel.pulse_response(s, 128, 1e-12)
            want = s.swing / 2.0 * channel.dc_gain(s) / s.rate
            self.assertAlmostEqual(p.sum() * dt / want, 1.0, places=3, msg=kw)

    def test_pulse_is_causal_and_delayed_by_the_line(self):
        s = LinkSpec(channel="organic").resolved()
        p, dt = channel.pulse_response(s, 128, 1e-12)
        flight = s.length * math.sqrt(s.l_per_m * s.c_per_m)
        start = np.nonzero(np.abs(p) > 0.02 * np.abs(p).max())[0][0] * dt
        self.assertGreater(start, 0.7 * flight)
        self.assertLess(start, flight + 4 * s.t_edge)
        self.assertLess(np.abs(p[:int(0.5 * flight / dt)]).max(), 1e-3 * np.abs(p).max())

    def test_unterminated_line_settles_to_the_driver_level(self):
        s = LinkSpec().resolved()
        self.assertEqual(channel.dc_gain(s), 1.0)
        h0 = channel.transfer(s, np.array([0.0]))[0]
        self.assertAlmostEqual(abs(h0), 1.0, places=9)


class TestDesign(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d1 = engine.design_link(LinkSpec())
        cls.d0 = engine.design_link(LinkSpec(history=0))

    def test_default_link_meets_its_target(self):
        r = self.d1.report
        self.assertTrue(r["meets_ber"])
        self.assertGreater(r["q_min"], 8.0)
        self.assertEqual(r["matchers"], 4)
        self.assertEqual(self.d0.report["matchers"], 2)

    def test_lock_points_are_near_the_design(self):
        for d in (self.d1, self.d0):
            r = d.report
            self.assertLess(abs(r["lock_offset"]), 0.05 * r["ui"])
            self.assertLess(abs(r["gain_lock"] - 1.0), 0.05)
            # The detectors pull towards the lock point from either side.
            self.assertLess(r["k_pd"], 0.0)
            self.assertGreater(r["k_g"], 0.0)

    def test_templates_are_on_the_quantiser_grid(self):
        s = self.d1.spec
        lsb = engine.full_scale(s) / (2 ** s.template_bits - 1)
        for key, lv in self.d1.levels.items():
            self.assertEqual(len(lv), s.steps)
            codes = np.asarray(lv) / lsb
            self.assertTrue(np.allclose(codes, np.round(codes), atol=1e-9), key)
            self.assertTrue((np.asarray(lv) >= 0).all() and (np.asarray(lv) <= engine.full_scale(s)).all())

    def test_one_template_is_high_and_the_other_low(self):
        lv = self.d1.levels
        mid = self.d1.spec.swing / 2.0
        self.assertGreater(np.mean(lv[(1, 1)]), mid)
        self.assertLess(np.mean(lv[(0, 0)]), mid)

    def test_start_voltages_put_the_window_where_it_was_designed(self):
        # window start = clock + control ramp/2 + k_d * vph + coarse ticks
        d = self.d1
        b, r = d.blocks, d.report
        start = d.t_ctl / 2.0 + b["vcdl"]["k_d"] * b["sync"]["vph0"] + b["tgen"]["coarse"] * d.tick
        want = (r["tau"] + r["lock_offset"]) % d.ui
        self.assertAlmostEqual((start - want) / d.ui % 1.0, 0.0, places=6)
        self.assertGreater(b["sync"]["vph0"], 0.2 * d.spec.vdd)
        self.assertLess(b["sync"]["vph0"], 0.8 * d.spec.vdd)

    def test_ber_estimate_against_a_monte_carlo_of_the_decision(self):
        # With white noise large enough to count errors, the decision rule
        # (least integrated squared difference) is run on noisy waveforms.
        s = LinkSpec(noise_density=1e-6, noise_slow=0.0, jitter=0.0, template_bits=0)
        d = engine.design_link(s)
        ev = engine._Eval(d, int(round(d.tau / d.dt)))
        used = engine._used_templates(d, d.levels)
        _, est, *_ = engine._figure(ev, d, used)
        self.assertGreater(est, 1e-4)
        self.assertLess(est, 0.2)
        rows, _ = ev.rows()
        rng = np.random.default_rng(1)
        sigma = d.spec.noise_density * math.sqrt(1.0 / (2.0 * d.dt))
        wrong = total = 0
        for _ in range(40):
            noisy = rows + rng.normal(0.0, sigma, rows.shape)
            dd = np.zeros((len(rows), 2))
            for ctx in d.contexts:
                sel = ev.prev == ctx
                for sym in (0, 1):
                    dd[sel, sym] = (d.weights * (noisy[sel] - used[(ctx, sym)]) ** 2).sum(axis=1)
            wrong += int((np.argmin(dd, axis=1) != ev.cur).sum())
            total += len(rows)
        mc = wrong / total
        self.assertGreater(wrong, 100)
        self.assertLess(abs(math.log(mc / est)), math.log(1.3), "estimate %.3g, counted %.3g" % (est, mc))

    def test_rate_walk_stops_where_the_target_is_missed(self):
        s = LinkSpec(channel="organic", length=10e-3)
        best, table = engine.max_rate(s, steps=12)
        self.assertIsNotNone(best)
        self.assertGreater(best, 4e9)
        self.assertGreater(table[-1][1], s.ber)
        self.assertTrue(all(ber <= s.ber for _, ber in table[:-1]))
        self.assertFalse(engine.design_link(
            LinkSpec(channel="organic", length=10e-3, rate=table[-1][0])).report["meets_ber"])


if __name__ == "__main__":
    unittest.main()
