// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
// The process memory as two of the PDK's two-port SRAMs, 512 bytes each
// (RM_IHPSG13_2P_512x8_c2_bm_bist): the same pins as the model in
// rtl/esc_ram.v, in its place where a chip is built.  1 kB only.
//
// Each port reads or writes a byte a cycle, data out the cycle after a read.
// The macros do nothing about both ports at one address in one cycle: what
// is read then is not defined.  SyncManagers keep the two sides apart;
// memory outside them is the application's and the master's to share with
// care.
`default_nettype none
module esc_ram #(
    parameter AW = 10
) (
    input  wire          clk,
    input  wire          a_en,
    input  wire          a_we,
    input  wire [AW-1:0] a_addr,
    input  wire [7:0]    a_din,
    input  wire [7:0]    a_bm,
    output wire [7:0]    a_dout,
    input  wire          b_en,
    input  wire          b_we,
    input  wire [AW-1:0] b_addr,
    input  wire [7:0]    b_din,
    output wire [7:0]    b_dout
);
    // which half the port last read
    reg a_hi, b_hi;
    always @(posedge clk) begin
        if (a_en && !a_we) a_hi <= a_addr[9];
        if (b_en && !b_we) b_hi <= b_addr[9];
    end
    wire [7:0] a_q [0:1];
    wire [7:0] b_q [0:1];
    assign a_dout = a_q[a_hi];
    assign b_dout = b_q[b_hi];

    genvar h;
    generate
        if (AW != 10) begin : g_size
            esc_ram_is_1kB_only u_error ();
        end
        for (h = 0; h < 2; h = h + 1) begin : g_half
            RM_IHPSG13_2P_512x8_c2_bm_bist u_ram (
                .A_CLK(clk), .A_MEN(a_en && (a_addr[9] == h)), .A_WEN(a_we), .A_REN(!a_we),
                .A_ADDR(a_addr[8:0]), .A_DIN(a_din), .A_BM(a_bm), .A_DLY(1'b1), .A_DOUT(a_q[h]),
                .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0), .A_BIST_WEN(1'b0), .A_BIST_REN(1'b0),
                .A_BIST_ADDR(9'd0), .A_BIST_DIN(8'd0), .A_BIST_BM(8'd0),
                .B_CLK(clk), .B_MEN(b_en && (b_addr[9] == h)), .B_WEN(b_we), .B_REN(!b_we),
                .B_ADDR(b_addr[8:0]), .B_DIN(b_din), .B_BM(8'hFF), .B_DLY(1'b1), .B_DOUT(b_q[h]),
                .B_BIST_CLK(1'b0), .B_BIST_EN(1'b0), .B_BIST_MEN(1'b0), .B_BIST_WEN(1'b0), .B_BIST_REN(1'b0),
                .B_BIST_ADDR(9'd0), .B_BIST_DIN(8'd0), .B_BIST_BM(8'd0)
            );
        end
    endgenerate
endmodule
`default_nettype wire
