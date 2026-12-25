import json
import os
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from dotenv import load_dotenv


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]


def _load_local_environment(dotenv_path: Path) -> None:
    load_dotenv(dotenv_path, override=False)


_load_local_environment(REPOSITORY_ROOT / ".env.local")
_load_local_environment(REPOSITORY_ROOT / ".env")

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
LOCAL_OWNER_ID = "local-development-owner"
configured_data_dir = os.environ.get("DEPLOYAI_DATA_DIR", "").strip()
DATA_DIR = (
    Path(configured_data_dir).expanduser()
    if configured_data_dir
    else Path(__file__).resolve().parents[1] / "data"
)
DATABASE_PATH = DATA_DIR / "deployai.sqlite3"
UPLOADS_DIR = DATA_DIR / "uploads"
WORKSPACES_DIR = DATA_DIR / "workspaces"
ARTIFACTS_DIR = DATA_DIR / "artifacts"
BUILD_SOURCES_DIR = DATA_DIR / "build-sources"


class DatabaseError(Exception):
    pass


class DatabaseIntegrityError(DatabaseError):
    pass


class DatabaseConnection:
    def __init__(self, connection: Any, dialect: str):
        self._connection = connection
        self._dialect = dialect

    def execute(self, statement: str, parameters: tuple = ()):
        if self._dialect == "sqlite":
            statement = re.sub(
                r"\s+FOR UPDATE(?:\s+OF\s+[A-Za-z_][A-Za-z0-9_]*)?(?:\s+SKIP LOCKED)?\s*$",
                "",
                statement,
                flags=re.IGNORECASE,
            )
        else:
            statement = statement.replace("?", "%s")
        return self._connection.execute(statement, parameters)

    def begin_write(self) -> None:
        if self._dialect == "sqlite":
            self.execute("BEGIN IMMEDIATE")

    def commit(self) -> None:
        self._connection.commit()


@contextmanager
def connect() -> Iterator[DatabaseConnection]:
    if DATABASE_URL:
        import psycopg
        from psycopg.rows import dict_row

        try:
            connection = psycopg.connect(DATABASE_URL, row_factory=dict_row)
        except psycopg.Error as exc:
            raise DatabaseError("Could not connect to the configured PostgreSQL database.") from exc
        try:
            yield DatabaseConnection(connection, "postgres")
            connection.commit()
        except psycopg.IntegrityError as exc:
            connection.rollback()
            raise DatabaseIntegrityError("The database rejected a conflicting record.") from exc
        except psycopg.Error as exc:
            connection.rollback()
            raise DatabaseError("A PostgreSQL database operation failed.") from exc
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
        return

    connection = sqlite3.connect(DATABASE_PATH, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 30000")
    try:
        yield DatabaseConnection(connection, "sqlite")
        connection.commit()
    except sqlite3.IntegrityError as exc:
        connection.rollback()
        raise DatabaseIntegrityError("The database rejected a conflicting record.") from exc
    except sqlite3.Error as exc:
        connection.rollback()
        raise DatabaseError("A SQLite database operation failed.") from exc
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    WORKSPACES_DIR.mkdir(parents=True, exist_ok=True)
    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    BUILD_SOURCES_DIR.mkdir(parents=True, exist_ok=True)
    if DATABASE_URL:
        _initialize_postgres()
    else:
        _initialize_sqlite()


def _initialize_sqlite() -> None:
    with connect() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL DEFAULT 'local-development-owner',
                name TEXT NOT NULL,
                created_at TEXT NOT NULL,
                source_filename TEXT,
                source_path TEXT,
                analysis_json TEXT,
                repository_url TEXT,
                default_branch TEXT,
                last_commit_sha TEXT,
                webhook_enabled INTEGER NOT NULL DEFAULT 0,
                encrypted_webhook_secret TEXT
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS build_configs (
                project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
                install_command TEXT,
                build_script TEXT,
                test_script TEXT,
                output_directory TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS builds (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                status TEXT NOT NULL,
                current_stage TEXT,
                created_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT,
                cancel_requested INTEGER NOT NULL DEFAULT 0,
                error TEXT,
                artifact_path TEXT,
                source_path TEXT,
                analysis_json TEXT,
                config_json TEXT,
                commit_sha TEXT
            )
            """
        )
        project_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(projects)").fetchall()
        }
        if "owner_id" not in project_columns:
            connection.execute(
                "ALTER TABLE projects ADD COLUMN owner_id TEXT NOT NULL DEFAULT 'local-development-owner'"
            )
        for column, col_type in (
            ("repository_url", "TEXT"),
            ("default_branch", "TEXT"),
            ("last_commit_sha", "TEXT"),
            ("webhook_enabled", "INTEGER NOT NULL DEFAULT 0"),
            ("encrypted_webhook_secret", "TEXT"),
        ):
            if column not in project_columns:
                connection.execute(f"ALTER TABLE projects ADD COLUMN {column} {col_type}")
        build_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(builds)").fetchall()
        }
        for column in ("source_path", "analysis_json", "config_json", "commit_sha"):
            if column not in build_columns:
                connection.execute(f"ALTER TABLE builds ADD COLUMN {column} TEXT")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS build_stages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                build_id TEXT NOT NULL REFERENCES builds(id) ON DELETE CASCADE,
                stage_name TEXT NOT NULL,
                status TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT,
                exit_code INTEGER,
                log_text TEXT NOT NULL DEFAULT '',
                error TEXT,
                UNIQUE(build_id, stage_name)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS deployments (
                id TEXT PRIMARY KEY,
                build_id TEXT NOT NULL REFERENCES builds(id) ON DELETE CASCADE,
                project_name TEXT NOT NULL,
                branch TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT,
                deployment_url TEXT,
                error TEXT,
                log_text TEXT NOT NULL DEFAULT '',
                provider_deployment_id TEXT,
                verification_status TEXT,
                http_status INTEGER,
                verified_at TEXT,
                rollback_from_deployment_id TEXT
            )
            """
        )
        deployment_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(deployments)").fetchall()
        }
        for column, column_type in (
            ("provider_deployment_id", "TEXT"),
            ("verification_status", "TEXT"),
            ("http_status", "INTEGER"),
            ("verified_at", "TEXT"),
            ("rollback_from_deployment_id", "TEXT"),
        ):
            if column not in deployment_columns:
                connection.execute(f"ALTER TABLE deployments ADD COLUMN {column} {column_type}")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS domains (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                pages_project_name TEXT NOT NULL,
                hostname TEXT NOT NULL,
                cname_target TEXT NOT NULL,
                provider_status TEXT NOT NULL DEFAULT 'pending',
                verification_status TEXT NOT NULL DEFAULT 'pending',
                ssl_status TEXT NOT NULL DEFAULT 'initializing',
                verification_data_json TEXT,
                verification_error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                verified_at TEXT,
                UNIQUE(project_id, hostname)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS environment_variables (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                key TEXT NOT NULL,
                encrypted_value TEXT NOT NULL,
                environment TEXT NOT NULL DEFAULT 'all',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(project_id, key, environment)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS provider_connections (
                id TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL,
                provider TEXT NOT NULL,
                account_id TEXT NOT NULL,
                encrypted_token TEXT NOT NULL,
                label TEXT NOT NULL DEFAULT 'Cloudflare Pages',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                revoked_at TEXT,
                UNIQUE(owner_id, provider)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS webhook_deliveries (
                delivery_id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                event_type TEXT NOT NULL,
                commit_sha TEXT,
                received_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS idempotency_keys (
                owner_id TEXT NOT NULL,
                scope TEXT NOT NULL,
                idempotency_key TEXT NOT NULL,
                request_hash TEXT NOT NULL,
                response_json TEXT NOT NULL,
                status_code INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (owner_id, scope, idempotency_key)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_events (
                id TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL,
                project_id TEXT,
                action TEXT NOT NULL,
                metadata_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS worker_status (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                state TEXT NOT NULL,
                message TEXT NOT NULL,
                last_seen TEXT NOT NULL
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS builds_project_created ON builds(project_id, created_at DESC)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS projects_owner_created ON projects(owner_id, created_at DESC)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS deployments_build_created ON deployments(build_id, created_at DESC)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS domains_project_created ON domains(project_id, created_at DESC)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS env_vars_project_created ON environment_variables(project_id, created_at DESC)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS provider_connections_owner ON provider_connections(owner_id, provider)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS webhook_deliveries_project ON webhook_deliveries(project_id, received_at DESC)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idempotency_created ON idempotency_keys(created_at DESC)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS audit_events_owner_created ON audit_events(owner_id, created_at DESC)"
        )
        _create_default_build_configs(connection)


def _initialize_postgres() -> None:
    with connect() as connection:
        statements = (
            """
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL,
                name TEXT NOT NULL,
                created_at TEXT NOT NULL,
                source_filename TEXT,
                source_path TEXT,
                analysis_json TEXT,
                repository_url TEXT,
                default_branch TEXT,
                last_commit_sha TEXT,
                webhook_enabled INTEGER NOT NULL DEFAULT 0,
                encrypted_webhook_secret TEXT
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS build_configs (
                project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
                install_command TEXT,
                build_script TEXT,
                test_script TEXT,
                output_directory TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS builds (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                status TEXT NOT NULL,
                current_stage TEXT,
                created_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT,
                cancel_requested INTEGER NOT NULL DEFAULT 0,
                error TEXT,
                artifact_path TEXT,
                source_path TEXT,
                analysis_json TEXT,
                config_json TEXT,
                commit_sha TEXT
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS build_stages (
                id BIGSERIAL PRIMARY KEY,
                build_id TEXT NOT NULL REFERENCES builds(id) ON DELETE CASCADE,
                stage_name TEXT NOT NULL,
                status TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT,
                exit_code INTEGER,
                log_text TEXT NOT NULL DEFAULT '',
                error TEXT,
                UNIQUE(build_id, stage_name)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS deployments (
                id TEXT PRIMARY KEY,
                build_id TEXT NOT NULL REFERENCES builds(id) ON DELETE CASCADE,
                project_name TEXT NOT NULL,
                branch TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT,
                deployment_url TEXT,
                error TEXT,
                log_text TEXT NOT NULL DEFAULT '',
                provider_deployment_id TEXT,
                verification_status TEXT,
                http_status INTEGER,
                verified_at TEXT,
                rollback_from_deployment_id TEXT
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS domains (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                pages_project_name TEXT NOT NULL,
                hostname TEXT NOT NULL,
                cname_target TEXT NOT NULL,
                provider_status TEXT NOT NULL DEFAULT 'pending',
                verification_status TEXT NOT NULL DEFAULT 'pending',
                ssl_status TEXT NOT NULL DEFAULT 'initializing',
                verification_data_json TEXT,
                verification_error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                verified_at TEXT,
                UNIQUE(project_id, hostname)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS environment_variables (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                key TEXT NOT NULL,
                encrypted_value TEXT NOT NULL,
                environment TEXT NOT NULL DEFAULT 'all',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(project_id, key, environment)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS audit_events (
                id TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL,
                project_id TEXT,
                action TEXT NOT NULL,
                metadata_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS worker_status (
                id INTEGER PRIMARY KEY,
                state TEXT NOT NULL,
                message TEXT NOT NULL,
                last_seen TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS provider_connections (
                id TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL,
                provider TEXT NOT NULL,
                account_id TEXT NOT NULL,
                encrypted_token TEXT NOT NULL,
                label TEXT NOT NULL DEFAULT 'Cloudflare Pages',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                revoked_at TEXT,
                UNIQUE(owner_id, provider)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS webhook_deliveries (
                delivery_id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                event_type TEXT NOT NULL,
                commit_sha TEXT,
                received_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS idempotency_keys (
                owner_id TEXT NOT NULL,
                scope TEXT NOT NULL,
                idempotency_key TEXT NOT NULL,
                request_hash TEXT NOT NULL,
                response_json TEXT NOT NULL,
                status_code INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (owner_id, scope, idempotency_key)
            )
            """,
            "ALTER TABLE projects ADD COLUMN IF NOT EXISTS owner_id TEXT NOT NULL DEFAULT 'local-development-owner'",
            "ALTER TABLE projects ADD COLUMN IF NOT EXISTS repository_url TEXT",
            "ALTER TABLE projects ADD COLUMN IF NOT EXISTS default_branch TEXT",
            "ALTER TABLE projects ADD COLUMN IF NOT EXISTS last_commit_sha TEXT",
            "ALTER TABLE projects ADD COLUMN IF NOT EXISTS webhook_enabled INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE projects ADD COLUMN IF NOT EXISTS encrypted_webhook_secret TEXT",
            "ALTER TABLE builds ADD COLUMN IF NOT EXISTS source_path TEXT",
            "ALTER TABLE builds ADD COLUMN IF NOT EXISTS analysis_json TEXT",
            "ALTER TABLE builds ADD COLUMN IF NOT EXISTS config_json TEXT",
            "ALTER TABLE builds ADD COLUMN IF NOT EXISTS commit_sha TEXT",
            "ALTER TABLE deployments ADD COLUMN IF NOT EXISTS provider_deployment_id TEXT",
            "ALTER TABLE deployments ADD COLUMN IF NOT EXISTS verification_status TEXT",
            "ALTER TABLE deployments ADD COLUMN IF NOT EXISTS http_status INTEGER",
            "ALTER TABLE deployments ADD COLUMN IF NOT EXISTS verified_at TEXT",
            "ALTER TABLE deployments ADD COLUMN IF NOT EXISTS rollback_from_deployment_id TEXT",
            "CREATE INDEX IF NOT EXISTS builds_project_created ON builds(project_id, created_at DESC)",
            "CREATE INDEX IF NOT EXISTS projects_owner_created ON projects(owner_id, created_at DESC)",
            "CREATE INDEX IF NOT EXISTS deployments_build_created ON deployments(build_id, created_at DESC)",
            "CREATE INDEX IF NOT EXISTS domains_project_created ON domains(project_id, created_at DESC)",
            "CREATE INDEX IF NOT EXISTS env_vars_project_created ON environment_variables(project_id, created_at DESC)",
            "CREATE INDEX IF NOT EXISTS provider_connections_owner ON provider_connections(owner_id, provider)",
            "CREATE INDEX IF NOT EXISTS webhook_deliveries_project ON webhook_deliveries(project_id, received_at DESC)",
            "CREATE INDEX IF NOT EXISTS idempotency_created ON idempotency_keys(created_at DESC)",
            "CREATE INDEX IF NOT EXISTS audit_events_owner_created ON audit_events(owner_id, created_at DESC)",
        )
        for statement in statements:
            connection.execute(statement)
        _create_default_build_configs(connection)


def _create_default_build_configs(connection: DatabaseConnection) -> None:
    from .build_config import default_config

    unconfigured_projects = connection.execute(
        """
        SELECT p.id, p.analysis_json FROM projects p
        LEFT JOIN build_configs c ON c.project_id = p.id
        WHERE c.project_id IS NULL AND p.analysis_json IS NOT NULL AND p.source_path IS NOT NULL
        """
    ).fetchall()
    for project in unconfigured_projects:
        config = default_config(json.loads(project["analysis_json"]))
        connection.execute(
            """
            INSERT INTO build_configs
                (project_id, install_command, build_script, test_script, output_directory, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(project_id) DO NOTHING
            """,
            (
                project["id"],
                config["install_command"],
                config["build_script"],
                config["test_script"],
                config["output_directory"],
                utc_now(),
            ),
        )


def record_audit_event(
    connection: DatabaseConnection,
    owner_id: str,
    action: str,
    project_id: str | None = None,
    metadata: dict | None = None,
) -> None:
    import uuid

    connection.execute(
        """
        INSERT INTO audit_events (id, owner_id, project_id, action, metadata_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            str(uuid.uuid4()),
            owner_id,
            project_id,
            action,
            json.dumps(metadata or {}),
            utc_now(),
        ),
    )


def utc_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()
