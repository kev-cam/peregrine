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
  Hand      wires drawn inside such a cell by hand, where a router is not
            to choose them: strips of Metal2 on the columns and gates,
            Metal3 along the cell on the router's own tracks, Metal4 and
            Metal5 where one has to get past another.  It checks what it
            draws: that no two nets come too near, and that each net is one
            piece.  A matched pair is wired alike on both sides because the
            same lines of a recipe draw both.
  Cell      rectangles on the PDK's layers, pins, and the metal that is not
            a pin; written as GDS and as LEF.
  poly_resistor(), mim()
            a piece of the PDK's polysilicon resistor standing in a row, and
            its capacitor between Metal5 and TopMetal1, each as the PDK's
            own generator draws it; with what each is worth by the PDK's
            model.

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
         "MIM": (36, 0), "Vmim": (129, 0), "TopVia1": (125, 0), "TopMetal1": (126, 0),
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


def fingers(w, kind, count=None):
    """A device `w` wide (m) as fingers that fit its strip: (how many, each
    one's width in nm).  The width drawn is the product, on the grid.
    count: that many fingers, where a layout wants more than the fewest (an
    even number each side of a pair, say)."""
    most = W_P_MAX if kind == "p" else W_N_MAX
    nm = w * 1e9
    n = max(1, int(-(-nm // most))) if count is None else count
    each = int(round(nm / n / GRID)) * GRID
    if each < W_MIN:
        raise ValueError("a finger %g nm wide is narrower than the %d nm drawn here" % (each, W_MIN))
    if each > most:
        raise ValueError("a finger %g nm wide does not fit its strip (%d nm)" % (each, most))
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
        self.cols = []              # strip(pins=False): the columns, dict(net, side, x, y0, y1, group, rail)
        self.pads = []              # and the gates' pads, dict(net, x0, x1, at: [each gate's x], group)
        self.wires = []             # Hand: the wires drawn in it, (layer, x0, y0, x1, y1, net)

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


def strip(name, groups, pins=True):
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
    A column written "vss:x" (or "vdd:x") is joined to its rail and has a
    pin of the net x as well: what the router brings to that pin is on the
    supply (a PMOS drain that goes to ground has no other way to the lower
    rail: a column cannot pass between the gates' pads).

    pins=False draws no pins: the cell is wired by hand (Hand).  Its columns
    and its gates' pads are then listed in Cell.cols and Cell.pads, each
    with the group it is of (a group's "name", or its place in the list).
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

    for index, g in enumerate(plan):
        cols, n = g["cols"], len(g["gates"])
        tag = g.get("name", index)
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
                net, _, also = nets[k].partition(":")
                if net == ("vdd" if top else "vss"):
                    via, strip_ = (VIA_P, PIN_P) if top else (VIA_N, PIN_N)
                    if also:
                        y0, y1 = min(y0, via - VIA - M1_END), max(y1, via + VIA + M1_END)
                    if top:
                        cell.box("Metal1", cols[k] - COL, y0, cols[k] + COL, H - RAIL)
                    else:
                        cell.box("Metal1", cols[k] - COL, RAIL, cols[k] + COL, y1)
                    cell.cols.append(dict(net=net, side=side, x=cols[k], y0=y0, y1=y1, group=tag, rail=True))
                    if also:
                        if not pins:
                            raise ValueError("%s: a supply's column with a pin, in a cell wired by hand" % name)
                        cell.box("Via1", cols[k] - VIA, via - VIA, cols[k] + VIA, via + VIA)
                        pin(also, "Metal2", cols[k] - PIN, strip_[0], cols[k] + PIN, strip_[1])
                    continue
                if also:
                    raise ValueError("%s: %s is not the %s strip's rail" % (name, net, side))
                if net in ("vdd", "vss"):
                    raise ValueError("%s: a column of the %s strip on %s" % (name, side, net))
                via, strip_ = (VIA_P, PIN_P) if top else (VIA_N, PIN_N)
                y0, y1 = min(y0, via - VIA - M1_END), max(y1, via + VIA + M1_END)
                cell.box("Metal1", cols[k] - COL, y0, cols[k] + COL, y1)
                cell.cols.append(dict(net=net, side=side, x=cols[k], y0=y0, y1=y1, group=tag, rail=False))
                if pins:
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
            cell.pads.append(dict(net=net, x0=x0, x1=x1, at=list(at), group=tag))
            if pins:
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


TRACK = 420                 # the router's tracks along a row on Metal3 and Metal5, from the row's edge
ACROSS = 480                # and across it on Metal2 and Metal4, from the cell's
WIRE = 100                  # half of a wire drawn by hand, Metal2 to Metal5 (Mn.a 200)
REACH = VIA + 50            # a via's centre to the end of the metal on it (Vn.c1)
SPACE = 210                 # Mn.b
LEAST = 720                 # the shortest piece of such a wire that has the least area (Mn.d 0.144 um2)
VIA_SPACE = 220             # Vn.b
BAND = {"n": (1, 2), "p": (7, 8)}       # the tracks a column's strip reaches as it comes; a gate's, 4 and 5


class Hand:
    """The wires of a cell of strip(pins=False), drawn by hand.

    A net is strips of Metal2 over its columns and gates (column(), gate()),
    joined along the cell by Metal3 on one of the row's tracks, numbered 1 to
    8 from the lower rail (trunk()); where a net has to change tracks and no
    strip of its own reaches both, Metal4 across them (link()), and Metal5
    over everything for a wire that goes the cell's length (over()).  A
    strip reaches the two tracks of its band (the NMOS columns' 1 and 2, the
    gates' 4 and 5, the PMOS columns' 7 and 8) or as many as it is told to,
    where nothing beside it is in the way: a column and the gate next to it
    are 255 nm apart, nearer than two strips may be, so one of them has to
    stay out of the other's band.  A gate's strip may stand over a column
    beside its pad instead (`at`), the pad's first metal drawn out to it.

    done() checks the drawing and puts it into the cell: wires named as a
    pin are the router's to reach, the rest it is told to keep off.
    """

    LAYER = {2: "Metal2", 3: "Metal3", 4: "Metal4", 5: "Metal5"}

    def __init__(self, cell):
        self.cell = cell
        self.wires = []             # [level, x0, y0, x1, y1, net, pin]
        self.vias = []              # (level below, x, y, net)
        self.first = []             # first metal added to a pad: (x0, y0, x1, y1, net)

    # ---- what there is to wire

    def cols(self, net, side=None, group=None):
        """Where the columns of a net are, left to right: [x]."""
        return sorted(set(c["x"] for c in self.cell.cols if c["net"] == net and not c["rail"]
                          and side in (None, c["side"]) and group in (None, c["group"])))

    def rails(self, group, side=None):
        """Where a group's columns on a supply are: [x]."""
        return sorted(set(c["x"] for c in self.cell.cols if c["rail"] and c["group"] == group
                          and side in (None, c["side"])))

    def pads(self, net, group=None):
        """The pads of a net's gates, left to right: [dict(x0, x1, at)]."""
        return sorted((p for p in self.cell.pads if p["net"] == net and group in (None, p["group"])),
                      key=lambda p: p["x0"])

    # ---- drawing

    def _wire(self, level, x0, y0, x1, y1, net, pin=None):
        for v in (x0, y0, x1, y1):
            if v % GRID:
                raise ValueError("%s: a wire of %s at %d, off the grid" % (self.cell.name, net, v))
        self.wires.append([level, x0, y0, x1, y1, net, pin])

    def _span(self, ys, least=LEAST):
        lo, hi = min(ys) - REACH, max(ys) + REACH
        if hi - lo < least:
            hi = lo + least
        return lo, hi

    def column(self, net, x, tracks=None, side=None):
        """A strip on the column of `net` at x (on both, where the net has a
        column in each strip there and `side` does not say which), with a
        via down to it.  tracks: those it is to reach."""
        here = [c for c in self.cell.cols if c["net"] == net and c["x"] == x and not c["rail"]
                and side in (None, c["side"])]
        if not here:
            raise ValueError("%s: no column of %s at %d" % (self.cell.name, net, x))
        sides = sorted(set(c["side"] for c in here))
        if tracks is None:
            tracks = BAND[sides[0]] if len(sides) == 1 else (2, 7)
        down = [VIA_N if sd == "n" else VIA_P for sd in sides]
        lo, hi = self._span([t * TRACK for t in tracks] + down)
        self._wire(2, x - WIRE, lo, x + WIRE, hi, net)
        for y in down:
            self.vias.append((1, x, y, net))
        return x

    def gate(self, net, pad, tracks=(4, 5), at=None):
        """A strip on a gate's pad (pads()), reaching `tracks`.  at: where,
        if not over the middle gate: the pad's first metal is drawn out to
        it."""
        x = pad["at"][len(pad["at"]) // 2] if at is None else at
        if x - REACH < pad["x0"] or x + REACH > pad["x1"]:
            x0, x1 = min(pad["x0"], x - PAD_M1), max(pad["x1"], x + PAD_M1)
            self.first.append((x0, PAD_Y[0], x1, PAD_Y[1], net))
            pad["x0"], pad["x1"] = x0, x1
        lo, hi = self._span([t * TRACK for t in tracks] + [VIA_G])
        self._wire(2, x - WIRE, lo, x + WIRE, hi, net)
        self.vias.append((1, x, VIA_G, net))
        return x

    def trunk(self, net, track, taps, to=(), pin=None, grow=1):
        """Metal3 on a track from the leftmost to the rightmost of `taps`
        (each the x of a strip of the net, joined to it by a via) and of
        `to` (places it only has to reach).  grow: which way a piece that
        would be too short is made longer."""
        xs = list(taps) + list(to)
        x0, x1 = min(xs) - REACH, max(xs) + REACH
        if x1 - x0 < LEAST:
            x0, x1 = (x0, x0 + LEAST) if grow > 0 else (x1 - LEAST, x1)
        y = track * TRACK
        self._wire(3, x0, y - WIRE, x1, y + WIRE, net, pin)
        for x in taps:
            self.vias.append((2, x, y, net))

    def pad(self, net, track, x, pin, grow=1):
        """A piece of Metal3 on the strip of `net` at x, for the router to
        come down on: long enough to hold a via on one of its Metal4 tracks."""
        x0, x1 = (x - REACH, x - REACH + LEAST) if grow > 0 else (x + REACH - LEAST, x + REACH)
        if not any(x0 + REACH <= g <= x1 - REACH for g in range(-(-x0 // ACROSS) * ACROSS, x1 + 1, ACROSS)):
            x0, x1 = (x0, x1 + 50) if grow > 0 else (x0 - 50, x1)
        y = track * TRACK
        self._wire(3, x0, y - WIRE, x1, y + WIRE, net, pin)
        self.vias.append((2, x, y, net))

    def link(self, net, x, tracks, to=(), pin=None):
        """Metal4 across the tracks at x, joined to the net's Metal3 on each
        of them; it goes as far as the tracks of `to` as well."""
        lo, hi = self._span([t * TRACK for t in list(tracks) + list(to)])
        self._wire(4, x - WIRE, lo, x + WIRE, hi, net, pin)
        for t in tracks:
            self.vias.append((3, x, t * TRACK, net))

    def over(self, net, track, xs):
        """Metal5 along a track between the net's Metal4 at each of xs."""
        y = track * TRACK
        self._wire(5, min(xs) - REACH, y - WIRE, max(xs) + REACH, y + WIRE, net)
        for x in xs:
            self.vias.append((4, x, y, net))

    def on_grid(self, x):
        """The place across the cell nearest x at which the router has a
        track on Metal4: a pin drawn there is one it reaches without a jog."""
        return int(round(x / float(ACROSS))) * ACROSS

    # ---- checking

    @staticmethod
    def _gap(a, b):
        dx = max(a[0] - b[2], b[0] - a[2], 0)
        dy = max(a[1] - b[3], b[1] - a[3], 0)
        return (dx * dx + dy * dy) ** 0.5

    def faults(self):
        """What is wrong with the drawing: [words].  Two wires of a layer
        nearer than the rule (or two pieces of one net that neither touch
        nor keep it); a via without its metal around it; two vias too near;
        a net in more than one piece; a column or a gate not wired."""
        out, name = [], self.cell.name
        for w in self.wires:
            # half the rule from the cell's edges: the cell beside it, or over it, keeps the other half
            if min(w[1], w[2]) < SPACE // 2 or w[3] > self.cell.width - SPACE // 2 or w[4] > self.cell.height - SPACE // 2:
                out.append("a wire of %s on %s too near the cell's edge at %d,%d" % (w[5], self.LAYER[w[0]], w[1], w[2]))
        for i, a in enumerate(self.wires):
            for b in self.wires[i + 1:]:
                if a[0] != b[0]:
                    continue
                gap = self._gap(a[1:5], b[1:5])
                if a[5] != b[5] and gap < SPACE:
                    out.append("%s and %s %d nm apart on %s near %d,%d" % (a[5], b[5], gap, self.LAYER[a[0]], b[1], b[2]))
                elif a[5] == b[5] and 0 < gap < SPACE:
                    out.append("two pieces of %s %d nm apart on %s near %d,%d" % (a[5], gap, self.LAYER[a[0]], b[1], b[2]))
        pad_metal = [(p["x0"], PAD_Y[0], p["x1"], PAD_Y[1], p["net"]) for p in self.cell.pads]
        for i, a in enumerate(pad_metal):
            for b in pad_metal[i + 1:]:
                if self._gap(a, b) < 180:
                    out.append("the pads of %s and %s too near on Metal1 near %d" % (a[4], b[4], b[0]))

        def around(level, x, y, net):
            """A piece of the net's metal on `level` that holds a via at x, y with its surround."""
            for k, w in enumerate(self.wires):
                if w[0] != level or w[5] != net:
                    continue
                for ex, ey in ((REACH, VIA + 5), (VIA + 5, REACH)):
                    if w[1] <= x - ex and w[3] >= x + ex and w[2] <= y - ey and w[4] >= y + ey:
                        return k
            return None

        # what is joined to what: the wires, and the columns and pads under them
        parent = list(range(len(self.wires) + len(self.cell.cols) + len(self.cell.pads)))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        n_w, n_c = len(self.wires), len(self.cell.cols)
        for i, a in enumerate(self.wires):
            for j in range(i + 1, n_w):
                b = self.wires[j]
                if a[0] == b[0] and a[5] == b[5] and self._gap(a[1:5], b[1:5]) == 0:
                    parent[find(i)] = find(j)
        for k, (level, x, y, net) in enumerate(self.vias):
            for other in self.vias[k + 1:]:
                if other[0] == level and (other[1], other[2]) != (x, y) and self._gap(
                        (x - VIA, y - VIA, x + VIA, y + VIA),
                        (other[1] - VIA, other[2] - VIA, other[1] + VIA, other[2] + VIA)) < VIA_SPACE:
                    out.append("two vias of %s and %s too near above Metal%d near %d,%d" % (net, other[3], level, x, y))
            above = around(level + 1, x, y, net)
            if above is None:
                out.append("a via of %s at %d,%d has no Metal%d around it" % (net, x, y, level + 1))
                continue
            if level > 1:
                below = around(level, x, y, net)
                if below is None:
                    out.append("a via of %s at %d,%d has no Metal%d around it" % (net, x, y, level))
                    continue
                parent[find(above)] = find(below)
                continue
            # a via down to first metal: on a column, or on a gate's pad
            hit = None
            for i, c in enumerate(self.cell.cols):
                if c["net"] == net and c["x"] == x and c["y0"] <= y - REACH and c["y1"] >= y + REACH:
                    hit = n_w + i
            for i, pd in enumerate(self.cell.pads):
                if pd["net"] == net and y == VIA_G and pd["x0"] <= x - REACH and pd["x1"] >= x + REACH:
                    hit = n_w + n_c + i
            if hit is None:
                out.append("a via of %s at %d,%d has no first metal of it under it" % (net, x, y))
                continue
            parent[find(above)] = find(hit)
        # every net one piece, and nothing left out
        pieces = {}
        for i, w in enumerate(self.wires):
            pieces.setdefault(w[5], set()).add(find(i))
        for i, c in enumerate(self.cell.cols):
            if not c["rail"]:
                pieces.setdefault(c["net"], set()).add(find(n_w + i))
        for i, pd in enumerate(self.cell.pads):
            pieces.setdefault(pd["net"], set()).add(find(n_w + n_c + i))
        for net in sorted(pieces):
            if len(pieces[net]) > 1:
                out.append("%s is in %d pieces" % (net, len(pieces[net])))
        return ["%s: %s" % (name, x) for x in out]

    def done(self):
        """Check the drawing and put it into the cell.  Each net is marked
        (Cell.marks) where an extractor can find it by name."""
        wrong = self.faults()
        if wrong:
            raise ValueError("\n".join(wrong[:12]))
        cell = self.cell
        cell.wires = [(self.LAYER[w[0]],) + tuple(w[1:6]) for w in self.wires]
        for x0, y0, x1, y1, _ in self.first:
            cell.box("Metal1", x0, y0, x1, y1)
        for level, x, y, _ in sorted(set(self.vias)):
            cell.box(VIAS[level - 1], x - VIA, y - VIA, x + VIA, y + VIA)
        for level, x0, y0, x1, y1, net, pin in self.wires:
            if pin:
                cell.pin(pin, net, self.LAYER[level], x0, y0, x1, y1)
            else:
                cell.metal(self.LAYER[level], x0, y0, x1, y1)
        for level in (3, 2, 4, 5):
            for w in self.wires:
                if w[0] == level:
                    cell.marks.setdefault(w[5], (self.LAYER[level], (w[1] + w[3]) // 2, (w[2] + w[4]) // 2))
        return cell


def mirror_x(cell, name):
    """The cell drawn the other way round, left for right, under another name."""
    w = cell.width
    out = Cell(name, w, cell.height)
    flip = lambda r: (r[0], w - r[3], r[2], w - r[1], r[4])
    out.shapes = [flip(r) for r in cell.shapes]
    out.pins = {p: [flip(r) for r in rs] for p, rs in cell.pins.items()}
    out.net = dict(cell.net)
    out.obs = [flip(r) for r in cell.obs]
    out.texts = [(w - x, y, t) for x, y, t in cell.texts]
    out.marks = {k: (layer, w - x, y) for k, (layer, x, y) in cell.marks.items()}
    out.wires = [(r[0], w - r[3], r[2], w - r[1], r[4], r[5]) for r in cell.wires]
    out.cols = [dict(c, x=w - c["x"]) for c in cell.cols]
    out.pads = [dict(p, x0=w - p["x1"], x1=w - p["x0"], at=sorted(w - x for x in p["at"])) for p in cell.pads]
    return out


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


# ---- resistors and capacitors ------------------------------------------------

# The PDK's unsilicided polysilicon resistor (rppd) as its generator draws one: the body on the
# resistor's own layer, polysilicon with a contact at each end.
RES_END = 430               # an end: the polysilicon past the body, with its contact and first metal
RES_SPACE = 180             # Rppd.b, between two pieces side by side
RES_AROUND = 200            # the salicide block past a body's sides; the implant and the extraction's block 180
RES_PAST = 610              # and those two past a body's ends


def poly_resistor(cell, x, y, w, l):
    """One piece of polysilicon resistor standing in a row: its lower end's
    polysilicon begins at x, y, and its body is w wide and l long (nm).
    Returns the first metal on its lower end and on its upper end, each
    (x0, y0, x1, y1).  The blocks and the implant around the pieces of a
    bank are drawn once for all of them (resistor_surround())."""
    body = y + RES_END
    cell.box("GatPoly", x, y, x + w, body)
    cell.box("GatPoly", x, body + l, x + w, body + l + RES_END)
    cell.box("PolyRes", x, body, x + w, body + l)
    cell.box("HeatRes", x, body, x + w, body + l)
    cell.box("Cont", x + 70, y + 70, x + w - 70, y + 230)
    cell.box("Cont", x + 70, body + l + 200, x + w - 70, body + l + 360)
    lo, hi = (x + 20, y, x + w - 20, y + 300), (x + 20, body + l + 130, x + w - 20, body + l + 430)
    cell.box("Metal1", *lo)
    cell.box("Metal1", *hi)
    return lo, hi


def resistor_surround(cell, x0, x1, y, l):
    """What goes round the pieces of a bank whose polysilicon runs from x0
    to x1 with lower ends at y and bodies l long."""
    body = y + RES_END
    cell.box("SalBlock", x0 - RES_AROUND, body, x1 + RES_AROUND, body + l)
    cell.box("EXTBlock", x0 - RES_AROUND, body - RES_PAST, x1 + RES_AROUND, body + l + RES_PAST)
    cell.box("pSD", x0 - 180, body - RES_PAST, x1 + 180, body + l + RES_PAST)


RPPD_SHEET, RPPD_END, RPPD_DW = 260.0, 35e-6, 6e-9      # ohm/square, ohm m, m: the PDK's model of one (rppd)


def rppd_value(w, l):
    """Ohms of one piece w wide and l long (m), by the PDK's model: its sheet
    resistance over its length and width, and a resistance at each end."""
    return RPPD_SHEET * l / (w + RPPD_DW) + 2.0 * RPPD_END / w


def rppd_length(r, w):
    """Metres of a piece w wide (m) of r ohms, by the PDK's model."""
    return (r - 2.0 * RPPD_END / w) * (w + RPPD_DW) / RPPD_SHEET


# Two pieces that are not alike, by the PDK's model (res_typ_mismatch): a sigma of the sheet's
# resistance in percent for a square micron, of the width in microns for a piece a micron long
# and of the length in microns for a piece a micron wide.
RPPD_MM = (2.0, 6e-3, 6e-3)


def rppd_spread(w, l, units=1):
    """Sigma of what `units` pieces in series, each w wide and l long (m),
    are from their value, as a share of it: the PDK's model of pieces that
    are not alike.  The sheet's error is less as the square root of a
    piece's area, the width's as that of its length and the length's as
    that of its width; the resistance at the ends goes with the width."""
    wu, lu = w * 1e6, l * 1e6
    body = RPPD_SHEET * l / (w + RPPD_DW) / rppd_value(w, l)
    sheet, width, length = RPPD_MM
    one = ((body * 0.01 * sheet) ** 2 / (wu * lu) + (body * length / lu) ** 2 / wu + (width / wu) ** 2 / lu) ** 0.5
    return one / units ** 0.5


# The PDK's capacitor between Metal5 and TopMetal1 (cmim), as its generator draws one.
MIM_MIN = 1140              # MIM.a: the insulator's least width
MIM_PLATE = 600             # MIM.c: Metal5 past the insulator
MIM_VIA = 420               # a via from the insulator's top to TopMetal1 (TV1.a), and the least between two (TV1.b)
MIM_VIA_IN = 360            # MIM.d: the insulator past such a via
TOP_PAST = 420              # TV1.d: TopMetal1 past a via under it
TOP_MIN = 1640              # TM1.a, TM1.b: TopMetal1's least width and space
TOP_VIA_M5 = 100            # TV1.c: Metal5 past a via to TopMetal1
MIM_AREA, MIM_EDGE = 1.5e-3, 40e-12        # F/m2 and F/m of its edge: the PDK's model (cap_cmim), typical


def mim_value(w, l):
    """Farads of a capacitor w by l (nm), by the PDK's model."""
    return MIM_AREA * w * l * 1e-18 + MIM_EDGE * 2.0 * (w + l) * 1e-9


MIM_MM = 0.01               # two that are not alike, by the PDK's model (cap_cmim): sigma, as a share, for a square micron


def mim_spread(c):
    """Sigma of what a capacitor of c farads is from its value, as a share
    of it, by the PDK's model of capacitors that are not alike: MIM_MM for
    a square micron, and less as the square root of the area."""
    return MIM_MM / (c / MIM_AREA * 1e12) ** 0.5


def mim_size(c, across=2300):
    """(w, l) in nm, on the grid, of the capacitor nearest c farads that is
    at most `across` wide: as nearly square as that allows, and no smaller
    than the process's least."""
    side = (c / MIM_AREA) ** 0.5 * 1e9
    w = int(min(across, max(MIM_MIN, round(side / GRID) * GRID)))
    l = (c - MIM_EDGE * 2.0 * w * 1e-9) / (MIM_AREA * w * 1e-9 + 2.0 * MIM_EDGE) * 1e9
    return w, int(max(MIM_MIN, round(l / GRID) * GRID))


def mim(cell, x, y, w, l, out=1):
    """A capacitor: its insulator w high and l long (nm) with its corner at
    x, y; the lower plate, Metal5, 600 nm past it all round; the upper
    plate's vias, and TopMetal1 over them, which goes on past the lower
    plate at the right end (out=1) or the left (-1) and comes down there
    through one via onto a piece of Metal5 of its own, with a via to
    Metal4 under it.  Returns dict(plate: the lower plate's Metal5, pad:
    that piece's rectangle (the upper plate's net, to be drawn on Metal4 as a
    pin or as metal), top: a point on the TopMetal1)."""
    if w < MIM_MIN or l < MIM_MIN:
        raise ValueError("%s: a capacitor of %d by %d nm is under the process's least" % (cell.name, w, l))
    cell.box("MIM", x, y, x + l, y + w)
    plate = (x - MIM_PLATE, y - MIM_PLATE, x + l + MIM_PLATE, y + w + MIM_PLATE)
    cell.metal("Metal5", *plate)
    pitch = 3 * MIM_VIA
    nx = max(1, (l - 2 * MIM_VIA_IN - MIM_VIA) // pitch + 1)
    ny = max(1, (w - 2 * MIM_VIA_IN - MIM_VIA) // pitch + 1)
    fx = x + (l - ((nx - 1) * pitch + MIM_VIA)) // 2
    fy = y + (w - ((ny - 1) * pitch + MIM_VIA)) // 2
    fx, fy = fx - fx % GRID, fy - fy % GRID
    for i in range(nx):
        for j in range(ny):
            cell.box("Vmim", fx + i * pitch, fy + j * pitch, fx + i * pitch + MIM_VIA, fy + j * pitch + MIM_VIA)
    # the piece of Metal5 the upper plate comes down on, past the lower plate
    size = MIM_VIA + 2 * TOP_VIA_M5
    px = plate[2] + SPACE if out > 0 else plate[0] - SPACE - size
    py = y + (w - size) // 2
    py -= py % GRID
    pad = (px, py, px + size, py + size)
    cell.metal("Metal5", *pad)
    cell.box("TopVia1", px + TOP_VIA_M5, py + TOP_VIA_M5, px + TOP_VIA_M5 + MIM_VIA, py + TOP_VIA_M5 + MIM_VIA)
    cx, cy = px + size // 2, py + size // 2
    cell.box("Via4", cx - VIA, cy - VIA, cx + VIA, cy + VIA)
    # TopMetal1: over the vias and the pad's, at least as wide as the rule asks
    ty0 = min(fy - TOP_PAST, py + TOP_VIA_M5 - TOP_PAST)
    ty1 = max(fy + (ny - 1) * pitch + MIM_VIA + TOP_PAST, py + size - TOP_VIA_M5 + TOP_PAST)
    if ty1 - ty0 < TOP_MIN:
        ty0 -= -(-(TOP_MIN - (ty1 - ty0)) // (2 * GRID)) * GRID
        ty1 = ty0 + TOP_MIN
    tx0, tx1 = fx - TOP_PAST, fx + (nx - 1) * pitch + MIM_VIA + TOP_PAST
    if out > 0:
        tx1 = px + size - TOP_VIA_M5 + TOP_PAST
    else:
        tx0 = px + TOP_VIA_M5 - TOP_PAST
    if tx1 - tx0 < TOP_MIN:
        tx0, tx1 = (tx1 - TOP_MIN, tx1) if out > 0 else (tx0, tx0 + TOP_MIN)
    cell.box("TopMetal1", tx0, ty0, tx1, ty1)
    return dict(plate=plate, pad=pad, top=((tx0 + tx1) // 2, (ty0 + ty1) // 2), topmetal=(tx0, ty0, tx1, ty1),
                insulator=(x, y, x + l, y + w))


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
