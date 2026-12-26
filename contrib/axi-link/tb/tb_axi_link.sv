// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
//
// Two dies and an AXI4 link between them, either PULP's serial link on its own wires
// (eight data wires and a clock each way) or, with D2D defined, the same layers on the
// Smart SERDES pair (axi_d2d).  The same traffic goes into both ends of either, and
// PULP's axi_chan_compare checks every beat of every channel that comes out of the
// other end against what went in.
//
//   +N_WR=n +N_RD=n   write and read bursts from each end (default 20)
//   +STALL=0|1        valids and readys at random (1, the default) or held
//   +TCK1=ns +TCK2=ns the two dies' clock periods
//   +HIT=ns           at that time one bit on the wires is wrong for a cycle: a data wire of
//                     PULP's link, a bit of a word the pair's receiver hands over
//   +DIV=n            PULP's link only: system clocks to a cycle of its forwarded clock (8 as it
//                     comes; 4 is the least its constraints allow with both edges used)
`timescale 1ns/1fs
`ifndef RETRAIN_LOG2
`define RETRAIN_LOG2 10     // a training burst every 1024 cycles, so that a test has many
`endif
module tb_axi_link;
  import slink_reg_pkg::*;
  `include "axi/typedef.svh"
  `include "apb/typedef.svh"
  `include "slink_addrmap.svh"

  localparam int unsigned AxiIdWidth = 3, AxiAddrWidth = 32, AxiDataWidth = 64, AxiUserWidth = 1;
  typedef logic [AxiIdWidth-1:0]     axi_id_t;
  typedef logic [AxiAddrWidth-1:0]   axi_addr_t;
  typedef logic [AxiDataWidth-1:0]   axi_data_t;
  typedef logic [AxiDataWidth/8-1:0] axi_strb_t;
  typedef logic [AxiUserWidth-1:0]   axi_user_t;
  `AXI_TYPEDEF_ALL(axi, axi_addr_t, axi_id_t, axi_data_t, axi_strb_t, axi_user_t)
  typedef logic [31:0] cfg_addr_t;
  typedef logic [31:0] cfg_data_t;
  typedef logic [3:0]  cfg_strb_t;
  `APB_TYPEDEF_ALL(apb, cfg_addr_t, cfg_data_t, cfg_strb_t)

  real tck [2];
  int unsigned n_wr = 20, n_rd = 20, stall = 1, div = 0;
  real hit = 0.0;
  logic flip = 0;
  logic [1:0] clk, rst_n, go, done;
  logic clk_reg, rst_reg_n;
  axi_req_t  [1:0] in_req, out_req;
  axi_resp_t [1:0] in_rsp, out_rsp;
  apb_req_t  [1:0] apb_req;
  apb_resp_t [1:0] apb_rsp;
  longint unsigned bits [2];

  initial begin
`ifdef D2D
    tck[0] = 8.0; tck[1] = 8.0 * 1.0003;        // 125 MHz, the two references 300 ppm apart
`else
    tck[0] = 8.0; tck[1] = 8.64;                // PULP's test has its two dies 8% apart
`endif
    void'($value$plusargs("TCK1=%f", tck[0])); void'($value$plusargs("TCK2=%f", tck[1]));
    void'($value$plusargs("N_WR=%d", n_wr)); void'($value$plusargs("N_RD=%d", n_rd));
    void'($value$plusargs("STALL=%d", stall)); void'($value$plusargs("DIV=%d", div));
    void'($value$plusargs("HIT=%f", hit));
    clk = '0; clk_reg = 0; rst_n = '0; rst_reg_n = 0; go = '0; apb_req = '0;
    repeat (4) @(posedge clk_reg);
    rst_n = '1; rst_reg_n = 1;
  end
  always #(tck[0] / 2.0) clk[0] = ~clk[0];
  always #(tck[1] / 2.0) clk[1] = ~clk[1];
  always #100 clk_reg = ~clk_reg;

  // ------------------------------------------------------------------ the two dies
`ifdef D2D
  wire pad_p, pad_n;
  logic [1:0] link, lost;
  for (genvar i = 0; i < 2; i++) begin : gen_die
    axi_d2d #(
      .RetrainLog2 ( `RETRAIN_LOG2 ),
      .axi_req_t ( axi_req_t ), .axi_rsp_t ( axi_resp_t ), .aw_chan_t ( axi_aw_chan_t ), .w_chan_t ( axi_w_chan_t ),
      .b_chan_t ( axi_b_chan_t ), .ar_chan_t ( axi_ar_chan_t ), .r_chan_t ( axi_r_chan_t ),
      .apb_req_t ( apb_req_t ), .apb_rsp_t ( apb_resp_t )
    ) i_die (
      .clk_i(clk[i]), .rst_ni(rst_n[i]), .clk_reg_i(clk_reg), .rst_reg_ni(rst_reg_n), .testmode_i(1'b0),
      .axi_in_req_i(in_req[i]), .axi_in_rsp_o(in_rsp[i]), .axi_out_req_o(out_req[i]), .axi_out_rsp_i(out_rsp[i]),
      .apb_req_i(apb_req[i]), .apb_rsp_o(apb_rsp[i]), .pad_p, .pad_n, .link_o(link[i]), .lost_o(lost[i])
    );
  end
  localparam int unsigned Wires = 2;
  for (genvar i = 0; i < 2; i++) begin : gen_say
    always @(posedge lost[i]) $display("[%0t] die %0d's physical layer: a packet was lost", $time, i);
  end
  // a wrong bit: in the word the first die's macro hands its receiver, for one word
  always @(posedge flip) begin
    @(negedge gen_die[0].i_die.m_rx_clk);
    force gen_die[0].i_die.m_rx[5] = ~gen_die[0].i_die.m_rx[5];
    @(negedge gen_die[0].i_die.m_rx_clk);
    release gen_die[0].i_die.m_rx[5];
  end
`else
  wire [NumChannels-1:0] fwd_clk [2];
  wire [NumChannels*NumLanes-1:0] lanes [2];
  for (genvar i = 0; i < 2; i++) begin : gen_die
    slink_isolate #(
      .axi_req_t ( axi_req_t ), .axi_rsp_t ( axi_resp_t ), .aw_chan_t ( axi_aw_chan_t ), .w_chan_t ( axi_w_chan_t ),
      .b_chan_t ( axi_b_chan_t ), .ar_chan_t ( axi_ar_chan_t ), .r_chan_t ( axi_r_chan_t ),
      .apb_req_t ( apb_req_t ), .apb_rsp_t ( apb_resp_t ),
      .apb_addr_t ( cfg_addr_t ), .apb_data_t ( cfg_data_t ), .apb_strb_t ( cfg_strb_t )
    ) i_die (
      .clk_i(clk[i]), .rst_ni(rst_n[i]), .clk_reg_i(clk_reg), .rst_reg_ni(rst_reg_n), .testmode_i(1'b0),
      .axi_in_req_i(in_req[i]), .axi_in_rsp_o(in_rsp[i]), .axi_out_req_o(out_req[i]), .axi_out_rsp_i(out_rsp[i]),
      .apb_req_i(apb_req[i]), .apb_rsp_o(apb_rsp[i]),
      .ddr_rcv_clk_i(fwd_clk[1-i]), .ddr_rcv_clk_o(fwd_clk[i]), .ddr_i(lanes_at[i]), .ddr_o(lanes[i])
    );
  end
  // a wrong bit: on a data wire into the first die, for a cycle of the system clock
  wire [NumChannels*NumLanes-1:0] lanes_at [2];
  logic hit_now = 0;
  assign lanes_at[0] = lanes[1] ^ {{(NumChannels*NumLanes-1){1'b0}}, hit_now};
  assign lanes_at[1] = lanes[0];
  always @(posedge flip) begin
    @(posedge clk[1]); hit_now = 1;
    repeat (16) @(posedge clk[1]);            // long enough for an edge of the forwarded clock to come
    hit_now = 0;
  end
  localparam int unsigned Wires = 2 * NumChannels * (NumLanes + 1);
`endif

  // ------------------------------------------------------------------ traffic and checks
  for (genvar i = 0; i < 2; i++) begin : gen_traffic
    axi_traffic_mgr #(.req_t(axi_req_t), .rsp_t(axi_resp_t)) i_mgr (
      .clk_i(clk[i]), .rst_ni(rst_n[i]), .go_i(go[i]), .stall_i(stall != 0), .n_wr_i(n_wr), .n_rd_i(n_rd),
      .req_o(in_req[i]), .rsp_i(in_rsp[i]), .done_o(done[i]), .bits_o(bits[i])
    );
    axi_traffic_sub #(.req_t(axi_req_t), .rsp_t(axi_resp_t), .IdWidth(AxiIdWidth)) i_sub (
      .clk_i(clk[i]), .rst_ni(rst_n[i]), .stall_i(stall != 0), .req_i(out_req[i]), .rsp_o(out_rsp[i])
    );
    // what goes into this die comes out of the other
    axi_chan_compare #(
      .aw_chan_t(axi_aw_chan_t), .w_chan_t(axi_w_chan_t), .b_chan_t(axi_b_chan_t), .ar_chan_t(axi_ar_chan_t),
      .r_chan_t(axi_r_chan_t), .req_t(axi_req_t), .resp_t(axi_resp_t)
    ) i_compare (
      .clk_a_i(clk[i]), .clk_b_i(clk[1-i]),
      .axi_a_req(in_req[i]), .axi_a_res(in_rsp[i]), .axi_b_req(out_req[1-i]), .axi_b_res(out_rsp[1-i])
    );
  end

  // ------------------------------------------------------------------ the run
  task automatic cfg(input int die, input logic write, input cfg_addr_t addr, input cfg_data_t wdata, output cfg_data_t rdata);
    @(posedge clk_reg);
    apb_req[die] <= '0; apb_req[die].psel <= 1'b1; apb_req[die].pwrite <= write; apb_req[die].paddr <= addr;
    apb_req[die].pwdata <= wdata; apb_req[die].pstrb <= '1;
    @(posedge clk_reg);
    apb_req[die].penable <= 1'b1;
    do @(posedge clk_reg); while (!apb_rsp[die].pready);
    rdata = apb_rsp[die].prdata;
    if (apb_rsp[die].pslverr) $fatal(1, "the configuration register at %0h refused", addr);
    apb_req[die] <= '0;
  endtask

  task automatic start(input int die);
    cfg_data_t d;
    // PULP's sequence: the link's reset, its clock, then the AXI ports
    cfg(die, 1'b1, `SLINK_REG_CTRL_BASE_ADDR, 32'h300, d);
    cfg(die, 1'b1, `SLINK_REG_CTRL_BASE_ADDR, 32'h302, d);
    cfg(die, 1'b1, `SLINK_REG_CTRL_BASE_ADDR, 32'h303, d);
`ifndef D2D
    if (div != 0) begin
      // the forwarded clock: its period, and its edges a quarter and three quarters into it
      cfg(die, 1'b1, `SLINK_REG_TX_PHY_CLK_DIV_BASE_ADDR(0), div, d);
      cfg(die, 1'b1, `SLINK_REG_TX_PHY_CLK_START_BASE_ADDR(0), div / 4, d);
      cfg(die, 1'b1, `SLINK_REG_TX_PHY_CLK_END_BASE_ADDR(0), 3 * div / 4, d);
    end
`endif
    repeat (50) @(posedge clk_reg);
    cfg(die, 1'b1, `SLINK_REG_CTRL_BASE_ADDR, 32'h03, d);
    do cfg(die, 1'b0, `SLINK_REG_ISOLATED_BASE_ADDR, '0, d); while (d != 0);
  endtask

  initial if (1) begin
    wait (go == '1);
    if (hit > 0.0) begin #(hit); flip = 1; $display("[%0t] a wrong bit on the wires", $time); end
  end

  realtime t0, t1;
  initial begin
    @(posedge rst_reg_n);
    fork start(0); start(1); join
`ifdef D2D
    wait (link == 2'b11);
    $display("[%0t] the pair is up at both ends", $time);
`endif
    @(posedge clk[0]); go <= '1; t0 = $realtime;
    wait (done == 2'b11);
    t1 = $realtime;
    repeat (200) @(posedge clk[0]);
`ifdef D2D
    if (lost != 2'b00 || link != 2'b11) $fatal(1, "the pair lost a packet or went down (lost %b, link %b)", lost, link);
`endif
    $display("RESULT wires %0d bursts %0d payload_bits %0d %0d ns %0.1f mbit_per_s %0.1f per_wire %0.2f",
             Wires, 2 * (n_wr + n_rd), bits[0], bits[1], t1 - t0,
             real'(bits[0] + bits[1]) * 1000.0 / (t1 - t0), real'(bits[0] + bits[1]) * 1000.0 / (t1 - t0) / Wires);
    $display("PASS");
    $finish;
  end

  // nothing crossing for 100 000 cycles, once the traffic has begun, is the end
  longint unsigned seen = 0;
  int unsigned idle = 0;
  always @(posedge clk[0]) if (go == '1 && done != 2'b11) begin
    if (bits[0] + bits[1] != seen) begin seen <= bits[0] + bits[1]; idle <= 0; end
    else idle <= idle + 1;
    if (idle == 100000) $fatal(1, "the traffic has stopped: nothing has crossed for 100 000 cycles (done %b)", done);
  end
  initial begin
    #200ms;
    $fatal(1, "no end after 200 ms: done %b", done);
  end
endmodule
