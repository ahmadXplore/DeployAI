import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from dotenv import load_dotenv


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]


def _load_local_environment(dotenv_path: Path) -> None:
    load_dotenv(dotenv_path, override=False)


_load_local_environment(REPOSITORY_ROOT / ".env")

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


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(DATABASE_PATH, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 30000")
    try:
        yield connection
        connection.commit()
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
    with connect() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                created_at TEXT NOT NULL,
                source_filename TEXT,
                source_path TEXT,
                analysis_json TEXT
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
                config_json TEXT
            )
            """
        )
        build_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(builds)").fetchall()
        }
        for column in ("source_path", "analysis_json", "config_json"):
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
                log_text TEXT NOT NULL DEFAULT ''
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
            "CREATE INDEX IF NOT EXISTS deployments_build_created ON deployments(build_id, created_at DESC)"
        )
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


def utc_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()
