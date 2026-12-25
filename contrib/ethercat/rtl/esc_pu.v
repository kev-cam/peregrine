// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
// The EtherCAT processing unit.
//
// Frames pass through it one cycle late and are changed as they pass: read
// data put in, the position address counted up, the working counter added
// to, the event bits ORed into the IRQ field.  It never holds a frame back.
//
// For each data byte it asks the memory for the byte one cycle ahead (mem_re,
// mem_ra) and writes the incoming byte in the byte's own cycle (mem_we,
// mem_wa): a read-write command reads the old value and then writes the new.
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
    input  wire [9*NF-1:0]  fm_bits,
    input  wire [2*NF-1:0]  fm_type,
    input  wire [NF-1:0]    fm_act,
    output wire        mem_re,
    output wire [15:0] mem_ra,
    input  wire [7:0]  mem_rdata,
    input  wire        mem_rok,
    output wire        mem_we,
    output wire [15:0] mem_wa,
    output wire [7:0]  mem_wd,
    input  wire        mem_wok,
    output reg         e_commit,
    output reg         e_discard,
    output reg         ev_puerr,
    output wire        busy
);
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

    // FMMUs: by the byte.  One that is set to begin or end inside a byte does
    // not match, and the feature register says the mapping is by the byte.
    reg        f_rd, f_wr;
    reg [15:0] f_rpa, f_wpa;
    reg [31:0] f_rel;
    integer k;
    always @* begin
        f_rd = 1'b0; f_wr = 1'b0; f_rpa = 16'd0; f_wpa = 16'd0; f_rel = 32'd0;
        for (k = NF - 1; k >= 0; k = k - 1) begin
            f_rel = la - fm_ls[32*k +: 32];
            if (fm_act[k] && fm_bits[9*k +: 9] == 9'b000_111_000 && la >= fm_ls[32*k +: 32] &&
                f_rel < {16'd0, fm_len[16*k +: 16]}) begin
                if (fm_type[2*k])     begin f_rd = 1'b1; f_rpa = fm_ps[16*k +: 16] + f_rel[15:0]; end
                if (fm_type[2*k + 1]) begin f_wr = 1'b1; f_wpa = fm_ps[16*k +: 16] + f_rel[15:0]; end
            end
        end
    end

    wire want_rd = c_log ? (f_rd && (cmd != LWR)) : p_rd;
    wire want_wr = c_log ? (f_wr && (cmd != LRD)) : p_wr;
    wire in_data = (st == ST_DATA);

    assign mem_re = vld_q && in_data && want_rd;
    assign mem_ra = c_log ? f_rpa : pa;
    assign mem_we = i_vld && in_data && want_wr;
    assign mem_wa = c_log ? f_wpa : pa;
    assign mem_wd = i_dat;

    // the working counter: one for a read, one for a write, and two for the
    // write of a command that does both
    wire [1:0] wkc_inc = {1'b0, rd_any} + (wr_any ? (c_rw ? 2'd2 : 2'd1) : 2'd0);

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
            ST_DATA: if (want_rd && mem_rok)
                         d = ((cmd == BRD) || (cmd == BRW)) ? (i_dat | mem_rdata) : mem_rdata;
            ST_WKC: begin
                sum = (bc == 4'd0) ? ({1'b0, i_dat} + {7'd0, wkc_inc}) : ({1'b0, i_dat} + {8'd0, carry});
                d = sum[7:0];
            end
            default: ;
        endcase
    end

    wire [15:0] adp_in = {i_dat, adp_lo};          // complete with header byte 3

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            st <= ST_IDLE; bc <= 4'd0; vlan <= 1'b0; ecat <= 1'b0; cmd <= 8'd0; tlo <= 8'd0; adp_lo <= 8'd0;
            dlen <= 11'd0; more <= 1'b0; match <= 1'b0; carry <= 1'b0; rd_any <= 1'b0; wr_any <= 1'b0;
            vld_q <= 1'b0; pa <= 16'd0; la <= 32'd0;
            o_sop <= 1'b0; o_vld <= 1'b0; o_dat <= 8'd0; o_eof <= 1'b0; o_err <= 1'b0;
            e_commit <= 1'b0; e_discard <= 1'b0; ev_puerr <= 1'b0;
        end else begin
            o_sop <= i_sop; o_vld <= 1'b0; o_eof <= 1'b0; o_err <= 1'b0;
            e_commit <= 1'b0; e_discard <= 1'b0; ev_puerr <= 1'b0;
            vld_q <= i_vld;

            if (i_sop) begin st <= ST_MAC; bc <= 4'd0; vlan <= 1'b0; ecat <= 1'b0; end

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
                            4'd0: begin cmd <= i_dat; rd_any <= 1'b0; wr_any <= 1'b0; match <= 1'b0; end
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
                        if (want_rd && mem_rok) rd_any <= 1'b1;
                        if (want_wr && mem_wok) wr_any <= 1'b1;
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
