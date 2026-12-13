# -*- coding: utf-8 -*-
"""
Regenerate the people-and-restrictions half of the config from the workbook.

`roster.json` is the source of truth once it exists, so this is only needed when
you change the locked X/V marks inside `input/baseline.xlsx` and want the JSON to
catch up:

    python sync_from_excel.py            # rewrite roster.json from the workbook
    python sync_from_excel.py --check    # report differences, change nothing

Structural settings (`structure.json`) are never touched here.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import openpyxl
from openpyxl.utils import column_index_from_string as col_index

PROJECT_ROOT = Path(__file__).resolve().parent
STRUCTURE_PATH = PROJECT_ROOT / "structure.json"
ROSTER_PATH = PROJECT_ROOT / "roster.json"


def read_marks(structure: dict) -> tuple[list, list, dict]:
    """Return (rows, names+roles, marks) straight out of the workbook grid."""
    layout, marks = structure["layout"], structure["marks"]
    path = PROJECT_ROOT / structure["workbook"]["input"]
    sheet = openpyxl.load_workbook(path)[structure["workbook"]["sheet"]]

    grid_first = col_index(layout["grid_first_col"])
    grid_last = col_index(layout["window_last_col"])

    dates = {c: sheet.cell(row=layout["date_row"], column=c).value
             for c in range(grid_first, grid_last + 1)}

    # Scan the band for names rather than trusting stored row numbers: rows
    # move whenever someone is inserted into the sheet.
    lo, hi = layout.get("people_row_range", [1, 60])
    name_col = col_index(layout["name_col"])
    found = {}
    people = []
    for row in range(lo, hi + 1):
        name = sheet.cell(row=row, column=name_col).value
        if name is None or not str(name).strip():
            continue
        people.append({
            "row": row,
            "role": sheet.cell(row=row, column=col_index(layout["role_col"])).value,
            "name": str(name).strip(),
        })
        for col in range(grid_first, grid_last + 1):
            cell = sheet.cell(row=row, column=col)
            # a greyed-out cell means "not in the unit", which counts as being
            # away regardless of what the cell says
            fill = cell.fill
            if (marks.get("absent_fill")
                    and fill.patternType == "solid"
                    and getattr(fill.fgColor, "rgb", None) == marks["absent_fill"]):
                found[(row, col)] = "absent"     # not in the unit, not leave
                continue
            raw = cell.value
            if raw is None:
                continue
            text = str(raw).strip().upper()
            if text in (marks["vacation"], marks["duty"]):
                found[(row, col)] = ("vacation" if text == marks["vacation"]
                                     else "duty")
    return people, dates, found


def to_ranges(people: list, dates: dict, found: dict) -> list:
    """Collapse per-day marks into readable dd/mm ranges, per person."""
    out = []
    for person in people:
        row = person["row"]
        columns = sorted(c for (r, c) in found if r == row)
        blocks, current = [], None
        for col in columns:
            kind = found[(row, col)]
            if current and col == current["_last"] + 1 and kind == current["mark"]:
                current["_last"] = col
            else:
                if current:
                    blocks.append(current)
                current = {"mark": kind, "_first": col, "_last": col}
        if current:
            blocks.append(current)

        person = dict(person)
        person["restrictions"] = [
            {"mark": b["mark"],
             "from": dates[b["_first"]].strftime("%d/%m"),
             "to": dates[b["_last"]].strftime("%d/%m")}
            for b in blocks
        ]
        out.append(person)
    return out


def build_roster_config(structure: dict, previous: dict | None) -> dict:
    """People + restrictions from Excel, everything else carried over."""
    people, dates, found = read_marks(structure)
    # Carry every existing key across untouched and replace only "people".
    # Listing the keys to keep would silently drop anything added later.
    fresh = dict(previous or {})
    fresh.setdefault("_comment",
                     "Who is on the roster, what they may not be moved off, and "
                     "the rules the solver must respect. This half is meant to "
                     "be edited by hand; run sync_from_excel.py only to "
                     "re-import locked marks from the workbook.")
    everyone = to_ranges(people, dates, found)
    by_name = {person["name"]: person for person in everyone}

    scheduled = [p["name"] for p in (previous or {}).get("people", [])]
    if scheduled:
        # keep the existing roster and its order; report anyone new in the sheet
        kept = [by_name[n] for n in scheduled if n in by_name]
        dropped = [n for n in scheduled if n not in by_name]
        added = [n for n in by_name if n not in scheduled]
        if dropped:
            print(f"  WARNING: no longer in the sheet: {', '.join(dropped)}")
        if added:
            print(f"  in the sheet but not scheduled: {', '.join(added)}")
            print("  add a name to people[] in roster.json to schedule them")
        fresh["people"] = kept
    else:
        fresh["people"] = everyone
    return fresh


def main() -> None:
    structure = json.loads(STRUCTURE_PATH.read_text(encoding="utf-8"))
    previous = (json.loads(ROSTER_PATH.read_text(encoding="utf-8"))
                if ROSTER_PATH.exists() else None)
    fresh = build_roster_config(structure, previous)

    if "--check" in sys.argv:
        if previous is None:
            print("roster.json does not exist yet - nothing to compare")
            return
        differences = 0
        old_by_name = {p["name"]: p for p in previous.get("people", [])}
        for person in fresh["people"]:
            before = old_by_name.get(person["name"], {}).get("restrictions", [])
            if before != person["restrictions"]:
                differences += 1
                print(f"{person['name']}:")
                print(f"    roster.json : {before}")
                print(f"    workbook    : {person['restrictions']}")
        print(f"{differences} people differ" if differences
              else "roster.json matches the workbook")
        return

    ROSTER_PATH.write_text(
        json.dumps(fresh, ensure_ascii=False, indent=2), encoding="utf-8")
    total = sum(len(p["restrictions"]) for p in fresh["people"])
    print(f"wrote {ROSTER_PATH.name}: {len(fresh['people'])} people, "
          f"{total} locked ranges")


if __name__ == "__main__":
    main()
