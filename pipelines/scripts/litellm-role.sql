-- Run with psql as platformadmin on the private server, connected to litellm.
\set ON_ERROR_STOP on
\getenv app_password LITELLM_DB_PASSWORD
BEGIN;
SELECT 'CREATE ROLE litellm LOGIN' WHERE NOT EXISTS (
  SELECT 1 FROM pg_roles WHERE rolname = 'litellm'
) \gexec
ALTER ROLE litellm LOGIN PASSWORD :'app_password';
GRANT CONNECT ON DATABASE litellm TO litellm;
GRANT USAGE, CREATE ON SCHEMA public TO litellm;
COMMIT;
