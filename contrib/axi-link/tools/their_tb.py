# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""PULP's own test bench of the serial link (test/tb_axi_slink.sv: their
random AXI manager and subordinate, their comparison of the two ends), made
ready for Verilator and, with --d2d, for the Smart SERDES pair in place of
their physical layer.  The file is read from their checkout and written
into the build directory: it is theirs (Solderpad 0.51) and is not kept here.

    their_tb.py SERIAL_LINK/test/tb_axi_slink.sv OUT.sv [--d2d]

What is changed, and nothing else:
  both      two counters of a fork are made static (Verilator will not have
            a process outlive an automatic variable).
  --d2d     the two dies' clocks: 8 ns and 300 ppm more, where theirs are 50
            and 54 ns (the pair is a serial link with a reference at each
            end: the two may be some thousand ppm apart, not 8%);
            each slink_isolate becomes an axi_d2d, the eighteen wires
            between them one pair.
"""
import re
import sys


def change(text, a, b, count=1):
    if text.count(a) != count:
        raise SystemExit("their test bench is not as this script knows it: %r is there %d times, not %d" % (a, text.count(a), count))
    return text.replace(a, b)


def main(argv):
    d2d = "--d2d" in argv
    src, dst = [a for a in argv if not a.startswith("--")]
    with open(src) as f:
        t = f.read()
    t = change(t, "    automatic int unsigned data_sent = 0;", "    static int unsigned data_sent = 0;")
    t = change(t, "    automatic int unsigned data_received = 0;", "    static int unsigned data_received = 0;")
    if d2d:
        t = change(t, "localparam time         TckSys1         = 50ns;", "localparam time         TckSys1         = 8ns;")
        t = change(t, "localparam time         TckSys2         = 54ns;", "localparam time         TckSys2         = 8.0024ns;")
        t = change(t, "module tb_axi_slink;", "`timescale 1ns/1fs\nmodule tb_axi_slink;\n  wire pad_p, pad_n;      // the pair between the two dies")
        t = change(t, "  slink_isolate #(", "  axi_d2d #(", 2)
        # the parameters axi_d2d does not have are the ones it has defaults for; the ports of the wires go
        for k, other in (("1", "2"), ("2", "1")):
            t, n = re.subn(r"      \.ddr_rcv_clk_i  \( ddr_rcv_clk_%s   \),\n      \.ddr_rcv_clk_o  \( ddr_rcv_clk_%s   \),\n"
                           r"      \.ddr_i          \( ddr_[io]           \),\n      \.ddr_o          \( ddr_[io]           \)\n"
                           % (other, k),
                           "      .pad_p          ( pad_p           ),\n      .pad_n          ( pad_n           ),\n"
                           "      .link_o         (                 ),\n      .lost_o         (                 )\n", t)
            if n != 1:
                raise SystemExit("their test bench is not as this script knows it: the wires of die %s" % k)
    with open(dst, "w") as f:
        f.write(t)


if __name__ == "__main__":
    main(sys.argv[1:])
