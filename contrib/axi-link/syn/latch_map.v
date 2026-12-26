// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// SPDX-FileCopyrightText: 2026 D. Kevin Cameron
// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
// The latch of the clock gate (transparent while the clock is low), as the PDK's cell.
module \$_DLATCH_N_ (input E, input D, output Q);
    sg13g2_dllrq_1 _TECHMAP_REPLACE_ (.D(D), .GATE_N(E), .RESET_B(1'b1), .Q(Q));
endmodule
