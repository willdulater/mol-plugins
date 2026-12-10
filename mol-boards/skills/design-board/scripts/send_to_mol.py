# /// script
# requires-python = ">=3.12"
# dependencies = ["httpx>=0.27"]
# ///
"""Send a design's files to the person's project in mol.

Files cannot go through mol's connector: a tool's input is written out by the model, and a board is far
too large for that. So the connector's send_files gives an address, good for an hour and for one project,
and this posts the files to it. mol stores them as the project's next revision on top of what was sent
before, reads parts-to-buy.csv and starts sourcing each part.

    uv run send_to_mol.py <address> <file or folder> [<file or folder> ...]

Run it from the product's folder: each file is stored under its path from there, so the same file sent
again replaces the earlier one, and a board's files stay together in its folder. A folder is sent whole,
without what no one needs (hidden files, KiCad's backups and caches). Prints mol's answer as JSON: the
revision's number, how many files and parts, and the project's page. Exits 1 when mol refuses.
"""

import json
import sys
from pathlib import Path

import httpx

# mol refuses more than this in one revision.
MAX_BYTES = 200 * 1024 * 1024
SEND_SECONDS = 600
SKIPPED_FOLDERS = ("__pycache__", "node_modules")
SKIPPED_ENDINGS = ("~", ".bak", ".lck", ".kicad_prl", ".pyc", "fp-info-cache")


def wanted(path: Path) -> bool:
    """Whether a file found inside a sent folder is part of the design."""
    folders = path.parts[:-1]
    if any(part.startswith(".") for part in path.parts):
        return False
    if any(part in SKIPPED_FOLDERS or part.endswith("-backups") for part in folders):
        return False
    return not path.name.endswith(SKIPPED_ENDINGS)


def files_under(given: list[str]) -> list[Path]:
    """Every file to send, as a path from the folder the command was run in."""
    here = Path.cwd().resolve()
    found: list[Path] = []
    for name in given:
        path = Path(name).resolve()
        if not path.exists():
            sys.exit(f"{name} is not here")
        if not path.is_relative_to(here):
            sys.exit(f"{name} is outside this folder: run the command from the product's folder")
        inside = sorted(p for p in path.rglob("*") if p.is_file()) if path.is_dir() else [path]
        found += [p.relative_to(here) for p in inside if path.is_file() or wanted(p.relative_to(path))]
    return list(dict.fromkeys(found))


def main() -> None:
    if len(sys.argv) < 3:
        sys.exit("usage: send_to_mol.py <address> <file or folder> [<file or folder> ...]")
    address, given = sys.argv[1], sys.argv[2:]
    paths = files_under(given)
    if not paths:
        sys.exit("there is nothing to send")
    size = sum(path.stat().st_size for path in paths)
    if size > MAX_BYTES:
        sys.exit(f"{size // 1_000_000} MB is more than mol takes in one go (200 MB): send less at a time")

    opened = [path.open("rb") for path in paths]
    try:
        response = httpx.post(
            address,
            files=[("files", (path.name, file)) for path, file in zip(paths, opened, strict=True)],
            data={"paths": [path.as_posix() for path in paths]},
            timeout=SEND_SECONDS,
        )
    finally:
        for file in opened:
            file.close()

    if response.status_code != 201:
        print(json.dumps({"sent": False, "status": response.status_code, "answer": response.text[:2000]}, indent=2))
        sys.exit(1)
    print(json.dumps({"sent": True, "files_sent": [path.as_posix() for path in paths], **response.json()}, indent=2))


if __name__ == "__main__":
    main()
