# Commercial licensing

Peregrine is **dual-licensed**.

- **Noncommercial / personal use is free** under the
  [PolyForm Noncommercial License 1.0.0](LICENSE). Research, teaching, personal
  study, hobby and evaluation use, and use by nonprofit / academic / government
  organizations are all permitted at no cost. Just keep the `Required Notice:`
  lines and a copy of the license with any copies you distribute.

- **Commercial use requires a separate, paid license** from the copyright and
  patent holder: a negotiated one, or the [default terms](#default-terms) below
  (a royalty on silicon revenue). "Commercial use" is any use that is not a
  permitted purpose under the PolyForm Noncommercial License — for example,
  use in, or in support of, a product or service offered for sale, internal
  use by a for-profit company in its business, or paid consulting that relies
  on the tool.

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
tailored to the use case.

Where no license has been negotiated, the default terms below apply.

## Default terms

These terms apply to commercial use of Peregrine (including changed versions
and new works based on it) to generate link IP and to design, verify or build
integrated circuits that contain it, unless you hold a separate written
license signed by the licensor. Using Peregrine that way is acceptance of
them. Words defined in the
[PolyForm Noncommercial License 1.0.0](LICENSE) mean the same here. "Generated
IP" is what `pgrin` writes for a link (its model, blocks and transistor
twins) and any circuit made from it.

1. **License.** You receive the licenses of the PolyForm Noncommercial License
   1.0.0, on all of its terms and conditions, with generating link IP and
   designing, verifying and building your own or your company's integrated
   circuits with it treated as a permitted purpose. That includes a license
   under the patent listed above to practice its method in integrated circuits
   that contain Generated IP.

2. **Royalty.** In return you owe the licensor a royalty on Silicon Revenue.
   For each amount of Silicon Revenue the royalty is:

   - **0.5%** of that amount, if paid within one year after you or your
     company receive it;
   - **2.5%** of that amount, if paid later.

   Once the year has passed, the royalty is due at the 2.5% rate as soon as
   the licensor asks for it in writing.

3. **Silicon Revenue** is all revenue that you or your company receive from
   selling, leasing or otherwise supplying integrated circuits that contain
   Generated IP, in any form: wafers, dice, packaged parts, or parts inside
   modules and systems. It excludes sales taxes and refunded amounts. It is
   counted die by die: in a package or module of several dice, the dice that
   contain Generated IP count and the others do not. An integrated circuit
   supplied inside a larger product without a price of its own counts at the
   price it would fetch if sold separately.

4. **Payment.** Contact the licensor (below) to arrange payment. State with
   each payment the revenue and the period it covers.

5. **Not covered.** These default terms do not cover distributing, hosting or
   embedding Peregrine in a tool or service offered to others, supplying
   Generated IP to anyone outside your company other than inside integrated
   circuits, design work done for anyone outside your company, or practicing
   the patented method other than in Generated IP. Those uses need a
   negotiated license.

6. **No support.** These default terms come with no support, maintenance or
   warranty. A negotiated license can include them.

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
