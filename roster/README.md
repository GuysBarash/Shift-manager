# Roster — סבב בית solver for the מכלול duty gantt

Two passes: **phase 1** (`roster.py`) schedules the 13 סמב"צ/אש/מודיעין
people plus אהרון ציזלינג; **phase 2** (`officers.py`) adds the officers on top
without altering anything phase 1 decided. See **The two phases** below.

Builds a home-rotation schedule for the 12 people in the **מכלול כללי חדש** tab:
who is at base (**V**) and who is at home (**X**), for every day from
**14/03/2026 to 03/06/2026** (81 days).

The project is self-contained. Everything it reads, writes and logs lives in
this folder, and every path is relative to it — copy or move the whole directory
and it still runs.

---

## Folder layout

```
Roster/
├── README.md              this file
│
│   PHASE 1 — the 13 + אהרון ציזלינג           (sheet rows 13, 18-31)
├── roster.py              the logic, in 8 numbered sections
├── structure.json         how the spreadsheet is built (rarely touched)
├── roster.json            people, restrictions, rules (edit this one)
├── sync_from_excel.py     re-import locked marks from the workbook
│
│   PHASE 2 — the officers                  (sheet rows 6-12, 14-17)
├── officers.py            reads a phase-1 output, adds the officers
├── officers.json          roles, rotation, weights
│
├── input/
│   └── baseline.xlsx      the source workbook — never modified
├── output/                one .xlsx per solved variant
└── logs/                  timestamped run logs
```

`input/baseline.xlsx` is **never modified**. Each run copies it and fills in the
grid.

---

## Quick start

```bash
python roster.py            # solve every variant
python roster.py ד2         # solve just one
```

Each run prints a line per variant, writes an `.xlsx` into `output/`, and tees
the run into `logs/YYYYMMDD-HHMMSS-run.log`.

Reading a result line:

```
ד2  FEASIBLE  duty 6-7  home 5-7  base 3-9  vac 39-40  hol 5-8  pair 24  intel=0 fire=0
```

| Field | Meaning |
| --- | --- |
| `duty` | people on duty per day, min–max |
| `home` | length of a stay at home, min–max days |
| `base` | length of a stretch at base, min–max days |
| `vac` | total vacation days per person, min–max (the equality target) |
| `hol` | holiday days spent on duty per person, min–max |
| `pair` | days the most-paired two people were home together (lower = better mixing) |
| `intel` / `fire` | days with **no** cover from that pair — must be `0` |
| `under5` / `over9` | how many times a soft target was bent |

### What a cell can say

| Cell | Meaning |
| --- | --- |
| `V` | on duty, at base |
| `X` | at home — counts as time off this person received |
| **greyed** | **not in the unit at all** — away for cover, but *not* time off, and never overwritten |

Grey is set by `marks.absent_fill` in `structure.json` (currently `FFB7B7B7`).
It is how the sheet says "has not joined yet". The solver treats those days as
unavailable, does not count them as leave the person was given, and writes the
cells back exactly as it found them — turning grey into `X` would relabel
"had not joined" as "took leave".

---

## The two config files

The config is split so the half you actually edit stays small.

### `structure.json` — how the spreadsheet is built

Mechanical facts about the workbook and the solver. **No person is named here.**
You only touch this if the sheet's shape changes.

| Block | What it controls |
| --- | --- |
| `workbook` | input file, sheet name, output/log folders, output filename |
| `layout` | date/holiday rows, column letters, the window (`N`→`CP`), holiday ranges, which sheet rows hold the people |
| `marks` | which letters mean vacation and duty (`X` / `V`) |
| `weights` | objective priorities |
| `solver` | time limit, worker threads, random seed |

### `roster.json` — people, restrictions and rules

The half you change day to day.

```json
{
  "people": [
    { "row": 24, "role": "סמב\"צ", "name": "סמבצ ה",
      "restrictions": [
        { "mark": "vacation", "from": "11/03", "to": "13/03" },
        { "mark": "vacation", "from": "11/04", "to": "16/04" }
      ] }
  ],
  "coverage_pairs":   { "intel": { ... }, "fire": { ... } },
  "late_arrival":     ["אש א"],
  "equality_exempt":  ["אש א"],
  "rules":            { "min_duty": 6, ... },
  "variants":         { "ד1": { ... } }
}
```

- **`people[].restrictions`** are the days that person is pinned to. `mark` is
  `vacation` or `duty`; dates are `dd/mm` inclusive. Everything not listed is
  free for the solver to decide.
- **`coverage_pairs`** — at least one member of each pair must be on duty.
  `applies` is `always`, or `from_arrival_of` a named member.
- **`late_arrival`** — a leading locked vacation means "not in the unit yet",
  so those days are not counted as their vacation.
- **`equality_exempt`** — left out of the vacation/holiday equality targets.
- **`rules`** and **`variants`** — see below.

Keys beginning with `_` are documentation and are ignored.

### Changing someone's restrictions

Edit `roster.json` and re-run. To add a week at home:

```json
{ "mark": "vacation", "from": "05/05", "to": "11/05" }
```

You do **not** need to open Excel. If you would rather mark it in the workbook,
do that and then re-import:

```bash
python sync_from_excel.py           # rewrite roster.json from the workbook
python sync_from_excel.py --check   # show differences, change nothing
```

`--check` is the safe way to confirm the JSON and the workbook still agree.

---

## The rules

The current settings. Section **Adding and removing restrictions** below explains
how to change each one.

**The window opens with a settling-in period.** Several rules are looser up to
and including **27/03** and tighten after it — see *8. The settling-in window*
below. The table gives both halves.

Never crossed — a schedule breaking any of these is rejected before it is written:

| | through 27/03 | after 27/03 |
| --- | --- | --- |
| people on duty | **5** | **6** |
| stay at home | **3**–7 days | **3**–7 days, target 5 |
| stretch at base | **3**–12 days | **4**–12 days |
| people leaving the same day | **no limit** | **3** |

- **14/03 has no duty minimum at all** — the whole unit is anchored home the day
  before everyone arrives, so no minimum could be met. Listed in
  `no_duty_minimum_dates`.
- **At least one intel officer** on duty (מודיעין א / מודיעין ב), always.
- **At least one fire officer** on duty (אש א / אש ב), **from 05/04**,
  the day חיים joins. Before that גלילי is the only one present, so the rule
  cannot apply.
- **Nobody is at base for both holidays** — everyone is home for the whole of
  Kippur (20+21/03) **or** the whole of Sukkot eve (25+26/03). See *9*.
- **No travel on 21/03** (Yom Kippur), no exemptions.
- **No Friday→Saturday switch**, except סמבצ ב and סמבצ ו.
- **סמבצ ז's first 7 days at base are covered by סמבצ ח.**
- **Locked days are reproduced exactly.**

Bent only when unavoidable, counted, and reported as `under5=N over9=N`:

- a stay at home should reach **5 days** (hard floor 3)
- a stretch at base should stay within **9 days** (hard ceiling 12)

Optimised, in descending priority (`weights` in `structure.json`):

1. coverage gaps · 2. rule-bends · 3. total time at home · 4. each person near a
50/50 split · 5. equal vacation days · 6. equal holiday-duty days · 7. mixing ·
8. fewer, longer blocks.

### Adding a variant

```json
"ו1": {
  "label": "מקבץ ו1 - ניסוי",
  "rules":  { "min_vacation_block": 5, "max_base_block": 8 },
  "solver": { "seed": 21 }
}
```

Anything omitted falls back to the top-level `rules` / `weights` / `solver`.
Then `python roster.py ו1`.

**`no_travel_dates` is the one exception: it is a union, not an override.** A
variant may add a no-travel date, never remove one. This is deliberate — 22
variants written before the rule existed carried `"no_travel_dates": []`, which
silently disabled Yom Kippur and let people move across 20→21/03 in every batch
built from them.

---

## Using it from a notebook

Each step is an independent, side-effect-free call:

```python
from roster import *

cfg     = load_config()               # merges structure.json + roster.json
roster  = read_roster(cfg)            # calendar from Excel, people from JSON
result  = solve(roster, cfg, "ד2")    # builds, solves and self-checks
summary = summarize(result, roster, cfg)
path    = write_workbook(result, roster, cfg, "ד2")

for p in range(roster.n_people):
    print(person_schedule(result, roster, p))
```

`Roster` and `Result` are dataclasses — inspect `roster.locked`,
`roster.arrival`, `result.grid` directly. In `result.grid`, `grid[person][day]`
is `1` for home and `0` for base.

To try a rule without editing a file:

```python
cfg["rules"]["min_duty"] = 7
result = solve(roster, cfg, "ד2")     # returns None if that is infeasible
```

---

## How the code is organised

| § | Functions | Role |
| --- | --- | --- |
| 1 | `load_config`, `project_path`, `variant_settings` | config and path handling |
| 2 | `read_roster`, `coverage_windows` | calendar from Excel, people from JSON |
| 3 | `build_model` + helpers | hard constraints, then fairness terms |
| 4 | `solve` | solve and self-check |
| 5 | `validate`, `blocks` | assert every rule, naming the first breach |
| 6 | `summarize`, `format_summary`, `person_schedule` | reporting |
| 7 | `write_workbook` | copy the baseline, fill the grid |
| 8 | `run`, `main`, `log_path` | drivers |

`validate()` runs **inside** `solve()`, so a schedule that breaks a stated rule
can never be returned or written — it raises `AssertionError` naming the person
and date. This exists because an earlier version silently produced
rule-breaking rosters that looked plausible in a summary table.

---

## Requirements

```bash
pip install ortools openpyxl
```

Python 3.11+. Excel itself is not needed to solve or write; output opens with
the sheet's conditional formatting intact (`V` green, `X` red).

Formula cells keep the values Excel last cached. To refresh the sheet's own
counters (`ימי חג`, `ימים בבית`, `ימים בבסיס`), open the file once and save, or
press `Ctrl+Alt+F9`.

---

# The two phases

The roster is built in two passes. They are deliberately separate: the second
never changes anything the first decided.

```
   input/baseline.xlsx
            |
            |  roster.py          PHASE 1 - the 13 + אהרון ציזלינג
            |                     rows 13, 18-31
            v
   output/<phase-1 file>.xlsx
            |
            |  officers.py        PHASE 2 - the officers
            |                     rows 6-12, 14-17
            v
   output/קצינים - שלב 2.xlsx     the complete gantt
```

| | Phase 1 | Phase 2 |
| --- | --- | --- |
| Code | `roster.py` | `officers.py` |
| Config | `structure.json` + `roster.json` | `officers.json` |
| Sheet rows | 13, 18–31 | 6–12, 14–17 |
| Input | `input/baseline.xlsx` | a phase-1 **output** |
| Run | `python roster.py נ1` | `python officers.py` |

**Phase 2 cannot touch phase 1.** `officers.json` lists every phase-1 row under
`protect_rows`; phase 2 snapshots those rows before writing and **asserts they
come out identical**. If a future change ever bled across, the run fails rather
than quietly overwriting a schedule you already approved.

To build on a different phase-1 result, point `officers.json`'s `input` at it.

## Phase 2 — the officers

Three roles, each needing a number of people on duty:

| Role | Members | On duty |
| --- | --- | --- |
| פיקוד | פיקוד א, פיקוד ב | 1 |
| קמב"צ | קמבצ א, קמבצ ב, קמבצ ג, קמבצ ד, קמבצ ה | 2 |
| קמן | קמן א, קמן ב, קמן ג, קמן ד | 2 |

### The rotation

Every officer works **7 days on, 7 days off**. The only choice is where the
cycle starts, so each officer gets one of 14 phases and the solver picks it.

**Pairs rotate together.** אלישר+ברנשטיין share a phase, שטרית+קפלן share a phase.

### Anchors, exceptions, and why days go uncovered

Locked `X`/`V` days are **hard** — honoured exactly, never moved. When an
anchor cannot sit inside any 7-on/7-off cycle, that day becomes an
**exception**: the officer is away on a day their rotation says they should be
working.

Two rules make this honest rather than convenient:

- **Nobody is called in on a day off.** A deviation may only ever *add*
  absence, never remove it — the drive is too long to come back for one day.
  This is a hard constraint.
- **A split pair loses only the anchored person.** If שטרית is anchored away,
  קפלן stays on duty. One קמן, not none.

Together these mean some days simply cannot be covered, so **coverage is a
target, not a guarantee**. Shortfalls are minimised, then listed by date:

```
understaffed days   : 2   by role: {'פיקוד': 1, 'קמבצ': 0, 'קמן': 1}

UNDERSTAFFED DAYS:
   22/04  פיקוד      0/1 present  (nobody)
   06/05  קמן        1/2 present  (קמן א)
```

Both are unavoidable, and provably so. רואי's four anchors span 9 residues
mod 14 and שטרית+קפלן's span 8; a week off covers 7. At least one anchor in
each set must fall in a working week. The solver reports `OPTIMAL`, so no
arrangement does better — to remove them you would have to move an anchor.

### Reading the rotation table

```
קמבצ ה   קמבצ  home=22/43  20.09-20.09(1) 28.09-04.10(7) ...
                              [not in unit: 14.09-19.09 02.11-03.12]
```

`home=22/43` is days at home out of days **actually in the unit**. Greyed days
are shown separately and never counted as leave — ניר is greyed at *both* ends,
so he leaves on 02/05.

### Changing the officer rules

`officers.json`:

```json
"roles": {
  "קמן": { "members": ["קמן א", "קמן ב", "קמן ג", "קמן ד"],
           "required": 2,
           "pairs": [["קמן ד", "קמן ג"],
                     ["קמן ב", "קמן א"]] }
},
"cycle_days": 14, "off_days": 7,
"weights": { "understaffed": 10000, "pair_split": 500, "exception": 100 }
```

- **`required`** — how many of that role must be on duty.
- **`pairs`** — people who share a rotation phase. Omit for roles without pairs.
- **`cycle_days` / `off_days`** — `14`/`7` is week-on/week-off. `10`/`3` would
  be ten-day cycles with three days off.
- **`weights`** — the order things are traded off. Understaffing hurts most,
  then splitting a pair, then breaking somebody's rotation.

---

## Adding and removing restrictions

Every restriction lives in `roster.json`. Edit it, save, re-run — no code
changes. This section is the reference for each kind.

After any edit, sanity-check it:

```bash
python roster.py מ1        # solve; a broken rule is rejected, not written
```

If a rule set has no solution you get `INFEASIBLE`, which means the rules
contradict each other rather than that the solver gave up.

### 1. Pin a person to specific days

Under that person in `people[]`. `mark` is `vacation` or `duty`, dates are
`dd/mm` and inclusive:

```json
{ "row": 24, "name": "סמבצ ה",
  "restrictions": [
    { "mark": "vacation", "from": "11/04", "to": "16/04" },
    { "mark": "duty",     "from": "20/03", "to": "21/03" }
  ] }
```

**To remove:** delete the entry. Anything not listed is the solver's choice.

### 2. Pairs where one must always be on duty

```json
"coverage_pairs": {
  "intel": { "members": ["מודיעין א", "מודיעין ב"], "applies": "always" },
  "fire":  { "members": ["אש א", "אש ב"],
             "applies": "from_arrival_of", "arrival_member": "אש א" }
}
```

`applies` is `always`, or `from_arrival_of` — the rule only starts once that
member joins. **To add a pair,** add another named block. **To remove,** delete
the block.

### 3. Block lengths and head-count

```json
"rules": {
  "min_duty": 6,
  "min_base_block": 4,  "max_base_block": 9,  "max_base_block_ceiling": 12,
  "min_vacation_block": 5, "min_vacation_block_floor": 3,
  "max_vacation_block": 7,
  "max_departures_per_day": 3
}
```

These are the values **after the settling-in cutoff**. Until then `early_relax`
overrides `min_duty`, both block minimums, and the departure cap — see *8*.

Note the pairs. `max_base_block` is a **target** the solver bends only when it
must; `max_base_block_ceiling` is a **hard** limit never crossed. Same for
`min_vacation_block` (target) and `min_vacation_block_floor` (hard). Every bend
is counted and reported as `under5=N over9=N`.

**To make a target absolute,** set it equal to its hard bound —
`"max_base_block_ceiling": 9` forces base stretches to 9 or fewer, or reports
`INFEASIBLE` if that is impossible.

### 4. No switching on a given weekday

```json
"rules": {
  "no_change_on":     ["Saturday"],
  "no_change_exempt": ["סמבצ ב", "סמבצ ו"]
}
```

Nobody may swap between Friday and Saturday, **except** the exempt names. Full
weekday names, and more than one may be listed. **To drop the rule entirely,**
set `"no_change_on": []`.

### 5. Mentoring — a new person supervised on their first days

```json
"rules": {
  "mentoring": [
    { "trainee": "סמבצ א", "mentor": "סמבצ ד", "days": 5 }
  ]
}
```

For the trainee's **first `days` days at base**, the mentor is at base too.

The count is over days **actually worked**, not calendar days — if the trainee
goes home in between, the allowance is not used up. In the current solution
that means 14/03, 15/03, 20/03, 21/03 and 22/03: five worked days spanning nine
calendar days, because the trainee was home 16–19/03.

**To add another pairing,** append a second entry — the list takes any number,
and one person can mentor several people. **To remove,** delete the entry or set
`"mentoring": []`.

### 6. A row that is the exact inverse of someone else

```json
"inverse_pairs": [
  { "person": "אהרון ציזלינג", "mirrors": "אש ב", "enabled": true }
]
```

ציזלינג's row is filled in as the exact opposite of גלילי's: at base whenever גלילי
is at home, and vice versa. He takes **no part in the optimisation** — no
head-count, no fairness weight, no priorities of his own.

Two things this does *not* do:

- **Days he is already locked to are never overwritten.** They act as anchors
  pointing the other way — ציזלינג locked `X` on 18/03 means גלילי is forced to `V`
  that day.
- **Greyed days stay grey.**

If an anchor of his demands something the mirrored person is already locked to
contradict, the run prints a `COLLISION` line naming the date and both marks,
keeps the baseline, and carries on:

```
COLLISION 18/03: אהרון ציזלינג is locked X, which needs אש ב to be V,
but they are locked X. Baseline kept, inverse not applied that day.
```

**To switch it off,** set `"enabled": false`. **To add another,** append an entry.

### 7. People the equality targets ignore

```json
"late_arrival":    ["אש א"],
"equality_exempt": ["אש א"]
```

`late_arrival` — a leading run of greyed days means "not in the unit yet", so
those days are not counted as time off they received, and everything about them
is measured from their real first day.

`equality_exempt` — left out of **holiday-duty** balancing only. Every holiday
in this window falls 20/03–04/04, before the late arrivals join, so they have no
holiday duty to share and comparing them would only pull the spread apart.

**Time off needs no exemption**, because it is compared as a **percentage of
each person's own active days**:

| | days | % |
| --- | --- | --- |
| סמבצ א (joins 05/04) | 29/60 | 48% |
| סמבצ ב | 40/81 | 49% |
| סמבצ ז | 44/81 | 54% |

On raw counts "29 versus 44" looks wildly unfair; proportionally everyone sits
in the same band. This matters in both directions — comparing raw days would
have pushed the late arrivals towards ~40 days out of 60, i.e. **67% at home**,
far more leave than anyone else. The `vac` column in a result line is therefore
a percentage, not a day count.

### 8. The settling-in window — looser rules until a cutoff

```json
"rules": {
  "early_relax": { "until": "27/03", "min_block": 3, "min_duty": 5 },
  "min_duty": 6,
  "min_base_block": 4,
  "max_departures_per_day": 3
}
```

While the unit is settling in, three things are relaxed up to and including
`until`, then snap back to the normal values:

| | inside the window | after it |
| --- | --- | --- |
| shortest block, **either direction** | `min_block` (3) | `min_base_block` / `min_vacation_block` |
| people on duty | `min_duty` inside the block (5) | top-level `min_duty` (6) |
| departures per day | **uncapped** | `max_departures_per_day` (3) |

**The test is on the transition, not the block start.** A stay at base whose
**departure** falls on or before 27/03 may be 3 days; a stay at home whose
**return** falls on or before 27/03 may be 3 days. A block straddling the cutoff
is held to the full length — that is deliberate, so the relaxation cannot be
used to shorten the first block of October.

A short block inside the window is **not a bend**. The rule does not apply to
it, so it never appears in `under5=N` and never costs anything in the
objective. Only blocks after the cutoff are counted.

Why the departure cap is suspended: the window opens with the whole unit
anchored to base together. At 2–3 departures a day that crowd cannot get home
before the holidays, and every rule downstream — the holiday rule especially —
becomes impossible. The cap exists to stop "capsules" forming over months, which
is not a risk in the first fortnight.

**To drop the whole thing,** remove the `early_relax` key. Every rule then
applies uniformly from day one.

### 9. Everyone home for at least one holiday

```json
"rules": {
  "holiday_exclusive": [
    ["20/03", "21/03"],
    ["25/03", "26/03"]
  ]
}
```

Each inner list is one holiday, given as **every day it covers**. Nobody may be
at base for all of them: each person must be home for at least one **complete**
group. Being home for two days of Kippur and one of Sukkot does not count — it
is whole holidays or nothing.

Greyed people satisfy it for free, since they are not in the unit at all.

Add a third holiday by adding a third list. **To drop the rule,** set it to
`[]`.

**This rule is expensive.** With 11 available people it needs roughly half of
them home on each holiday, which collides with `min_duty` and with
`max_departures_per_day` — people have to be *able to get home* in the days
before. At `min_duty: 5` it needs at least **3 departures a day**; at 2 it is
impossible. If it reports `INFEASIBLE`, that pair of numbers is the first place
to look.

### 10. Days with no duty minimum

```json
"rules": { "no_duty_minimum_dates": ["14/03"] }
```

The head-count floor does not apply on these dates. Used for a window that opens
the day **before** everyone arrives: on 14/03 all 11 available people are
anchored home, so on-duty is 0 and no minimum can be met.

Without it the model is contradictory on day one and simply reports
`INFEASIBLE`, with nothing to say which day was impossible.

These days are also skipped by the **coverage** counters, because "both intel
away" on a day when nobody at all is on duty is the anchor speaking, not a gap
the solver chose.

There is also `short_base_ok_dates`, a list of exact dates people may go home on
however short their stay at base was. `early_relax` supersedes it for the
opening period; it is still there for a one-off release date later in the
window.

### 11. Dates nobody may travel on

```json
"rules": { "no_travel_dates": ["21/03"] }
```

Nobody arrives or leaves on these dates — **no exemptions**, not even the people
listed in `no_change_exempt`.

The constraint is on the transition **into** the day, so listing `21/03` pins
21/03 to whatever 20/03 was: both `X` or both `V`, never one of each. That is
what makes ערב פסח and פסח a single unit. To cover a longer holiday,
list every day of it except the first.

Unlike every other rule, a variant cannot switch this off — see *Adding a
variant* above.

### Trying a change without committing to it

`explore()` answers "is this even possible, and what is the ceiling?" in about
15 seconds, with a proof rather than a guess:

```python
from roster import *
cfg = load_config()
cfg["rules"]["min_base_block"] = 5          # try a stricter rule
roster = read_roster(cfg)
explore(roster, cfg, "מ1")
# {'status': 'OPTIMAL', 'proven': True, 'bends': 1, 'home_days': 479}
```

`status: INFEASIBLE` means the rules contradict each other. `proven: True`
means the numbers are a hard bound, not merely the best found so far.

### Keeping old results reproducible

Variants inherit the top-level `rules`, so changing a default silently changes
what every old variant means. Each family is therefore pinned to the rules it
was actually solved under:

```json
"כ3": { "label": "...", "rules": { "no_change_exempt": [], "mentoring": [] } }
```

When you add a new rule, pin it to its old value on the existing variants so
their results still reproduce.

---

## Performance

Measured, not guessed. All figures from this workbook (12 people, 81 days).

### Where the time goes

| | |
| --- | --- |
| Reading the workbook + building the model | **0.41 s** |
| Solving | 45–260 s |

Python is under 1% of a run — the work happens inside CP-SAT's C++ search.
**numpy and pandas cannot help here**, and vectorising the reporting code would
be optimising a rounding error.

**scipy.optimize.milp (HiGHS) was considered and rejected.** The problem is a
MILP and HiGHS could express it, but every reified constraint
(`AddBoolOr`, `OnlyEnforceIf`, implications) would need hand-linearising into
big-M form, and CP-SAT's presolve and clause learning are much stronger on this
shape. It would be more code and slower.

### The real bottleneck: the mixing term

"Nobody should keep sharing their time off with the same person" needs one
boolean per person-pair per day — 66 x 81 = 5,346 of them:

| | variables | constraints | solve | result |
| --- | --- | --- | --- | --- |
| with mixing | 10,231 | 35,106 | 90 s, never proved | pairing 26 |
| without | 4,818 | 19,001 | **9 s, proved optimal** | pairing 30 |

It is **half the model**, and it only affects the pairing figure — head-count,
rule-bends and total home time come out identical either way.

### Two things that actually help

**1. A smaller budget.** Quality plateaus at about 45 s:

| budget | home | bends | pairing | vacation spread |
| --- | --- | --- | --- | --- |
| 45 s | 478 | 1 | 27 | 38–40 |
| 90 s | 478 | 1 | 26 | 38–40 |
| 150 s | 478 | 1 | 28 | 39–39 |

Past 45 s the numbers wander rather than improve. The default is now **60 s**,
down from 260 s, for the same quality.

**2. `explore()` for tuning rules.** Optimises only coverage, rule-bends and
home time, with mixing and fairness left out — a third the model, and it
usually *proves* optimality:

```python
explore(roster, cfg, "כ1")
# {'status': 'OPTIMAL', 'proven': True, 'bends': 1, 'home_days': 479}
```

About **13 s for a proven bound**, instead of 260 s for an unproven guess. This
is the right tool for "is this rule set feasible, and what is the ceiling?"

### What did not work

**Two-phase solving was implemented, measured and rejected.** The idea was to
settle the primary goals fast without mixing, then polish pairing with them
pinned. It is faster, but pinning pass 1 traps pass 2 in a bad region and the
fairness terms suffer badly — vacation spread degraded from 38–40 to 35–42.
The code path survives as `mixing_mode: "two_phase"`, documented as worse.

---

## Notes and limitations

- Runs report `FEASIBLE`, not `OPTIMAL` — the solver returns the best schedule
  found inside `solver.time_limit_seconds` (default 260s per variant). Raising
  it may improve fairness slightly; it cannot change any hard rule.
- The seed matters. Two variants with identical rules and different seeds give
  genuinely different rosters of comparable quality.
- Only the people listed in `roster.json` are scheduled. Sheet rows 6–18, 23 and
  32 are left untouched, so the sheet's own `סה"כ` totals under-count.
- **Holiday balance is the weakest metric** under the min-6 rule (spread of
  about 2–3 days). It was 1 day under the older min-4 rule; requiring more
  people on duty leaves fewer ways to share the holidays out.
- `roster.json` is the source of truth for restrictions. If you edit the
  workbook directly, run `sync_from_excel.py` or the two will drift apart —
  `--check` tells you if they have.
