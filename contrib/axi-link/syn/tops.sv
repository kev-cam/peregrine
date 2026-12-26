// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
//
// One die's end of each link with the AXI4 and APB types the test bench has (32-bit
// addresses, 64-bit data, 3-bit identifiers), for synthesis: top_pulp is PULP's serial
// link as it ships (one channel of eight wires and a clock each way); top_d2d is the
// same layers on the Smart SERDES pair, all of it but the macro (axi_d2d_core).
`include "axi/typedef.svh"
`include "apb/typedef.svh"

package link_types_pkg;
  typedef logic [2:0]  axi_id_t;
  typedef logic [31:0] axi_addr_t;
  typedef logic [63:0] axi_data_t;
  typedef logic [7:0]  axi_strb_t;
  typedef logic [0:0]  axi_user_t;
  `AXI_TYPEDEF_ALL(axi, axi_addr_t, axi_id_t, axi_data_t, axi_strb_t, axi_user_t)
  typedef logic [31:0] cfg_addr_t;
  typedef logic [31:0] cfg_data_t;
  typedef logic [3:0]  cfg_strb_t;
  `APB_TYPEDEF_ALL(apb, cfg_addr_t, cfg_data_t, cfg_strb_t)
endpackage

module top_pulp
  import link_types_pkg::*;
(
  input  logic clk_i, rst_ni, clk_reg_i, rst_reg_ni, testmode_i,
  input  axi_req_t  axi_in_req_i,  output axi_resp_t axi_in_rsp_o,
  output axi_req_t  axi_out_req_o, input  axi_resp_t axi_out_rsp_i,
  input  apb_req_t  apb_req_i,     output apb_resp_t apb_rsp_o,
  input  logic       ddr_rcv_clk_i, output logic       ddr_rcv_clk_o,
  input  logic [7:0] ddr_i,         output logic [7:0] ddr_o
);
  slink_isolate #(
    .axi_req_t ( axi_req_t ), .axi_rsp_t ( axi_resp_t ), .aw_chan_t ( axi_aw_chan_t ), .w_chan_t ( axi_w_chan_t ),
    .b_chan_t ( axi_b_chan_t ), .ar_chan_t ( axi_ar_chan_t ), .r_chan_t ( axi_r_chan_t ),
    .apb_req_t ( apb_req_t ), .apb_rsp_t ( apb_resp_t ),
    .apb_addr_t ( cfg_addr_t ), .apb_data_t ( cfg_data_t ), .apb_strb_t ( cfg_strb_t )
  ) i_link (.*);
endmodule

module top_d2d
  import link_types_pkg::*;
(
  input  logic clk_i, rst_ni, clk_reg_i, rst_reg_ni, testmode_i,
  input  axi_req_t  axi_in_req_i,  output axi_resp_t axi_in_rsp_o,
  output axi_req_t  axi_out_req_o, input  axi_resp_t axi_out_rsp_i,
  input  apb_req_t  apb_req_i,     output apb_resp_t apb_rsp_o,
  // the macro, which is not in what is synthesised
  output logic        m_rst_no,
  output logic [31:0] m_tx_data_o,
  input  logic [31:0] m_rx_data_i,
  input  logic        m_rx_clk_i, m_lock_i, m_train_busy_i,
  output logic        m_train_req_o,
  output logic link_o, lost_o
);
  axi_d2d_core #(
    .axi_req_t ( axi_req_t ), .axi_rsp_t ( axi_resp_t ), .aw_chan_t ( axi_aw_chan_t ), .w_chan_t ( axi_w_chan_t ),
    .b_chan_t ( axi_b_chan_t ), .ar_chan_t ( axi_ar_chan_t ), .r_chan_t ( axi_r_chan_t ),
    .apb_req_t ( apb_req_t ), .apb_rsp_t ( apb_resp_t )
  ) i_link (.*);
endmodule
