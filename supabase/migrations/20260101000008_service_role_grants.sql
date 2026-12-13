-- The server routes and scripts/db-backup.mjs use service_role. Newer Supabase
-- projects no longer grant it access to new tables automatically.
grant usage on schema public to service_role;
grant all on all tables in schema public to service_role;
