# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""OpenSTA on both synthesised link ends at both corners (make sta): the worst
slack of each clock's register-to-register paths at 125 MHz, and the largest
fanout on the worst path (a net with hundreds of loads and no buffer says
more of the netlist than of the design)."""
import os
import re
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))


def run(top, corner):
    env = dict(os.environ, TOP=top, STA_LIB="sg13g2_stdcell_%s.lib" % corner)
    out = subprocess.run(["sta", "-no_init", "-exit", "syn/sta.tcl"], cwd=os.path.join(HERE, ".."), env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True).stdout
    worst = re.search(r"worst slack max (\S+)", out)
    fan = [int(m) for m in re.findall(r"^\s+(\d+)\s+[-0-9.]+\s+[-0-9.]+ [v^] ", out, re.M)]
    return dict(slack=float(worst.group(1)) if worst else None, fanout=max(fan) if fan else None, out=out)


if __name__ == "__main__":
    for top in ("top_pulp", "top_d2d"):
        for corner in ("typ_1p20V_25C", "slow_1p08V_125C"):
            r = run(top, corner)
            print("%-9s %-16s worst slack at 8 ns: %s ns; largest fanout on that path %s" % (top, corner, r["slack"], r["fanout"]))
