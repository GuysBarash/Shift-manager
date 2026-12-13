import { startOfDay } from "./dates";

// Shared by the shifts and off-time pages so their timelines always end on
// the same date — a page-local constant here would silently drift from the
// other page's.
//
// Last day of the current term — EDIT FOR EVERY NEW TERM (see README.md).
// The default is the fictional example term. Once it has passed, the app shows
// a rolling window instead of collapsing to a single day.
const SCHEDULE_END_DATE = new Date(2026, 5, 11);
const FALLBACK_DAYS = 90;

export function scheduleRangeDays(from: Date): number {
  const start = startOfDay(from);
  const diffMs = SCHEDULE_END_DATE.getTime() - start.getTime();
  const days = Math.round(diffMs / (24 * 60 * 60 * 1000)) + 1;
  return days > 0 ? days : FALLBACK_DAYS;
}
