# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The test pattern an IP can make for itself (`--pattern`).

A pseudo-random sequence of the usual kind: each bit is made from two
earlier ones, `order` and `tap` places back, and the sequence comes round
after 2**order - 1 bits.  It is sent inverted -- a bit is the inverse of the
sum of the two -- so that the flip-flops' reset, all zeros, is a state the
sequence goes through and not the one it would stay in.

The generator makes a word of it for each word clock, so it runs at the
word rate: it holds the last bits it made, the word among them, and works
out the next word from those.
"""

# order -> tap, for the polynomial x**order + x**tap + 1
POLYNOMIALS = {7: 6, 9: 5, 11: 9, 15: 14, 23: 18, 31: 28}


def length(order, word):
    """How many of the last bits it made the generator holds: enough to make
    the next from, and at least the word."""
    return max(order, word)


def terms(order, word):
    """The two bits each bit of the next word is made from, for the word's
    bits in the order they are sent.  Each is ("a", j), the bit made j + 1
    places before this word (a flip-flop), or ("x", i), bit i of this word
    itself."""
    tap = POLYNOMIALS[order]

    def source(back):
        return ("x", back) if back >= 0 else ("a", -back - 1)

    return [(source(i - order), source(i - tap)) for i in range(word)]


def bits(order, word, n):
    """The first n bits sent from reset: a word of zeros, the reset state,
    and then the sequence.  (A word longer than `order` is more zeros than
    the sequence has in a row: its bits follow the rule from the next word
    on.)"""
    tap = POLYNOMIALS[order]
    q = [0] * word
    while len(q) < n:
        m = len(q)
        q.append(1 ^ (q[m - order] if m >= order else 0) ^ (q[m - tap] if m >= tap else 0))
    return q[:n]


def follows(stream, order):
    """How many bits of `stream` are the inverse of the sum of the two that
    make them, counted from where `order` bits have gone before; and how many
    could be counted."""
    tap = POLYNOMIALS[order]
    good = sum(1 for m in range(order, len(stream))
               if stream[m] == 1 ^ stream[m - order] ^ stream[m - tap])
    return good, max(0, len(stream) - order)
