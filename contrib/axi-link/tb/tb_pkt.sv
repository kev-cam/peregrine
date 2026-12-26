// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
//
// d2d_pkt by itself: two of them, each one's words reaching the other some bits late (as a
// macro hands them over: its words begin at any bit), on one clock and with no macro between.
//
//   +ROT=n    the bits by which the words are late, 0 to 31
//   +HIT=n    a bit of the n-th word one end receives is wrong (0: none)
//
// Every 16-bit packet is sent once each way, in order, and has to come out in order.  With a
// wrong bit one packet is missing where it was and the receiver says a packet was lost.
`timescale 1ns/1ps
module tb_pkt;
  logic clk = 0, rst_n = 0;
  int unsigned rot = 0, hit = 0;
  always #4 clk = ~clk;

  logic [31:0] tx [2], late [2], rx [2];
  logic [1:0]  lock = '0;
  wire  [1:0]  link, lost, ready, valid, treq, burst;
  wire  [15:0] got [2];
  logic [16:0] next [2];              // the packet to send: all 65536, then none
  logic [16:0] want [2];              // the packet expected
  int unsigned words = 0, missing [2], bursts [2], wrong = 0;
  logic        flip = 0;

  for (genvar i = 0; i < 2; i++) begin : gen_end
    // what the other end sent, `rot` bits late, with one bit wrong if asked
    always @(posedge clk) late[i] <= tx[1-i];
    wire [63:0] two = {tx[1-i], late[i]};
    assign rx[i] = two[(32 - rot) % 32 +: 32] ^ ((i == 0 && flip) ? 32'h0000_0400 : 32'h0);
    d2d_pkt #(.RETRAIN_LOG2(12)) i_pkt (
      .clk, .rst_n,
      .tx_data(i == 0 ? next[i][15:0] : ~next[i][15:0]), .tx_valid(link[i] && !next[i][16]), .tx_ready(ready[i]),
      .rx_data(got[i]), .rx_valid(valid[i]), .rx_ready(1'b1), .link(link[i]), .rx_lost(lost[i]),
      .m_tx_data(tx[i]), .m_rx_data(rx[i]), .m_rx_clk(clk), .m_lock(lock[i]),
      .m_train_req(treq[i]), .m_train_busy(1'b0), .state(), .burst(burst[i])
    );
    logic burst_q = 0;
    always @(posedge clk) begin
      burst_q <= burst[i];
      if (burst[i] && !burst_q) bursts[i] <= bursts[i] + 1;
      if (!rst_n) begin next[i] <= '0; want[i] <= '0; missing[i] <= 0; bursts[i] <= 0; end
      else begin
        if (link[i] && !next[i][16] && ready[i]) next[i] <= next[i] + 1;
        if (valid[i]) begin
          // what end i receives is what the other sent: plain from end 0, inverted from end 1
          automatic logic [15:0] v = (i == 1) ? got[i] : ~got[i];
          if (v == want[i][15:0]) want[i] <= want[i] + 1;
          else if (v == want[i][15:0] + 16'd1) begin missing[i] <= missing[i] + 1; want[i] <= want[i] + 2; end
          else begin wrong <= wrong + 1; want[i] <= {1'b0, v} + 1; end
        end
      end
    end
  end

  initial begin
    void'($value$plusargs("ROT=%d", rot)); void'($value$plusargs("HIT=%d", hit));
    repeat (5) @(posedge clk);
    rst_n = 1;
    repeat (20) @(posedge clk);
    lock = '1;                                    // the macros have the other end's bits
  end
  always @(posedge clk) if (link == 2'b11) begin
    words <= words + 1;
    flip <= (hit != 0 && words == hit);
  end

  initial begin
    wait (link == 2'b11);
    wait (want[0][16] && want[1][16] || (hit != 0 && want[1][16] && want[0] == 17'h0FFFF + 17'd1));
    repeat (40) @(posedge clk);
    $display("RESULT rot %0d words %0d missing %0d %0d lost %b wrong %0d bursts %0d %0d", rot, words, missing[0], missing[1],
             lost, wrong, bursts[0], bursts[1]);
    $finish;
  end
  initial begin
    #5ms;
    $display("RESULT rot %0d: no end: link %b, at %0d %0d", rot, link, want[0], want[1]);
    $finish;
  end
endmodule
