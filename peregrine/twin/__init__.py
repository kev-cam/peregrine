# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Transistor twins of the blocks.

A twin is a SPICE subckt with the ports of the block it stands in for, built
from a process's devices and sized by simulation to do what the block's
parameters say.  `pgrin check --twin` then runs the link with it.  The twin
of a digital block (the serializer's tree, the deserializer's, the pattern
generator) is the process's standard cells, and is run on a bench of its own.
So is the comparators': they are clocked, in two sets that take alternate
symbols, and give a bit two symbols after it was decided, where the block
compares all the time and is read at once.

The expected-waveform generators' twin is one circuit for all of a link's
generators, and the link check gives the receiver that one block in their
place.  The delay's twin gives its edge later than the block does, by what
its comparator takes, and the link check gives the receiver's clock that
much earlier.  The alignment loops' twin counts symbols, and the link check
gives it the receiver's strobe, which the block has no port for.

All but those three can be laid out (LAID_OUT): the standard cells by a placer and a
router (tree_layout.py), the line driver, the comparators and the difference
integrator as cells of their own in the standard cells' rows, placed here and
wired by the router (rows.py, row_layout.py); what is inside a comparator's
cell is drawn with it, by hand, so that its two sides are alike, and the
integrator's resistors and capacitors are drawn as the PDK's generators draw
them.  What is measured on a twin is measured again on the circuit extracted
from its layout.
"""

import os

from ..check import load

# block suffix -> {process: module}
def _registry():
    from . import (cmp_sg13g2, dint_sg13g2, drv_sg13g2, dtree_sg13g2, pat_sg13g2, pred_sg13g2, sync_sg13g2,
                   tgen_sg13g2, tree_sg13g2, vcdl_sg13g2)
    return {"dint": {"sg13g2": dint_sg13g2}, "drv": {"sg13g2": drv_sg13g2}, "cmp": {"sg13g2": cmp_sg13g2},
            "tree": {"sg13g2": tree_sg13g2}, "dtree": {"sg13g2": dtree_sg13g2}, "pat": {"sg13g2": pat_sg13g2},
            "tgen": {"sg13g2": tgen_sg13g2}, "pred": {"sg13g2": pred_sg13g2}, "vcdl": {"sg13g2": vcdl_sg13g2},
            "sync": {"sg13g2": sync_sg13g2}}


# The twins the link check can take in a block's place (the generators' one in place of all of them).
IN_THE_LINK = ("dint", "drv", "pred", "vcdl", "sync")
# The twins that are standard cells: they can be laid out, and written without being run.
STANDARD_CELLS = ("tree", "dtree", "pat", "tgen")
# The twins that can be laid out: the standard cells by a placer; the line
# driver, the comparators and the integrator as cells of their own in the same rows.
LAID_OUT = STANDARD_CELLS + ("drv", "cmp", "dint")
# The twins that are run on a bench of their own and not in the link: the
# standard cells, and the comparators, which are clocked where the block is not.
ON_A_BENCH = STANDARD_CELLS + ("cmp",)


def generator(block, process):
    """The module that builds a block's twin on a process."""
    return _registry()[block][process]


def twin_paths(ip_dir, name, block, process):
    """(file, subckt) of a block's twin inside an IP directory."""
    sub = "%s_%s_%s" % (name, block, process)
    return os.path.join(ip_dir, "twins", sub + ".sp"), sub


def drawn(ip_dir, block, seed, pdk_root=None):
    """The twin `pgrin twin` wrote for a block, written again for the link
    with every part's error drawn with `seed` (its generator's redraw()):
    (file, subckt), the file beside the twin's.  The subckt's name is the
    twin's, so the link takes the one or the other.  ValueError for a twin
    that was not written, or whose generator draws no errors."""
    import json
    from ..pdk import sg13g2
    name, _, design = load(ip_dir)
    process = design.spec.process
    reg = _registry()
    module = reg.get(block, {}).get(process)
    if module is None or not hasattr(module, "redraw"):
        raise ValueError("no twin of %r whose parts' errors can be drawn (have: %s)" % (
            block, ", ".join(sorted(b for b in reg if any(hasattr(m, "redraw") for m in reg[b].values())))))
    path, sub = twin_paths(ip_dir, name, block, process)
    stem = os.path.splitext(path)[0]
    if not os.path.isfile(stem + ".json"):
        raise ValueError("no twin of %r in %s: run `pgrin twin %s %s` first" % (
            block, os.path.join(ip_dir, "twins"), ip_dir, block))
    with open(stem + ".json") as f:
        record = json.load(f)
    out = "%s_drawn%d.sp" % (stem, seed)
    with open(out, "w") as f:
        f.write(module.redraw(record, design, seed, sg13g2.Cards(pdk_root, tag=module.CARD_TAG)))
    return out, sub


def build(ip_dir, block, pdk_root=None, log=print, layout=False, run=True):
    """Size, write and characterize the twin of one block of an IP.

    layout: for a twin that can be laid out (LAID_OUT), also lay it out and
    extract the circuit from the layout.  run: False writes such a twin
    without running it (not the line driver or the integrator, which are
    sized by running them).

    Returns the twin's record (also written beside it as JSON).
    """
    name, record, design = load(ip_dir)
    process = design.spec.process
    reg = _registry()
    if block not in reg:
        raise ValueError("no twin generator for block %r (have: %s)" % (block, ", ".join(sorted(reg))))
    if process is None:
        raise ValueError("this IP was generated without a process: generate it with --process "
                         "(have: %s)" % ", ".join(sorted(reg[block])))
    if process not in reg[block]:
        raise ValueError("no %s twin on process %r" % (block, process))
    if layout or not run:
        if block not in LAID_OUT:
            raise ValueError("--layout and --no-run are for the twins that have a layout: %s" % ", ".join(LAID_OUT))
        return reg[block][process].build(ip_dir, name, design, pdk_root=pdk_root, log=log, layout=layout, run=run)
    return reg[block][process].build(ip_dir, name, design, pdk_root=pdk_root, log=log)


def layouts(record):
    """The layout records in a twin's record: [(key, record)], key None for
    a twin with one layout (the comparators have three)."""
    lay = record.get("layout")
    if not isinstance(lay, dict):
        return []
    if "stream" in lay and "dir" in lay:
        return [(None, lay)]
    return [(k, v) for k, v in sorted(lay.items()) if isinstance(v, dict) and "stream" in v and "dir" in v]


def lvs(ip_dir, pdk_root=None, log=print):
    """Run the PDK's own LVS (pdk_lvs.py) on every layout the IP's twins have,
    as they are in ip_dir/twins, and write what it finds into their records.

    Returns [dict(block, layout, lvs_clean, lvs_note)]: one for each layout.
    """
    import glob
    import json
    from . import pdk_lvs
    twins = os.path.join(ip_dir, "twins")
    reg = _registry()
    out = []
    for path in sorted(glob.glob(os.path.join(twins, "*.json"))):
        with open(path) as f:
            record = json.load(f)
        found = layouts(record) if isinstance(record, dict) else []
        if not found:
            continue
        gen = reg.get(record.get("block"), {}).get(record.get("process"))
        passives = gen.lvs_passives(record["size"]) if hasattr(gen, "lvs_passives") else ()
        for key, lay in found:
            sub = lay["dir"][:-len("_layout")]
            res = pdk_lvs.check(os.path.join(twins, lay["dir"]), sub, pdk_root, passives)
            lay["stream"].update(res)
            log("  %-28s the PDK's LVS: %s" % (sub, pdk_lvs.text(res)))
            out.append(dict(block=record.get("block"), layout=sub, **res))
        with open(path, "w") as f:
            json.dump(record, f, indent=1)
    return out
