# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Emit the harness that runs the Verilog-AMS model on vamos.

vamos (github.com/kev-cam/sv2ghdl) simulates the digital blocks on nvc and
the analog blocks on VACASK, with OpenVAF compiling the analog modules.  It
takes a Verilog top with SPICE cells, so each analog module gets a SPICE cell
that holds one instance of it, and a Verilog shell that gives the cell's port
directions.  The model files themselves are used unchanged.
"""

import re

from .vams import num


def _ports(text):
    """(module name, [(direction, port)]) of an analog block's source."""
    m = re.search(r"^module\s+(\w+)\s*\(([^)]*)\);", text, re.M | re.S)
    name = m.group(1)
    order = [p.strip() for p in m.group(2).replace("\n", " ").split(",")]
    dirs = {}
    for d, names in re.findall(r"^\s*(input|output|inout)\s+([^;]+);", text, re.M):
        for p in names.split(","):
            dirs[p.strip()] = d
    return name, [(dirs[p], p) for p in order]


def emit_harness(design, block_files, texts=None):
    """Return {file name: (text, mode)} for the vamos harness.

    `block_files` are the names of the model files (in ../vams).
    """
    from .vams import emit_blocks
    s = design.spec
    n = s.name
    texts = texts or emit_blocks(design)
    analog = [f for f in block_files
              if f.endswith(".vams") and re.search(r"^\s*analog\b", texts[f], re.M)]
    digital = [f for f in block_files if f.endswith(".v")]
    structural = [f for f in block_files if f.endswith(".vams") and f not in analog]

    shells, cells, uses = [], [], []
    for f in analog:
        name, ports = _ports(texts[f])
        shells.append("module %s (%s);\n%s\nendmodule\n" % (
            name, ", ".join(p for _, p in ports),
            "\n".join("  %s %s;" % (d, p) for d, p in ports)))
        cells.append('.hdl "../vams/%s"\n.subckt %s_cell %s\nx1 %s %s\n.ends\n' % (
            f, name, " ".join(p for _, p in ports), " ".join(p for _, p in ports), name))
        uses.append("use_spice -cell %s:%s_cell;" % (name, name))

    out = {}
    out["shells.v"] = ("// Port directions of the analog blocks of '%s', for vamos.  Each of these\n"
                       "// is simulated as its SPICE cell (cells.sp), which holds the block's\n"
                       "// Verilog-AMS module from ../vams unchanged.\n`timescale 1fs/1fs\n\n%s"
                       % (n, "\n".join(shells)), 0o644)
    tstep = design.tick / 8.0
    out["cells.sp"] = ("* SPICE cells of the analog blocks of '%s', for vamos\n%s\n"
                       ".temp 27\n.tran %s 1\n.end\n" % (n, "\n".join(cells), num(tstep)), 0o644)
    out["vcsAD.init"] = (
        "// vamos control file for '%s': every analog block runs as its SPICE cell.\n"
        "// To try a transistor twin of a block, point its line at the twin's subckt.\n"
        "choose xa cells.sp -o %s;\n%s\n"
        "d2a hiv=%s lov=0 rf_time=%s node=*;\n"
        "a2d loth=%s hith=%s node=*;\n"
        "// The digital blocks are ideal drivers: a transistor twin's control inputs are\n"
        "// real gates, and the default 500.7 ohm source resistance cannot drive them.\n"
        "map_by_node r=20 node=*;\n"
        % (n, n, "\n".join(uses), num(s.vdd), num(design.t_ctl), num(s.vdd / 2), num(s.vdd / 2)),
        0o644)
    links = "\n".join('ln -sf "../vams/%s" "%s"' % (f, f[:-5] + ".v") for f in structural)
    out["run.sh"] = ("""#!/bin/sh
# Compile and run the link testbench of '%(n)s' on vamos (nvc + VACASK).
# Usage: ./run.sh [+define+PGRIN_NSYM=1000 ...]
# vamos must be on PATH, or VAMOS must name it.
set -e
cd "$(dirname "$0")"
VAMOS=${VAMOS:-vamos}
# vamos takes Verilog names: the structural modules are linked as .v.
%(links)s
"$VAMOS" -vcs-ams -sverilog "$@" \\
    %(files)s \\
    shells.v -top %(n)s_tb
./simv
""" % dict(n=n, links=links,
           files=" ".join(["../vams/" + f for f in digital] + [f[:-5] + ".v" for f in structural])),
        0o755)
    return out
