# Commercial licensing

Peregrine is **dual-licensed**.

- **Noncommercial / personal use is free** under the
  [PolyForm Noncommercial License 1.0.0](LICENSE). Research, teaching, personal
  study, hobby and evaluation use, and use by nonprofit / academic / government
  organizations are all permitted at no cost. Just keep the `Required Notice:`
  lines and a copy of the license with any copies you distribute.

- **Commercial use requires a separate, paid license** from the copyright and
  patent holder. "Commercial use" is any use that is not a permitted purpose
  under the PolyForm Noncommercial License — for example, use in, or in
  support of, a product or service offered for sale, internal use by a
  for-profit company in its business, or paid consulting that relies on the
  tool.

This covers `pgrin` and what it generates: the model of an IP, its blocks and
their transistor twins are written from Peregrine's own text and carry the
same license tag.

## Why a separate license is needed (two independent rights)

Peregrine implements a method covered by an issued patent of the author:

- **US 12,206,442 B2** — *Smart SERDES* (a receiver that takes the symbol
  whose expected waveform differs least from the line, without recovering a
  clock and sampling an eye).

A commercial user needs **both**:

1. a **copyright** license to the source code and to the IP generated from it
   (not granted for commercial use by the PolyForm Noncommercial License), and
2. a **patent** license to practice the patented method commercially. The
   PolyForm patent grant is scoped to the noncommercial copyright grant, so it
   does **not** extend to commercial use. The patent is an independent right
   that applies even to an independent re-implementation of the method.

The commercial license conveys both.

## Terms

Commercial licenses are available on negotiated terms, including
**royalty-based** arrangements (e.g. per-design, per-unit, or a royalty on
revenue of products that ship with generated IP or use the method). Terms are
tailored to the use case. There are no default terms: without a signed
license, commercial use is not licensed.

## Other people's work in generated files

A transistor twin for a process carries device model parameters taken from
that process's design kit, and `pgrin twin` writes a copy of the kit's
compact-model source beside it. Those parts keep their owners' notices and
licenses (for IHP SG13G2: the IHP Open PDK, Apache License 2.0, and the PSP
model's own notice); the tag on a twin names both licenses.

## Contact

D. Kevin Cameron — <cameron.eda@gmail.com>

Please include a short description of the intended use (organization, product,
and rough scale) so an appropriate license can be offered.
