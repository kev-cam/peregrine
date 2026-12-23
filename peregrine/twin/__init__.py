# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Transistor twins of the blocks.

A twin is a SPICE subckt with the ports of the block it stands in for, built
from a process's devices and sized by simulation to do what the block's
parameters say.  `pgrin check --twin` then runs the link with it.  The twin
of a digital block (the serializer's tree) is the process's standard cells,
and is run on a bench of its own.
"""

import os

from ..check import load

# block suffix -> {process: module}
def _registry():
    from . import dint_sg13g2, tree_sg13g2
    return {"dint": {"sg13g2": dint_sg13g2}, "tree": {"sg13g2": tree_sg13g2}}


# The twins the link check can take in a block's place.
IN_THE_LINK = ("dint",)


def generator(block, process):
    """The module that builds a block's twin on a process."""
    return _registry()[block][process]


def twin_paths(ip_dir, name, block, process):
    """(file, subckt) of a block's twin inside an IP directory."""
    sub = "%s_%s_%s" % (name, block, process)
    return os.path.join(ip_dir, "twins", sub + ".sp"), sub


def build(ip_dir, block, pdk_root=None, log=print, layout=False, run=True):
    """Size, write and characterize the twin of one block of an IP.

    layout: for the serializer's tree, also place and route it and extract
    the circuit from the layout.  run: False writes that twin without
    running it.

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
        if block != "tree":
            raise ValueError("--layout and --no-run are for the serializer's tree")
        return reg[block][process].build(ip_dir, name, design, pdk_root=pdk_root, log=log, layout=layout, run=run)
    return reg[block][process].build(ip_dir, name, design, pdk_root=pdk_root, log=log)
