-- Run as platformadmin on the private litellm database. Never rotate existing credentials here.
\set ON_ERROR_STOP on
BEGIN;
SELECT NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'litellm') AS missing \gset
\if :missing
  \getenv app_password LITELLM_DB_PASSWORD
  CREATE ROLE litellm LOGIN PASSWORD :'app_password';
\endif
GRANT CONNECT ON DATABASE litellm TO litellm;
GRANT USAGE, CREATE ON SCHEMA public TO litellm;
COMMIT;
