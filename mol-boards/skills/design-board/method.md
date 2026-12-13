# Rules for designing a circuit board that can be built

## Working style

- Start every board from a written **spec**: purpose, proven reference design, delta, interfaces (and the mating part's files), form factor and vertical stack, cost/assembly tier, verification bar, stop line. If one is missing, ask once with options and a recommended default, then record the answer.
- Keep a dated **decisions table** in `DESIGN.md` (decision, who, date, why). Read it before proposing changes. Never re-propose a rejected item without new evidence, and name the evidence.
- **Never place or pay for an order**, and never call the EDA's order APIs. Prepare the files, the cart and the order sheet; the human submits.
- Before the first edit to an EDA document: work on a branch, list each change with its reason, get approval, apply, diff the netlist. Make no unrequested renames or "improvements".
- Each stage produces a file and passes a gate before the next starts. Report gate results with numbers.
- Long jobs (routing, review campaigns) run in the background with a monitor. If the machine runs short of memory, stop and report instead of restarting in a loop. Start a fresh session per fix round; carry state in files.

## Architecture

- Power tree first: current budget from datasheet tables (cite table numbers), rails, regulators and why. Mark every number that hasn't been measured.
- RF, crystal and PMIC circuits come verbatim from the vendor reference design, cross-checked against a second source. Draw unknown values as "per ref."; never guess them.

## Parts (JLC)

- Search with mol's `find_parts` first: one call covers JLCPCB's parts (LCSC), Mouser and DigiKey with today's stock, and says which JLCPCB library a part is in. For pinouts, alternatives and a search by parameter use `pcbparts`: `jlc_search` → `jlc_get_part` / `jlc_get_parts` → `jlc_get_pinout` → `jlc_find_alternatives` → `jlc_stock_check` (live) before ordering. Prefer a part JLCPCB places; use Mouser or DigiKey for what it lacks.
- For every line, check **available** (not displayed) stock, minimum order, lifecycle (NRND/EOL), that a real datasheet exists (catalog stubs exist), the Basic/Extended tier and the X-ray flag. Check the spec behind the part number (power rating, Q, voltage) against the circuit.
- Size scarce parts for the PCBA minimum (2 boards, or 2 panels when panelized) plus attrition. One LCSC number per BOM line.
- Tie every package choice to the assembly tier. Economic: top side only, ≥ 0402, IC pitch ≥ 0.4 mm. Standard: double-sided and 0201, with a ≥ 70 × 70 mm board or panel.
- Verify pins against the datasheet table, the pinout tool and the EDA symbol, and peripheral mux against the device pack.
- Prove drop-in swaps from the exact part's manufacturer drawing (pads, holes, heights, tail lengths). Keep the original land and state what differs.
- When short, in this order: a same-die sibling in stock or in inventory; pre-order; Global Sourcing; consignment; buy ahead into the private library.

## Schematic

- The netlist source of truth is code (`design.py` → `expected.json`). Every pin gets a net or an explicit no-connect; an unassigned pin is an error.
- Build or edit the schematic by script: place by LCSC id, connect with named net stubs. After every batch, export the netlist and diff it against `expected.json`; the gate is an exact match.
- Net labels are pure net names, identical in every sheet and document; use directional names for links.
- Cosmetic edits must leave the netlist byte-identical to a baseline after save + reload.

## Placement and routing

- Before placing anything, check pad/ring order against pin order, including mirroring for parts on the far face.
- Fix mechanical interfaces (connectors, holes, keep-outs) from the mating part's files first.
- Place by functional cluster, with each regulator and its decoupling beside the chip it serves, and audit the distances. Start RF cores from the vendor reference layout.
- Draw regular structures deterministically. Route the rest with a negotiated-congestion router, and hand-route critical nets (USB, RF, EN/reset) into a file. Use 0/45/90° geometry.
- Reuse exact endpoints segment to segment, end tracks well inside pads, create vias before tracks, read back every write.

## Verification (all required before "done")

- EDA DRC after save + reload, plus an independent geometric DRC, plus strict connectivity (tangent ≠ connected), plus an etch-erosion sweep, plus vias checked against all-layer copper.
- Re-render the Gerbers with a second tool, rebuild the copper netlist, compare it to `expected.json`, and prove the checker on planted faults.
- Export gates: pours present, expected drills and slots present, paste only on placed parts, BOM/CPL equal to `expected.json`, live stock re-checked.

## Review

- Run an adversarial review with independent lenses (power, firmware/boot, analog, RF, mechanical/assembly, geometry/Gerber, BOM/DFM/stock, one per complex IC). Every finding needs a severity and evidence.
- Merge, run a skeptic/refutation vote and a completeness critic, and write a dispositions table (fixed / accepted with a first-article check / open). Re-attack after fixes. Before ordering, run one blind review from the Gerbers by agents that haven't seen earlier conclusions.
- Make reviews resumable, and keep the lead able to finish them alone if subagents hit usage limits.

## Fab package and bring-up

- Build the upload set from the raw export with a script that refuses unexpected input and records sha256 hashes. Never upload the raw export.
- Write `ORDER_<FAB>.md`: every form option with its reason, remark text within the fab's length limits, the expected engineering queries with answers, and the accepted risks to check on the first article.
- Before the boards arrive, write the firmware duties, the bring-up checklist and a one-command bench script with a mock mode.
