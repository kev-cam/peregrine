# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Place and buffer both synthesised link ends at both corners with OpenROAD
(syn/place.tcl) and print each clock's worst register-to-register slack
(make place; some minutes)."""
import os
import re
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))


def run(top, corner):
    work = os.path.join(HERE, "..", "build", "place")
    os.makedirs(work, exist_ok=True)
    env = dict(os.environ, TOP=top, CORNER=corner)
    out = subprocess.run(["openroad", "-exit", "../../syn/place.tcl"], cwd=work, env=env, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, universal_newlines=True).stdout
    with open(os.path.join(work, "%s_%s.log" % (top, corner)), "w") as f:
        f.write(out)
    area = re.search(r"Design area (\S+) um\^2 (\S+)% utilization", out)
    paths = re.findall(r"^(\S+) \((\S+)\)\s+(\S+) \((\S+)\)\s+(-?[0-9.]+)\s*$", out, re.M)
    return dict(done="PLACED %s %s" % (top, corner) in out, area=float(area.group(1)) if area else None,
                buffers=sum(int(n) for n in re.findall(r"Inserted (\d+) buffers", out)),
                paths=[(a, b, float(s)) for a, _, b, _, s in paths], out=out)


if __name__ == "__main__":
    for top in ("top_pulp", "top_d2d"):
        for corner in ("typ_1p20V_25C", "slow_1p08V_125C"):
            r = run(top, corner)
            print("%-9s %-16s %s; %.0f um2 of cells, %d buffers; worst slacks by group: %s" % (
                top, corner, "placed" if r["done"] else "FAILED", r["area"] or 0, r["buffers"],
                ", ".join("%s -> %s %.2f" % p for p in r["paths"])))
