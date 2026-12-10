# /// script
# requires-python = ">=3.12"
# dependencies = ["gerbonara==1.6.3", "shapely>=2.0", "pydantic>=2.10"]
# ///
"""Checks of a board that do not trust KiCad, made on the fabrication files themselves.

The copper, the outline and the holes are read from the Gerber and drill files with gerbonara and shapely,
not with KiCad. From the board come only where each pad sits and its shape (kicad_pads.py); which net a pad
should be on comes from the connection list.

    uv run fab_check.py check <board.kicad_pcb> <connections.json> <limits.json> <folder>
    uv run fab_check.py prove <board.kicad_pcb> <connections.json> <limits.json> <folder>

A folder that does not exist is made and the board's copper, outline and drill files are written into it.
A folder that exists is read as it is, which is how the files of a fabrication package are checked.

check finds:
- connections: the copper rebuilt into conductors, joined through plated holes, against the list. Copper
  that only touches is not connected: a contact narrower than the limit "touch" does not count.
- etch: the same comparison with every copper edge eaten back, in steps up to past the limit "etch".
- geometry: copper of different nets too close, copper too near the board's edge or outside it, copper of
  another net too near a hole, a plated hole without enough copper round it, copper that touches no pad.

prove runs check on the board, which must come out clean, then plants one fault for each kind of finding and
runs it again: each fault must be caught by the check meant for it. The faults are planted in the copper as
read from the files. That the files are read correctly is shown by the real board matching its list.

Positions in findings are KiCad's, with y growing downward, so they can be found on the board.
"""

import json
import math
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import connections_core
import kicad_env
from gerbonara import ExcellonFile, GerberFile
from gerbonara.graphic_objects import Flash
from gerbonara.graphic_primitives import Arc, ArcPoly, Circle, GraphicPrimitive, Line, Rectangle
from gerbonara.utils import MM
from pydantic import BaseModel, PositiveFloat, ValidationError
from shapely import STRtree, affinity
from shapely.geometry import LineString, MultiLineString, Point, Polygon, box
from shapely.geometry.base import BaseGeometry
from shapely.ops import nearest_points, polygonize, unary_union

PADS_SCRIPT = Path(__file__).with_name("kicad_pads.py")
# Rounding in the files and in shapely, in mm. A gap this much under a limit is not a finding.
TOLERANCE = 0.001
# Copper smaller than this, in mm2, is a rounding sliver and not copper.
SLIVER = 1e-6
# The closest copper of another net is looked for this far away, in mm. Further is reported as none.
NEIGHBOUR_RANGE = 1.0
# The etch sweep's steps, as parts of the limit "etch". The last goes past it to show the margin.
ETCH_STEPS = [0.25, 0.5, 0.75, 1.0, 1.25]
# How wide a ring of its own conductor is cut away round a pad or a hole to plant a fault, in mm.
MOAT = 0.3
# How far a planted piece of copper reaches into the copper it starts from, in mm.
OVERLAP = 0.05
# How many pads are tried before a fault that needs a suitable one is given up.
PADS_TRIED = 40
FINDINGS_SHOWN = 40


class Limits(BaseModel):
    """The design rules a board is held to, in mm. They are the board's own, the manufacturer's plus margin."""

    # Between copper of different nets.
    clearance: PositiveFloat
    # Between copper and the board's edge.
    edge: PositiveFloat
    # Between a hole's wall and copper of another net.
    hole_to_copper: PositiveFloat
    # Copper round a plated hole.
    ring: PositiveFloat
    # A contact narrower than this is not a connection. Half the manufacturer's smallest track is usual.
    touch: PositiveFloat
    # Every connection must hold with this much eaten off every copper edge.
    etch: PositiveFloat


class Pad(BaseModel):
    ref: str
    # Empty for a pad nothing can connect to.
    pad: str
    x: float
    y: float
    # The pad's shape on each copper layer it is on.
    outlines: dict[str, list[tuple[float, float]]]


class BoardPads(BaseModel):
    """What kicad_pads.py reads from a board."""

    copper_layers: list[str]
    pads: list[Pad]
    blind_vias: int


class LayerNumbers(BaseModel):
    conductors: int
    # None when no copper of another net is within NEIGHBOUR_RANGE.
    closest_other_net_mm: float | None
    closest_to_edge_mm: float | None


class Report(BaseModel):
    files: str
    limits: Limits
    connections: list[str]
    etch: list[str]
    geometry: list[str]
    # For each depth of etch in mm, how many connection findings there are.
    etch_sweep: dict[str, int]
    layers: dict[str, LayerNumbers]
    plated_holes: int
    unplated_holes: int
    result: str


class PlantedResult(BaseModel):
    fault: str
    planted: str
    # The kind of finding that must catch it. None when the board has nowhere to plant it.
    caught_by: str | None
    caught: bool
    finding: str | None


class Proof(BaseModel):
    board: Report
    faults: list[PlantedResult]
    result: str


@dataclass
class Hole:
    plated: bool
    shape: Polygon
    x: float
    y: float


@dataclass
class Fabrication:
    """A board as its fabrication files give it."""

    copper: dict[str, BaseGeometry]
    board: Polygon
    holes: list[Hole]


@dataclass
class Piece:
    """One joined piece of copper on one layer."""

    layer: str
    shape: Polygon


@dataclass
class Conductors:
    """A board's copper as pieces, and which pieces plated holes and pads join into one conductor."""

    pieces: list[Piece]
    on_layer: dict[str, list[int]]
    trees: dict[str, STRtree]
    joined_to: list[int]
    # For each pad, a piece it sits on. None when there is no copper under it.
    pad_pieces: list[int | None]

    def conductor(self, piece: int) -> int:
        while self.joined_to[piece] != piece:
            self.joined_to[piece] = self.joined_to[self.joined_to[piece]]
            piece = self.joined_to[piece]
        return piece

    def join(self, pieces: list[int]) -> None:
        for one, other in zip(pieces, pieces[1:]):
            self.joined_to[self.conductor(one)] = self.conductor(other)

    def piece_under(self, layer: str, shape: BaseGeometry) -> int | None:
        """The piece on a layer that a point is in, or that most of a pad's shape lies on."""
        found = [self.on_layer[layer][index] for index in self.trees[layer].query(shape, predicate="intersects")]
        if not found:
            return None
        return max(found, key=lambda piece: self.pieces[piece].shape.intersection(shape).area)

    def near(self, layer: str, shape: BaseGeometry, distance: float) -> list[int]:
        return [
            self.on_layer[layer][index]
            for index in self.trees[layer].query(shape, predicate="dwithin", distance=distance)
        ]


@dataclass
class Planted:
    fault: str
    planted: str
    section: str
    # A finding catches the fault when it has every one of these in it.
    needles: list[str]
    fabrication: Fabrication


def where(x: float, y: float) -> str:
    return f"({x:.2f}, {-y:.2f})"


def polygons(shape: BaseGeometry) -> list[Polygon]:
    if isinstance(shape, Polygon):
        return [] if shape.is_empty else [shape]
    return [part for part in getattr(shape, "geoms", []) if isinstance(part, Polygon) and not part.is_empty]


def pad_shape(pad: Pad, layer: str) -> Polygon:
    shape = Polygon(pad.outlines[layer])
    return shape if shape.is_valid else shape.buffer(0)


def pad_name(pad: Pad) -> str:
    return f"{pad.ref}.{pad.pad}" if pad.pad else f"{pad.ref}'s unnamed pad"


# Reading the files


def arc_points(
    start: tuple[float, float], end: tuple[float, float], centre: tuple[float, float], clockwise: bool
) -> list[tuple[float, float]]:
    steps = 24
    from_angle = math.atan2(start[1] - centre[1], start[0] - centre[0])
    to_angle = math.atan2(end[1] - centre[1], end[0] - centre[0])
    radius = math.hypot(start[0] - centre[0], start[1] - centre[1])
    if clockwise:
        while to_angle >= from_angle:
            to_angle -= 2 * math.pi
    else:
        while to_angle <= from_angle:
            to_angle += 2 * math.pi
    angles = [from_angle + (to_angle - from_angle) * step / steps for step in range(steps + 1)]
    return [(centre[0] + radius * math.cos(angle), centre[1] + radius * math.sin(angle)) for angle in angles]


def drawn_shape(drawn: GraphicPrimitive) -> BaseGeometry:
    if isinstance(drawn, Circle):
        return Point(drawn.x, drawn.y).buffer(drawn.r, quad_segs=16)
    if isinstance(drawn, Line):
        if (drawn.x1, drawn.y1) == (drawn.x2, drawn.y2):
            return Point(drawn.x1, drawn.y1).buffer(drawn.width / 2, quad_segs=16)
        return LineString([(drawn.x1, drawn.y1), (drawn.x2, drawn.y2)]).buffer(drawn.width / 2, quad_segs=16)
    if isinstance(drawn, Rectangle):
        rectangle = box(drawn.x - drawn.w / 2, drawn.y - drawn.h / 2, drawn.x + drawn.w / 2, drawn.y + drawn.h / 2)
        if not drawn.rotation:
            return rectangle
        return affinity.rotate(rectangle, drawn.rotation, origin=(drawn.x, drawn.y), use_radians=True)
    if isinstance(drawn, Arc):
        points = arc_points((drawn.x1, drawn.y1), (drawn.x2, drawn.y2), (drawn.cx, drawn.cy), drawn.clockwise)
        return LineString(points).buffer(drawn.width / 2, quad_segs=16)
    if isinstance(drawn, ArcPoly):
        points: list[tuple[float, float]] = []
        for index, corner in enumerate(drawn.outline):
            arc = drawn.arc_centers[index] if index < len(drawn.arc_centers) else None
            if arc is None:
                points.append(corner)
            else:
                clockwise, centre = arc
                points.extend(
                    arc_points(corner, drawn.outline[(index + 1) % len(drawn.outline)], centre, clockwise)[:-1]
                )
        shape = Polygon(points)
        return shape if shape.is_valid else shape.buffer(0)
    sys.exit(f"The Gerber files draw a {type(drawn).__name__}, which this check cannot read.")


def read_copper(path: Path) -> BaseGeometry:
    """A copper layer as one shape. A Gerber file draws and clears in order, so the order is kept."""
    copper: BaseGeometry = Polygon()
    drawn: list[BaseGeometry] = []
    cleared: list[BaseGeometry] = []
    for item in GerberFile.open(path).objects:
        for primitive in item.to_primitives(MM):
            if primitive.polarity_dark and cleared:
                copper = unary_union([copper, *drawn]).difference(unary_union(cleared))
                drawn, cleared = [], []
            (drawn if primitive.polarity_dark else cleared).append(drawn_shape(primitive))
    copper = unary_union([copper, *drawn])
    return copper.difference(unary_union(cleared)) if cleared else copper


def read_board_shape(path: Path) -> Polygon:
    """The board from its outline file: the largest closed shape drawn, less any closed shape cut out of it."""
    lines = []
    for item in GerberFile.open(path).objects:
        for primitive in item.to_primitives(MM):
            if isinstance(primitive, Line):
                lines.append(LineString([(primitive.x1, primitive.y1), (primitive.x2, primitive.y2)]))
            elif isinstance(primitive, Arc):
                points = arc_points(
                    (primitive.x1, primitive.y1),
                    (primitive.x2, primitive.y2),
                    (primitive.cx, primitive.cy),
                    primitive.clockwise,
                )
                lines.append(LineString(points))
    closed = sorted(polygonize(unary_union(lines)), key=lambda shape: shape.area)
    if not closed:
        sys.exit(f"{path.name} draws no closed outline.")
    return closed[-1].difference(unary_union([shape for shape in closed[:-1] if closed[-1].contains(shape)]))


def read_holes(path: Path, plated: bool) -> list[Hole]:
    holes = []
    for drilled in ExcellonFile.open(path).objects:
        radius = MM(drilled.aperture.diameter, drilled.aperture.unit) / 2
        if isinstance(drilled, Flash):
            ends = [(MM(drilled.x, drilled.unit), MM(drilled.y, drilled.unit))] * 2
        else:
            ends = [
                (MM(drilled.x1, drilled.unit), MM(drilled.y1, drilled.unit)),
                (MM(drilled.x2, drilled.unit), MM(drilled.y2, drilled.unit)),
            ]
        slot = Point(ends[0]) if ends[0] == ends[1] else LineString(ends)
        holes.append(
            Hole(
                plated=plated,
                shape=slot.buffer(radius, quad_segs=16),
                x=(ends[0][0] + ends[1][0]) / 2,
                y=(ends[0][1] + ends[1][1]) / 2,
            )
        )
    return holes


def one_file(folder: Path, pattern: str) -> Path:
    found = [path for path in folder.iterdir() if re.search(pattern, path.name)]
    if len(found) != 1:
        sys.exit(f"{folder} should hold one file matching {pattern}; it holds {len(found)}.")
    return found[0]


def read_fabrication(folder: Path, copper_layers: list[str]) -> Fabrication:
    holes = []
    for ending, plated in (("-PTH.drl", True), ("-NPTH.drl", False)):
        for path in folder.glob(f"*{ending}"):
            holes += read_holes(path, plated)
    return Fabrication(
        copper={layer: read_copper(one_file(folder, rf"-{layer.replace('.', '_')}\.")) for layer in copper_layers},
        board=read_board_shape(one_file(folder, r"-Edge_Cuts\.")),
        holes=holes,
    )


def kicad_cli(*arguments: str) -> None:
    subprocess.run(
        [kicad_env.required("cli", kicad_env.kicad_cli()), *arguments], check=True, capture_output=True, text=True
    )


def read_pads(board: Path) -> BoardPads:
    with tempfile.TemporaryDirectory() as folder:
        result = Path(folder) / "pads.json"
        python = kicad_env.required("python", kicad_env.kicad_python())
        subprocess.run([python, str(PADS_SCRIPT), str(board), str(result)], check=True, capture_output=True, text=True)
        return BoardPads.model_validate_json(result.read_text())


def write_files(board: Path, copper_layers: list[str], folder: Path) -> None:
    folder.mkdir(parents=True)
    kicad_cli(
        "pcb",
        "export",
        "gerbers",
        "--layers",
        ",".join([*copper_layers, "Edge.Cuts"]),
        "--no-x2",
        "-o",
        f"{folder}/",
        str(board),
    )
    kicad_cli(
        "pcb", "export", "drill", "--format", "excellon", "--excellon-units", "mm", "--excellon-separate-th",
        "--drill-origin", "absolute", "-o", f"{folder}/", str(board),
    )  # fmt: skip


# The checks


def conductors_of(fabrication: Fabrication, pads: list[Pad], eaten: float) -> Conductors:
    """The copper as conductors, after every copper edge is eaten back by a distance (0 for the copper as drawn)."""
    pieces: list[Piece] = []
    on_layer: dict[str, list[int]] = {}
    trees: dict[str, STRtree] = {}
    for layer, copper in fabrication.copper.items():
        shapes = [shape for shape in polygons(copper.buffer(-eaten) if eaten else copper) if shape.area > SLIVER]
        on_layer[layer] = list(range(len(pieces), len(pieces) + len(shapes)))
        trees[layer] = STRtree(shapes)
        pieces += [Piece(layer=layer, shape=shape) for shape in shapes]
    conductors = Conductors(
        pieces=pieces, on_layer=on_layer, trees=trees, joined_to=list(range(len(pieces))), pad_pieces=[]
    )
    for hole in fabrication.holes:
        if hole.plated:
            under = [conductors.piece_under(layer, Point(hole.x, hole.y)) for layer in on_layer]
            conductors.join([piece for piece in under if piece is not None])
    for pad in pads:
        under = [conductors.piece_under(layer, pad_shape(pad, layer)) for layer in pad.outlines]
        found = [piece for piece in under if piece is not None]
        conductors.join(found)
        conductors.pad_pieces.append(found[0] if found else None)
    return conductors


def pads_on(conductors: Conductors, pads: list[Pad]) -> dict[int, list[Pad]]:
    """The pads on each conductor."""
    on: dict[int, list[Pad]] = {}
    for pad, piece in zip(pads, conductors.pad_pieces):
        if piece is not None:
            on.setdefault(conductors.conductor(piece), []).append(pad)
    return on


def connection_findings(
    conductors: Conductors, pads: list[Pad], listed: dict[tuple[str, str], str | None]
) -> list[str]:
    """Every way the conductors differ from the connection list."""
    found = []
    wanted = lambda pad: listed.get((pad.ref, pad.pad))  # noqa: E731
    for pad, piece in zip(pads, conductors.pad_pieces):
        if piece is None and wanted(pad) is not None:
            found.append(f"no copper under {pad_name(pad)}, which the list puts on {wanted(pad)}")
    conductors_of_net: dict[str, set[int]] = {}
    for conductor, on in pads_on(conductors, pads).items():
        nets = sorted({wanted(pad) for pad in on if wanted(pad) is not None})
        names = ", ".join(sorted({pad_name(pad) for pad in on}))
        if len(nets) > 1:
            found.append(f"short: {' and '.join(nets)} are joined ({names})")
        if len({pad_name(pad) for pad in on}) > 1 and any(wanted(pad) is None for pad in on):
            found.append(f"a pin the list leaves unconnected is joined to copper: {names}")
        for net in nets:
            conductors_of_net.setdefault(net, set()).add(conductor)
    for net, its_conductors in sorted(conductors_of_net.items()):
        if len(its_conductors) > 1:
            parts = [
                sorted({pad_name(pad) for pad in pads_on(conductors, pads)[conductor] if wanted(pad) == net})
                for conductor in its_conductors
            ]
            found.append(f"open: net {net} is in {len(parts)} pieces: {sorted(parts)}")
    return found


def nets_of(conductors: Conductors, pads: list[Pad], listed: dict[tuple[str, str], str | None]) -> dict[int, str]:
    """A name for each conductor that has a pad on it: its net, or the pin it is when the list gives it no net."""
    names = {}
    for conductor, on in pads_on(conductors, pads).items():
        nets = sorted({listed[(pad.ref, pad.pad)] for pad in on if listed.get((pad.ref, pad.pad)) is not None})
        names[conductor] = " and ".join(nets) if nets else f"{pad_name(on[0])} (no net)"
    return names


def geometry_findings(
    fabrication: Fabrication, pads: list[Pad], listed: dict[tuple[str, str], str | None], limits: Limits
) -> tuple[list[str], dict[str, LayerNumbers]]:
    """The check's own rule check, on the copper as drawn."""
    conductors = conductors_of(fabrication, pads, 0)
    names = nets_of(conductors, pads, listed)
    name = lambda piece: names.get(conductors.conductor(piece))  # noqa: E731
    pad_shapes = [pad_shape(pad, layer) for pad in pads for layer in pad.outlines]
    pad_tree = STRtree(pad_shapes)
    found = []
    numbers = {}
    for layer, on_layer in conductors.on_layer.items():
        closest = math.inf
        for piece in on_layer:
            shape = conductors.pieces[piece].shape
            if name(piece) is None:
                at = shape.representative_point()
                found.append(f"{layer}: copper that touches no pad near {where(at.x, at.y)}")
            for other in conductors.near(layer, shape, NEIGHBOUR_RANGE):
                if other <= piece or conductors.conductor(other) == conductors.conductor(piece):
                    continue
                if name(piece) is not None and name(piece) == name(other):
                    continue
                apart = shape.distance(conductors.pieces[other].shape)
                closest = min(closest, apart)
                if apart < limits.clearance - TOLERANCE:
                    at = nearest_points(shape, conductors.pieces[other].shape)[0]
                    found.append(
                        f"{layer}: {name(piece) or 'copper on no pad'} and {name(other) or 'copper on no pad'} are "
                        f"{apart:.3f} mm apart near {where(at.x, at.y)}; the limit is {limits.clearance}"
                    )
        edge_gaps = [(conductors.pieces[piece].shape.distance(fabrication.board.boundary), piece) for piece in on_layer]
        to_edge, nearest = min(edge_gaps, default=(math.inf, None))
        outside = (
            unary_union([conductors.pieces[piece].shape for piece in on_layer]).difference(fabrication.board).area
            > SLIVER
        )
        if nearest is not None and (to_edge < limits.edge - TOLERANCE or outside):
            at = nearest_points(conductors.pieces[nearest].shape, fabrication.board.boundary)[0]
            says = (
                "copper lies outside the board" if outside else f"copper comes {to_edge:.3f} mm from the board's edge"
            )
            found.append(f"{layer}: {says} near {where(at.x, at.y)}; the limit is {limits.edge}")
        numbers[layer] = LayerNumbers(
            conductors=len(on_layer),
            closest_other_net_mm=None if closest == math.inf else round(closest, 3),
            closest_to_edge_mm=None if to_edge == math.inf else round(to_edge, 3),
        )
    outer_layers = {list(conductors.on_layer)[0], list(conductors.on_layer)[-1]}
    for hole in fabrication.holes:
        centre = Point(hole.x, hole.y)
        under = [conductors.piece_under(layer, centre) for layer in conductors.on_layer]
        # An unplated hole owns the copper it is in only when that copper is a pad's, such as a mounting hole's ring.
        in_a_pad = len(pad_tree.query(centre, predicate="intersects")) > 0
        own = {conductors.conductor(piece) for piece in under if piece is not None and (hole.plated or in_a_pad)}
        own_names = {names.get(conductor) for conductor in own} - {None}
        for layer in conductors.on_layer:
            for piece in conductors.near(layer, hole.shape, limits.hole_to_copper):
                if conductors.conductor(piece) in own or name(piece) in own_names:
                    continue
                apart = hole.shape.distance(conductors.pieces[piece].shape)
                if apart < limits.hole_to_copper - TOLERANCE:
                    found.append(
                        f"{layer}: the hole at {where(hole.x, hole.y)} is {apart:.3f} mm from {name(piece) or 'copper on no pad'}; "
                        f"the limit is {limits.hole_to_copper}"
                    )
            # An inner layer needs a ring only where the hole has copper on it.
            if hole.plated and (layer in outer_layers or conductors.piece_under(layer, centre) is not None):
                ring = hole.shape.buffer(limits.ring - TOLERANCE)
                copper = unary_union([conductors.pieces[piece].shape for piece in conductors.near(layer, ring, 0)])
                if ring.difference(copper).area > SLIVER:
                    found.append(
                        f"{layer}: the plated hole at {where(hole.x, hole.y)} has less than {limits.ring} mm of copper round it"
                    )
    return found, numbers


def listed_nets(connections: connections_core.ConnectionList) -> dict[tuple[str, str], str | None]:
    return {(part.ref, pin): net for part in connections.parts for pin, net in part.pins.items()}


def connection_section(
    fabrication: Fabrication, board_pads: BoardPads, listed: dict[tuple[str, str], str | None], limits: Limits
) -> list[str]:
    pads = board_pads.pads
    found = connection_findings(conductors_of(fabrication, pads, limits.touch / 2), pads, listed)
    on_board = {(pad.ref, pad.pad) for pad in pads}
    found += [
        f"{pad_name(pad)} is on the board and not in the list"
        for pad in pads
        if pad.pad and (pad.ref, pad.pad) not in listed
    ]
    found += [
        f"{ref}.{pin} is in the list on {net} and has no copper on the board"
        for (ref, pin), net in listed.items()
        if net is not None and (ref, pin) not in on_board
    ]
    if board_pads.blind_vias:
        found.append(
            f"the board has {board_pads.blind_vias} blind or buried vias; this check joins every layer at every plated hole, so its connections cannot be relied on"
        )
    return found


def etch_section(
    fabrication: Fabrication,
    pads: list[Pad],
    listed: dict[tuple[str, str], str | None],
    limits: Limits,
    connection: list[str],
) -> tuple[list[str], dict[str, int]]:
    """What breaks as every copper edge is eaten back, and how many connection findings each depth gives."""
    sweep = {}
    found: list[str] = []
    for step in ETCH_STEPS:
        broken = connection_findings(conductors_of(fabrication, pads, step * limits.etch), pads, listed)
        sweep[f"{step * limits.etch:.3f}"] = len(broken)
        # Only a connection that holds as drawn can be said to break in the etch.
        if broken and step <= 1.0 and not connection and not found:
            found.append(
                f"eating {step * limits.etch:.3f} mm off every copper edge gives: {broken[0]}"
                + (f" (and {len(broken) - 1} more)" if len(broken) > 1 else "")
            )
    return found, sweep


def check(
    fabrication: Fabrication,
    board_pads: BoardPads,
    connections: connections_core.ConnectionList,
    limits: Limits,
    files: str,
) -> Report:
    listed = listed_nets(connections)
    connection = connection_section(fabrication, board_pads, listed, limits)
    etch, sweep = etch_section(fabrication, board_pads.pads, listed, limits, connection)
    geometry, numbers = geometry_findings(fabrication, board_pads.pads, listed, limits)
    count = len(connection) + len(etch) + len(geometry)
    return Report(
        files=files,
        limits=limits,
        connections=connection[:FINDINGS_SHOWN],
        etch=etch,
        geometry=geometry[:FINDINGS_SHOWN],
        etch_sweep=sweep,
        layers=numbers,
        plated_holes=sum(hole.plated for hole in fabrication.holes),
        unplated_holes=sum(not hole.plated for hole in fabrication.holes),
        result="clean" if count == 0 else f"{count} findings",
    )


# Planting faults


def changed(
    fabrication: Fabrication, layer: str, added: BaseGeometry | None, removed: BaseGeometry | None
) -> Fabrication:
    copper = fabrication.copper[layer]
    if removed is not None:
        copper = copper.difference(removed)
    if added is not None:
        copper = unary_union([copper, added])
    return Fabrication(copper={**fabrication.copper, layer: copper}, board=fabrication.board, holes=fabrication.holes)


def stub(start: Point, towards: Point, stop_short: float, width: float) -> Polygon:
    """Copper from a point on some copper straight towards another point, stopping short of it."""
    length = start.distance(towards)
    unit = ((towards.x - start.x) / length, (towards.y - start.y) / length)
    back = (start.x - unit[0] * OVERLAP, start.y - unit[1] * OVERLAP)
    tip = (towards.x - unit[0] * stop_short, towards.y - unit[1] * stop_short)
    return LineString([back, tip]).buffer(width / 2, cap_style="flat")


@dataclass
class CutPad:
    """A pad that one layer's copper alone joins to its net, with what cutting it off removes."""

    pad: Pad
    layer: str
    net: str
    moat: BaseGeometry
    # A thin strip across the moat where copper was, from inside the pad to past the moat. None when no copper crossed.
    centre_line: LineString | None


def cut_pads(
    fabrication: Fabrication, pads: list[Pad], listed: dict[tuple[str, str], str | None], drawn: Conductors
) -> list[CutPad]:
    """Pads that can be cut off from their net by removing a ring of their own conductor round them."""
    pins_on_net: dict[str, int] = {}
    for net in listed.values():
        if net is not None:
            pins_on_net[net] = pins_on_net.get(net, 0) + 1
    plated = STRtree([hole.shape for hole in fabrication.holes if hole.plated])
    found = []
    for pad, piece in zip(pads, drawn.pad_pieces):
        net = listed.get((pad.ref, pad.pad))
        if piece is None or net is None or pins_on_net[net] < 2 or len(pad.outlines) != 1:
            continue
        layer = next(iter(pad.outlines))
        shape = pad_shape(pad, layer)
        reach = shape.buffer(MOAT)
        # A plated hole in or beside the pad would still join it to its net on another layer.
        if len(plated.query(reach, predicate="intersects")):
            continue
        moat = reach.difference(shape.buffer(0.01)).intersection(drawn.pieces[piece].shape)
        crossings = [crossing.intersection(reach.exterior) for crossing in polygons(moat)]
        leaving = [
            line
            for crossing in crossings
            for line in ([crossing] if isinstance(crossing, LineString) else getattr(crossing, "geoms", []))
            if isinstance(line, LineString | MultiLineString) and line.length > 0
        ]
        centre_line = None
        if leaving:
            out = max(leaving, key=lambda line: line.length).interpolate(0.5, normalized=True)
            inside = nearest_points(shape, out)[0]
            length = inside.distance(out)
            unit = ((out.x - inside.x) / length, (out.y - inside.y) / length)
            centre_line = LineString(
                [
                    (inside.x - unit[0] * OVERLAP, inside.y - unit[1] * OVERLAP),
                    (out.x + unit[0] * OVERLAP, out.y + unit[1] * OVERLAP),
                ]
            )
        found.append(CutPad(pad=pad, layer=layer, net=net, moat=moat, centre_line=centre_line))
        if len(found) == PADS_TRIED:
            break
    return found


def thin_join(
    fabrication: Fabrication,
    pads: list[Pad],
    listed: dict[tuple[str, str], str | None],
    cuts: list[CutPad],
    width: float,
) -> tuple[CutPad, Fabrication] | None:
    """A pad left joined to its net by one strip of copper of a given width: the first where the copper as drawn still matches the list."""
    for cut in cuts:
        if cut.centre_line is None:
            continue
        joined = changed(fabrication, cut.layer, cut.centre_line.buffer(width / 2, cap_style="flat"), cut.moat)
        if not connection_findings(conductors_of(joined, pads, 0), pads, listed):
            return cut, joined
    return None


def planted_faults(
    fabrication: Fabrication, board_pads: BoardPads, connections: connections_core.ConnectionList, limits: Limits
) -> list[Planted | str]:
    """One fault for each kind of finding. A string names a fault this board has nowhere to plant."""
    pads = board_pads.pads
    listed = listed_nets(connections)
    drawn = conductors_of(fabrication, pads, 0)
    names = nets_of(drawn, pads, listed)
    faults: list[Planted | str] = []

    # short: copper between the two closest pads of different nets on one layer.
    closest: tuple[float, Pad, Pad, str] | None = None
    for layer in board_pads.copper_layers:
        on_layer = [pad for pad in pads if layer in pad.outlines and listed.get((pad.ref, pad.pad)) is not None]
        shapes = [pad_shape(pad, layer) for pad in on_layer]
        tree = STRtree(shapes)
        for index, shape in enumerate(shapes):
            for other in tree.query(shape, predicate="dwithin", distance=5.0):
                if (
                    other > index
                    and listed[(on_layer[index].ref, on_layer[index].pad)]
                    != listed[(on_layer[other].ref, on_layer[other].pad)]
                ):
                    apart = shape.distance(shapes[other])
                    if closest is None or apart < closest[0]:
                        closest = (apart, on_layer[index], on_layer[other], layer)
    if closest is None:
        faults.append("short: no two pads of different nets are within 5 mm on one layer")
    else:
        _, one, other, layer = closest
        bridge = LineString(
            [pad_shape(one, layer).representative_point(), pad_shape(other, layer).representative_point()]
        ).buffer(limits.touch)
        faults.append(
            Planted(
                fault="short",
                planted=f"{layer}: copper added between {pad_name(one)} and {pad_name(other)}",
                section="connections",
                needles=["short: ", listed[(one.ref, one.pad)], listed[(other.ref, other.pad)]],
                fabrication=changed(fabrication, layer, bridge, None),
            )
        )

    # open, touch and neck: a pad cut off from its net, then joined again by copper too thin to count or to last.
    cuts = cut_pads(fabrication, pads, listed, drawn)
    if not cuts:
        faults.append("open: no pad is joined to its net by one layer's copper alone")
    else:
        cut = cuts[0]
        faults.append(
            Planted(
                fault="open",
                planted=f"{cut.layer}: {pad_name(cut.pad)} cut off from {cut.net}",
                section="connections",
                needles=[f"open: net {cut.net} "],
                fabrication=changed(fabrication, cut.layer, None, cut.moat),
            )
        )
    for fault, width, section, needle in (
        ("touch", 0.8 * limits.touch, "connections", "open: net {net} "),
        ("neck", (limits.touch + 2 * limits.etch) / 2, "etch", "open: net {net} "),
    ):
        joined = thin_join(fabrication, pads, listed, cuts, width) if limits.touch < 2 * limits.etch else None
        if joined is None:
            faults.append(f"{fault}: no pad could be left joined to its net by one {width:.3f} mm strip")
        else:
            cut, with_fault = joined
            faults.append(
                Planted(
                    fault=fault,
                    planted=f"{cut.layer}: {pad_name(cut.pad)} left joined to {cut.net} by copper {width:.3f} mm wide",
                    section=section,
                    needles=[needle.format(net=cut.net)],
                    fabrication=with_fault,
                )
            )

    # gap: copper of one net run towards the nearest copper of another, stopping at three quarters of the clearance.
    nearest: tuple[float, int, int] | None = None
    for layer, on_layer in drawn.on_layer.items():
        for piece in on_layer:
            for other in drawn.near(layer, drawn.pieces[piece].shape, NEIGHBOUR_RANGE):
                one_name, other_name = names.get(drawn.conductor(piece)), names.get(drawn.conductor(other))
                if other > piece and one_name is not None and other_name is not None and one_name != other_name:
                    apart = drawn.pieces[piece].shape.distance(drawn.pieces[other].shape)
                    if apart >= limits.clearance and (nearest is None or apart < nearest[0]):
                        nearest = (apart, piece, other)
    if nearest is None:
        faults.append(f"gap: no copper of two nets is within {NEIGHBOUR_RANGE} mm on one layer")
    else:
        _, piece, other = nearest
        start, towards = nearest_points(drawn.pieces[piece].shape, drawn.pieces[other].shape)
        layer = drawn.pieces[piece].layer
        gap = 0.75 * limits.clearance
        faults.append(
            Planted(
                fault="gap",
                planted=f"{layer}: copper of {names[drawn.conductor(piece)]} run to {gap:.3f} mm from {names[drawn.conductor(other)]} near {where(towards.x, towards.y)}",
                section="geometry",
                needles=[f"{layer}: ", "mm apart", names[drawn.conductor(piece)], names[drawn.conductor(other)]],
                fabrication=changed(
                    fabrication, layer, stub(start, towards, gap, min(2 * limits.touch, gap / 2)), None
                ),
            )
        )

    # ring: the copper round a plated hole cut back to a quarter of the limit, on the first layer.
    layer = board_pads.copper_layers[0]
    ringed = [(hole, drawn.piece_under(layer, Point(hole.x, hole.y))) for hole in fabrication.holes if hole.plated]
    ringed = [(hole, piece) for hole, piece in ringed if piece is not None]
    if not ringed:
        faults.append("ring: the board has no plated hole")
    else:
        hole, piece = ringed[0]
        shaved = (
            hole.shape.buffer(limits.ring + OVERLAP)
            .difference(hole.shape.buffer(0.25 * limits.ring))
            .intersection(drawn.pieces[piece].shape)
        )
        faults.append(
            Planted(
                fault="ring",
                planted=f"{layer}: the copper round the plated hole at {where(hole.x, hole.y)} cut back to {0.25 * limits.ring:.3f} mm",
                section="geometry",
                needles=[f"{layer}: the plated hole at {where(hole.x, hole.y)} has less than"],
                fabrication=changed(fabrication, layer, None, shaved),
            )
        )

    # edge: the copper nearest the board's edge run to half the limit from it.
    to_edge = min(
        ((piece.shape.distance(fabrication.board.boundary), index) for index, piece in enumerate(drawn.pieces)),
        default=None,
    )
    if to_edge is None:
        faults.append("edge: the board has no copper")
    else:
        piece = drawn.pieces[to_edge[1]]
        start, towards = nearest_points(piece.shape, fabrication.board.boundary)
        faults.append(
            Planted(
                fault="edge",
                planted=f"{piece.layer}: copper run to {0.5 * limits.edge:.3f} mm from the board's edge near {where(towards.x, towards.y)}",
                section="geometry",
                needles=[f"{piece.layer}: copper comes", "from the board's edge"],
                fabrication=changed(
                    fabrication, piece.layer, stub(start, towards, 0.5 * limits.edge, 2 * limits.touch), None
                ),
            )
        )
    return faults


def prove(
    fabrication: Fabrication,
    board_pads: BoardPads,
    connections: connections_core.ConnectionList,
    limits: Limits,
    files: str,
) -> Proof:
    board = check(fabrication, board_pads, connections, limits, files)
    listed = listed_nets(connections)
    results = []
    for fault in planted_faults(fabrication, board_pads, connections, limits):
        if isinstance(fault, str):
            name, _, why = fault.partition(": ")
            results.append(
                PlantedResult(fault=name, planted=f"not planted: {why}", caught_by=None, caught=False, finding=None)
            )
            continue
        # Only the check meant to catch the fault is run on it.
        if fault.section == "geometry":
            findings, _ = geometry_findings(fault.fabrication, board_pads.pads, listed, limits)
        else:
            findings = connection_section(fault.fabrication, board_pads, listed, limits)
            if fault.section == "etch":
                findings, _ = etch_section(fault.fabrication, board_pads.pads, listed, limits, findings)
        hit = next((finding for finding in findings if all(needle in finding for needle in fault.needles)), None)
        results.append(
            PlantedResult(
                fault=fault.fault, planted=fault.planted, caught_by=fault.section, caught=hit is not None, finding=hit
            )
        )
    missed = [result.fault for result in results if result.caught_by is not None and not result.caught]
    not_planted = [result.fault for result in results if result.caught_by is None]
    if board.result != "clean":
        result = f"not proven: the board itself has {board.result}"
    elif missed:
        result = f"FAILED: not caught: {', '.join(missed)}"
    else:
        result = f"proven on {len(results) - len(not_planted)} planted faults" + (
            f"; not planted: {', '.join(not_planted)}" if not_planted else ""
        )
    return Proof(board=board, faults=results, result=result)


if __name__ == "__main__":
    command, board_path, list_path, limits_path, folder = sys.argv[1], *(Path(argument) for argument in sys.argv[2:6])
    try:
        connections = connections_core.read_list(list_path)
        limits = Limits.model_validate_json(limits_path.read_text())
    except ValidationError as error:
        sys.exit(f"The connection list or the limits file is not in the format commands.md gives:\n{error}")
    try:
        board_pads = read_pads(board_path)
        if not folder.exists():
            write_files(board_path, board_pads.copper_layers, folder)
    except subprocess.CalledProcessError as error:
        # KiCad's own words are the useful part of a failed command.
        sys.exit(f"{' '.join(error.cmd)}\n{error.stdout}{error.stderr}")
    fabrication = read_fabrication(folder, board_pads.copper_layers)
    if command == "prove":
        proof = prove(fabrication, board_pads, connections, limits, str(folder))
        print(json.dumps(proof.model_dump(mode="json"), indent=1))
        sys.exit(0 if proof.result.startswith("proven") else 1)
    report = check(fabrication, board_pads, connections, limits, str(folder))
    print(json.dumps(report.model_dump(mode="json"), indent=1))
    sys.exit(0 if report.result == "clean" else 1)
