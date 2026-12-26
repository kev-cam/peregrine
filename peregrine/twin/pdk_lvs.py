# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""The PDK's own layout-versus-schematic check of a twin's layout.

pgrin's extractor (layopt) finds a layout's transistors and compares them
with the twin's; it is pgrin's, and so is what it is told about resistors
and capacitors.  This is the same question put to a tool that is not: IHP's
KLayout LVS deck recognizes the devices from the GDS by the PDK's own rules
(transistors, the polysilicon resistor, the capacitor between Metal5 and
TopMetal1), and compares them and their nets with the twin's netlist:
kinds, sizes, connections and the block's pins by name.

  the reference   <sub>_lvs.cdl: the twin's transistors (<sub>_ref.cir, as
                  layopt is given them), its resistors and capacitors piece
                  by piece as the twin says they are drawn, and the pins the
                  DEF has, with the two supplies.
  the layout      <sub>_lvs.gds: <sub>.gds with the texts taken out of every
                  cell but the top one, the supplies' names left.  The deck
                  is run flat, and a standard cell's own pin names (A, X,
                  CLK) would be read as pins of the block.  No shape is
                  changed.
  the run         the PDK's run_lvs.py in <sub>_lvs/, flat, with its strict
                  check of the top's pins.  It asks for KLayout 0.30.2 or
                  later; where the klayout on PATH is older, PGRIN_LVS_KLAYOUT
                  names a directory that holds a newer one (tools/klayout-box
                  makes one in a container), and without one the check is
                  not run and the record says so.
"""

import os
import re
import shutil
import subprocess
import sys

from ..pdk import sg13g2

NEEDS = (0, 30, 2)                      # the KLayout the PDK's run_lvs.py asks for
SUPPLIES = ("vdd", "vss")

STRIP = r"""# A layout for the PDK's LVS, run flat: the texts of every cell but the top one taken out,
# the supplies' names left.  Written by pgrin.
import pya
ly = pya.Layout()
ly.read(src)
keep = set(supplies.upper().split(","))
head = ly.cell(top)
for cell in ly.each_cell():
    if cell.cell_index() == head.cell_index():
        continue
    for li in ly.layer_indexes():
        shapes = cell.shapes(li)
        for s in [s for s in shapes.each(pya.Shapes.STexts) if s.text.string.upper() not in keep]:
            shapes.erase(s)
ly.write(dst)
"""


def klayout_dir():
    """The directory of the klayout the check is run with: PGRIN_LVS_KLAYOUT,
    or the one on PATH.  None if there is none."""
    given = os.environ.get("PGRIN_LVS_KLAYOUT")
    if given:
        return given if os.path.isfile(os.path.join(given, "klayout")) else None
    exe = shutil.which("klayout")
    return os.path.dirname(exe) if exe else None


def klayout_version(where):
    """(major, minor, patch) of the klayout in the directory `where`, or None."""
    try:
        out = subprocess.run([os.path.join(where, "klayout"), "-b", "-v"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             universal_newlines=True, timeout=120).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"KLayout (\d+)\.(\d+)(?:\.(\d+))?", out)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)) if m else None


def runner(pdk_root=None):
    return os.path.join(sg13g2.pdk_root(pdk_root), sg13g2.PDK, "libs.tech", "klayout", "tech", "lvs", "run_lvs.py")


def available(pdk_root=None):
    """None if the check can be run here, else why not."""
    try:
        script = runner(pdk_root)
    except (OSError, ValueError) as e:
        return "no PDK (%s)" % e
    if not os.path.isfile(script):
        return "the PDK has no LVS runner (%s)" % script
    where = klayout_dir()
    if not where:
        return "no klayout"
    v = klayout_version(where)
    if v is None:
        return "klayout does not say its version"
    if v < NEEDS:
        return "KLayout %d.%d.%d is older than the PDK's LVS takes (%d.%d.%d): PGRIN_LVS_KLAYOUT names a newer one's directory" % (
            v + NEEDS)
    return None


def pins(def_text):
    """The names in a DEF's PINS section."""
    m = re.search(r"^PINS\b.*?^END PINS", def_text, re.M | re.S)
    return re.findall(r"^\s*-\s+(\S+)", m.group(0), re.M) if m else []


def _um(v):
    return "%.6gu" % (1e6 * v)


def reference(sub, pin_names, transistors, passives=(), ground="0"):
    """The twin as the PDK's LVS reads a schematic.

    transistors: SPICE M lines (row_layout.reference()); passives: dicts,
    each the PDK's device as it is drawn: dict(kind="rppd", a, b, w, l) or
    dict(kind="cap_cmim", top, bottom, w, l), nets by the twin's names,
    sizes in m.  The twin's ground (`ground`) is the supply vss here, as it
    is named in the layout.
    """
    net = lambda n: "vss" if n == ground else n
    lines = ["* %s: what the PDK's LVS compares its layout with.  Written by pgrin." % sub,
             ".SUBCKT %s %s" % (sub, " ".join([p for p in pin_names if p.lower() not in SUPPLIES] + list(SUPPLIES)))]
    for line in transistors.splitlines():
        t = line.split()
        if not t or t[0][0] not in "mM":
            continue
        lines.append(" ".join([t[0]] + [net(n) for n in t[1:5]] + t[5:]))
    for i, p in enumerate(passives):
        if p["kind"] == "rppd":
            lines.append("R%d %s %s vss rppd w=%s l=%s m=1" % (i + 1, net(p["a"]), net(p["b"]), _um(p["w"]), _um(p["l"])))
        elif p["kind"] == "cap_cmim":
            lines.append("C%d %s %s cap_cmim w=%s l=%s m=1" % (i + 1, net(p["top"]), net(p["bottom"]), _um(p["w"]), _um(p["l"])))
        else:
            raise ValueError("the PDK's LVS is not given a %s by pgrin" % p["kind"])
    return "\n".join(lines + [".ENDS"]) + "\n"


def view(work, sub, src, dst, env=None):
    """Write the layout `src` as `dst` with the texts taken out of every
    cell but the top one `sub`, the supplies' names left (KLayout, run in
    `work`).  True if it was written."""
    with open(os.path.join(work, sub + "_lvs_view.py"), "w") as f:
        f.write(STRIP)
    if os.path.exists(dst):
        os.remove(dst)
    subprocess.run(["klayout", "-zz", "-r", sub + "_lvs_view.py", "-rd", "src=" + src, "-rd", "dst=" + dst,
                    "-rd", "top=" + sub, "-rd", "supplies=" + ",".join(SUPPLIES)], cwd=work, env=env,
                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, timeout=600)
    return os.path.isfile(dst)


def check(work, sub, pdk_root=None, passives=(), ground="0", timeout=3600):
    """Run the PDK's LVS on the layout <sub>.gds in `work` against the twin
    (<sub>_ref.cir, `passives`), its pins those of <sub>.def.

    Returns dict(lvs_clean: True if the PDK's check finds the layout to be
    the twin's netlist, False if not, None if it was not run; lvs_note: why
    not, or what the run said when it gave no verdict).
    """
    out = dict(lvs_clean=None, lvs_note=None)
    files = {k: os.path.join(work, sub + ext) for k, ext in (("gds", ".gds"), ("def", ".def"), ("ref", "_ref.cir"))}
    missing = [os.path.basename(f) for f in files.values() if not os.path.isfile(f)]
    if missing:
        out["lvs_note"] = "no %s" % ", ".join(missing)
        return out
    why = available(pdk_root)
    if why:
        out["lvs_note"] = why
        return out
    env = dict(os.environ, PATH=klayout_dir() + os.pathsep + os.environ.get("PATH", ""))
    with open(files["def"]) as f:
        pin_names = pins(f.read())
    with open(files["ref"]) as f:
        text = reference(sub, pin_names, f.read(), passives, ground)
    with open(os.path.join(work, sub + "_lvs.cdl"), "w") as f:
        f.write(text)
    flat = os.path.join(work, sub + "_lvs.gds")
    if not view(work, sub, files["gds"], flat, env):
        out["lvs_note"] = "KLayout did not write the layout for the check"
        return out
    run_dir = os.path.join(work, sub + "_lvs")
    shutil.rmtree(run_dir, ignore_errors=True)
    proc = subprocess.run([sys.executable, runner(pdk_root), "--layout=" + flat, "--netlist=" + os.path.join(work, sub + "_lvs.cdl"),
                           "--run_dir=" + run_dir, "--topcell=" + sub, "--run_mode=flat"], cwd=work, env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True, timeout=timeout)
    with open(os.path.join(work, sub + "_lvs.log"), "w") as f:
        f.write(proc.stdout)
    status = re.search(r"\|\s*Status\s*\|\s*(\w+)", proc.stdout)
    if status and status.group(1) == "PASS" and "Netlists match" in proc.stdout:
        out["lvs_clean"] = True
    elif status and status.group(1) == "FAIL":
        out["lvs_clean"] = False
    else:
        tail = [l for l in proc.stdout.splitlines() if l.strip()]
        out["lvs_note"] = "the PDK's LVS gave no verdict (%s)" % (tail[-1][-120:] if tail else "it said nothing")
    return out


def text(stream):
    """What a layout's record says of the check, for a summary."""
    clean = stream.get("lvs_clean")
    if clean is None:
        return "not run" + (" (%s)" % stream["lvs_note"] if stream.get("lvs_note") else "")
    return "the layout is the twin's netlist" if clean else "the layout is NOT the twin's netlist"
