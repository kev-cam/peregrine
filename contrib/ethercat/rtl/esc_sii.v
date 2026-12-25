// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
// The slave information interface: master of the I2C EEPROM.
//
// After reset it reads words 0 to 7, the controller's own configuration, and
// checks their checksum (x^8 + x^2 + x + 1 over the low 14 bytes, starting from
// 0xFF, against the low byte of word 7).  After that it reads four bytes or
// writes one word at a word address when the register interface asks.
//
// SCL is driven both ways: one master, and a device that does not hold the
// clock.  SDA is open drain.  DIV clock periods are a quarter of an SCL period.
`default_nettype none
module esc_sii #(
    parameter DIV = 62,                 // 25 MHz / (4 x 62) = 101 kHz
    parameter POLLS = 2000              // tries for the device to answer after a write
) (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        ee_size,         // 1: two address bytes; 0: one, the rest in the device address
    input  wire        cmd_rd,
    input  wire        cmd_wr,
    input  wire        cmd_reload,
    input  wire [31:0] addr,            // word address
    input  wire [15:0] wdata,
    output wire        busy,
    output reg         rd_done,
    output reg  [31:0] rdata,
    output reg         nack,            // one cycle: the device did not answer
    output reg         loaded,
    output reg         cksum_err,
    output reg         cfg_load,
    output reg  [15:0] cfg_w0,
    output reg  [15:0] cfg_w1,
    output reg  [15:0] cfg_w3,
    output reg  [15:0] cfg_w4,
    output reg         scl,
    output reg         sda_oe,          // 1: pull SDA low
    input  wire        sda_i
);
    localparam J_NONE = 3'd0, J_LOAD = 3'd1, J_READ = 3'd2, J_WRITE = 3'd3, J_POLL = 3'd4, J_BOOT = 3'd5;
    localparam P_IDLE = 3'd0, P_START = 3'd1, P_BYTE = 3'd2, P_STOP = 3'd3, P_NEXT = 3'd4, P_GAP = 3'd5;

    reg [2:0]  job, ph;
    reg [3:0]  step;
    reg [15:0] qt;                      // quarter timer
    reg [1:0]  q;
    reg [3:0]  bitn;                    // 8 down to 0: 0 is the acknowledge
    reg [7:0]  sh;
    reg        rx, last_rx, ack_bad, restart;
    reg [4:0]  nleft;
    reg [15:0] baddr;                   // byte address in the device
    reg [15:0] wd;
    reg [11:0] polls;
    reg [7:0]  crc;
    reg [7:0]  lbuf [0:15];
    reg [4:0]  lidx;

    assign busy = (job != J_NONE);
    wire qtick = (qt == 16'd0);
    wire [7:0] dev_w = ee_size ? 8'hA0 : {4'b1010, baddr[10:8], 1'b0};

    function [7:0] crc8(input [7:0] c, input [7:0] dd);
        integer i; reg [7:0] r;
        begin
            r = c ^ dd;
            for (i = 0; i < 8; i = i + 1) r = r[7] ? ({r[6:0], 1'b0} ^ 8'h07) : {r[6:0], 1'b0};
            crc8 = r;
        end
    endfunction

    integer n;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            job <= J_BOOT; ph <= P_IDLE; step <= 4'd0; qt <= 16'd0; q <= 2'd0; bitn <= 4'd0; sh <= 8'd0;
            rx <= 1'b0; last_rx <= 1'b0; ack_bad <= 1'b0; restart <= 1'b0; nleft <= 5'd0; baddr <= 16'd0;
            wd <= 16'd0; polls <= 12'd0; crc <= 8'hFF; lidx <= 5'd0;
            rd_done <= 1'b0; rdata <= 32'd0; nack <= 1'b0; loaded <= 1'b0; cksum_err <= 1'b0; cfg_load <= 1'b0;
            cfg_w0 <= 16'd0; cfg_w1 <= 16'd0; cfg_w3 <= 16'd0; cfg_w4 <= 16'd0;
            scl <= 1'b1; sda_oe <= 1'b0;
            for (n = 0; n < 16; n = n + 1) lbuf[n] <= 8'd0;
        end else begin
            rd_done <= 1'b0; nack <= 1'b0; cfg_load <= 1'b0;
            qt <= qtick ? (DIV - 1) : (qt - 16'd1);

            // a job is taken when none is running
            if (job == J_NONE) begin
                step <= 4'd0; ph <= P_NEXT; ack_bad <= 1'b0;
                if (cmd_reload) begin job <= J_LOAD; baddr <= 16'd0; nleft <= 5'd16; lidx <= 5'd0; crc <= 8'hFF; end
                else if (cmd_rd) begin job <= J_READ; baddr <= {addr[14:0], 1'b0}; nleft <= 5'd4; lidx <= 5'd0; end
                else if (cmd_wr) begin job <= J_WRITE; baddr <= {addr[14:0], 1'b0}; wd <= wdata; end
            end else if (job == J_BOOT) begin
                // a few SCL periods after reset before the first access
                if (qtick) begin
                    polls <= polls + 12'd1;
                    if (polls == 12'd15) begin
                        job <= J_LOAD; baddr <= 16'd0; nleft <= 5'd16; lidx <= 5'd0; crc <= 8'hFF;
                        step <= 4'd0; ph <= P_NEXT; ack_bad <= 1'b0; polls <= 12'd0;
                    end
                end
            end else case (ph)
                // ------------------------------------------------ what comes next
                P_NEXT: begin
                    q <= 2'd0; bitn <= 4'd8; rx <= 1'b0; restart <= 1'b0; step <= step + 4'd1;
                    if (ack_bad) begin
                        ph <= P_STOP;
                    end else if (job == J_POLL) case (step)
                        4'd0: ph <= P_START;
                        4'd1: begin sh <= dev_w; ph <= P_BYTE; end
                        default: ph <= P_STOP;
                    endcase else case (step)
                        4'd0: ph <= P_START;
                        4'd1: begin sh <= dev_w; ph <= P_BYTE; end
                        4'd2: begin
                            if (ee_size) begin sh <= baddr[15:8]; ph <= P_BYTE; end
                            else ph <= P_NEXT;
                        end
                        4'd3: begin sh <= baddr[7:0]; ph <= P_BYTE; end
                        4'd4: begin
                            if (job == J_WRITE) begin sh <= wd[7:0]; ph <= P_BYTE; end
                            else begin restart <= 1'b1; ph <= P_START; end
                        end
                        4'd5: begin
                            sh <= (job == J_WRITE) ? wd[15:8] : (dev_w | 8'h01); ph <= P_BYTE;
                        end
                        4'd6: begin
                            if (job == J_WRITE) ph <= P_STOP;
                            else begin rx <= 1'b1; last_rx <= (nleft == 5'd1); sh <= 8'hFF; ph <= P_BYTE;
                                       step <= (nleft == 5'd1) ? 4'd7 : 4'd6; nleft <= nleft - 5'd1; end
                        end
                        default: ph <= P_STOP;
                    endcase
                end
                // ------------------------------------------------ start
                // from idle both lines are high; a repeated start first lets SDA
                // go high while SCL is low
                P_START: if (qtick) begin
                    q <= q + 2'd1;
                    case (q)
                        2'd0: begin sda_oe <= 1'b0; if (!restart) scl <= 1'b1; end
                        2'd1: scl <= 1'b1;
                        2'd2: sda_oe <= 1'b1;
                        2'd3: begin scl <= 1'b0; ph <= P_NEXT; end
                    endcase
                end
                // ------------------------------------------------ eight bits and the acknowledge
                P_BYTE: if (qtick) begin
                    q <= q + 2'd1;
                    case (q)
                        2'd0: begin
                            scl <= 1'b0;
                            if (bitn != 4'd0) sda_oe <= rx ? 1'b0 : ~sh[7];
                            else sda_oe <= rx ? ~last_rx : 1'b0;        // acknowledge all but the last byte read
                        end
                        2'd1: scl <= 1'b1;
                        2'd2: begin
                            if (bitn != 4'd0) sh <= {sh[6:0], sda_i};
                            else if (!rx && sda_i) ack_bad <= 1'b1;
                        end
                        2'd3: begin
                            scl <= 1'b0;
                            if (bitn == 4'd0) begin
                                ph <= P_NEXT;
                                if (rx) begin
                                    if (job == J_LOAD) begin
                                        lbuf[lidx[3:0]] <= sh;
                                        if (lidx < 5'd14) crc <= crc8(crc, sh);
                                    end else rdata <= {sh, rdata[31:8]};
                                    lidx <= lidx + 5'd1;
                                end
                            end else bitn <= bitn - 4'd1;
                        end
                    endcase
                end
                // ------------------------------------------------ stop
                P_STOP: if (qtick) begin
                    q <= q + 2'd1;
                    case (q)
                        2'd0: begin scl <= 1'b0; sda_oe <= 1'b1; end
                        2'd1: scl <= 1'b1;
                        2'd2: sda_oe <= 1'b0;
                        2'd3: ph <= P_GAP;
                    endcase
                end
                // ------------------------------------------------ the job is over, or tries again
                P_GAP: if (qtick) begin
                    q <= q + 2'd1;
                    if (q == 2'd3) begin
                        ph <= P_IDLE; job <= J_NONE;
                        case (job)
                            J_LOAD: begin
                                if (ack_bad) begin loaded <= 1'b0; nack <= 1'b1; end
                                else if (crc != lbuf[14]) begin loaded <= 1'b0; cksum_err <= 1'b1; end
                                else begin
                                    loaded <= 1'b1; cksum_err <= 1'b0; cfg_load <= 1'b1;
                                    cfg_w0 <= {lbuf[1], lbuf[0]}; cfg_w1 <= {lbuf[3], lbuf[2]};
                                    cfg_w3 <= {lbuf[7], lbuf[6]}; cfg_w4 <= {lbuf[9], lbuf[8]};
                                end
                            end
                            J_READ: begin if (ack_bad) nack <= 1'b1; else rd_done <= 1'b1; end
                            J_WRITE: begin
                                if (ack_bad) nack <= 1'b1;
                                else begin job <= J_POLL; step <= 4'd0; ph <= P_NEXT; polls <= 12'd0; end
                            end
                            J_POLL: begin
                                // the device answers again when it has written the word
                                if (ack_bad) begin
                                    if (polls == POLLS) nack <= 1'b1;
                                    else begin job <= J_POLL; step <= 4'd0; ph <= P_NEXT; ack_bad <= 1'b0;
                                               polls <= polls + 12'd1; end
                                end
                            end
                            default: ;
                        endcase
                    end
                end
                default: ph <= P_NEXT;
            endcase
        end
endmodule
`default_nettype wire
