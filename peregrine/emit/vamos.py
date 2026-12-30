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
    # (the frames' own testbench is logic alone and has its own script)
    digital = [f for f in block_files if f.endswith(".v") and not f.endswith("_net_tb.v")]
    framed = [f for f in digital if re.search(r"_(ftx|frx|conn|net_line)\.v$", f)]
    structural = [f for f in block_files if f.endswith(".vams") and f not in analog]
    conn_tb = [f for f in structural if f.endswith("_conn_tb.vams")]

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
    def script(what, usage, top, digital_files, structural_files, more=""):
        links = "\n".join('ln -sf "../vams/%s" "%s"' % (f, f[:-5] + ".v") for f in structural_files)
        return ("""#!/bin/sh
# Compile and run %(what)s on vamos (nvc + VACASK).
# Usage: %(usage)s
# vamos must be on PATH, or VAMOS must name it.
set -e
cd "$(dirname "$0")"
VAMOS=${VAMOS:-vamos}
# vamos takes Verilog names: the structural modules are linked as .v.
%(links)s
"$VAMOS" -vcs-ams %(more)s-sverilog "$@" \\
    %(files)s \\
    shells.v -top %(top)s
./simv
""" % dict(what=what, usage=usage, links=links, more=more, top=top,
           files=" ".join(["../vams/" + f for f in digital_files] + [f[:-5] + ".v" for f in structural_files])),
                0o755)

    out["run.sh"] = script("the link testbench of '%s'" % n, "./run.sh [+define+PGRIN_NSYM=1000 ...]", n + "_tb",
                           [f for f in digital if f not in framed], [f for f in structural if f not in conn_tb])
    if conn_tb:
        out["run_conn.sh"] = script(
            "the connection's testbench of '%s' (%s_conn_tb: end a's frames\n# through the model's lanes, "
            "end b's back in logic)" % (n, n),
            "./run_conn.sh [+define+PGRIN_ROWS=100 +define+PGRIN_NOISE=20 ...]", n + "_conn_tb",
            digital, [f for f in structural if f != n + "_tb.vams"], more="-ad=vcsAD_conn.init ")
        text = out["run_conn.sh"][0].replace(
            "# vamos must be on PATH, or VAMOS must name it.\n",
            "# vamos must be on PATH, or VAMOS must name it.\n"
            "# The testbench says what came of a run itself, so a run keeps no analog waveform (vamos's\n"
            "# --vamos-no-analog-waves; a vamos without that option refuses it).  PGRIN_WAVES=1 keeps\n"
            "# them in %s.raw: about a gigabyte for each microsecond of the link, %d rows of frames,\n"
            "# so run that where there is room for the rows asked for.\n"
            % (n, max(1, int(round(1e-6 / (design.blocks["frame"]["line"] * design.ui))))))
        text = text.replace('VAMOS=${VAMOS:-vamos}\n',
                            'VAMOS=${VAMOS:-vamos}\nWAVES=--vamos-no-analog-waves\n'
                            'if [ -n "$PGRIN_WAVES" ]; then WAVES=; fi\n')
        text = text.replace('"$VAMOS" -vcs-ams -ad=', '"$VAMOS" -vcs-ams $WAVES -ad=')
        assert "$WAVES -ad=" in text and "WAVES=--vamos" in text
        out["run_conn.sh"] = (text, 0o755)
        # With PGRIN_WAVES=1 the run keeps, of the circuit's own nodes, the two alignment voltages
        # only.  (vamos then still keeps every net between the logic and the circuit whatever is
        # asked: about a gigabyte of waveform for a microsecond of a two-lane link.)
        out["kept_conn.cfg"] = ("probe_waveform_voltage *.vph\nprobe_waveform_voltage *.vgn\n", 0o644)
        out["vcsAD_conn.init"] = (out["vcsAD.init"][0]
                                  .replace("// vamos control file for '%s':" % n,
                                           "// vamos control file for the connection's testbench of '%s' "
                                           "(run_conn.sh): as vcsAD.init,\n// but a run that keeps waveforms "
                                           "(PGRIN_WAVES=1) keeps only those kept_conn.cfg names;" % n)
                                  .replace("choose xa cells.sp -o ", "choose xa cells.sp -c kept_conn.cfg -o "),
                                  0o644)
    if s.frame:
        logic = [f for f in digital if re.search(r"_(ftx|frx|conn|net_line|ser|frm|tree|fix)\.v$", f)]
        out["run_frames.sh"] = ("""#!/bin/sh
# Compile and run the frames' testbench of '%(n)s' (%(n)s_net_tb): two ends of the
# connection and their lanes in logic alone, on Icarus Verilog.
# Usage: ./run_frames.sh [-DPGRIN_ROWS=1000 -DPGRIN_ERR=4294967 ...]
# iverilog and vvp must be on PATH, or IVERILOG and VVP must name them.
set -e
cd "$(dirname "$0")"
"${IVERILOG:-iverilog}" -g2012 "$@" -o frames.vvp -s %(n)s_net_tb \\
    ../vams/%(n)s_net_tb.v %(files)s
"${VVP:-vvp}" frames.vvp
""" % dict(n=n, files=" ".join("../vams/" + f for f in logic)), 0o755)
    return out
