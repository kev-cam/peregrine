"""IHP SG13G2: device models for transistor twins.

The PDK is not copied here.  Its model files are read from the user's
checkout ($PDK_ROOT/ihp-sg13g2, the IHP convention) and written out as plain
model cards for one corner, in the form vamos reads: the PDK's own PSP 103
Verilog-A source through `.hdl`, with a `.model` card of numbers.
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


def _corner_params(text, corner):
    """The .param values of one .LIB section of the corner file."""
    m = re.search(r"^\.LIB\s+%s\s*$(.*?)^\.ENDL" % re.escape(corner), text, re.M | re.S | re.I)
    if not m:
        raise ValueError("corner %r not found in the PDK's cornerMOSlv.lib" % corner)
    out = {}
    for name, val in re.findall(r"^\.param\s+(\w+)\s*=\s*([-+.\deE]+)", m.group(1), re.M | re.I):
        out[name.lower()] = float(val)
    return out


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


def model_cards(root=None, corner="mos_tt"):
    """{card name: {parameter: value}} of the low-voltage MOS for one corner.

    Each card is the PDK's PSP 103 model with every expression worked out for
    a schematic-level device (pre_layout=1, rfmode=0) without mismatch.
    """
    base = os.path.join(pdk_root(root), PDK, "libs.tech", "xyce", "models")
    with open(os.path.join(base, "cornerMOSlv.lib")) as f:
        env = _corner_params(f.read(), corner)
    # What the PDK's wrapper passes in; none of it matters once mismatch is off.
    env.update(pre_layout=1.0, rfmode=0.0, ng=1.0, m=1.0, l=1e-6, w=1e-6)
    with open(os.path.join(base, "sg13g2_moslv_parm.lib")) as f:
        lines = [l for l in f.read().splitlines() if not l.startswith("*")]
    text = "\n".join(lines)
    cards = {}
    for card, model in MOS.items():
        m = re.search(r"^\.model\s+%s\s+\S+((?:.*\n(?:\+.*\n?)*))" % re.escape(model), text, re.M | re.I)
        if not m:
            raise ValueError("model %s not found in the PDK's sg13g2_moslv_parm.lib" % model)
        body = m.group(1).replace("\n+", " ")
        params = {}
        for key, quoted, plain in re.findall(r"(\w+)\s*=\s*(?:'([^']*)'|([-+.\deE]+))", body):
            params[key.lower()] = _evaluate(quoted, env) if quoted else float(plain)
        if len(params) < 200 or "type" not in params:
            raise ValueError("model %s: only %d parameters read" % (model, len(params)))
        # The PDK's cards are quasi-static (swnqs = 0).  The plain PSP 103
        # module does not have the two non-quasi-static parameters at all.
        if params.pop("swnqs", 0.0) != 0.0:
            raise ValueError("model %s asks for the non-quasi-static model (swnqs)" % model)
        params.pop("munqso", None)
        cards[card] = params
    return cards


def spice_models(root=None, corner="mos_tt", va_file="psp103_sg13g2.va"):
    """The model section of a twin's SPICE file: `.hdl` and the two cards.

    `va_file` is where the caller has written psp_single_file().  Devices are
    then written `xname d g s b sg13_lv_nmos w=... l=... nf=...`.
    """
    out = ['.hdl "%s"' % va_file]
    for card, params in sorted(model_cards(root, corner).items()):
        out.append(".model %s psp103va" % card)
        items = ["%s=%.10g" % kv for kv in sorted(params.items())]
        for i in range(0, len(items), 6):
            out.append("+ " + " ".join(items[i:i + 6]))
    return "\n".join(out) + "\n"
