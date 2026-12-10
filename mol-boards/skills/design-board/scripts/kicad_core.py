# /// script
# requires-python = ">=3.11"
# dependencies = ["pydantic>=2.10"]
# ///
"""KiCad with no window: check a board and write what a board house needs.

Runs on any computer with KiCad, found by kicad_env.py beside it:

    uv run kicad_core.py <board> <connections.json> <new folder>
    uv run kicad_core.py <board> <new folder>

The second form is for a board that has no connection list, such as one made elsewhere. kicad-cli reads the board from its file, so the rule check is always of the board as saved and
reopened, never of one still open in an editor.
"""

import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path

# Beside this file wherever it runs, and not in a package there.
import connections_core
import kicad_env
from pydantic import BaseModel

LISTS_SCRIPT = Path(__file__).with_name("kicad_lists.py")
FABRICATION_LAYERS = "F.Cu,B.Cu,In1.Cu,In2.Cu,In3.Cu,In4.Cu,F.Mask,B.Mask,F.Paste,B.Paste,F.SilkS,B.SilkS,Edge.Cuts"
# How many problems are spelled out in the result. The full list is in drc.json.
PROBLEMS_SHOWN = 40


class Finding(BaseModel):
    type: str
    severity: str
    description: str


class RuleReport(BaseModel):
    """The parts of KiCad's rule check report this code reads."""

    kicad_version: str
    violations: list[Finding]
    unconnected_items: list[Finding]


class WrittenFile(BaseModel):
    name: str
    size: int
    sha256: str


class BoardCheck(BaseModel):
    board: str
    kicad_version: str
    violations: int
    unconnected: int
    # The connection list the board was compared with. None when the check was given no list.
    compared_with: str | None
    differences: int
    # The rule check's findings and the differences from the list, in words.
    problems: list[str]
    # Empty when the check found anything: a package is only written for a board that passes.
    files: list[WrittenFile]


def kicad_cli(*arguments: str) -> None:
    cli = kicad_env.required("cli", kicad_env.kicad_cli())
    subprocess.run([cli, *arguments], check=True, capture_output=True, text=True)


def rule_check(board: Path, report_path: Path) -> RuleReport:
    kicad_cli("pcb", "drc", "--severity-all", "--format", "json", "--units", "mm", "-o", str(report_path), str(board))
    return RuleReport.model_validate_json(report_path.read_text())


def fabrication_layers(board: Path) -> str:
    """The fabrication layers this board has. KiCad refuses to plot an inner layer a two-layer board lacks."""
    text = board.read_text()
    return ",".join(layer for layer in FABRICATION_LAYERS.split(",") if f'"{layer}"' in text)


def write_package(board: Path, folder: Path) -> None:
    name = board.stem
    fabrication = folder / "fabrication"
    fabrication.mkdir()
    kicad_cli(
        "pcb", "export", "gerbers", "--layers", fabrication_layers(board), "--no-x2", "--subtract-soldermask",
        "-o", f"{fabrication}/", str(board),
    )  # fmt: skip
    kicad_cli(
        "pcb", "export", "drill", "--format", "excellon", "--excellon-units", "mm", "--excellon-separate-th",
        "--drill-origin", "absolute", "-o", f"{fabrication}/", str(board),
    )  # fmt: skip
    kicad_cli("pcb", "export", "stats", "--format", "json", "-o", str(folder / "stats.json"), str(board))
    for job_file in fabrication.glob("*.gbrjob"):
        job_file.unlink()
    with zipfile.ZipFile(folder / f"{name}-fabrication.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(fabrication.iterdir()):
            archive.write(path, path.name)
    subprocess.run(
        [
            kicad_env.required("python", kicad_env.kicad_python()),
            str(LISTS_SCRIPT),
            str(board),
            str(folder / f"{name}-bom.csv"),
            str(folder / f"{name}-cpl.csv"),
        ],
        check=True,
        capture_output=True,
        text=True,
    )


def check_and_export(board: Path, connections: Path | None, folder: Path) -> BoardCheck:
    """Check a board file and, if nothing is wrong, write the fabrication package into a new folder.

    The checks are KiCad's rule check and, when the board has a connection list, that its parts and
    nets are the list's.
    """
    folder.mkdir(parents=True)
    report = rule_check(board, folder / "drc.json")
    findings = report.violations + report.unconnected_items
    differences = (
        connections_core.compare(connections_core.read_list(connections), connections_core.read_board(board))
        if connections
        else []
    )
    problems = [f"{finding.severity} {finding.type}: {finding.description}" for finding in findings]
    problems += [difference.says for difference in differences]
    if not problems:
        write_package(board, folder)
    return BoardCheck(
        board=board.name,
        kicad_version=report.kicad_version,
        violations=len(report.violations),
        unconnected=len(report.unconnected_items),
        compared_with=connections.name if connections else None,
        differences=len(differences),
        problems=problems[:PROBLEMS_SHOWN],
        files=[
            WrittenFile(
                name=str(path.relative_to(folder)),
                size=path.stat().st_size,
                sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            )
            for path in (sorted(folder.rglob("*")) if not problems else [])
            if path.is_file()
        ],
    )


if __name__ == "__main__":
    arguments = [Path(argument) for argument in sys.argv[1:]]
    try:
        result = check_and_export(arguments[0], arguments[1] if len(arguments) == 3 else None, arguments[-1])
    except subprocess.CalledProcessError as error:
        # KiCad's own words are the useful part of a failed command.
        sys.exit(f"{' '.join(error.cmd)}\n{error.stdout}{error.stderr}")
    print(json.dumps(result.model_dump(mode="json"), indent=1))
    sys.exit(0 if not result.problems else 1)
