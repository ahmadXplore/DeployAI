import argparse
import json
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
import zipfile
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath
from typing import Any

from .analyzer import ArchiveValidationError, analyze_zip
from .build_files import MAX_LOG_BYTES, create_artifact, extract_project, sanitize_log
from .cloudflare import DeploymentFailure, deploy_artifact, verify_deployment_url
from .crypto import SecretCryptoError, decrypt_secret
from .retention import cleanup_old_build_files
from .storage import ARTIFACTS_DIR, WORKSPACES_DIR, connect, initialize, utc_now


DOCKER_IMAGE = "node:22-bookworm-slim"
DOCKER_TIMEOUT_SECONDS = 15 * 60
DOCKER_MEMORY_LIMIT = "1g"
DOCKER_CPU_LIMIT = "1"
DOCKER_PIDS_LIMIT = "128"
MAX_WORKSPACE_BYTES = 2 * 1024 * 1024 * 1024
MAX_WORKSPACE_FILES = 50_000
POLL_INTERVAL_SECONDS = 1
DOCKER_CHECK_INTERVAL_SECONDS = 10
PACKAGE_MANAGERS = {"npm", "pnpm", "yarn"}
SCRIPT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:_-]{0,63}$")


class BuildFailure(Exception):
    def __init__(self, message: str, stage: str | None = None, log: str = ""):
        super().__init__(message)
        self.stage = stage
        self.log = log


class BuildCancelled(Exception):
    pass


def _workspace_limit_exceeded(
    workspace: Path,
    max_bytes: int = MAX_WORKSPACE_BYTES,
    max_entries: int = MAX_WORKSPACE_FILES,
) -> bool:
    total_bytes = 0
    entry_count = 0
    pending = [workspace]
    while pending:
        directory = pending.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    entry_count += 1
                    if entry_count > max_entries:
                        return True
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(Path(entry.path))
                    elif entry.is_file(follow_symlinks=False):
                        total_bytes += entry.stat(follow_symlinks=False).st_size
                        if total_bytes > max_bytes:
                            return True
        except FileNotFoundError:
            continue
    return False


def docker_available() -> tuple[bool, str]:
    try:
        result = subprocess.run(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"Docker is unavailable: {exc}"
    if result.returncode:
        detail = sanitize_log((result.stderr or result.stdout).strip())[:300]
        return False, detail or "Docker engine is not running."
    return True, f"Docker engine {result.stdout.strip()} is ready."


def _set_worker_status(state: str, message: str) -> None:
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO worker_status (id, state, message, last_seen) VALUES (1, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET state = excluded.state,
                message = excluded.message, last_seen = excluded.last_seen
            """,
            (state, sanitize_log(message)[:500], utc_now()),
        )


def _recover_interrupted_builds() -> None:
    with connect() as connection:
        connection.execute(
            """
            UPDATE build_stages
            SET status = 'failed', finished_at = ?, error = 'Worker stopped before this stage completed.'
            WHERE status = 'running'
            """,
            (utc_now(),),
        )
        connection.execute(
            """
            UPDATE builds
            SET status = 'failed', current_stage = NULL, finished_at = ?,
                error = 'Build worker restarted before this build completed.'
            WHERE status = 'running'
            """,
            (utc_now(),),
        )


def _recover_interrupted_deployments() -> None:
    with connect() as connection:
        connection.execute(
            """
            UPDATE deployments
            SET status = 'failed', finished_at = ?,
                error = 'Worker stopped before this deployment completed.'
            WHERE status = 'running'
            """,
            (utc_now(),),
        )


def _claim_build() -> Mapping[str, Any] | None:
    with connect() as connection:
        connection.begin_write()
        row = connection.execute(
            "SELECT id FROM builds WHERE status = 'queued' ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED"
        ).fetchone()
        if row is None:
            connection.commit()
            return None
        now = utc_now()
        connection.execute(
            "UPDATE builds SET status = 'running', started_at = ? WHERE id = ? AND status = 'queued'",
            (now, row["id"]),
        )
        result = connection.execute("SELECT * FROM builds WHERE id = ?", (row["id"],)).fetchone()
        connection.commit()
        return result


def _claim_deployment() -> Mapping[str, Any] | None:
    with connect() as connection:
        connection.begin_write()
        row = connection.execute(
            "SELECT id FROM deployments WHERE status = 'queued' ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED"
        ).fetchone()
        if row is None:
            connection.commit()
            return None
        now = utc_now()
        connection.execute(
            "UPDATE deployments SET status = 'running', started_at = ? WHERE id = ? AND status = 'queued'",
            (now, row["id"]),
        )
        result = connection.execute("SELECT * FROM deployments WHERE id = ?", (row["id"],)).fetchone()
        connection.commit()
        return result


def _is_cancel_requested(build_id: str) -> bool:
    with connect() as connection:
        row = connection.execute(
            "SELECT cancel_requested FROM builds WHERE id = ?", (build_id,)
        ).fetchone()
    return row is None or bool(row["cancel_requested"])


def _begin_stage(build_id: str, stage: str) -> None:
    now = utc_now()
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO build_stages (build_id, stage_name, status, started_at)
            VALUES (?, ?, 'running', ?)
            ON CONFLICT(build_id, stage_name) DO UPDATE SET
                status = 'running', started_at = excluded.started_at,
                finished_at = NULL, exit_code = NULL, log_text = '', error = NULL
            """,
            (build_id, stage, now),
        )
        connection.execute(
            "UPDATE builds SET current_stage = ? WHERE id = ?", (stage, build_id)
        )


def _finish_stage(
    build_id: str,
    stage: str,
    status: str,
    log_text: str = "",
    exit_code: int | None = None,
    error: str | None = None,
    extra_secrets: Iterable[str] = (),
) -> None:
    with connect() as connection:
        connection.execute(
            """
            UPDATE build_stages SET status = ?, finished_at = ?, exit_code = ?,
                log_text = ?, error = ? WHERE build_id = ? AND stage_name = ?
            """,
            (
                status,
                utc_now(),
                exit_code,
                sanitize_log(log_text, extra_secrets=extra_secrets),
                sanitize_log(error, extra_secrets=extra_secrets) if error else None,
                build_id,
                stage,
            ),
        )


def _skip_stage(build_id: str, stage: str, reason: str) -> None:
    _begin_stage(build_id, stage)
    _finish_stage(build_id, stage, "skipped", reason)


def _update_build(
    build_id: str,
    status: str,
    error: str | None = None,
    artifact_path: str | None = None,
    extra_secrets: Iterable[str] = (),
) -> None:
    with connect() as connection:
        connection.execute(
            """
            UPDATE builds SET status = ?, current_stage = NULL, finished_at = ?,
                error = ?, artifact_path = COALESCE(?, artifact_path)
            WHERE id = ?
            """,
            (
                status,
                utc_now(),
                sanitize_log(error, extra_secrets=extra_secrets) if error else None,
                artifact_path,
                build_id,
            ),
        )


def _load_build_env_vars(project_id: str) -> dict[str, str]:
    """Load decrypted project env vars ('all' first, then 'production' overrides)."""
    with connect() as connection:
        rows = connection.execute(
            """
            SELECT key, encrypted_value, environment
            FROM environment_variables
            WHERE project_id = ? AND environment IN ('all', 'production')
            """,
            (project_id,),
        ).fetchall()
    resolved: dict[str, str] = {}
    ordered = sorted(rows, key=lambda item: 0 if item["environment"] == "all" else 1)
    for row in ordered:
        value = decrypt_secret(row["encrypted_value"])
        if any(ch in value for ch in ("\n", "\r", "\x00")):
            raise BuildFailure(
                f"Stored environment variable '{row['key']}' contains unsafe characters."
            )
        resolved[row["key"]] = value
    return resolved


def _docker_command(
    build_id: str,
    workspace: Path,
    entrypoint: str,
    arguments: list[str],
    env_vars: Mapping[str, str] | None = None,
) -> tuple[int, str]:
    container_name = f"deployai-build-{build_id}"
    mount = f"type=bind,source={workspace.resolve()},target=/workspace"
    extra_secrets = tuple(env_vars.values()) if env_vars else ()
    env_file_path: Path | None = None
    env_flags: list[str] = []
    if env_vars:
        fd, raw_path = tempfile.mkstemp(prefix=f"env-{build_id}-", suffix=".env", dir=WORKSPACES_DIR)
        env_file_path = Path(raw_path)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            for key, value in env_vars.items():
                handle.write(f"{key}={value}\n")
        env_flags = ["--env-file", str(env_file_path.resolve())]

    command = [
        "docker",
        "run",
        "--rm",
        "--pull=missing",
        "--name",
        container_name,
        "--network=bridge",
        "--cpus",
        DOCKER_CPU_LIMIT,
        "--memory",
        DOCKER_MEMORY_LIMIT,
        "--memory-swap",
        DOCKER_MEMORY_LIMIT,
        "--pids-limit",
        DOCKER_PIDS_LIMIT,
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--user",
        "node",
        "--tmpfs",
        "/tmp:rw,nosuid,size=512m",
        "--env",
        "HOME=/tmp",
        "--env",
        "npm_config_cache=/tmp/npm-cache",
        "--env",
        "COREPACK_HOME=/tmp/corepack",
        "--env",
        "COREPACK_ENABLE_DOWNLOAD_PROMPT=0",
        "--env",
        "CI=true",
        *env_flags,
        "--mount",
        mount,
        "--workdir",
        "/workspace",
        "--entrypoint",
        entrypoint,
        DOCKER_IMAGE,
        *arguments,
    ]
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            bufsize=0,
        )
    except OSError as exc:
        if env_file_path is not None:
            env_file_path.unlink(missing_ok=True)
        raise BuildFailure(f"Could not start Docker: {exc}") from exc

    chunks: queue.Queue[bytes | None] = queue.Queue(maxsize=32)

    def read_output() -> None:
        assert process.stdout is not None
        try:
            while True:
                chunk = process.stdout.read(8192)
                if not chunk:
                    break
                chunks.put(chunk)
        finally:
            chunks.put(None)

    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()
    output = bytearray()
    truncated = False
    deadline = time.monotonic() + DOCKER_TIMEOUT_SECONDS
    last_heartbeat = 0.0
    timed_out = False
    cancelled = False
    stop_requested = False
    stop_started_at = 0.0
    process_terminated_at = 0.0
    resource_error: str | None = None
    last_workspace_check = 0.0

    try:
        reader_finished = False
        while process.poll() is None or not reader_finished:
            try:
                chunk = chunks.get(timeout=0.25)
            except queue.Empty:
                chunk = b""
            if chunk is None:
                reader_finished = True
            elif chunk:
                remaining = MAX_LOG_BYTES - len(output)
                if remaining > 0:
                    output.extend(chunk[:remaining])
                if len(chunk) > remaining:
                    truncated = True

            if not stop_requested and _is_cancel_requested(build_id):
                cancelled = True
                stop_requested = True
                stop_started_at = time.monotonic()
                _stop_container(container_name)
            if not stop_requested and time.monotonic() > deadline:
                timed_out = True
                stop_requested = True
                stop_started_at = time.monotonic()
                _stop_container(container_name)
            if not stop_requested and time.monotonic() - last_workspace_check > 2:
                last_workspace_check = time.monotonic()
                if _workspace_limit_exceeded(workspace):
                    resource_error = (
                        "Build workspace exceeded the 2 GB or 50,000-file resource limit."
                    )
                    stop_requested = True
                    stop_started_at = time.monotonic()
                    _stop_container(container_name)
            if stop_requested and not process_terminated_at and process.poll() is None and time.monotonic() - stop_started_at > 8:
                try:
                    process.terminate()
                except OSError:
                    pass
                process_terminated_at = time.monotonic()
            elif process_terminated_at and process.poll() is None and time.monotonic() - process_terminated_at > 3:
                try:
                    process.kill()
                except OSError:
                    pass
                process_terminated_at = time.monotonic()
            if process.poll() is not None and reader_finished:
                break
            if time.monotonic() - last_heartbeat > 5:
                _set_worker_status("ready", "Build running; Docker engine is available.")
                last_heartbeat = time.monotonic()

        process.wait(timeout=5)
    finally:
        if env_file_path is not None:
            env_file_path.unlink(missing_ok=True)
        if process.poll() is None:
            _stop_container(container_name)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    process.terminate()
                    process.wait(timeout=3)
                except (OSError, subprocess.TimeoutExpired):
                    try:
                        process.kill()
                        process.wait(timeout=3)
                    except (OSError, subprocess.TimeoutExpired):
                        pass
        while reader.is_alive():
            try:
                chunks.get(timeout=0.1)
            except queue.Empty:
                pass
        if process.stdout:
            process.stdout.close()
        reader.join(timeout=2)

    text = output.decode("utf-8", errors="replace")
    if truncated:
        text += "\n[log truncated at 512 KiB]\n"
    if cancelled:
        raise BuildCancelled()
    if timed_out:
        raise BuildFailure(
            f"Build stage exceeded the {DOCKER_TIMEOUT_SECONDS // 60}-minute time limit.",
            log=sanitize_log(text, extra_secrets=extra_secrets),
        )
    if resource_error:
        raise BuildFailure(resource_error, log=sanitize_log(text, extra_secrets=extra_secrets))
    return process.returncode or 0, sanitize_log(text, extra_secrets=extra_secrets)


def _stop_container(container_name: str) -> None:
    try:
        subprocess.run(
            ["docker", "stop", "--time", "2", container_name],
            capture_output=True,
            text=True,
            timeout=6,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass


def _parse_install_command(package_manager: str, command: str) -> tuple[str, list[str]]:
    allowed = {
        "npm": {
            "npm ci": ("npm", ["ci"]),
            "npm install": ("npm", ["install"]),
        },
        "pnpm": {
            "pnpm install --frozen-lockfile": ("corepack", ["pnpm", "install", "--frozen-lockfile"]),
            "pnpm install": ("corepack", ["pnpm", "install"]),
        },
        "yarn": {
            "yarn install --frozen-lockfile": ("corepack", ["yarn", "install", "--frozen-lockfile"]),
            "yarn install": ("corepack", ["yarn", "install"]),
        },
    }
    if package_manager not in PACKAGE_MANAGERS or command not in allowed[package_manager]:
        raise BuildFailure("The saved install command is not allowed.")
    return allowed[package_manager][command]


def _run_container_stage(
    build_id: str,
    workspace: Path,
    stage: str,
    entrypoint: str,
    arguments: list[str],
    env_vars: Mapping[str, str] | None = None,
) -> None:
    extra_secrets = tuple(env_vars.values()) if env_vars else ()
    _begin_stage(build_id, stage)
    try:
        exit_code, log_text = _docker_command(
            build_id,
            workspace,
            entrypoint,
            arguments,
            env_vars=env_vars,
        )
    except BuildCancelled:
        _finish_stage(build_id, stage, "cancelled", "Build cancelled by user.")
        raise
    except BuildFailure as exc:
        _finish_stage(
            build_id,
            stage,
            "failed",
            exc.log,
            error=str(exc),
            extra_secrets=extra_secrets,
        )
        raise BuildFailure(str(exc), stage=stage, log=exc.log) from exc
    if exit_code:
        message = f"{stage.title()} command failed with exit code {exit_code}."
        _finish_stage(
            build_id,
            stage,
            "failed",
            log_text,
            exit_code=exit_code,
            error=message,
            extra_secrets=extra_secrets,
        )
        raise BuildFailure(message, stage=stage, log=log_text)
    _finish_stage(
        build_id,
        stage,
        "succeeded",
        log_text,
        exit_code=exit_code,
        extra_secrets=extra_secrets,
    )


def _run_build(build: Mapping[str, Any], docker_ready: bool) -> None:
    build_id = build["id"]
    project_id = build["project_id"]
    workspace: Path | None = None
    current_stage: str | None = None
    secret_values: tuple[str, ...] = ()
    try:
        with connect() as connection:
            project = connection.execute(
                """
                SELECT source_path, analysis_json, config_json
                FROM builds WHERE id = ?
                """,
                (build_id,),
            ).fetchone()
        if project is None or not project["source_path"] or not project["analysis_json"] or not project["config_json"]:
            raise BuildFailure("Immutable build source or reviewed settings are missing.")
        source_zip = Path(project["source_path"])
        if not source_zip.is_file():
            raise BuildFailure("The immutable build source ZIP is missing.")
        data = source_zip.read_bytes()
        analysis = json.loads(project["analysis_json"])
        config = json.loads(project["config_json"])
        if _is_cancel_requested(build_id):
            raise BuildCancelled()

        current_stage = "validating"
        _begin_stage(build_id, current_stage)
        fresh_analysis = analyze_zip(data)
        if fresh_analysis["framework"] != analysis["framework"] or not fresh_analysis["supported"]:
            raise BuildFailure("Uploaded source no longer matches its supported analysis.", current_stage)
        _finish_stage(build_id, current_stage, "succeeded", "Source archive validated.")

        current_stage = "preparing"
        _begin_stage(build_id, current_stage)
        workspace = Path(tempfile.mkdtemp(prefix=f"{build_id}-", dir=WORKSPACES_DIR))
        source_directory = workspace / "source"
        extract_project(data, source_directory, analysis.get("source_directory"))
        env_vars = _load_build_env_vars(project_id)
        secret_values = tuple(env_vars.values())
        _finish_stage(build_id, current_stage, "succeeded", "Source prepared in a disposable workspace.")

        package_manager = config.get("package_manager")
        if package_manager:
            if not docker_ready:
                current_stage = "installing"
                _begin_stage(build_id, current_stage)
                message = "Docker engine is unavailable. Start Docker Desktop, then retry the build."
                _finish_stage(build_id, current_stage, "failed", error=message)
                raise BuildFailure(message, stage=current_stage)
            entrypoint, arguments = _parse_install_command(package_manager, config.get("install_command"))
            current_stage = "installing"
            _run_container_stage(
                build_id,
                source_directory,
                current_stage,
                entrypoint,
                arguments,
                env_vars=env_vars,
            )
            if config.get("test_script"):
                if not SCRIPT_NAME.fullmatch(config["test_script"]):
                    raise BuildFailure("The saved test script is invalid.")
                current_stage = "testing"
                if package_manager == "npm":
                    entrypoint, arguments = "npm", ["run", config["test_script"]]
                else:
                    entrypoint, arguments = "corepack", [
                        package_manager,
                        "run",
                        config["test_script"],
                    ]
                _run_container_stage(
                    build_id,
                    source_directory,
                    current_stage,
                    entrypoint,
                    arguments,
                    env_vars=env_vars,
                )
            else:
                _skip_stage(build_id, "testing", "No test script was selected.")
            if not config.get("build_script") or not SCRIPT_NAME.fullmatch(config["build_script"]):
                raise BuildFailure("The saved build script is missing or invalid.")
            current_stage = "building"
            if package_manager == "npm":
                entrypoint, arguments = "npm", ["run", config["build_script"]]
            else:
                entrypoint, arguments = "corepack", [package_manager, "run", config["build_script"]]
            _run_container_stage(
                build_id,
                source_directory,
                current_stage,
                entrypoint,
                arguments,
                env_vars=env_vars,
            )
        else:
            _skip_stage(build_id, "installing", "Static HTML does not require dependency installation.")
            _skip_stage(build_id, "testing", "No test runner is configured for static HTML.")
            _skip_stage(build_id, "building", "Static HTML files are already build artifacts.")

        if _is_cancel_requested(build_id):
            raise BuildCancelled()
        current_stage = "validating_artifacts"
        _begin_stage(build_id, current_stage)
        output_relative = PurePosixPath(config["output_directory"])
        if output_relative.is_absolute() or any(part == ".." for part in output_relative.parts):
            raise BuildFailure("The output directory must remain inside the project workspace.", current_stage)
        output_directory = source_directory.joinpath(*output_relative.parts)
        path_to_check = source_directory
        for part in output_relative.parts:
            path_to_check = path_to_check / part
            if path_to_check.is_symlink():
                raise BuildFailure("The configured output directory cannot contain symbolic links.", current_stage)
        if not output_directory.exists():
            raise BuildFailure(
                f"The configured output directory '{config['output_directory']}' was not created by the build.",
                current_stage,
            )
        if not output_directory.is_dir():
            raise BuildFailure("The configured output path is not a directory.", current_stage)
        resolved_output = output_directory.resolve(strict=True)
        if not resolved_output.is_relative_to(source_directory.resolve()):
            raise BuildFailure("The output directory points outside the project workspace.", current_stage)
        artifact_path = ARTIFACTS_DIR / f"{build_id}.zip"
        temporary_artifact = ARTIFACTS_DIR / f"{build_id}.{uuid.uuid4().hex}.tmp"
        try:
            file_count, total_bytes = create_artifact(resolved_output, temporary_artifact)
            temporary_artifact.replace(artifact_path)
        finally:
            temporary_artifact.unlink(missing_ok=True)
        _finish_stage(
            build_id,
            current_stage,
            "succeeded",
            f"Validated {file_count} files ({total_bytes} bytes) and saved the build artifact.",
        )
        _update_build(build_id, "succeeded", artifact_path=str(artifact_path))
    except BuildCancelled:
        if current_stage:
            with connect() as connection:
                row = connection.execute(
                    "SELECT status FROM build_stages WHERE build_id = ? AND stage_name = ?",
                    (build_id, current_stage),
                ).fetchone()
            if row and row["status"] == "running":
                _finish_stage(build_id, current_stage, "cancelled", "Build cancelled by user.")
        _update_build(build_id, "cancelled")
    except (BuildFailure, SecretCryptoError, ArchiveValidationError, OSError, ValueError, zipfile.BadZipFile) as exc:
        stage = exc.stage if isinstance(exc, BuildFailure) and exc.stage else current_stage
        if stage:
            with connect() as connection:
                row = connection.execute(
                    "SELECT status FROM build_stages WHERE build_id = ? AND stage_name = ?",
                    (build_id, stage),
                ).fetchone()
            if row and row["status"] == "running":
                _finish_stage(
                    build_id,
                    stage,
                    "failed",
                    error=str(exc),
                    extra_secrets=secret_values,
                )
        _update_build(build_id, "failed", str(exc), extra_secrets=secret_values)
    except Exception as exc:
        if current_stage:
            _finish_stage(
                build_id,
                current_stage,
                "failed",
                error=f"Unexpected worker error: {exc}",
                extra_secrets=secret_values,
            )
        _update_build(
            build_id,
            "failed",
            f"Unexpected worker error: {exc}",
            extra_secrets=secret_values,
        )
    finally:
        if workspace and workspace.exists():
            shutil.rmtree(workspace, ignore_errors=True)
        state = "ready" if docker_ready else "docker_unavailable"
        message = "Worker is available." if docker_ready else "Docker engine is unavailable."
        _set_worker_status(state, message)


def _load_owner_cloudflare_credentials(owner_id: str) -> tuple[str, str] | None:
    with connect() as connection:
        row = connection.execute(
            """
            SELECT account_id, encrypted_token
            FROM provider_connections
            WHERE owner_id = ? AND provider = 'cloudflare' AND revoked_at IS NULL
            """,
            (owner_id,),
        ).fetchone()
    if row is None:
        return None
    token = decrypt_secret(row["encrypted_token"])
    return row["account_id"], token


def _run_deployment(deployment: Mapping[str, Any]) -> None:
    deployment_id = deployment["id"]
    try:
        with connect() as connection:
            row = connection.execute(
                """
                SELECT d.project_name, d.branch, d.build_id, b.status AS build_status,
                       b.artifact_path, p.owner_id
                FROM deployments d
                JOIN builds b ON b.id = d.build_id
                JOIN projects p ON p.id = b.project_id
                WHERE d.id = ?
                """,
                (deployment_id,),
            ).fetchone()
        if row is None or row["build_status"] != "succeeded" or not row["artifact_path"]:
            raise DeploymentFailure("A successful build artifact is required for deployment.")
        artifact = Path(row["artifact_path"])
        if not artifact.is_file() or artifact.resolve().parent != ARTIFACTS_DIR.resolve():
            raise DeploymentFailure("The validated build artifact is missing or invalid.")
        owner_creds = _load_owner_cloudflare_credentials(row["owner_id"])

        def heartbeat() -> None:
            _set_worker_status("ready", "Cloudflare Pages deployment is running.")

        url, log_text = deploy_artifact(
            artifact,
            row["project_name"],
            row["build_id"],
            heartbeat=heartbeat,
            environment="production" if row["branch"] == "production" else "preview",
            credentials=owner_creds,
        )
        verification = verify_deployment_url(url)
        verified_at = utc_now() if verification["verification_status"] == "verified" else None
        with connect() as connection:
            connection.execute(
                """
                UPDATE deployments
                SET status = 'succeeded',
                    finished_at = ?,
                    deployment_url = ?,
                    log_text = ?,
                    verification_status = ?,
                    http_status = ?,
                    verified_at = ?
                WHERE id = ?
                """,
                (
                    utc_now(),
                    url,
                    sanitize_log(log_text),
                    verification["verification_status"],
                    verification["http_status"],
                    verified_at,
                    deployment_id,
                ),
            )
    except DeploymentFailure as exc:
        with connect() as connection:
            connection.execute(
                """
                UPDATE deployments
                SET status = 'failed', finished_at = ?, error = ?, log_text = ?
                WHERE id = ?
                """,
                (utc_now(), sanitize_log(str(exc))[:500], sanitize_log(exc.log), deployment_id),
            )
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        with connect() as connection:
            connection.execute(
                """
                UPDATE deployments
                SET status = 'failed', finished_at = ?, error = ?, log_text = ''
                WHERE id = ?
                """,
                (utc_now(), sanitize_log(str(exc))[:500], deployment_id),
            )
    except Exception as exc:
        with connect() as connection:
            connection.execute(
                """
                UPDATE deployments
                SET status = 'failed', finished_at = ?, error = ?, log_text = ''
                WHERE id = ?
                """,
                (utc_now(), sanitize_log(f"Unexpected worker error: {exc}")[:500], deployment_id),
            )
    finally:
        with connect() as connection:
            worker = connection.execute("SELECT state FROM worker_status WHERE id = 1").fetchone()
        if worker is None or worker["state"] == "ready":
            _set_worker_status("ready", "Worker is available.")


def _run_loop(once: bool) -> None:
    initialize()
    _recover_interrupted_builds()
    _recover_interrupted_deployments()
    last_docker_check = 0.0
    last_retention_check = time.monotonic()
    docker_ready = False
    docker_message = "Checking Docker engine."
    while True:
        if time.monotonic() - last_docker_check >= DOCKER_CHECK_INTERVAL_SECONDS:
            docker_ready, docker_message = docker_available()
            last_docker_check = time.monotonic()
        if time.monotonic() - last_retention_check >= 3600:
            try:
                cleanup_old_build_files()
            except Exception:
                pass
            last_retention_check = time.monotonic()
        state = "ready" if docker_ready else "docker_unavailable"
        _set_worker_status(state, docker_message)
        build = _claim_build()
        if build is not None:
            _run_build(build, docker_ready)
            if once:
                return
            continue
        deployment = _claim_deployment()
        if deployment is not None:
            _run_deployment(deployment)
            if once:
                return
            continue
        if once:
            return
        time.sleep(POLL_INTERVAL_SECONDS)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the local DeployAI build worker.")
    parser.add_argument("--once", action="store_true", help="Process at most one queued build and exit.")
    args = parser.parse_args()
    try:
        _run_loop(args.once)
    except KeyboardInterrupt:
        _set_worker_status("offline", "Worker stopped.")


if __name__ == "__main__":
    main()
