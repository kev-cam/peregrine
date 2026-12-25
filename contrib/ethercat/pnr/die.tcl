# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
# A first place and route of a die: the controller's logic, two SRAMs, two SERDES macro frames.
#   make pnr   (which is: cd build/pnr && DROUTE_ITERS=64 openroad -exit ../../pnr/die.tcl)
set_thread_count 8
set pdk $::env(PDK_ROOT)/ihp-sg13g2/libs.ref
set lib $pdk/sg13g2_stdcell
set ram RM_IHPSG13_2P_512x8_c2_bm_bist
read_lef $lib/lef/sg13g2_tech.lef
read_lef $lib/lef/sg13g2_stdcell.lef
read_lef $pdk/sg13g2_sram/lef/$ram.lef
read_lef ../d2d/macro/d2d_serdes.lef
read_liberty $lib/lib/sg13g2_stdcell_typ_1p20V_25C.lib
read_liberty $pdk/sg13g2_sram/lib/${ram}_typ_1p20V_25C.lib
read_liberty ../d2d/macro/d2d_serdes.lib
read_verilog die.v
link_design esc_d2d_die
read_sdc ../../pnr/die.sdc
# Resistance and capacitance of the layers for the estimates: the values OpenROAD's own test
# data has for this PDK (test/ihp-sg13g2/setRC.tcl; cap in pF/um, res in kohm/um).
set_layer_rc -layer Metal1 -capacitance 3.49E-05 -resistance 0.135e-03
set_layer_rc -layer Metal2 -capacitance 1.81E-05 -resistance 0.103e-03
set_layer_rc -layer Metal3 -capacitance 2.14962E-04 -resistance 0.103e-03
set_layer_rc -layer Metal4 -capacitance 1.48128E-04 -resistance 0.103e-03
set_layer_rc -layer Metal5 -capacitance 1.54087E-04 -resistance 0.103e-03
set_layer_rc -layer TopMetal1 -capacitance 1.54087E-04 -resistance 0.021e-03
set_layer_rc -layer TopMetal2 -capacitance 1.54087E-04 -resistance 0.0145e-03
set_layer_rc -via Via1 -resistance 2.0E-3
set_layer_rc -via Via2 -resistance 2.0E-3
set_layer_rc -via Via3 -resistance 2.0E-3
set_layer_rc -via Via4 -resistance 2.0E-3
set_layer_rc -via TopVia1 -resistance 0.4E-3
set_layer_rc -via TopVia2 -resistance 0.22E-3
set_wire_rc -signal -layer Metal2
set_wire_rc -clock -layer Metal5

# the pairs go from the macros' pads straight to the bumps: nothing to route
set block [ord::get_db_block]
foreach n {p0_pad_p p0_pad_n p1_pad_p p1_pad_n} {
  set net [$block findNet $n]
  if {$net ne "NULL"} { odb::dbNet_destroy $net }
  set bt [$block findBTerm $n]
  if {$bt ne "NULL"} { odb::dbBTerm_destroy $bt }
}

initialize_floorplan -die_area {0 0 1700 1100} -core_area {30 30 1670 1070} -site CoreSite
foreach {layer xo xp yo yp} {Metal1 0 0.48 0 0.42  Metal2 0 0.48 0 0.42  Metal3 0 0.48 0 0.42
                             Metal4 0 0.48 0 0.42  Metal5 0 0.48 0 0.42
                             TopMetal1 1.64 3.28 1.64 3.28  TopMetal2 2.0 4.0 2.0 4.0} {
  make_tracks $layer -x_offset $xo -x_pitch $xp -y_offset $yo -y_pitch $yp
}
# the link towards the master at the left, its pins to the core; the other at the right; the memory at the top
# the macros by what their names end in: the netlist is flat and its names are escaped
proc macro_named {pattern} {
  foreach inst [[ord::get_db_block] getInsts] {
    if {[[$inst getMaster] isBlock] && [string match $pattern [$inst getName]]} { return [$inst getName] }
  }
  error "no macro like $pattern"
}
set m_s0 [macro_named *g_m0.u_serdes]
set m_s1 [macro_named *g_m1.u_serdes]
set m_r0 [macro_named *0*.u_ram]
set m_r1 [macro_named *1*.u_ram]
puts "macros: $m_s0 | $m_s1 | $m_r0 | $m_r1"
place_macro -macro_name $m_s0 -location {40 420} -orientation MY
place_macro -macro_name $m_s1 -location {1100 420} -orientation R0
place_macro -macro_name $m_r0 -location {580 840} -orientation R0
place_macro -macro_name $m_r1 -location {870 840} -orientation R0
cut_rows -halo_width_x 10 -halo_width_y 10
place_pins -hor_layers Metal3 -ver_layers Metal2

add_global_connection -net VDD -pin_pattern {^VDD$} -power
add_global_connection -net VDD -pin_pattern {^VDD!$}
add_global_connection -net VDD -pin_pattern {^VDDARRAY!$}
add_global_connection -net VSS -pin_pattern {^VSS$} -ground
add_global_connection -net VSS -pin_pattern {^VSS!$}
global_connect
set_voltage_domain -name CORE -power VDD -ground VSS
define_pdn_grid -name grid -voltage_domains CORE
add_pdn_stripe -grid grid -layer Metal1 -width 0.44 -followpins
add_pdn_stripe -grid grid -layer TopMetal1 -width 4.0 -pitch 80 -offset 20
add_pdn_stripe -grid grid -layer TopMetal2 -width 6.0 -pitch 80 -offset 20
add_pdn_connect -grid grid -layers {Metal1 TopMetal1}
add_pdn_connect -grid grid -layers {TopMetal1 TopMetal2}
define_pdn_grid -macro -name serdes -cells d2d_serdes -halo {8 8 8 8}
add_pdn_connect -grid serdes -layers {TopMetal1 TopMetal2}
define_pdn_grid -macro -name sram -cells $ram -halo {8 8 8 8}
add_pdn_connect -grid sram -layers {Metal4 TopMetal1}
add_pdn_connect -grid sram -layers {TopMetal1 TopMetal2}
pdngen
puts "STAGE pdn done"

# spread: the cells are a third of the room the macros leave
global_placement -density 0.40
detailed_placement
puts "STAGE placement done"
report_design_area
estimate_parasitics -placement
# long and heavily loaded nets get their buffers
repair_design
detailed_placement
estimate_parasitics -placement
report_worst_slack -max
report_worst_slack -min

clock_tree_synthesis -buf_list {sg13g2_buf_2 sg13g2_buf_4 sg13g2_buf_8} -root_buf sg13g2_buf_8
set_propagated_clock [all_clocks]
detailed_placement
estimate_parasitics -placement
repair_timing -hold
detailed_placement
puts "STAGE cts done"
report_worst_slack -max
report_worst_slack -min
report_clock_skew

set_routing_layers -signal Metal2-Metal5 -clock Metal2-Metal5
# keep part of every layer's tracks back: the detailed router needs them round the pins
set_global_routing_layer_adjustment Metal2-Metal5 0.35
global_route -congestion_iterations 100 -verbose
estimate_parasitics -global_routing
puts "STAGE global route done"
report_worst_slack -max
report_worst_slack -min
report_tns
report_design_area
report_checks -path_delay max -format summary
report_checks -path_delay max -group_path_count 1 -digits 2 -fields {fanout}
write_def die_groute.def

detailed_route -output_drc die_route_drc.rpt -droute_end_iter $::env(DROUTE_ITERS)
puts "STAGE detailed route done"
write_def die.def
report_worst_slack -max
puts "PNR DONE"
