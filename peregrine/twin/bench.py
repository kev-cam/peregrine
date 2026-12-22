# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""Run a block on its own: a small Verilog top for the control signals, the
block and its stimulus in SPICE, simulated on vamos like the link is."""

import os
import shutil
import signal
import subprocess

import numpy as np

from .. import rawfile
from ..check import find_vamos, run_directory, _rawfile_reader


class Waves:
    """The analog waveforms of a run."""

    def __init__(self, raw):
        # Everything is read now: the run directory does not outlive the run.
        # As one table of numbers, which is the size of the file and no more.
        self.names = raw.names()
        table = raw.table()
        self._cols = {n: table[:, k] for k, n in enumerate(self.names)}
        self.t = self._cols["time"]

    def col(self, suffix):
        c = [n for n in self.names if n.endswith(suffix) and "flow" not in n]
        if len(c) != 1:
            raise ValueError("node *%s: %d matches in the rawfile" % (suffix, len(c)))
        return self._cols[c[0]]

    def flow(self, suffix):
        c = [n for n in self.names if n.endswith(suffix) and "flow" in n]
        if len(c) != 1:
            raise ValueError("branch *%s: %d matches in the rawfile" % (suffix, len(c)))
        return self._cols[c[0]]

    def at(self, suffix, times):
        return np.interp(times, self.t, self.col(suffix))


def run(files, top, prefix, timeout=600.0, keep=False):
    """Compile and run on vamos.  `files` is {name: text}; the Verilog top
    module is in tb.v and the SPICE cells in cells.sp.  Returns Waves.
    """
    vamos = find_vamos()
    if not vamos:
        raise ValueError("vamos not found: put it on PATH or set VAMOS")
    work = run_directory("pgrin-bench-")
    try:
        for name, text in files.items():
            path = os.path.join(work, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(text)
        out = ""
        for cmd in ([vamos, "-vcs-ams", "-sverilog", "tb.v", "-top", top], ["./simv"]):
            proc = subprocess.Popen(cmd, cwd=work, env=dict(os.environ, SVCD_RAW="binary"),
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    universal_newlines=True, start_new_session=True)
            try:
                text, _ = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.communicate()
                raise ValueError("the block simulation gave no result after %g s" % timeout)
            out += text
            if proc.returncode != 0:
                break
        raw = os.path.join(work, prefix + ".raw")
        if "co-simulation finished" not in out or not os.path.exists(raw):
            keep = True
            tail = "\n".join(l[:240] for l in out.strip().splitlines()[-12:])
            raise ValueError("the block simulation failed (kept in %s):\n%s" % (work, tail))
        return Waves(rawfile.read(raw, fallback=_rawfile_reader(vamos)))
    finally:
        if not keep:
            shutil.rmtree(work, ignore_errors=True)
