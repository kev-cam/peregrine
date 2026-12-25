// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
// The die-to-die line code.  Written by tools/d2dcode.py: change it there.
localparam [7:0] K_IDLE = 8'h56, K_SYNC = 8'h5A, K_TREQ = 8'h4D, K_TRAIN = 8'h33;
// a symbol {ER, DV, data} to its word
function [7:0] d2d_enc(input [5:0] s);
    case (s)
        6'h10: d2d_enc = 8'h55;
        6'h11: d2d_enc = 8'hAA;
        6'h12: d2d_enc = 8'h59;
        6'h13: d2d_enc = 8'h65;
        6'h14: d2d_enc = 8'h69;
        6'h15: d2d_enc = 8'h6A;
        6'h16: d2d_enc = 8'h95;
        6'h17: d2d_enc = 8'h96;
        6'h18: d2d_enc = 8'h9A;
        6'h19: d2d_enc = 8'hA5;
        6'h1A: d2d_enc = 8'hA6;
        6'h1B: d2d_enc = 8'hA9;
        6'h1C: d2d_enc = 8'hB2;
        6'h1D: d2d_enc = 8'h4E;
        6'h1E: d2d_enc = 8'h71;
        6'h1F: d2d_enc = 8'h72;
        6'h20: d2d_enc = 8'hD4;
        6'h21: d2d_enc = 8'h2E;
        6'h22: d2d_enc = 8'h39;
        6'h23: d2d_enc = 8'h3A;
        6'h24: d2d_enc = 8'h5C;
        6'h25: d2d_enc = 8'h63;
        6'h26: d2d_enc = 8'h74;
        6'h27: d2d_enc = 8'h8B;
        6'h28: d2d_enc = 8'h9C;
        6'h29: d2d_enc = 8'hA3;
        6'h2A: d2d_enc = 8'hC5;
        6'h2B: d2d_enc = 8'hC6;
        6'h2C: d2d_enc = 8'hD1;
        6'h2D: d2d_enc = 8'h3C;
        6'h2E: d2d_enc = 8'hC3;
        6'h2F: d2d_enc = 8'h17;
        6'h30: d2d_enc = 8'h8D;
        6'h31: d2d_enc = 8'h8E;
        6'h32: d2d_enc = 8'hB1;
        6'h33: d2d_enc = 8'h2B;
        6'h34: d2d_enc = 8'h2D;
        6'h35: d2d_enc = 8'h35;
        6'h36: d2d_enc = 8'h36;
        6'h37: d2d_enc = 8'h4B;
        6'h38: d2d_enc = 8'h53;
        6'h39: d2d_enc = 8'h6C;
        6'h3A: d2d_enc = 8'h93;
        6'h3B: d2d_enc = 8'hAC;
        6'h3C: d2d_enc = 8'hB4;
        6'h3D: d2d_enc = 8'hC9;
        6'h3E: d2d_enc = 8'hCA;
        6'h3F: d2d_enc = 8'hD2;
        default: d2d_enc = K_IDLE;
    endcase
endfunction
// a word to {kind, ER, DV, data}: kind 0 data, 1 idle, 2 sync, 3 request, 4 training, 7 not a word
function [8:0] d2d_dec(input [7:0] w);
    case (w)
        8'h17: d2d_dec = {3'd0, 1'b1, 1'b0, 4'hF};
        8'h2B: d2d_dec = {3'd0, 1'b1, 1'b1, 4'h3};
        8'h2D: d2d_dec = {3'd0, 1'b1, 1'b1, 4'h4};
        8'h2E: d2d_dec = {3'd0, 1'b1, 1'b0, 4'h1};
        8'h33: d2d_dec = {3'd4, 1'b0, 1'b0, 4'h0};
        8'h35: d2d_dec = {3'd0, 1'b1, 1'b1, 4'h5};
        8'h36: d2d_dec = {3'd0, 1'b1, 1'b1, 4'h6};
        8'h39: d2d_dec = {3'd0, 1'b1, 1'b0, 4'h2};
        8'h3A: d2d_dec = {3'd0, 1'b1, 1'b0, 4'h3};
        8'h3C: d2d_dec = {3'd0, 1'b1, 1'b0, 4'hD};
        8'h4B: d2d_dec = {3'd0, 1'b1, 1'b1, 4'h7};
        8'h4D: d2d_dec = {3'd3, 1'b0, 1'b0, 4'h0};
        8'h4E: d2d_dec = {3'd0, 1'b0, 1'b1, 4'hD};
        8'h53: d2d_dec = {3'd0, 1'b1, 1'b1, 4'h8};
        8'h55: d2d_dec = {3'd0, 1'b0, 1'b1, 4'h0};
        8'h56: d2d_dec = {3'd1, 1'b0, 1'b0, 4'h0};
        8'h59: d2d_dec = {3'd0, 1'b0, 1'b1, 4'h2};
        8'h5A: d2d_dec = {3'd2, 1'b0, 1'b0, 4'h0};
        8'h5C: d2d_dec = {3'd0, 1'b1, 1'b0, 4'h4};
        8'h63: d2d_dec = {3'd0, 1'b1, 1'b0, 4'h5};
        8'h65: d2d_dec = {3'd0, 1'b0, 1'b1, 4'h3};
        8'h66: d2d_dec = {3'd4, 1'b0, 1'b0, 4'h0};
        8'h69: d2d_dec = {3'd0, 1'b0, 1'b1, 4'h4};
        8'h6A: d2d_dec = {3'd0, 1'b0, 1'b1, 4'h5};
        8'h6C: d2d_dec = {3'd0, 1'b1, 1'b1, 4'h9};
        8'h71: d2d_dec = {3'd0, 1'b0, 1'b1, 4'hE};
        8'h72: d2d_dec = {3'd0, 1'b0, 1'b1, 4'hF};
        8'h74: d2d_dec = {3'd0, 1'b1, 1'b0, 4'h6};
        8'h8B: d2d_dec = {3'd0, 1'b1, 1'b0, 4'h7};
        8'h8D: d2d_dec = {3'd0, 1'b1, 1'b1, 4'h0};
        8'h8E: d2d_dec = {3'd0, 1'b1, 1'b1, 4'h1};
        8'h93: d2d_dec = {3'd0, 1'b1, 1'b1, 4'hA};
        8'h95: d2d_dec = {3'd0, 1'b0, 1'b1, 4'h6};
        8'h96: d2d_dec = {3'd0, 1'b0, 1'b1, 4'h7};
        8'h99: d2d_dec = {3'd4, 1'b0, 1'b0, 4'h0};
        8'h9A: d2d_dec = {3'd0, 1'b0, 1'b1, 4'h8};
        8'h9C: d2d_dec = {3'd0, 1'b1, 1'b0, 4'h8};
        8'hA3: d2d_dec = {3'd0, 1'b1, 1'b0, 4'h9};
        8'hA5: d2d_dec = {3'd0, 1'b0, 1'b1, 4'h9};
        8'hA6: d2d_dec = {3'd0, 1'b0, 1'b1, 4'hA};
        8'hA9: d2d_dec = {3'd0, 1'b0, 1'b1, 4'hB};
        8'hAA: d2d_dec = {3'd0, 1'b0, 1'b1, 4'h1};
        8'hAC: d2d_dec = {3'd0, 1'b1, 1'b1, 4'hB};
        8'hB1: d2d_dec = {3'd0, 1'b1, 1'b1, 4'h2};
        8'hB2: d2d_dec = {3'd0, 1'b0, 1'b1, 4'hC};
        8'hB4: d2d_dec = {3'd0, 1'b1, 1'b1, 4'hC};
        8'hC3: d2d_dec = {3'd0, 1'b1, 1'b0, 4'hE};
        8'hC5: d2d_dec = {3'd0, 1'b1, 1'b0, 4'hA};
        8'hC6: d2d_dec = {3'd0, 1'b1, 1'b0, 4'hB};
        8'hC9: d2d_dec = {3'd0, 1'b1, 1'b1, 4'hD};
        8'hCA: d2d_dec = {3'd0, 1'b1, 1'b1, 4'hE};
        8'hCC: d2d_dec = {3'd4, 1'b0, 1'b0, 4'h0};
        8'hD1: d2d_dec = {3'd0, 1'b1, 1'b0, 4'hC};
        8'hD2: d2d_dec = {3'd0, 1'b1, 1'b1, 4'hF};
        8'hD4: d2d_dec = {3'd0, 1'b1, 1'b0, 4'h0};
        default: d2d_dec = {3'd7, 6'd0};
    endcase
endfunction
