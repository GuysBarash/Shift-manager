-- Per-person role/position (e.g. "קמב\"צ", "מבצעים") — display-only info,
-- named "role" (not "position") to avoid confusion with shifts.position
-- (the "משמרת א׳/ב׳" slot).
alter table public.profiles add column role text;

-- Role values are seeded from supabase/seed.sql (example) or a local private
-- seed, so no names live in this migration.
