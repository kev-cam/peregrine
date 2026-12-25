# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
create_clock -name clk -period 40 [get_ports clk]
create_clock -name rx0 -period 40 [get_pins {*g_m0.u_serdes/rx_clk}]
create_clock -name rx1 -period 40 [get_pins {*g_m1.u_serdes/rx_clk}]
set_clock_groups -asynchronous -group clk -group rx0 -group rx1
set ins [list]
foreach p [all_inputs] { if {[get_name $p] ne "clk"} { lappend ins $p } }
set_input_delay 10 -clock clk $ins
set_output_delay 10 -clock clk [all_outputs]
