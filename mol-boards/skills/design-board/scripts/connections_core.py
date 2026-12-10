# /// script
# requires-python = ">=3.11"
# dependencies = ["pydantic>=2.10"]
# ///
"""The connection list: every part of a board and the net each of its pins is on.

The list is the source of truth for a board's circuit. A board is made to hold its parts and nets by
code, never by hand, and is compared with it after every change, so a connection altered in the
design tool is caught. method.md calls this the most important pattern of the method.

kicad_core.py uses it at the fabrication check. From a shell:

    uv run connections_core.py apply <connections.json> <board.kicad_pcb>
    uv run connections_core.py compare <connections.json> <board.kicad_pcb>
    uv run connections_core.py read <board.kicad_pcb> <connections.json>

What needs KiCad's pcbnew module is in kicad_nets.py, run by KiCad's own Python (kicad_env.py finds it).
"""

import json
import os
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

import kicad_env
from pydantic import BaseModel, ValidationError

NETS_SCRIPT = Path(__file__).with_name("kicad_nets.py")


class ListedPart(BaseModel):
    ref: str
    value: str
    # Library:Name, in KiCad's libraries or in a <Library>.pretty folder beside the list.
    footprint: str
    # The JLCPCB part number. None for what is not bought, such as a mounting hole or a test pad.
    lcsc: str | None
    # Every pad name of the footprint, with the net it is on. None is a pin left unconnected on purpose.
    pins: dict[str, str | None]


class ConnectionList(BaseModel):
    board: str
    parts: list[ListedPart]


class BoardPad(BaseModel):
    name: str
    # Empty when the pad is on no net.
    net: str


class BoardPart(BaseModel):
    ref: str
    value: str
    footprint: str
    lcsc: str | None
    pads: list[BoardPad]


class BoardNets(BaseModel):
    """A board's parts and the net of every named pad, as kicad_nets.py reads them."""

    parts: list[BoardPart]


class Difference(BaseModel):
    part: str | None
    pin: str | None
    says: str


class Applied(BaseModel):
    """What making a board hold a list changed. A part added is parked above the board, to be placed."""

    added: list[str]
    replaced: list[str]
    removed: list[str]


class Comparison(BaseModel):
    board: str
    parts: int
    nets: int
    # None when the command only compared.
    applied: Applied | None
    differences: list[Difference]


def bare(net: str) -> str:
    """A net's name without the slash KiCad puts before one that came from a schematic's top sheet."""
    return net.removeprefix("/")


def item_name(footprint: str) -> str:
    """A footprint's name without its library. A board drawn by script may not record the library."""
    return footprint.rpartition(":")[2]


def list_problems(listed: ConnectionList) -> list[Difference]:
    """What is wrong with a list in itself, before any board is looked at."""
    problems = [
        Difference(part=ref, pin=None, says=f"{ref} is in the list {count} times.")
        for ref, count in Counter(part.ref for part in listed.parts).items()
        if count > 1
    ]
    pins_on_net = Counter(net for part in listed.parts for net in part.pins.values() if net is not None)
    for part in listed.parts:
        for pin, net in part.pins.items():
            if net is not None and pins_on_net[net] == 1:
                says = f"{part.ref} pin {pin} is the only pin on {net}. A net joins at least two pins; a pin left unconnected on purpose is null."
                problems.append(Difference(part=part.ref, pin=pin, says=says))
    return problems


def compare(listed: ConnectionList, board: BoardNets) -> list[Difference]:
    """Every way the board's parts and nets differ from the list's. Empty when they agree."""
    differences = list_problems(listed)
    on_board = {part.ref: part for part in board.parts}
    in_list = {part.ref: part for part in listed.parts}
    pads_on_net = Counter(bare(pad.net) for part in board.parts for pad in part.pads if pad.net)
    for ref, part in in_list.items():
        found = on_board.get(ref)
        if found is None:
            differences.append(Difference(part=ref, pin=None, says=f"{ref} is in the list and not on the board."))
            continue
        for what, on_the_board, in_the_list in (
            ("footprint", item_name(found.footprint), item_name(part.footprint)),
            ("value", found.value, part.value),
            ("JLCPCB part number", found.lcsc or "none", part.lcsc or "none"),
        ):
            if on_the_board != in_the_list:
                says = f"{ref}'s {what} is {on_the_board} on the board; the list says {in_the_list}."
                differences.append(Difference(part=ref, pin=None, says=says))
        # One name can be on several pads, as a socket's shell legs are.
        nets_of: dict[str, set[str]] = {}
        for pad in found.pads:
            nets_of.setdefault(pad.name, set()).add(bare(pad.net))
        for pin, net in part.pins.items():
            if pin not in nets_of:
                says = f"The list names pin {pin} of {ref}, which its footprint does not have."
                differences.append(Difference(part=ref, pin=pin, says=says))
                continue
            for found_net in sorted(nets_of[pin]):
                if net is None and found_net and pads_on_net[found_net] > 1:
                    says = f"{ref} pin {pin} is on {found_net} on the board; the list leaves it unconnected."
                    differences.append(Difference(part=ref, pin=pin, says=says))
                elif net is not None and found_net != net:
                    says = f"{ref} pin {pin} is on {found_net or 'no net'} on the board; the list puts it on {net}."
                    differences.append(Difference(part=ref, pin=pin, says=says))
        for name in sorted(nets_of.keys() - part.pins.keys()):
            says = f"{ref}'s footprint has a pad {name} that the list does not name. Every pad gets a net or null."
            differences.append(Difference(part=ref, pin=name, says=says))
    differences.extend(
        Difference(part=ref, pin=None, says=f"{ref} is on the board and not in the list.")
        for ref in sorted(on_board.keys() - in_list.keys())
    )
    return differences


def as_list(board: BoardNets, name: str) -> ConnectionList:
    """The list a board already follows, for a board that was drawn before it had one."""
    pads_on_net = Counter(bare(pad.net) for part in board.parts for pad in part.pads if pad.net)
    return ConnectionList(
        board=name,
        parts=[
            ListedPart(
                ref=part.ref,
                value=part.value,
                footprint=part.footprint,
                lcsc=part.lcsc,
                # A net with one pad on it connects nothing: KiCad names such nets itself for unused pins.
                pins={pad.name: bare(pad.net) if pads_on_net[bare(pad.net)] > 1 else None for pad in part.pads},
            )
            for part in board.parts
        ],
    )


def kicad_nets(*arguments: str) -> str:
    """Run kicad_nets.py and return what it wrote to its result file."""
    with tempfile.TemporaryDirectory() as folder:
        result = Path(folder) / "result.json"
        python = kicad_env.required("python", kicad_env.kicad_python())
        footprints = kicad_env.required("footprints", kicad_env.kicad_footprints())
        subprocess.run(
            [python, str(NETS_SCRIPT), *arguments, str(result)],
            check=True,
            capture_output=True,
            text=True,
            env={**os.environ, "KICAD_FOOTPRINTS": footprints},
        )
        return result.read_text()


def read_board(board: Path) -> BoardNets:
    return BoardNets.model_validate_json(kicad_nets("read", str(board)))


def read_list(path: Path) -> ConnectionList:
    return ConnectionList.model_validate_json(path.read_text())


def compare_files(list_path: Path, board: Path, applied: Applied | None) -> Comparison:
    listed = read_list(list_path)
    return Comparison(
        board=board.name,
        parts=len(listed.parts),
        nets=len({net for part in listed.parts for net in part.pins.values() if net is not None}),
        applied=applied,
        differences=compare(listed, read_board(board)),
    )


def apply_list(list_path: Path, board: Path) -> Comparison:
    """Make the board hold exactly the list's parts and nets, then compare. No placed part or track is moved."""
    problems = list_problems(read_list(list_path))
    if problems:
        sys.exit("The list was not applied:\n" + "\n".join(problem.says for problem in problems))
    applied = Applied.model_validate_json(kicad_nets("apply", str(list_path), str(board)))
    return compare_files(list_path, board, applied)


if __name__ == "__main__":
    command, first, second = sys.argv[1:4]
    try:
        if command == "read":
            Path(second).write_text(as_list(read_board(Path(first)), Path(first).stem).model_dump_json(indent=1))
            sys.exit(0)
        result = (
            apply_list(Path(first), Path(second))
            if command == "apply"
            else compare_files(Path(first), Path(second), None)
        )
    except subprocess.CalledProcessError as error:
        # KiCad's own words are the useful part of a failed command.
        sys.exit(f"{error.stdout}{error.stderr}")
    except ValidationError as error:
        sys.exit(f"The connection list is not in the format commands.md gives:\n{error}")
    print(json.dumps(result.model_dump(mode="json"), indent=1))
    sys.exit(0 if not result.differences else 1)
