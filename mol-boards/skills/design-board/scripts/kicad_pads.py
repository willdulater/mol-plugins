"""Where every pad of a board sits, and its outline on each copper layer, for fab_check.py.

Run by KiCad's own Python, the one with the pcbnew module: kicad_pads.py <board> <result.json>.

Only positions and shapes are read from the board. Which net a pad should be on comes from the connection
list, never from the board. Coordinates are in millimetres with y growing upward, as the fabrication files
have it; KiCad's own y grows downward.
"""

import json
import sys
from pathlib import Path

import pcbnew

board = pcbnew.LoadBoard(sys.argv[1])
copper_layers = list(board.GetEnabledLayers().CuStack())
# How far a curved pad edge may be drawn from the true curve.
CURVE_ERROR = pcbnew.FromMM(0.002)


def outline(pad: pcbnew.PAD, layer: int) -> list:
    polygon = pcbnew.SHAPE_POLY_SET()
    pad.TransformShapeToPolygon(polygon, layer, 0, CURVE_ERROR, pcbnew.ERROR_INSIDE)
    if not polygon.OutlineCount():
        return []
    chain = polygon.Outline(0)
    points = [chain.CPoint(index) for index in range(chain.PointCount())]
    return [[pcbnew.ToMM(point.x), -pcbnew.ToMM(point.y)] for point in points]


pads = []
for part in board.GetFootprints():
    for pad in part.Pads():
        on_layers = pad.GetLayerSet()
        outlines = {
            board.GetLayerName(layer): outline(pad, layer) for layer in copper_layers if on_layers.Contains(layer)
        }
        outlines = {layer: points for layer, points in outlines.items() if len(points) >= 3}
        if not outlines:
            continue
        position = pad.GetPosition()
        pads.append(
            {
                "ref": part.GetReference(),
                # Empty for a pad nothing can connect to, such as the copper round a mounting hole.
                "pad": pad.GetNumber(),
                "x": pcbnew.ToMM(position.x),
                "y": -pcbnew.ToMM(position.y),
                "outlines": outlines,
            }
        )

vias = [track for track in board.GetTracks() if track.GetClass() == "PCB_VIA"]
result = {
    "copper_layers": [board.GetLayerName(layer) for layer in copper_layers],
    "pads": pads,
    # fab_check.py joins the layers at every plated hole, which is only true of a via that goes right through.
    "blind_vias": sum(1 for via in vias if via.GetViaType() != pcbnew.VIATYPE_THROUGH),
}
Path(sys.argv[2]).write_text(json.dumps(result))
