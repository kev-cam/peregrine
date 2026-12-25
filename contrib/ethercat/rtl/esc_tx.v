// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
// One port's transmitter: the internal stream (see esc_rx.v) to MII-equivalent
// output on clk.  It sends the preamble when the frame is announced, then the
// bytes, low nibble first, then its own frame check sequence.  A frame that
// came bad gets a wrong check sequence and one nibble more, which is how the
// next station knows the error was not on its own line.
`default_nettype none
module esc_tx (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       s_sop,
    input  wire       s_vld,
    input  wire [7:0] s_dat,
    input  wire       s_eof,
    input  wire       s_err,
    output reg        tx_en,
    output reg  [3:0] txd,
    output wire       busy
);
    localparam X_IDLE = 3'd0, X_PRE = 3'd1, X_DATA = 3'd2, X_FCS = 3'd3, X_DRIB = 3'd4;
    reg [2:0]  st;
    reg [3:0]  cnt;
    reg [3:0]  hi;
    reg        second;                  // the high nibble of a byte is due
    reg        bad;
    reg [31:0] crc, fcs;

    function [31:0] crc32_byte(input [31:0] c, input [7:0] d);
        integer i; reg [31:0] r;
        begin
            r = c ^ {24'd0, d};
            for (i = 0; i < 8; i = i + 1) r = r[0] ? ((r >> 1) ^ 32'hEDB88320) : (r >> 1);
            crc32_byte = r;
        end
    endfunction

    assign busy = (st != X_IDLE);

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            st <= X_IDLE; cnt <= 4'd0; hi <= 4'd0; second <= 1'b0; bad <= 1'b0;
            crc <= 32'hFFFFFFFF; fcs <= 32'd0; tx_en <= 1'b0; txd <= 4'd0;
        end else case (st)
            X_IDLE: begin
                tx_en <= 1'b0; txd <= 4'd0; second <= 1'b0;
                if (s_sop) begin tx_en <= 1'b1; txd <= 4'h5; cnt <= 4'd14; crc <= 32'hFFFFFFFF; st <= X_PRE; end
            end
            X_PRE: begin
                if (s_eof) begin tx_en <= 1'b0; txd <= 4'd0; st <= X_IDLE; end
                else if (cnt == 4'd0) begin txd <= 4'hD; st <= X_DATA; end
                else begin txd <= 4'h5; cnt <= cnt - 4'd1; end
            end
            X_DATA: begin
                if (s_vld) begin
                    txd <= s_dat[3:0]; hi <= s_dat[7:4]; second <= 1'b1;
                    crc <= crc32_byte(crc, s_dat);
                end else if (second) begin
                    txd <= hi; second <= 1'b0;
                end else if (s_eof) begin
                    // the check sequence starts in this slot; s_eof arrives one
                    // cycle after the last high nibble went out
                    fcs <= s_err ? crc : ~crc; bad <= s_err;
                    txd <= s_err ? crc[3:0] : ~crc[3:0];
                    cnt <= 4'd6; st <= X_FCS;
                end else begin
                    // nothing came where a byte or the end was due
                    tx_en <= 1'b0; txd <= 4'd0; st <= X_IDLE;
                end
            end
            X_FCS: begin
                txd <= fcs[7:4]; fcs <= {4'd0, fcs[31:4]};
                if (cnt == 4'd0) st <= bad ? X_DRIB : X_IDLE;
                else cnt <= cnt - 4'd1;
            end
            X_DRIB: begin txd <= 4'h0; st <= X_IDLE; end
            default: st <= X_IDLE;
        endcase
endmodule
`default_nettype wire
