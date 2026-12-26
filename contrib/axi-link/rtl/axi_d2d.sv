// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
//
// AXI4 between two dies over one pair: PULP's serial link above the physical
// layer, on the Smart SERDES die-to-die macro below it.
//
// What is PULP's (github.com/pulp-platform/serial_link, Solderpad 0.51, fetched
// when this is built and not part of this repository): the configuration
// registers (slink_reg), the protocol and data link layers with their credits
// (slink_serializer, which they offer for "a different physical backend"),
// and round them what their own top has (slink_isolate): the clock gate, the
// reset from a register, the AXI isolation.  The ports are slink_isolate's,
// with the pair in place of its eighteen wires.
//
// What is ours: d2d_pkt, which carries the serializer's 16-bit packets in
// the macro's 32-bit words, and the macro (d2d_serdes; pgrin writes its
// views).  The macro's reference is the die's clock, ungated: the pair runs
// at 32 times it whether or not the layers above are clocked, and the
// handshakes with them count only in cycles their clock has.
//
// axi_d2d_core is all of it but the macro, with the macro's signals as ports: it is what
// synthesis is given.  axi_d2d is the core and the macro, with the pair as its pins.
`include "axi/typedef.svh"
module axi_d2d_core
  import slink_reg_pkg::*;
#(
  parameter int  NumCredits = 8,
  parameter int  RetrainLog2 = 20,    // a training burst every 2^RetrainLog2 cycles (d2d_pkt)
  parameter type axi_req_t  = logic,
  parameter type axi_rsp_t  = logic,
  parameter type aw_chan_t  = logic,
  parameter type ar_chan_t  = logic,
  parameter type r_chan_t   = logic,
  parameter type w_chan_t   = logic,
  parameter type b_chan_t   = logic,
  parameter type apb_req_t  = logic,
  parameter type apb_rsp_t  = logic,
  parameter type apb_addr_t = logic [31:0],
  parameter type apb_data_t = logic [31:0],
  parameter type apb_strb_t = logic [3:0]
) (
  input  logic      clk_i,
  input  logic      rst_ni,
  input  logic      clk_reg_i,
  input  logic      rst_reg_ni,
  input  logic      testmode_i,
  input  axi_req_t  axi_in_req_i,
  output axi_rsp_t  axi_in_rsp_o,
  output axi_req_t  axi_out_req_o,
  input  axi_rsp_t  axi_out_rsp_i,
  input  apb_req_t  apb_req_i,
  output apb_rsp_t  apb_rsp_o,
  // the macro: its reference is clk_i
  output logic        m_rst_no,
  output logic [31:0] m_tx_data_o,
  input  logic [31:0] m_rx_data_i,
  input  logic        m_rx_clk_i,
  input  logic        m_lock_i,
  output logic        m_train_req_o,
  input  logic        m_train_busy_i,
  output logic      link_o,       // the pair is up
  output logic      lost_o        // a packet was lost on it since reset
);
  // the serializer's packet is what its own physical layer takes in a cycle: 16 bits
  localparam int unsigned PktBits = NumLanes * (1 + EnDdr);
  if (NumChannels != 1 || PktBits != 16) begin : gen_config_check
    $fatal(1, "axi_d2d carries one channel of 16-bit packets (serial_link's registers as it ships them)");
  end

  logic clk_ena, reset_n, clk_sl, rst_sl_n;
  logic [1:0] isolated, isolate;
  axi_req_t axi_in_req, axi_out_req;
  axi_rsp_t axi_in_rsp, axi_out_rsp;
  apb_req_t apb_req;
  apb_rsp_t apb_rsp;
  slink_reg__out_t reg2hw;
  slink_reg__in_t  hw2reg;

  tc_clk_gating i_clk_gating (.clk_i, .en_i(clk_ena), .test_en_i(testmode_i), .clk_o(clk_sl));
  tc_clk_mux2   i_reset_mux  (.clk0_i(reset_n), .clk1_i(rst_ni), .clk_sel_i(testmode_i), .clk_o(rst_sl_n));

  axi_isolate #(
    .TerminateTransaction ( 0 ), .AtopSupport ( 1 ),
    .AxiIdWidth   ( $bits(axi_in_req_i.aw.id)   ), .AxiAddrWidth ( $bits(axi_in_req_i.aw.addr) ),
    .AxiDataWidth ( $bits(axi_in_req_i.w.data)  ), .AxiUserWidth ( $bits(axi_in_req_i.aw.user) ),
    .axi_req_t ( axi_req_t ), .axi_resp_t ( axi_rsp_t )
  ) i_in_isolate (
    .clk_i, .rst_ni, .slv_req_i(axi_in_req_i), .slv_resp_o(axi_in_rsp_o), .mst_req_o(axi_in_req), .mst_resp_i(axi_in_rsp),
    .isolate_i(isolate[0]), .isolated_o(isolated[0])
  );
  axi_isolate #(
    .TerminateTransaction ( 0 ), .AtopSupport ( 1 ),
    .AxiIdWidth   ( $bits(axi_in_req_i.aw.id)   ), .AxiAddrWidth ( $bits(axi_in_req_i.aw.addr) ),
    .AxiDataWidth ( $bits(axi_in_req_i.w.data)  ), .AxiUserWidth ( $bits(axi_in_req_i.aw.user) ),
    .axi_req_t ( axi_req_t ), .axi_resp_t ( axi_rsp_t )
  ) i_out_isolate (
    .clk_i, .rst_ni, .slv_req_i(axi_out_req), .slv_resp_o(axi_out_rsp), .mst_req_o(axi_out_req_o), .mst_resp_i(axi_out_rsp_i),
    .isolate_i(isolate[1]), .isolated_o(isolated[1])
  );

  apb_cdc #(
    .LogDepth ( 1 ), .req_t ( apb_req_t ), .resp_t ( apb_rsp_t ),
    .addr_t ( apb_addr_t ), .data_t ( apb_data_t ), .strb_t ( apb_strb_t )
  ) i_cdc_cfg (
    .src_pclk_i(clk_reg_i), .src_preset_ni(rst_reg_ni), .src_req_i(apb_req_i), .src_resp_o(apb_rsp_o),
    .dst_pclk_i(clk_i), .dst_preset_ni(rst_ni), .dst_req_o(apb_req), .dst_resp_i(apb_rsp)
  );

  slink_reg i_reg (
    .clk(clk_i), .arst_n(rst_ni),
    .s_apb_psel(apb_req.psel), .s_apb_penable(apb_req.penable), .s_apb_pwrite(apb_req.pwrite), .s_apb_pprot(apb_req.pprot),
    .s_apb_paddr(apb_req.paddr[slink_reg_pkg::SLINK_REG_MIN_ADDR_WIDTH-1:0]), .s_apb_pwdata(apb_req.pwdata),
    .s_apb_pstrb(apb_req.pstrb), .s_apb_pready(apb_rsp.pready), .s_apb_prdata(apb_rsp.prdata),
    .s_apb_pslverr(apb_rsp.pslverr),
    .hwif_in(hw2reg), .hwif_out(reg2hw)
  );

  logic [0:0][PktBits-1:0] pkt_out, pkt_in;
  logic [0:0]              pkt_out_valid, pkt_out_ready, pkt_in_valid, pkt_in_ready;

  slink_serializer #(
    .NumCredits ( NumCredits ), .NumChannels ( NumChannels ), .NumLanes ( NumLanes ), .EnDdr ( EnDdr ),
    .Log2MaxClkDiv ( Log2MaxClkDiv ), .Log2RawModeTXFifoDepth ( Log2RawModeTXFifoDepth ), .EnChAlloc ( EnChAlloc ),
    .axi_req_t ( axi_req_t ), .axi_rsp_t ( axi_rsp_t ), .aw_chan_t ( aw_chan_t ), .ar_chan_t ( ar_chan_t ),
    .r_chan_t ( r_chan_t ), .w_chan_t ( w_chan_t ), .b_chan_t ( b_chan_t ),
    .hwif_in_t ( slink_reg__in_t ), .hwif_out_t ( slink_reg__out_t )
  ) i_serializer (
    .clk_i, .rst_ni, .clk_sl_i(clk_sl), .rst_sl_ni(rst_sl_n),
    .axi_in_req_i(axi_in_req), .axi_in_rsp_o(axi_in_rsp), .axi_out_req_o(axi_out_req), .axi_out_rsp_i(axi_out_rsp),
    .hwif_out_i(reg2hw), .hwif_in_o(hw2reg),
    .phy_data_out_o(pkt_out), .phy_data_out_valid_o(pkt_out_valid), .phy_data_out_ready_i(pkt_out_ready),
    .phy_data_in_i(pkt_in), .phy_data_in_valid_i(pkt_in_valid), .phy_data_in_ready_o(pkt_in_ready),
    .tx_phy_clk_div_o(), .tx_phy_clk_shift_start_o(), .tx_phy_clk_shift_end_o(),      // no clock goes with the data here
    .isolated_i(isolated), .isolate_o(isolate), .clk_ena_o(clk_ena), .reset_no(reset_n)
  );

  // the packets on the macro's words
  assign m_rst_no = rst_sl_n;
  d2d_pkt #(.RETRAIN_LOG2(RetrainLog2)) i_pkt (
    .clk(clk_i), .rst_n(rst_sl_n),
    .tx_data(pkt_out[0]), .tx_valid(pkt_out_valid[0] & clk_ena), .tx_ready(pkt_out_ready[0]),
    .rx_data(pkt_in[0]), .rx_valid(pkt_in_valid[0]), .rx_ready(pkt_in_ready[0] & clk_ena),
    .link(link_o), .rx_lost(lost_o),
    .m_tx_data(m_tx_data_o), .m_rx_data(m_rx_data_i), .m_rx_clk(m_rx_clk_i), .m_lock(m_lock_i),
    .m_train_req(m_train_req_o), .m_train_busy(m_train_busy_i), .state(), .burst()
  );
endmodule

module axi_d2d #(
  parameter int  NumCredits = 8,
  parameter int  RetrainLog2 = 20,
  parameter type axi_req_t  = logic,
  parameter type axi_rsp_t  = logic,
  parameter type aw_chan_t  = logic,
  parameter type ar_chan_t  = logic,
  parameter type r_chan_t   = logic,
  parameter type w_chan_t   = logic,
  parameter type b_chan_t   = logic,
  parameter type apb_req_t  = logic,
  parameter type apb_rsp_t  = logic,
  parameter type apb_addr_t = logic [31:0],
  parameter type apb_data_t = logic [31:0],
  parameter type apb_strb_t = logic [3:0]
) (
  input  logic      clk_i,
  input  logic      rst_ni,
  input  logic      clk_reg_i,
  input  logic      rst_reg_ni,
  input  logic      testmode_i,
  input  axi_req_t  axi_in_req_i,
  output axi_rsp_t  axi_in_rsp_o,
  output axi_req_t  axi_out_req_o,
  input  axi_rsp_t  axi_out_rsp_i,
  input  apb_req_t  apb_req_i,
  output apb_rsp_t  apb_rsp_o,
  inout  wire       pad_p,
  inout  wire       pad_n,
  output logic      link_o,
  output logic      lost_o
);
  logic [31:0] m_tx, m_rx;
  logic        m_rst_n, m_rx_clk, m_lock, m_train_req, m_train_busy;
  axi_d2d_core #(
    .NumCredits ( NumCredits ), .RetrainLog2 ( RetrainLog2 ),
    .axi_req_t ( axi_req_t ), .axi_rsp_t ( axi_rsp_t ), .aw_chan_t ( aw_chan_t ), .ar_chan_t ( ar_chan_t ),
    .r_chan_t ( r_chan_t ), .w_chan_t ( w_chan_t ), .b_chan_t ( b_chan_t ),
    .apb_req_t ( apb_req_t ), .apb_rsp_t ( apb_rsp_t ),
    .apb_addr_t ( apb_addr_t ), .apb_data_t ( apb_data_t ), .apb_strb_t ( apb_strb_t )
  ) i_core (
    .clk_i, .rst_ni, .clk_reg_i, .rst_reg_ni, .testmode_i,
    .axi_in_req_i, .axi_in_rsp_o, .axi_out_req_o, .axi_out_rsp_i, .apb_req_i, .apb_rsp_o,
    .m_rst_no(m_rst_n), .m_tx_data_o(m_tx), .m_rx_data_i(m_rx), .m_rx_clk_i(m_rx_clk), .m_lock_i(m_lock),
    .m_train_req_o(m_train_req), .m_train_busy_i(m_train_busy), .link_o, .lost_o
  );
  d2d_serdes i_serdes (
    .ref_clk(clk_i), .rst_n(m_rst_n), .tx_data(m_tx), .rx_data(m_rx), .rx_clk(m_rx_clk), .lock(m_lock),
    .train_req(m_train_req), .train_busy(m_train_busy), .pad_p, .pad_n
  );
endmodule
