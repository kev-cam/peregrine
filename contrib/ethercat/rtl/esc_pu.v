// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
// The EtherCAT processing unit.
//
// Frames pass through it one cycle late and are changed as they pass: read
// data put in, the position address counted up, the working counter added
// to, the event bits ORed into the IRQ field.  It never holds a frame back.
//
// A byte of a datagram's data is a byte of memory for a command with a
// physical address.  For a logical one each FMMU maps bits: its range of the
// logical address space, from a first bit to a last, on a run of bits of the
// physical one that begins at any bit.  A logical byte is then eight bits out
// of two physical bytes in a row, shifted, and what is written goes to bits of
// two.  Per mapping, for the byte at hand:
//
//   reading   the low physical byte is the high one of the byte before, kept
//             (the carry), or is fetched; the high one is fetched.  There are
//             two fetches a byte, one in the cycle before the byte and one a
//             cycle earlier, so the mappings of one logical byte may need two
//             physical bytes between them that were not there before.
//   writing   the bits for the low physical byte complete it, with those the
//             byte before left for it, and it is written under a mask; those
//             for the high one wait for the next byte, or are written at the
//             mapping's end.  Two writes a byte.
//
// Where a logical byte would need more than two (three FMMUs of one direction
// meeting in a byte, or two that each need two), what is over is not done and
// the datagram's working counter does not count that direction: the master
// sees that the mapping is not served, it does not get wrong data unawares.
//
// The memory is asked for a byte in any cycle (mr_en) and gives it the cycle
// after; it takes a byte under a mask in any cycle (mw_en) and says at once
// whether it was let in.  Reads go first: a write may wait in the memory's
// queue, and what a frame wrote is taken over (e_commit) when the queue is
// empty.
//
// Frames handled: EtherType 0x88A4, with or without one VLAN tag, EtherCAT
// type 1.  EtherCAT in UDP is not recognised and passes as any other frame.
`default_nettype none
module esc_pu #(
    parameter NF = 4
) (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        i_sop,
    input  wire        i_vld,
    input  wire [7:0]  i_dat,
    input  wire        i_eof,
    input  wire        i_err,
    output reg         o_sop,
    output reg         o_vld,
    output reg  [7:0]  o_dat,
    output reg         o_eof,
    output reg         o_err,
    input  wire [15:0] station_addr,
    input  wire [15:0] station_alias,
    input  wire        alias_en,
    input  wire        fwd_rule,        // frames that are not EtherCAT are not forwarded
    input  wire        port0_closed,
    input  wire [15:0] irq_field,
    input  wire [32*NF-1:0] fm_ls,
    input  wire [16*NF-1:0] fm_len,
    input  wire [16*NF-1:0] fm_ps,
    input  wire [9*NF-1:0]  fm_bits,    // {physical start bit, logical stop bit, logical start bit}
    input  wire [2*NF-1:0]  fm_type,    // {write, read}
    input  wire [NF-1:0]    fm_act,
    output wire        mr_en,
    output wire [15:0] mr_addr,
    input  wire [7:0]  mr_data,
    input  wire        mr_ok,
    output wire        mw_en,
    output wire [15:0] mw_addr,
    output wire [7:0]  mw_data,
    output wire [7:0]  mw_mask,
    input  wire        mw_ok,
    input  wire        mw_full,         // not let in for want of room, though it had a right to be
    output reg         e_commit,
    output reg         e_discard,
    output reg         ev_puerr,
    output wire        busy
);
    localparam NM = NF + 1;             // mappings: the FMMUs, and one for a physical address
    localparam ST_IDLE = 4'd0, ST_MAC = 4'd1, ST_TYPE = 4'd2, ST_VLAN = 4'd3, ST_EH = 4'd4,
               ST_DG = 4'd5, ST_DATA = 4'd6, ST_WKC = 4'd7, ST_PASS = 4'd8, ST_KILL = 4'd9;
    localparam APRD = 8'd1, APWR = 8'd2, APRW = 8'd3, FPRD = 8'd4, FPWR = 8'd5, FPRW = 8'd6,
               BRD = 8'd7, BWR = 8'd8, BRW = 8'd9, LRD = 8'd10, LWR = 8'd11, LRW = 8'd12,
               ARMW = 8'd13, FRMW = 8'd14;

    reg [3:0]  st;
    reg [3:0]  bc;
    reg        vlan, ecat;              // a tag was seen; the frame is being processed
    reg [7:0]  cmd, tlo;
    reg [7:0]  adp_lo;                  // low byte of the position or station address, as it came
    reg [10:0] dlen;
    reg        more, match, carry, rd_any, wr_any, vld_q;
    reg [15:0] pa;                      // physical address of the next data byte
    reg [31:0] la;                      // its logical address

    assign busy = (st != ST_IDLE);

    wire c_pos = (cmd == APRD) || (cmd == APWR) || (cmd == APRW) || (cmd == ARMW);
    wire c_bc  = (cmd == BRD) || (cmd == BWR) || (cmd == BRW);
    wire c_log = (cmd == LRD) || (cmd == LWR) || (cmd == LRW);
    wire c_rmw = (cmd == ARMW) || (cmd == FRMW);
    wire c_rw  = (cmd == APRW) || (cmd == FPRW) || (cmd == BRW) || (cmd == LRW);
    wire p_rd  = match && ((cmd == APRD) || (cmd == APRW) || (cmd == FPRD) || (cmd == FPRW) ||
                           (cmd == BRD) || (cmd == BRW) || c_rmw);
    wire p_wr  = (match && ((cmd == APWR) || (cmd == APRW) || (cmd == FPWR) || (cmd == FPRW) ||
                            (cmd == BWR) || (cmd == BRW))) || (c_rmw && !match);

    wire in_data = (st == ST_DATA);

    // ------------------------------------------------- the plan of a data byte
    // Made in the cycle after a byte, for the data byte after the one that
    // comes next: which bits each mapping reads and writes, how far its
    // physical bits are shifted, where its low physical byte is, and from
    // where its two physical bytes will have come when the byte is there.
    localparam FROM_NONE = 2'd0, FROM_CARRY = 2'd1, FROM_EARLY = 2'd2, FROM_DIRECT = 2'd3;

    reg [8*NM-1:0]  c_rm, c_wm, n_rm, n_wm, q_rm, q_wm;     // c: as worked out; n: kept for the next byte; q: the byte's
    reg [3*NM-1:0]  c_s, n_s, q_s;
    reg [16*NM-1:0] c_b0, n_b0, q_b0;
    reg [NM-1:0]    c_last, n_last, q_last;
    reg [2*NM-1:0]  c_lo, c_hi, n_lo, n_hi, q_lo, q_hi;
    reg             c_early, c_direct, c_rconf, n_early, n_direct, n_rconf, q_direct, q_rconf;
    reg [15:0]      c_eaddr, c_daddr, n_eaddr, n_daddr, q_daddr;
    reg             n_v, q_v;

    reg [8*NM-1:0]  cy_d;               // a mapping's high physical byte, for the next logical byte
    reg [NM-1:0]    cy_k;
    reg [7:0]       early_q;            // what the early fetch gave
    reg             early_k;
    reg [8*NM-1:0]  wacc, wmsk;         // bits waiting for the next logical byte to complete their physical byte
    reg [16*NM-1:0] wadr;
    reg             w2_v;               // the byte's second write, a cycle after the first
    reg [15:0]      w2_addr;
    reg [7:0]       w2_data, w2_mask;
    reg             rd_conf, wr_conf;   // more was asked of a byte than two fetches, or two writes

    wire [31:0] la_n = (st == ST_DG) ? la : la + 32'd1;
    wire [15:0] pa_n = (st == ST_DG) ? pa : pa + 16'd1;

    always @* begin : plan
        integer m, n, k;
        reg [31:0] rel;
        reg [7:0]  mask, claimed_r, claimed_w, lowm;
        reg [2:0]  lsb, lstop, psb;
        reg        inr, cv;
        reg [NM-1:0] flo, fhi;
        c_rm = {(8*NM){1'b0}}; c_wm = {(8*NM){1'b0}}; c_s = {(3*NM){1'b0}}; c_b0 = {(16*NM){1'b0}};
        c_last = {NM{1'b0}}; c_lo = {(2*NM){1'b0}}; c_hi = {(2*NM){1'b0}};
        c_early = 1'b0; c_direct = 1'b0; c_eaddr = 16'd0; c_daddr = 16'd0;
        claimed_r = 8'd0; claimed_w = 8'd0;
        for (m = 0; m < NF; m = m + 1) begin
            lsb = fm_bits[9*m +: 3]; lstop = fm_bits[9*m + 3 +: 3]; psb = fm_bits[9*m + 6 +: 3];
            rel = la_n - fm_ls[32*m +: 32];
            inr = c_log && fm_act[m] && (la_n >= fm_ls[32*m +: 32]) && (rel < {16'd0, fm_len[16*m +: 16]});
            mask = ((rel == 32'd0) ? (8'hFF << lsb) : 8'hFF) &
                   ((rel[15:0] == fm_len[16*m +: 16] - 16'd1) ? (8'hFF >> (3'd7 - lstop)) : 8'hFF);
            c_s[3*m +: 3] = psb - lsb;
            // the physical bit of logical bit 0 of this byte is bit (psb - lsb) of the byte at ps + rel:
            // a byte earlier when that is negative
            c_b0[16*m +: 16] = fm_ps[16*m +: 16] + rel[15:0] - {15'd0, (psb < lsb)};
            c_last[m] = (rel[15:0] == fm_len[16*m +: 16] - 16'd1);
            if (inr && fm_type[2*m] && cmd != LWR) begin
                c_rm[8*m +: 8] = mask & ~claimed_r; claimed_r = claimed_r | mask;
            end
            if (inr && fm_type[2*m + 1] && cmd != LRD) begin
                c_wm[8*m +: 8] = mask & ~claimed_w; claimed_w = claimed_w | mask;
            end
        end
        // a physical address: the byte itself
        c_b0[16*NF +: 16] = pa_n;
        if (!c_log) begin
            if (p_rd) c_rm[8*NF +: 8] = 8'hFF;
            if (p_wr) c_wm[8*NF +: 8] = 8'hFF;
        end
        // the physical bytes to fetch: what is not kept from the byte before
        n = 0;
        flo = {NM{1'b0}}; fhi = {NM{1'b0}};
        for (m = 0; m < NM; m = m + 1) begin
            lowm = 8'hFF >> c_s[3*m +: 3];
            cv = q_v && in_data && (q_hi[2*m +: 2] != FROM_NONE);
            if (|(c_rm[8*m +: 8] & lowm)) begin
                if (cv) c_lo[2*m +: 2] = FROM_CARRY; else flo[m] = 1'b1;
            end
            fhi[m] = (c_s[3*m +: 3] != 3'd0) && (|(c_rm[8*m +: 8] & ~lowm));
            n = n + flo[m] + fhi[m];
        end
        // one fetch: in the cycle before the byte.  Two: the first a cycle earlier.
        k = 0;
        for (m = 0; m < NM; m = m + 1) begin
            if (flo[m]) begin
                if (n == 1 || k == 1) begin c_lo[2*m +: 2] = FROM_DIRECT; c_direct = 1'b1; c_daddr = c_b0[16*m +: 16]; end
                else if (k == 0) begin c_lo[2*m +: 2] = FROM_EARLY; c_early = 1'b1; c_eaddr = c_b0[16*m +: 16]; end
                k = k + 1;
            end
            if (fhi[m]) begin
                if (n == 1 || k == 1) begin c_hi[2*m +: 2] = FROM_DIRECT; c_direct = 1'b1; c_daddr = c_b0[16*m +: 16] + 16'd1; end
                else if (k == 0) begin c_hi[2*m +: 2] = FROM_EARLY; c_early = 1'b1; c_eaddr = c_b0[16*m +: 16] + 16'd1; end
                k = k + 1;
            end
        end
        c_rconf = (n > 2);
    end

    // a data byte follows the byte that comes next
    wire plan_now = vld_q && ((st == ST_DG && bc == 4'd9 && dlen != 11'd0) || (in_data && dlen >= 11'd2));
    // the byte that comes now is followed by a planned data byte
    wire hand_on  = i_vld && ((st == ST_DG && bc == 4'd9) || in_data);

    assign mr_en   = (hand_on && n_v && n_early) || (vld_q && in_data && q_v && q_direct);
    assign mr_addr = i_vld ? n_eaddr : q_daddr;

    // ------------------------------------------------------- the byte itself
    reg [7:0]  r_bits, r_mask;          // what the mappings read of it
    reg [NM-1:0] hi_k_m;
    reg [8*NM-1:0] hi_d_m;
    reg        i1_v, i2_v, w_conf;      // its writes
    reg [15:0] i1_addr, i2_addr;
    reg [7:0]  i1_data, i1_mask, i2_data, i2_mask;
    reg [8*NM-1:0] wacc_n, wmsk_n;
    reg [16*NM-1:0] wadr_n;

    always @* begin : merge
        integer m, cnt;
        reg [7:0]  lo_b, hi_b, lowm, okm, val, wm, lo_m, lo_d, hi_m, hi_d, it_d, it_m;
        reg [15:0] win, it_a;
        reg        lo_k, hi_k, cont, it_v;
        reg [2:0]  sh;
        reg [3:0]  up;
        r_bits = 8'd0; r_mask = 8'd0;
        hi_k_m = {NM{1'b0}}; hi_d_m = {(8*NM){1'b0}};
        i1_v = 1'b0; i2_v = 1'b0; w_conf = 1'b0; cnt = 0;
        i1_addr = 16'd0; i2_addr = 16'd0; i1_data = 8'd0; i1_mask = 8'd0; i2_data = 8'd0; i2_mask = 8'd0;
        wacc_n = wacc; wmsk_n = wmsk; wadr_n = wadr;
        for (m = 0; m < NM; m = m + 1) begin
            sh = q_s[3*m +: 3];
            up = 4'd8 - {1'b0, sh};
            lowm = 8'hFF >> sh;
            // ---- reading
            case (q_lo[2*m +: 2])
                FROM_CARRY:  begin lo_b = cy_d[8*m +: 8]; lo_k = cy_k[m]; end
                FROM_EARLY:  begin lo_b = early_q;        lo_k = early_k; end
                FROM_DIRECT: begin lo_b = mr_data;        lo_k = mr_ok;   end
                default:     begin lo_b = 8'd0;           lo_k = 1'b0;    end
            endcase
            case (q_hi[2*m +: 2])
                FROM_EARLY:  begin hi_b = early_q;        hi_k = early_k; end
                FROM_DIRECT: begin hi_b = mr_data;        hi_k = mr_ok;   end
                default:     begin hi_b = 8'd0;           hi_k = 1'b0;    end
            endcase
            hi_k_m[m] = hi_k; hi_d_m[8*m +: 8] = hi_b;
            win = {hi_b, lo_b} >> sh;
            okm = (lowm & {8{lo_k}}) | (~lowm & {8{hi_k}});
            val = win[7:0];
            r_mask = r_mask | (q_rm[8*m +: 8] & okm);
            r_bits = r_bits | (val & q_rm[8*m +: 8] & okm);
            // ---- writing
            wm = q_wm[8*m +: 8];
            lo_m = wm << sh;       lo_d = i_dat << sh;
            hi_m = (sh == 3'd0) ? 8'd0 : (wm >> up);
            hi_d = i_dat >> up;
            cont = (wmsk[8*m +: 8] != 8'd0) && (wm != 8'd0) && (wadr[16*m +: 16] == q_b0[16*m +: 16]);
            // bits that waited for a byte that does not go on with them
            it_v = (wmsk[8*m +: 8] != 8'd0) && !cont;
            it_a = wadr[16*m +: 16]; it_d = wacc[8*m +: 8]; it_m = wmsk[8*m +: 8];
            if (it_v) begin
                if (cnt == 0) begin i1_v = 1'b1; i1_addr = it_a; i1_data = it_d; i1_mask = it_m; end
                else if (cnt == 1) begin i2_v = 1'b1; i2_addr = it_a; i2_data = it_d; i2_mask = it_m; end
                else w_conf = 1'b1;
                cnt = cnt + 1;
            end
            if (wmsk[8*m +: 8] != 8'd0) wmsk_n[8*m +: 8] = 8'd0;
            // the low physical byte, complete with this byte's bits
            it_m = (cont ? wmsk[8*m +: 8] : 8'd0) | lo_m;
            it_d = (cont ? (wacc[8*m +: 8] & wmsk[8*m +: 8]) : 8'd0) | (lo_d & lo_m);
            it_a = q_b0[16*m +: 16];
            it_v = (wm != 8'd0) && (it_m != 8'd0);
            if (it_v) begin
                if (cnt == 0) begin i1_v = 1'b1; i1_addr = it_a; i1_data = it_d; i1_mask = it_m; end
                else if (cnt == 1) begin i2_v = 1'b1; i2_addr = it_a; i2_data = it_d; i2_mask = it_m; end
                else w_conf = 1'b1;
                cnt = cnt + 1;
            end
            // the high one: at once where the mapping or the data ends here, else it waits
            if (wm != 8'd0 && hi_m != 8'd0) begin
                if (q_last[m] || dlen == 11'd1) begin
                    if (cnt == 0) begin i1_v = 1'b1; i1_addr = q_b0[16*m +: 16] + 16'd1; i1_data = hi_d; i1_mask = hi_m; end
                    else if (cnt == 1) begin i2_v = 1'b1; i2_addr = q_b0[16*m +: 16] + 16'd1; i2_data = hi_d; i2_mask = hi_m; end
                    else w_conf = 1'b1;
                    cnt = cnt + 1;
                end else begin
                    wacc_n[8*m +: 8] = hi_d; wmsk_n[8*m +: 8] = hi_m; wadr_n[16*m +: 16] = q_b0[16*m +: 16] + 16'd1;
                end
            end
        end
    end

    wire slot = i_vld && in_data && q_v;
    assign mw_en   = (slot && i1_v) || w2_v;
    assign mw_addr = w2_v ? w2_addr : i1_addr;
    assign mw_data = w2_v ? w2_data : i1_data;
    assign mw_mask = w2_v ? w2_mask : i1_mask;

    // the working counter: one for a read, one for a write, and two for the
    // write of a command that does both; nothing for a direction that could
    // not be served whole
    wire       rd_cnt = rd_any && !rd_conf;
    wire       wr_cnt = wr_any && !wr_conf;
    wire [1:0] wkc_inc = {1'b0, rd_cnt} + (wr_cnt ? (c_rw ? 2'd2 : 2'd1) : 2'd0);

    reg [7:0] d;                        // the byte as it leaves
    reg       kill;
    reg [8:0] sum;
    always @* begin
        d = i_dat; kill = 1'b0; sum = 9'd0;
        case (st)
            ST_MAC:  if (bc == 4'd6) d = i_dat | 8'h02;        // source address: locally administered
            ST_TYPE: if (bc == 4'd1 && !({tlo, i_dat} == 16'h88A4) &&
                         !({tlo, i_dat} == 16'h8100 && !vlan) && fwd_rule) kill = 1'b1;
            ST_DG: case (bc)
                4'd2: if (c_pos || c_bc) begin sum = {1'b0, i_dat} + 9'd1; d = sum[7:0]; end
                4'd3: if (c_pos || c_bc) begin sum = {1'b0, i_dat} + {8'd0, carry}; d = sum[7:0]; end
                4'd7: if (port0_closed) begin
                          if (i_dat[6]) kill = 1'b1; else d = i_dat | 8'h40;
                      end
                4'd8: d = i_dat | irq_field[7:0];
                4'd9: d = i_dat | irq_field[15:8];
                default: ;
            endcase
            ST_DATA: if (q_v)
                         d = ((cmd == BRD) || (cmd == BRW)) ? (i_dat | r_bits) : ((i_dat & ~r_mask) | r_bits);
            ST_WKC: begin
                sum = (bc == 4'd0) ? ({1'b0, i_dat} + {7'd0, wkc_inc}) : ({1'b0, i_dat} + {8'd0, carry});
                d = sum[7:0];
            end
            default: ;
        endcase
    end

    wire [15:0] adp_in = {i_dat, adp_lo};          // complete with header byte 3
    integer j;

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            st <= ST_IDLE; bc <= 4'd0; vlan <= 1'b0; ecat <= 1'b0; cmd <= 8'd0; tlo <= 8'd0; adp_lo <= 8'd0;
            dlen <= 11'd0; more <= 1'b0; match <= 1'b0; carry <= 1'b0; rd_any <= 1'b0; wr_any <= 1'b0;
            vld_q <= 1'b0; pa <= 16'd0; la <= 32'd0;
            o_sop <= 1'b0; o_vld <= 1'b0; o_dat <= 8'd0; o_eof <= 1'b0; o_err <= 1'b0;
            e_commit <= 1'b0; e_discard <= 1'b0; ev_puerr <= 1'b0;
            n_rm <= {(8*NM){1'b0}}; n_wm <= {(8*NM){1'b0}}; n_s <= {(3*NM){1'b0}}; n_b0 <= {(16*NM){1'b0}};
            n_last <= {NM{1'b0}}; n_lo <= {(2*NM){1'b0}}; n_hi <= {(2*NM){1'b0}};
            n_early <= 1'b0; n_direct <= 1'b0; n_rconf <= 1'b0; n_eaddr <= 16'd0; n_daddr <= 16'd0; n_v <= 1'b0;
            q_rm <= {(8*NM){1'b0}}; q_wm <= {(8*NM){1'b0}}; q_s <= {(3*NM){1'b0}}; q_b0 <= {(16*NM){1'b0}};
            q_last <= {NM{1'b0}}; q_lo <= {(2*NM){1'b0}}; q_hi <= {(2*NM){1'b0}};
            q_direct <= 1'b0; q_rconf <= 1'b0; q_daddr <= 16'd0; q_v <= 1'b0;
            cy_d <= {(8*NM){1'b0}}; cy_k <= {NM{1'b0}}; early_q <= 8'd0; early_k <= 1'b0;
            wacc <= {(8*NM){1'b0}}; wmsk <= {(8*NM){1'b0}}; wadr <= {(16*NM){1'b0}};
            w2_v <= 1'b0; w2_addr <= 16'd0; w2_data <= 8'd0; w2_mask <= 8'd0; rd_conf <= 1'b0; wr_conf <= 1'b0;
        end else begin
            o_sop <= i_sop; o_vld <= 1'b0; o_eof <= 1'b0; o_err <= 1'b0;
            e_commit <= 1'b0; e_discard <= 1'b0; ev_puerr <= 1'b0;
            vld_q <= i_vld;
            w2_v <= 1'b0;

            // the plans: worked out a byte ahead, handed on as the bytes come
            if (plan_now) begin
                n_rm <= c_rm; n_wm <= c_wm; n_s <= c_s; n_b0 <= c_b0; n_last <= c_last; n_lo <= c_lo; n_hi <= c_hi;
                n_early <= c_early; n_direct <= c_direct; n_rconf <= c_rconf; n_eaddr <= c_eaddr; n_daddr <= c_daddr;
                n_v <= 1'b1;
            end
            if (hand_on) begin
                q_rm <= n_rm; q_wm <= n_wm; q_s <= n_s; q_b0 <= n_b0; q_last <= n_last; q_lo <= n_lo; q_hi <= n_hi;
                q_direct <= n_direct; q_rconf <= n_rconf; q_daddr <= n_daddr; q_v <= n_v;
                n_v <= 1'b0;
            end
            // what the early fetch gives is there in the cycle after it
            if (vld_q) begin early_q <= mr_data; early_k <= mr_ok; end
            if (mw_en && mw_ok) wr_any <= 1'b1;
            if (mw_en && mw_full) wr_conf <= 1'b1;

            if (i_sop) begin
                st <= ST_MAC; bc <= 4'd0; vlan <= 1'b0; ecat <= 1'b0;
                n_v <= 1'b0; q_v <= 1'b0; wmsk <= {(8*NM){1'b0}};
            end

            if (i_vld && st != ST_IDLE && st != ST_KILL) begin
                if (kill) begin
                    o_eof <= 1'b1; o_err <= 1'b1; st <= ST_KILL;
                end else begin
                    o_vld <= 1'b1; o_dat <= d;
                end
                if (!kill) case (st)
                    ST_MAC: begin
                        if (bc == 4'd11) begin st <= ST_TYPE; bc <= 4'd0; end else bc <= bc + 4'd1;
                    end
                    ST_TYPE: begin
                        tlo <= i_dat;
                        if (bc == 4'd0) bc <= 4'd1;
                        else begin
                            bc <= 4'd0;
                            if ({tlo, i_dat} == 16'h88A4) st <= ST_EH;
                            else if ({tlo, i_dat} == 16'h8100 && !vlan) begin vlan <= 1'b1; st <= ST_VLAN; end
                            else st <= ST_PASS;
                        end
                    end
                    ST_VLAN: begin
                        if (bc == 4'd1) begin st <= ST_TYPE; bc <= 4'd0; end else bc <= 4'd1;
                    end
                    ST_EH: begin
                        if (bc == 4'd0) bc <= 4'd1;
                        else begin
                            bc <= 4'd0;
                            if (i_dat[7:4] == 4'd1) begin st <= ST_DG; ecat <= 1'b1; end
                            else st <= ST_PASS;
                        end
                    end
                    ST_DG: begin
                        bc <= bc + 4'd1;
                        case (bc)
                            4'd0: begin
                                cmd <= i_dat; rd_any <= 1'b0; wr_any <= 1'b0; match <= 1'b0;
                                rd_conf <= 1'b0; wr_conf <= 1'b0; n_v <= 1'b0; q_v <= 1'b0;
                                wmsk <= {(8*NM){1'b0}};
                            end
                            4'd2: begin adp_lo <= i_dat; la[7:0] <= i_dat; carry <= (i_dat == 8'hFF); end
                            4'd3: begin
                                la[15:8] <= i_dat;
                                match <= c_bc ? 1'b1
                                       : c_pos ? (adp_in == 16'd0)
                                       : ((adp_in == station_addr) || (alias_en && adp_in == station_alias));
                            end
                            4'd4: begin pa[7:0] <= i_dat; la[23:16] <= i_dat; end
                            4'd5: begin pa[15:8] <= i_dat; la[31:24] <= i_dat; end
                            4'd6: dlen[7:0] <= i_dat;
                            4'd7: begin dlen[10:8] <= i_dat[2:0]; more <= i_dat[7]; end
                            4'd9: begin
                                bc <= 4'd0;
                                st <= (dlen == 11'd0) ? ST_WKC : ST_DATA;
                            end
                            default: ;
                        endcase
                    end
                    ST_DATA: begin
                        if (q_v) begin
                            if (|r_mask) rd_any <= 1'b1;
                            if (q_rconf) rd_conf <= 1'b1;
                            if (w_conf) wr_conf <= 1'b1;
                            // each mapping's high physical byte is the next byte's low one
                            for (j = 0; j < NM; j = j + 1)
                                if (q_hi[2*j +: 2] != FROM_NONE) begin
                                    cy_d[8*j +: 8] <= hi_d_m[8*j +: 8]; cy_k[j] <= hi_k_m[j];
                                end
                            wacc <= wacc_n; wmsk <= wmsk_n; wadr <= wadr_n;
                            if (i2_v) begin
                                w2_v <= 1'b1; w2_addr <= i2_addr; w2_data <= i2_data; w2_mask <= i2_mask;
                            end
                        end
                        pa <= pa + 16'd1; la <= la + 32'd1; dlen <= dlen - 11'd1;
                        if (dlen == 11'd1) begin st <= ST_WKC; bc <= 4'd0; end
                    end
                    ST_WKC: begin
                        carry <= sum[8];
                        if (bc == 4'd0) bc <= 4'd1;
                        else begin bc <= 4'd0; st <= more ? ST_DG : ST_PASS; end
                    end
                    default: ;
                endcase
            end

            if (i_eof) begin
                st <= ST_IDLE;
                if (st != ST_KILL) begin o_eof <= 1'b1; o_err <= i_err; end
                // what the frame wrote counts only if it came whole and its
                // datagrams were whole
                if (!i_err && (st == ST_PASS)) e_commit <= ecat;
                else e_discard <= 1'b1;
                if (i_err || (ecat && st != ST_PASS)) ev_puerr <= 1'b1;
            end
        end
endmodule
`default_nettype wire
