# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Run PULP's own test bench (built by `make build/their_pulp`, `build/their_d2d`)
and say how it ended:  their_run.py BINARY N  (N write and N read bursts from
each end).

Their test bench ends with $stop, which Verilator reports as an error and a
non-zero exit: what counts is that it got to "Simulation Stopped" and that
none of its checks spoke before.  Each randomisation of their manager and
subordinate is a question to z3, so it is slow: minutes for a few bursts.
"""
import subprocess
import sys
import time


def run(binary, n, timeout=7200):
    args = ["+NUM_WRITES_1=%d" % n, "+NUM_READS_1=%d" % n, "+NUM_WRITES_2=%d" % n, "+NUM_READS_2=%d" % n]
    t = time.time()
    out = subprocess.run([binary] + args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True,
                         timeout=timeout).stdout
    said = [l for l in out.splitlines() if "ssertion failed" in l or "ismatch" in l or "%Fatal" in l]
    ended = "Simulation Stopped" in out
    return dict(ok=ended and not said, ended=ended, said=said, seconds=time.time() - t, out=out)


if __name__ == "__main__":
    r = run(sys.argv[1], int(sys.argv[2]))
    print("%s: %d write and %d read bursts from each end in %.0f s: %s" % (
        sys.argv[1], int(sys.argv[2]), int(sys.argv[2]), r["seconds"],
        "ended with nothing wrong" if r["ok"] else "FAILED (%s)" % ("; ".join(r["said"][:3]) or "it did not reach its end")))
    sys.exit(0 if r["ok"] else 1)
