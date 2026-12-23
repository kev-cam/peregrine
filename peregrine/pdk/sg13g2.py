# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""IHP SG13G2: device models for transistor twins.

The PDK is not copied here.  Its ngspice model files are read from the
user's checkout ($PDK_ROOT/ihp-sg13g2, the IHP convention) and written out
as plain model cards for one corner, in the form vamos reads: the PDK's own
PSP 103 Verilog-A source through `.hdl`, with `.model` cards of numbers
(class Cards).  With these cards VACASK gives the drain currents and the
switching charge of the PDK's library on ngspice (tests/test_twin.py checks
it when ngspice is there).
"""

import os
import re

PDK = "ihp-sg13g2"
VDD = 1.2                       # low-voltage MOS supply, V
L_MIN = {"n": 0.13e-6, "p": 0.13e-6}
W_MIN = 0.15e-6
# card name -> (PDK model name, the PDK's wrapper subckt)
MOS = {"sg13_lv_nmos": "sg13g2_lv_nmos_psp", "sg13_lv_pmos": "sg13g2_lv_pmos_psp"}


def pdk_root(root=None):
    """The directory that holds ihp-sg13g2: `root`, or $PDK_ROOT."""
    root = root or os.environ.get("PDK_ROOT")
    if not root:
        raise ValueError("the IHP SG13G2 PDK is needed: set PDK_ROOT to its checkout "
                         "(the directory that holds ihp-sg13g2)")
    if not os.path.isdir(os.path.join(root, PDK, "libs.tech")):
        raise ValueError("%s: no %s/libs.tech there" % (root, PDK))
    return root


def psp_source(root=None):
    """Path of the PDK's PSP 103 Verilog-A source."""
    return os.path.join(pdk_root(root), PDK, "libs.tech", "verilog-a", "psp103", "psp103.va")


_STANDARD = ("disciplines.vams", "constants.vams", "discipline.h", "constants.h")


def psp_single_file(root=None):
    """The PDK's PSP 103 source as one text, its own includes written in.

    vamos compiles a `.hdl` file from a copy, where files it includes by
    relative name are not found; the standard headers stay as includes.
    """
    def expand(path, depth=0):
        if depth > 8:
            raise ValueError("%s: includes nested too deeply" % path)
        out = []
        with open(path) as f:
            for line in f:
                m = re.match(r'\s*`include\s+"([^"]+)"', line)
                if m and m.group(1) not in _STANDARD:
                    out.append(expand(os.path.join(os.path.dirname(path), m.group(1)), depth + 1))
                else:
                    out.append(line)
        return "".join(out)
    text = expand(psp_source(root))
    # VACASK knows a compiled module by its name in lower case, and vamos
    # passes the name as the source spells it: spell it in lower case here.
    text, n = re.subn(r"^module\s+PSP103VA\s*\(", "module psp103va(", text, flags=re.M)
    if n != 1:
        raise ValueError("%s: module PSP103VA not found" % psp_source(root))
    return text


def _params(text):
    """Numeric .param values of a piece of library text."""
    return {name.lower(): float(val)
            for name, val in re.findall(r"^\s*\.param\s+(\w+)\s*=\s*([-+.\deE]+)", text, re.M | re.I)}


def _corner_params(text, corner):
    """The .param values of one .LIB section of the corner file."""
    m = re.search(r"^\.LIB\s+%s\s*$(.*?)^\.ENDL" % re.escape(corner), text, re.M | re.S | re.I)
    if not m:
        raise ValueError("corner %r not found in the PDK's cornerMOSlv.lib" % corner)
    return _params(m.group(1))


def _evaluate(expr, env):
    """A parameter expression of the PDK file as a number."""
    e = expr.strip().lower()
    # C conditionals, innermost first: (a ? b : c)
    cond = re.compile(r"\(([^()?:]+)\?([^()?:]+):([^()?:]+)\)")
    while cond.search(e):
        e = cond.sub(r"((\2) if (\1) else (\3))", e)
    names = dict(env)
    names.update(sqrt=lambda x: x ** 0.5)
    return float(eval(e, {"__builtins__": {}}, names))


class Cards:
    """The PDK's low-voltage MOS as model cards, one for each geometry used.

    In the PDK's library a device is a wrapper subckt around the model, and a
    few model parameters are worked out from the wrapper's own width, length
    and finger count (the fringe capacitance is divided by the fingers).  A
    card is therefore made for each (device, w, l, fingers) that is asked for.
    """

    def __init__(self, root=None, corner="mos_tt", tag=""):
        # tag: put before every card's name.  Two twins in one simulation
        # each bring their cards, and a simulator takes a name once.
        self.tag = tag
        self.root = pdk_root(root)
        # The ngspice files are the PDK's reference.  (Its Xyce files give the
        # same numbers plus the gate and bulk resistances of the RF model.)
        base = os.path.join(self.root, PDK, "libs.tech", "ngspice", "models")
        with open(os.path.join(base, "cornerMOSlv.lib")) as f:
            self._env = _corner_params(f.read(), corner)
        with open(os.path.join(base, "sg13g2_moslv_mod.lib")) as f:
            self._env.update(_params(f.read()))     # the library's own switches (SWSOA)
        # A schematic-level device without mismatch, as the wrapper defaults.
        self._env.update(pre_layout=1.0, rfmode=0.0, m=1.0, mm_ok=1.0)
        with open(os.path.join(base, "sg13g2_moslv_parm.lib")) as f:
            text = "\n".join(l for l in f.read().splitlines() if not l.startswith("*"))
        self._body = {}
        for card, model in MOS.items():
            m = re.search(r"^\.model\s+%s\s+\S+((?:.*\n(?:\+.*\n?)*))" % re.escape(model), text, re.M | re.I)
            if not m:
                raise ValueError("model %s not found in the PDK's sg13g2_moslv_parm.lib" % model)
            self._body[card] = re.findall(r"(\w+)\s*=\s*(?:'([^']*)'|([-+.\deE]+))",
                                          m.group(1).replace("\n+", " "))
        self._cards = {}

    def params(self, card, w, l, ng=1):
        """{parameter: value} of the model of one device of this geometry."""
        if card not in self._body:
            raise ValueError("unknown device %r (have: %s)" % (card, ", ".join(sorted(self._body))))
        env = dict(self._env, w=float(w), l=float(l), ng=float(ng))
        out = {}
        for key, quoted, plain in self._body[card]:
            out[key.lower()] = _evaluate(quoted, env) if quoted else float(plain)
        if len(out) < 200 or "type" not in out:
            raise ValueError("model of %s: only %d parameters read" % (card, len(out)))
        # The PDK's cards are quasi-static (swnqs = 0).  The plain PSP 103
        # module does not have the two non-quasi-static parameters at all.
        if out.pop("swnqs", 0.0) != 0.0:
            raise ValueError("model of %s asks for the non-quasi-static model (swnqs)" % card)
        out.pop("munqso", None)
        out.pop("level", None)                      # ngspice's own key, not the model's
        return out

    def name(self, card, w, l, ng=1):
        """The card for this geometry; it is made if it is new."""
        tag = lambda x: ("%.4g" % (x * 1e6)).replace(".", "p")
        name = "%s%s_w%su_l%su_ng%d" % (self.tag, card, tag(w), tag(l), ng)
        if name not in self._cards:
            self._cards[name] = self.params(card, w, l, ng)
        return name

    def mos(self, name, d, g, s, b, card, w, l, ng=1, mult=1, dialect="vamos"):
        """One transistor as a netlist line.

        dialect "vamos": an instance of this geometry's card, with the
        junction areas and perimeters the PDK's wrapper would give it.
        dialect "ngspice": the PDK's own wrapper subckt, for its own library.
        """
        if dialect == "ngspice":
            return "x%s %s %s %s %s %s w=%.6g l=%.6g ng=%d m=%d" % (name, d, g, s, b, card, w, l, ng, mult)
        a_s, a_d, p_s, p_d = junctions(w, ng)
        return ("x%s %s %s %s %s %s w=%.6g l=%.6g nf=%d mult=%d as=%.6g ad=%.6g ps=%.6g pd=%.6g ngcon=2"
                % (name, d, g, s, b, self.name(card, w, l, ng), w, l, ng, mult, a_s, a_d, p_s, p_d))

    def text(self, va_file=None):
        """`.hdl` and every card made so far, as the top of a SPICE file."""
        out = ['.hdl "%s"' % (va_file or "psp103_sg13g2.va")]
        for name, params in sorted(self._cards.items()):
            out.append(".model %s psp103va" % name)
            items = ["%s=%.10g" % kv for kv in sorted(params.items())]
            for i in range(0, len(items), 6):
                out.append("+ " + " ".join(items[i:i + 6]))
        return "\n".join(out) + "\n"


TEMP = 27.0                     # C, the temperature the PDK's models are used at
Z1, Z2 = 0.34e-6, 0.38e-6       # m, drain/source extents the PDK's wrapper assumes


def junctions(w, ng):
    """(as, ad, ps, pd) of a device of total width w and ng fingers, as the
    PDK's device wrapper works them out for a schematic."""
    wf = max(w / ng, W_MIN)
    if ng % 2:
        a = wf * (Z1 + (ng - 1) / 2.0 * Z2)
        p = 2.0 * (wf * ((ng - 1) / 2.0 + 1.0) + Z1 + (ng - 1) / 2.0 * Z2)
        return a, a, p, p
    return (wf * (2.0 * Z1 + max(0.0, (ng - 2) / 2.0) * Z2), wf * Z2 / 2.0 * ng,
            2.0 * (wf * (2.0 + max(ng - 2, 0) / 2.0) + 2.0 * Z1 + max(ng - 2, 0) / 2.0 * Z2),
            (wf + Z2) * ng)
