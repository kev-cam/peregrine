// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
// The die-to-die link, between a port of the controller and the SERDES macro.
//
// Towards the controller it is an MII's six signals each way at 25 MHz;
// towards the macro it is one word of eight bits each way for each of them
// (the line code is in d2d_code.vh).  What it adds:
//
//   word boundary   the macro's words begin at any bit.  The receiver here
//                   finds the boundary on the idle and sync words and keeps it.
//   bring-up        an end sends the training pattern until its macro has
//                   lock, sync words until it has the boundary, idle words
//                   after that; the link is up when it has the boundary and
//                   the other end is sending idle words.
//   link down       no lock, no boundary, too many words that are not words,
//                   or the other end back at training or sync.  The
//                   controller closes the port and frames turn round.
//   retraining      in bursts of TRAIN_WORDS words of the training pattern,
//                   and only between frames: a burst begins only when the
//                   port is not sending and the controller has no frame on
//                   its way (frame_soon), and it is over, with the words the
//                   macro needs afterwards, before a frame that has just
//                   begun to arrive at another port can reach this one.
//
// The receive side runs on the macro's recovered clock, which goes on to the
// controller's port: the elastic buffer of that crossing is the port's.
`default_nettype none
module d2d_link #(
    parameter TRAIN_WORDS  = 6,     // words of the training pattern in a burst
    parameter EXIT_WORDS   = 4,     // words after it before the macro's data are good again
    parameter RETRAIN_LOG2 = 20,    // a burst every 2^RETRAIN_LOG2 words (42 ms); 0: only when asked
    parameter UP_WORDS     = 16,    // idle words from the other end before the link is up
    parameter DOWN_HOLD    = 256,   // words of training pattern at least, once the link is down
    parameter VIOL_MAX     = 16     // words that are not words, in 1024, that take the link down
) (
    input  wire       clk,          // 25 MHz, the macro's reference too
    input  wire       rst_n,
    // the controller's port
    input  wire       tx_en,
    input  wire       tx_er,
    input  wire [3:0] txd,
    output wire       rx_clk_o,
    output reg        rx_dv,
    output reg        rx_er,
    output reg  [3:0] rxd,
    output wire       link,
    input  wire       frame_soon,
    // the macro
    output reg  [7:0] tx_data,
    input  wire [7:0] rx_data,
    input  wire       rx_clk,
    input  wire       lock,
    output wire       train_req,
    input  wire       train_busy,
    // for whoever watches
    output wire [2:0] state,
    output wire       burst         // a training burst is being sent
);
`include "d2d_code.vh"
    localparam S_TRAIN = 3'd0, S_SYNC = 3'd1, S_IDLE = 3'd2, S_UP = 3'd3;
    localparam KD = 3'd0, KI = 3'd1, KS = 3'd2, KQ = 3'd3, KT = 3'd4, KBAD = 3'd7;

    assign rx_clk_o = rx_clk;
    reg  [2:0] st;
    wire       up = (st == S_UP);

    // ---------------------------------------------------------- receive side
    reg [1:0] rrst;
    always @(posedge rx_clk or negedge rst_n)
        if (!rst_n) rrst <= 2'b00; else rrst <= {rrst[0], 1'b1};
    wire rx_rst_n = rrst[1];

    reg  [1:0]  up_r, lock_r;       // the link is up; the macro has lock: as seen here
    reg  [7:0]  prev;
    reg  [2:0]  rotn;
    wire [15:0] win  = {rx_data, prev};
    wire [7:0]  word = win[rotn +: 8];
    wire [8:0]  dec  = d2d_dec(word);
    wire [2:0]  kind = dec[8:6];
    wire        is_idle = (kind == KI) || (kind == KQ);

    reg        aligned, far_ready, far_down, viol_tgl, treq_tgl, rx_treq, treq_run;
    reg [1:0]  hit;
    reg [3:0]  badrun;
    reg [5:0]  idle_cnt, down_cnt;
    reg [5:0]  mute;                // words left of a burst and of what follows it
    reg [3:0]  post;                // words since one ended, up to 15
    wire       in_burst = (mute != 6'd0);

    always @(posedge rx_clk or negedge rx_rst_n)
        if (!rx_rst_n) begin
            up_r <= 2'b00; lock_r <= 2'b00; prev <= 8'd0; rotn <= 3'd0; aligned <= 1'b0; far_ready <= 1'b0;
            far_down <= 1'b0; viol_tgl <= 1'b0; treq_tgl <= 1'b0; rx_treq <= 1'b0; treq_run <= 1'b0;
            hit <= 2'd0; badrun <= 4'd0; idle_cnt <= 6'd0; down_cnt <= 6'd0; mute <= 6'd0; post <= 4'd15;
            rx_dv <= 1'b0; rx_er <= 1'b0; rxd <= 4'd0;
        end else begin
            up_r <= {up_r[0], up}; lock_r <= {lock_r[0], lock};
            prev <= rx_data;
            rx_dv <= 1'b0; rx_er <= 1'b0; rxd <= 4'd0;

            if (!lock_r[1]) begin
                aligned <= 1'b0; hit <= 2'd0; far_ready <= 1'b0; far_down <= 1'b0; idle_cnt <= 6'd0;
                down_cnt <= 6'd0; mute <= 6'd0; rx_treq <= 1'b0; badrun <= 4'd0;
            end else if (!aligned) begin
                // try a bit position until three words in a row are idle or sync words
                far_ready <= 1'b0; idle_cnt <= 6'd0; mute <= 6'd0; rx_treq <= 1'b0;
                if (kind == KI || kind == KS || kind == KQ) begin
                    hit <= hit + 2'd1;
                    if (hit == 2'd2) begin aligned <= 1'b1; badrun <= 4'd0; down_cnt <= 6'd0; end
                end else begin hit <= 2'd0; rotn <= rotn + 3'd1; end
            end else if (in_burst) begin
                // a training burst: the macro's data are not looked at
                mute <= mute - 6'd1; post <= 4'd0;
                if (mute == EXIT_WORDS + 1) rx_treq <= 1'b0;
            end else begin
                if (post != 4'd15) post <= post + 4'd1;
                // words that are not words: counted, and eight in a row lose the boundary
                if (kind == KBAD) begin
                    viol_tgl <= ~viol_tgl;
                    badrun <= badrun + 4'd1;
                    if (badrun == 4'd7) begin aligned <= 1'b0; hit <= 2'd0; end
                end else badrun <= 4'd0;

                // what the other end says of itself
                if (is_idle || kind == KD) begin
                    if (idle_cnt != 6'd63) idle_cnt <= idle_cnt + 6'd1;
                    if (idle_cnt >= UP_WORDS - 1) far_ready <= 1'b1;
                    down_cnt <= 6'd0; far_down <= 1'b0;
                end else if (kind == KS || kind == KT) begin
                    idle_cnt <= 6'd0; far_ready <= 1'b0;
                    if (down_cnt != 6'd63) down_cnt <= down_cnt + 6'd1;
                    if (down_cnt >= 6'd31) far_down <= 1'b1;
                end
                treq_run <= (kind == KQ);
                if (kind == KQ && !treq_run) treq_tgl <= ~treq_tgl;

                if (up_r[1]) begin
                    if (kind == KD) begin rx_dv <= dec[4]; rx_er <= dec[5]; rxd <= dec[3:0]; end
                    else if (kind == KBAD) begin rx_dv <= rx_dv; rx_er <= 1'b1; end
                    // The first word of a burst: tell the macro, and wait the burst out.
                    // Bursts never come one after the other: the training pattern again
                    // so soon is the other end gone down.
                    if (kind == KT) begin
                        if (post == 4'd15) begin mute <= TRAIN_WORDS + EXIT_WORDS - 1; rx_treq <= 1'b1; end
                        else far_down <= 1'b1;
                    end
                end
            end
        end

    // ---------------------------------------------------------- transmit side
    reg [2:0]  lock_c, al_c, fr_c, fd_c, viol_c, treq_c;
    reg [5:0]  bgap;                // idle words since the last burst, up to 32
    reg [9:0]  hold;
    reg [9:0]  vwin;
    reg [5:0]  vcnt;
    reg [5:0]  bcnt;                // words left of a burst being sent, and of the wait after it
    reg [2:0]  qcnt;                // request words left to send
    reg [RETRAIN_LOG2:0] rtmr;
    reg        due, far_asks;
    wire       tx_busy = tx_en || tx_er;
    wire       viol_ev = viol_c[2] ^ viol_c[1];
    wire       treq_ev = treq_c[2] ^ treq_c[1];

    assign link  = up;
    assign state = st;
    assign burst = (bcnt > EXIT_WORDS);
    assign train_req = (st == S_TRAIN) || rx_treq;

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            st <= S_TRAIN; lock_c <= 3'd0; al_c <= 3'd0; fr_c <= 3'd0; fd_c <= 3'd0; viol_c <= 3'd0; treq_c <= 3'd0;
            hold <= 10'd0; vwin <= 10'd0; vcnt <= 6'd0; bcnt <= 6'd0; qcnt <= 3'd0; rtmr <= {(RETRAIN_LOG2+1){1'b0}};
            due <= 1'b0; far_asks <= 1'b0; tx_data <= K_TRAIN; bgap <= 6'd0;
        end else begin
            lock_c <= {lock_c[1:0], lock}; al_c <= {al_c[1:0], aligned}; fr_c <= {fr_c[1:0], far_ready};
            fd_c <= {fd_c[1:0], far_down}; viol_c <= {viol_c[1:0], viol_tgl}; treq_c <= {treq_c[1:0], treq_tgl};

            case (st)
                S_TRAIN: begin
                    tx_data <= K_TRAIN;
                    if (hold != DOWN_HOLD) hold <= hold + 10'd1;
                    else if (lock_c[2]) st <= S_SYNC;
                end
                S_SYNC: begin
                    tx_data <= K_SYNC;
                    if (!lock_c[2]) begin st <= S_TRAIN; hold <= 10'd0; end
                    else if (al_c[2]) st <= S_IDLE;
                end
                S_IDLE: begin
                    tx_data <= K_IDLE;
                    if (!lock_c[2]) begin st <= S_TRAIN; hold <= 10'd0; end
                    else if (!al_c[2]) st <= S_SYNC;
                    else if (fr_c[2]) begin
                        st <= S_UP; vwin <= 10'd0; vcnt <= 6'd0; bcnt <= 6'd0; qcnt <= 3'd0; due <= 1'b0; bgap <= 6'd0;
                        far_asks <= 1'b0; rtmr <= {(RETRAIN_LOG2+1){1'b0}};
                    end
                end
                S_UP: begin
                    // what goes out: a frame's symbols first, then a burst, a request, or idle
                    if (tx_busy) tx_data <= d2d_enc({tx_er, tx_en, txd});
                    else if (bcnt > EXIT_WORDS) tx_data <= K_TRAIN;
                    else if (qcnt != 3'd0 && bcnt == 6'd0) tx_data <= K_TREQ;
                    else tx_data <= K_IDLE;

                    if (bcnt != 6'd0) begin bcnt <= bcnt - 6'd1; bgap <= 6'd0; end
                    else begin
                        if (bgap != 6'd32) bgap <= bgap + 6'd1;
                        if ((due || far_asks) && !tx_busy && !frame_soon && bgap == 6'd32) begin
                            bcnt <= TRAIN_WORDS + EXIT_WORDS; due <= 1'b0; far_asks <= 1'b0;
                        end else if (qcnt != 3'd0 && !tx_busy) qcnt <= qcnt - 3'd1;
                    end

                    if (RETRAIN_LOG2 != 0) begin
                        rtmr <= rtmr + 1'b1;
                        if (rtmr[RETRAIN_LOG2]) begin due <= 1'b1; rtmr <= {(RETRAIN_LOG2+1){1'b0}}; end
                    end
                    if (treq_ev) far_asks <= 1'b1;
                    // a word that was not a word here: ask the other end for a burst
                    if (viol_ev && qcnt == 3'd0) qcnt <= 3'd4;

                    vwin <= vwin + 10'd1;
                    if (vwin == 10'd1023) vcnt <= 6'd0;
                    else if (viol_ev && vcnt != 6'd63) vcnt <= vcnt + 6'd1;

                    if (!lock_c[2] || !al_c[2] || fd_c[2] || vcnt >= VIOL_MAX) begin st <= S_TRAIN; hold <= 10'd0; end
                end
                default: st <= S_TRAIN;
            endcase
        end

    // train_busy is the macro's own account of a burst; nothing here waits on it
    wire unused = train_busy;
endmodule
`default_nettype wire
