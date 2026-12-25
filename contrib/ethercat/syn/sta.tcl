# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
# Timing of the synthesised controller at 25 MHz, before placement: no wires.
#   STA_LIB=sg13g2_stdcell_typ_1p20V_25C.lib sta -no_init -exit syn/sta.tcl
set corner $::env(STA_LIB)
read_liberty $::env(PDK_ROOT)/ihp-sg13g2/libs.ref/sg13g2_stdcell/lib/$corner
read_verilog build/syn/esc_top.syn.v
link_design esc_top
create_clock -name clk -period 40 [get_ports clk]
create_clock -name rx0 -period 40 [get_ports {rx_clk[0]}]
create_clock -name rx1 -period 40 [get_ports {rx_clk[1]}]
set_clock_groups -asynchronous -group clk -group rx0 -group rx1
set_input_delay 10 -clock clk [get_ports {pdi_* app_* ee_sda_i ee_size}]
set_output_delay 10 -clock clk [get_ports {tx_en* txd* pdi_ack pdi_rdata* pdi_err pdi_irq ee_scl ee_sda_oe al_* sm_wr_evt* wd_pd_ok frame_soon}]
set_input_delay 20 -clock rx0 [get_ports {rx_dv[0] rx_er[0] rxd[0] rxd[1] rxd[2] rxd[3]}]
set_input_delay 20 -clock rx1 [get_ports {rx_dv[1] rx_er[1] rxd[4] rxd[5] rxd[6] rxd[7]}]
report_worst_slack -max
report_worst_slack -min
report_checks -path_delay max -path_group clk -format full -digits 2
