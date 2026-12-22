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


def nodal(spec, f):
    """V(the lane's far pad) for a volt on its own driver and on a neighbour's:
    the three coupled ladders solved node by node at one frequency."""
    n, r, l, c = channel.segment_values(spec)
    cm, lm = spec.xtalk_c * spec.length / n, spec.xtalk_l * spec.length / n
    s = 2j * np.pi * f
    adj = np.array([[0, 1, 0], [1, 0, 1], [0, 1, 0]], float)
    cap = c * np.eye(3) - cm * adj
    yser = np.linalg.inv(r * np.eye(3) + s * (l * np.eye(3) + lm * adj))
    y = np.zeros((3 * (n + 1), 3 * (n + 1)), complex)
    src = np.zeros((3 * (n + 1), 3), complex)
    for i in range(3):
        y[i, i] += 1.0 / spec.r_tx + s * spec.c_tx
        src[i, i] = 1.0 / spec.r_tx
        y[3 * n + i, 3 * n + i] += s * spec.c_rx + (1.0 / spec.r_term if spec.r_term > 0 else 0.0)
    for k in range(n):
        near, far = slice(3 * k, 3 * k + 3), slice(3 * k + 3, 3 * k + 6)
        y[near, near] += s * cap / 2 + yser
        y[far, far] += s * cap / 2 + yser
        y[near, far] -= yser
        y[far, near] -= yser
    v = np.linalg.solve(y, src)
    return v[3 * n + 1, 1], v[3 * n + 1, 0], v[3 * n + 1, 2]


class TestNeighbours(unittest.TestCase):
    def test_three_lanes_come_apart_into_modes(self):
        # The responses are worked out mode by mode; the whole circuit,
        # solved node by node, must give the same.
        for kw in (dict(channel="ucie-a", xtalk_c=3e-11, xtalk_l=3e-8),
                   dict(channel="ucie-s", xtalk_c=2.4e-11, xtalk_l=0.0),
                   dict(channel="organic", xtalk_c=0.0, xtalk_l=9e-8)):
            s = LinkSpec(**kw).resolved()
            self.assertEqual(channel.lanes(s), 3)
            for f in (1e8, 3e9, 8e9, 21e9):
                thru, xt = channel.responses(s, np.array([f]))
                want_thru, want_xt, other = nodal(s, f)
                self.assertLess(abs(thru[0] - want_thru), 1e-9, (kw, f))
                self.assertLess(abs(xt[0] - want_xt), 1e-9, (kw, f))
                self.assertLess(abs(want_xt - other), 1e-9)       # either neighbour alike
                self.assertGreater(abs(want_xt), 1e-4)

    def test_no_coupling_is_the_one_line(self):
        s = LinkSpec(channel="ucie-a").resolved()
        self.assertEqual((s.xtalk_c, s.xtalk_l), (0.0, 0.0))
        self.assertEqual(channel.lanes(s), 1)
        p, x, dt = channel.symbol_responses(s, 128, 1e-12)
        self.assertIsNone(x)
        self.assertIsNone(channel.vtf(s)["xtalk_nyq"])
        # A whisper of coupling leaves the lane's own response where it was.
        near = LinkSpec(channel="ucie-a", xtalk_c=1e-18).resolved()
        f = np.linspace(1e8, 3e10, 7)
        self.assertLess(np.abs(channel.responses(near, f)[0] - channel.responses(s, f)[0]).max(), 1e-6)

    def test_a_crosstalk_level_gives_the_coupling(self):
        for ch, db in (("ucie-a", -23.0), ("ucie-a", -30.0), ("ucie-s", -25.0)):
            s = LinkSpec(channel=ch, xtalk_db=db).resolved()
            self.assertAlmostEqual(channel.vtf(s)["xtalk_nyq"], db, places=6)
            # the same share of the capacitance and of the inductance
            self.assertAlmostEqual(s.xtalk_c / s.c_per_m, s.xtalk_l / s.l_per_m, places=12)
        weak, strong = (LinkSpec(channel="ucie-a", xtalk_db=db).resolved().xtalk_c for db in (-30.0, -23.0))
        self.assertGreater(strong, weak)
        with self.assertRaises(ValueError):
            LinkSpec(channel="ucie-a", xtalk_db=3.0).resolved()
        # A coupling given stands, whatever level is named beside it.
        s = LinkSpec(channel="ucie-a", xtalk_db=-23.0, xtalk_c=1e-11, xtalk_l=0.0).resolved()
        self.assertEqual((s.xtalk_c, s.xtalk_l), (1e-11, 0.0))
        for kw in (dict(xtalk_c=0.8e-10), dict(xtalk_l=2e-7), dict(xtalk_c=-1e-12),
                   dict(xtalk_skew=0.7), dict(lane_skew=0.4)):
            with self.assertRaises(ValueError, msg=kw):
                LinkSpec(**kw).resolved()

    def test_crosstalk_carries_no_dc(self):
        s = LinkSpec(channel="ucie-a", xtalk_db=-23.0).resolved()
        p, x, dt = channel.symbol_responses(s, 128, 1e-12)
        self.assertGreater(np.abs(x).max(), 0.01 * np.abs(p).max())
        self.assertLess(abs(x.sum()), 1e-4 * abs(p.sum()))
        self.assertAlmostEqual(channel.vtf(s)["loss_dc"], 0.0, places=6)

    def test_termination_to_ground_rests_below_mid_swing(self):
        s = LinkSpec(channel="ucie-s").resolved()
        self.assertEqual(s.v_term, 0.0)
        g = channel.dc_gain(s)
        self.assertAlmostEqual(channel.rest_level(s), 0.5 * s.swing * g, places=12)
        self.assertAlmostEqual(channel.vtf(s)["loss_dc"], 20.0 * math.log10(g), places=4)
        mid = LinkSpec(channel="organic").resolved()
        self.assertEqual(mid.v_term, 0.5 * mid.swing)
        self.assertAlmostEqual(channel.rest_level(mid), 0.5 * mid.swing, places=12)
        self.assertEqual(channel.rest_level(LinkSpec().resolved()), 0.2)
        # A held level dissipates swing^2 / R into ground half the time, and
        # (swing/2)^2 / R into mid-swing all the time: twice as much.
        e_gnd = channel.line_energy_per_bit(s)
        e_mid = channel.line_energy_per_bit(LinkSpec(channel="ucie-s", v_term=0.2).resolved())
        r_total = s.r_tx + s.r_per_m * s.length + s.r_term
        self.assertAlmostEqual((e_gnd - e_mid) / (0.25 * s.swing ** 2 / r_total / s.rate), 1.0, places=9)

    def test_the_ucie_scenarios_are_channels_ucie_allows(self):
        # Voltage transfer at Nyquist: at least -3 dB to 16 Gb/s and -5 dB
        # above on the advanced package; on the standard package with the
        # receiver terminated at least -4.5 dB at DC and -7.5 dB at Nyquist.
        for rate in (4e9, 8e9, 12e9, 16e9, 24e9, 32e9):
            v = channel.vtf(LinkSpec(channel="ucie-a", rate=rate).resolved())
            self.assertGreater(v["loss_nyq"], -3.0 if rate <= 16e9 else -5.0, rate)
            v = channel.vtf(LinkSpec(channel="ucie-s", rate=rate).resolved())
            self.assertGreater(v["loss_dc"], -4.5, rate)
            self.assertGreater(v["loss_nyq"], -7.5, rate)


class TestDesignWithNeighbours(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.quiet = engine.design_link(LinkSpec(channel="ucie-a"))
        cls.d = engine.design_link(LinkSpec(channel="ucie-a", xtalk_db=-23.0))

    def test_crosstalk_comes_off_the_margin(self):
        r, q = self.d.report, self.quiet.report
        self.assertLess(r["q_min"], q["q_min"])
        self.assertLess(r["v_margin_min"], q["v_margin_min"])
        self.assertGreater(r["xtalk"]["v_worst"], 0.02 * r["v_margin_min"])
        # With the neighbours quiet the lane is about what it is without them.
        self.assertLess(abs(r["xtalk"]["q_quiet"] / q["q_min"] - 1.0), 0.05)
        self.assertIsNone(q["xtalk"])
        more = engine.design_link(LinkSpec(channel="ucie-a", xtalk_db=-13.0)).report
        self.assertLess(more["q_min"], r["q_min"])
        self.assertTrue(more["meets_ber"])

    def test_the_bound_is_reached_by_the_worst_neighbour_data(self):
        # Fixed neighbour timing, so that one data pattern is the worst.
        d = engine.design_link(LinkSpec(channel="ucie-a", xtalk_db=-23.0, xtalk_skew=0.0))
        tau_idx = int(round(d.tau / d.dt))
        ev = engine._Eval(d, tau_idx)
        used = engine._used_templates(d, d.levels)
        margin, _, _, xt = engine._margins(ev, d, used)
        rows, _ = ev.rows()
        w, osr, x = d.weights, d.osr, d.xpulse
        worst = int(np.argmax(xt))
        ctx, sym = int(ev.prev[worst]), int(ev.cur[worst])
        dif = used[(ctx, sym)] - used[(ctx, 1 - sym)]
        # Each neighbour symbol takes the sign that lowers the margin.
        wave = np.zeros(osr)
        for j in range(-3, len(x) // osr + 2):
            idx = tau_idx + j * osr + np.arange(osr)
            ok = (idx >= 0) & (idx < len(x))
            seg = np.where(ok, x[np.clip(idx, 0, len(x) - 1)], 0.0)
            wave -= np.sign((w * dif * seg).sum()) * seg
        line = rows[worst] + 2.0 * wave                    # both neighbours alike
        mism = lambda s_: (w * (line - used[(ctx, s_)]) ** 2).sum() * d.dt
        self.assertGreater(xt[worst], 0.05 * margin[worst])
        self.assertAlmostEqual((mism(1 - sym) - mism(sym)) / (margin[worst] - xt[worst]), 1.0, places=9)
        # Any other data leaves more.
        rng = np.random.default_rng(3)
        for _ in range(20):
            wave = np.zeros(osr)
            for j in range(-3, len(x) // osr + 2):
                idx = tau_idx + j * osr + np.arange(osr)
                ok = (idx >= 0) & (idx < len(x))
                wave += rng.choice([-1.0, 1.0]) * np.where(ok, x[np.clip(idx, 0, len(x) - 1)], 0.0)
            line = rows[worst] + 2.0 * wave
            self.assertGreaterEqual(mism(1 - sym) - mism(sym), (margin[worst] - xt[worst]) * (1 - 1e-9))

    def test_neighbours_whose_edges_may_move_cost_no_less(self):
        still = engine.design_link(LinkSpec(channel="ucie-a", xtalk_db=-23.0, xtalk_skew=0.0)).report
        moving = engine.design_link(LinkSpec(channel="ucie-a", xtalk_db=-23.0, xtalk_skew=0.5)).report
        self.assertGreaterEqual(self.d.report["xtalk"]["v_worst"], still["xtalk"]["v_worst"] * (1 - 1e-9))
        self.assertGreaterEqual(moving["xtalk"]["v_worst"], self.d.report["xtalk"]["v_worst"] * (1 - 1e-9))

    def test_lane_skew_is_in_the_margin(self):
        shared = engine.design_link(LinkSpec(channel="ucie-a", xtalk_db=-23.0, lane_skew=0.07)).report
        self.assertLess(shared["q_min"], self.d.report["q_min"])
        self.assertTrue(shared["meets_ber"])
        # The lock point and the templates are the lane's own, skew or not.
        self.assertEqual(shared["lock_offset"], self.d.report["lock_offset"])

    def test_how_far_off_a_lane_may_be(self):
        # Noise enough for the target to be lost well inside half a symbol.
        d = engine.design_link(LinkSpec(channel="ucie-a", xtalk_db=-23.0, noise_slow=15e-3))
        r, s = d.report, d.spec
        self.assertTrue(r["meets_ber"])
        ev = engine._Eval(d, int(round(d.tau / d.dt)))
        lock = int(round(r["lock_offset"] / d.dt))

        def ber(shift, scale=1.0):
            return max(engine._figure(ev, d, engine._used_templates(
                d, d.levels, r["gain_lock"] * scale * (1 + sign * s.gain_dither)), lock + shift)[1]
                for sign in (+1, -1))

        for key, sign in (("early", -1), ("late", +1)):
            k = int(round(r["timing_tolerance"][key] / d.dt))
            self.assertGreater(k, d.osr // 20, key)
            self.assertLess(k, d.osr // 2, key)
            self.assertLessEqual(ber(sign * k), s.ber, key)
            self.assertGreater(ber(sign * (k + 1)), s.ber, key)
        for key, sign in (("low", -1), ("high", +1)):
            pc = int(round(100 * r["gain_tolerance"][key]))
            self.assertGreater(pc, 5, key)
            self.assertLessEqual(ber(0, 1.0 + sign * pc / 100.0), s.ber, key)
            if pc < 50:
                self.assertGreater(ber(0, 1.0 + sign * (pc + 1) / 100.0), s.ber, key)

    def test_a_link_that_misses_its_target_may_be_off_by_nothing(self):
        r = engine.design_link(LinkSpec(channel="ucie-s", rate=40e9)).report
        self.assertFalse(r["meets_ber"])
        self.assertEqual(r["timing_tolerance"], dict(early=0.0, late=0.0))
        self.assertEqual(r["gain_tolerance"], dict(low=0.0, high=0.0))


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
