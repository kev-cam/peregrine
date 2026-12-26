// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
// A link layer's packets over the Smart SERDES die-to-die macro.
//
// Towards the layer above it is a packet of 16 bits each way, with valid and
// ready; towards the macro one word of 32 bits each way in each cycle of the
// reference clock, which is the layer's own clock: the pair between the dies
// runs at 32 times that, both directions at once.
//
// A word of the macro is four words of the line code (../ethercat/rtl/
// d2d_code.vh: eight bits, four of them ones, so a wrong bit is seen), in
// four slots, slot 0 first on the line:
//
//   a packet    slots 0-2: three data words.  A data word is one of 48, a
//               nibble and one of three; the three nibbles are the packet's
//               low 12 bits and the three "one of three" its high four.
//               slot 3: SYNC, or TREQ to ask the other end for a burst.
//   no packet   slots 0-2: IDLE; slot 3 as above.
//   before that an end sends the training pattern in all four slots until
//               its macro has lock, then SYNC in slots 0-2 and IDLE in slot 3
//               until its receiver has the word boundary.
//
// What it adds to the macro:
//
//   word boundary   the macro's words begin at any bit.  The receiver finds
//                   the boundary where the four slots read SYNC SYNC SYNC IDLE
//                   or IDLE IDLE IDLE SYNC three times running: no other of
//                   the 32 positions reads so.
//   bring-up        training pattern, sync, idle; the link is up when this
//                   end has the boundary and the other is past sync.
//   link down       no lock, no boundary, too many words that are not words,
//                   or the other end back at training or sync.  Nothing is
//                   taken from the layer above while it is down.
//   retraining      a burst of the training pattern now and then, and when
//                   the other end asks: the layer above is held off (ready
//                   low) for the burst and the words the macro needs after.
//   the crossing    received packets come on the macro's recovered clock and
//                   go to the layer's through a buffer of 16.
//
// The receiver takes three cycles of the recovered clock over a word (the bit
// position, the four code words, what they are together): at 4 Gb/s a cycle
// is 8 ns, which one step of all three does not fit in on these cells.
//
// A packet with a word that is no word is dropped and counted (rx_lost): the
// layer above, PULP's, does not ask for anything again, here or on its own
// wires.
`default_nettype none
module d2d_pkt #(
    parameter TRAIN_WORDS  = 8,     // macro words of the training pattern in a burst: the receiver knows a
                                    // burst three words after it begins, and the macro has the rest of it
    parameter EXIT_WORDS   = 4,     // macro words after it before the macro's data are good again
    parameter RETRAIN_LOG2 = 20,    // a burst every 2^RETRAIN_LOG2 words (8 ms at 125 MHz); 0: only when asked
    parameter UP_WORDS     = 16,    // words past sync from the other end before the link is up
    parameter DOWN_HOLD    = 256,   // words of training pattern at least, once the link is down
    parameter VIOL_MAX     = 16     // words that are not words, in 1024, that take the link down
) (
    input  wire        clk,         // the layer's clock and the macro's reference
    input  wire        rst_n,
    // the layer above
    input  wire [15:0] tx_data,
    input  wire        tx_valid,
    output wire        tx_ready,
    output wire [15:0] rx_data,
    output wire        rx_valid,
    input  wire        rx_ready,
    output wire        link,
    output reg         rx_lost,     // a packet was dropped, or came when the buffer was full (stays)
    // the macro
    output reg  [31:0] m_tx_data,
    input  wire [31:0] m_rx_data,
    input  wire        m_rx_clk,
    input  wire        m_lock,
    output wire        m_train_req,
    input  wire        m_train_busy,
    // for whoever watches
    output wire [2:0]  state,
    output wire        burst
);
`include "d2d_code.vh"
    localparam S_TRAIN = 3'd0, S_SYNC = 3'd1, S_IDLE = 3'd2, S_UP = 3'd3;
    localparam KD = 3'd0, KI = 3'd1, KS = 3'd2, KQ = 3'd3, KT = 3'd4;

    // a packet as three data words: {one of three + 1, nibble} is a symbol of the code
    function [23:0] pack(input [15:0] d);
        reg [1:0] a, b, c;
        begin
            c = (d[15:12] >= 4'd9) ? 2'd1 : 2'd0;                   // top = a + 3 b + 9 c, 0 to 15
            b = (d[15:12] - (c ? 4'd9 : 4'd0)) / 3;
            a = (d[15:12] - (c ? 4'd9 : 4'd0)) - 3 * b;
            pack = {d2d_enc({c + 2'd1, d[11:8]}), d2d_enc({b + 2'd1, d[7:4]}), d2d_enc({a + 2'd1, d[3:0]})};
        end
    endfunction

    reg  [2:0] st;
    wire       up = (st == S_UP);

    // ---------------------------------------------------------- receive side
    reg [1:0] rrst;
    always @(posedge m_rx_clk or negedge rst_n)
        if (!rst_n) rrst <= 2'b00; else rrst <= {rrst[0], 1'b1};
    wire rx_rst_n = rrst[1];

    // Three steps, a cycle of the recovered clock each: the word at the bit position being
    // tried or kept; its four code words read; what they are as a whole, and what follows.
    reg  [1:0]  up_r, lock_r;
    reg  [31:0] prev, word;
    reg  [4:0]  rotn;
    reg  [1:0]  settle;             // cycles until what is read is at the bit position just chosen
    wire [63:0] win  = {m_rx_data, prev};
    reg  [8:0]  d0, d1, d2, d3;
    wire [2:0]  k0 = d0[8:6], k1 = d1[8:6], k2 = d2[8:6], k3 = d3[8:6];
    wire        mark  = (k3 == KS) || (k3 == KQ);                                   // slot 3 of a word past sync
    wire        w_sync = (k0 == KS) && (k1 == KS) && (k2 == KS) && (k3 == KI);
    wire        w_idle = (k0 == KI) && (k1 == KI) && (k2 == KI) && mark;
    wire        w_data = (k0 == KD) && (k1 == KD) && (k2 == KD) && mark;
    wire        w_train = (k0 == KT) && (k1 == KT) && (k2 == KT) && (k3 == KT);
    // the three "one of three" of a packet, each 1 to 3 as the code has them
    wire [1:0]  ta = d0[5:4] - 2'd1, tb = d1[5:4] - 2'd1, tc = d2[5:4] - 2'd1;
    wire [4:0]  top = {3'd0, ta} + {2'd0, tb, 1'b0} + {3'd0, tb} + {1'b0, tc, 2'b00} + {1'b0, tc, 2'b00} + {3'd0, tc};
    wire        w_pkt = w_data && (top < 5'd16);
    wire [15:0] pkt = {top[3:0], d2[3:0], d1[3:0], d0[3:0]};
    wire        w_bad = !(w_sync || w_idle || w_pkt || w_train);

    reg        aligned, far_ready, far_down, viol_tgl, treq_tgl, rx_treq, treq_run, lost_tgl;
    reg [1:0]  hit;
    reg [3:0]  badrun;
    reg [5:0]  idle_cnt, down_cnt;
    reg [5:0]  mute;                // words left of a burst and of what follows it
    reg [3:0]  post;                // words since one ended, up to 15

    // the buffer to the layer's clock
    reg  [15:0] mem [0:15];
    reg  [4:0]  wbin, wgray, rgray_w1, rgray_w2;
    wire [4:0]  wbin_n  = wbin + 5'd1;
    wire [4:0]  wgray_n = wbin_n ^ (wbin_n >> 1);
    reg  [4:0]  rgray_r;
    wire        full = (wgray == {~rgray_w2[4:3], rgray_w2[2:0]});

    always @(posedge m_rx_clk or negedge rx_rst_n)
        if (!rx_rst_n) begin
            up_r <= 2'b00; lock_r <= 2'b00; prev <= 32'd0; rotn <= 5'd0; aligned <= 1'b0; far_ready <= 1'b0;
            word <= 32'd0; d0 <= 9'd0; d1 <= 9'd0; d2 <= 9'd0; d3 <= 9'd0; settle <= 2'd0;
            far_down <= 1'b0; viol_tgl <= 1'b0; treq_tgl <= 1'b0; rx_treq <= 1'b0; treq_run <= 1'b0; lost_tgl <= 1'b0;
            hit <= 2'd0; badrun <= 4'd0; idle_cnt <= 6'd0; down_cnt <= 6'd0; mute <= 6'd0; post <= 4'd15;
            wbin <= 5'd0; wgray <= 5'd0; rgray_w1 <= 5'd0; rgray_w2 <= 5'd0;
        end else begin
            up_r <= {up_r[0], up}; lock_r <= {lock_r[0], m_lock};
            prev <= m_rx_data;
            word <= win[rotn +: 32];
            d0 <= d2d_dec(word[7:0]); d1 <= d2d_dec(word[15:8]); d2 <= d2d_dec(word[23:16]); d3 <= d2d_dec(word[31:24]);
            if (settle != 2'd0) settle <= settle - 2'd1;
            rgray_w1 <= rgray_r; rgray_w2 <= rgray_w1;

            if (!lock_r[1]) begin
                aligned <= 1'b0; hit <= 2'd0; far_ready <= 1'b0; far_down <= 1'b0; idle_cnt <= 6'd0;
                down_cnt <= 6'd0; mute <= 6'd0; rx_treq <= 1'b0; badrun <= 4'd0;
            end else if (!aligned) begin
                // try a bit position until three words in a row are sync or idle words as a whole
                far_ready <= 1'b0; idle_cnt <= 6'd0; mute <= 6'd0; rx_treq <= 1'b0;
                if (settle != 2'd0) hit <= 2'd0;
                else if (w_sync || w_idle) begin
                    hit <= hit + 2'd1;
                    if (hit == 2'd2) begin aligned <= 1'b1; badrun <= 4'd0; down_cnt <= 6'd0; end
                end else begin hit <= 2'd0; rotn <= rotn + 5'd1; settle <= 2'd2; end
            end else if (mute != 6'd0) begin
                // a training burst: the macro's data are not looked at
                mute <= mute - 6'd1; post <= 4'd0;
                if (mute == EXIT_WORDS + 1) rx_treq <= 1'b0;
            end else begin
                if (post != 4'd15) post <= post + 4'd1;
                // words that are not words: counted, and eight in a row lose the boundary
                if (w_bad) begin
                    viol_tgl <= ~viol_tgl;
                    badrun <= badrun + 4'd1;
                    if (badrun == 4'd7) begin aligned <= 1'b0; hit <= 2'd0; settle <= 2'd0; end
                    if (up_r[1] && (k0 == KD || k1 == KD || k2 == KD)) lost_tgl <= ~lost_tgl;
                end else badrun <= 4'd0;

                // what the other end says of itself
                if (w_idle || w_pkt) begin
                    if (idle_cnt != 6'd63) idle_cnt <= idle_cnt + 6'd1;
                    if (idle_cnt >= UP_WORDS - 1) far_ready <= 1'b1;
                    down_cnt <= 6'd0; far_down <= 1'b0;
                end else if (w_sync || w_train) begin
                    idle_cnt <= 6'd0; far_ready <= 1'b0;
                    if (down_cnt != 6'd63) down_cnt <= down_cnt + 6'd1;
                    if (down_cnt >= 6'd31) far_down <= 1'b1;
                end
                treq_run <= (k3 == KQ) && !w_bad;
                if (k3 == KQ && !w_bad && !treq_run) treq_tgl <= ~treq_tgl;

                if (up_r[1]) begin
                    if (w_pkt) begin
                        if (!full) begin mem[wbin[3:0]] <= pkt; wbin <= wbin_n; wgray <= wgray_n; end
                        else lost_tgl <= ~lost_tgl;
                    end
                    // The first word of a burst: tell the macro, and wait the burst out.  Bursts
                    // never come one after the other: the training pattern again so soon is the
                    // other end gone down.
                    if (w_train) begin
                        if (post == 4'd15) begin mute <= TRAIN_WORDS + EXIT_WORDS - 1; rx_treq <= 1'b1; end
                        else far_down <= 1'b1;
                    end
                end
            end
        end

    // ---------------------------------------------------------- the layer's side
    reg  [4:0] rbin;
    reg  [4:0] wgray_r1, wgray_r2;
    wire [4:0] rbin_n  = rbin + 5'd1;
    wire [4:0] rgray_n = rbin_n ^ (rbin_n >> 1);
    wire       empty   = (rgray_r == wgray_r2);
    assign rx_valid = !empty;
    assign rx_data  = mem[rbin[3:0]];

    reg [2:0]  lock_c, al_c, fr_c, fd_c, viol_c, treq_c, lost_c;
    reg [5:0]  bgap;                // words since the last burst, up to 32
    reg [9:0]  hold;
    reg [9:0]  vwin;
    reg [5:0]  vcnt;
    reg [5:0]  bcnt;                // words left of a burst being sent, and of the wait after it
    reg [2:0]  qcnt;                // request words left to send
    reg [RETRAIN_LOG2:0] rtmr;
    reg        due, far_asks;
    wire       viol_ev = viol_c[2] ^ viol_c[1];
    wire       treq_ev = treq_c[2] ^ treq_c[1];
    wire       start_burst = (due || far_asks) && (bgap == 6'd32) && (bcnt == 6'd0);

    assign link  = up;
    assign state = st;
    assign burst = (bcnt > EXIT_WORDS);
    assign m_train_req = (st == S_TRAIN) || rx_treq;
    // a packet is taken in a cycle that sends neither a burst nor what follows one
    assign tx_ready = up && (bcnt == 6'd0) && !start_burst;
    wire       take = tx_valid && tx_ready;
    wire [7:0] mark_tx = (qcnt != 3'd0) ? K_TREQ : K_SYNC;

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            st <= S_TRAIN; lock_c <= 3'd0; al_c <= 3'd0; fr_c <= 3'd0; fd_c <= 3'd0; viol_c <= 3'd0; treq_c <= 3'd0;
            lost_c <= 3'd0; hold <= 10'd0; vwin <= 10'd0; vcnt <= 6'd0; bcnt <= 6'd0; qcnt <= 3'd0;
            rtmr <= {(RETRAIN_LOG2+1){1'b0}}; due <= 1'b0; far_asks <= 1'b0; bgap <= 6'd0; rx_lost <= 1'b0;
            m_tx_data <= {4{K_TRAIN}}; rbin <= 5'd0; rgray_r <= 5'd0; wgray_r1 <= 5'd0; wgray_r2 <= 5'd0;
        end else begin
            lock_c <= {lock_c[1:0], m_lock}; al_c <= {al_c[1:0], aligned}; fr_c <= {fr_c[1:0], far_ready};
            fd_c <= {fd_c[1:0], far_down}; viol_c <= {viol_c[1:0], viol_tgl}; treq_c <= {treq_c[1:0], treq_tgl};
            lost_c <= {lost_c[1:0], lost_tgl};
            if (lost_c[2] ^ lost_c[1]) rx_lost <= 1'b1;
            wgray_r1 <= wgray; wgray_r2 <= wgray_r1;
            if (rx_valid && rx_ready) begin rbin <= rbin_n; rgray_r <= rgray_n; end

            case (st)
                S_TRAIN: begin
                    m_tx_data <= {4{K_TRAIN}};
                    if (hold != DOWN_HOLD) hold <= hold + 10'd1;
                    else if (lock_c[2]) st <= S_SYNC;
                end
                S_SYNC: begin
                    m_tx_data <= {K_IDLE, K_SYNC, K_SYNC, K_SYNC};
                    if (!lock_c[2]) begin st <= S_TRAIN; hold <= 10'd0; end
                    else if (al_c[2]) st <= S_IDLE;
                end
                S_IDLE: begin
                    m_tx_data <= {K_SYNC, K_IDLE, K_IDLE, K_IDLE};
                    if (!lock_c[2]) begin st <= S_TRAIN; hold <= 10'd0; end
                    else if (!al_c[2]) st <= S_SYNC;
                    else if (fr_c[2]) begin
                        st <= S_UP; vwin <= 10'd0; vcnt <= 6'd0; bcnt <= 6'd0; qcnt <= 3'd0; due <= 1'b0; bgap <= 6'd0;
                        far_asks <= 1'b0; rtmr <= {(RETRAIN_LOG2+1){1'b0}};
                    end
                end
                S_UP: begin
                    // what goes out: a packet, a burst, or nothing
                    if (take) m_tx_data <= {mark_tx, pack(tx_data)};
                    else if (bcnt > EXIT_WORDS) m_tx_data <= {4{K_TRAIN}};
                    else m_tx_data <= {mark_tx, K_IDLE, K_IDLE, K_IDLE};

                    if (bcnt != 6'd0) begin bcnt <= bcnt - 6'd1; bgap <= 6'd0; end
                    else begin
                        if (bgap != 6'd32) bgap <= bgap + 6'd1;
                        if (start_burst) begin bcnt <= TRAIN_WORDS + EXIT_WORDS; due <= 1'b0; far_asks <= 1'b0; end
                        else if (qcnt != 3'd0) qcnt <= qcnt - 3'd1;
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

    // m_train_busy is the macro's own account of a burst; nothing here waits on it
    wire unused = m_train_busy;
endmodule
`default_nettype wire
