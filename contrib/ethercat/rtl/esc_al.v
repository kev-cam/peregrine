// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
// The application layer state machine, in hardware: Init, Pre-Operational,
// Safe-Operational, Operational.  For a device with no microcontroller and no
// mailbox: it answers the master's AL control requests, checks the two process
// data SyncManagers against what the application says it has, and falls back
// to Safe-Operational with an error when the outputs' watchdog runs out.
// Bootstrap is not supported.
//
// With device emulation set in the EEPROM (0x0141 bit 0) AL status simply
// follows AL control, as the registers alone would do it.
`default_nettype none
module esc_al #(
    parameter NS = 4,
    parameter SM_OUT = 0,               // the outputs' SyncManager
    parameter SM_IN = 1,                // the inputs'
    parameter OP_WAIT = 25              // 2^OP_WAIT clock periods to wait for the first outputs
) (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [15:0] al_ctrl,
    input  wire        al_ctrl_evt,
    output reg         al_evt_clr,
    input  wire        dev_emul,
    input  wire [16*NS-1:0] sm_len,
    input  wire [8*NS-1:0]  sm_ctrl,
    input  wire [NS-1:0]    sm_en,
    input  wire [NS-1:0]    sm_wr_evt,
    input  wire [15:0] app_out_len,     // bytes of outputs the application takes; 0: none
    input  wire [15:0] app_in_len,      // bytes of inputs it gives
    input  wire        wd_pd_ok,
    input  wire        wd_pd_en,
    output wire [15:0] al_status,
    output reg  [15:0] al_code,
    output wire        op               // Operational: the outputs may be used
);
    localparam INIT = 4'd1, PREOP = 4'd2, BOOT = 4'd3, SAFEOP = 4'd4, OPER = 4'd8;
    reg [3:0] state;
    reg       err, op_pend;
    reg [OP_WAIT:0] tmr;

    assign al_status = {11'd0, err, state};
    assign op = (state == OPER);

    // the outputs' SyncManager: written by the master, buffered, of the
    // application's length; or disabled when there are no outputs
    wire [7:0]  oc = sm_ctrl[8*SM_OUT +: 8];
    wire [7:0]  ic = sm_ctrl[8*SM_IN +: 8];
    wire out_ok = (app_out_len == 16'd0) ? !sm_en[SM_OUT]
                : (sm_en[SM_OUT] && sm_len[16*SM_OUT +: 16] == app_out_len && oc[3:0] == 4'b0100);
    wire in_ok  = (app_in_len == 16'd0) ? !sm_en[SM_IN]
                : (sm_en[SM_IN] && sm_len[16*SM_IN +: 16] == app_in_len && ic[3:0] == 4'b0000);
    wire wd_used = wd_pd_en && (app_out_len != 16'd0) && oc[6];

    wire [3:0] req = al_ctrl[3:0];
    wire       ack = al_ctrl[4];

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            state <= INIT; err <= 1'b0; op_pend <= 1'b0; al_code <= 16'd0; al_evt_clr <= 1'b0;
            tmr <= {(OP_WAIT+1){1'b0}};
        end else begin
            al_evt_clr <= 1'b0;
            if (al_ctrl_evt) begin
                al_evt_clr <= 1'b1; op_pend <= 1'b0;
                if (dev_emul) begin
                    state <= req; err <= 1'b0; al_code <= 16'd0;
                end else if (err && !ack && req != INIT) begin
                    // an error has to be acknowledged before anything but Init is taken
                end else begin
                    err <= 1'b0; al_code <= 16'd0;
                    case (req)
                        INIT: state <= INIT;
                        PREOP: state <= PREOP;
                        SAFEOP: begin
                            if (state == INIT) begin err <= 1'b1; al_code <= 16'h0011; end
                            else if (!out_ok) begin state <= PREOP; err <= 1'b1; al_code <= 16'h001D; end
                            else if (!in_ok)  begin state <= PREOP; err <= 1'b1; al_code <= 16'h001E; end
                            else state <= SAFEOP;
                        end
                        OPER: begin
                            if (state == INIT || state == PREOP) begin err <= 1'b1; al_code <= 16'h0011; end
                            else if (!out_ok) begin state <= PREOP; err <= 1'b1; al_code <= 16'h001D; end
                            else if (!in_ok)  begin state <= PREOP; err <= 1'b1; al_code <= 16'h001E; end
                            else if (state == OPER) ;
                            else if (wd_used && !wd_pd_ok) begin
                                op_pend <= 1'b1; tmr <= {(OP_WAIT+1){1'b0}};   // wait for the first outputs
                            end else state <= OPER;
                        end
                        BOOT: begin
                            err <= 1'b1; al_code <= (state == INIT) ? 16'h0013 : 16'h0011;
                        end
                        default: begin err <= 1'b1; al_code <= 16'h0012; end
                    endcase
                end
            end else if (op_pend) begin
                tmr <= tmr + 1'b1;
                if (sm_wr_evt[SM_OUT]) begin state <= OPER; op_pend <= 1'b0; end
                else if (tmr[OP_WAIT]) begin op_pend <= 1'b0; err <= 1'b1; al_code <= 16'h001B; end
            end else if (state == OPER && wd_used && !wd_pd_ok && !dev_emul) begin
                state <= SAFEOP; err <= 1'b1; al_code <= 16'h001B;         // the outputs' watchdog ran out
            end
        end
endmodule
`default_nettype wire
