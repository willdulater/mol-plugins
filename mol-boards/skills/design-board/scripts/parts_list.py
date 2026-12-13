"""Check parts-to-buy.csv, the list of everything a product needs that is bought or made apart from its boards.

mol reads this file and keeps each line's product page as the design's choice, so its sourcing reads that
page's price and stock in place of searching again. That only works when every line is one product that
can be put in a cart, named exactly as its store names it. Standard library only.

    uv run parts_list.py parts-to-buy.csv

Prints its findings as JSON and exits 1 when there are any.
"""

import csv
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urlsplit

COLUMNS = [
    "Part",
    "Quantity",
    "Supplier",
    "Supplier part number",
    "URL",
    "Maker",
    "Maker part number",
    "Unit price USD",
    "Notes",
]
MODEL_FILES = (".stl", ".step", ".stp", ".3mf", ".obj")
# Words that mean a number stands for several parts, or for none yet.
NOT_ONE_PART = re.compile(r"\b(example|series|equivalent|similar|various|tbd|e\.g)\b|\(|\?", re.IGNORECASE)


# Mouser's and DigiKey's sites for other countries (mouser.ca, digikey.co.uk) price in other currencies.
OTHER_COUNTRY = re.compile(r"(^|\.)(mouser|digikey)\.(?!com$)[a-z.]+$")


@dataclass(frozen=True)
class Finding:
    line: int
    part: str
    problem: str


def problems_of(row: dict[str, str]) -> list[str]:
    found: list[str] = []
    if not re.fullmatch(r"[1-9]\d*", row["Quantity"]):
        found.append("Quantity must be a whole number, for one unit of the product")
    if row["Part"].lower().endswith(MODEL_FILES):
        # A part made from one of the design's files: mol finds the file by this name.
        return found + (["a part made from a file has no URL"] if row["URL"] else [])
    if not re.fullmatch(r"\d+(\.\d+)?", row["Unit price USD"]) or float(row["Unit price USD"]) == 0:
        found.append("Unit price USD must be the price read on the product's page, as a number")
    address = urlsplit(row["URL"])
    if address.scheme not in ("http", "https") or not address.hostname:
        found.append("URL must be the product's own page")
    elif address.path.strip("/") == "" and not address.query:
        found.append("URL is a store's home page, not the product's own page")
    elif "/search" in address.path and address.query:
        found.append("URL is a search page, not the product's own page")
    elif OTHER_COUNTRY.search(address.hostname):
        found.append("URL is the store's site for another country: use its .com page, which prices in US dollars")
    if not row["Supplier"]:
        found.append("Supplier is empty")
    if not row["Supplier part number"] and not row["Maker part number"]:
        found.append("needs the supplier's part number or the maker's")
    for column in ("Supplier part number", "Maker part number"):
        if NOT_ONE_PART.search(row[column]):
            found.append(f"{column} must be one exact number: one line for each part that is ordered")
    return found


def check(path: Path) -> list[Finding]:
    with path.open(newline="", encoding="utf-8-sig") as file:
        rows = list(csv.reader(file))
    if not rows or [cell.strip() for cell in rows[0]] != COLUMNS:
        return [Finding(line=1, part="", problem="the first line must be exactly: " + ",".join(COLUMNS))]
    findings: list[Finding] = []
    seen: set[str] = set()
    for number, cells in enumerate(rows[1:], start=2):
        if len(cells) != len(COLUMNS):
            findings.append(Finding(line=number, part=cells[0] if cells else "", problem="wrong number of columns"))
            continue
        row = {column: cell.strip() for column, cell in zip(COLUMNS, cells, strict=True)}
        name = row["Part"]
        problems = problems_of(row) if name else ["Part is empty"]
        if name.lower() in seen:
            problems.append("the same part is listed twice")
        seen.add(name.lower())
        findings += [Finding(line=number, part=name, problem=problem) for problem in problems]
    if len(rows) == 1:
        findings.append(Finding(line=1, part="", problem="the list has no parts"))
    return findings


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("usage: parts_list.py parts-to-buy.csv")
    findings = check(Path(sys.argv[1]))
    print(json.dumps({"findings": [asdict(finding) for finding in findings]}, indent=2))
    sys.exit(1 if findings else 0)


if __name__ == "__main__":
    main()
