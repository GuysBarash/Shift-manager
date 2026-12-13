# -*- coding: utf-8 -*-
"""
Review finished rosters: how long the stretches are, and what rules they break.

    python review.py                      # every roster in output/
    python review.py --spans              # stretch lengths only
    python review.py --issues             # rule violations only
    python review.py --top                # top 5 longest / shortest stretches
    python review.py "output/סבב א*.xlsx" # just these

Reads whatever is in output/ - the complete rosters, not the phase-1 halves in
output/phase1/, which have no officers in them.

# Notes
#   A GREYED day breaks a run. It is neither base nor home - the person is not
#   in the unit - so gluing it onto a neighbouring stretch would report a 7-day
#   week off as a 21-day one.
#
#   A stretch touching the first or last day of the window is marked, because
#   it may well continue outside it. Ranking them against interior stretches
#   is misleading.
#
#   The fire pair is only required from the day חיים joins; the rule cannot
#   apply while he is greyed out. Officers.json says so via
#   applies: "from_arrival_of", and this script honours it - an earlier version
#   did not and reported eleven fire "gaps" that were nothing of the kind.
"""

from __future__ import annotations

import glob
import json
import os
import sys
from pathlib import Path

import openpyxl
from openpyxl.utils import column_index_from_string as col_index

PROJECT_ROOT = Path(__file__).resolve().parent

DETAIL_LIMIT = 8      # occurrences listed per length before summarising


def load() -> tuple:
    read = lambda n: json.loads((PROJECT_ROOT / n).read_text(encoding="utf-8"))
    return read("structure.json"), read("roster.json"), read("officers.json")


def open_sheet(path: str, structure: dict):
    return openpyxl.load_workbook(path)[structure["workbook"]["sheet"]]


def mark_of(sheet, row: int, col: int, grey: str) -> str:
    """'V', 'X', 'grey', or '' for an empty cell."""
    cell = sheet.cell(row=row, column=col)
    fill = cell.fill
    if fill.patternType == "solid" and getattr(fill.fgColor, "rgb", None) == grey:
        return "grey"
    value = cell.value
    return str(value).strip().upper() if value is not None else ""


class Sheet:
    """One roster, with the bits every check needs."""

    def __init__(self, path: str, structure: dict):
        self.path = path
        self.name = os.path.basename(path)
        self.sheet = open_sheet(path, structure)
        layout = structure["layout"]
        self.grey = structure["marks"]["absent_fill"]
        self.first = col_index(layout["window_first_col"])
        self.last = col_index(layout["window_last_col"])
        self.days = list(range(self.first, self.last + 1))
        self.date = {c: self.sheet.cell(row=2, column=c).value for c in self.days}
        name_col = col_index(layout["name_col"])
        self.row = {}
        for r in range(6, 40):
            who = self.sheet.cell(row=r, column=name_col).value
            if who and str(who).strip():
                self.row.setdefault(str(who).strip(), r)

    def mark(self, who: str, col: int) -> str:
        return mark_of(self.sheet, self.row[who], col, self.grey)

    def series(self, who: str) -> dict:
        return {c: self.mark(who, c) for c in self.days}

    def stretches(self, who: str) -> list:
        """(kind, first_col, last_col) runs of V or X, broken by greyed days."""
        out, current, start = [], None, None
        for col in self.days:
            here = self.mark(who, col)
            if here != current:
                if current in ("V", "X"):
                    out.append((current, start, col - 1))
                current, start = here, col
        if current in ("V", "X"):
            out.append((current, start, self.last))
        return out

    def arrival(self, who: str) -> int:
        """First column this person is actually in the unit."""
        for col in self.days:
            if self.mark(who, col) != "grey":
                return col
        return self.last + 1


# --------------------------------------------------------------------------
# stretch lengths
# --------------------------------------------------------------------------

def top_spans(sheet: Sheet, count: int = 5) -> list:
    """The N longest and N shortest stretches at home and at base.

    One line per stretch, longest first. Ties are broken by date, so the list
    is stable between runs. A stretch touching the window edge is marked -
    it may continue outside the window, so it is not really comparable.
    """
    found = {"V": [], "X": []}
    for who in sheet.row:
        for kind, a, b in sheet.stretches(who):
            found[kind].append((b - a + 1, who, a, b))

    def show(entry):
        length, who, a, b = entry
        when = (f"{sheet.date[a]:%d/%m}" if a == b
                else f"{sheet.date[a]:%d/%m}-{sheet.date[b]:%d/%m}")
        edge = "  [edge]" if a == sheet.first or b == sheet.last else ""
        return f"  {who:<16} {length:>2}   {when}{edge}"

    lines = []
    for kind, label in (("V", "base"), ("X", "home")):
        data = found[kind]
        if not data:
            continue
        longest = sorted(data, key=lambda x: (-x[0], x[2]))[:count]
        shortest = sorted(data, key=lambda x: (x[0], x[2]))[:count]
        lines.append(f"Longest {label}:")
        lines += [show(e) for e in longest]
        lines.append(f"Shortest {label}:")
        lines += [show(e) for e in shortest]
        lines.append("")
    return lines


def spans(sheet: Sheet) -> list:
    found = {"V": [], "X": []}
    for who in sheet.row:
        for kind, a, b in sheet.stretches(who):
            found[kind].append((b - a + 1, who, a, b))

    lines = []
    for kind, label in (("V", "BASE"), ("X", "HOME")):
        data = found[kind]
        if not data:
            continue
        for tag, want in (("longest", max(x[0] for x in data)),
                          ("shortest", min(x[0] for x in data))):
            hits = sorted((x for x in data if x[0] == want), key=lambda x: x[2])
            plural = "s" if len(hits) != 1 else ""
            lines.append(f"  {label} {tag}: {want} days   "
                         f"({len(hits)} occurrence{plural})")
            for _, who, a, b in hits:
                edge = " [touches window edge]" if a == sheet.first or b == sheet.last else ""
                lines.append(f"      {who:<16} {sheet.date[a]:%d/%m} - "
                             f"{sheet.date[b]:%d/%m}{edge}")
    return lines


# --------------------------------------------------------------------------
# rule violations
# --------------------------------------------------------------------------

def issues(sheet: Sheet, structure: dict, rj: dict, oj: dict, base: Sheet) -> list:
    rules = rj["rules"]
    people = [p["name"] for p in rj["people"]]
    officers = [n for role in oj["roles"].values() for n in role["members"]]
    # mirrored rows (ציזלינג) belong to neither list but are still scheduled
    mirrored = [n for spec in rj.get("inverse_pairs", [])
                for n in (spec["person"], spec["mirrors"])]
    seen, everyone = set(), []
    for n in people + officers + mirrored:
        if n in sheet.row and n not in seen:
            seen.add(n); everyone.append(n)
    S = {n: sheet.series(n) for n in everyone}
    found = []

    altered = overwritten = blank = 0
    for who in everyone:
        for col in sheet.days:
            was, now = base.mark(who, col), S[who][col]
            if was == "grey":
                if now not in ("grey", ""):
                    overwritten += 1
            elif was in ("X", "V") and now != was:
                altered += 1
            if now == "":
                blank += 1
    if altered:
        found.append(f"{altered} locked marks altered")
    if overwritten:
        found.append(f"{overwritten} greyed cells overwritten")
    if blank:
        found.append(f"{blank} cells left blank")

    thin = [f"{sheet.date[c]:%d/%m}" for c in sheet.days
            if sum(1 for n in people if S[n][c] == "V") < rules["min_duty"]]
    if thin:
        found.append(f"under {rules['min_duty']} on duty: {thin}")

    # coverage pairs, each from the day its rule starts to apply
    for tag, spec in rj["coverage_pairs"].items():
        if tag.startswith("_"):
            continue
        pair = spec["members"]
        from_col = (sheet.arrival(spec["arrival_member"])
                    if spec.get("applies") == "from_arrival_of" else sheet.first)
        gap = [f"{sheet.date[c]:%d/%m}" for c in sheet.days
               if c >= from_col and all(S[p][c] != "V" for p in pair)]
        if gap:
            found.append(f"{tag} uncovered from {sheet.date[from_col]:%d/%m}: {gap}")

    exempt = set(rules.get("no_change_exempt", []))
    mismatch = [f"{n} {sheet.date[c]:%d/%m}"
                for n in everyone if n not in exempt
                for c in sheet.days[1:]
                if sheet.date[c].weekday() == 5
                and S[n][c] in ("X", "V") and S[n][c - 1] in ("X", "V")
                and S[n][c] != S[n][c - 1]]
    if mismatch:
        found.append(f"Fri/Sat mismatch by non-exempt: {mismatch}")

    frozen = set(rules.get("no_travel_dates", []))
    moved = [n for n in everyone for c in sheet.days[1:]
             if sheet.date[c].strftime("%d/%m") in frozen
             and S[n][c] in ("X", "V") and S[n][c - 1] in ("X", "V")
             and S[n][c] != S[n][c - 1]]
    if moved:
        found.append(f"travelled on a no-travel date: {sorted(set(moved))}")

    for pairing in rules.get("mentoring", []):
        trainee, mentor = pairing["trainee"], pairing["mentor"]
        worked = [c for c in sheet.days if S[trainee][c] == "V"][:pairing["days"]]
        missing = [f"{sheet.date[c]:%d/%m}" for c in worked if S[mentor][c] != "V"]
        if missing:
            found.append(f"{mentor} away on {trainee}'s first days: {missing}")

    for spec in rj.get("inverse_pairs", []):
        if not spec.get("enabled", True):
            continue
        who, mirrors = spec["person"], spec["mirrors"]
        wrong = [f"{sheet.date[c]:%d/%m}" for c in sheet.days
                 if S[who][c] in ("X", "V") and S[mirrors][c] in ("X", "V")
                 and S[who][c] == S[mirrors][c]
                 and base.mark(who, c) not in ("X", "V")]
        if wrong:
            found.append(f"{who} not inverse of {mirrors}: {wrong[:6]}")

    for role, spec in oj["roles"].items():
        floor, need = spec.get("hard_minimum"), spec["required"]
        below, under = [], []
        for col in sheet.days:
            on = sum(1 for n in spec["members"] if S[n][col] == "V")
            if floor is not None and on < floor:
                below.append(f"{sheet.date[col]:%d/%m}")
            if on < need:
                under.append(f"{sheet.date[col]:%d/%m} {on}/{need}")
        if below:
            found.append(f"{role} BELOW HARD FLOOR {floor}: {below}")
        if under:
            found.append(f"{role} under strength: {under}")

    for who in people:
        for kind, a, b in sheet.stretches(who):
            length = b - a + 1
            cap = (rules["max_vacation_block"] if kind == "X"
                   else rules.get("max_base_block_ceiling", 99))
            if length > cap:
                found.append(f"{who}: {length}-day {'home' if kind == 'X' else 'base'} "
                             f"run from {sheet.date[a]:%d/%m} (cap {cap})")
    return found


# --------------------------------------------------------------------------

def main(argv: list) -> None:
    structure, rj, oj = load()
    want_spans = "--issues" not in argv and "--top" not in argv
    want_issues = "--spans" not in argv and "--top" not in argv
    want_top = "--top" in argv
    patterns = [a for a in argv if not a.startswith("--")]
    files = []
    for pattern in patterns or [str(PROJECT_ROOT / "output" / "*.xlsx")]:
        files += glob.glob(pattern)
    files = sorted(f for f in files if not os.path.basename(f).startswith("~$"))
    if not files:
        print("no rosters found in output/")
        return

    base = Sheet(str(PROJECT_ROOT / structure["workbook"]["input"]), structure)
    out = []
    for path in files:
        sheet = Sheet(path, structure)
        out.append(f"=== {sheet.name} ===")
        if want_top:
            out += top_spans(sheet)
        if want_spans:
            out += spans(sheet)
        if want_issues:
            problems = issues(sheet, structure, rj, oj, base)
            out.append("  ISSUES:")
            out += [f"      - {p}" for p in problems] or ["      none"]
        out.append("")
    text = "\n".join(out)
    print(text)
    report = PROJECT_ROOT / "logs" / "review.txt"
    report.parent.mkdir(exist_ok=True)
    report.write_text(text, encoding="utf-8")
    print(f"written to {report}")


if __name__ == "__main__":
    main(sys.argv[1:])
