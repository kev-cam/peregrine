# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
#
# A synthesised link end placed, its long and heavy nets buffered, and timed with wires
# estimated from where the cells are: the same for both links and for either corner.
#   cd build/place && TOP=top_pulp|top_d2d CORNER=typ_1p20V_25C|slow_1p08V_125C openroad -exit ../../syn/place.tcl
# No clock tree and no routing: the clocks are ideal.  Register to register, by clock:
# clk the die's (8 ns), rcv the one the data comes in on (PULP's forwarded clock at a quarter
# of the die's, 32 ns; the pair's recovered clock, 8 ns), reg the configuration's (200 ns).
set top $::env(TOP)
set corner $::env(CORNER)
set lib $::env(PDK_ROOT)/ihp-sg13g2/libs.ref/sg13g2_stdcell
read_lef $lib/lef/sg13g2_tech.lef
read_lef $lib/lef/sg13g2_stdcell.lef
read_liberty $lib/lib/sg13g2_stdcell_$corner.lib
read_verilog ../syn/$top.syn.v
link_design $top
create_clock -name clk -period 8 [get_ports clk_i]
create_clock -name reg -period 200 [get_ports clk_reg_i]
if {$top eq "top_pulp"} {
    create_clock -name rcv -period 32 [get_ports ddr_rcv_clk_i]
} else {
    create_clock -name rcv -period 8 [get_ports m_rx_clk_i]
}
set_clock_groups -asynchronous -group clk -group reg -group rcv
# the layers' resistance and capacitance: the values OpenROAD's own test data has for this PDK
set_layer_rc -layer Metal1 -capacitance 3.49E-05 -resistance 0.135e-03
set_layer_rc -layer Metal2 -capacitance 1.81E-05 -resistance 0.103e-03
set_layer_rc -layer Metal3 -capacitance 2.14962E-04 -resistance 0.103e-03
set_layer_rc -layer Metal4 -capacitance 1.48128E-04 -resistance 0.103e-03
set_layer_rc -layer Metal5 -capacitance 1.54087E-04 -resistance 0.103e-03
set_wire_rc -signal -layer Metal2
set_wire_rc -clock -layer Metal5
initialize_floorplan -utilization 40 -aspect_ratio 1.0 -core_space 10 -site CoreSite
foreach {layer xo xp yo yp} {Metal1 0 0.48 0 0.42  Metal2 0 0.48 0 0.42  Metal3 0 0.48 0 0.42
                             Metal4 0 0.48 0 0.42  Metal5 0 0.48 0 0.42} {
  make_tracks $layer -x_offset $xo -x_pitch $xp -y_offset $yo -y_pitch $yp
}
place_pins -hor_layers Metal3 -ver_layers Metal2
global_placement -density 0.5
detailed_placement
estimate_parasitics -placement
repair_design
detailed_placement
estimate_parasitics -placement
repair_timing -setup
detailed_placement
estimate_parasitics -placement
puts "PLACED $top $corner"
report_design_area
report_worst_slack -max
report_checks -path_delay max -group_path_count 1 -format summary
