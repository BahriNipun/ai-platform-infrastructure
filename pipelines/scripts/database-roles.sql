-- Run as platformadmin on the private litellm database. Never rotate existing credentials here.
\set ON_ERROR_STOP on
BEGIN;
SELECT NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'litellm') AS missing \gset
\if :missing
  \getenv app_password LITELLM_DB_PASSWORD
  CREATE ROLE litellm LOGIN PASSWORD :'app_password';
\endif
SELECT NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'meal_api') AS missing_meal \gset
\if :missing_meal
  \getenv meal_password MEAL_DB_PASSWORD
  CREATE ROLE meal_api LOGIN PASSWORD :'meal_password';
\endif

-- PostgreSQL grants CONNECT to PUBLIC by default, including future logins.
REVOKE ALL ON DATABASE litellm, meal_coach FROM PUBLIC;
REVOKE ALL ON DATABASE litellm FROM meal_api;
REVOKE ALL ON DATABASE meal_coach FROM litellm;
GRANT CONNECT ON DATABASE litellm TO litellm;
GRANT CONNECT ON DATABASE meal_coach TO meal_api;
GRANT USAGE, CREATE ON SCHEMA public TO litellm;
COMMIT;

\connect meal_coach
BEGIN;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM meal_api;
GRANT USAGE ON SCHEMA public TO meal_api;
SET LOCAL search_path TO public;
\i meal-coach.sql
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE
  users, meals, meal_analysis, glucose_readings, user_patterns, insights, food_patterns
  TO meal_api;
COMMIT;
