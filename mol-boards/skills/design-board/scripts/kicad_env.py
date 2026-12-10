"""Where KiCad is on this computer: its command line, the Python that has its pcbnew module, and its footprints.

Standard library only. KICAD_CLI, KICAD_PYTHON and KICAD_FOOTPRINTS override what is found. Run on its
own, it prints what it found and KiCad's version, and exits 1 if anything is missing:

    uv run kicad_env.py
"""

import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

MAC_APP = Path("/Applications/KiCad/KiCad.app")


def windows_install() -> Path | None:
    """The newest KiCad under Program Files, which installs one folder per version."""
    programs = Path(r"C:\Program Files\KiCad")
    found = sorted(programs.glob("*/bin/kicad-cli.exe")) if programs.is_dir() else []
    return found[-1].parent.parent if found else None


def first(*candidates: Path | None) -> str | None:
    return next((str(path) for path in candidates if path is not None and path.exists()), None)


def kicad_cli() -> str | None:
    if os.environ.get("KICAD_CLI"):
        return os.environ["KICAD_CLI"]
    on_path = shutil.which("kicad-cli")
    if on_path:
        return on_path
    windows = windows_install()
    return first(MAC_APP / "Contents/MacOS/kicad-cli", windows / "bin/kicad-cli.exe" if windows else None)


def kicad_python() -> str | None:
    """KiCad's own Python. On Linux it is the system's, which the kicad package gives pcbnew."""
    if os.environ.get("KICAD_PYTHON"):
        return os.environ["KICAD_PYTHON"]
    windows = windows_install()
    return first(
        MAC_APP / "Contents/Frameworks/Python.framework/Versions/Current/bin/python3",
        windows / "bin/python.exe" if windows else None,
        Path("/usr/bin/python3") if platform.system() == "Linux" else None,
    )


def kicad_footprints() -> str | None:
    if os.environ.get("KICAD_FOOTPRINTS"):
        return os.environ["KICAD_FOOTPRINTS"]
    windows = windows_install()
    return first(
        MAC_APP / "Contents/SharedSupport/footprints",
        windows / "share/kicad/footprints" if windows else None,
        Path("/usr/share/kicad/footprints"),
    )


def required(name: str, value: str | None) -> str:
    if value is None:
        sys.exit(
            f"KiCad's {name} was not found. Install KiCad 9 or later from kicad.org, or set "
            f"KICAD_{name.upper().replace(' ', '_')} to where it is."
        )
    return value


if __name__ == "__main__":
    found = {"cli": kicad_cli(), "python": kicad_python(), "footprints": kicad_footprints()}
    version = None
    if found["cli"]:
        version = subprocess.run([found["cli"], "version"], capture_output=True, text=True, check=False).stdout.strip()
    pcbnew = None
    if found["python"]:
        check = [found["python"], "-c", "import pcbnew; print(pcbnew.Version())"]
        result = subprocess.run(check, capture_output=True, text=True, check=False)
        pcbnew = result.stdout.strip() or None
    print(json.dumps({**found, "kicad_version": version, "pcbnew": pcbnew}, indent=1))
    sys.exit(0 if all(found.values()) and version and pcbnew else 1)
