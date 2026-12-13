# Shift planner

Greedy slot-filler in [`src/lib/shift-plan.ts`](../src/lib/shift-plan.ts). Fills a **rota** of overlapping shifts from a **presence roster**, optimising for rest.

---

## Inputs / outputs

- **In:** presence windows per person (`from → until`, epoch ms) + params.
- **Out:** one person per slot, plus reports: `noRest`, `overRested`, `adjusted`, `unfilled`, `conflicts`.
- **Params:** `shiftHours` $N \in \{6, 8\}$, `staggerHours` $= N/2$, 2 columns.

## The grid

- Slot every $N/2$ h, each $N$ h long → **2 people on duty**, overlapping $N/2$ h.
- Column A on multiples of $N$; column B offset by $N/2$.

```
N=6:  A  00────06────12────18       B     03────09────15────21
      overlap 03–06, 06–09, …        →  starts: 0 3 6 9 12 15 18 21
```

| $N$ | start grid | starts/day | overlap |
|----|----|----|----|
| 6 | `0 3 6 9 12 15 18 21` | 8 | 3h |
| 8 | `0 4 8 12 16 20` | 6 | 4h |

## Rest ladder

Gap $g$ between one person's consecutive shifts, in shifts $k = g/N$:

```
 k:  0     0.5      1        1.5    2        3          4+
     │ forbidden │ no-rest │  rest / ideal  │ suboptimal │ forbidden
     └───────────┴─────────┴────────────────┴───────────┴──────────
       hard        minimise   TARGET           avoid       hard
```

- **Forbidden** $g < N$ — filtered out entirely.
- **No-rest** $g = N$ — allowed *once* (`6w 6r 6w 12r`), never chained (`W_CHAIN`).
- **Ideal** $N < g \le 2N$ — the target: `6w 12r`.
- **Suboptimal** $2N < g \le 3N$ — allowed, and fine **before going home**.
- **Forbidden** $g > 3N$ — too long idle. Counted from **arrival** too, not just between shifts.

Feasible pool size $P$ (present people): even spread gives $g = \tfrac{N}{2}(P-2)$.

$$P = 5,6,7 \Rightarrow \text{ideal} \qquad P = 8 \Rightarrow \text{suboptimal} \qquad P \ge 9 \Rightarrow \text{forbidden}$$

## Loop

```mermaid
flowchart LR
  A[anchors:<br/>painted shifts] --> B[slots in<br/>time order]
  B --> C{eligible?<br/>present · free · g≥N}
  C -->|no| U[unfilled]
  C -->|yes| S[score each<br/>candidate]
  S --> P[pick max] --> B
```

- **Greedy, time-ordered.** Each slot → highest-scoring eligible person.
- **Anchors** = already-booked/painted shifts. Honoured; a partial paint is completed to a full shift.

## Score

For candidate $p$ at a slot, with gap $g$, ideal $I = 2N$, ceiling $C = 3N$:

$$
\text{score} = \underbrace{W_{ov}\min(\text{over},\,2N)}_{\text{pull if idle}}
- \underbrace{W_{nr}\tfrac{\max(0,\,1.5N-g)}{1.5N}}_{\text{A: no-rest}}
- \underbrace{W_{ch}[\text{2nd short}]}_{\text{no chain}}
+ \underbrace{W_{r}\min(g, I)}_{\text{prefer rest}}
+ \underbrace{W_{t}\min(\text{travel},18)}_{\text{B,C}}
- \underbrace{W_{l}\,\text{load}}_{\text{balance}}
- (\text{fairness terms})
$$

Priority **A ≻ B ≻ C**, load underneath. Weights:

| | value | role |
|----|----|----|
| `W_CHAIN` | 900 | two no-rests in a row |
| `W_NOREST` | 400 | **A** — a no-rest gap |
| `W_OVERDUE` | 90 | pull idle person back (from arrival) |
| `W_REUSE` | 60 | don't reuse for 5h/7h fixes |
| `W_LONGREST`/`W_TIGHT` | 30/25 | avoid 3-shift gap · spread min-rest |
| `W_LOAD` | 15 | equal hours/day |
| `W_RESTED` | 12 | **saturates at ideal $I$, not threshold** |
| `W_TRAVEL` | 10 | **B, C** — rest around travel |

> `W_RESTED` saturating at $I$ (not $1.5N$) is what stopped one person always taking minimum rest — before, $9h$ and $12h$ scored equal.

## Realignment

Off-grid start (odd-hour anchor, or replan boundary) → walk back **1 h/shift**, never reuse the same person:

```
click 07:00 (grid = 0 6 12 18)
  09:00 (5h) → 14:00 (5h) → 19:00 (5h) → 00:00 (6h)  ✓ back on grid
```

## Worked example — $N=6$, $P=6$

- 6 present, cycle $= 6P/2 = 18$ h → each works **every 18 h**.

```
person 0:  00──06 │      │ 18──00 │      │ 36──42
gap:              └ 12h ─┘        └ 12h ─┘        →  every gap = 12h (ideal) ✓
```

- Result on the real roster: 0 forbidden, **8 no-rest**, all gaps median **12 h**, every person 12 h → fair.

## Auto-fill (app)

- [`page.tsx`](../src/app/(app)/page.tsx) → `continueFromHere(day, hour)`.
- Forward from the **clicked hour** (not midnight), each column resuming past what's booked.
- Spans **1 month** or end-of-calendar, whichever first.
