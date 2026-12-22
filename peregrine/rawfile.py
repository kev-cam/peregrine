# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# SPDX-FileCopyrightText: 2026 D. Kevin Cameron
# Noncommercial use is free; commercial use needs a license -- see COMMERCIAL.md.
"""A simulator's raw file, read a column at a time.

A run of a link saves every node at every time point: hundreds of columns of
a million rows, some gigabytes.  The checks read a dozen of those columns.
Read whole into Python objects such a file takes several times its size in
memory (24 GB for a three-lane module), which a machine may not have.  Here
only the header is read, the data stays in the file, and a column is copied
out when it is asked for.

The format is the binary one of SPICE3 and its descendants, as VACASK writes
it: header lines, the variables, then `Binary:` and the points as rows of
little-endian doubles.
"""

import os

import numpy as np


class NotBinaryReal(ValueError):
    """The file is not a binary raw file of real values."""


class RawFile:
    """The first plot of a binary raw file of real values."""

    def __init__(self, path):
        self.path = path
        size = os.path.getsize(path)
        want, head, at = 1 << 16, b"", -1
        with open(path, "rb") as f:
            while True:
                head = f.read(want) if not head else head + f.read(want - len(head))
                at = head.find(b"\nBinary:")
                if at >= 0 or len(head) >= size or want >= (1 << 26):
                    break
                want *= 4
        if at < 0:
            raise NotBinaryReal("%s: no binary data (an ASCII raw file, or not a raw file)" % path)
        end = head.find(b"\n", at + 1)
        if end < 0:
            raise NotBinaryReal("%s: cut off in its header" % path)
        self._offset = end + 1
        try:
            text = head[:at].decode("utf-8")
        except UnicodeDecodeError:
            text = head[:at].decode("latin-1")
        fields, names, in_vars = {}, [], False
        for line in text.split("\n"):
            if not in_vars:
                key, sep, value = line.partition(":")
                if not sep:
                    continue
                if key.strip().lower() == "variables":
                    in_vars = True
                    line = value                    # some writers put the first one here
                else:
                    fields[key.strip().lower()] = value.strip()
                    continue
            parts = line.split()
            if len(parts) >= 2 and parts[0].isdigit():
                names.append(parts[1])
        if "complex" in fields.get("flags", "").lower():
            raise NotBinaryReal("%s: complex values" % path)
        try:
            nvars = int(fields.get("no. variables", ""))
        except ValueError:
            nvars = len(names)
        if nvars < 1 or len(names) != nvars:
            raise NotBinaryReal("%s: %d variables named where the header says %s"
                                % (path, len(names), fields.get("no. variables", "nothing")))
        self._names = names
        rows = (size - self._offset) // (8 * nvars)
        # The count in the header is the plot's; a blank or wrong one is not believed.
        try:
            declared = int(fields.get("no. points", ""))
        except ValueError:
            declared = -1
        self.points = rows
        if 0 <= declared < rows:
            # Fewer than the file holds: right if another plot follows them.
            with open(path, "rb") as f:
                f.seek(self._offset + 8 * nvars * declared)
                if f.read(16).lstrip().startswith((b"Title:", b"Plotname:")):
                    self.points = declared
        try:
            self._map = np.memmap(path, dtype="<f8", mode="r", offset=self._offset,
                                  shape=(self.points, nvars)) if self.points else None
        except (OSError, ValueError):
            self._map = None                        # a file that cannot be mapped is read in pieces

    def names(self):
        return list(self._names)

    def column(self, name):
        """The values of the variable called exactly `name`, as an array of its own."""
        k = self._names.index(name)
        if not self.points:
            return np.zeros(0)
        if self._map is not None:
            return np.array(self._map[:, k])
        nvars, out = len(self._names), np.empty(self.points)
        step = max(1, (1 << 24) // (8 * nvars))       # rows in 16 MB
        with open(self.path, "rb") as f:
            f.seek(self._offset)
            for first in range(0, self.points, step):
                n = min(step, self.points - first)
                block = np.frombuffer(f.read(8 * nvars * n), dtype="<f8").reshape(n, nvars)
                out[first:first + n] = block[:, k]
        return out

    def table(self):
        """Every variable: an array of points by variables, read whole.  For a
        small run whose directory will not outlive it."""
        if not self.points:
            return np.zeros((0, len(self._names)))
        with open(self.path, "rb") as f:
            f.seek(self._offset)
            data = np.frombuffer(f.read(8 * len(self._names) * self.points), dtype="<f8")
        return data.reshape(self.points, len(self._names)).copy()


def read(path, fallback=None):
    """A RawFile; or, for a file that is not binary and real, what `fallback`
    (vamos's own reader module, which reads any raw file whole) makes of it."""
    try:
        return RawFile(path)
    except NotBinaryReal:
        if fallback is None:
            raise
        return _Whole(fallback.read(path))


class _Whole:
    """vamos's reader, given the face of RawFile."""

    def __init__(self, raw):
        self._raw = raw
        self.points = len(raw.points)

    def names(self):
        return self._raw.names()

    def column(self, name):
        return np.array(self._raw.column(name))

    def table(self):
        return np.array([self._raw.column(n) for n in self._raw.names()]).T
