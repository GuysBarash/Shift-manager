# -*- coding: utf-8 -*-
"""
Run both phases end to end and produce complete rosters to choose between.

    python build_all.py                 # every batch in BATCHES
    python build_all.py ע1 ע3           # just these

Each batch is one phase-1 variant followed by phase 2 on top of it, so what
lands in output/ is a finished gantt: the 13 + ציזלינג from phase 1, the officers
from phase 2. A comparison table is printed at the end and written to logs/.

# Notes
#   A batch is a (phase-1 variant, officer seed) pair. Vary the phase-1 variant
#   to change how the 13 are scheduled; vary the officer seed to change which
#   rotation phases the officers land on. Both matter - two batches sharing a
#   phase-1 variant can still differ in the officer rows.
#
#   Phase 2 always reads the phase-1 file it was just handed, so the chain
#   cannot go stale. Its protect_rows assertion still guards phase 1's rows.
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path

import roster
import officers

PROJECT_ROOT = Path(__file__).resolve().parent

# (phase-1 variant, officer seed, label for the finished file)
BATCHES = {
    "ע1": ("ש1", 11, "סבב א - מאוזן"),
    "ע2": ("ש2", 13, "סבב ב - איזון חגים"),
    "ע3": ("ש3", 17, "סבב ג - בית מינ 4"),
}


def build(name: str, variant: str, officer_seed: int, label: str) -> dict:
    """One complete roster: phase 1, then phase 2 on top of it."""
    started = time.perf_counter()

    cfg1 = roster.load_config()
    # Phase-1 files are an intermediate, not a deliverable: they have no
    # officers in them. Keep them out of output/ so a half-built roster can
    # never be mistaken for a finished one.
    cfg1["workbook"] = dict(cfg1["workbook"], output_dir="output/phase1")
    board1 = roster.read_roster(cfg1)
    first = roster.solve(board1, cfg1, variant)
    if first is None:
        return {"batch": name, "status": "phase 1 INFEASIBLE"}
    phase1_file = roster.write_workbook(first, board1, cfg1, variant)
    rules1, _, _, _ = roster.variant_settings(cfg1, variant)
    s1 = roster.summarize(first, board1, cfg1, rules1)

    cfg2 = officers.load_config()
    cfg2["input"] = str(phase1_file)
    cfg2["solver"] = dict(cfg2["solver"], seed=officer_seed)
    board2 = officers.read_board(cfg2)
    second = officers.solve(board2, cfg2)
    if second is None:
        print(f"   !! phase 2 INFEASIBLE - no roster written for {name}. "
              f"The phase-1 half is in {phase1_file.parent.name}/ and has no "
              f"officers in it; do not use it as a roster.", flush=True)
        return {"batch": name, "status": "phase 2 INFEASIBLE"}
    final_file = officers.write_workbook(second, board2, cfg2, label)
    s2 = officers.shortfall_report(second, board2, cfg2)

    return {
        "batch": name,
        "status": f"{first.status}/{second.status}",
        "label": label,
        "home_pct": s1["vacation_pct"],
        "holiday": s1["holiday_duty"],
        "pair": s1["worst_pair_overlap"],
        "bends": len(s1["short_home"]) + len(s1["long_base"]),
        "exceptions": len(s2["exceptions"]),
        "understaffed": len(s2["shortfalls"]),
        "short_days": [f"{s['date']} {s['role']} {s['present']}/{s['required']}"
                       for s in s2["shortfalls"]],
        "file": str(final_file),
        "seconds": round(time.perf_counter() - started, 1),
    }


def format_table(rows: list) -> str:
    out = [f"{'batch':<6}{'status':<20}{'home%':<9}{'hol':<8}{'pair':<6}"
           f"{'bends':<7}{'exc':<5}{'short':<7}file"]
    out.append("-" * 100)
    for r in rows:
        if "home_pct" not in r:
            out.append(f"{r['batch']:<6}{r['status']}")
            continue
        span = lambda k: f"{r[k][0]}-{r[k][1]}"
        out.append(f"{r['batch']:<6}{r['status']:<20}{span('home_pct'):<9}"
                   f"{span('holiday'):<8}{r['pair']:<6}{r['bends']:<7}"
                   f"{r['exceptions']:<5}{r['understaffed']:<7}"
                   f"{Path(r['file']).name}")
    out.append("")
    for r in rows:
        if r.get("short_days"):
            out.append(f"{r['batch']} understaffed: " + "; ".join(r["short_days"]))
    return "\n".join(out)


def main(names: list = None) -> None:
    chosen = names or list(BATCHES)
    rows = []
    for name in chosen:
        variant, seed, label = BATCHES[name]
        print(f"building {name} ({variant}, officer seed {seed}) ...", flush=True)
        rows.append(build(name, variant, seed, label))
        print(f"   done in {rows[-1].get('seconds', '?')}s", flush=True)

    table = format_table(rows)
    print()
    print(table)
    log_dir = PROJECT_ROOT / "logs"
    log_dir.mkdir(exist_ok=True)
    stamp = log_dir / f"{datetime.now():%Y%m%d-%H%M%S}-batches.log"
    stamp.write_text(table, encoding="utf-8")
    print(f"\nlog: {stamp}")


if __name__ == "__main__":
    main(sys.argv[1:] or None)
