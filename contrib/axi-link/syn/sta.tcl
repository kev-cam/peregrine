# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
#
# Timing of a synthesised link end at 125 MHz, before placement (no wires, no buffers but abc's):
#   TOP=top_pulp|top_d2d STA_LIB=sg13g2_stdcell_typ_1p20V_25C.lib sta -no_init -exit syn/sta.tcl
# What is timed is register to register on the die's clock, the configuration clock and the
# clock the data comes in on.  PULP's divided clocks are made by flip-flops inside its physical
# layer and are not followed here: its own doc/constraints.md says how a real flow has to.
set top $::env(TOP)
read_liberty $::env(PDK_ROOT)/ihp-sg13g2/libs.ref/sg13g2_stdcell/lib/$::env(STA_LIB)
read_verilog build/syn/$top.syn.v
link_design $top
create_clock -name clk -period 8 [get_ports clk_i]
create_clock -name reg -period 200 [get_ports clk_reg_i]
if {$top eq "top_pulp"} {
    create_clock -name rcv -period 32 [get_ports ddr_rcv_clk_i]
} else {
    create_clock -name rcv -period 8 [get_ports m_rx_clk_i]
}
set_clock_groups -asynchronous -group clk -group reg -group rcv
report_worst_slack -max
report_checks -path_delay max -group_path_count 1 -format summary
report_checks -path_delay max -path_group clk -digits 2 -fields {fanout}
