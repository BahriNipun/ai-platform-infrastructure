"""Exercise the actual initialization shell and SQL on disposable PostgreSQL 16."""
from pathlib import Path
import runpy
import secrets
import subprocess
import time
import unittest


INIT = runpy.run_path(str(Path(__file__).with_name("initialize-databases.py")))


class DatabaseRoles(unittest.TestCase):
    def test_isolation(self):
        # No published ports, external network, persistent data or Azure secrets.
        container = subprocess.check_output([
            "docker", "run", "--rm", "-d", "--network", "none",
            "--tmpfs", "/var/lib/postgresql/data",
            "-e", "POSTGRES_INITDB_ARGS=--auth-host=scram-sha-256",
            "-e", "POSTGRES_PASSWORD=temporary-test-only", "postgres:16"
        ], text=True).strip()
        self.addCleanup(subprocess.run, ["docker", "stop", "-t", "2", container], check=True)

        def execute(*args, stdin="", check=True):
            return subprocess.run(["docker", "exec", "-i", container, *args], input=stdin.encode(),
                                  capture_output=True, timeout=30, check=check)

        for _ in range(60):
            if not execute("pg_isready", "-h", "127.0.0.1", "-U", "postgres", check=False).returncode:
                break
            time.sleep(1)
        else:
            self.fail("PostgreSQL did not start")

        admin, gateway, meal = [secrets.token_urlsafe(32) for _ in range(3)]
        execute("psql", "-X", "-U", "postgres", "-v", "ON_ERROR_STOP=1", stdin=f"""
            CREATE ROLE platformadmin LOGIN CREATEROLE PASSWORD '{admin}';
            CREATE DATABASE litellm OWNER platformadmin;
            CREATE DATABASE meal_coach OWNER platformadmin;
        """)

        def initialize(password):
            stream = "\n".join([admin, gateway, password, INIT["bootstrap_sql"]()])
            return execute("env", "PGHOST=127.0.0.1", "sh", "-c", INIT["CLIENT"],
                           stdin=stream, check=False).returncode

        def query(role, password, database, sql):
            return execute("sh", "-c", """
                IFS= read -r PGPASSWORD
                export PGPASSWORD
                psql -X -Atqw -h 127.0.0.1 -U "$1" -d "$2" -v ON_ERROR_STOP=1 -c "$3"
            """, "test", role, database, sql, stdin=password + "\n", check=False)

        def as_meal(sql):
            return query("meal_api", meal, "meal_coach", sql)

        self.assertEqual(initialize(meal), 0)
        self.assertEqual(as_meal("""
            INSERT INTO users (email) VALUES ('demo@example.invalid');
            INSERT INTO meals (user_id,meal_text) SELECT id,'rice' FROM users;
        """).returncode, 0)
        self.assertNotEqual(initialize(secrets.token_urlsafe(32)), 0)
        self.assertEqual(initialize(meal), 0)
        self.assertEqual(as_meal("SELECT meal_text FROM meals").stdout.strip(), b"rice")
        self.assertEqual(as_meal("SELECT count(*) FROM pg_tables WHERE schemaname='public'").stdout.strip(), b"7")
        indexes = as_meal("SELECT indexname FROM pg_indexes WHERE schemaname='public' AND indexname LIKE 'idx_%'")
        self.assertEqual(set(indexes.stdout.decode().split()), {
            "idx_meals_user_id", "idx_meals_time", "idx_analysis_meal_id",
            "idx_glucose_user_id", "idx_glucose_time", "idx_insights_user_id",
            "idx_food_user", "idx_insights_meal"})
        self.assertIn(b"permission denied for schema", as_meal("CREATE TABLE probe(id int)").stderr)
        self.assertEqual(as_meal("DELETE FROM users").returncode, 0)
        self.assertEqual(as_meal("SELECT count(*) FROM meals").stdout.strip(), b"0")
        self.assertEqual(query("litellm", gateway, "litellm", "CREATE TABLE probe(id int)").returncode, 0)
        for role, password, other in [("meal_api", meal, "litellm"), ("litellm", gateway, "meal_coach")]:
            result = query(role, password, other, "SELECT 1")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"permission denied for database", result.stderr)


if __name__ == "__main__":
    unittest.main()
