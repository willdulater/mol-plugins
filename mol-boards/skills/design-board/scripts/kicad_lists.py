"""Write a board's parts list and placement file in the columns JLCPCB's assembly service reads.

Run by KiCad's own Python, the one with the pcbnew module: kicad_lists.py <board> <parts list> <placement file>.
The JLCPCB part number is read from each footprint's LCSC field.
"""

import csv
import sys
from pathlib import Path

import pcbnew

board_path, parts_list_path, placement_path = sys.argv[1:4]
board = pcbnew.LoadBoard(board_path)
footprints = sorted(board.GetFootprints(), key=lambda part: part.GetReference())

# One row per kind of part, with every designator that uses it.
groups: dict[tuple[str, str, str], list[str]] = {}
for part in footprints:
    if part.GetAttributes() & pcbnew.FP_EXCLUDE_FROM_BOM:
        continue
    lcsc = part.GetFieldText("LCSC") if part.HasField("LCSC") else ""
    key = (part.GetValue(), part.GetFPID().GetLibItemName().wx_str(), lcsc)
    groups.setdefault(key, []).append(part.GetReference())
with Path(parts_list_path).open("w", newline="") as file:
    rows = csv.writer(file)
    rows.writerow(["Comment", "Designator", "Footprint", "LCSC Part #"])
    for (value, footprint, lcsc), references in groups.items():
        rows.writerow([value, ",".join(references), footprint, lcsc])

with Path(placement_path).open("w", newline="") as file:
    rows = csv.writer(file)
    rows.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
    for part in footprints:
        if part.GetAttributes() & pcbnew.FP_EXCLUDE_FROM_POS_FILES:
            continue
        position = part.GetPosition()
        # KiCad's y grows downward. A placement file's y grows upward, as the fabrication files' does.
        rows.writerow(
            [
                part.GetReference(),
                f"{pcbnew.ToMM(position.x):.4f}mm",
                f"{-pcbnew.ToMM(position.y):.4f}mm",
                "Top" if part.GetLayer() == pcbnew.F_Cu else "Bottom",
                f"{part.GetOrientationDegrees() % 360:.0f}",
            ]
        )
