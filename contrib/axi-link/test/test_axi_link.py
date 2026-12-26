# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""AXI4 between two dies: PULP's serial link on its own eighteen wires, and
the same layers on the Smart SERDES pair.  `make` builds what these run.

The checker of every run of the two links is PULP's (axi_chan_compare): each
beat of each of the five channels that goes into one die has to come out of
the other.  AXI_LINK_THEIR=1 also runs PULP's own test bench, with their
random manager and subordinate, on both (minutes: z3 at every randomisation).
"""
import os
import re
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BUILD = os.path.join(HERE, "..", "build")
sys.path.insert(0, os.path.join(HERE, "..", "tools"))


def run(name, *args, timeout=600):
    out = subprocess.run([os.path.join(BUILD, name)] + list(args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         universal_newlines=True, timeout=timeout).stdout
    m = re.search(r"^RESULT (.*)$", out, re.M)
    fields = {}
    if m:
        t = m.group(1).split()
        fields = {"text": m.group(1)}
        for k in ("wires", "bursts", "ns", "mbit_per_s", "per_wire", "rot", "words", "wrong"):
            if k in t:
                fields[k] = float(t[t.index(k) + 1])
        for k in ("missing", "bursts") if "rot" in t else ():
            i = t.index(k)
            fields[k] = (int(t[i + 1]), int(t[i + 2]))
        if "lost" in t:
            fields["lost"] = t[t.index("lost") + 1]
    return dict(fields, passed=bool(re.search(r"^PASS$", out, re.M)), out=out)


def have(*names):
    return all(os.path.isfile(os.path.join(BUILD, n)) for n in names)


@unittest.skipUnless(have("tb_pkt"), "make build/tb_pkt first")
class TestPackets(unittest.TestCase):
    """The packet layer by itself: two of them, no macro and no AXI."""

    def test_every_packet_crosses_in_order_wherever_the_words_begin(self):
        for rot in range(32):
            r = run("tb_pkt", "+ROT=%d" % rot)
            self.assertEqual((r.get("missing"), r.get("lost"), r.get("wrong")), ((0, 0), "00", 0.0), (rot, r.get("text")))
            self.assertGreater(r["words"], 65536)
            # and training bursts came and went while they crossed, from both ends
            self.assertGreaterEqual(min(r["bursts"]), 10, rot)

    def test_a_wrong_bit_costs_one_packet_and_the_receiver_says_so(self):
        for rot, at in ((0, 2000), (5, 3000), (13, 40000), (31, 777)):
            r = run("tb_pkt", "+ROT=%d" % rot, "+HIT=%d" % at)
            self.assertEqual(r.get("missing"), (1, 0), (rot, at, r.get("text")))
            self.assertEqual(r.get("lost"), "01", (rot, at))
            self.assertEqual(r.get("wrong"), 0.0)
            clean = run("tb_pkt", "+ROT=%d" % rot)
            # the end that saw it asked the other for a burst, and got one more than it would have
            self.assertEqual(r["bursts"][1], clean["bursts"][1] + 1, (rot, at))


@unittest.skipUnless(have("tb_pulp", "tb_d2d"), "make first")
class TestBothLinks(unittest.TestCase):
    def test_the_same_traffic_crosses_both(self):
        for name, wires in (("tb_pulp", 18), ("tb_d2d", 2)):
            r = run(name, "+N_WR=200", "+N_RD=200")
            self.assertTrue(r["passed"], (name, r["out"][-400:]))
            self.assertEqual((r["wires"], r["bursts"]), (wires, 800), name)

    def test_what_each_carries_at_125_mhz_when_nothing_else_holds_it_back(self):
        pulp = run("tb_pulp", "+N_WR=300", "+N_RD=300", "+STALL=0")
        fast = run("tb_pulp", "+N_WR=300", "+N_RD=300", "+STALL=0", "+DIV=4")
        pair = run("tb_d2d", "+N_WR=300", "+N_RD=300", "+STALL=0")
        for r in (pulp, fast, pair):
            self.assertTrue(r["passed"], r["out"][-400:])
        # Mbit/s of AXI channels, both ways together
        self.assertTrue(300 < pulp["mbit_per_s"] < 360, pulp["text"])            # their forwarded clock at an eighth
        self.assertTrue(620 < fast["mbit_per_s"] < 750, fast["text"])            # at a quarter, the least it takes
        self.assertTrue(2300 < pair["mbit_per_s"] < 2900, pair["text"])           # with a burst every 1024 cycles
        self.assertGreater(pair["per_wire"], 30 * fast["per_wire"])

    def test_the_pair_with_its_two_references_apart_and_together(self):
        for ppm in (-2000, -300, 0, 300, 2000):
            r = run("tb_d2d", "+N_WR=60", "+N_RD=60", "+TCK2=%.6f" % (8.0 * (1 + ppm * 1e-6)))
            self.assertTrue(r["passed"], (ppm, r["out"][-400:]))

    def test_a_wrong_bit_on_the_wires(self):
        """Neither link asks for anything again.  PULP's does not know: the
        data is wrong when it comes out.  The pair's receiver does."""
        pulp = run("tb_pulp", "+N_WR=100", "+N_RD=100", "+STALL=0", "+HIT=20000")
        self.assertFalse(pulp["passed"])
        self.assertRegex(pulp["out"], r"axi_chan_compare.*\n?.*mismatch")
        pair = run("tb_d2d", "+N_WR=100", "+N_RD=100", "+STALL=0", "+HIT=20000")
        self.assertFalse(pair["passed"])
        said = pair["out"].index("physical layer: a packet was lost")
        # and it says so first: before the checker finds a beat wrong, or the traffic stops for
        # want of the packet (which of the two depends on what the packet was part of)
        after = re.search(r"mismatch|the traffic has stopped", pair["out"])
        self.assertIsNotNone(after, pair["out"][-400:])
        self.assertLess(said, after.start())


@unittest.skipUnless(os.environ.get("AXI_LINK_THEIR") and have("their_pulp", "their_d2d"),
                     "set AXI_LINK_THEIR=1 and make build/their_pulp build/their_d2d (slow)")
class TestTheirOwnTestBench(unittest.TestCase):
    def test_pulps_random_manager_and_subordinate_on_both(self):
        import their_run
        for name in ("their_pulp", "their_d2d"):
            r = their_run.run(os.path.join(BUILD, name), 5)
            self.assertTrue(r["ok"], (name, r["said"][:3], r["out"][-300:]))


if __name__ == "__main__":
    unittest.main()
