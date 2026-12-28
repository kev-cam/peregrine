# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""End to end: the generated model simulated on vamos (nvc + VACASK).

Skipped when vamos is not found ($VAMOS, or `vamos` on PATH).  Each run takes
10 to 30 seconds.
"""

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from peregrine import engine, lanes
from peregrine.check import check, find_vamos, format_result
from peregrine.emit import write_all
from peregrine.spec import LinkSpec


@unittest.skipUnless(find_vamos(), "vamos not found")
class TestLinkOnVamos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        cls.ip = os.path.join(cls.tmp, "merlin")
        cls.design = engine.design_link(LinkSpec(name="merlin"))
        write_all(cls.design, cls.ip)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_check(self, **kw):
        res = check(self.ip, **kw)
        self.addCleanup(shutil.rmtree, res["dir"], True)
        return res

    def test_link_recovers_the_data_and_locks_where_designed(self):
        res = self.run_check()
        self.assertTrue(res["ok"], format_result(res))
        self.assertEqual(res["errors"], 0)
        self.assertEqual(res["bits"], 450)
        # The line the engine built the templates from is the line simulated.
        self.assertLess(res["line_rms"], 0.01 * self.design.spec.swing)
        k_d = self.design.blocks["vcdl"]["k_d"]
        self.assertLess(abs(res["vph"] - res["vph_expected"]) * k_d, 0.01 * self.design.ui)

    def test_timing_loop_takes_out_a_clock_offset(self):
        k_d = self.design.blocks["vcdl"]["k_d"]
        seen = {}
        for skew in (3e-12, -3e-12):
            res = self.run_check(skew=skew)
            self.assertTrue(res["ok"], format_result(res))
            seen[skew] = res["vph"]
        # 6 ps between the two offsets, taken out by the delay control.
        moved = (seen[-3e-12] - seen[3e-12]) * k_d
        self.assertAlmostEqual(moved / 6e-12, 1.0, delta=0.05)

    def test_gain_loop_follows_the_swing(self):
        for swing in (0.44, 0.36):
            res = self.run_check(swing=swing)
            self.assertTrue(res["ok"], format_result(res))
            self.assertAlmostEqual(res["vgn"] / res["vgn_expected"], 1.0, delta=0.01)

    def test_offset_beyond_the_delay_range_is_reported(self):
        res = self.run_check(skew=25e-12, symbols=400, settle=200)
        self.assertFalse(res["ok"])
        failed = [what for what, ok, _ in res["checks"] if not ok]
        self.assertIn("timing", failed)

    def test_a_block_can_be_swapped_for_a_spice_twin(self):
        # The channel block again, as plain R, L and C elements.
        ch, s = self.design.blocks["chan"], self.design.spec
        nodes = ["a"] + ["n%d" % i for i in range(1, ch["n"])] + ["b"]
        lines = ["* channel twin", ".subckt chan_rlc a b", "ctx a 0 %g" % s.c_tx]
        for i in range(ch["n"]):
            p, q = nodes[i], nodes[i + 1]
            lines += ["ca%d %s 0 %g" % (i, p, ch["c"] / 2), "r%d %s m%d %g" % (i, p, i, ch["r"]),
                      "l%d m%d %s %g" % (i, i, q, ch["l"]), "cb%d %s 0 %g" % (i, q, ch["c"] / 2)]
        lines += ["crx b 0 %g" % s.c_rx, ".ends", ""]
        twin = os.path.join(self.tmp, "chan_rlc.sp")
        with open(twin, "w") as f:
            f.write("\n".join(lines))
        res = self.run_check(twins={"merlin_chan": (twin, "chan_rlc")}, keep=True)
        self.assertTrue(res["ok"], format_result(res))
        with open(os.path.join(res["dir"], "vamos", "simv.daidir", "ams", "deck", "vamos.sim")) as f:
            deck = f.read()
        self.assertRegex(deck, r"(?m)^xv_u_chan \(.*\) chan_rlc$")
        self.assertLess(res["line_rms"], 0.01 * s.swing)

    def test_with_only_the_nets_the_checks_read_kept(self):
        from peregrine import rawfile
        both = {}
        for nodes in ("all", "read"):
            res = self.run_check(nodes=nodes, keep=True)
            self.assertTrue(res["ok"], format_result(res))
            raw = rawfile.read(os.path.join(res["dir"], "vamos", "merlin.raw"))
            both[nodes] = (res, raw.names(), os.path.getsize(os.path.join(res["dir"], "vamos", "merlin.raw")))
        (a, all_names, all_size), (r, read_names, read_size) = both["all"], both["read"]
        # the nets the checks read and those between the logic and the circuit; nothing inside a block
        self.assertLess(len(read_names), 0.5 * len(all_names))
        self.assertLess(read_size, 0.5 * all_size)
        self.assertTrue(set(read_names) <= set(all_names))
        self.assertFalse([n for n in read_names if ":" in n])
        self.assertTrue([n for n in all_names if ":" in n])
        # and the same link: the simulator's steps are not quite the same, the figures are
        self.assertEqual((r["errors"], r["bits"]), (a["errors"], a["bits"]))
        k_d = self.design.blocks["vcdl"]["k_d"]
        self.assertLess(abs(r["vph"] - a["vph"]) * k_d, 0.002 * self.design.ui)
        self.assertLess(abs(r["vgn"] / a["vgn"] - 1.0), 0.002)
        self.assertLess(abs(r["line_rms"] - a["line_rms"]), 0.001 * self.design.spec.swing)
        self.assertLess(abs(r["matchers"]["gain"] - a["matchers"]["gain"]), 0.005)

    def test_a_missing_twin_fails(self):
        res = self.run_check(twins={"merlin_chan": (os.path.join(self.tmp, "none.sp"), "nosuch")},
                             symbols=100, settle=50)
        self.assertFalse(res["ok"])


@unittest.skipUnless(find_vamos(), "vamos not found")
class TestTicksOutOfPlaceOnVamos(unittest.TestCase):
    """The link with its timing generator's edges where a twin of it might
    have them: the 200 Mb/s link the twin is made for."""

    @classmethod
    def setUpClass(cls):
        from peregrine.twin import tgen_sg13g2
        cls.tgen = tgen_sg13g2
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        cls.ip = os.path.join(cls.tmp, "hobby")
        cls.design = engine.design_link(LinkSpec(name="hobby", process="sg13g2", rate=200e6, length=2e-3, word=8))
        write_all(cls.design, cls.ip)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_check(self, **kw):
        res = check(self.ip, **kw)
        self.addCleanup(shutil.rmtree, res["dir"], True)
        return res

    def timing(self, res):
        """How far the timing loop rests from where the design has it, as a part of the symbol."""
        return (res["vph"] - res["vph_expected"]) * self.design.blocks["vcdl"]["k_d"] / self.design.ui

    def test_with_every_edge_in_its_place_it_is_the_link_without(self):
        plain = self.run_check()
        self.assertTrue(plain["ok"], format_result(plain))
        same = self.run_check(ticks={n: (0.0, 0.0) for n in self.tgen.outputs(self.design.spec)})
        self.assertTrue(same["ok"], format_result(same))
        self.assertEqual((same["errors"], same["bits"]), (0, plain["bits"]))
        k_d = self.design.blocks["vcdl"]["k_d"]
        self.assertLess(abs(same["vph"] - plain["vph"]) * k_d, 0.002 * self.design.ui)

    def test_all_late_together_is_taken_up_by_the_timing_loop(self):
        # a quarter of a tick, 78 ps: the delay control moves by that much
        late = self.run_check(ticks={n: (0.25, 0.25) for n in self.tgen.outputs(self.design.spec)})
        self.assertEqual(late["errors"], 0, format_result(late))
        k_d = self.design.blocks["vcdl"]["k_d"]
        self.assertAlmostEqual((late["vph_expected"] - late["vph"]) * k_d, 0.25 * self.design.tick,
                               delta=0.1 * self.design.tick)

    def test_taps_out_of_place_by_four_tenths_of_a_tick(self):
        # What a delay line of uneven stages gives: each tap out of its place, and every window's
        # two edges those of two taps.  The windows that try the data early and late are then the
        # same windows a tick apart, and the timing loop hardly moves.
        import random
        for seed in (1, 2):
            rnd = random.Random(seed)
            tap = [0.4 * rnd.uniform(-1.0, 1.0) for _ in range(16)]
            res = self.run_check(ticks={n: (tap[a % 16], tap[b % 16]) for n, a, b in self.tgen.windows(self.design.spec)})
            self.assertTrue(res["ok"], format_result(res))
            self.assertEqual((res["errors"], res["dubious"]), (0, 0))
            self.assertLess(abs(self.timing(res)), 0.03)

    def test_edges_out_of_place_output_by_output_move_the_timing(self):
        # Not what a delay line gives, and what its layout has to keep small: each output's edges
        # out of place on their own, by a tenth of a tick.  The bits are still right, and the
        # timing loop rests a tenth of a symbol from where it should.
        import random
        rnd = random.Random(1)
        res = self.run_check(ticks={n: (0.1 * rnd.uniform(-1.0, 1.0), 0.1 * rnd.uniform(-1.0, 1.0))
                                    for n in self.tgen.outputs(self.design.spec)})
        self.assertEqual(res["errors"], 0, format_result(res))
        self.assertGreater(abs(self.timing(res)), 0.05)

    def test_phases_that_overlap_once_a_symbol(self):
        # The line of a delay-locked loop is not exactly a symbol long: the phase that ends on
        # its last taps and the one that begins on the next pulse's first overlap, here by a
        # third of a tick.  The blocks as written give the sum of two levels there, and the
        # timing loop moves by several percent of a symbol; generators that give the mean of
        # the levels (a string of resistors with a switch a phase) leave it near its place.
        late = {}
        for n, a, b in self.tgen.windows(self.design.spec):
            # taps past the line's end (tick 16 on, counted from the pulse's start) are a third of a tick late
            x, y = (a + 12) % 16, (a + 12) % 16 + (b - a) % 16
            late[n] = (0.0, 0.33 if y >= 16 else 0.0)
        summed = self.run_check(ticks=late)
        self.assertEqual(summed["errors"], 0, format_result(summed))
        mean = self.run_check(ticks=late, levels="mean")
        self.assertTrue(mean["ok"], format_result(mean))
        self.assertEqual(mean["errors"], 0)
        self.assertLess(abs(self.timing(mean)), 0.02)
        self.assertGreater(abs(self.timing(summed)), 2.0 * abs(self.timing(mean)))
        # with nothing out of place the two kinds of generator are one
        plain = self.run_check(levels="mean")
        self.assertTrue(plain["ok"], format_result(plain))
        self.assertLess(abs(self.timing(plain)), 0.005)

    def test_a_module_is_not_asked(self):
        ip = os.path.join(self.tmp, "many")
        write_all(engine.design_link(LinkSpec(name="many", lanes=4)), ip)
        with self.assertRaises(ValueError):
            check(ip, ticks={n: (0.0, 0.0) for n in self.tgen.outputs(self.design.spec)})


@unittest.skipUnless(find_vamos(), "vamos not found")
class TestOtherLinksOnVamos(unittest.TestCase):
    def check_spec(self, **kw):
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        write_all(engine.design_link(LinkSpec(**kw)), tmp)
        res = check(tmp)
        self.addCleanup(shutil.rmtree, res["dir"], True)
        self.assertTrue(res["ok"], format_result(res))
        self.assertEqual(res["errors"], 0)

    def test_two_matchers(self):
        self.check_spec(name="hobby", history=0)

    def test_terminated_organic_channel(self):
        self.check_spec(name="saker", channel="organic")

    def test_ucie_standard_package_terminated_to_ground(self):
        self.check_spec(name="lugger", channel="ucie-s", rate=8e9)

    def test_32g(self):
        self.check_spec(name="lanner", rate=32e9)


@unittest.skipUnless(find_vamos(), "vamos not found")
class TestNeighbouringLanesOnVamos(unittest.TestCase):
    """A lane of a UCIe advanced-package link with the neighbour on each side
    driven: crosstalk at the most that class of channel may have."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        cls.ip = os.path.join(cls.tmp, "harrier")
        cls.design = engine.design_link(LinkSpec(name="harrier", channel="ucie-a", xtalk_db=-23.0))
        write_all(cls.design, cls.ip)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_check(self, **kw):
        res = check(self.ip, **kw)
        self.addCleanup(shutil.rmtree, res["dir"], True)
        self.assertTrue(res["ok"], format_result(res))
        self.assertEqual(res["errors"], 0)
        # The crosstalk the engine took off the margin is the crosstalk on
        # the simulated line: what is left over is a fraction of it.
        self.assertGreater(res["xtalk_rms"], 0.02 * self.design.spec.swing)
        self.assertLess(res["line_rms"], 0.2 * res["xtalk_rms"])
        return res

    def test_the_lane_recovers_its_data_beside_its_neighbours(self):
        res = self.run_check()
        self.assertEqual(res["dubious"], 0)

    def test_neighbours_whose_edges_sit_off_the_lane_s(self):
        ui = self.design.ui
        for xskew in (0.1 * ui, -0.1 * ui):
            self.run_check(xskew=xskew)

    def test_a_lane_held_off_its_alignment(self):
        # Lanes of a module may sit 0.07 UI from one another; with the loops
        # held, as in a lane aligned by another's, that offset stays in.
        ui, b = self.design.ui, self.design.blocks
        for skew in (0.07 * ui, -0.07 * ui):
            res = self.run_check(skew=skew, hold=True)
            self.assertLess(abs(res["vph"] - b["sync"]["vph0"]), 1e-3)
            self.assertEqual(res["dubious"], 0)

    def test_a_lane_without_neighbours_has_no_neighbour_clock(self):
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        write_all(engine.design_link(LinkSpec(name="kestrel")), tmp)
        with self.assertRaises(ValueError):
            check(tmp, xskew=1e-12)


@unittest.skipUnless(find_vamos(), "vamos not found")
class TestModuleOnVamos(unittest.TestCase):
    """Lanes on one timing generator and one alignment, their matchers with
    errors drawn for each.  The engine says where that module's loops settle;
    the simulation must settle there.  A run takes about a minute."""

    def gen(self, **kw):
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        design = engine.design_link(LinkSpec(channel="ucie-a", xtalk_db=-23.0, mm_trials=5, **kw))
        write_all(design, tmp)
        return tmp, design

    def run_check(self, tmp, **kw):
        res = check(tmp, **kw)
        self.addCleanup(shutil.rmtree, res["dir"], True)
        self.assertTrue(res["ok"], format_result(res))
        self.assertEqual(res["errors"], 0)
        return res

    def test_three_lanes_settle_where_their_errors_put_them(self):
        tmp, d = self.gen(name="osprey", lanes=3, lane_skew=0.07, mm_offset=3e-3, mm_gain=0.02)
        mod, ui = d.blocks["module"], d.ui
        # The draw moves the lock well away from the design's: the check is of
        # the prediction, not of the design.
        self.assertGreater(abs(mod["lock_shift"]), 0.08 * ui)
        res = self.run_check(tmp)
        self.assertEqual([x["errors"] for x in res["lanes"]], [0, 0, 0])
        self.assertEqual([x["bits"] for x in res["lanes"]], [450, 450, 450])
        k_d = d.blocks["vcdl"]["k_d"]
        self.assertLess(abs(res["vph"] - res["vph_expected"]) * k_d, 0.015 * ui)
        self.assertAlmostEqual(res["vph_expected"], d.blocks["sync"]["vph0"] + mod["lock_shift"] / k_d, places=9)
        self.assertLess(abs(res["vgn"] / res["vgn_expected"] - 1.0), 0.01)
        # Every lane's line, with the other lanes' crosstalk in it.
        self.assertGreater(res["xtalk_rms"], 0.01 * d.spec.swing)
        self.assertLess(res["line_rms"], 0.25 * res["xtalk_rms"])

    def test_a_module_with_only_the_nets_the_checks_read_kept(self):
        tmp, d = self.gen(name="osprey", lanes=3, lane_skew=0.07, mm_offset=3e-3, mm_gain=0.02)
        res = self.run_check(tmp, nodes="read")
        self.assertEqual([x["errors"] for x in res["lanes"]], [0, 0, 0])
        k_d = d.blocks["vcdl"]["k_d"]
        self.assertLess(abs(res["vph"] - res["vph_expected"]) * k_d, 0.015 * d.ui)
        self.assertLess(abs(res["vgn"] / res["vgn_expected"] - 1.0), 0.01)
        self.assertLess(res["line_rms"], 0.25 * res["xtalk_rms"])

    def test_a_lane_alone_takes_the_whole_of_its_own_offset(self):
        tmp, d = self.gen(name="hobby", mm_offset=1.5e-3, mm_seed=5)
        mod, ui = d.blocks["module"], d.ui
        self.assertGreater(abs(mod["lock_shift"]), 0.03 * ui)
        res = self.run_check(tmp)
        k_d = d.blocks["vcdl"]["k_d"]
        self.assertLess(abs(res["vph"] - res["vph_expected"]) * k_d, 0.015 * ui)

    def test_lanes_find_their_trims_and_settle_together(self):
        # Lanes at both ends of the lane skew.  Each finds its own trim, from
        # the middle code, with matcher offsets that would mislead a timing
        # loop; the shared lock is then what the offsets alone make it.  Left
        # untrimmed the same module would lock elsewhere.
        kw = dict(name="merlin", lanes=3, lane_skew=0.12, mm_offset=3e-3, mm_gain=0.02, mm_seed=8)
        # A step at every verdict, which keeps the training to 512 symbols:
        # the votes are run by the lanes that keep their own timing, below.
        tmp, d = self.gen(trim_steps=12, trim_votes=1, **kw)
        mod, ui = d.blocks["module"], d.ui
        self.assertEqual(sorted(set(mod["late"])), [-0.12, 0.12])
        untrimmed = engine.design_link(LinkSpec(channel="ucie-a", xtalk_db=-23.0, mm_trials=1, **kw))
        self.assertGreater(abs(mod["lock_shift"] - untrimmed.blocks["module"]["lock_shift"]), 0.03 * ui)
        res = self.run_check(tmp)
        self.assertEqual([x["errors"] for x in res["lanes"]], [0, 0, 0])
        self.assertEqual([x["bits"] for x in res["lanes"]], [450, 450, 450])
        # The codes: among those the engine has each lane wander over (training
        # leaves it on one of them), and of the right sign for each lane's skew.
        # The simulated blocks have no noise of their own: the codes are the
        # engine's without the receiver's, which wanders them less.
        best, lo, hi = lanes.trained(d, noiseless=True)
        self.assertEqual(res["trim_expected"], best)
        self.assertEqual(res["trim_range"], (lo, hi))
        self.assertTrue(all(a >= x and b <= y for a, b, x, y in zip(lo, hi, mod["trim_lo"], mod["trim_hi"])))
        self.assertTrue(all(a - 1 <= g <= b + 1 for g, a, b in zip(res["trim"], lo, hi)), res["trim"])
        self.assertTrue(all(g * l > 0 for g, l in zip(res["trim"], mod["late"])), res["trim"])
        k_d = d.blocks["vcdl"]["k_d"]
        self.assertLess(abs(res["vph"] - res["vph_expected"]) * k_d, 0.015 * ui)
        self.assertLess(res["line_rms"], 0.25 * res["xtalk_rms"])

    def tracking(self):
        """Three lanes that keep their own timing: no timing loop in the
        module.  Their skews (0.07 UI either way, 4.5 codes) and whatever the
        receiver's clock is off by are each lane's own code to take, with
        matcher offsets of 3 mV in what it reads."""
        return self.gen(name="kite", lanes=3, lane_skew=0.07, mm_offset=3e-3, mm_gain=0.02, mm_seed=8,
                        trim_steps=12, track=True)

    def test_lanes_keep_their_own_timing(self):
        tmp, d = self.tracking()
        mod = d.blocks["module"]
        self.assertEqual(sorted(set(mod["late"])), [-0.07, 0.07])
        self.assertFalse(os.path.exists(os.path.join(tmp, "vams", "kite_vcdl.vams")))
        res = self.run_check(tmp)
        self.assertEqual([x["errors"] for x in res["lanes"]], [0, 0, 0])
        self.assertEqual([x["dubious"] for x in res["lanes"]], [0, 0, 0])
        self.assertEqual([x["bits"] for x in res["lanes"]], [450, 450, 450])
        # Each lane's loop came in from the middle code to the codes the
        # engine has it on, later for data that is late, and stayed there.
        lo, hi = res["trim_range"]
        self.assertEqual((lo, hi), tuple(lanes.followed(d, noiseless=True)[1:3]))
        for got_lo, got_hi, a, b, late in zip(res["trim_lo"], res["trim_hi"], lo, hi, mod["late"]):
            self.assertTrue(a - 1 <= got_lo <= got_hi <= b + 1, (got_lo, got_hi, a, b))
            self.assertGreater(got_lo * late, 0.0)
            self.assertLessEqual(got_hi - got_lo, 3)            # four votes hold it
        # There is no delay control to look at; the gain loop is the module's.
        self.assertNotIn("vph", res)
        self.assertLess(abs(res["vgn"] / res["vgn_expected"] - 1.0), 0.01)
        self.assertLess(res["line_rms"], 0.25 * res["xtalk_rms"])

    def test_lanes_follow_a_clock_that_goes_later_all_the_time(self):
        # 3 fs a symbol is 48 ppm: 4.5 ps, more than four codes, over the run.
        tmp, d = self.tracking()
        still = lanes.followed(d, noiseless=True)[0]
        res = self.run_check(tmp, drift=3e-15)
        self.assertEqual([x["errors"] for x in res["lanes"]], [0, 0, 0])
        moved = [g - w for g, w in zip(res["trim"], still)]
        self.assertTrue(all(-7 <= m <= -3 for m in moved), moved)
        # The engine's codes for where the clock had got to at the end: the
        # loops come in over 128 symbols a code, then 450 symbols are counted.
        sent = (max(abs(c) for c in still) + 3) * 4 * 32 + 450
        self.assertEqual(res["trim_expected"], lanes.followed(d, 3e-15 * (sent + 12), noiseless=True)[0])

    def test_a_module_s_swings_and_neighbours_are_not_the_check_s_to_move(self):
        tmp, _ = self.gen(name="osprey", lanes=2)
        for kw in (dict(swing=0.44), dict(xskew=1e-12)):
            with self.assertRaises(ValueError):
                check(tmp, **kw)


@unittest.skipUnless(find_vamos(), "vamos not found")
class TestRepairOnVamos(unittest.TestCase):
    """Lanes that repair the least certain bit of each block of 16: the
    parity bit sent, the blocks found from it, the margin kept by the analog
    keeper, and the bit flipped.  The longer run takes about a minute."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        cls.design = engine.design_link(LinkSpec(name="harrier", repair=16))
        write_all(cls.design, cls.tmp)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_check(self, **kw):
        res = check(self.tmp, **kw)
        self.addCleanup(shutil.rmtree, res["dir"], True)
        self.assertTrue(res["ok"], format_result(res))
        return res

    def test_the_blocks_are_found_and_the_data_comes_out_right(self):
        res = self.run_check()
        r = res["repair"]
        # 450 symbols counted: 26 whole blocks of 17, give or take the one at either end.
        self.assertIn(r["blocks"], (25, 26, 27))
        self.assertEqual(r["data"], 16 * r["blocks"])
        self.assertEqual((r["raw"], r["left"], r["repairs"]), (0, 0, 0))
        self.assertEqual(res["errors"], 0)
        self.assertTrue(all(x["found"] == 1 for x in r["lanes"]))
        # The line the engine expects has the parity bits in it.
        self.assertLess(res["line_rms"], 0.01 * self.design.spec.swing)
        self.assertEqual([c[0] for c in res["checks"]],
                         ["blocks", "bits", "timing", "amplitude", "matchers", "lines"])

    def test_bits_the_noise_gets_wrong_are_repaired(self):
        # 62.5 mV rms on the line of a link with 0.4 V of swing: about one bit
        # in 850 is decided wrong, nearly always the least sure of its block.
        res = self.run_check(noise=62e-3, symbols=4100)
        r = res["repair"]
        self.assertAlmostEqual(r["noise"], 62.5e-3)
        self.assertGreater(r["data"], 3000)
        self.assertGreaterEqual(r["raw"], 1)
        self.assertGreaterEqual(r["repairs"], 1)
        self.assertLess(r["left"], r["raw"])
        self.assertGreater(r["raw_expected"], 2.0)
        self.assertLess(r["left_expected"], 0.3 * r["raw_expected"])

    def test_noise_is_for_lanes_that_repair(self):
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        write_all(engine.design_link(LinkSpec(name="plain", lanes=2)), tmp)
        with self.assertRaises(ValueError) as e:
            check(tmp, noise=30e-3)
        self.assertIn("no repair", str(e.exception))
        with self.assertRaises(ValueError) as e:
            check(self.tmp, noise=0.5)
        self.assertIn("goes from", str(e.exception))


@unittest.skipUnless(find_vamos(), "vamos not found")
class TestTreeOnVamos(unittest.TestCase):
    """Links whose serializer is the tree of multiplexers: its clock at half
    the bit rate, its words given on its word clock, and the line the engine
    expects that much later."""

    def run_check(self, **spec):
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        design = engine.design_link(LinkSpec(name="hobby", ser="tree", **spec))
        write_all(design, tmp)
        res = check(tmp)
        self.addCleanup(shutil.rmtree, res["dir"], True)
        self.assertTrue(res["ok"], format_result(res))
        self.assertEqual(res["errors"], 0)
        # The engine's line has the stream where the tree puts it: after the bits it takes to
        # bring out its first word.
        self.assertLess(res["line_rms"], 0.01 * design.spec.swing)
        return res

    def test_the_link_recovers_the_data(self):
        res = self.run_check(word=8)
        self.assertEqual(res["bits"], 450)

    def test_a_tree_of_one_stage_and_one_of_five(self):
        self.run_check(word=2)
        self.run_check(word=32)

    def test_with_the_repair_s_parity_from_the_framer(self):
        res = self.run_check(repair=16)
        r = res["repair"]
        self.assertIn(r["blocks"], (25, 26, 27))
        self.assertEqual((r["raw"], r["left"], r["repairs"]), (0, 0, 0))
        self.assertTrue(all(x["found"] == 1 for x in r["lanes"]))

    def test_beside_neighbours_that_send_from_trees_too(self):
        res = self.run_check(word=8, channel="ucie-a", xtalk_db=-23.0)
        self.assertGreater(res["xtalk_rms"], 5e-3)


class TestDesTreeAndPatternOnVamos(unittest.TestCase):
    """Links whose deserializer is the tree of 1:2 cells, checked by the
    words it gives on its word clock as well as by the bits; and links sent
    the IP's own test pattern."""

    def run_check(self, pattern=False, **spec):
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        design = engine.design_link(LinkSpec(name="saker", **spec))
        write_all(design, tmp)
        res = check(tmp, pattern=pattern)
        self.addCleanup(shutil.rmtree, res["dir"], True)
        self.assertTrue(res["ok"], format_result(res))
        self.assertEqual(res["errors"], 0)
        self.assertLess(res["line_rms"], 0.01 * design.spec.swing)
        return res

    def test_the_words_of_a_tree_deserializer_are_the_data(self):
        res = self.run_check(word=8, des="tree")
        self.assertEqual(res["bits"], 450)
        # 450 bits are counted: 56 words of eight, give or take the one the count begins or ends in.
        self.assertIn(res["words"], (55, 56, 57))
        self.assertEqual(res["word_errors"], 0)
        self.assertIn("words", [c[0] for c in res["checks"]])

    def test_a_tree_at_each_end(self):
        res = self.run_check(word=16, ser="tree", des="tree")
        self.assertIn(res["words"], (27, 28, 29))
        self.assertEqual(res["word_errors"], 0)

    def test_a_tree_of_one_stage(self):
        res = self.run_check(word=2, des="tree")
        self.assertEqual(res["word_errors"], 0)
        self.assertGreater(res["words"], 200)

    def test_the_ip_s_own_pattern_through_the_shift_register(self):
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        design = engine.design_link(LinkSpec(name="saker", word=8, pattern=7))
        write_all(design, tmp)
        res = check(tmp, pattern=True)
        self.addCleanup(shutil.rmtree, res["dir"], True)
        self.assertTrue(res["ok"], format_result(res))
        self.assertEqual((res["bits"], res["errors"]), (450, 0))
        # The engine's line is the pattern's, from its word of zeros on.
        self.assertLess(res["line_rms"], 0.01 * design.spec.swing)

    def test_a_longer_pattern_through_trees_at_both_ends(self):
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        design = engine.design_link(LinkSpec(name="saker", word=8, pattern=31, ser="tree", des="tree"))
        write_all(design, tmp)
        res = check(tmp, pattern=True)
        self.addCleanup(shutil.rmtree, res["dir"], True)
        self.assertTrue(res["ok"], format_result(res))
        self.assertEqual((res["errors"], res["word_errors"]), (0, 0))
        self.assertLess(res["line_rms"], 0.01 * design.spec.swing)
        # And the same IP with the testbench's own words, the pattern generator left idle.
        res = check(tmp)
        self.addCleanup(shutil.rmtree, res["dir"], True)
        self.assertTrue(res["ok"], format_result(res))

    def test_the_lanes_of_a_module_with_tree_deserializers(self):
        tmp = tempfile.mkdtemp(prefix="pgrin-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        design = engine.design_link(LinkSpec(name="saker", word=8, des="tree", lanes=2, mm_offset=2e-3))
        write_all(design, tmp)
        res = check(tmp)
        self.addCleanup(shutil.rmtree, res["dir"], True)
        self.assertTrue(res["ok"], format_result(res))
        self.assertEqual(res["errors"], 0)


if __name__ == "__main__":
    unittest.main()
