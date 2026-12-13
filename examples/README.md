# Examples

Fictional data so anyone can run the planner with **no real roster**.

- **`roster-passover-filled.xlsx`** — fictional people (all historic Israeli
  politicians), 15 of them on a home rotation across a fictional Passover window,
  in the sheet the app reads (`מכלול כללי חדש`: a `תאריך` row of dates,
  `V` = at base). The planner and `supabase/seed.sql` use this one.
- **`roster-passover.xlsx`** — the same sheet with the grid mostly empty, as a
  template for a new roster.

Run the planner on it:

```bash
node scripts/simulate-shifts.ts            # uses this file by default
```

Point at your own roster instead:

```bash
node scripts/simulate-shifts.ts --roster "/path/to/your.xlsx"
# or:  ROSTER="/path/to/your.xlsx" node scripts/simulate-shifts.ts
```

`supabase/seed.sql` seeds the same people, with the home blocks moved to start
around today, so `supabase db reset` boots a working demo. Real rosters live outside git (see `private/`, ignored).
