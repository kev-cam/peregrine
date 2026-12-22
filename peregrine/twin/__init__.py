# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Transistor twins of the behavioral blocks.

A twin is a SPICE subckt with the ports of the block it stands in for, built
from a process's devices and sized by simulation to do what the block's
parameters say.  `pgrin check --twin` then runs the link with it.
"""

import os

from ..check import load

# block suffix -> {process: module}
def _registry():
    from . import dint_sg13g2
    return {"dint": {"sg13g2": dint_sg13g2}}


def twin_paths(ip_dir, name, block, process):
    """(file, subckt) of a block's twin inside an IP directory."""
    sub = "%s_%s_%s" % (name, block, process)
    return os.path.join(ip_dir, "twins", sub + ".sp"), sub


def build(ip_dir, block, pdk_root=None, log=print):
    """Size, write and characterize the twin of one block of an IP.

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
    return reg[block][process].build(ip_dir, name, design, pdk_root=pdk_root, log=log)
