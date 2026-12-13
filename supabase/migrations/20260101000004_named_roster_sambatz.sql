-- Closed roster: the app is no longer open self-registration. Only the 26
-- named people seeded below may log in — src/lib/demo-identity.tsx now
-- rejects any name that doesn't match an existing profile instead of
-- creating one. "sambatz" marks who can actually be assigned to shifts
-- (the paint palette on the shifts page only lists sambatz=true people);
-- everyone else is roster-only (e.g. for visibility/off-time later).
-- The admin (is_admin) is seeded elsewhere; it gates the
-- sambatz toggle on the People page.

-- Loosen these two FKs to match shifts.assigned_to's existing
-- on-delete-set-null behavior, so clearing the old demo roster below isn't
-- blocked by old rows still pointing at a deleted profile.
alter table public.shifts drop constraint shifts_created_by_fkey;
alter table public.shifts add constraint shifts_created_by_fkey
  foreign key (created_by) references public.profiles(id) on delete set null;

alter table public.shift_audit drop constraint shift_audit_changed_by_fkey;
alter table public.shift_audit add constraint shift_audit_changed_by_fkey
  foreign key (changed_by) references public.profiles(id) on delete set null;

alter table public.profiles add column sambatz boolean not null default false;
alter table public.profiles add column is_admin boolean not null default false;

-- No more free-text self-registration — only the seeded roster may log in.
drop policy "demo_profiles_insert_all" on public.profiles;

delete from public.profiles;

-- Roster is seeded from supabase/seed.sql (example) or a local private seed,
-- NOT inline here, so this migration carries no personal data.
