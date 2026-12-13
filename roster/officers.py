# -*- coding: utf-8 -*-
"""
PHASE 2 - the officers.

Phase 1 (roster.py) schedules the 13 סמב"צ/אש/מודיעין people and אהרון ציזלינג.
This phase takes a finished phase-1 workbook and fills in the officer rows on
top of it, without touching anything phase 1 decided.

    cfg      = load_config()
    board    = read_board(cfg)              # the only step that reads Excel
    result   = solve(board, cfg)            # build + solve + self-check
    report   = shortfall_report(result, board)
    path     = write_workbook(result, board, cfg)

Convention, same as phase 1: away[o][d] == 1 means the officer is at home.
"""

# =========================================================================
# NOTES - read this before changing anything
# =========================================================================
#
# HOW THE TWO PHASES FIT TOGETHER
#   roster.py   writes output/<phase-1 name>.xlsx   (rows 13 and 18-31)
#   officers.py reads that file and adds rows 6-12 and 14-17
#   The two never overlap. write_workbook() asserts every phase-1 row comes
#   out byte-identical, so phase 2 cannot quietly rewrite phase 1.
#   Point officers.json "input" at whichever phase-1 output you picked.
#
# THE ROTATION
#   Every officer works a strict 7-days-on / 7-days-off cycle. The only choice
#   is WHERE that cycle starts, so each officer gets one phase out of 14, and
#   the solver picks it. Members of a pair share a phase.
#
# ANCHORS AND EXCEPTIONS
#   Locked X/V days in the sheet are hard - they are honoured exactly, never
#   moved. When an anchor cannot sit inside the chosen cycle, that single day
#   becomes an "exception": the officer is away on a day the cycle says they
#   should be working. Exceptions are counted and minimised.
#   An exception only ever makes somebody MORE absent. Nobody is called in on
#   a day off - the drive is too long - so minimising exceptions and
#   minimising understaffing pull in the same direction.
#
# PAIRS ARE A ROTATION, NOT A HANDCUFF
#   אלישר+ברנשטיין and שטרית+קפלן rotate together: same phase, same weeks off.
#   But an anchor excuses ONLY the person it belongs to; the partner stays on
#   duty. So a pair can be split for a day, leaving one קמן instead of two.
#
# COVERAGE IS SOFT, AND REPORTED
#   "one commander", "two קמב"צ", "two קמן" are targets, not guarantees. Some
#   days cannot be covered - an anchor lands mid-week and the counterpart is
#   off. Those days are minimised, then listed explicitly by date and role in
#   the shortfall report. Never let a shortfall pass silently.
#
# GREY
#   Same meaning as phase 1: not in the unit. Greyed days are absences that
#   count as neither an exception nor a coverage failure, and the cells are
#   written back untouched. קמבצ ה is greyed at BOTH ends - he leaves on
#   02/05 - so do not assume grey only appears at the start.
# =========================================================================

from __future__ import annotations

import itertools
import json
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.utils import column_index_from_string as col_index
from ortools.sat.python import cp_model

from roster import PROJECT_ROOT, project_path, blocks, WEEKDAYS

CONFIG_PATH = PROJECT_ROOT / "officers.json"


# --------------------------------------------------------------------------
# 1. Configuration
# --------------------------------------------------------------------------

def load_config(path: str | Path = CONFIG_PATH) -> dict:
    """Officer roles, the rotation, and which phase-1 file to build on."""
    with open(path, encoding="utf-8") as fh:
        return {k: v for k, v in json.load(fh).items() if not k.startswith("_")}


# --------------------------------------------------------------------------
# 2. Reading the phase-1 workbook
# --------------------------------------------------------------------------

@dataclass
class Board:
    """The officers, their anchors, and the calendar they sit on."""

    names: list                     # officer index -> name
    rows: list                      # officer index -> sheet row
    role_of: list                   # officer index -> role key
    dates: list
    anchors: dict                   # (officer, day) -> 1 away / 0 on duty
    grey: dict                      # officer index -> set of day indices
    first_col: int
    protected: dict = field(default_factory=dict)   # row -> [cell values]

    @property
    def n_officers(self) -> int:
        return len(self.names)

    @property
    def n_days(self) -> int:
        return len(self.dates)

    def index(self, name: str) -> int:
        return self.names.index(name)

    def available(self, officer: int, day: int) -> bool:
        return day not in self.grey[officer]


# Note: THE ONLY FUNCTION THAT READS EXCEL. Officers are matched BY NAME, the
#       same as phase 1, so inserting a row in the sheet cannot silently
#       reassign anyone.
def read_board(cfg: dict) -> Board:
    """Officer rows, anchors and greyed days out of the phase-1 workbook."""
    layout, marks = cfg["layout"], cfg["marks"]
    source = project_path(cfg["input"])
    sheet = openpyxl.load_workbook(source)[cfg["sheet"]]

    first = col_index(layout["window_first_col"])
    last = col_index(layout["window_last_col"])
    dates = [sheet.cell(row=layout["date_row"], column=c).value
             for c in range(first, last + 1)]

    name_col = col_index(layout["name_col"])
    lo, hi = layout["people_row_range"]
    where = {}
    for row in range(lo, hi + 1):
        found = sheet.cell(row=row, column=name_col).value
        if found and str(found).strip():
            where.setdefault(str(found).strip(), row)

    names, rows, role_of = [], [], []
    for role, spec in cfg["roles"].items():
        if spec.get("schedule", True) is False:
            continue          # left exactly as the baseline has it (פיקוד)
        for name in spec["members"]:
            if name not in where:
                raise KeyError(f"officer not found in the sheet: {name}")
            names.append(name)
            rows.append(where[name])
            role_of.append(role)

    absent = marks.get("absent_fill")
    anchors, grey = {}, {}
    for officer, row in enumerate(rows):
        grey[officer] = set()
        for day in range(len(dates)):
            cell = sheet.cell(row=row, column=first + day)
            fill = cell.fill
            if (absent and fill.patternType == "solid"
                    and getattr(fill.fgColor, "rgb", None) == absent):
                grey[officer].add(day)
                continue
            text = str(cell.value).strip().upper() if cell.value is not None else ""
            if text in (marks["vacation"], marks["duty"]):
                anchors[(officer, day)] = int(text == marks["vacation"])

    # snapshot every row phase 1 owns, so we can prove we left it alone
    protected = {}
    for row in cfg["protect_rows"]:
        protected[row] = [sheet.cell(row=row, column=c).value
                          for c in range(first, last + 1)]

    return Board(names=names, rows=rows, role_of=role_of, dates=dates,
                 anchors=anchors, grey=grey, first_col=first,
                 protected=protected)


# --------------------------------------------------------------------------
# 3. The model
# --------------------------------------------------------------------------

@dataclass
class Built:
    model: cp_model.CpModel
    away: list                  # away[o][d] == 1 -> at home
    exception_of: dict          # (officer, day) -> bool, differs from the cycle
    split_of: dict              # (pair, day, pairing) -> bool, partners differ
    short: dict                 # role -> per-day shortfall IntVars


def frozen_days(board: Board, cfg: dict) -> list:
    """Days whose status must match the day before.

    The weekend is a no-movement window: nobody arrives or leaves on Friday or
    Saturday. Because the transition is pinned INTO each of those days, a
    person's state runs Thursday = Friday = Saturday.
    """
    wanted = {WEEKDAYS[name] for name in cfg.get("no_change_on", [])}
    return [d for d in range(1, board.n_days)
            if board.dates[d].weekday() in wanted]


def frozen_officers(board: Board, cfg: dict) -> list:
    """Officers the weekend freeze applies to.

    Anyone named in no_change_exempt may still travel then. Nobody is exempt by
    default - the two people who are (סמבצ ב, סמבצ ו) belong to phase 1,
    not here - but the hook exists so an officer can be excused by name.
    """
    exempt = {name for name in cfg.get("no_change_exempt", [])}
    return [o for o in range(board.n_officers) if board.names[o] not in exempt]


def no_travel_days(board: Board, cfg: dict) -> list:
    """Dates nobody may arrive at or leave on, e.g. Yom Kippur (dd/mm)."""
    wanted = set(cfg.get("no_travel_dates", []))
    return [d for d in range(1, board.n_days)
            if board.dates[d].strftime("%d/%m") in wanted]


def no_duty_minimum_days(board: Board, cfg: dict) -> set:
    """Dates the coverage floor does not apply to.

    Same idea as phase 1: the window opens the day BEFORE everyone arrives, so
    on 14/03 every officer is anchored home and no minimum can be met. Without
    this the hard_minimum on קמן makes the whole phase INFEASIBLE on day one.
    """
    wanted = set(cfg.get("no_duty_minimum_dates", []))
    return {d for d, date in enumerate(board.dates)
            if date and date.strftime("%d/%m") in wanted}


def strict_from_day(board: Board, cfg: dict) -> int:
    """Day index the strict rotation starts on. 0 if not configured."""
    wanted = cfg.get("strict_from")
    if not wanted:
        return 0
    for day, date in enumerate(board.dates):
        if date and date.strftime("%d/%m") == wanted:
            return day
    return 0


def cycle_patterns(cfg: dict, n_days: int, cutoff: int = 0) -> list:
    """Every 7-on/7-off rotation, one per starting offset.

    pattern[phase][day] == 1 means the cycle says "at home" that day.

    NOTE: the cycle is measured FROM `cutoff`, not from day 0. Before the
    cutoff officers are free (see `early` in officers.json) and the pattern
    means nothing there, so anchoring it on day 0 would have made the phase
    choice depend on how much settling-in period happened to precede it.
    """
    length, off = cfg["cycle_days"], cfg["off_days"]
    return [[1 if ((day - cutoff) + phase) % length < off else 0
             for day in range(n_days)]
            for phase in range(length)]


# Note: ADD A NEW HARD RULE HERE, then mirror it in validate().
def build_model(board: Board, cfg: dict) -> Built:
    """Pick a rotation phase per officer, honour every anchor, count the rest."""
    model = cp_model.CpModel()
    cutoff = strict_from_day(board, cfg)
    patterns = cycle_patterns(cfg, board.n_days, cutoff)
    n_phase = len(patterns)

    away = [[model.NewBoolVar(f"away{o}_{d}") for d in range(board.n_days)]
            for o in range(board.n_officers)]

    # one rotation phase per officer
    phase = [[model.NewBoolVar(f"ph{o}_{p}") for p in range(n_phase)]
             for o in range(board.n_officers)]
    for officer in range(board.n_officers):
        model.AddExactlyOne(phase[officer])

    # Pairs rotate together: same phase, though their days may still differ.
    #
    # `pairs` is a fixed list. `pair_choice` instead names leads and partners
    # and lets the SOLVER decide who goes with whom - every lead takes exactly
    # one partner, so two leads are never partners with each other. All the
    # legal matchings are enumerated and one is selected.
    pairings = {}
    for role, spec in cfg["roles"].items():
        if spec.get("schedule", True) is False:
            continue
        choice = spec.get("pair_choice")
        if choice:
            leads, partners = choice["leads"], choice["partners"]
            options = [tuple(zip(leads, order))
                       for order in itertools.permutations(partners)]
        else:
            options = [tuple(tuple(pr) for pr in spec.get("pairs", []))]
        options = [o for o in options if o]
        if not options:
            continue
        picked = [model.NewBoolVar(f"pairing_{role}_{i}") for i in range(len(options))]
        model.AddExactlyOne(picked)
        pairings[role] = (picked, options)
        for i, matching in enumerate(options):
            for first_name, second_name in matching:
                a, b = board.index(first_name), board.index(second_name)
                for p in range(n_phase):
                    model.Add(phase[a][p] == phase[b][p]).OnlyEnforceIf(picked[i])

    # greyed days are absences that belong to nobody's cycle
    for officer in range(board.n_officers):
        for day in board.grey[officer]:
            model.Add(away[officer][day] == 1)

    # anchors are hard
    for (officer, day), value in board.anchors.items():
        if day not in board.grey[officer]:
            model.Add(away[officer][day] == value)

    # an exception is a day that differs from the officer's own rotation
    exception_of = {}
    for officer in range(board.n_officers):
        for day in range(board.n_days):
            if day in board.grey[officer] or day < cutoff:
                continue          # settling-in period: no cycle to deviate from
            ideal = sum(phase[officer][p] * patterns[p][day] for p in range(n_phase))
            # HARD: never call anybody in on a day their rotation gives them
            # off. The drive is too long to come back for one day, so a
            # deviation may only ever ADD absence, never remove it.
            model.Add(away[officer][day] >= ideal)
            gap = model.NewBoolVar(f"exc{officer}_{day}")
            model.Add(gap == away[officer][day] - ideal)
            exception_of[(officer, day)] = gap

    # ---- the settling-in period -------------------------------------------
    #
    # Before the cutoff there is no rotation. Officers come and go freely, so
    # long as no block is shorter than min_block and nobody is home for more
    # than max_home days running. Grey days sit outside all of it, and since
    # grey is only ever leading or trailing here, each officer's rules run over
    # their own active range.
    early = cfg.get("early", {})
    min_block = early.get("min_block", 3)
    max_home = early.get("max_home", 7)
    for officer in range(board.n_officers):
        active = [d for d in range(board.n_days) if d not in board.grey[officer]]
        if not active:
            continue
        lo, hi = active[0], active[-1]

        # a block boundary at `day` means away[day] != away[day-1]
        for day in range(lo + 1, min(cutoff, hi) + 1):
            starts = model.NewBoolVar(f"start{officer}_{day}")
            model.Add(starts >= away[officer][day] - away[officer][day - 1])
            model.Add(starts >= away[officer][day - 1] - away[officer][day])
            model.Add(starts <= away[officer][day] + away[officer][day - 1])
            model.Add(starts <= 2 - away[officer][day] - away[officer][day - 1])
            # whatever it is, it runs at least min_block days - unless the
            # officer's own range ends first, which is not their doing
            for k in range(1, min_block):
                if day + k > hi:
                    break
                model.Add(away[officer][day + k] == away[officer][day]).OnlyEnforceIf(starts)

        # never more than max_home days at home in a row. Harmless to apply
        # across the whole window: after the cutoff a home block is exactly 7.
        for day in range(lo, hi - max_home + 1):
            model.Add(sum(away[officer][day + i] for i in range(max_home + 1)) <= max_home)

    # ---- the rotation must START where the real block starts --------------
    #
    # "a block beginning on or after the cutoff is exactly 7 days" is about the
    # ACTUAL block, not the pattern's. Before the cutoff the pattern is not
    # enforced, so without this the solver could pick a phase whose half-cycle
    # began days earlier, leaving a 4-day stub at the cutoff that satisfies the
    # pattern while breaking the rule.
    #
    # Two cases. An officer live at the cutoff: the pattern turns over there if
    # and only if they do. An officer still greyed at the cutoff: their first
    # day back must begin a half-cycle.
    for officer in range(board.n_officers):
        live = [d for d in range(board.n_days) if d not in board.grey[officer]]
        if not live:
            continue
        start = max(cutoff, live[0])
        if start == 0 or start >= board.n_days:
            continue
        for p in range(n_phase):
            turns_over = patterns[p][start] != patterns[p][start - 1]
            if start > cutoff:
                # back from grey: must begin a fresh half-cycle
                if not turns_over:
                    model.Add(phase[officer][p] == 0)
                continue
            if start - 1 in board.grey[officer]:
                continue
            if turns_over:
                model.Add(away[officer][start] + away[officer][start - 1] == 1
                          ).OnlyEnforceIf(phase[officer][p])
            else:
                model.Add(away[officer][start] == away[officer][start - 1]
                          ).OnlyEnforceIf(phase[officer][p])

    # ---- one whole holiday at home ----------------------------------------
    # Same rule as phase 1: nobody is at base for every holiday. Only applies
    # to officers actually scheduled here, so פיקוד is out of it.
    groups = []
    for group in cfg.get("holiday_exclusive", []):
        wanted = set(group)
        days = [d for d, date in enumerate(board.dates)
                if date and date.strftime("%d/%m") in wanted]
        if days:
            groups.append(days)
    for officer in range(board.n_officers):
        home_for_one = []
        for days in groups:
            flag = model.NewBoolVar(f"hol{officer}_{days[0]}")
            for day in days:
                model.AddImplication(flag, away[officer][day])
            home_for_one.append(flag)
        if home_for_one:
            model.AddBoolOr(home_for_one)

    # Partners are "always together" FROM THE CUTOFF ONWARD - a split is
    # allowed only where an anchor forces one of them away, and every split
    # costs a קמן, so the solver is pushed to keep them side by side.
    #
    # Before the cutoff they are unpaired entirely: the settling-in period has
    # no rotation for them to share, and their come-and-go dates are free.
    split_of = {}
    frozen = set(frozen_days(board, cfg))
    for role, (picked, options) in pairings.items():
        for i, matching in enumerate(options):
            for first_name, second_name in matching:
                a, b = board.index(first_name), board.index(second_name)

                # Days the two may differ: any day one of them is anchored,
                # PLUS the other half of a frozen Fri/Sat pair. Without that
                # second part an anchor on the Friday drags the partner away on
                # the Saturday too - the freeze would silently override "excuse
                # one, the other stays" and cost a whole day of cover.
                splittable = {d for d in range(board.n_days)
                              if (a, d) in board.anchors or (b, d) in board.anchors}
                for day in frozen:
                    if day in splittable or (day - 1) in splittable:
                        splittable.update({day, day - 1})

                for day in range(cutoff, board.n_days):
                    if day in board.grey[a] or day in board.grey[b]:
                        continue
                    if day not in splittable:
                        # only binding if this pairing is the one chosen
                        model.Add(away[a][day] == away[b][day]).OnlyEnforceIf(picked[i])
                        continue
                    split = model.NewBoolVar(f"split{i}_{a}_{day}")
                    # forced to 1 only when this pairing is picked AND they differ
                    model.Add(split >= away[a][day] - away[b][day] + picked[i] - 1)
                    model.Add(split >= away[b][day] - away[a][day] + picked[i] - 1)
                    split_of[((first_name, second_name), day, i)] = split

    # nobody arrives or leaves on a frozen weekday either, bar named exemptions
    subject = frozen_officers(board, cfg)
    for day in frozen_days(board, cfg):
        for officer in subject:
            if day in board.grey[officer] or (day - 1) in board.grey[officer]:
                continue
            model.Add(away[officer][day] == away[officer][day - 1])

    # nobody arrives or leaves on a no-travel date (Yom Kippur). This bites
    # even where the rotation would change over, so it can push a phase.
    for day in no_travel_days(board, cfg):
        for officer in range(board.n_officers):
            if day in board.grey[officer] or (day - 1) in board.grey[officer]:
                continue
            model.Add(away[officer][day] == away[officer][day - 1])

    # coverage: a target, not a promise. Shortfall is counted, never hidden.
    short = {}
    for role, spec in cfg["roles"].items():
        if spec.get("schedule", True) is False:
            continue          # not scheduled here (פיקוד)
        members = [board.index(n) for n in spec["members"]]
        need = spec["required"]
        floor = spec.get("hard_minimum")     # a level we will never go below
        short[role] = []
        exempt = no_duty_minimum_days(board, cfg)
        for day in range(board.n_days):
            if day in exempt:
                short[role].append(model.NewConstant(0))
                continue          # ramp-up day: nobody has arrived yet
            on_duty = sum(1 - away[o][day] for o in members)
            if floor is not None:
                model.Add(on_duty >= floor)
            missing = model.NewIntVar(0, need, f"short_{role}_{day}")
            model.Add(missing >= need - on_duty)
            short[role].append(missing)

    weights = cfg["weights"]
    model.Minimize(
        weights["understaffed"] * sum(sum(v) for v in short.values())
        + weights["exception"] * sum(exception_of.values())
        + weights["pair_split"] * sum(split_of.values()))
    return Built(model=model, away=away, exception_of=exception_of,
                 split_of=split_of, short=short)


# --------------------------------------------------------------------------
# 4. Solving
# --------------------------------------------------------------------------

@dataclass
class Result:
    grid: list                  # grid[officer][day] -> 1 away / 0 on duty
    status: str
    exceptions: list            # (officer, day) the rotation did not want
    splits: list                # (pair, day, pairing) partners forced apart


def solve(board: Board, cfg: dict) -> Result | None:
    """Build, solve, and refuse to return anything that breaks a hard rule."""
    built = build_model(board, cfg)
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = cfg["solver"]["time_limit_seconds"]
    solver.parameters.num_search_workers = cfg["solver"]["workers"]
    solver.parameters.random_seed = cfg["solver"]["seed"]
    status = solver.Solve(built.model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None

    grid = [[int(solver.Value(built.away[o][d])) for d in range(board.n_days)]
            for o in range(board.n_officers)]
    exceptions = sorted(key for key, var in built.exception_of.items()
                        if solver.Value(var))
    splits = [key for key, var in built.split_of.items() if solver.Value(var)]
    validate(grid, board, cfg)
    return Result(grid=grid, status=solver.StatusName(status),
                  exceptions=exceptions, splits=splits)


# --------------------------------------------------------------------------
# 5. Validation - the safety net
# --------------------------------------------------------------------------

# Note: THE SAFETY NET. Every hard rule in build_model() is re-checked here on
#       the finished grid. solve() calls this before returning.
def validate(grid: list, board: Board, cfg: dict) -> None:
    """Assert the hard rules. Coverage is soft and deliberately not asserted."""
    for (officer, day), value in board.anchors.items():
        if day in board.grey[officer]:
            continue
        assert grid[officer][day] == value, (
            f"anchor moved: {board.names[officer]} on "
            f"{board.dates[day]:%d/%m} should be "
            f"{'X' if value else 'V'}")

    for officer in range(board.n_officers):
        for day in board.grey[officer]:
            assert grid[officer][day] == 1, (
                f"{board.names[officer]} scheduled on a greyed day "
                f"{board.dates[day]:%d/%m}")

    # The rotation only governs days from the cutoff. Checking earlier days
    # against it rejects perfectly legal settling-in schedules - the model
    # deliberately leaves that period free, so the validator must too.
    cutoff = strict_from_day(board, cfg)
    patterns = cycle_patterns(cfg, board.n_days, cutoff)
    for officer in range(board.n_officers):
        live = [d for d in range(cutoff, board.n_days) if d not in board.grey[officer]]
        fits = [p for p in range(len(patterns))
                if all(grid[officer][d] >= patterns[p][d] for d in live)]
        assert fits, (f"{board.names[officer]} was called in on a day their "
                      f"rotation gives off - no phase explains this row")

    for role, spec in cfg["roles"].items():
        if spec.get("schedule", True) is False:
            continue          # not scheduled here (פיקוד)
        floor = spec.get("hard_minimum")
        if floor is not None:
            members = [board.index(n) for n in spec["members"]]
            exempt = no_duty_minimum_days(board, cfg)
            for day in range(board.n_days):
                if day in exempt:
                    continue          # ramp-up day, no floor applies
                on_duty = sum(1 for o in members if not grid[o][day])
                assert on_duty >= floor, (
                    f"{role} down to {on_duty} on {board.dates[day]:%d/%m}, "
                    f"below the hard minimum of {floor}")

    checks = ([(d, range(board.n_officers)) for d in no_travel_days(board, cfg)]
              + [(d, frozen_officers(board, cfg)) for d in frozen_days(board, cfg)])
    for day, who in checks:
        for officer in who:
            if day in board.grey[officer] or (day - 1) in board.grey[officer]:
                continue
            assert grid[officer][day] == grid[officer][day - 1], (
                f"{board.names[officer]} travels into "
                f"{board.dates[day]:%d/%m %a}, which is frozen")

    # Pairs, from the cutoff onward only. With pair_choice the matching is a
    # solver decision, so the grid is checked against EVERY legal matching and
    # at least one must hold - which is the same thing as "a legal pairing was
    # used". Checking cfg["pairs"] alone would silently pass, because a role
    # using pair_choice has no "pairs" list at all.
    cutoff = strict_from_day(board, cfg)
    frozen_v = set(frozen_days(board, cfg))
    for role, spec in cfg["roles"].items():
        if spec.get("schedule", True) is False:
            continue
        choice = spec.get("pair_choice")
        if choice:
            matchings = [tuple(zip(choice["leads"], order))
                         for order in itertools.permutations(choice["partners"])]
        else:
            matchings = [tuple(tuple(pr) for pr in spec.get("pairs", []))]
        matchings = [mm for mm in matchings if mm]
        if not matchings:
            continue

        def unjustified(matching):
            bad = []
            for first_name, second_name in matching:
                a, b = board.index(first_name), board.index(second_name)
                ok = {d for d in range(board.n_days)
                      if (a, d) in board.anchors or (b, d) in board.anchors}
                for day in list(frozen_v):
                    if day in ok or (day - 1) in ok:
                        ok.update({day, day - 1})
                for day in range(cutoff, board.n_days):
                    if day in board.grey[a] or day in board.grey[b]:
                        continue
                    if grid[a][day] != grid[b][day] and day not in ok:
                        bad.append((first_name, second_name, day))
            return bad

        results = [unjustified(mm) for mm in matchings]
        assert any(not bad for bad in results), (
            f"{role}: no legal pairing explains the grid. Closest miss: "
            + ", ".join(f"{f}/{sd} on {board.dates[d]:%d/%m}"
                        for f, sd, d in min(results, key=len)[:3]))

    # one whole holiday at home, same as phase 1
    holiday_groups = [[d for d, date in enumerate(board.dates)
                       if date and date.strftime("%d/%m") in set(group)]
                      for group in cfg.get("holiday_exclusive", [])]
    holiday_groups = [g for g in holiday_groups if g]
    if holiday_groups:
        for officer in range(board.n_officers):
            ok = any(all(grid[officer][d] == 1 for d in g) for g in holiday_groups)
            assert ok, (f"{board.names[officer]} is at base for every holiday; "
                        f"one of them must be spent at home")


# --------------------------------------------------------------------------
# 6. Reporting - shortfalls are the point, so they are spelled out
# --------------------------------------------------------------------------

def shortfall_report(result: Result, board: Board, cfg: dict) -> dict:
    """Every day a role is below strength, with who was actually there."""
    days = []
    for role, spec in cfg["roles"].items():
        if spec.get("schedule", True) is False:
            continue          # not scheduled here (פיקוד)
        members = [board.index(n) for n in spec["members"]]
        need = spec["required"]
        for day in range(board.n_days):
            present = [board.names[o] for o in members if not result.grid[o][day]]
            if len(present) < need:
                days.append({
                    "date": f"{board.dates[day]:%d/%m}",
                    "role": role,
                    "present": len(present),
                    "required": need,
                    "who": present,
                })
    return {"shortfalls": days,
            "by_role": {role: sum(1 for s in days if s["role"] == role)
                        for role in cfg["roles"]},
            "exceptions": result.exceptions,
            "splits": result.splits}


def format_report(result: Result, board: Board, cfg: dict) -> str:
    rep = shortfall_report(result, board, cfg)
    out = [f"status: {result.status}",
           f"single-day exceptions: {len(rep['exceptions'])}",
           f"pairs split         : {len(rep['splits'])}",
           f"understaffed days   : {len(rep['shortfalls'])}"
           f"   by role: {rep['by_role']}", ""]

    if rep["exceptions"]:
        out.append("exceptions (officer away on a day their rotation says on duty):")
        for officer, day in rep["exceptions"]:
            out.append(f"   {board.dates[day]:%d/%m}  {board.names[officer]}")
        out.append("")

    if rep["shortfalls"]:
        out.append("UNDERSTAFFED DAYS:")
        for s in rep["shortfalls"]:
            who = ", ".join(s["who"]) if s["who"] else "nobody"
            out.append(f"   {s['date']}  {s['role']:<10} "
                       f"{s['present']}/{s['required']} present  ({who})")
    else:
        out.append("no understaffed days")
    return "\n".join(out)


def home_spans(row: list, grey: set) -> list:
    """Runs of days at home, with greyed days acting as a break.

    Greyed days are not leave - they are days the officer is not in the unit -
    so they must not be glued onto an adjacent week off, or a 7-day week off
    reads as a 21-day one.
    """
    spans, start = [], None
    for day, value in enumerate(row):
        if day in grey or not value:
            if start is not None:
                spans.append((start, day - 1))
                start = None
            continue
        if start is None:
            start = day
    if start is not None:
        spans.append((start, len(row) - 1))
    return spans


def _runs(days: list) -> list:
    """Consecutive day indices collapsed into (first, last) pairs."""
    out, start = [], None
    for i, day in enumerate(days):
        if start is None:
            start = day
        if i + 1 == len(days) or days[i + 1] != day + 1:
            out.append((start, day))
            start = None
    return out


def rotation_table(result: Result, board: Board) -> str:
    """One line per officer: their weeks at home."""
    out = []
    for officer in range(board.n_officers):
        grey = board.grey[officer]
        active = board.n_days - len(grey)
        home = sum(1 for d in range(board.n_days)
                   if d not in grey and result.grid[officer][d])
        spans = " ".join(f"{board.dates[a]:%d.%m}-{board.dates[b]:%d.%m}({b - a + 1})"
                         for a, b in home_spans(result.grid[officer], grey))
        line = (f"{board.names[officer]:<16}{board.role_of[officer]:<10}"
                f"home={home:>2}/{active:<3} {spans}")
        if grey:
            gaps = " ".join(f"{board.dates[a]:%d.%m}-{board.dates[b]:%d.%m}"
                            for a, b in _runs(sorted(grey)))
            line += f"   [not in unit: {gaps}]"
        out.append(line)
    return "\n".join(out)


# --------------------------------------------------------------------------
# 7. Writing - phase 1's rows must come out untouched
# --------------------------------------------------------------------------

# Note: THE ONLY FUNCTION THAT WRITES EXCEL. Greyed cells are skipped, and
#       every phase-1 row is compared before and after.
def write_workbook(result: Result, board: Board, cfg: dict, label: str) -> Path:
    """Copy the phase-1 file and add the officer rows to it."""
    marks = cfg["marks"]
    out_dir = project_path(cfg["output_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    destination = out_dir / cfg["output_pattern"].format(label=label)

    source = project_path(cfg["input"])
    try:
        shutil.copyfile(source, destination)
    except PermissionError:
        stamped = f"{destination.stem} ({datetime.now():%H%M%S}){destination.suffix}"
        destination = destination.with_name(stamped)
        shutil.copyfile(source, destination)
        print(f"    (target was locked - wrote {destination.name})")

    book = openpyxl.load_workbook(destination)
    sheet = book[cfg["sheet"]]
    for officer, row in enumerate(board.rows):
        for day in range(board.n_days):
            if day in board.grey[officer]:
                continue                      # leave "not in the unit" alone
            sheet.cell(row=row, column=board.first_col + day).value = (
                marks["vacation"] if result.grid[officer][day] else marks["duty"])

    # phase 1 is read-only here, and this is where that gets proved
    for row, before in board.protected.items():
        after = [sheet.cell(row=row, column=board.first_col + d).value
                 for d in range(board.n_days)]
        assert before == after, f"phase-1 row {row} was modified by phase 2"

    book.save(destination)
    return destination


# --------------------------------------------------------------------------
# 8. Driver
# --------------------------------------------------------------------------

def run(label: str = "קצינים", cfg: dict = None, write: bool = True) -> dict:
    cfg = cfg or load_config()
    board = read_board(cfg)
    result = solve(board, cfg)
    if result is None:
        # LOUDLY. This used to return quietly with exit code 0, so a failed
        # phase 2 looked exactly like a successful one that printed nothing -
        # the batch would finish and the officer rows would simply be missing.
        print("=" * 62)
        print("  PHASE 2 INFEASIBLE - no officer schedule was written.")
        print(f"  input: {cfg['input']}")
        print("  Nothing downstream should be trusted until this is resolved.")
        print("=" * 62)
        return {"status": "INFEASIBLE"}
    print(format_report(result, board, cfg))
    print()
    print(rotation_table(result, board))
    summary = shortfall_report(result, board, cfg)
    if write:
        summary["file"] = str(write_workbook(result, board, cfg, label))
        print(f"\nwrote {summary['file']}")
    return summary


if __name__ == "__main__":
    import sys
    run(sys.argv[1] if len(sys.argv) > 1 else "קצינים")
