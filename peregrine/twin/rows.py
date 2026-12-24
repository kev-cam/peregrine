# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Transistors drawn for the standard cells' rows on IHP SG13G2.

A twin that is not made of the PDK's standard cells (the line driver, the
comparators) is drawn here as cells of its own that sit in the same rows:
the same height, the same supply rails with their well and substrate ties, the
same wells and implants, so that they abut the PDK's cells and each other.

  strip()   transistors as two strips of diffusion, PMOS above and NMOS
            below, crossed by polysilicon gates a contact pitch apart: a
            column of contacts under first metal on each source and drain,
            a pad for each gate between the strips.  A gate may cross both
            strips (one net) or one of them.  Sources on a supply reach
            their rail in first metal; every other column and every gate
            has a pin on Metal2 over it, and the router joins the pins
            above.
  Cell      rectangles on the PDK's layers, pins, and the metal that is not
            a pin; written as GDS and as LEF.

Lengths here are whole nanometres, on the process's 5 nm grid.  The rules
the drawing keeps are the PDK's (its KLayout deck checks them): they are
named where a number comes from one.
"""

import struct

H = 3780                    # a row's height
SITE = 480                  # a placement site's width
GRID = 5

LAYER = {"Activ": (1, 0), "GatPoly": (5, 0), "Cont": (6, 0), "Metal1": (8, 0), "pSD": (14, 0),
         "NWell": (31, 0), "Via1": (19, 0), "Metal2": (10, 0), "Via2": (29, 0), "Metal3": (30, 0),
         "Via3": (49, 0), "Metal4": (50, 0), "Via4": (66, 0), "Metal5": (67, 0),
         "SalBlock": (28, 0), "PolyRes": (128, 0), "EXTBlock": (111, 0), "HeatRes": (52, 0),
         "text": (8, 25), "boundary": (189, 4)}
METALS = ("Metal1", "Metal2", "Metal3", "Metal4", "Metal5")
VIAS = ("Via1", "Via2", "Via3", "Via4")

# The standard cells' own places (sg13g2_stdcell.gds).
RAIL = 220                  # half of a rail's first metal
TAP = 150                   # half of the tie diffusion under it
N_TOP = 1330                # top of the NMOS strip
P_BOT = 2075                # bottom of the PMOS strip
W_N_MAX = 740               # the widest finger of each strip
W_P_MAX = 1120
NWELL_Y = 1750
PSD_Y = (1760, 3600)

# The process's rules, nm.
CONT = 160                  # Cnt.a
CONT_SPACE = 180            # Cnt.b
CONT_ACTIV = 70             # Cnt.c: diffusion around a contact
CONT_GATE = 110             # Cnt.f: a contact on diffusion to a gate
POLY_END = 180              # Gat.c: polysilicon past the diffusion
M1_END = 50                 # M1.c1: first metal past a contact, on two sides
ACTIV_SPACE = 210           # Act.b
L_MIN = 130
W_MIN = 300                 # a finger narrower than a contact and its surround is not drawn here

COL = 110                   # half of a column's first metal: a via and its surround fit
PAD = 150                   # half of a gate's pad of polysilicon
PAD_Y = (1585, 1885)        # the gates' pads, between the strips
PAD_M1 = 155                # half of the first metal on a pad: 310 by 300 nm is its least area
# A pin is a strip of Metal2 over its column or its gate, joined to it by one Via1.  The router's
# Metal3 runs across the rows on tracks 420 nm apart from a row's edge; each strip holds two of
# them with room for a via, the NMOS columns' the 1st and 2nd, the gates' the 4th and 5th, the PMOS
# columns' the 7th and 8th.  (A pin on first metal would be reached by a via of the router's own
# on every column, 510 nm apart where its tracks are 480: it does not get them all in.)
PIN = 100                   # half of a strip's width
PIN_N, PIN_G, PIN_P = (265, 995), (1525, 2255), (2785, 3515)
VIA_N, VIA_G, VIA_P = 840, 1735, 2940       # where each strip's via is
VIA = 95                    # half of a via (V1.a); the metals go 50 past it along the strip (V1.c1)
EDGE = 270                  # the first column's centre from the cell's edge


def fingers(w, kind):
    """A device `w` wide (m) as fingers that fit its strip: (how many, each
    one's width in nm).  The width drawn is the product, on the grid."""
    most = W_P_MAX if kind == "p" else W_N_MAX
    nm = w * 1e9
    n = max(1, int(-(-nm // most)))
    each = int(round(nm / n / GRID)) * GRID
    if each < W_MIN:
        raise ValueError("a finger %g nm wide is narrower than the %d nm drawn here" % (each, W_MIN))
    return n, each


class Cell:
    """Rectangles on the process's layers, with the pins a router may use."""

    def __init__(self, name, width, height=H):
        self.name, self.width, self.height = name, width, height
        self.shapes = []            # (layer, x0, y0, x1, y1)
        self.pins = {}              # pin -> [(layer, x0, y0, x1, y1)]
        self.net = {}               # pin -> the cell's net it is on
        self.obs = []               # metal that is neither a pin nor a rail
        self.texts = []             # (x, y, string) on the first metal's text layer
        self.marks = {}             # name -> (layer, x, y): where a net that has no pin may be found

    def box(self, layer, x0, y0, x1, y1):
        if x1 <= x0 or y1 <= y0:
            raise ValueError("%s: an empty rectangle on %s" % (self.name, layer))
        for v in (x0, y0, x1, y1):
            if v % GRID:
                raise ValueError("%s: %d is off the %d nm grid" % (self.name, v, GRID))
        self.shapes.append((layer, x0, y0, x1, y1))

    def pin(self, name, net, layer, x0, y0, x1, y1):
        self.box(layer, x0, y0, x1, y1)
        self.pins.setdefault(name, []).append((layer, x0, y0, x1, y1))
        self.net[name] = net

    def metal(self, layer, x0, y0, x1, y1):
        """Metal a router has to keep off."""
        self.box(layer, x0, y0, x1, y1)
        self.obs.append((layer, x0, y0, x1, y1))

    def rails(self, well=True, well_from=NWELL_Y):
        """The rows' supply rails, their ties, the well and the PMOS implant."""
        w = self.width
        self.box("Metal1", 0, -RAIL, w, RAIL)
        self.box("Metal1", 0, H - RAIL, w, H + RAIL)
        self.box("Activ", 0, -TAP, w, TAP)
        self.box("Activ", 0, H - TAP, w, H + TAP)
        self.box("pSD", -70, -180, w + 70, 180)
        self.box("NWell", -240, well_from, w + 240, H + 390)
        if well:
            self.box("pSD", -70, PSD_Y[0], w + 70, PSD_Y[1])
        x = 160
        while x + CONT <= w - 160 + CONT:
            self.box("Cont", x, -80, x + CONT, 80)
            self.box("Cont", x, H - 80, x + CONT, H + 80)
            x += SITE
        self.box("boundary", 0, 0, w, H)
        self.texts += [(w // 2, 0, "VSS"), (w // 2, H, "VDD")]

    def pins_of(self, net):
        return sorted(p for p, n in self.net.items() if n == net)

    def nets(self):
        return sorted(set(self.net.values()))


def _contacts(lo, hi):
    """Where the contacts of a column go between lo and hi: [their bottoms]."""
    room = hi - lo - 2 * CONT_ACTIV
    n = max(1, (room - CONT) // (CONT + CONT_SPACE) + 1)
    first = lo + (hi - lo - (n * CONT + (n - 1) * CONT_SPACE)) // 2
    first -= first % GRID
    return [first + k * (CONT + CONT_SPACE) for k in range(n)]


def strip(name, groups):
    """A cell of transistors in the row's two strips.

    groups: [dict], left to right, each a run of gates with the columns
    between and beside them:
      gates  the gates' nets
      kinds  for each gate "pn" (it crosses both strips), "p" or "n", or ""
             where there is none and both strips are broken
      p, n   the nets of the PMOS and NMOS strips' columns, one more than
             the gates; None where a strip has no diffusion
      wp, wn a finger's width in each strip, nm
      lp, ln the gates' lengths, nm (130 if left out); one number or a list
    A column on "vdd" or "vss" is joined to its rail.  A "p" gate on "vss"
    or an "n" gate on "vdd" is joined to that rail too, in the half its
    strip leaves free.  The other columns and gates have pins, named by
    their net with a number: Cell.net tells which net each pin is on.
    """
    x = EDGE
    plan = []
    for g in groups:
        n = len(g["gates"])
        if len(g["kinds"]) != n or len(g["p"]) != n + 1 or len(g["n"]) != n + 1:
            raise ValueError("%s: a group's gates and columns do not agree" % name)
        lp = g.get("lp", L_MIN)
        ln = g.get("ln", L_MIN)
        lp = list(lp) if isinstance(lp, (list, tuple)) else [lp] * n
        ln = list(ln) if isinstance(ln, (list, tuple)) else [ln] * n
        cols = [x]
        for i in range(n):
            cols.append(cols[-1] + CONT + 2 * CONT_GATE + max(lp[i], ln[i]))
        plan.append(dict(g, cols=cols, lp=lp, ln=ln))
        x = cols[-1] + 2 * (CONT // 2 + CONT_ACTIV) + ACTIV_SPACE
    width = plan[-1]["cols"][-1] + EDGE
    width = -(-width // SITE) * SITE
    cell = Cell(name, width)
    cell.rails()
    count = {}

    def pin(net, layer, x0, y0, x1, y1):
        count[net] = count.get(net, 0) + 1
        cell.pin("%s_%d" % (net, count[net]), net, layer, x0, y0, x1, y1)

    for g in plan:
        cols, n = g["cols"], len(g["gates"])
        for side, top in (("n", False), ("p", True)):
            w = g["w" + side]
            if not any(side in k for k in g["kinds"]):
                continue
            if w < W_MIN or w > (W_P_MAX if top else W_N_MAX) or w % GRID:
                raise ValueError("%s: a finger %d nm wide does not fit the %s strip" % (name, w, side))
            lo, hi = (P_BOT, P_BOT + w) if top else (N_TOP - w, N_TOP)
            nets = g[side]
            # The islands of diffusion: runs of gates that cross this strip.
            i = 0
            used = set()
            while i < n:
                if side not in g["kinds"][i]:
                    i += 1
                    continue
                j = i
                while j < n and side in g["kinds"][j]:
                    j += 1
                if any(nets[k] is None for k in range(i, j + 1)):
                    raise ValueError("%s: a gate of the %s strip has no column beside it" % (name, side))
                cell.box("Activ", cols[i] - CONT // 2 - CONT_ACTIV, lo, cols[j] + CONT // 2 + CONT_ACTIV, hi)
                used.update(range(i, j + 1))
                i = j
            for k in range(n + 1):
                if nets[k] is not None and k not in used:
                    raise ValueError("%s: a column of the %s strip is beside no gate" % (name, side))
            for k in sorted(used):
                ys = _contacts(lo, hi)
                for y in ys:
                    cell.box("Cont", cols[k] - CONT // 2, y, cols[k] + CONT // 2, y + CONT)
                y0, y1 = ys[0] - M1_END, ys[-1] + CONT + M1_END
                net = nets[k]
                if net == ("vdd" if top else "vss"):
                    if top:
                        cell.box("Metal1", cols[k] - COL, y0, cols[k] + COL, H - RAIL)
                    else:
                        cell.box("Metal1", cols[k] - COL, RAIL, cols[k] + COL, y1)
                    continue
                if net in ("vdd", "vss"):
                    raise ValueError("%s: a column of the %s strip on %s" % (name, side, net))
                via, strip_ = (VIA_P, PIN_P) if top else (VIA_N, PIN_N)
                cell.box("Metal1", cols[k] - COL, min(y0, via - VIA - M1_END), cols[k] + COL,
                         max(y1, via + VIA + M1_END))
                cell.box("Via1", cols[k] - VIA, via - VIA, cols[k] + VIA, via + VIA)
                pin(net, "Metal2", cols[k] - PIN, strip_[0], cols[k] + PIN, strip_[1])
        # The gates, and their pads between the strips.
        pads = []
        for i in range(n):
            kind, net = g["kinds"][i], g["gates"][i]
            if not kind:
                continue                # no gate here: the strips are broken
            xg = (cols[i] + cols[i + 1]) // 2
            xg -= xg % GRID
            if "n" in kind:
                half = g["ln"][i] // 2
                cell.box("GatPoly", xg - half, N_TOP - g["wn"] - POLY_END, xg + half, PAD_Y[0])
            if "p" in kind:
                half = g["lp"][i] // 2
                cell.box("GatPoly", xg - half, PAD_Y[1], xg + half, P_BOT + g["wp"] + POLY_END)
            cell.box("GatPoly", xg - PAD, PAD_Y[0], xg + PAD, PAD_Y[1])
            mid = (PAD_Y[0] + PAD_Y[1]) // 2
            cell.box("Cont", xg - CONT // 2, mid - CONT // 2, xg + CONT // 2, mid + CONT // 2)
            if (kind, net) in (("p", "vss"), ("n", "vdd")):
                other = g["n"] if kind == "p" else g["p"]
                if other[i] is not None or other[i + 1] is not None:
                    raise ValueError("%s: a gate on a rail needs the other strip free beside it" % name)
                if kind == "p":
                    cell.box("Metal1", xg - PAD, RAIL, xg + PAD, PAD_Y[1])
                else:
                    cell.box("Metal1", xg - PAD, PAD_Y[0], xg + PAD, H - RAIL)
                continue
            if net in ("vdd", "vss"):
                raise ValueError("%s: a gate on %s that is not its strip's other rail" % (name, net))
            if pads and pads[-1][0] == net and pads[-1][3] == i - 1:
                pads[-1][2], pads[-1][3] = xg + PAD_M1, i
                pads[-1][4].append(xg)
            else:
                pads.append([net, xg - PAD_M1, xg + PAD_M1, i, [xg]])
        for net, x0, x1, _, at in pads:
            # gates side by side on one net share their first metal, and one pin: over the middle one
            cell.box("Metal1", x0, PAD_Y[0], x1, PAD_Y[1])
            xg = at[len(at) // 2]
            cell.box("Via1", xg - VIA, VIA_G - VIA, xg + VIA, VIA_G + VIA)
            pin(net, "Metal2", xg - PIN, PIN_G[0], xg + PIN, PIN_G[1])
    return cell


def group(p=(), n=(), wp=W_MIN, wn=W_MIN, lp=L_MIN, ln=L_MIN):
    """A group of strip() from the transistors of each strip, left to right.

    p, n: [(fingers, first, second, gate)]: a transistor's columns are its
    two nets in turn, `first` on the left.  One that begins on the net the
    one before ended on shares that column; otherwise the strip is broken
    between them.  A gate that crosses both strips has to be one net.
    """
    def side(devices):
        cols, has, gates = [], [], []
        for count, a, b, g in devices:
            run = [a if i % 2 == 0 else b for i in range(count + 1)]
            if cols and cols[-1] == run[0]:
                run = run[1:]
            elif cols:
                has.append(False)
                gates.append(None)
            cols += run
            has += [True] * count
            gates += [g] * count
        return cols, has, gates

    (pc, ph, pg), (nc, nh, ng) = side(p), side(n)
    slots = max(len(ph), len(nh))
    for cols, has, gates in ((pc, ph, pg), (nc, nh, ng)):
        cols += [None] * (slots + 1 - len(cols))
        has += [False] * (slots - len(has))
        gates += [None] * (slots - len(gates))
    kinds, gates = [], []
    for i in range(slots):
        if ph[i] and nh[i] and pg[i] != ng[i]:
            raise ValueError("a gate over both strips on two nets, %s and %s" % (pg[i], ng[i]))
        kinds.append(("p" if ph[i] else "") + ("n" if nh[i] else ""))
        gates.append(pg[i] if ph[i] else ng[i])
    return dict(gates=gates, kinds=kinds, p=pc, n=nc, wp=wp, wn=wn, lp=lp, ln=ln)


def mirror(g):
    """A group of strip() drawn the other way round."""
    out = dict(g)
    for k in ("gates", "kinds", "p", "n"):
        out[k] = list(reversed(g[k]))
    for k in ("lp", "ln"):
        if isinstance(g.get(k), (list, tuple)):
            out[k] = list(reversed(g[k]))
    return out


def drawn(w, kind):
    """The width (m) a device asked for as `w` is drawn at: its fingers'."""
    n, each = fingers(w, kind)
    return n * each * 1e-9


def inverter(a, y, wp, wn, lp=L_MIN, ln=L_MIN):
    """The group of strip() that is an inverter from a to y: PMOS wp and
    NMOS wn wide (m), each in as many fingers as its strip asks for.  The
    supplies are on the outer columns, so y has the fewer."""
    (np_, ep), (nn, en) = fingers(wp, "p"), fingers(wn, "n")
    n = max(np_, nn)
    kinds = ["pn" if i < min(np_, nn) else ("p" if np_ > nn else "n") for i in range(n)]

    def columns(k, rail):
        return [(rail if i % 2 == 0 else y) if i <= k else None for i in range(n + 1)]

    return dict(gates=[a] * n, kinds=kinds, p=columns(np_, "vdd"), n=columns(nn, "vss"), wp=ep, wn=en, lp=lp, ln=ln)


def stack(cell, x0, y0, x1, y1, lo="Metal1", hi="Metal5", metal=True, most=None):
    """Metal on every layer from lo to hi over the rectangle, with as many
    vias between each two as fit (V.a 190, V.b 220, the metal 50 past them);
    with metal=False only the vias, where the metal is drawn already.
    `most` limits the vias of a row."""
    a, b = METALS.index(lo), METALS.index(hi)
    size, space, end = 190, 220, 50
    nx = max(0, (x1 - x0 - 2 * end - size) // (size + space) + 1)
    ny = max(0, (y1 - y0 - 2 * end - size) // (size + space) + 1)
    if most:
        nx = min(nx, most)
    if nx < 1 or ny < 1:
        raise ValueError("%s: no via fits in %d by %d nm" % (cell.name, x1 - x0, y1 - y0))
    # More than three rows and columns of vias have to be 290 nm apart (V.b1).
    if nx > 3 and ny > 3:
        space = 290
        nx = (x1 - x0 - 2 * end - size) // (size + space) + 1
        ny = (y1 - y0 - 2 * end - size) // (size + space) + 1
    fx = x0 + (x1 - x0 - (nx * size + (nx - 1) * space)) // 2
    fy = y0 + (y1 - y0 - (ny * size + (ny - 1) * space)) // 2
    fx, fy = fx - fx % GRID, fy - fy % GRID
    for k in range(a, b + 1):
        if metal:
            cell.metal(METALS[k], x0, y0, x1, y1)
        if k < b:
            for i in range(nx):
                for j in range(ny):
                    cell.box(VIAS[k], fx + i * (size + space), fy + j * (size + space),
                             fx + i * (size + space) + size, fy + j * (size + space) + size)
    return nx * ny


# ---- files -----------------------------------------------------------------

def _rec(kind, data=b""):
    if len(data) % 2:
        data += b"\0"
    return struct.pack(">HH", len(data) + 4, kind) + data


def _real8(v):
    if v == 0:
        return b"\0" * 8
    e, m = 64, v
    while m >= 1:
        m /= 16.0
        e += 1
    while m < 1.0 / 16:
        m *= 16.0
        e -= 1
    return struct.pack(">B", e) + struct.pack(">Q", int(m * 2 ** 56))[1:]


def gds(cells, library="pgrin"):
    """The cells as a GDS library (bytes): rectangles, and the rails' names
    as text.  1 nm units."""
    stamp = struct.pack(">12H", *([2026, 1, 1, 0, 0, 0] * 2))
    out = [_rec(0x0002, struct.pack(">H", 600)), _rec(0x0102, stamp), _rec(0x0206, library.encode()),
           _rec(0x0305, _real8(1e-3) + _real8(1e-9))]
    for c in cells:
        out += [_rec(0x0502, stamp), _rec(0x0606, c.name.encode())]
        for layer, x0, y0, x1, y1 in c.shapes:
            l, d = LAYER[layer]
            out += [_rec(0x0800), _rec(0x0D02, struct.pack(">H", l)), _rec(0x0E02, struct.pack(">H", d)),
                    _rec(0x1003, struct.pack(">10i", x0, y0, x1, y0, x1, y1, x0, y1, x0, y0)), _rec(0x1100)]
        for x, y, s in c.texts:
            l, d = LAYER["text"]
            out += [_rec(0x0C00), _rec(0x0D02, struct.pack(">H", l)), _rec(0x1602, struct.pack(">H", d)),
                    _rec(0x1003, struct.pack(">2i", x, y)), _rec(0x1906, s.encode()), _rec(0x1100)]
        out.append(_rec(0x0700))
    out.append(_rec(0x0400))
    return b"".join(out)


def lef(cells):
    """The cells as LEF macros of the standard cells' site."""
    def um(v):
        return "%.3f" % (v / 1000.0)

    out = ["VERSION 5.7 ;", "BUSBITCHARS \"[]\" ;", "DIVIDERCHAR \"/\" ;", ""]
    for c in cells:
        out += ["MACRO %s" % c.name, "  CLASS CORE ;", "  ORIGIN 0 0 ;", "  FOREIGN %s 0 0 ;" % c.name,
                "  SIZE %s BY %s ;" % (um(c.width), um(c.height)), "  SYMMETRY X Y ;", "  SITE CoreSite ;"]
        for p in sorted(c.pins):
            out += ["  PIN %s" % p, "    DIRECTION INOUT ;", "    USE SIGNAL ;", "    PORT"]
            for layer, x0, y0, x1, y1 in c.pins[p]:
                out += ["      LAYER %s ;" % layer, "        RECT %s %s %s %s ;" % (um(x0), um(y0), um(x1), um(y1))]
            out += ["    END", "  END %s" % p]
        for p, use, y in (("VDD", "POWER", c.height), ("VSS", "GROUND", 0)):
            out += ["  PIN %s" % p, "    DIRECTION INOUT ;", "    USE %s ;" % use, "    SHAPE ABUTMENT ;", "    PORT",
                    "      LAYER Metal1 ;", "        RECT %s %s %s %s ;" % (um(0), um(y - RAIL), um(c.width), um(y + RAIL)),
                    "    END", "  END %s" % p]
        # First metal that is not a pin: the columns and gates joined to a rail.
        pinned = set(r for rs in c.pins.values() for r in rs)
        rails = {("Metal1", 0, -RAIL, c.width, RAIL), ("Metal1", 0, c.height - RAIL, c.width, c.height + RAIL)}
        keep = [s for s in c.shapes if s[0] == "Metal1" and s not in pinned and s not in rails] + list(c.obs)
        if keep:
            out.append("  OBS")
            for layer in METALS:
                rs = sorted(set(s for s in keep if s[0] == layer))
                if rs:
                    out.append("    LAYER %s ;" % layer)
                    out += ["      RECT %s %s %s %s ;" % (um(x0), um(y0), um(x1), um(y1)) for _, x0, y0, x1, y1 in rs]
            out.append("  END")
        out += ["END %s" % c.name, ""]
    out.append("END LIBRARY")
    return "\n".join(out) + "\n"
