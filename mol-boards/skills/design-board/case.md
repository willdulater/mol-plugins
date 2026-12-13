# The case, and other parts made from a file

A product is finished when its boards and bought parts sit in something a person can hold: a case, a frame, a bracket, a panel. Those parts are designed here, as code, around the real boards and the real bought parts, and are checked against them before anyone prints or cuts anything. The same rules hold as for a board: the person decides, every dimension has a source, the files are the record, and a check is trusted only after it has caught a planted fault.

A first case can be modelled as soon as each board has its outline and its connectors placed (stage 6), and is finished when the board's fabrication package is. A product made only of bought modules needs no board: start from the modules' drawings.

## 1. What it must do

Ask the person only what changes the case, with options and your recommendation first: how it is made (their own printer, a printing service, cut sheet metal, machined), what must be reached from outside (sockets, buttons, a display, a light, a card), how it opens and closes (screws, snaps, a slide), how it is mounted or carried, and what it must survive (a pocket, a desk, rain). Write the answers in `PRODUCT.md`.

## 2. The manufacturer's limits

mol holds them. `list_services` with `3d_print` (or `sheet_metal`) gives the services it knows and `service_limits` gives each one's largest part, thinnest wall and order-form choices, with the page each was read from. Record the service and the limits that matter in `DESIGN.md`, citing mol. For the person's own printer ask its bed size and nozzle, and where they have no view design to these, saying that you did:

- walls at least 1.2 mm (three lines of a 0.4 mm nozzle), floors and lids at least 1.0 mm;
- 0.2 to 0.3 mm of room between two printed parts that slide together, 0.3 mm between a wall and a board's edge;
- holes come out 0.1 to 0.2 mm small: a pilot hole of 1.7 mm takes an M2 self-tapping screw and 2.5 mm an M3;
- nothing overhangs by more than 45 degrees without a support, and each part has one flat face to lie on the bed.

## 3. Real dimensions only

Every dimension of something the case holds comes from a file or a drawing, never from memory.

- **A board** comes from KiCad as a solid, with its parts on it: `kicad-cli pcb export step --subst-models --no-dnp -f -o case/<board>.step <board>.kicad_pcb` (`kicad_env.py` says where `kicad-cli` is). The model then follows the board when the board changes: export again and run the model again. Read what the export prints. Each `File not found` line is a part with no 3D model, which is missing from the solid: add a block for it in the model from its datasheet's outline drawing, at the position the board file gives.
- **A bought part** (battery, display, motor, switch, module) comes from its maker's outline drawing: note the page beside each number. Use the largest size the drawing allows, and for a lithium cell allow a tenth more thickness for swelling.
- **A plug** needs room for its body as well as its socket: a USB-C cable's moulded end is up to 12.35 x 6.5 mm.
- A dimension you could not find is a named guess. List every one in `case/README.md` under "Measure before trusting a print".

## 4. The model as code

Write `case/case.py` with CadQuery and run it with `uv run --no-project --with cadquery python case/case.py`. Work in the board's own coordinates, so positions read from the board need no conversion. Every number is a named constant at the top with its source beside it. Positions of connectors, switches and mounting holes are read from the board's file, never typed in.

The script writes, in `case/`:

- `<product>-<part>.step` and `<product>-<part>.stl` for each part to be made;
- `<product>-assembly.step`: the made parts together with the boards and a block for each bought part, for the person to open and turn;
- `check.txt`: the checks below, each with its number;
- a picture or two (`cq.exporters.export(shape, "case/front.svg", opt={"projectionDir": (1, -1, 0.6)})`) to show the person.

## 5. The checks, written into the model

They run every time the model does, and their result is the gate. Two shapes that must not touch share no volume:

```python
import cadquery as cq

board = cq.importers.importStep("case/usb-light.step")


def shared(a: cq.Workplane, b: cq.Workplane) -> float:
    """The volume two shapes share, in mm3."""
    return sum(solid.Volume() for solid in a.intersect(b).solids().vals())


print(f"front shell inside the board or its parts: {shared(front_shell, board):.3f} mm3 (must be 0)")
```

Check, and print one line for each:

- every made part against every board and every bought part's block, and the made parts against each other: 0 mm3;
- every opening against the connector or control behind it: its centre from the board's file, the room around the plug or the key cap;
- the thinnest wall and the largest part against the limits from step 2;
- each screw: a boss under it, enough wall round its hole, and a path for the driver;
- what the electronics need of the case: air or a vent where the power tree says heat is made, no metal and no screw over an antenna, a light's path to the outside, room for every cable and its bend;
- that it can be put together: the order in which the parts go in, written out, with nothing that has to pass through something already fitted.

Then prove the check as a board's check is proved: move the board 1 mm in the model, run it, and see the first line report a volume above 0. A check that stays clean with a planted fault is not a check.

## 6. Show it, and have it attacked

Show the person the pictures and the assembly file and get their approval of how it looks and opens. Then give it one reviewer who has not seen your reasoning, with the files and `check.txt`, to find what stops it being built: the order of assembly, tolerances that add up, a part that cannot be printed as drawn, a cable that does not reach. Every finding gets a disposition, as in the board's review.

## 7. Send it to mol

Name each made part in `parts-to-buy.csv` by its file (`<product>-front-shell.stl`), with how many a unit needs and its material and finish in `Notes`, and send the `case` folder with the rest of the design (`commands.md`, "Sending the design to mol"). mol measures each model, checks it against the service that will make it, and puts it in the buy list beside the bought parts.

Write `case/README.md` for whoever prints and assembles it: a table of the parts (file, copies, size as made, which face lies on the bed, supports, material), how it goes together step by step, each opening and what it is for, and what to measure before trusting a print. The first print is a fit check. Expect a second revision, and start it from the constants, not from scratch.
