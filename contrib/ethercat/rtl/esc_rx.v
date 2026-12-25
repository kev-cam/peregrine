// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
// One port's receiver.
//
// MII-equivalent input (4 data, DV, ER on rx_clk) to the controller's internal
// stream on clk.  rx_clk is the port's own clock: a PHY's RX_CLK, or the clock
// a die-to-die link recovered.  The FIFO between the two clocks is the elastic
// buffer of that crossing: the reader starts a fixed lag behind the writer and
// that lag is what the two clocks may drift by within one frame.
//
// The stream (all on clk):
//   s_sop   one cycle: a frame is starting, send its preamble now
//   s_vld   one cycle for each byte, with s_dat; the first is exactly 16 cycles
//           after s_sop and the rest follow every 2 cycles
//   s_eof   one cycle, in the slot after the last byte; s_err with it says the
//           frame is bad (check sequence, receive error, no start delimiter,
//           overflow or underrun)
// The frame check sequence is taken off (the bytes are four slots late for
// that) and each transmitter puts its own on.
`default_nettype none
module esc_rx (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       rx_clk,
    input  wire       rx_dv,
    input  wire       rx_er,
    input  wire [3:0] rxd,
    input  wire       enable,       // the port has a link: else its input is ignored
    input  wire [2:0] fifo_lag,     // DL control 0x0100[18:16]: extra cycles of lag
    output reg        s_sop,
    output reg        s_vld,
    output reg  [7:0] s_dat,
    output reg        s_eof,
    output reg        s_err,
    output wire       busy,         // between a frame's start and its s_eof
    output reg        ev_invalid,   // one cycle: a frame that was bad here
    output reg        ev_rxerr,     // one cycle: receive error (RX_ER), in a frame or not
    output reg        ev_fwderr,    // one cycle: a frame an earlier station had marked bad
    output reg        ev_underrun,  // one cycle: the elastic buffer ran empty in a frame
    output reg        ev_overflow   // one cycle: it ran full
);
    // ------------------------------------------------------------ rx_clk side
    reg [1:0] rrst;
    always @(posedge rx_clk or negedge rst_n)
        if (!rst_n) rrst <= 2'b00; else rrst <= {rrst[0], 1'b1};
    wire rx_rst_n = rrst[1];

    reg [1:0] en_s;
    always @(posedge rx_clk or negedge rx_rst_n)
        if (!rx_rst_n) en_s <= 2'b00; else en_s <= {en_s[0], enable};

    localparam T_DATA = 2'd0, T_START = 2'd1, T_END = 2'd2;
    localparam W_IDLE = 2'd0, W_PRE = 2'd1, W_LO = 2'd2, W_HI = 2'd3;

    reg  [9:0] mem [0:15];
    reg  [4:0] wbin, wgray;
    reg  [4:0] rgray_w1, rgray_w2;          // read pointer, seen from rx_clk
    wire [4:0] wbin_n  = wbin + 5'd1;
    wire [4:0] wgray_n = wbin_n ^ (wbin_n >> 1);
    wire       full    = (wgray == {~rgray_w2[4:3], rgray_w2[2:0]});

    reg [1:0] wst;
    reg [3:0] lo;
    reg       er_seen, ovf, end_pend, no_sfd, odd;
    reg       fc_tgl;                        // receive error outside a frame
    reg       dv_q, er_q;

    reg       push;
    reg [9:0] push_d;
    always @* begin
        push = 1'b0; push_d = 10'd0;
        if (end_pend) begin
            push = 1'b1; push_d = {T_END, 4'd0, ovf, no_sfd, odd, er_seen};
        end else case (wst)
            W_IDLE: if (rx_dv && en_s[1] && !dv_q) begin push = 1'b1; push_d = {T_START, 8'd0}; end
            W_HI:   if (rx_dv) begin push = 1'b1; push_d = {T_DATA, rxd, lo}; end
            default: ;
        endcase
    end

    always @(posedge rx_clk or negedge rx_rst_n)
        if (!rx_rst_n) begin
            wbin <= 5'd0; wgray <= 5'd0; rgray_w1 <= 5'd0; rgray_w2 <= 5'd0;
            wst <= W_IDLE; lo <= 4'd0; er_seen <= 1'b0; ovf <= 1'b0; end_pend <= 1'b0;
            no_sfd <= 1'b0; odd <= 1'b0; fc_tgl <= 1'b0; dv_q <= 1'b0; er_q <= 1'b0;
        end else begin
            rgray_w1 <= rgray_r; rgray_w2 <= rgray_w1;
            dv_q <= rx_dv; er_q <= rx_er;
            if (rx_er && !rx_dv && !er_q && en_s[1]) fc_tgl <= ~fc_tgl;

            if (push) begin
                if (!full) begin
                    mem[wbin[3:0]] <= push_d; wbin <= wbin_n; wgray <= wgray_n;
                    if (end_pend) begin end_pend <= 1'b0; ovf <= 1'b0; end
                end else if (!end_pend) ovf <= 1'b1;
            end

            if (!en_s[1] && wst != W_IDLE && !end_pend) begin
                end_pend <= 1'b1; wst <= W_IDLE;
            end else if (!end_pend) case (wst)
                W_IDLE: if (rx_dv && en_s[1] && !dv_q) begin
                    er_seen <= rx_er; no_sfd <= 1'b0; odd <= 1'b0;
                    wst <= (rxd == 4'hD) ? W_LO : W_PRE;
                end
                W_PRE: begin
                    if (rx_er) er_seen <= 1'b1;
                    if (!rx_dv) begin no_sfd <= 1'b1; end_pend <= 1'b1; wst <= W_IDLE; end
                    else if (rxd == 4'hD) wst <= W_LO;
                end
                W_LO: begin
                    if (rx_dv && rx_er) er_seen <= 1'b1;
                    if (!rx_dv) begin end_pend <= 1'b1; wst <= W_IDLE; end
                    else begin lo <= rxd; wst <= W_HI; end
                end
                W_HI: begin
                    if (rx_dv && rx_er) er_seen <= 1'b1;
                    if (!rx_dv) begin odd <= 1'b1; end_pend <= 1'b1; wst <= W_IDLE; end
                    else wst <= W_LO;
                end
            endcase
        end

    // --------------------------------------------------------------- clk side
    reg  [4:0] rbin, rgray_r;
    reg  [4:0] wgray_r1, wgray_r2;
    wire [4:0] rbin_n  = rbin + 5'd1;
    wire [4:0] rgray_n = rbin_n ^ (rbin_n >> 1);
    wire       empty   = (rgray_r == wgray_r2);
    wire [9:0] head    = mem[rbin[3:0]];
    wire [1:0] h_type  = head[9:8];

    reg [2:0] fc_s;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) fc_s <= 3'd0; else fc_s <= {fc_s[1:0], fc_tgl};

    localparam R_IDLE = 3'd0, R_LAG = 3'd1, R_PRE = 3'd2, R_DATA = 3'd3, R_FLUSH = 3'd4;
    reg [2:0]  rst_;
    reg [4:0]  cnt;
    reg        ph;                      // 1 in the cycles that are byte slots
    reg [31:0] sr;                      // the last four bytes taken
    reg [2:0]  have;                    // bytes in sr, up to 4
    reg [31:0] crc;

    function [31:0] crc32_byte(input [31:0] c, input [7:0] d);
        integer i; reg [31:0] r;
        begin
            r = c ^ {24'd0, d};
            for (i = 0; i < 8; i = i + 1) r = r[0] ? ((r >> 1) ^ 32'hEDB88320) : (r >> 1);
            crc32_byte = r;
        end
    endfunction

    assign busy = (rst_ != R_IDLE) && (rst_ != R_FLUSH);

    reg pop;
    always @* begin
        pop = 1'b0;
        case (rst_)
            R_IDLE:  pop = !empty;
            R_DATA:  pop = ph && !empty && (h_type != T_START);
            R_FLUSH: pop = !empty;
            default: ;
        endcase
    end

    wire crc_ok = (crc == 32'hDEBB20E3) && (have == 3'd4);

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            rbin <= 5'd0; rgray_r <= 5'd0; wgray_r1 <= 5'd0; wgray_r2 <= 5'd0;
            rst_ <= R_IDLE; cnt <= 5'd0; ph <= 1'b0; sr <= 32'd0; have <= 3'd0; crc <= 32'hFFFFFFFF;
            s_sop <= 1'b0; s_vld <= 1'b0; s_dat <= 8'd0; s_eof <= 1'b0; s_err <= 1'b0;
            ev_invalid <= 1'b0; ev_rxerr <= 1'b0; ev_fwderr <= 1'b0; ev_underrun <= 1'b0; ev_overflow <= 1'b0;
        end else begin
            wgray_r1 <= wgray; wgray_r2 <= wgray_r1;
            s_sop <= 1'b0; s_vld <= 1'b0; s_eof <= 1'b0; s_err <= 1'b0;
            ev_invalid <= 1'b0; ev_fwderr <= 1'b0; ev_underrun <= 1'b0; ev_overflow <= 1'b0;
            ev_rxerr <= fc_s[2] ^ fc_s[1];
            if (pop) begin rbin <= rbin_n; rgray_r <= rgray_n; end
            ph <= ~ph;

            case (rst_)
                R_IDLE: if (pop && h_type == T_START && enable) begin
                    cnt <= 5'd9 + {2'd0, fifo_lag}; rst_ <= R_LAG;
                end
                R_LAG: begin
                    if (!enable) rst_ <= R_FLUSH;
                    else if (cnt == 5'd0) begin
                        s_sop <= 1'b1; cnt <= 5'd6; rst_ <= R_PRE;
                        have <= 3'd0; crc <= 32'hFFFFFFFF;
                    end else cnt <= cnt - 5'd1;
                end
                // s_sop is in cycle T0; the first byte is taken from the FIFO in
                // T0+8 and leaves, four slots later, in T0+16.
                R_PRE: begin
                    if (!enable) begin s_eof <= 1'b1; s_err <= 1'b1; rst_ <= R_FLUSH; end
                    else if (cnt == 5'd0) begin rst_ <= R_DATA; ph <= 1'b1; end
                    else cnt <= cnt - 5'd1;
                end
                R_DATA: if (ph) begin
                    if (!enable) begin                     // the link went away
                        s_eof <= 1'b1; s_err <= 1'b1; rst_ <= R_FLUSH;
                    end else if (empty) begin              // underrun
                        s_eof <= 1'b1; s_err <= 1'b1; ev_underrun <= 1'b1; ev_invalid <= 1'b1;
                        rst_ <= R_FLUSH;
                    end else if (h_type == T_DATA) begin
                        sr <= {sr[23:0], head[7:0]};
                        crc <= crc32_byte(crc, head[7:0]);
                        if (have == 3'd4) begin s_vld <= 1'b1; s_dat <= sr[31:24]; end
                        else have <= have + 3'd1;
                    end else begin                         // the end, or a start that should not be here
                        s_eof <= 1'b1;
                        if (h_type == T_END) begin
                            s_err <= !crc_ok || head[0] || head[2] || head[3];
                            if (head[0]) ev_rxerr <= 1'b1;
                            if (head[3]) ev_overflow <= 1'b1;
                            if (!crc_ok || head[2] || head[3]) begin
                                if (head[1] && !head[2] && !head[3]) ev_fwderr <= 1'b1;
                                else ev_invalid <= 1'b1;
                            end
                        end else begin s_err <= 1'b1; ev_invalid <= 1'b1; end
                        rst_ <= R_IDLE;
                    end
                end
                R_FLUSH: if ((pop && h_type == T_END) || (!enable && empty)) rst_ <= R_IDLE;
                default: rst_ <= R_IDLE;
            endcase

            // A frame that ends before any byte could be taken (no start delimiter,
            // a fragment) has its end in the FIFO already: R_DATA reports it in the
            // first slot.
        end
endmodule
`default_nettype wire
