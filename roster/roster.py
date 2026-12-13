# -*- coding: utf-8 -*-
"""
Home-rotation (סבב בית) solver for the מכלול duty roster.

Configuration lives in two JSON files beside this one: ``structure.json``
(how the spreadsheet is laid out, and how the solver runs) and
``roster.json`` (who is on the roster, their locked dates, and the rules).
This file holds only logic. The pipeline is a straight line, and each step is an independent
function so the whole thing drops into a notebook cell-by-cell:

    cfg     = load_config()
    roster  = read_roster(cfg)            # the only step that reads Excel
    result  = solve(roster, cfg, "ד2")    # build + solve + self-check
    summary = summarize(result, roster, cfg)
    path    = write_workbook(result, roster, cfg, "ד2")

Convention throughout: ``x[p][d] == 1`` means person *p* is on vacation (X) on
day *d*; ``0`` means on duty at base (V).
"""

# =========================================================================
# NOTES - read this before changing anything
# =========================================================================
#
# WHAT A CELL CAN SAY
#   "V"     on duty, at base.
#   "X"     at home. Counts as time off that this person received.
#   greyed  not in the unit at all (marks.absent_fill in structure.json).
#           Reads as "away" for cover, but is NOT time off they received, and
#           the written file leaves those cells untouched. Do not turn grey
#           into "X" - it would relabel "had not joined yet" as "took leave".
#
# THE THREE PLACES A RULE LIVES
#   Every rule must be added in all three, or it will be quietly ignored:
#     1. roster.json          the numbers and names
#     2. build_model()        the constraint the solver obeys
#     3. validate()           the same rule checked on the finished grid
#   validate() runs INSIDE solve(), so a rule broken in the model but missing
#   from the validator would ship silently. That has happened; hence the rule.
#
# HARD BOUNDS vs SOFT TARGETS
#   Some rules bend. The pattern is a pair of settings:
#     max_base_block      9   target - bent only when unavoidable, and counted
#     max_base_block_ceiling 12   hard - never crossed
#   Same for min_vacation_block (target) / min_vacation_block_floor (hard).
#   Bends are counted into the objective and printed as "under5=N over9=N".
#   To make a target absolute, set it equal to its hard bound.
#
# PEOPLE ARE FOUND BY NAME, NEVER BY ROW
#   Inserting a row in the sheet renumbers everyone. read_roster() therefore
#   scans layout.people_row_range for names and reports anything that moved.
#   Never reintroduce a stored row number as the lookup key.
#
# LATE ARRIVALS AND FAIRNESS
#   A leading run of greyed days means "joined late" (roster.json:
#   late_arrival). active_from() is their first real day, and everything
#   per-person is measured from there.
#   Time off is compared as a PERCENTAGE of each person's own active days, so
#   a 60-day person is judged on the same footing as an 81-day one. Nobody is
#   exempt from that.
#   equality_exempt is about HOLIDAY duty only: every holiday here falls before
#   the late arrivals join, so they have none to share.
#
# MIRRORED ROWS (inverse_pairs)
#   A person who is simply somebody else's opposite. They take no part in the
#   optimisation - no head-count, no fairness weight. Their row is filled in
#   after solving. Days they are already locked to are anchors pointing the
#   other way: they pin the person being mirrored, and are never overwritten.
#   Set "enabled": false to switch a pair off.
#
# COST OF A CHANGE
#   The pairwise "mixing" term is over half the model. explore() drops it and
#   returns a PROVEN bound in ~15s - use it to sanity-check a new rule set
#   before committing to a full solve. Quality plateaus around 45s; a bigger
#   time budget buys nothing.
#
# KEEPING OLD RESULTS REPRODUCIBLE
#   Variants inherit the top-level rules, so changing a default silently
#   changes what every past variant means. When you add a rule, pin it to its
#   old value on the existing variants (see "rules" inside each variant).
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

PROJECT_ROOT = Path(__file__).resolve().parent
STRUCTURE_PATH = PROJECT_ROOT / "structure.json"   # how the sheet is built
ROSTER_PATH = PROJECT_ROOT / "roster.json"         # who is on it, and the rules

OBJECTIVE_TERMS = ("coverage", "short_home_blocks", "long_base_blocks",
                   "overstaffed", "duty_ratio", "vacation_balance",
                   "holiday_balance", "mixing", "block_count", "understaffed")

# What pass 1 of a two-phase solve optimises: coverage, the two rule-bend
# counts and total time at home. These settle fast and are what the schedule
# is actually judged on; the fairness terms are left to pass 2.
PRIMARY_TERMS = ("coverage", "short_home_blocks", "long_base_blocks",
                 "overstaffed")


# --------------------------------------------------------------------------
# 1. Configuration
# --------------------------------------------------------------------------

def load_config(structure_path: str | Path = STRUCTURE_PATH,
                roster_path: str | Path = ROSTER_PATH) -> dict:
    """Merge the two config halves into a single settings dict.

    ``structure.json`` describes how the spreadsheet is laid out and how the
    solver runs; ``roster.json`` holds the people, their locked dates and the
    rules. Splitting them keeps the half you actually edit small.
    """
    settings = {}
    for path in (structure_path, roster_path):
        with open(path, encoding="utf-8") as fh:
            settings.update(json.load(fh))
    return {k: v for k, v in settings.items() if not k.startswith("_")}


def project_path(relative: str | Path) -> Path:
    """Resolve a config path against the project folder, keeping it portable."""
    relative = Path(relative)
    return relative if relative.is_absolute() else PROJECT_ROOT / relative


def variant_settings(cfg: dict, variant: str) -> tuple[dict, dict, dict, str]:
    """Merge a variant's overrides over the base rules / weights / solver blocks.

    NOTE: no_travel_dates is a UNION, not an override. A variant may add a
    no-travel date but can never drop one the base config set. Yom Kippur was
    stated as having no exemptions, and 22 old variants carried
    "no_travel_dates": [] from before the rule existed - which silently turned
    it off and let people travel across 20->21/03.
    """
    spec = cfg["variants"][variant]
    sections = []
    for name in ("rules", "weights", "solver"):
        base = {k: v for k, v in cfg[name].items() if not k.startswith("_")}
        base.update(spec.get(name, {}))
        sections.append(base)
    rules = sections[0]
    rules["no_travel_dates"] = sorted(
        set(cfg["rules"].get("no_travel_dates", []))
        | set(spec.get("rules", {}).get("no_travel_dates", []))
    )
    return (*sections, spec["label"])


# --------------------------------------------------------------------------
# 2. Reading the spreadsheet  (the only place Excel is read)
# --------------------------------------------------------------------------

@dataclass
class Roster:
    """Everything the model needs, extracted from the workbook."""

    names: list[str]                      # person index -> name
    rows: list[int]                       # person index -> sheet row
    dates: list[Any]                      # day index -> datetime
    is_holiday: list[bool]                # day index -> is a holiday column
    locked: dict                          # (person, day) -> 1 vacation / 0 duty
    prior_vacation: list[int]             # vacation days just before the window
    arrival: list[int]                    # first day index the person is in the unit
    departure: list[int]                  # one past their last day in the unit
    first_col: int                        # sheet column of day 0
    mirrors: list = field(default_factory=list)   # see read_mirrors()

    @property
    def n_people(self) -> int:
        return len(self.names)

    @property
    def n_days(self) -> int:
        return len(self.dates)

    def index(self, name: str) -> int:
        return self.names.index(name)

    def active_from(self, person: int) -> int:
        """First day this person may be scheduled (late arrivals start later)."""
        return self.arrival[person]

    def active_until(self, person: int) -> int:
        """One past their last day. People can leave early as well as join late."""
        return self.departure[person]

    def active_days(self, person: int) -> int:
        return self.departure[person] - self.arrival[person]


# Note: THE ONLY FUNCTION THAT READS EXCEL. The calendar and the greyed-out
#       cells come from the sheet; who is scheduled and what they are locked
#       to comes from roster.json. People are matched BY NAME.
def read_roster(cfg: dict) -> Roster:
    """Calendar from the workbook; people and locked dates from roster.json."""
    layout = cfg["layout"]
    source = project_path(cfg["workbook"]["input"])
    sheet = openpyxl.load_workbook(source)[cfg["workbook"]["sheet"]]

    first = col_index(layout["window_first_col"])
    last = col_index(layout["window_last_col"])
    grid_first = col_index(layout["grid_first_col"])

    # the calendar is a property of the sheet, so it is read from the sheet
    calendar = {c: sheet.cell(row=layout["date_row"], column=c).value
                for c in range(grid_first, last + 1)}
    dates = [calendar[c] for c in range(first, last + 1)]
    column_of = {d.strftime("%d/%m"): c for c, d in calendar.items() if d}

    holiday_cols = set()
    for begins, ends in layout["holiday_col_ranges"]:
        holiday_cols.update(range(col_index(begins), col_index(ends) + 1))
    is_holiday = [(first + d) in holiday_cols for d in range(len(dates))]

    # Find each person by NAME, never by a stored row number. Inserting a row
    # in the sheet silently reassigns row numbers, which would schedule the
    # wrong people without any error.
    name_col = col_index(layout["name_col"])
    lo, hi = layout.get("people_row_range", [1, 60])
    where = {}
    for row in range(lo, hi + 1):
        found = sheet.cell(row=row, column=name_col).value
        if found is None:
            continue
        found = str(found).strip()
        if found:
            where.setdefault(found, row)

    people = cfg["people"]
    names = [person["name"] for person in people]
    missing = [n for n in names if n not in where]
    if missing:
        raise KeyError(f"not found in {cfg['workbook']['sheet']} "
                       f"rows {lo}-{hi}: {missing}")
    rows = [where[name] for name in names]

    moved = [(n, p.get("row"), where[n]) for n, p in zip(names, people)
             if p.get("row") is not None and p["row"] != where[n]]
    if moved:
        print("  note: rows moved in the sheet since roster.json was written:")
        for who, was, now in moved:
            print(f"    {who}: row {was} -> {now}")

    unscheduled = sorted(set(where) - set(names))
    if unscheduled:
        print(f"  note: in the sheet but not scheduled: {', '.join(unscheduled)}")

    locked, prior_vacation, absent_cols = {}, [], []
    for index, person in enumerate(people):
        marked = {}                                   # grid column -> 1 / 0
        gone = set()                                  # columns they are not here
        for rule in person.get("restrictions", []):
            value = int(rule["mark"] in ("vacation", "absent"))
            for col in range(column_of[rule["from"]], column_of[rule["to"]] + 1):
                marked[col] = value
                if rule["mark"] == "absent":
                    gone.add(col)
        absent_cols.append(gone)

        for col, value in marked.items():
            if col >= first:
                locked[(index, col - first)] = value

        # a vacation still running on the day the window opens carries in
        carried, col = 0, first - 1
        while col >= grid_first and marked.get(col) == 1:
            carried, col = carried + 1, col - 1
        prior_vacation.append(carried)

    # Days marked "absent" are days the person is not in the unit at all. A run
    # of them at the start means they join late; a run at the end means they
    # leave early. Everything per-person is measured over the span between.
    arrival, departure = [], []
    for index in range(len(names)):
        gone = {c - first for c in absent_cols[index]}
        start = 0
        while start < len(dates) and start in gone:
            start += 1
        end = len(dates)
        while end > start and (end - 1) in gone:
            end -= 1
        arrival.append(start)
        departure.append(end)

    built = Roster(names=names, rows=rows, dates=dates, is_holiday=is_holiday,
                   locked=locked, prior_vacation=prior_vacation,
                   arrival=arrival, departure=departure, first_col=first)
    built.mirrors = read_mirrors(cfg, built, sheet, layout, cfg["marks"])
    return built


WEEKDAYS = {"Monday": 0, "Tuesday": 1, "Wednesday": 2, "Thursday": 3,
            "Friday": 4, "Saturday": 5, "Sunday": 6}


def frozen_days(roster: Roster, rules: dict) -> list:
    """Days whose status must match the day before, e.g. no Friday->Saturday
    change. Returns day indices, never day 0 (it has no predecessor)."""
    wanted = {WEEKDAYS[name] for name in rules.get("no_change_on", [])}
    return [d for d in range(1, roster.n_days)
            if roster.dates[d].weekday() in wanted]


def no_travel_days(roster: Roster, rules: dict) -> list:
    """Dates nobody may arrive at or leave on, e.g. Yom Kippur.

    Given as dd/mm in rules.no_travel_dates. Unlike no_change_on this admits no
    exemptions - nobody travels - so it is kept separate from the weekday rule.
    The constraint is on the transition INTO the day: Yom Kippur runs from the
    evening before, so moving on the night of 20->21 is already travelling on it.
    """
    wanted = set(rules.get("no_travel_dates", []))
    return [d for d in range(1, roster.n_days)
            if roster.dates[d].strftime("%d/%m") in wanted]


def holiday_groups(roster: Roster, rules: dict) -> list:
    """Groups of dates from rules.holiday_exclusive, as day indices.

    Nobody may spend every one of these holidays at base: each person has to be
    home for at least one WHOLE group. Greyed people satisfy it for free, since
    their row is pinned to away.
    """
    out = []
    for group in rules.get("holiday_exclusive", []):
        wanted = set(group)
        days = [d for d in range(roster.n_days)
                if roster.dates[d].strftime("%d/%m") in wanted]
        if days:
            out.append(days)
    return out


def _duty_floor_on(roster: Roster, rules: dict, day: int) -> int:
    """The min_duty floor in force on one day, honouring early_relax."""
    relax = early_relax(roster, rules)
    if relax and relax[2] is not None and day <= relax[0]:
        return relax[2]
    return rules["min_duty"]


def no_duty_minimum_days(roster: Roster, rules: dict) -> set:
    """Dates the min_duty floor does not apply to.

    For a window that opens the day BEFORE everyone arrives: 14/03 is anchored
    home for the whole unit, so no minimum can be met that day. Listing it here
    says so on purpose, instead of the model coming back INFEASIBLE with no
    explanation of which day was impossible.
    """
    wanted = set(rules.get("no_duty_minimum_dates", []))
    return {d for d in range(roster.n_days)
            if roster.dates[d].strftime("%d/%m") in wanted}


def early_relax(roster: Roster, rules: dict):
    """The opening-period relaxation, or None.

    rules.early_relax = {"until": "27/03", "min_block": 3}

    Returns (cutoff_day, min_block, min_duty). min_duty may be None, meaning
    the normal floor applies throughout.

    While the unit is settling in, a 3-day block either way is fine. The test
    is on the TRANSITION, not the block start: a stay at base whose departure
    falls on or before the cutoff may be 3 days, and a stay at home whose
    return falls on or before the cutoff may be 3 days. After the cutoff the
    normal minimums apply again, so a block straddling it is held to the full
    length - that is deliberate, the relaxation is for settling in, not a
    loophole to shorten the first block of October.
    """
    spec = rules.get("early_relax")
    if not spec:
        return None
    hit = [d for d in range(roster.n_days)
           if roster.dates[d].strftime("%d/%m") == spec["until"]]
    if not hit:
        return None
    return hit[0], spec.get("min_block", 3), spec.get("min_duty")


def short_base_ok_days(roster: Roster, rules: dict) -> set:
    """Dates people may go home on however short their stay at base was.

    Given as dd/mm in rules.short_base_ok_dates. This is for an all-hands
    opening: everyone is anchored to base for the first few days, and the
    Friday after it they are released. That stay is deliberately shorter than
    min_base_block, and is NOT a bend - the rule simply does not apply to it,
    so nothing is counted or reported against it.
    """
    wanted = set(rules.get("short_base_ok_dates", []))
    return {d for d in range(roster.n_days)
            if roster.dates[d].strftime("%d/%m") in wanted}


def frozen_people(roster: Roster, rules: dict) -> list:
    """People the frozen-day rule applies to. Anyone in no_change_exempt may
    still swap on those days - some people can travel on a Saturday."""
    exempt = {roster.index(name) for name in rules.get("no_change_exempt", [])}
    return [p for p in range(roster.n_people) if p not in exempt]


def read_mirrors(cfg: dict, roster: Roster, sheet, layout: dict, marks: dict) -> list:
    """People whose row is simply the inverse of somebody else's.

    They take no part in the optimisation - no head-count, no fairness. Their
    row is filled in afterwards as the opposite of the person they mirror. Any
    day they are already locked to is an anchor working the other way: it
    pins the mirrored person instead, and is never overwritten.
    """
    out = []
    absent = marks.get("absent_fill")
    name_col = col_index(layout["name_col"])
    lo, hi = layout.get("people_row_range", [1, 60])

    for spec in cfg.get("inverse_pairs", []):
        if not spec.get("enabled", True):
            continue
        row = next((r for r in range(lo, hi + 1)
                    if str(sheet.cell(row=r, column=name_col).value or "").strip()
                    == spec["person"]), None)
        if row is None:
            print(f"  WARNING: inverse pair skipped, {spec['person']} not in the sheet")
            continue

        grey, locked = set(), {}
        for day in range(roster.n_days):
            cell = sheet.cell(row=row, column=roster.first_col + day)
            fill = cell.fill
            if (absent and fill.patternType == "solid"
                    and getattr(fill.fgColor, "rgb", None) == absent):
                grey.add(day)
                continue
            text = str(cell.value).strip().upper() if cell.value is not None else ""
            if text in (marks["vacation"], marks["duty"]):
                locked[day] = int(text == marks["vacation"])

        out.append({"name": spec["person"], "row": row, "grey": grey,
                    "locked": locked, "mirrors": roster.index(spec["mirrors"]),
                    "mirrors_name": spec["mirrors"]})
    return out


def coverage_windows(roster: Roster, cfg: dict) -> dict:
    """For each coverage pair: its member indices and the first day the rule bites."""
    windows = {}
    for tag, spec in cfg["coverage_pairs"].items():
        if tag.startswith("_"):          # documentation key, not a pair
            continue
        members = [roster.index(name) for name in spec["members"]]
        if spec["applies"] == "from_arrival_of":
            start = roster.arrival[roster.index(spec["arrival_member"])]
        else:
            start = 0
        windows[tag] = (members, start)
    return windows


# --------------------------------------------------------------------------
# 3. The model
# --------------------------------------------------------------------------

@dataclass
class Model:
    model: cp_model.CpModel
    x: list                    # x[p][d] == 1 -> on vacation
    departures: list           # departures[p][d] == 1 -> a vacation starts
    gaps: dict                 # tag -> (per-day gap bools, window start day)
    terms: dict                # named objective components


# Note: ADD A NEW HARD RULE HERE, then mirror it in validate() below.
#       Soft rules also need a term in _fairness_terms() and a weight in
#       structure.json, plus its name in OBJECTIVE_TERMS.
def build_model(roster: Roster, rules: dict, weights: dict, cfg: dict,
                include_mixing: bool = True) -> Model:
    """Assemble every hard rule, then the fairness terms that get minimised."""
    model = cp_model.CpModel()
    people, days = roster.n_people, roster.n_days
    x = [[model.NewBoolVar(f"x{p}_{d}") for d in range(days)] for p in range(people)]

    # locked cells: the user's own markings are inviolable
    for (person, day), value in roster.locked.items():
        model.Add(x[person][day] == value)
    for person in range(people):
        if roster.arrival[person] > 0:
            model.Add(x[person][roster.arrival[person]] == 0)   # on duty on arrival

    # warm start: evenly staggered cycles
    cycle = rules["max_base_block"] + rules["min_vacation_block"]
    for person in range(people):
        for day in range(days):
            if (person, day) not in roster.locked:
                model.AddHint(x[person][day],
                              int((day + person) % cycle >= rules["max_base_block"]))

    # minimum head-count on duty. allow_short_days lets a stated number of
    # days run exactly one person light, which is sometimes the only way to
    # honour the block-length rules; 0 means never.
    allowance = rules.get("allow_short_days", 0)
    short_days = []
    exempt_days = no_duty_minimum_days(roster, rules)
    relax_duty = early_relax(roster, rules)

    def duty_floor(day: int) -> int:
        # Settling in runs a thinner base; the full floor resumes after the
        # cutoff. Both numbers are hard - this is not a soft target.
        if relax_duty and relax_duty[2] is not None and day <= relax_duty[0]:
            return relax_duty[2]
        return rules["min_duty"]

    for day in range(days):
        if day in exempt_days:
            continue                      # ramp-up day: nobody has arrived yet
        floor_today = duty_floor(day)
        on_duty = sum(1 - x[p][day] for p in range(people))
        if allowance:
            is_short = model.NewBoolVar(f"short_{day}")
            model.Add(on_duty >= floor_today - 1)
            model.Add(on_duty >= floor_today).OnlyEnforceIf(is_short.Not())
            short_days.append(is_short)
        else:
            model.Add(on_duty >= floor_today)
    if allowance:
        model.Add(sum(short_days) <= allowance)

    # block-structure rules, per person
    departures = [[model.NewBoolVar(f"s{p}_{d}") for d in range(days)]
                  for p in range(people)]
    short_home, long_base = [], []
    for person in range(people):
        flags = _add_block_rules(model, x[person], departures[person],
                                 roster, person, rules)
        short_home += flags["short_home"]
        long_base += flags["long_base"]

    # no status change going into a frozen day (no Friday -> Saturday swap),
    # except for the people explicitly exempted from it
    subject_to_freeze = frozen_people(roster, rules)
    for day in frozen_days(roster, rules):
        for person in subject_to_freeze:
            model.Add(x[person][day] == x[person][day - 1])

    # nobody arrives or leaves on a no-travel date. No exemptions here.
    for day in no_travel_days(roster, rules):
        for person in range(people):
            model.Add(x[person][day] == x[person][day - 1])

    # Nobody spends every holiday at base: at least one whole group at home.
    # Kippur (20+21/03) and Sukkot eve (25+26/03) - be home for one of them.
    for person in range(people):
        home_for_one = []
        for group in holiday_groups(roster, rules):
            flag = model.NewBoolVar(f"hol_{person}_{group[0]}")
            for day in group:
                model.AddImplication(flag, x[person][day])
            home_for_one.append(flag)
        if home_for_one:
            model.AddBoolOr(home_for_one)

    # at most N people may leave on the same day (anti-capsule)
    #
    # Suspended for the settling-in window: while everyone is anchored to base
    # together, the whole unit has to get home somehow, and a 2-3/day trickle
    # cannot clear it before the holidays. The cap resumes after the cutoff.
    relax_dep = early_relax(roster, rules)
    for day in range(days):
        if relax_dep and day <= relax_dep[0]:
            continue
        model.Add(sum(departures[p][day] for p in range(people))
                  <= rules["max_departures_per_day"])

    # mentoring: for the trainee's first N days at base, the mentor is at base
    # too. Counted over days actually worked, not calendar days, so a trip home
    # in between does not use the allowance up.
    for pair in rules.get("mentoring", []):
        trainee = roster.index(pair["trainee"])
        mentor = roster.index(pair["mentor"])
        worked = 0
        for day in range(days):
            worked = model.NewIntVar(0, days, f"worked_{trainee}_{day}")
            model.Add(worked == sum(1 - x[trainee][i] for i in range(day + 1)))
            early = model.NewBoolVar(f"early_{trainee}_{day}")
            model.Add(worked <= pair["days"]).OnlyEnforceIf(early)
            model.Add(worked > pair["days"]).OnlyEnforceIf(early.Not())
            # trainee at base AND still inside the window  ->  mentor at base
            model.AddBoolOr([x[trainee][day], early.Not(), x[mentor][day].Not()])

    # A mirrored row is the inverse of someone else's, so a day it is already
    # locked to pins that person the other way round: ציזלינג at home on 18/03
    # means גלילי has to be at base that day. Collisions with the mirrored
    # person's own locked days are reported and left alone - the baseline wins.
    for mirror in roster.mirrors:
        target = mirror["mirrors"]
        for day, value in mirror["locked"].items():
            if day in mirror["grey"]:
                continue
            wanted = 1 - value                      # the inverse
            already = roster.locked.get((target, day))
            if already is not None and already != wanted:
                print(f"  COLLISION {roster.dates[day]:%d/%m}: {mirror['name']} is "
                      f"locked {'X' if value else 'V'}, which needs "
                      f"{mirror['mirrors_name']} to be {'X' if wanted else 'V'}, "
                      f"but they are locked {'X' if already else 'V'}. "
                      f"Baseline kept, inverse not applied that day.")
                continue
            model.Add(x[target][day] == wanted)

    # coverage pairs
    #
    # A day with no duty minimum is skipped: on a ramp-up day the whole unit is
    # anchored home, so "both intel away" is the anchor speaking, not a gap the
    # solver chose. Counting it made the summary report a coverage failure on a
    # day nobody was on duty at all.
    gaps = {}
    skip = no_duty_minimum_days(roster, rules)
    for tag, (members, start) in coverage_windows(roster, cfg).items():
        both_away = [_both_away(model, x, members[0], members[1], d)
                     for d in range(start, days) if d not in skip]
        gaps[tag] = (both_away, start)

    terms = _fairness_terms(model, x, departures, roster, rules, cfg,
                            include_mixing)
    terms["coverage"] = sum(sum(bools) for bools, _ in gaps.values())
    terms["short_home_blocks"] = sum(short_home)
    terms["long_base_blocks"] = sum(long_base)

    model.Minimize(sum(weights[name] * terms[name] for name in OBJECTIVE_TERMS))
    return Model(model=model, x=x, departures=departures, gaps=gaps, terms=terms)


def _both_away(model, x, first: int, second: int, day: int):
    """Reified AND: 1 when both people are on vacation on this day."""
    flag = model.NewBoolVar("")
    model.Add(flag <= x[first][day])
    model.Add(flag <= x[second][day])
    model.Add(flag >= x[first][day] + x[second][day] - 1)
    return flag


def _add_block_rules(model, row, departs, roster, person: int, rules: dict) -> dict:
    """Block-length rules for one person.

    Hard bounds are never crossed: a stay at home stays within
    [min_vacation_block_floor, max_vacation_block] and a stretch at base within
    [min_base_block, max_base_block_ceiling]. Between the floor/ceiling and the
    softer targets the model is allowed to bend, and each bend raises a flag
    that the objective drives down.
    """
    days = roster.active_until(person)     # they may leave before the window ends
    start_day = roster.active_from(person)
    carried = roster.prior_vacation[person] if start_day == 0 else 0
    for day in range(days, roster.n_days):
        model.Add(row[day] == 1)           # gone: away, and outside every rule

    min_home = rules["min_vacation_block"]
    max_home = rules["max_vacation_block"]
    min_base = rules["min_base_block"]
    max_base = rules["max_base_block"]
    home_floor = rules.get("min_vacation_block_floor", min_home)
    base_ceiling = rules.get("max_base_block_ceiling", max_base)

    # departure: at home today, at base yesterday
    model.Add(departs[0] == (0 if (start_day > 0 or carried) else row[0]))
    for day in range(1, roster.n_days):
        model.Add(departs[day] >= row[day] - row[day - 1])
        model.Add(departs[day] <= row[day])
        model.Add(departs[day] <= 1 - row[day - 1])

    # return: at base today, at home yesterday
    returns = [model.NewBoolVar("") for _ in range(roster.n_days)]
    for day in range(start_day, days):
        if day == start_day:
            model.Add(returns[day] == 1 - row[day])
        else:
            model.Add(returns[day] >= (1 - row[day]) - (1 - row[day - 1]))
            model.Add(returns[day] <= 1 - row[day])
            model.Add(returns[day] <= row[day - 1])

    # a stay already running before the window carries its days in with it
    if carried:
        model.Add(sum(row[d] for d in range(max_home + 1 - carried))
                  <= max_home - carried)
        for k in range(1, home_floor - carried):
            model.AddImplication(row[0], row[k])

    # HARD: a stay at home never exceeds max_home
    for day in range(start_day, days - max_home):
        model.Add(sum(row[day + i] for i in range(max_home + 1)) <= max_home)

    # HARD: a stay at home never falls below the floor
    #
    # early_relax lowers this while the unit is settling in: a stay whose
    # RETURN lands on or before the cutoff only has to reach min_block.
    relax = early_relax(roster, rules)
    def eff_min(day: int, normal: int) -> int:
        if relax and day + relax[1] <= relax[0]:
            return min(normal, relax[1])
        return normal

    for day in range(start_day, days):
        floor_here = eff_min(day, home_floor)
        if day + floor_here > days:
            continue
        for k in range(1, floor_here):
            model.AddImplication(departs[day], row[day + k])
    for day in range(max(start_day, days - home_floor + 1), days):
        model.Add(departs[day] == 0)

    # SOFT: a stay at home should reach min_home
    short_home = []
    for day in range(start_day, days):
        flag = model.NewBoolVar(f"shorthome_{person}_{day}")
        model.Add(flag <= departs[day])
        for k in range(1, eff_min(day, min_home)):
            if day + k < days:          # a stay cut short by the horizon is fine
                model.Add(flag >= departs[day] - row[day + k])
        short_home.append(flag)

    # HARD: a stretch at base never falls below min_base
    #
    # ... except that going home on a short_base_ok date is always allowed, no
    # matter how few days the stay ran. Skipping the implication is the whole
    # mechanism: the stay is not shortened by a bend, the rule is simply not
    # applied to it, so it never shows up in the issues list.
    short_ok = short_base_ok_days(roster, rules)
    for day in range(start_day, days):
        base_here = eff_min(day, min_base)
        if day + base_here > days:
            continue
        for k in range(1, base_here):
            if day + k in short_ok:
                continue
            model.AddImplication(returns[day], row[day + k].Not())
    for day in range(max(start_day + 1, days - min_base + 1), days):
        model.Add(returns[day] == 0)

    # HARD: a stretch at base never exceeds the ceiling
    for day in range(start_day, days - base_ceiling):
        model.Add(sum(row[day + i] for i in range(base_ceiling + 1)) >= 1)

    # SOFT: a stretch at base should stay within max_base
    long_base = []
    for day in range(start_day, days):
        flag = model.NewBoolVar(f"longbase_{person}_{day}")
        model.Add(flag <= returns[day])
        if day + max_base < days:       # a stretch cut off by the horizon is fine
            model.AddBoolOr([returns[day].Not(), flag]
                            + [row[day + i] for i in range(max_base + 1)])
        long_base.append(flag)

    return {"short_home": short_home, "long_base": long_base}


# Note: SOFT GOALS ONLY - things to optimise, never to guarantee. Each key
#       returned must appear in OBJECTIVE_TERMS and in structure.json
#       weights, or it is silently ignored.
def _fairness_terms(model, x, departures, roster: Roster, rules: dict,
                    cfg: dict, include_mixing: bool = True) -> dict:
    """Soft goals: equal vacation, equal holiday duty, 50/50 split, mixing."""
    people, days = roster.n_people, roster.n_days
    exempt = {roster.index(name) for name in cfg["equality_exempt"]}
    shared = [p for p in range(people) if p not in exempt]

    vacation_days, holiday_duty, ratio_gap = [], [], []
    for person in range(people):
        start_day = roster.active_from(person)
        end_day = roster.active_until(person)
        active = end_day - start_day

        taken = model.NewIntVar(0, days, "")
        model.Add(taken == sum(x[person][d] for d in range(start_day, end_day)))
        vacation_days.append(taken)

        worked = model.NewIntVar(0, days, "")
        model.Add(worked == sum(1 - x[person][d] for d in range(start_day, end_day)
                                if roster.is_holiday[d]))
        holiday_duty.append(worked)

        gap = model.NewIntVar(0, days, "")              # distance from a 50/50 split
        model.Add(gap >= taken - active // 2)
        model.Add(gap >= active // 2 - taken)
        ratio_gap.append(gap)

    # Nobody should keep sharing their time off with the same person. This is
    # by far the most expensive term in the model - one boolean per pair per
    # day, which is over half of all variables - so it can be switched off and
    # applied in a cheaper second pass instead. See solve().
    worst_overlap = 0
    if include_mixing:
        overlaps = []
        for first, second in itertools.combinations(range(people), 2):
            shared_days = model.NewIntVar(0, days, "")
            model.Add(shared_days == sum(_both_away(model, x, first, second, d)
                                         for d in range(days)))
            overlaps.append(shared_days)
        worst_overlap = model.NewIntVar(0, days, "")
        model.AddMaxEquality(worst_overlap, overlaps)

    understaffed = []
    for day in range(days):
        flag = model.NewBoolVar("")
        on_duty = sum(1 - x[p][day] for p in range(people))
        model.Add(on_duty <= rules["prefer_duty"] - 1).OnlyEnforceIf(flag)
        model.Add(on_duty >= rules["prefer_duty"]).OnlyEnforceIf(flag.Not())
        understaffed.append(flag)

    # Every person-day spent at base beyond the required head-count is time
    # somebody could have been at home instead. Minimising this is what
    # actually pushes free time up; without it the solver is happy to park
    # people at base for no gain.
    total_duty = sum(1 - x[p][d] for p in range(people) for d in range(days))
    home_time = model.NewIntVar(0, people * days, "")
    model.Add(home_time == total_duty - rules["min_duty"] * days)

    # Time off is compared as a PERCENTAGE of each person's own active days.
    # Someone greyed out until 05/04 has 60 days to play with, not 81, so
    # matching them against a full window on raw day counts would hand them far
    # more leave than everyone else. Nobody is exempt from this comparison.
    rates = []
    for person in range(people):
        active = roster.active_days(person)
        rate = model.NewIntVar(0, 100, "")
        model.Add(rate * active <= vacation_days[person] * 100)
        model.Add(rate * active >= vacation_days[person] * 100 - active + 1)
        rates.append(rate)

    # Every holiday falls before the late arrivals join, so they have none to
    # share out; comparing them there would only drag the spread apart.
    return {
        "overstaffed": home_time,
        "duty_ratio": sum(ratio_gap),
        "vacation_balance": _spread(model, rates, 100),
        "holiday_balance": _spread(model, [holiday_duty[p] for p in shared], days),
        "mixing": worst_overlap,
        "block_count": sum(sum(row) for row in departures),
        "understaffed": sum(understaffed),
    }


def _spread(model, values: list, upper: int):
    """max(values) - min(values), as a fresh integer variable."""
    highest, lowest = model.NewIntVar(0, upper, ""), model.NewIntVar(0, upper, "")
    model.AddMaxEquality(highest, values)
    model.AddMinEquality(lowest, values)
    difference = model.NewIntVar(0, upper, "")
    model.Add(difference == highest - lowest)
    return difference


# --------------------------------------------------------------------------
# 4. Solving
# --------------------------------------------------------------------------

@dataclass
class Result:
    grid: list                 # grid[person][day] -> 1 vacation / 0 duty
    status: str
    objective: float
    gaps: dict = field(default_factory=dict)


def _run(model, solver_cfg: dict, seconds: float):
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = seconds
    solver.parameters.num_search_workers = solver_cfg["workers"]
    solver.parameters.random_seed = solver_cfg["seed"]
    return solver, solver.Solve(model)


def solve(roster: Roster, cfg: dict, variant: str) -> Result | None:
    """Build, solve and self-check one variant. Returns None when infeasible.

    mixing_mode picks the strategy:
      "daily"     - one pass with the full pairwise term (slowest, best pairing)
      "off"       - one pass without it (fastest, proves optimality in seconds)
      "two_phase" - pass 1 without it to nail head-count, rule-bends and home
                    time to proven optimality; pass 2 then improves pairing
                    with those results pinned and pass 1 as a warm start.
    """
    rules, weights, solver_cfg, _ = variant_settings(cfg, variant)
    mode = solver_cfg.get("mixing_mode", "daily")
    budget = solver_cfg["time_limit_seconds"]

    if mode == "two_phase":
        primary = {k: (v if k in PRIMARY_TERMS else 0) for k, v in weights.items()}
        first = build_model(roster, rules, primary, cfg, include_mixing=False)
        phase2 = solver_cfg.get("phase2_seconds", 20)
        s1, st1 = _run(first.model, solver_cfg, max(budget - phase2, 5))
        if st1 not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            return None
        hint = [[int(s1.Value(first.x[p][d])) for d in range(roster.n_days)]
                for p in range(roster.n_people)]
        bends = int(s1.Value(first.terms["short_home_blocks"])
                    + s1.Value(first.terms["long_base_blocks"]))
        spare = int(s1.Value(first.terms["overstaffed"]))

        # rule-bends and home time are already settled, so pass 2 leans hard
        # on the term pass 1 ignored
        boosted = dict(weights)
        boosted["mixing"] = weights["mixing"] * solver_cfg.get(
            "phase2_mixing_boost", 200)
        built = build_model(roster, rules, boosted, cfg, include_mixing=True)
        built.model.Add(built.terms["short_home_blocks"]
                        + built.terms["long_base_blocks"] <= bends)
        built.model.Add(built.terms["overstaffed"] <= spare)
        for p in range(roster.n_people):
            for d in range(roster.n_days):
                built.model.AddHint(built.x[p][d], hint[p][d])
        solver, status = _run(built.model, solver_cfg, phase2)
        if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            solver, status, built = s1, st1, first      # fall back on pass 1
    else:
        built = build_model(roster, rules, weights, cfg,
                            include_mixing=(mode != "off"))
        solver, status = _run(built.model, solver_cfg, budget)
        if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            return None

    grid = [[int(solver.Value(built.x[p][d])) for d in range(roster.n_days)]
            for p in range(roster.n_people)]
    validate(grid, roster, rules)          # refuse to return a broken roster

    gaps = {tag: [roster.dates[start + i].strftime("%d.%m")
                  for i, flag in enumerate(bools) if solver.Value(flag)]
            for tag, (bools, start) in built.gaps.items()}

    return Result(grid=grid, status=solver.StatusName(status),
                  objective=solver.ObjectiveValue(), gaps=gaps)


# Note: FAST FEASIBILITY CHECK for tuning rules. Drops the expensive mixing
#       term and all fairness, so it usually PROVES a bound in seconds.
def explore(roster: Roster, cfg: dict, variant: str, seconds: float = 30) -> dict:
    """Answer "is this rule set any good?" in seconds, not minutes.

    Optimises only the primary goals - coverage, rule-bends and total time at
    home - with the fairness terms and the expensive pairwise mixing term left
    out. That model is a third the size and usually proves optimality, so the
    answer comes back as a bound rather than a guess:

        explore(roster, cfg, "כ1")
        -> {'status': 'OPTIMAL', 'bends': 1, 'home_days': 479, ...}

    Use it while tuning rules; use solve() for the schedule you will ship.
    """
    rules, weights, solver_cfg, _ = variant_settings(cfg, variant)
    primary = {k: (v if k in PRIMARY_TERMS else 0) for k, v in weights.items()}
    built = build_model(roster, rules, primary, cfg, include_mixing=False)
    solver, status = _run(built.model, solver_cfg, seconds)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return {"status": solver.StatusName(status)}
    grid = [[int(solver.Value(built.x[p][d])) for d in range(roster.n_days)]
            for p in range(roster.n_people)]
    return {
        "status": solver.StatusName(status),
        "proven": status == cp_model.OPTIMAL,
        "bends": int(solver.Value(built.terms["short_home_blocks"])
                     + solver.Value(built.terms["long_base_blocks"])),
        "home_days": sum(sum(row) for row in grid),
        "grid": grid,
    }


# --------------------------------------------------------------------------
# 5. Validation - a schedule that breaks a stated rule must never ship
# --------------------------------------------------------------------------

def blocks(row: list, start: int = 0):
    """Yield (value, first_day, length) for each run of equal marks."""
    day = start
    while day < len(row):
        end = day
        while end + 1 < len(row) and row[end + 1] == row[day]:
            end += 1
        yield row[day], day, end - day + 1
        day = end + 1


# Note: THE SAFETY NET. Every hard rule in build_model() is re-checked here
#       against the finished grid. solve() calls this before returning, so a
#       rule missing from this function can ship broken schedules silently.
def validate(grid: list, roster: Roster, rules: dict) -> None:
    """Assert every hard rule. Raises AssertionError naming the first breach."""
    people, days = roster.n_people, roster.n_days

    allowance = rules.get("allow_short_days", 0)
    exempt_days = no_duty_minimum_days(roster, rules)
    relax_duty = early_relax(roster, rules)
    short = []
    for day in range(days):
        if day in exempt_days:
            continue                  # ramp-up day, no minimum applies
        floor_today = rules["min_duty"]
        if relax_duty and relax_duty[2] is not None and day <= relax_duty[0]:
            floor_today = relax_duty[2]
        on_duty = sum(1 - grid[p][day] for p in range(people))
        assert on_duty >= floor_today - (1 if allowance else 0), \
            f"only {on_duty} on duty on {roster.dates[day]:%d/%m}"
        if on_duty < floor_today:
            short.append(f"{roster.dates[day]:%d/%m}")
    assert len(short) <= allowance, \
        f"{len(short)} short days, only {allowance} allowed: {short}"

    for (person, day), value in roster.locked.items():
        assert grid[person][day] == value, \
            f"overwrote a locked mark for {roster.names[person]} on {roster.dates[day]:%d/%m}"

    for person in range(people):
        start_day = roster.active_from(person)
        end_day = roster.active_until(person)
        who = roster.names[person]
        for value, day, length in blocks(grid[person][:end_day], start_day):
            at_edge = day == start_day or day + length == end_day
            when = f"{roster.dates[day]:%d/%m}"
            if value == 1:
                total = length + (roster.prior_vacation[person] if day == 0 else 0)
                floor = rules.get("min_vacation_block_floor",
                                  rules["min_vacation_block"])
                assert total <= rules["max_vacation_block"], \
                    f"{who}: {total}-day vacation from {when}"
                # early_relax: a stay whose RETURN is on or before the
                # cutoff only has to reach min_block. Same test as the
                # model, expressed on the finished block.
                relax = early_relax(roster, rules)
                floor_here = floor
                if relax and (day + length) <= relax[0]:
                    floor_here = min(floor, relax[1])
                assert at_edge or total >= floor_here, f"{who}: {total}-day vacation from {when}"
            else:
                ceiling = rules.get("max_base_block_ceiling",
                                    rules["max_base_block"])
                assert at_edge or length <= ceiling, \
                    f"{who}: {length}-day base run from {when}"
                # A stay released on a short_base_ok date is exempt by
                # design, exactly as in _add_block_rules. Without this the
                # solver returns a legal schedule and the safety net rejects
                # it, surfacing as AssertionError instead of INFEASIBLE.
                released_early = (day + length) in short_base_ok_days(roster, rules)
                relax = early_relax(roster, rules)
                base_here = rules["min_base_block"]
                if relax and (day + length) <= relax[0]:
                    base_here = min(base_here, relax[1])
                assert at_edge or released_early or length >= base_here, f"{who}: {length}-day base run from {when}"

    for group in holiday_groups(roster, rules):
        pass                                   # groups checked together below
    groups = holiday_groups(roster, rules)
    if groups:
        for person in range(people):
            ok = any(all(grid[person][d] == 1 for d in g) for g in groups)
            assert ok, (f"{roster.names[person]} is at base for every holiday; "
                        f"one of them must be spent at home")

    for pair in rules.get("mentoring", []):
        trainee, mentor = roster.index(pair["trainee"]), roster.index(pair["mentor"])
        worked = 0
        for day in range(days):
            if grid[trainee][day]:
                continue                       # trainee at home, nothing to cover
            worked += 1
            if worked > pair["days"]:
                break
            assert not grid[mentor][day], (
                f"{pair['mentor']} is away on {roster.dates[day]:%d/%m}, "
                f"day {worked} of {pair['trainee']}'s first {pair['days']}")

    for day in no_travel_days(roster, rules):
        for person in range(people):
            assert grid[person][day] == grid[person][day - 1], \
                (f"{roster.names[person]} travels on "
                 f"{roster.dates[day]:%d/%m}, a no-travel date")

    for day in frozen_days(roster, rules):
        for person in frozen_people(roster, rules):
            assert grid[person][day] == grid[person][day - 1], \
                (f"{roster.names[person]} changes into "
                 f"{roster.dates[day]:%d/%m %A}")

    relax_dep = early_relax(roster, rules)
    for day in range(days):
        if relax_dep and day <= relax_dep[0]:
            continue                      # cap suspended while settling in
        leaving = sum(1 for p in range(people)
                      if grid[p][day] and day > roster.active_from(p)
                      and not grid[p][day - 1])
        assert leaving <= rules["max_departures_per_day"], \
            f"{leaving} people leave on {roster.dates[day]:%d/%m}"


# --------------------------------------------------------------------------
# 6. Reporting
# --------------------------------------------------------------------------

def summarize(result: Result, roster: Roster, cfg: dict,
              rules: dict = None) -> dict:
    """Headline numbers used to compare variants against each other.

    Pass the variant's merged rules, not the top-level ones: a variant that
    lowers min_vacation_block legitimately has shorter stays, and judging it
    against the default would report every one of them as a violation.
    """
    rules = rules or cfg["rules"]
    grid, people, days = result.grid, roster.n_people, roster.n_days
    exempt = {roster.index(name) for name in cfg["equality_exempt"]}

    on_duty = [sum(1 - grid[p][d] for p in range(people)) for d in range(days)]

    # a block starting on day 0 continues one that began before the window,
    # so report its true length the same way validate() measures it
    vacation_lengths, base_lengths = [], []
    for person in range(people):
        end = roster.active_until(person)
        for value, day, length in blocks(grid[person][:end],
                                         roster.active_from(person)):
            if value == 1:
                carried = roster.prior_vacation[person] if day == 0 else 0
                vacation_lengths.append(length + carried)
            else:
                base_lengths.append(length)

    home_target = rules["min_vacation_block"]
    base_target = rules["max_base_block"]
    below_target, over_target = [], []
    for person in range(people):
        end = roster.active_until(person)
        for value, day, length in blocks(grid[person][:end],
                                         roster.active_from(person)):
            at_edge = day + length == end
            if at_edge:
                continue
            label = f"{roster.names[person]} {roster.dates[day]:%d/%m}"
            if value == 1:
                total = length + (roster.prior_vacation[person] if day == 0 else 0)
                if total < home_target:
                    below_target.append(f"{label}({total})")
            elif length > base_target:
                over_target.append(f"{label}({length})")

    vacation, rates = [], []
    for person in range(people):
        start, end = roster.active_from(person), roster.active_until(person)
        taken = sum(grid[person][start:end])
        vacation.append(taken)
        rates.append(round(100 * taken / (end - start)))
    holiday = [sum(1 for d in range(days) if roster.is_holiday[d] and not grid[p][d])
               for p in range(people) if p not in exempt]
    worst_overlap = max(sum(1 for d in range(days) if grid[i][d] and grid[j][d])
                        for i, j in itertools.combinations(range(people), 2))

    return {
        "status": result.status,
        # A day only counts as short against the floor that actually applied
        # to it: early_relax runs a thinner base until its cutoff, so those
        # days are the rule, not a breach of it.
        "short_days": [f"{roster.dates[d]:%d/%m}" for d in range(days)
                       if on_duty[d] < _duty_floor_on(roster, rules, d)
                       and d not in no_duty_minimum_days(roster, rules)],
        "home_target": home_target,
        "base_target": base_target,
        "short_home": below_target,
        "long_base": over_target,
        "on_duty": (min(on_duty), max(on_duty)),
        "vacation_block": (min(vacation_lengths), max(vacation_lengths)),
        "base_block": (min(base_lengths), max(base_lengths)),
        "gaps": {tag: len(days_) for tag, days_ in result.gaps.items()},
        "vacation_days": (min(vacation), max(vacation)),
        "vacation_pct": (min(rates), max(rates)),
        "holiday_duty": (min(holiday), max(holiday)),
        "worst_pair_overlap": worst_overlap,
    }


def format_summary(name: str, summary: dict) -> str:
    """One aligned line per variant, for eyeballing a batch of runs."""
    if "on_duty" not in summary:
        return f"{name:<6}{summary['status']}"

    def span(key: str) -> str:
        low, high = summary[key]
        return f"{low}-{high}"

    gaps = " ".join(f"{tag}={count}" for tag, count in summary["gaps"].items())
    if summary.get("short_days"):
        gaps += "  SHORTDAY:" + ",".join(summary["short_days"])
    gaps += (f"  under{summary['home_target']}={len(summary.get('short_home', []))}"
             f"  over{summary['base_target']}={len(summary.get('long_base', []))}")
    return (f"{name:<6}{summary['status']:<10}"
            f"duty {span('on_duty'):<6}home {span('vacation_block'):<6}"
            f"base {span('base_block'):<6}vac{span('vacation_pct'):>6}% "
            f"hol {span('holiday_duty'):<6}pair {summary['worst_pair_overlap']:<4}{gaps}")


def person_schedule(result: Result, roster: Roster, person: int) -> str:
    """Readable vacation blocks for one person, e.g. '14.09-18.09(5) ...'."""
    spans = [f"{roster.dates[day]:%d.%m}-{roster.dates[day + length - 1]:%d.%m}({length})"
             for value, day, length in blocks(result.grid[person],
                                              roster.active_from(person))
             if value == 1]
    return f"{roster.names[person]:<16}" + " ".join(spans)


# --------------------------------------------------------------------------
# 7. Writing the result back to a copy of the workbook
# --------------------------------------------------------------------------

# Note: THE ONLY FUNCTION THAT WRITES EXCEL. Greyed cells are skipped so the
#       baseline's "not in the unit" marking survives untouched.
def write_workbook(result: Result, roster: Roster, cfg: dict, variant: str) -> Path:
    """Copy the source workbook and fill in this variant's X/V grid."""
    workbook_cfg, marks = cfg["workbook"], cfg["marks"]
    label = cfg["variants"][variant]["label"]
    out_dir = project_path(workbook_cfg["output_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    destination = out_dir / workbook_cfg["output_pattern"].format(label=label)

    # If the target is open in Excel it is locked; fall back to a timestamped
    # name rather than losing the whole batch to one held file.
    source = project_path(workbook_cfg["input"])
    try:
        shutil.copyfile(source, destination)
    except PermissionError:
        stamped = f"{destination.stem} ({datetime.now():%H%M%S}){destination.suffix}"
        destination = destination.with_name(stamped)
        shutil.copyfile(source, destination)
        print(f"    (original was locked - wrote {destination.name})", flush=True)

    book = openpyxl.load_workbook(destination)
    sheet = book[workbook_cfg["sheet"]]
    absent = marks.get("absent_fill")
    for person, row in enumerate(roster.rows):
        for day in range(roster.n_days):
            cell = sheet.cell(row=row, column=roster.first_col + day)
            # A greyed-out cell already says "not in the unit yet". Writing an
            # X over it would relabel it as leave the person took, so the cell
            # is left exactly as the baseline had it.
            fill = cell.fill
            if (absent and fill.patternType == "solid"
                    and getattr(fill.fgColor, "rgb", None) == absent):
                continue
            cell.value = (marks["vacation"] if result.grid[person][day]
                          else marks["duty"])

    # mirrored rows: the inverse of whoever they follow. Greyed days and days
    # already anchored in the baseline are left exactly as they are.
    for mirror in roster.mirrors:
        for day in range(roster.n_days):
            if day in mirror["grey"] or day in mirror["locked"]:
                continue
            opposite = 0 if result.grid[mirror["mirrors"]][day] else 1
            sheet.cell(row=mirror["row"], column=roster.first_col + day).value = (
                marks["vacation"] if opposite else marks["duty"])

    book.save(destination)
    return destination


# --------------------------------------------------------------------------
# 8. Driver
# --------------------------------------------------------------------------

def run(variant: str, cfg: dict = None, roster: Roster = None,
        write: bool = True) -> dict:
    """Solve one variant end to end and return its summary."""
    cfg = cfg or load_config()
    roster = roster if roster is not None else read_roster(cfg)

    result = solve(roster, cfg, variant)
    if result is None:
        return {"variant": variant, "status": "INFEASIBLE"}

    rules, _, _, _ = variant_settings(cfg, variant)
    summary = summarize(result, roster, cfg, rules)
    summary["variant"] = variant
    if write:
        summary["file"] = str(write_workbook(result, roster, cfg, variant))
    return summary


def log_path(cfg: dict, name: str) -> Path:
    """A timestamped file under the project's log folder."""
    folder = project_path(cfg["workbook"]["log_dir"])
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{datetime.now():%Y%m%d-%H%M%S}-{name}"


def main(variants: list = None) -> None:
    """Solve each variant, print one line each, and tee the run to logs/."""
    cfg = load_config()
    roster = read_roster(cfg)
    chosen = variants or list(cfg["variants"])
    destination = log_path(cfg, "run.log")

    with open(destination, "w", encoding="utf-8") as log:
        header = (f"{datetime.now():%Y-%m-%d %H:%M}  "
                  f"{roster.n_people} people, {roster.n_days} days "
                  f"({roster.dates[0]:%d/%m} - {roster.dates[-1]:%d/%m})")
        for line in (header, "-" * len(header)):
            print(line, flush=True)
            log.write(line + "\n")

        for variant in chosen:
            try:
                line = format_summary(variant, run(variant, cfg, roster))
            except AssertionError as broken:      # validator refused the schedule
                line = f"{variant:<6}REJECTED: {broken}"
            print(line, flush=True)
            log.write(line + "\n")
            log.flush()

    print(f"\nlog: {destination}")


if __name__ == "__main__":
    import sys
    main(sys.argv[1:] or None)
