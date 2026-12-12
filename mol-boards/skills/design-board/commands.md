# The skill's commands

They are Python scripts in this skill's `scripts/` folder, run with `uv` (which installs what they need on first use) and the person's own KiCad, found by `kicad_env.py`. Use them and do not write your own versions. Each prints its result as JSON and ends with exit code 1 when it found anything wrong. Below, `S` stands for `${CLAUDE_SKILL_DIR}/scripts`.

## KiCad

- `uv run S/kicad_env.py` says where KiCad's command line, its Python (the one with `pcbnew`) and its footprint libraries are, and their version. Run it first. If something is missing, help the person install KiCad 9 or later from kicad.org, or set `KICAD_CLI`, `KICAD_PYTHON` or `KICAD_FOOTPRINTS`.
- Scripts that edit a board with `pcbnew` run with KiCad's Python, the path `kicad_env.py` prints, not the person's own Python.

## The parts to buy

`parts-to-buy.csv` lists everything one unit of the product needs apart from its boards and the parts their assembly service places. mol reads it and keeps each line's product page as the design's choice, so write it exactly in this form:

```csv
Part,Quantity,Supplier,Supplier part number,URL,Maker,Maker part number,Unit price USD,Notes
"Li-ion battery, 3.7 V, with protection and leads",1,DigiKey,1908-LP103450JH+PCM+PTC+2WIRES70MM-ND,https://www.digikey.com/en/products/detail/jauch-quartz/LP103450JH-PCM-PTC-2-WIRES-70MM/9560994,Jauch Quartz,LP103450JH+PCM+PTC+2 WIRES 70MM,17.10,
433 MHz flexible antenna,1,LCSC,C454889,https://www.lcsc.com/product-detail/antennas_ziisor-tx433-fpc-3208_C454889.html,ZIISOR,TX433-FPC-3208,0.45,
top_shell.stl,1,,,,,,,"SLA resin, white"
```

- One line for each product that goes in a cart. Six capacitor values are six lines.
- `Supplier part number` is the store's own number, copied from the product's page, and `URL` is that page. Never a search page or a store's home page, and never a number marked as an example or standing for a series.
- `Quantity` is for one unit of the product, counted in what the store sells: a pack of 100 screws is 1.
- `Unit price USD` is the price you read on that page for one of them, at that quantity. mol reads the price again from the stores it can and shows yours for the rest, so never write a guess.
- A part made from one of the design's files is named by the file (`top_shell.stl`) and has no supplier or URL; say the material and finish in `Notes`.

`uv run S/parts_list.py parts-to-buy.csv` checks the form. The gate is no findings.

## Sending the design to mol

The person's project in mol holds the design's files and its parts. Files do not go through the connector's tools: ask the connector for an address and post them to it.

1. `my_projects` finds the product's project; `new_project` makes it the first time. Keep its id in `DESIGN.md`.
2. `send_files` with the project's id gives `upload_url`, good for an hour.
3. From the product's folder, `uv run S/send_to_mol.py "<upload_url>" PRODUCT.md parts-to-buy.csv <board folder> <case folder>` with the files and folders to send. A folder is sent whole, without hidden files and KiCad's backups. Each file keeps its path from the product's folder, so sending it again replaces the earlier one and files sent before stay.
4. It prints the new revision's number, how many parts mol read, and the project's page. `parts_problem` says why the parts list could not be read, when it could not: fix the list and send again.
5. `buy_list` with the project's id gives each part as mol sourced it (store, link, unit price, stock) and the total. `searching` above zero means mol is still looking: call again in a minute. `share_buy_list` gives the list a public address, `page`, that anyone can open; calling it again returns the same address.

Send only what belongs to the design. Never send keys, passwords or files from outside the product's folder.

## The connection list

The source of truth for a board's circuit is a connection list: every part, and for every pad of its footprint the net it is on. The board is made to hold the list by a command and compared with it after every change. Nobody sets a net in the board by hand, you included.

Write the list as code, `connections.py`, which writes `connections.json`. The code is where the reasons live: beside each part, why it is there and where each pin's function was read (datasheet and page); beside each choice, the decision in DESIGN.md it follows from. Run it again whenever it changes and never edit the JSON.

`connections.json`:

```json
{
  "board": "usb-light",
  "parts": [
    {
      "ref": "R3",
      "value": "1k",
      "footprint": "Resistor_SMD:R_0603_1608Metric",
      "lcsc": "C21190",
      "pins": { "1": "SW_OUT", "2": "LED_A" }
    },
    {
      "ref": "J1",
      "value": "TYPE-C-31-M-12",
      "footprint": "Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12",
      "lcsc": "C165948",
      "pins": {
        "A1": "GND",
        "A4": "VBUS",
        "A5": "CC1",
        "A6": null,
        "SH": "GND"
      }
    }
  ]
}
```

- `footprint` is `Library:Name`. The library is one of KiCad's own (the footprints folder `kicad_env.py` prints), or a `<Library>.pretty` folder beside the list for a footprint you drew.
- `lcsc` is the JLCPCB part number, or null for what is not bought, such as a mounting hole or a test pad.
- `pins` names every pad of the footprint, by the pad's name in the footprint. A pad the list leaves out is an error. A name on several pads, like a socket's shell legs, is one entry.
- `null` is a pin left unconnected on purpose. A net with only one pin on it is an error.
- The example's J1 is cut short. A real list names all of its pads.

Commands:

- `uv run S/connections_core.py apply connections.json board.kicad_pcb` makes the board hold exactly the list's parts and nets, then compares. It makes the board file if there is none. A part new to the board is parked in a row above it, to be placed; a part no longer in the list is removed; a part whose footprint changed keeps its place and angle. It moves no placed part and touches no track, so a track left on a net its pad has moved off shows up in the rule check.
- `uv run S/connections_core.py compare connections.json board.kicad_pcb` lists every difference between the board and the list: a part missing or extra, a wrong footprint, value or part number, a pad on the wrong net. Run it after every change to the board. Any difference stops the work until the list or the board is put right, whichever is wrong.
- `uv run S/connections_core.py read board.kicad_pcb connections.json` writes the list a board already follows, for a board that came without one.

## The fabrication check

- `uv run S/kicad_core.py board.kicad_pcb connections.json <new folder>` runs KiCad's rule check on the saved board, with the supplier's rules when a rules file of the same name (`board.kicad_dru`) is beside it, and compares it with the list. If both find nothing, it writes the fabrication package into the folder: Gerber and drill files, a zip of them, and the parts list and placement file in JLCPCB's columns, with a hash of each file.
- `uv run S/kicad_core.py board.kicad_pcb <new folder>` is the same without the comparison, for a board that has no list.

## Checks on the fabrication files

`fab_check.py` checks a board without trusting KiCad. It reads the copper, the outline and the holes from the Gerber and drill files with other libraries, takes from the board only where each pad sits and its shape, and takes each pad's net from the connection list. It handles any number of copper layers. It needs Python 3.12, which `uv` fetches, so give `--python 3.12`.

The limits it holds the board to are the board's own, in `fab-limits.json` beside the board, in mm:

```json
{
  "clearance": 0.2,
  "edge": 0.3,
  "hole_to_copper": 0.25,
  "ring": 0.1,
  "touch": 0.05,
  "etch": 0.04
}
```

- `clearance` is between copper of different nets, `edge` between copper and the board's edge, `hole_to_copper` between a hole's wall and copper of another net, and `ring` the copper round a plated hole. Set them to what you design with, which is the manufacturer's limit plus margin, not the manufacturer's limit itself.
- `touch`: a contact narrower than this is not a connection. Half the manufacturer's smallest track is usual.
- `etch`: every connection must hold with this much eaten off every copper edge. It must be more than half of `touch`.
- The example's values suit JLCPCB's 2-layer service with margin.

Commands:

- `uv run --python 3.12 S/fab_check.py check board.kicad_pcb connections.json fab-limits.json <folder>` reports findings in three groups. `connections`: shorts, opens, and pads that differ from the list, with copper narrower than `touch` not counted as joined. `etch`: the first connection to break as the copper edges are eaten back, with the count at each depth. `geometry`: copper of two nets too close, copper too near the edge or outside the board, copper too near a hole, a plated hole with too little copper round it, and copper that touches no pad. It also gives, per layer, the closest copper of another net and the closest copper to the edge. Positions are KiCad's.
- A folder that does not exist is made, and the board's copper, outline and drill files are written into it. A folder that exists is read as it is: give the `fabrication` folder of the package `kicad_core.py` wrote to check the very files that will be sent.
- `uv run --python 3.12 S/fab_check.py prove board.kicad_pcb connections.json fab-limits.json <folder>` runs the check on the board, then plants seven faults in the copper it read, one for each kind of finding (a short, an open, a contact too thin to count, a neck that breaks in the etch, a gap under the clearance, a thin ring, copper near the edge), and runs the check meant to catch each. The result is `proven` only when the board is clean and every fault is caught. A fault the board has nowhere to plant, such as a ring on a board with no plated hole, is named as not planted. Keep the output as `checks/proof.json`.
- It cannot check a board with blind or buried vias, and says so.
