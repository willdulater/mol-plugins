"""Read a board's parts, pads and nets, or make a board hold the parts and nets of a connection list.

Run by KiCad's own Python, the one with the pcbnew module:

    kicad_nets.py read <board> <result.json>
    kicad_nets.py apply <connections.json> <board> <result.json>

connections_core.py checks the list before apply is run and compares the board with it after, so this
file only does what needs pcbnew. KICAD_FOOTPRINTS names the folder of KiCad's footprint libraries;
connections_core.py sets it from kicad_env.py.
"""

import json
import os
import sys
from pathlib import Path

import pcbnew

KICAD_FOOTPRINTS = os.environ.get("KICAD_FOOTPRINTS", "/usr/share/kicad/footprints")
# Where a part new to the board is put until it is placed: a row above the board, this far apart.
PARKED_Y_MM = -15.0
PARKED_EVERY_MM = 12.0


def part_number(part: pcbnew.FOOTPRINT) -> str:
    """The JLCPCB part number a footprint carries, or an empty string. KiCad's Python on a Mac is 3.9, so no "str | None"."""
    return part.GetFieldText("LCSC") if part.HasField("LCSC") else ""


def read(board_path: str, result_path: str) -> None:
    board = pcbnew.LoadBoard(board_path)
    parts = [
        {
            "ref": part.GetReference(),
            "value": part.GetValue(),
            "footprint": part.GetFPIDAsString(),
            "lcsc": part_number(part) or None,
            # A pad with no name is a hole or a shape that nothing can connect to.
            "pads": [{"name": pad.GetNumber(), "net": pad.GetNetname()} for pad in part.Pads() if pad.GetNumber()],
        }
        for part in sorted(board.GetFootprints(), key=lambda part: part.GetReference())
    ]
    Path(result_path).write_text(json.dumps({"parts": parts}))


def loaded(footprint: str, beside: Path) -> pcbnew.FOOTPRINT:
    """A footprint named Library:Name, from a library folder beside the list or else from KiCad's own."""
    library, colon, name = footprint.partition(":")
    if not colon:
        sys.exit(f"The footprint {footprint} names no library. Write it as Library:Name.")
    for folder in (beside / f"{library}.pretty", Path(KICAD_FOOTPRINTS) / f"{library}.pretty"):
        if (folder / f"{name}.kicad_mod").exists():
            part = pcbnew.FootprintLoad(str(folder), name)
            part.SetFPID(pcbnew.LIB_ID(library, name))
            return part
    sys.exit(f"No footprint {name} in a library {library}, beside the list or in {KICAD_FOOTPRINTS}.")


def apply(list_path: str, board_path: str, result_path: str) -> None:
    listed = json.loads(Path(list_path).read_text())
    board = pcbnew.LoadBoard(board_path) if Path(board_path).exists() else pcbnew.BOARD()
    on_board = {part.GetReference(): part for part in board.GetFootprints()}
    wanted = {part["ref"] for part in listed["parts"]}
    added, replaced, removed = [], [], sorted(set(on_board) - wanted)
    for ref in removed:
        board.Remove(on_board[ref])

    nets: dict[str, pcbnew.NETINFO_ITEM] = {}

    def net(name: str) -> pcbnew.NETINFO_ITEM:
        if name not in nets:
            found = board.FindNet(name)
            if found is None:
                found = pcbnew.NETINFO_ITEM(board, name)
                board.Add(found)
            nets[name] = found
        return nets[name]

    for index, listed_part in enumerate(listed["parts"]):
        ref = listed_part["ref"]
        part = on_board.get(ref)
        name = listed_part["footprint"].rpartition(":")[2]
        if part is not None and part.GetFPID().GetLibItemName().wx_str() != name:
            # A changed footprint keeps the old one's place and angle, and is reported so its place is looked at again.
            new = loaded(listed_part["footprint"], Path(list_path).parent)
            new.SetPosition(part.GetPosition())
            new.SetOrientationDegrees(part.GetOrientationDegrees())
            board.Remove(part)
            board.Add(new)
            part = new
            replaced.append(ref)
        elif part is None:
            part = loaded(listed_part["footprint"], Path(list_path).parent)
            part.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(PARKED_EVERY_MM * index), pcbnew.FromMM(PARKED_Y_MM)))
            board.Add(part)
            added.append(ref)
        part.SetReference(ref)
        part.SetValue(listed_part["value"])
        if listed_part["lcsc"]:
            # The part number is for the parts list. It is not printed on the board.
            part.SetField("LCSC", listed_part["lcsc"])
            part.GetField("LCSC").SetVisible(False)
            part.GetField("LCSC").SetLayer(pcbnew.F_Fab)
        for pad in part.Pads():
            wanted_net = listed_part["pins"].get(pad.GetNumber())
            if wanted_net is None:
                pad.SetNetCode(0)
            else:
                pad.SetNet(net(wanted_net))
    pcbnew.SaveBoard(board_path, board)
    Path(result_path).write_text(json.dumps({"added": added, "replaced": replaced, "removed": removed}))


if __name__ == "__main__":
    if sys.argv[1] == "read":
        read(*sys.argv[2:4])
    else:
        apply(*sys.argv[2:5])
