import shutil
import time
from pathlib import Path

from . import storage


DEFAULT_MAX_BUILDS_PER_PROJECT = 10
DEFAULT_STALE_WORKSPACE_AGE_HOURS = 24


def cleanup_old_build_files(
    owner_id: str | None = None,
    *,
    max_builds_per_project: int = DEFAULT_MAX_BUILDS_PER_PROJECT,
    stale_workspace_max_age_hours: int = DEFAULT_STALE_WORKSPACE_AGE_HOURS,
) -> dict[str, int]:
    """Prune expired source snapshots, artifacts, and stale temporary build workspaces."""
    keep_count = max(1, max_builds_per_project)
    build_sources_root = storage.BUILD_SOURCES_DIR.resolve()
    artifacts_root = storage.ARTIFACTS_DIR.resolve()
    workspaces_root = storage.WORKSPACES_DIR.resolve()

    removed_files = 0
    cleaned_builds = 0
    removed_workspaces = 0

    with storage.connect() as connection:
        if owner_id:
            project_rows = connection.execute(
                "SELECT id FROM projects WHERE owner_id = ?",
                (owner_id,),
            ).fetchall()
        else:
            project_rows = connection.execute("SELECT id FROM projects").fetchall()

        for project_row in project_rows:
            project_id = project_row["id"]
            builds = connection.execute(
                """
                SELECT id, status, source_path, artifact_path
                FROM builds
                WHERE project_id = ?
                ORDER BY created_at DESC
                """,
                (project_id,),
            ).fetchall()
            if len(builds) <= keep_count:
                continue

            protected_rows = connection.execute(
                """
                SELECT DISTINCT d.build_id
                FROM deployments d
                JOIN builds b ON b.id = d.build_id
                WHERE b.project_id = ? AND d.status IN ('queued', 'running', 'succeeded')
                """,
                (project_id,),
            ).fetchall()
            protected_build_ids = {row["build_id"] for row in protected_rows}

            for index, build in enumerate(builds):
                if index < keep_count:
                    continue
                if build["status"] in {"queued", "running"} or build["id"] in protected_build_ids:
                    continue

                build_removed_any = False
                for column, expected_root in (
                    ("source_path", build_sources_root),
                    ("artifact_path", artifacts_root),
                ):
                    raw_path = build[column]
                    if not raw_path:
                        continue
                    candidate = Path(raw_path)
                    try:
                        resolved = candidate.resolve()
                        if resolved.parent == expected_root and resolved.is_file():
                            resolved.unlink(missing_ok=True)
                            removed_files += 1
                    except OSError:
                        pass
                    connection.execute(
                        f"UPDATE builds SET {column} = NULL WHERE id = ?",
                        (build["id"],),
                    )
                    build_removed_any = True
                if build_removed_any:
                    cleaned_builds += 1

    if owner_id is None and workspaces_root.is_dir():
        cutoff_seconds = time.time() - (stale_workspace_max_age_hours * 3600)
        for entry in workspaces_root.iterdir():
            if not entry.is_dir():
                continue
            try:
                if entry.stat().st_mtime < cutoff_seconds:
                    shutil.rmtree(entry, ignore_errors=True)
                    removed_workspaces += 1
            except OSError:
                pass

    return {
        "removed_files": removed_files,
        "cleaned_builds": cleaned_builds,
        "removed_workspaces": removed_workspaces,
    }
