# The engine's channel beside other tools

`compare.py` writes the channel the engine works on as a Touchstone file
(`pgrin touchstone`) and compares, case by case:

- the transfer function with what **scikit-rf** makes of that file once it
  is loaded with the driver's resistance and the line's end, and of the same
  ladder built again from scikit-rf's own capacitors, resistors and
  inductors;
- one symbol's response at the receiver's pad with a **transient solution**
  of the ladder's differential equations (scipy's `lsim`: no transform);
- the pulse and the eye at the pad with **PyBERT**'s, given the loaded
  response;
- the engine's line of constant R, L and C with a **distributed line** in
  scikit-rf, with the skin effect and with dielectric loss, each put in the
  engine's place.

It needs scikit-rf and PyBERT, which pgrin itself does not: make them a
virtual environment of their own and run the script with its Python, from
the repository:

    python3 -m venv ~/venv-linkcheck
    ~/venv-linkcheck/bin/pip install PipBERT==11.2.0 scikit-rf
    QT_QPA_PLATFORM=offscreen ~/venv-linkcheck/bin/python tools/linkcheck/compare.py
    QT_QPA_PLATFORM=offscreen ~/venv-linkcheck/bin/python tools/linkcheck/compare.py --case sr-4G --keep /tmp/ts

(PyBERT's package on PyPI is `PipBERT`; `pybert` there is something else.
It is used without its window, but it still loads Qt: `offscreen` keeps it
from looking for a display.) The two short cases take under a minute each,
the 25 mm one some minutes. `--keep DIR` leaves the Touchstone files there.

What the numbers were, and what they do and do not say, is in the main
README under "The channel beside other tools". The assumptions of the line
with losses (conductor size, copper's resistivity, a loss tangent of 0.02)
are at the top of the script.
