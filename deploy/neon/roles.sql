-- Neon (or any hosted PostgreSQL): run ONCE in the Neon SQL editor, connected to the database you created for the
-- app (e.g. "ap_agent") as the role that owns it (the default role Neon created with the project, e.g. neondb_owner).
-- That owner role runs the migrations (AP_MIGRATION_DATABASE_URL). The app itself connects as ap_app below.
--
-- Replace the password before running. Generate one with:
--   python -c "import secrets;print(secrets.token_urlsafe(32))"
--
-- ap_app is created with SQL (not in the Neon console) on purpose: console-created roles join neon_superuser, and
-- the runtime role must be an ordinary role that row-level security applies to. The migrations grant it exactly
-- the table privileges it needs. /readyz reports not_ready if this role is a superuser or can bypass RLS.

CREATE ROLE ap_app LOGIN PASSWORD 'REPLACE-WITH-A-LONG-RANDOM-PASSWORD' NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
GRANT CONNECT ON DATABASE ap_agent TO ap_app;   -- use your database name if it is not ap_agent

-- Check: both columns must be false.
SELECT rolname, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'ap_app';
