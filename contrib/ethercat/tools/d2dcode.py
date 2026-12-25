# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The line code of the die-to-die link, and the Verilog that holds it.

Each 25 MHz cycle one symbol of six bits crosses: the four data bits, DV and
ER of an MII.  It goes as a word of eight bits, four of them ones, so the
line has no DC content and any single wrong bit is seen (the word is no
longer balanced).  Eight bits a cycle is 200 Mb/s, eight times the reference.

Symbols:  DV=1         32 words: ER and the data, as they are
          DV=0, ER=1   16 words: the data, as it is
          DV=0, ER=0   the idle word; the data is not carried (an MII says
                       nothing with it) and comes out as zero
Besides the idle word there are three more that are not data:
          TRAIN  the training pattern, 0x33: on the line 1100 1100, every
                 pair of successive bits equally often.  It reads the same
                 from four bit positions, so it is known before the words'
                 boundary is.
          SYNC   sent by an end whose receiver has bit lock but no word
                 boundary yet
          TREQ   an idle word that asks the other end for a training burst
IDLE, SYNC and TREQ are from different rotation classes of eight, so that a
receiver that shifts through the eight bit positions finds each at exactly
one.

python3 tools/d2dcode.py > rtl/d2d_code.vh
"""


def ones(w):
    return bin(w).count("1")


def rot(w, r):
    return ((w >> r) | (w << (8 - r))) & 0xFF


def orbit(w):
    return sorted({rot(w, r) for r in range(8)})


def edge_runs(w):
    b = [(w >> i) & 1 for i in range(8)]                # bit 0 goes first
    lead = next(i for i in range(8) if b[i] != b[0])
    trail = next(i for i in range(8) if b[7 - i] != b[7])
    return lead, trail


def inner_run(w):
    b = [(w >> i) & 1 for i in range(8)]
    best = run = 1
    for i in range(1, 8):
        run = run + 1 if b[i] == b[i - 1] else 1
        best = max(best, run)
    return best


BALANCED = [w for w in range(256) if ones(w) == 4]
TRAIN = 0x33
TRAINS = orbit(TRAIN)                                    # 0x33 0x66 0x99 0xCC


def transitions(w):
    """Changes of level in the word when it is sent again and again."""
    return sum(((w >> i) ^ (w >> ((i + 1) % 8))) & 1 for i in range(8))


# the rotation classes of eight, those with most changes of level first: idle
# is what the line carries most of the time, and the receiver's timing lives
# on changes of level
_full = sorted({tuple(orbit(w)) for w in BALANCED if len(orbit(w)) == 8}, key=lambda c: (-transitions(c[0]), c))


def _pick(cls):
    """Of a rotation class, the word with the shortest runs at its ends."""
    return min(cls, key=lambda w: (max(edge_runs(w)), inner_run(w), w))


IDLE, SYNC, TREQ = _pick(_full[0]), _pick(_full[1]), _pick(_full[2])
_taken = set(TRAINS) | {IDLE, SYNC, TREQ, 0x0F, 0xF0}
_free = sorted((w for w in BALANCED if w not in _taken), key=lambda w: (max(edge_runs(w)), inner_run(w), w))
DATA = _free[:48]


def index(er, dv, d):
    """A symbol's place among the 48 data words, or None for idle."""
    if dv:
        return (16 if er else 0) + d
    return 32 + d if er else None


def encode(er, dv, d):
    i = index(er, dv, d)
    return IDLE if i is None else DATA[i]


def decode(w):
    """(kind, er, dv, d): kind is 'data', 'idle', 'sync', 'treq', 'train' or 'bad'."""
    if w in DATA:
        i = DATA.index(w)
        if i < 32:
            return "data", i >> 4, 1, i & 15
        return "data", 1, 0, i & 15
    if w == IDLE:
        return "idle", 0, 0, 0
    if w == SYNC:
        return "sync", 0, 0, 0
    if w == TREQ:
        return "treq", 0, 0, 0
    if w in TRAINS:
        return "train", 0, 0, 0
    return "bad", 0, 0, 0


def longest_run():
    """The longest run of equal bits any two words in succession can put on the line."""
    words = DATA + [IDLE, SYNC, TREQ] + TRAINS
    best = 0
    for a in words:
        for b in words:
            bits = [(a >> i) & 1 for i in range(8)] + [(b >> i) & 1 for i in range(8)]
            run = 1
            for i in range(1, 16):
                run = run + 1 if bits[i] == bits[i - 1] else 1
                best = max(best, run)
    return best


def verilog():
    out = ["// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0", "// SPDX-FileCopyrightText: 2026 D. Kevin Cameron",
           "// Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.",
           "// The die-to-die line code.  Written by tools/d2dcode.py: change it there.",
           "localparam [7:0] K_IDLE = 8'h%02X, K_SYNC = 8'h%02X, K_TREQ = 8'h%02X, K_TRAIN = 8'h%02X;" % (
               IDLE, SYNC, TREQ, TRAIN),
           "// a symbol {ER, DV, data} to its word",
           "function [7:0] d2d_enc(input [5:0] s);",
           "    case (s)"]
    for er in (0, 1):
        for dv in (0, 1):
            for d in range(16):
                if index(er, dv, d) is not None:
                    out.append("        6'h%02X: d2d_enc = 8'h%02X;" % ((er << 5) | (dv << 4) | d, encode(er, dv, d)))
    out += ["        default: d2d_enc = K_IDLE;", "    endcase", "endfunction",
            "// a word to {kind, ER, DV, data}: kind 0 data, 1 idle, 2 sync, 3 request, 4 training, 7 not a word",
            "function [8:0] d2d_dec(input [7:0] w);",
            "    case (w)"]
    kinds = dict(data=0, idle=1, sync=2, treq=3, train=4)
    for w in range(256):
        kind, er, dv, d = decode(w)
        if kind != "bad":
            out.append("        8'h%02X: d2d_dec = {3'd%d, 1'b%d, 1'b%d, 4'h%X};" % (w, kinds[kind], er, dv, d))
    out += ["        default: d2d_dec = {3'd7, 6'd0};", "    endcase", "endfunction", ""]
    return "\n".join(out)


if __name__ == "__main__":
    import sys
    sys.stdout.write(verilog())
    sys.stderr.write("idle %02x (%d changes of level a word)  sync %02x  request %02x  training %02x; "
                     "longest run on the line %d bits\n" % (IDLE, transitions(IDLE), SYNC, TREQ, TRAIN, longest_run()))
