# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""What FMMUs do to a logical datagram, bit by bit, as the standard has it.

Written apart from the RTL and unlike it: here every bit of the datagram is
looked up on its own, where the RTL shifts bytes through two fetches and two
writes a byte.  `expect` is the mapping; `needs` says how many physical bytes
a logical byte asks the controller for, which the controller limits to two a
byte in each direction (see rtl/esc_pu.v)."""
LRD, LWR, LRW = 10, 11, 12


class Fmmu:
    def __init__(self, ls, lsb, bits, ps, psb, read=False, write=False, act=True):
        self.ls, self.lsb, self.bits, self.ps, self.psb = ls, lsb, bits, ps, psb
        self.read, self.write, self.act = read, write, act
        last = lsb + bits - 1
        self.length, self.lstop = last // 8 + 1, last % 8

    def registers(self):
        """The 13 bytes of its registers, as a master writes them."""
        import struct
        return struct.pack("<IHBBHBBB", self.ls, self.length, self.lsb, self.lstop, self.ps, self.psb,
                           (1 if self.read else 0) | (2 if self.write else 0), 1 if self.act else 0)

    def where(self, la, b):
        """(physical byte, bit) of bit b of logical byte la, or None."""
        if not self.act or not self.ls <= la < self.ls + self.length:
            return None
        n = (la - self.ls) * 8 + b - self.lsb
        if not 0 <= n < self.bits:
            return None
        q = self.psb + n
        return self.ps + (q >> 3), q & 7


def owner(fmmus, la, b, write):
    """The FMMU that has a logical bit in one direction: the first that maps it."""
    for f in fmmus:
        if (f.write if write else f.read) and f.where(la, b) is not None:
            return f
    return None


def expect(fmmus, mem, cmd, laddr, data):
    """(the data as it comes back, the working counter's increase, the memory
    afterwards).  mem: {physical address: byte}; what is read is what was
    there before the datagram."""
    out, after = bytearray(data), dict(mem)
    rd = wr = False
    for k in range(len(data)):
        la = laddr + k
        for b in range(8):
            if cmd in (LRD, LRW):
                f = owner(fmmus, la, b, False)
                if f is not None:
                    addr, bit = f.where(la, b)
                    if addr in mem:
                        out[k] = (out[k] & ~(1 << b)) | (((mem[addr] >> bit) & 1) << b)
                        rd = True
            if cmd in (LWR, LRW):
                f = owner(fmmus, la, b, True)
                if f is not None:
                    addr, bit = f.where(la, b)
                    if addr in after:
                        after[addr] = (after[addr] & ~(1 << bit)) | (((data[k] >> b) & 1) << bit)
                        wr = True
    return bytes(out), (1 if rd else 0) + ((2 if cmd == LRW else 1) if wr else 0), after


def needs(fmmus, cmd, laddr, n):
    """(most physical bytes a logical byte needs fetched, most it has written)
    over the datagram: a byte kept from the logical byte before is not
    fetched again, and bits for a physical byte that the next logical byte
    goes on with are written with that one."""
    most_r = most_w = 0
    kept = {}                                   # FMMU -> the physical byte it has from the byte before
    waits = {}                                  # FMMU -> the physical byte it has bits waiting for
    for k in range(n):
        la = laddr + k
        fetch, written = 0, 0
        now_kept, now_waits = {}, {}
        for f in fmmus:
            if cmd in (LRD, LRW):
                bytes_r = sorted({f.where(la, b)[0] for b in range(8) if owner(fmmus, la, b, False) is f})
                for addr in bytes_r:
                    if kept.get(f) != addr:
                        fetch += 1
                if bytes_r and f.where(la, 7) is not None and owner(fmmus, la, 7, False) is f and f.psb != f.lsb:
                    now_kept[f] = f.where(la, 7)[0]         # the high one, the next byte's low
            if cmd in (LWR, LRW):
                bits_w = [f.where(la, b) for b in range(8) if owner(fmmus, la, b, True) is f]
                bytes_w = sorted({a for a, _ in bits_w})
                if f in waits and (not bytes_w or bytes_w[0] != waits[f]):
                    written += 1                            # what waited goes out on its own
                if bytes_w:
                    low = f.ps + ((la - f.ls) * 8 + f.psb - f.lsb) // 8      # the byte bit 0 of this byte falls in
                    ends = (la == f.ls + f.length - 1) or (k == n - 1)
                    for addr in bytes_w:
                        if addr == low or ends:
                            written += 1
                        else:
                            now_waits[f] = addr
        kept, waits = now_kept, now_waits
        most_r, most_w = max(most_r, fetch), max(most_w, written)
    return most_r, most_w
