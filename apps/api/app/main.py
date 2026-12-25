import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from .ai_assistant import (
    AIRequestError,
    AIUnavailableError,
    diagnose_build,
    provider_status,
    suggest_build_config,
    summarize_project,
)
from .auth import current_owner_id, validate_auth_configuration
from .analyzer import ArchiveValidationError, MAX_ARCHIVE_BYTES, analyze_zip
from .build_config import default_config, validate_config
from .cloudflare import (
    PREVIEW_BRANCH,
    PRODUCTION_ENVIRONMENT,
    PREVIEW_ENVIRONMENT,
    DeploymentFailure,
    add_pages_domain,
    cloudflare_status,
    delete_pages_project,
    get_pages_domain,
    remove_pages_domain,
    validate_hostname,
    validate_project_name,
    verify_cloudflare_credentials,
)
from .crypto import SecretCryptoError, decrypt_secret, encrypt_secret, mask_secret
from .github_import import GitHubImportError, download_public_repository
from .rate_limit import enforce_rate_limit
from .retention import cleanup_old_build_files
from .storage import (
    ARTIFACTS_DIR,
    BUILD_SOURCES_DIR,
    DatabaseError,
    DatabaseIntegrityError,
    UPLOADS_DIR,
    connect,
    initialize,
    record_audit_event,
    utc_now,
)


web_origins = [
    origin.strip()
    for origin in os.environ.get(
        "DEPLOYAI_WEB_ORIGINS",
        "http://localhost:3000,http://127.0.0.1:3000",
    ).split(",")
    if origin.strip()
]
app = FastAPI(title="DeployAI API", version="0.3.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=web_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
)


class CreateProject(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class ImportGitHubProject(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    repository_url: str = Field(min_length=1, max_length=300)
    branch: str | None = Field(default=None, max_length=200)


class UpdateBuildConfig(BaseModel):
    install_command: str | None = Field(default=None, max_length=100)
    build_script: str | None = Field(default=None, max_length=64)
    test_script: str | None = Field(default=None, max_length=64)
    output_directory: str = Field(max_length=180)


class CreateDeployment(BaseModel):
    project_name: str = Field(min_length=1, max_length=58)
    environment: Literal["production", "preview"] = PREVIEW_ENVIRONMENT


class CreateDomain(BaseModel):
    pages_project_name: str = Field(min_length=1, max_length=58)
    hostname: str = Field(min_length=3, max_length=253)


class AIRequest(BaseModel):
    provider: Literal["ollama", "groq"]


class UpsertEnvVar(BaseModel):
    key: str = Field(min_length=1, max_length=128)
    value: str = Field(min_length=1, max_length=4096)
    environment: Literal["all", "production", "preview"] = "all"


class UpsertCloudflareConnection(BaseModel):
    account_id: str = Field(min_length=32, max_length=32)
    api_token: str = Field(min_length=10, max_length=512)
    label: str = Field(default="Personal Cloudflare", min_length=1, max_length=80)


COMMIT_SHA_PATTERN = re.compile(r"^[0-9a-fA-F]{7,40}$")
ZERO_COMMIT_SHA = "0" * 40
MAX_WEBHOOK_BODY_BYTES = 1024 * 1024


ENV_VAR_KEY_PATTERN = re.compile(r"^[A-Z_][A-Z0-9_]{0,127}$")
RESERVED_ENV_KEYS = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "SHELL",
        "PWD",
        "CI",
        "NODE_OPTIONS",
        "NODE_ENV",
        "LD_PRELOAD",
        "LD_LIBRARY_PATH",
        "DYLD_INSERT_LIBRARIES",
        "COREPACK_HOME",
        "COREPACK_ENABLE_DOWNLOAD_PROMPT",
        "NPM_CONFIG_CACHE",
    }
)
MAX_ENV_VARS_PER_PROJECT = 50


def _validate_env_var_input(key: str, value: str) -> tuple[str, str]:
    normalized_key = key.strip()
    if not ENV_VAR_KEY_PATTERN.fullmatch(normalized_key):
        raise HTTPException(
            status_code=400,
            detail="Variable keys must use uppercase letters, numbers, and underscores, starting with a letter or underscore.",
        )
    if normalized_key.upper() in RESERVED_ENV_KEYS:
        raise HTTPException(
            status_code=400,
            detail=f"'{normalized_key}' is reserved by the isolated build container.",
        )
    if any(ch in value for ch in ("\n", "\r", "\x00")):
        raise HTTPException(
            status_code=400,
            detail="Variable values cannot contain newlines or null bytes.",
        )
    return normalized_key, value


def _initialize() -> None:
    validate_auth_configuration()
    initialize()


def _valid_project_id(project_id: str) -> bool:
    return bool(re.fullmatch(r"[0-9a-fA-F-]{36}", project_id))


@app.on_event("startup")
def initialize_storage() -> None:
    _initialize()


@app.get("/health")
def health() -> dict:
    _initialize()
    with connect() as connection:
        worker = connection.execute("SELECT * FROM worker_status WHERE id = 1").fetchone()
    if worker is None:
        return {
            "status": "ok",
            "worker": {"state": "offline", "message": "Start the build worker."},
            "cloudflare": cloudflare_status(),
            "ai": provider_status(),
        }
    try:
        seen = datetime.fromisoformat(worker["last_seen"])
        if seen.tzinfo is None:
            seen = seen.replace(tzinfo=timezone.utc)
        if (datetime.now(timezone.utc) - seen).total_seconds() > 30:
            return {
                "status": "ok",
                "worker": {"state": "offline", "message": "Build worker heartbeat expired."},
                "cloudflare": cloudflare_status(),
                "ai": provider_status(),
            }
    except ValueError:
        return {
            "status": "ok",
            "worker": {"state": "offline", "message": "Invalid worker heartbeat."},
            "cloudflare": cloudflare_status(),
            "ai": provider_status(),
        }
    return {
        "status": "ok",
        "worker": {"state": worker["state"], "message": worker["message"]},
        "cloudflare": cloudflare_status(),
        "ai": provider_status(),
    }


@app.get("/api/v1/projects")
def list_projects(owner_id: str = Depends(current_owner_id)) -> list[dict]:
    _initialize()
    with connect() as connection:
        rows = connection.execute(
            """
            SELECT id, name, created_at, source_filename, analysis_json,
                   repository_url, default_branch, last_commit_sha, webhook_enabled
            FROM projects
            WHERE owner_id = ? ORDER BY created_at DESC
            """,
            (owner_id,),
        ).fetchall()
    return [_serialize_project(row) for row in rows]


@app.post("/api/v1/projects", status_code=201)
def create_project(
    payload: CreateProject,
    owner_id: str = Depends(current_owner_id),
) -> dict:
    _initialize()
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="Project name cannot be blank.")
    project_id = str(uuid.uuid4())
    created_at = utc_now()
    with connect() as connection:
        connection.execute(
            "INSERT INTO projects (id, owner_id, name, created_at) VALUES (?, ?, ?, ?)",
            (project_id, owner_id, name, created_at),
        )
    return {
        "id": project_id,
        "name": name,
        "created_at": created_at,
        "source_filename": None,
        "analysis": None,
        "build_config": None,
        "builds": [],
        "domains": [],
    }


@app.delete("/api/v1/projects/{project_id}")
def delete_project(project_id: str, owner_id: str = Depends(current_owner_id)) -> dict:
    _initialize()
    if not _valid_project_id(project_id):
        raise HTTPException(status_code=404, detail="Project not found.")

    allowed_roots = (
        UPLOADS_DIR.resolve(),
        BUILD_SOURCES_DIR.resolve(),
        ARTIFACTS_DIR.resolve(),
    )
    paths_to_unlink: list[Path] = []
    with connect() as connection:
        connection.begin_write()
        project = connection.execute(
            "SELECT id, name, source_path FROM projects WHERE id = ? AND owner_id = ? FOR UPDATE",
            (project_id, owner_id),
        ).fetchone()
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found.")

        active_build = connection.execute(
            "SELECT id FROM builds WHERE project_id = ? AND status IN ('queued', 'running') LIMIT 1",
            (project_id,),
        ).fetchone()
        if active_build:
            raise HTTPException(
                status_code=409,
                detail="Wait for active builds to finish or cancel them before deleting this project.",
            )

        active_deployment = connection.execute(
            """
            SELECT d.id FROM deployments d
            JOIN builds b ON b.id = d.build_id
            WHERE b.project_id = ? AND d.status IN ('queued', 'running')
            LIMIT 1
            """,
            (project_id,),
        ).fetchone()
        if active_deployment:
            raise HTTPException(
                status_code=409,
                detail="Wait for active deployments to finish before deleting this project.",
            )

        if project["source_path"]:
            paths_to_unlink.append(Path(project["source_path"]))
        build_rows = connection.execute(
            "SELECT source_path, artifact_path FROM builds WHERE project_id = ?",
            (project_id,),
        ).fetchall()
        for build_row in build_rows:
            if build_row["source_path"]:
                paths_to_unlink.append(Path(build_row["source_path"]))
            if build_row["artifact_path"]:
                paths_to_unlink.append(Path(build_row["artifact_path"]))

        connection.execute(
            "DELETE FROM projects WHERE id = ? AND owner_id = ?",
            (project_id, owner_id),
        )
        record_audit_event(
            connection,
            owner_id,
            "project.deleted",
            project_id=project_id,
            metadata={"name": project["name"]},
        )

    for candidate in paths_to_unlink:
        try:
            resolved = candidate.resolve()
            if any(resolved.parent == root for root in allowed_roots) and resolved.is_file():
                resolved.unlink(missing_ok=True)
        except OSError:
            pass
    return {"deleted": True, "id": project_id}


def _store_project_source(
    project_id: str,
    owner_id: str,
    data: bytes,
    analysis: dict,
    filename: str,
    *,
    project_name: str | None = None,
    created_at: str | None = None,
    repository_url: str | None = None,
    default_branch: str | None = None,
    last_commit_sha: str | None = None,
    preserve_existing_config: bool = False,
) -> tuple[str, dict]:
    safe_filename = Path(filename.replace("\\", "/")).name[:120] or "project.zip"
    destination = UPLOADS_DIR / f"{project_id}-{uuid.uuid4()}.zip"
    temporary = UPLOADS_DIR / f"{project_id}.{uuid.uuid4().hex}.tmp"
    config = default_config(analysis)
    try:
        temporary.write_bytes(data)
        temporary.replace(destination)
        with connect() as connection:
            if project_name is None:
                updated = connection.execute(
                    """
                    UPDATE projects
                    SET source_filename = ?,
                        source_path = ?,
                        analysis_json = ?,
                        repository_url = COALESCE(?, repository_url),
                        default_branch = COALESCE(?, default_branch),
                        last_commit_sha = COALESCE(?, last_commit_sha)
                    WHERE id = ? AND owner_id = ?
                    """,
                    (
                        safe_filename,
                        str(destination),
                        json.dumps(analysis),
                        repository_url,
                        default_branch,
                        last_commit_sha,
                        project_id,
                        owner_id,
                    ),
                )
                if updated.rowcount != 1:
                    raise DatabaseIntegrityError("Project not found.")
            else:
                connection.execute(
                    """
                    INSERT INTO projects (
                        id, owner_id, name, created_at, source_filename, source_path,
                        analysis_json, repository_url, default_branch, last_commit_sha
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        project_id,
                        owner_id,
                        project_name,
                        created_at or utc_now(),
                        safe_filename,
                        str(destination),
                        json.dumps(analysis),
                        repository_url,
                        default_branch,
                        last_commit_sha,
                    ),
                )
            existing_cfg = None
            if preserve_existing_config:
                existing_cfg = connection.execute(
                    "SELECT * FROM build_configs WHERE project_id = ?",
                    (project_id,),
                ).fetchone()
            if existing_cfg is None:
                connection.execute(
                    """
                    INSERT INTO build_configs
                        (project_id, install_command, build_script, test_script, output_directory, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(project_id) DO UPDATE SET
                        install_command = excluded.install_command,
                        build_script = excluded.build_script,
                        test_script = excluded.test_script,
                        output_directory = excluded.output_directory,
                        updated_at = excluded.updated_at
                    """,
                    (
                        project_id,
                        config["install_command"],
                        config["build_script"],
                        config["test_script"],
                        config["output_directory"],
                        utc_now(),
                    ),
                )
            else:
                config = dict(existing_cfg)
    except (OSError, DatabaseError, sqlite3.Error):
        temporary.unlink(missing_ok=True)
        destination.unlink(missing_ok=True)
        raise
    return safe_filename, config


def _normalize_idempotency_key(raw: str | None) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if len(cleaned) > 128 or any(ord(ch) < 32 for ch in cleaned):
        raise HTTPException(status_code=400, detail="Invalid Idempotency-Key header.")
    return cleaned


def _request_fingerprint(payload: object) -> str:
    serialized = json.dumps(payload, sort_keys=True, ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(serialized).hexdigest()


def _lookup_idempotency(
    connection,
    owner_id: str,
    scope: str,
    idempotency_key: str,
    fingerprint: str,
) -> dict | None:
    row = connection.execute(
        """
        SELECT request_hash, response_json
        FROM idempotency_keys
        WHERE owner_id = ? AND scope = ? AND idempotency_key = ?
        """,
        (owner_id, scope, idempotency_key),
    ).fetchone()
    if row is None:
        return None
    if row["request_hash"] != fingerprint:
        raise HTTPException(
            status_code=409,
            detail="Idempotency-Key was already used with a different request payload.",
        )
    return json.loads(row["response_json"])


def _store_idempotency(
    connection,
    owner_id: str,
    scope: str,
    idempotency_key: str,
    fingerprint: str,
    response_body: dict,
    status_code: int,
) -> None:
    connection.execute(
        """
        INSERT INTO idempotency_keys
            (owner_id, scope, idempotency_key, request_hash, response_json, status_code, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(owner_id, scope, idempotency_key) DO NOTHING
        """,
        (
            owner_id,
            scope,
            idempotency_key,
            fingerprint,
            json.dumps(response_body),
            status_code,
            utc_now(),
        ),
    )


@app.put("/api/v1/projects/{project_id}/source")
async def upload_source(
    project_id: str,
    request: Request,
    filename: str = "project.zip",
    owner_id: str = Depends(current_owner_id),
) -> dict:
    _initialize()
    enforce_rate_limit("upload", owner_id)
    if not _valid_project_id(project_id):
        raise HTTPException(status_code=404, detail="Project not found.")
    with connect() as connection:
        project = connection.execute(
            "SELECT id FROM projects WHERE id = ? AND owner_id = ?",
            (project_id, owner_id),
        ).fetchone()
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found.")

    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_ARCHIVE_BYTES:
                raise HTTPException(status_code=413, detail="ZIP files must be 20 MB or smaller.")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid Content-Length header.") from exc

    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > MAX_ARCHIVE_BYTES:
            raise HTTPException(status_code=413, detail="ZIP files must be 20 MB or smaller.")
    try:
        analysis = analyze_zip(bytes(data))
    except ArchiveValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        safe_filename, config = _store_project_source(
            project_id, owner_id, bytes(data), analysis, filename
        )
    except OSError as exc:
        raise HTTPException(status_code=500, detail="Could not store the uploaded project ZIP.") from exc
    except (DatabaseError, sqlite3.Error) as exc:
        raise HTTPException(status_code=500, detail="Could not save the project analysis.") from exc
    return {
        "project_id": project_id,
        "source_filename": safe_filename,
        "analysis": analysis,
        "build_config": config,
    }


@app.post("/api/v1/projects/github", status_code=201)
def import_github_project(
    payload: ImportGitHubProject,
    owner_id: str = Depends(current_owner_id),
) -> dict:
    _initialize()
    enforce_rate_limit("upload", owner_id)
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="Project name cannot be blank.")
    try:
        repository = download_public_repository(payload.repository_url, payload.branch)
    except GitHubImportError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    try:
        analysis = analyze_zip(repository.data)
    except ArchiveValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    project_id = str(uuid.uuid4())
    created_at = utc_now()
    repo_url = repository.canonical_url
    try:
        source_filename, config = _store_project_source(
            project_id,
            owner_id,
            repository.data,
            analysis,
            repository.filename,
            project_name=name,
            created_at=created_at,
            repository_url=repo_url,
            default_branch=repository.branch,
            last_commit_sha=repository.commit_sha,
        )
    except OSError as exc:
        raise HTTPException(status_code=500, detail="Could not store the GitHub repository archive.") from exc
    except (DatabaseError, sqlite3.Error) as exc:
        raise HTTPException(status_code=500, detail="Could not save the imported GitHub project.") from exc
    return {
        "id": project_id,
        "name": name,
        "created_at": created_at,
        "source_filename": source_filename,
        "analysis": analysis,
        "build_config": config,
        "builds": [],
        "domains": [],
        "env_vars": [],
        "repository_url": repo_url,
        "default_branch": repository.branch,
        "last_commit_sha": repository.commit_sha,
        "webhook_enabled": False,
    }


@app.put("/api/v1/projects/{project_id}/build-config")
def update_build_config(
    project_id: str,
    payload: UpdateBuildConfig,
    owner_id: str = Depends(current_owner_id),
) -> dict:
    _initialize()
    if not _valid_project_id(project_id):
        raise HTTPException(status_code=404, detail="Project not found.")
    with connect() as connection:
        connection.begin_write()
        project = connection.execute(
            "SELECT source_path FROM projects WHERE id = ? AND owner_id = ? FOR UPDATE",
            (project_id, owner_id),
        ).fetchone()
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found.")
        if not project["source_path"]:
            raise HTTPException(status_code=409, detail="Upload a source ZIP before configuring a build.")
        source_path = Path(project["source_path"])
        try:
            config = validate_config(source_path.read_bytes(), payload.dict())
        except OSError as exc:
            raise HTTPException(status_code=500, detail="Could not read the uploaded project source.") from exc
        except ArchiveValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        connection.execute(
            """
            INSERT INTO build_configs
                (project_id, install_command, build_script, test_script, output_directory, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(project_id) DO UPDATE SET
                install_command = excluded.install_command,
                build_script = excluded.build_script,
                test_script = excluded.test_script,
                output_directory = excluded.output_directory,
                updated_at = excluded.updated_at
            """,
            (
                project_id,
                config["install_command"],
                config["build_script"],
                config["test_script"],
                config["output_directory"],
                utc_now(),
            ),
        )
    return config


def _owner_cloudflare_credentials(owner_id: str) -> tuple[str, str] | None:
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
    return row["account_id"], decrypt_secret(row["encrypted_token"])


def _effective_cloudflare_status(owner_id: str) -> dict:
    owner_creds = _owner_cloudflare_credentials(owner_id)
    return (
        cloudflare_status(credentials=owner_creds)
        if owner_creds
        else cloudflare_status()
    )


def _enqueue_build_locked(
    connection,
    project,
    *,
    commit_sha: str | None = None,
) -> dict:
    project_id = project["id"]
    if not project["source_path"] or not project["analysis_json"]:
        raise HTTPException(status_code=409, detail="Upload and analyze a project ZIP before building.")
    analysis = json.loads(project["analysis_json"])
    if not analysis.get("supported"):
        raise HTTPException(status_code=422, detail="This project type is not supported by the build worker.")
    source_path = Path(project["source_path"])
    if not source_path.is_file():
        raise HTTPException(status_code=409, detail="The uploaded project ZIP is missing.")
    config = connection.execute(
        "SELECT * FROM build_configs WHERE project_id = ?", (project_id,)
    ).fetchone()
    if config is None:
        raise HTTPException(status_code=409, detail="Save a build plan before starting a build.")
    active = connection.execute(
        "SELECT id FROM builds WHERE project_id = ? AND status IN ('queued', 'running') LIMIT 1",
        (project_id,),
    ).fetchone()
    if active:
        raise HTTPException(status_code=409, detail="This project already has a queued or running build.")
    build_id = str(uuid.uuid4())
    created_at = utc_now()
    snapshot_path = BUILD_SOURCES_DIR / f"{build_id}.zip"
    config_snapshot = {
        "package_manager": analysis.get("package_manager"),
        "install_command": config["install_command"],
        "build_script": config["build_script"],
        "test_script": config["test_script"],
        "output_directory": config["output_directory"],
    }
    resolved_sha = commit_sha or (
        project["last_commit_sha"] if "last_commit_sha" in project.keys() else None
    )
    try:
        shutil.copyfile(source_path, snapshot_path)
        connection.execute(
            """
            INSERT INTO builds
                (id, project_id, status, created_at, source_path, analysis_json, config_json, commit_sha)
            VALUES (?, ?, 'queued', ?, ?, ?, ?, ?)
            """,
            (
                build_id,
                project_id,
                created_at,
                str(snapshot_path),
                project["analysis_json"],
                json.dumps(config_snapshot),
                resolved_sha,
            ),
        )
    except OSError as exc:
        snapshot_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail="Could not create an immutable build snapshot.") from exc
    except (DatabaseError, sqlite3.Error) as exc:
        snapshot_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail="Could not save the queued build.") from exc
    return {
        "id": build_id,
        "project_id": project_id,
        "status": "queued",
        "created_at": created_at,
        "commit_sha": resolved_sha,
    }


@app.post("/api/v1/projects/{project_id}/builds", status_code=202)
def create_build(
    project_id: str,
    owner_id: str = Depends(current_owner_id),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict:
    _initialize()
    enforce_rate_limit("build", owner_id)
    idem_key = _normalize_idempotency_key(idempotency_key)
    fingerprint = _request_fingerprint({"project_id": project_id})
    if not _valid_project_id(project_id):
        raise HTTPException(status_code=404, detail="Project not found.")
    with connect() as connection:
        connection.begin_write()
        if idem_key:
            cached = _lookup_idempotency(
                connection, owner_id, "build.create", idem_key, fingerprint
            )
            if cached is not None:
                return cached
        project = connection.execute(
            "SELECT * FROM projects WHERE id = ? AND owner_id = ? FOR UPDATE",
            (project_id, owner_id),
        ).fetchone()
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found.")
        result = _enqueue_build_locked(connection, project)
        if idem_key:
            _store_idempotency(
                connection, owner_id, "build.create", idem_key, fingerprint, result, 202
            )
        return result


@app.get("/api/v1/builds/{build_id}")
def get_build(build_id: str, owner_id: str = Depends(current_owner_id)) -> dict:
    if not _valid_project_id(build_id):
        raise HTTPException(status_code=404, detail="Build not found.")
    with connect() as connection:
        build = connection.execute(
            """
            SELECT b.* FROM builds b
            JOIN projects p ON p.id = b.project_id
            WHERE b.id = ? AND p.owner_id = ?
            """,
            (build_id, owner_id),
        ).fetchone()
        if build is None:
            raise HTTPException(status_code=404, detail="Build not found.")
        stages = connection.execute(
            "SELECT * FROM build_stages WHERE build_id = ? ORDER BY id", (build_id,)
        ).fetchall()
        deployments = connection.execute(
            "SELECT * FROM deployments WHERE build_id = ? ORDER BY created_at DESC LIMIT 10",
            (build_id,),
        ).fetchall()
    return _serialize_build(build, stages, deployments)


@app.post("/api/v1/projects/{project_id}/ai/summary")
def create_ai_summary(
    project_id: str,
    payload: AIRequest,
    owner_id: str = Depends(current_owner_id),
) -> dict:
    _initialize()
    enforce_rate_limit("ai", owner_id)
    if not _valid_project_id(project_id):
        raise HTTPException(status_code=404, detail="Project not found.")
    with connect() as connection:
        project = connection.execute(
            "SELECT analysis_json FROM projects WHERE id = ? AND owner_id = ?",
            (project_id, owner_id),
        ).fetchone()
        config = connection.execute(
            """
            SELECT install_command, build_script, test_script, output_directory
            FROM build_configs WHERE project_id = ?
            """,
            (project_id,),
        ).fetchone()
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    if not project["analysis_json"]:
        raise HTTPException(status_code=409, detail="Upload and analyze a project ZIP first.")
    try:
        summary = summarize_project(
            json.loads(project["analysis_json"]),
            dict(config) if config else None,
            payload.provider,
        )
    except AIUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except AIRequestError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"provider": payload.provider, "summary": summary}


@app.post("/api/v1/builds/{build_id}/ai/diagnosis")
def create_ai_diagnosis(
    build_id: str,
    payload: AIRequest,
    owner_id: str = Depends(current_owner_id),
) -> dict:
    _initialize()
    enforce_rate_limit("ai", owner_id)
    if not _valid_project_id(build_id):
        raise HTTPException(status_code=404, detail="Build not found.")
    with connect() as connection:
        build = connection.execute(
            """
            SELECT b.* FROM builds b
            JOIN projects p ON p.id = b.project_id
            WHERE b.id = ? AND p.owner_id = ?
            """,
            (build_id, owner_id),
        ).fetchone()
        if build is None:
            raise HTTPException(status_code=404, detail="Build not found.")
        if build["status"] != "failed":
            raise HTTPException(status_code=409, detail="AI diagnosis is available for failed builds only.")
        stages = connection.execute(
            "SELECT * FROM build_stages WHERE build_id = ? ORDER BY id", (build_id,)
        ).fetchall()
    if not build["analysis_json"] or not build["config_json"]:
        raise HTTPException(status_code=409, detail="This build is missing its analysis or configuration snapshot.")
    try:
        diagnosis = diagnose_build(
            json.loads(build["analysis_json"]),
            json.loads(build["config_json"]),
            dict(build),
            [dict(stage) for stage in stages],
            payload.provider,
        )
    except AIUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except AIRequestError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"provider": payload.provider, "diagnosis": diagnosis}


@app.post("/api/v1/builds/{build_id}/ai/suggest-config")
def create_ai_config_suggestion(
    build_id: str,
    payload: AIRequest,
    owner_id: str = Depends(current_owner_id),
) -> dict:
    _initialize()
    enforce_rate_limit("ai", owner_id)
    if not _valid_project_id(build_id):
        raise HTTPException(status_code=404, detail="Build not found.")
    with connect() as connection:
        build = connection.execute(
            """
            SELECT b.*, p.source_path AS project_source_path
            FROM builds b
            JOIN projects p ON p.id = b.project_id
            WHERE b.id = ? AND p.owner_id = ?
            """,
            (build_id, owner_id),
        ).fetchone()
        if build is None:
            raise HTTPException(status_code=404, detail="Build not found.")
        if build["status"] != "failed":
            raise HTTPException(
                status_code=409,
                detail="AI configuration repair suggestions are available for failed builds only.",
            )
        stages = connection.execute(
            "SELECT * FROM build_stages WHERE build_id = ? ORDER BY id", (build_id,)
        ).fetchall()
    if not build["analysis_json"] or not build["config_json"]:
        raise HTTPException(
            status_code=409,
            detail="This build is missing its analysis or configuration snapshot.",
        )
    source_file = build["source_path"] or build["project_source_path"]
    if not source_file or not Path(source_file).is_file():
        raise HTTPException(status_code=409, detail="Build source archive is unavailable.")

    current_config = json.loads(build["config_json"])
    try:
        raw_suggestion = suggest_build_config(
            json.loads(build["analysis_json"]),
            current_config,
            dict(build),
            [dict(stage) for stage in stages],
            payload.provider,
        )
    except AIUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except AIRequestError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    try:
        validated = validate_config(
            Path(source_file).read_bytes(),
            {
                "install_command": raw_suggestion.get("install_command"),
                "build_script": raw_suggestion.get("build_script"),
                "test_script": raw_suggestion.get("test_script"),
                "output_directory": raw_suggestion.get("output_directory"),
            },
        )
    except (ArchiveValidationError, OSError) as exc:
        raise HTTPException(
            status_code=422,
            detail=f"AI proposed an unsafe or invalid configuration: {exc}",
        ) from exc

    return {
        "provider": payload.provider,
        "project_id": build["project_id"],
        "rationale": raw_suggestion["rationale"],
        "current_config": {
            "install_command": current_config.get("install_command"),
            "build_script": current_config.get("build_script"),
            "test_script": current_config.get("test_script"),
            "output_directory": current_config.get("output_directory"),
        },
        "suggested_config": {
            "install_command": validated.get("install_command"),
            "build_script": validated.get("build_script"),
            "test_script": validated.get("test_script"),
            "output_directory": validated.get("output_directory"),
        },
        "requires_user_approval": True,
    }


@app.post("/api/v1/builds/{build_id}/cancel")
def cancel_build(build_id: str, owner_id: str = Depends(current_owner_id)) -> dict:
    if not _valid_project_id(build_id):
        raise HTTPException(status_code=404, detail="Build not found.")
    with connect() as connection:
        build = connection.execute(
            """
            SELECT b.* FROM builds b
            JOIN projects p ON p.id = b.project_id
            WHERE b.id = ? AND p.owner_id = ?
            """,
            (build_id, owner_id),
        ).fetchone()
        if build is None:
            raise HTTPException(status_code=404, detail="Build not found.")
        if build["status"] == "queued":
            connection.execute(
                "UPDATE builds SET status = 'cancelled', finished_at = ?, current_stage = NULL WHERE id = ?",
                (utc_now(), build_id),
            )
            status = "cancelled"
        elif build["status"] == "running":
            connection.execute("UPDATE builds SET cancel_requested = 1 WHERE id = ?", (build_id,))
            status = "cancelling"
        else:
            status = build["status"]
    return {"id": build_id, "status": status}


@app.post("/api/v1/builds/{build_id}/deployments", status_code=202)
def create_deployment(
    build_id: str,
    payload: CreateDeployment,
    owner_id: str = Depends(current_owner_id),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict:
    _initialize()
    enforce_rate_limit("deploy", owner_id)
    idem_key = _normalize_idempotency_key(idempotency_key)
    if not _valid_project_id(build_id):
        raise HTTPException(status_code=404, detail="Build not found.")
    try:
        project_name = validate_project_name(payload.project_name)
    except DeploymentFailure as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    fingerprint = _request_fingerprint(
        {"build_id": build_id, "project_name": project_name, "environment": payload.environment}
    )

    with connect() as connection:
        connection.begin_write()
        if idem_key:
            cached = _lookup_idempotency(
                connection, owner_id, "deployment.create", idem_key, fingerprint
            )
            if cached is not None:
                return cached
        build = connection.execute(
            """
            SELECT b.status, b.artifact_path FROM builds b
            JOIN projects p ON p.id = b.project_id
            WHERE b.id = ? AND p.owner_id = ? FOR UPDATE OF b
            """,
            (build_id, owner_id),
        ).fetchone()
        if build is None:
            raise HTTPException(status_code=404, detail="Build not found.")
        if build["status"] != "succeeded" or not build["artifact_path"]:
            raise HTTPException(status_code=409, detail="Only a successful build artifact can be deployed.")
        artifact = Path(build["artifact_path"])
        if not artifact.is_file() or artifact.resolve().parent != ARTIFACTS_DIR.resolve():
            raise HTTPException(status_code=409, detail="The validated build artifact is missing.")
        configuration = _effective_cloudflare_status(owner_id)
        if not configuration["configured"]:
            raise HTTPException(status_code=503, detail=configuration["message"])
        active = connection.execute(
            "SELECT id FROM deployments WHERE build_id = ? AND status IN ('queued', 'running') LIMIT 1",
            (build_id,),
        ).fetchone()
        if active:
            raise HTTPException(status_code=409, detail="This build already has a queued or running deployment.")
        deployment_id = str(uuid.uuid4())
        created_at = utc_now()
        deployment_branch = (
            PRODUCTION_ENVIRONMENT if payload.environment == PRODUCTION_ENVIRONMENT else PREVIEW_BRANCH
        )
        connection.execute(
            """
            INSERT INTO deployments
                (id, build_id, project_name, branch, status, created_at)
            VALUES (?, ?, ?, ?, 'queued', ?)
            """,
            (deployment_id, build_id, project_name, deployment_branch, created_at),
        )
        result = {
            "id": deployment_id,
            "build_id": build_id,
            "project_name": project_name,
            "branch": deployment_branch,
            "status": "queued",
            "created_at": created_at,
        }
        if idem_key:
            _store_idempotency(
                connection, owner_id, "deployment.create", idem_key, fingerprint, result, 202
            )
    return result


@app.post("/api/v1/deployments/{deployment_id}/rollback", status_code=202)
def rollback_deployment(
    deployment_id: str,
    owner_id: str = Depends(current_owner_id),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict:
    _initialize()
    enforce_rate_limit("deploy", owner_id)
    idem_key = _normalize_idempotency_key(idempotency_key)
    fingerprint = _request_fingerprint({"deployment_id": deployment_id})
    if not _valid_project_id(deployment_id):
        raise HTTPException(status_code=404, detail="Deployment not found.")

    with connect() as connection:
        connection.begin_write()
        if idem_key:
            cached = _lookup_idempotency(
                connection, owner_id, "deployment.rollback", idem_key, fingerprint
            )
            if cached is not None:
                return cached
        target = connection.execute(
            """
            SELECT d.id, d.build_id, d.project_name, d.branch, d.status AS deployment_status,
                   b.project_id, b.status AS build_status, b.artifact_path
            FROM deployments d
            JOIN builds b ON b.id = d.build_id
            JOIN projects p ON p.id = b.project_id
            WHERE d.id = ? AND p.owner_id = ? FOR UPDATE OF d
            """,
            (deployment_id, owner_id),
        ).fetchone()
        if target is None:
            raise HTTPException(status_code=404, detail="Deployment not found.")
        if target["deployment_status"] != "succeeded":
            raise HTTPException(
                status_code=409,
                detail="Only a previously succeeded deployment can be rolled back to.",
            )
        if target["build_status"] != "succeeded" or not target["artifact_path"]:
            raise HTTPException(
                status_code=409,
                detail="The build artifact for that deployment is unavailable.",
            )
        artifact = Path(target["artifact_path"])
        if not artifact.is_file() or artifact.resolve().parent != ARTIFACTS_DIR.resolve():
            raise HTTPException(
                status_code=409,
                detail="The validated build artifact for rollback is missing.",
            )
        configuration = _effective_cloudflare_status(owner_id)
        if not configuration["configured"]:
            raise HTTPException(status_code=503, detail=configuration["message"])

        active = connection.execute(
            """
            SELECT d.id FROM deployments d
            JOIN builds b ON b.id = d.build_id
            WHERE b.project_id = ? AND d.status IN ('queued', 'running')
            LIMIT 1
            """,
            (target["project_id"],),
        ).fetchone()
        if active:
            raise HTTPException(
                status_code=409,
                detail="This project already has a queued or running deployment.",
            )

        new_deployment_id = str(uuid.uuid4())
        created_at = utc_now()
        connection.execute(
            """
            INSERT INTO deployments
                (id, build_id, project_name, branch, status, created_at, rollback_from_deployment_id)
            VALUES (?, ?, ?, ?, 'queued', ?, ?)
            """,
            (
                new_deployment_id,
                target["build_id"],
                target["project_name"],
                target["branch"],
                created_at,
                deployment_id,
            ),
        )
        record_audit_event(
            connection,
            owner_id,
            "deployment.rollback",
            project_id=target["project_id"],
            metadata={
                "from_deployment_id": deployment_id,
                "to_deployment_id": new_deployment_id,
                "build_id": target["build_id"],
                "project_name": target["project_name"],
                "branch": target["branch"],
            },
        )
        result = {
            "id": new_deployment_id,
            "build_id": target["build_id"],
            "project_name": target["project_name"],
            "branch": target["branch"],
            "status": "queued",
            "created_at": created_at,
            "rollback_from_deployment_id": deployment_id,
        }
        if idem_key:
            _store_idempotency(
                connection, owner_id, "deployment.rollback", idem_key, fingerprint, result, 202
            )
    return result


@app.delete("/api/v1/projects/{project_id}/sites/{pages_project_name}")
def delete_live_site(
    project_id: str,
    pages_project_name: str,
    owner_id: str = Depends(current_owner_id),
) -> dict:
    _initialize()
    if not _valid_project_id(project_id):
        raise HTTPException(status_code=404, detail="Project not found.")
    try:
        site_name = validate_project_name(pages_project_name.strip())
    except DeploymentFailure as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    with connect() as connection:
        project = connection.execute(
            "SELECT id FROM projects WHERE id = ? AND owner_id = ?",
            (project_id, owner_id),
        ).fetchone()
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found.")

        known_deployment = connection.execute(
            """
            SELECT d.id FROM deployments d
            JOIN builds b ON b.id = d.build_id
            WHERE b.project_id = ? AND d.project_name = ?
            LIMIT 1
            """,
            (project_id, site_name),
        ).fetchone()
        known_domain = connection.execute(
            "SELECT id FROM domains WHERE project_id = ? AND pages_project_name = ? LIMIT 1",
            (project_id, site_name),
        ).fetchone()
        if known_deployment is None and known_domain is None:
            raise HTTPException(
                status_code=404,
                detail="No Cloudflare Pages site with this name is linked to this project.",
            )

        active = connection.execute(
            """
            SELECT d.id FROM deployments d
            JOIN builds b ON b.id = d.build_id
            WHERE b.project_id = ? AND d.project_name = ? AND d.status IN ('queued', 'running')
            LIMIT 1
            """,
            (project_id, site_name),
        ).fetchone()
        if active is not None:
            raise HTTPException(
                status_code=409,
                detail="Wait for active deployments to finish before deleting this live site.",
            )

    owner_creds = _owner_cloudflare_credentials(owner_id)
    try:
        if owner_creds:
            delete_pages_project(site_name, credentials=owner_creds)
        else:
            delete_pages_project(site_name)
    except DeploymentFailure as exc:
        status_code = 503 if "token and account ID" in str(exc) else 502
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc

    now = utc_now()
    with connect() as connection:
        connection.begin_write()
        connection.execute(
            """
            UPDATE deployments
            SET status = 'removed',
                deployment_url = NULL,
                verification_status = NULL,
                http_status = NULL,
                finished_at = COALESCE(finished_at, ?)
            WHERE project_name = ?
              AND build_id IN (SELECT id FROM builds WHERE project_id = ?)
            """,
            (now, site_name, project_id),
        )
        connection.execute(
            "DELETE FROM domains WHERE project_id = ? AND pages_project_name = ?",
            (project_id, site_name),
        )
        record_audit_event(
            connection,
            owner_id,
            "deployment.site_deleted",
            project_id=project_id,
            metadata={"pages_project_name": site_name},
        )
    return {"deleted": True, "project_id": project_id, "pages_project_name": site_name}


@app.get("/api/v1/projects/{project_id}/domains")
def list_domains(project_id: str, owner_id: str = Depends(current_owner_id)) -> list[dict]:
    _initialize()
    if not _valid_project_id(project_id):
        raise HTTPException(status_code=404, detail="Project not found.")
    with connect() as connection:
        project = connection.execute(
            "SELECT id FROM projects WHERE id = ? AND owner_id = ?",
            (project_id, owner_id),
        ).fetchone()
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found.")
        rows = connection.execute(
            "SELECT * FROM domains WHERE project_id = ? ORDER BY created_at DESC",
            (project_id,),
        ).fetchall()
    return [_serialize_domain(row) for row in rows]


@app.post("/api/v1/projects/{project_id}/domains", status_code=201)
def create_domain(
    project_id: str,
    payload: CreateDomain,
    owner_id: str = Depends(current_owner_id),
) -> dict:
    _initialize()
    if not _valid_project_id(project_id):
        raise HTTPException(status_code=404, detail="Project not found.")
    try:
        pages_project_name = validate_project_name(payload.pages_project_name.strip())
        hostname = validate_hostname(payload.hostname)
    except DeploymentFailure as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    with connect() as connection:
        project = connection.execute(
            "SELECT id FROM projects WHERE id = ? AND owner_id = ?",
            (project_id, owner_id),
        ).fetchone()
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found.")
        existing = connection.execute(
            "SELECT id FROM domains WHERE project_id = ? AND hostname = ?",
            (project_id, hostname),
        ).fetchone()
        if existing is not None:
            raise HTTPException(status_code=409, detail="This domain is already added to the project.")

    owner_creds = _owner_cloudflare_credentials(owner_id)
    try:
        registered = (
            add_pages_domain(pages_project_name, hostname, credentials=owner_creds)
            if owner_creds
            else add_pages_domain(pages_project_name, hostname)
        )
    except DeploymentFailure as exc:
        status_code = 503 if "token and account ID" in str(exc) else 502
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc

    domain_id = str(uuid.uuid4())
    now = utc_now()
    verified_at = now if registered["verification_status"] == "active" else None
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO domains (
                id, project_id, pages_project_name, hostname, cname_target,
                provider_status, verification_status, ssl_status,
                verification_data_json, verification_error, created_at, updated_at, verified_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                domain_id,
                project_id,
                pages_project_name,
                hostname,
                registered["cname_target"],
                registered["provider_status"],
                registered["verification_status"],
                registered["ssl_status"],
                json.dumps(registered["verification_data"]),
                registered["verification_error"],
                now,
                now,
                verified_at,
            ),
        )
        record_audit_event(
            connection,
            owner_id,
            "domain.added",
            project_id=project_id,
            metadata={"domain_id": domain_id, "hostname": hostname, "pages_project_name": pages_project_name},
        )
        row = connection.execute("SELECT * FROM domains WHERE id = ?", (domain_id,)).fetchone()
    return _serialize_domain(row)


@app.post("/api/v1/projects/{project_id}/domains/{domain_id}/verify")
def verify_domain(
    project_id: str,
    domain_id: str,
    owner_id: str = Depends(current_owner_id),
) -> dict:
    _initialize()
    if not _valid_project_id(project_id) or not _valid_project_id(domain_id):
        raise HTTPException(status_code=404, detail="Domain not found.")
    with connect() as connection:
        domain = connection.execute(
            """
            SELECT d.* FROM domains d
            JOIN projects p ON p.id = d.project_id
            WHERE d.id = ? AND d.project_id = ? AND p.owner_id = ?
            """,
            (domain_id, project_id, owner_id),
        ).fetchone()
    if domain is None:
        raise HTTPException(status_code=404, detail="Domain not found.")

    owner_creds = _owner_cloudflare_credentials(owner_id)
    try:
        refreshed = (
            get_pages_domain(
                domain["pages_project_name"],
                domain["hostname"],
                credentials=owner_creds,
            )
            if owner_creds
            else get_pages_domain(domain["pages_project_name"], domain["hostname"])
        )
    except DeploymentFailure as exc:
        status_code = 503 if "token and account ID" in str(exc) else 502
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc

    now = utc_now()
    verified_at = domain["verified_at"] or (now if refreshed["verification_status"] == "active" else None)
    with connect() as connection:
        connection.execute(
            """
            UPDATE domains
            SET provider_status = ?, verification_status = ?, ssl_status = ?,
                verification_data_json = ?, verification_error = ?, updated_at = ?, verified_at = ?
            WHERE id = ? AND project_id = ?
            """,
            (
                refreshed["provider_status"],
                refreshed["verification_status"],
                refreshed["ssl_status"],
                json.dumps(refreshed["verification_data"]),
                refreshed["verification_error"],
                now,
                verified_at,
                domain_id,
                project_id,
            ),
        )
        record_audit_event(
            connection,
            owner_id,
            "domain.verified",
            project_id=project_id,
            metadata={
                "domain_id": domain_id,
                "hostname": domain["hostname"],
                "verification_status": refreshed["verification_status"],
            },
        )
        row = connection.execute("SELECT * FROM domains WHERE id = ?", (domain_id,)).fetchone()
    return _serialize_domain(row)


@app.delete("/api/v1/projects/{project_id}/domains/{domain_id}")
def delete_domain(
    project_id: str,
    domain_id: str,
    owner_id: str = Depends(current_owner_id),
) -> dict:
    _initialize()
    if not _valid_project_id(project_id) or not _valid_project_id(domain_id):
        raise HTTPException(status_code=404, detail="Domain not found.")
    with connect() as connection:
        domain = connection.execute(
            """
            SELECT d.* FROM domains d
            JOIN projects p ON p.id = d.project_id
            WHERE d.id = ? AND d.project_id = ? AND p.owner_id = ?
            """,
            (domain_id, project_id, owner_id),
        ).fetchone()
    if domain is None:
        raise HTTPException(status_code=404, detail="Domain not found.")

    owner_creds = _owner_cloudflare_credentials(owner_id)
    try:
        if owner_creds:
            remove_pages_domain(
                domain["pages_project_name"],
                domain["hostname"],
                credentials=owner_creds,
            )
        else:
            remove_pages_domain(domain["pages_project_name"], domain["hostname"])
    except DeploymentFailure as exc:
        status_code = 503 if "token and account ID" in str(exc) else 502
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc

    with connect() as connection:
        connection.execute("DELETE FROM domains WHERE id = ? AND project_id = ?", (domain_id, project_id))
        record_audit_event(
            connection,
            owner_id,
            "domain.removed",
            project_id=project_id,
            metadata={"domain_id": domain_id, "hostname": domain["hostname"]},
        )
    return {"deleted": True, "id": domain_id}


@app.get("/api/v1/audit-events")
def list_audit_events(owner_id: str = Depends(current_owner_id)) -> list[dict]:
    _initialize()
    with connect() as connection:
        rows = connection.execute(
            """
            SELECT id, project_id, action, metadata_json, created_at
            FROM audit_events
            WHERE owner_id = ?
            ORDER BY created_at DESC
            LIMIT 50
            """,
            (owner_id,),
        ).fetchall()
    return [
        {
            "id": row["id"],
            "project_id": row["project_id"],
            "action": row["action"],
            "metadata": json.loads(row["metadata_json"]) if row["metadata_json"] else {},
            "created_at": row["created_at"],
        }
        for row in rows
    ]


@app.get("/api/v1/projects/{project_id}/env-vars")
def list_env_vars(
    project_id: str,
    owner_id: str = Depends(current_owner_id),
) -> list[dict]:
    _initialize()
    if not _valid_project_id(project_id):
        raise HTTPException(status_code=404, detail="Project not found.")
    with connect() as connection:
        project = connection.execute(
            "SELECT id FROM projects WHERE id = ? AND owner_id = ?",
            (project_id, owner_id),
        ).fetchone()
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found.")
        rows = connection.execute(
            """
            SELECT id, project_id, key, encrypted_value, environment, created_at, updated_at
            FROM environment_variables
            WHERE project_id = ?
            ORDER BY key ASC, environment ASC
            """,
            (project_id,),
        ).fetchall()
    return [_serialize_env_var(row) for row in rows]


@app.put("/api/v1/projects/{project_id}/env-vars")
def upsert_env_var(
    project_id: str,
    payload: UpsertEnvVar,
    owner_id: str = Depends(current_owner_id),
) -> dict:
    _initialize()
    if not _valid_project_id(project_id):
        raise HTTPException(status_code=404, detail="Project not found.")
    normalized_key, clean_value = _validate_env_var_input(payload.key, payload.value)
    try:
        encrypted = encrypt_secret(clean_value)
    except SecretCryptoError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    now = utc_now()
    with connect() as connection:
        project = connection.execute(
            "SELECT id FROM projects WHERE id = ? AND owner_id = ?",
            (project_id, owner_id),
        ).fetchone()
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found.")
        existing = connection.execute(
            """
            SELECT id FROM environment_variables
            WHERE project_id = ? AND key = ? AND environment = ?
            """,
            (project_id, normalized_key, payload.environment),
        ).fetchone()
        if existing is None:
            count_row = connection.execute(
                "SELECT COUNT(*) AS count FROM environment_variables WHERE project_id = ?",
                (project_id,),
            ).fetchone()
            if count_row and int(count_row["count"]) >= MAX_ENV_VARS_PER_PROJECT:
                raise HTTPException(
                    status_code=400,
                    detail=f"A project can store at most {MAX_ENV_VARS_PER_PROJECT} environment variables.",
                )
            env_id = str(uuid.uuid4())
            connection.execute(
                """
                INSERT INTO environment_variables
                    (id, project_id, key, encrypted_value, environment, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    env_id,
                    project_id,
                    normalized_key,
                    encrypted,
                    payload.environment,
                    now,
                    now,
                ),
            )
        else:
            env_id = existing["id"]
            connection.execute(
                """
                UPDATE environment_variables
                SET encrypted_value = ?, updated_at = ?
                WHERE id = ?
                """,
                (encrypted, now, env_id),
            )
        record_audit_event(
            connection,
            owner_id,
            "env_var.updated",
            project_id=project_id,
            metadata={"key": normalized_key, "environment": payload.environment},
        )
        saved = connection.execute(
            """
            SELECT id, project_id, key, encrypted_value, environment, created_at, updated_at
            FROM environment_variables
            WHERE id = ?
            """,
            (env_id,),
        ).fetchone()
    return _serialize_env_var(saved)


@app.delete("/api/v1/projects/{project_id}/env-vars/{env_id}")
def delete_env_var(
    project_id: str,
    env_id: str,
    owner_id: str = Depends(current_owner_id),
) -> dict:
    _initialize()
    if not _valid_project_id(project_id) or not _valid_project_id(env_id):
        raise HTTPException(status_code=404, detail="Environment variable not found.")
    with connect() as connection:
        row = connection.execute(
            """
            SELECT ev.id, ev.key, ev.environment
            FROM environment_variables ev
            JOIN projects p ON p.id = ev.project_id
            WHERE ev.id = ? AND ev.project_id = ? AND p.owner_id = ?
            """,
            (env_id, project_id, owner_id),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Environment variable not found.")
        connection.execute(
            "DELETE FROM environment_variables WHERE id = ? AND project_id = ?",
            (env_id, project_id),
        )
        record_audit_event(
            connection,
            owner_id,
            "env_var.deleted",
            project_id=project_id,
            metadata={"key": row["key"], "environment": row["environment"]},
        )
    return {"deleted": True, "id": env_id}


def _serialize_provider_connection(row) -> dict:
    try:
        masked = mask_secret(decrypt_secret(row["encrypted_token"]))
    except SecretCryptoError:
        masked = "••••"
    return {
        "id": row["id"],
        "provider": row["provider"],
        "account_id": row["account_id"],
        "masked_token": masked,
        "label": row["label"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "active": row["revoked_at"] is None,
    }


@app.get("/api/v1/provider-connections")
def list_provider_connections(owner_id: str = Depends(current_owner_id)) -> dict:
    _initialize()
    with connect() as connection:
        rows = connection.execute(
            """
            SELECT id, provider, account_id, encrypted_token, label, created_at, updated_at, revoked_at
            FROM provider_connections
            WHERE owner_id = ? AND revoked_at IS NULL
            ORDER BY updated_at DESC
            """,
            (owner_id,),
        ).fetchall()
    return {
        "connections": [_serialize_provider_connection(row) for row in rows],
        "effective_cloudflare": _effective_cloudflare_status(owner_id),
    }


@app.put("/api/v1/provider-connections/cloudflare")
def upsert_cloudflare_connection(
    payload: UpsertCloudflareConnection,
    owner_id: str = Depends(current_owner_id),
) -> dict:
    _initialize()
    account_id = payload.account_id.strip()
    token = payload.api_token.strip()
    label = payload.label.strip() or "Personal Cloudflare"
    try:
        verify_cloudflare_credentials(account_id, token)
    except DeploymentFailure as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        encrypted = encrypt_secret(token)
    except SecretCryptoError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    now = utc_now()
    with connect() as connection:
        existing = connection.execute(
            "SELECT id FROM provider_connections WHERE owner_id = ? AND provider = 'cloudflare'",
            (owner_id,),
        ).fetchone()
        if existing is None:
            conn_id = str(uuid.uuid4())
            connection.execute(
                """
                INSERT INTO provider_connections
                    (id, owner_id, provider, account_id, encrypted_token, label, created_at, updated_at, revoked_at)
                VALUES (?, ?, 'cloudflare', ?, ?, ?, ?, ?, NULL)
                """,
                (conn_id, owner_id, account_id, encrypted, label, now, now),
            )
        else:
            conn_id = existing["id"]
            connection.execute(
                """
                UPDATE provider_connections
                SET account_id = ?, encrypted_token = ?, label = ?, updated_at = ?, revoked_at = NULL
                WHERE id = ?
                """,
                (account_id, encrypted, label, now, conn_id),
            )
        record_audit_event(
            connection,
            owner_id,
            "provider.connected",
            metadata={"provider": "cloudflare", "account_id": account_id, "label": label},
        )
        saved = connection.execute(
            """
            SELECT id, provider, account_id, encrypted_token, label, created_at, updated_at, revoked_at
            FROM provider_connections WHERE id = ?
            """,
            (conn_id,),
        ).fetchone()
    return _serialize_provider_connection(saved)


@app.delete("/api/v1/provider-connections/{connection_id}")
def revoke_provider_connection(
    connection_id: str,
    owner_id: str = Depends(current_owner_id),
) -> dict:
    _initialize()
    if not _valid_project_id(connection_id):
        raise HTTPException(status_code=404, detail="Provider connection not found.")
    now = utc_now()
    with connect() as connection:
        row = connection.execute(
            """
            SELECT id, provider, account_id
            FROM provider_connections
            WHERE id = ? AND owner_id = ? AND revoked_at IS NULL
            """,
            (connection_id, owner_id),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Provider connection not found.")
        connection.execute(
            "UPDATE provider_connections SET revoked_at = ?, updated_at = ? WHERE id = ?",
            (now, now, connection_id),
        )
        record_audit_event(
            connection,
            owner_id,
            "provider.revoked",
            metadata={"provider": row["provider"], "account_id": row["account_id"]},
        )
    return {"revoked": True, "id": connection_id}


@app.post("/api/v1/projects/{project_id}/github/webhook")
def enable_github_webhook(
    project_id: str,
    owner_id: str = Depends(current_owner_id),
) -> dict:
    _initialize()
    if not _valid_project_id(project_id):
        raise HTTPException(status_code=404, detail="Project not found.")
    raw_secret = secrets.token_hex(32)
    try:
        encrypted = encrypt_secret(raw_secret)
    except SecretCryptoError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    with connect() as connection:
        project = connection.execute(
            "SELECT id, repository_url, default_branch FROM projects WHERE id = ? AND owner_id = ?",
            (project_id, owner_id),
        ).fetchone()
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found.")
        if not project["repository_url"]:
            raise HTTPException(
                status_code=409,
                detail="Webhooks are only available for projects imported from a GitHub repository.",
            )
        connection.execute(
            """
            UPDATE projects
            SET webhook_enabled = 1, encrypted_webhook_secret = ?
            WHERE id = ? AND owner_id = ?
            """,
            (encrypted, project_id, owner_id),
        )
        record_audit_event(
            connection,
            owner_id,
            "github_webhook.enabled",
            project_id=project_id,
            metadata={"repository_url": project["repository_url"], "branch": project["default_branch"]},
        )
    return {
        "project_id": project_id,
        "webhook_enabled": True,
        "webhook_path": f"/api/v1/webhooks/github/{project_id}",
        "secret": raw_secret,
        "branch": project["default_branch"],
    }


@app.delete("/api/v1/projects/{project_id}/github/webhook")
def disable_github_webhook(
    project_id: str,
    owner_id: str = Depends(current_owner_id),
) -> dict:
    _initialize()
    if not _valid_project_id(project_id):
        raise HTTPException(status_code=404, detail="Project not found.")
    with connect() as connection:
        project = connection.execute(
            "SELECT id FROM projects WHERE id = ? AND owner_id = ?",
            (project_id, owner_id),
        ).fetchone()
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found.")
        connection.execute(
            """
            UPDATE projects
            SET webhook_enabled = 0, encrypted_webhook_secret = NULL
            WHERE id = ? AND owner_id = ?
            """,
            (project_id, owner_id),
        )
        record_audit_event(
            connection,
            owner_id,
            "github_webhook.disabled",
            project_id=project_id,
        )
    return {"webhook_enabled": False, "project_id": project_id}


def _verify_github_signature(secret: str, body: bytes, header_signature: str | None) -> bool:
    if not header_signature or not header_signature.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header_signature.strip())


@app.post("/api/v1/webhooks/github/{project_id}", status_code=202)
async def receive_github_webhook(project_id: str, request: Request) -> dict:
    _initialize()
    if not _valid_project_id(project_id):
        raise HTTPException(status_code=404, detail="Webhook endpoint not found.")
    enforce_rate_limit("webhook", project_id)

    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_WEBHOOK_BODY_BYTES:
            raise HTTPException(status_code=413, detail="Webhook payload exceeds 1 MB.")
    raw_bytes = bytes(body)

    with connect() as connection:
        project = connection.execute(
            """
            SELECT id, owner_id, repository_url, default_branch, webhook_enabled, encrypted_webhook_secret
            FROM projects WHERE id = ?
            """,
            (project_id,),
        ).fetchone()
    if (
        project is None
        or not project["webhook_enabled"]
        or not project["encrypted_webhook_secret"]
        or not project["repository_url"]
    ):
        raise HTTPException(status_code=404, detail="Webhook endpoint not enabled.")

    try:
        webhook_secret = decrypt_secret(project["encrypted_webhook_secret"])
    except SecretCryptoError as exc:
        raise HTTPException(status_code=500, detail="Webhook secret could not be verified.") from exc

    signature = request.headers.get("X-Hub-Signature-256")
    if not _verify_github_signature(webhook_secret, raw_bytes, signature):
        raise HTTPException(status_code=401, detail="Invalid GitHub webhook signature.")

    delivery_id = (request.headers.get("X-GitHub-Delivery") or "").strip()[:128]
    if not delivery_id:
        raise HTTPException(status_code=400, detail="Missing X-GitHub-Delivery header.")
    event_type = (request.headers.get("X-GitHub-Event") or "push").strip()[:64]

    try:
        payload = json.loads(raw_bytes) if raw_bytes else {}
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON webhook payload.") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid JSON webhook payload.")

    with connect() as connection:
        seen = connection.execute(
            "SELECT delivery_id FROM webhook_deliveries WHERE delivery_id = ?",
            (delivery_id,),
        ).fetchone()
        if seen is not None:
            raise HTTPException(status_code=409, detail="Duplicate webhook delivery rejected.")

    if event_type == "ping":
        with connect() as connection:
            connection.execute(
                """
                INSERT INTO webhook_deliveries (delivery_id, project_id, event_type, commit_sha, received_at)
                VALUES (?, ?, ?, NULL, ?)
                """,
                (delivery_id, project_id, event_type, utc_now()),
            )
        return {"ok": True, "event": "ping", "delivery_id": delivery_id}

    if event_type != "push":
        with connect() as connection:
            connection.execute(
                """
                INSERT INTO webhook_deliveries (delivery_id, project_id, event_type, commit_sha, received_at)
                VALUES (?, ?, ?, NULL, ?)
                """,
                (delivery_id, project_id, event_type, utc_now()),
            )
        return {"ignored": True, "reason": f"Unhandled event '{event_type}'."}

    ref = str(payload.get("ref") or "")
    target_branch = project["default_branch"] or "main"
    if ref != f"refs/heads/{target_branch}":
        with connect() as connection:
            connection.execute(
                """
                INSERT INTO webhook_deliveries (delivery_id, project_id, event_type, commit_sha, received_at)
                VALUES (?, ?, ?, NULL, ?)
                """,
                (delivery_id, project_id, event_type, utc_now()),
            )
        return {"ignored": True, "reason": f"Push ref '{ref}' does not match '{target_branch}'."}

    after_sha = str(payload.get("after") or "").strip().lower()
    if after_sha == ZERO_COMMIT_SHA:
        return {"ignored": True, "reason": "Branch deletion event ignored."}
    commit_sha = after_sha if COMMIT_SHA_PATTERN.fullmatch(after_sha) else None

    try:
        repository = download_public_repository(project["repository_url"], target_branch)
        analysis = analyze_zip(repository.data)
    except (GitHubImportError, ArchiveValidationError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    final_sha = commit_sha or repository.commit_sha
    _store_project_source(
        project_id,
        project["owner_id"],
        repository.data,
        analysis,
        repository.filename,
        repository_url=project["repository_url"],
        default_branch=target_branch,
        last_commit_sha=final_sha,
        preserve_existing_config=True,
    )

    queued_build = None
    with connect() as connection:
        connection.begin_write()
        connection.execute(
            """
            INSERT INTO webhook_deliveries (delivery_id, project_id, event_type, commit_sha, received_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (delivery_id, project_id, event_type, final_sha, utc_now()),
        )
        fresh_project = connection.execute(
            "SELECT * FROM projects WHERE id = ? AND owner_id = ? FOR UPDATE",
            (project_id, project["owner_id"]),
        ).fetchone()
        if fresh_project and analysis.get("supported"):
            try:
                queued_build = _enqueue_build_locked(
                    connection,
                    fresh_project,
                    commit_sha=final_sha,
                )
            except HTTPException:
                queued_build = None
        record_audit_event(
            connection,
            project["owner_id"],
            "webhook.push_triggered",
            project_id=project_id,
            metadata={
                "delivery_id": delivery_id,
                "branch": target_branch,
                "commit_sha": final_sha,
                "build_id": queued_build["id"] if queued_build else None,
            },
        )
    return {
        "accepted": True,
        "delivery_id": delivery_id,
        "branch": target_branch,
        "commit_sha": final_sha,
        "build": queued_build,
    }


@app.post("/api/v1/system/cleanup")
def run_owner_storage_cleanup(owner_id: str = Depends(current_owner_id)) -> dict:
    _initialize()
    stats = cleanup_old_build_files(owner_id=owner_id)
    with connect() as connection:
        record_audit_event(
            connection,
            owner_id,
            "system.cleanup",
            metadata=stats,
        )
    return stats


@app.get("/api/v1/builds/{build_id}/artifacts")
def download_artifact(build_id: str, owner_id: str = Depends(current_owner_id)) -> FileResponse:
    if not _valid_project_id(build_id):
        raise HTTPException(status_code=404, detail="Build not found.")
    with connect() as connection:
        build = connection.execute(
            """
            SELECT b.artifact_path, b.status FROM builds b
            JOIN projects p ON p.id = b.project_id
            WHERE b.id = ? AND p.owner_id = ?
            """,
            (build_id, owner_id),
        ).fetchone()
    if build is None:
        raise HTTPException(status_code=404, detail="Build not found.")
    if build["status"] != "succeeded" or not build["artifact_path"]:
        raise HTTPException(status_code=409, detail="Build artifacts are not available.")
    artifact = Path(build["artifact_path"])
    if not artifact.is_file() or artifact.resolve().parent != ARTIFACTS_DIR.resolve():
        raise HTTPException(status_code=404, detail="Build artifact not found.")
    return FileResponse(artifact, media_type="application/zip", filename=f"deployai-build-{build_id}.zip")


def _serialize_project(row) -> dict:
    with connect() as connection:
        config = connection.execute(
            """
            SELECT install_command, build_script, test_script, output_directory, updated_at
            FROM build_configs WHERE project_id = ?
            """,
            (row["id"],),
        ).fetchone()
        builds = connection.execute(
            "SELECT * FROM builds WHERE project_id = ? ORDER BY created_at DESC LIMIT 5",
            (row["id"],),
        ).fetchall()
        build_stages = {
            build["id"]: connection.execute(
                "SELECT * FROM build_stages WHERE build_id = ? ORDER BY id", (build["id"],)
            ).fetchall()
            for build in builds
        }
        build_deployments = {
            build["id"]: connection.execute(
                "SELECT * FROM deployments WHERE build_id = ? ORDER BY created_at DESC LIMIT 10",
                (build["id"],),
            ).fetchall()
            for build in builds
        }
        domains = connection.execute(
            "SELECT * FROM domains WHERE project_id = ? ORDER BY created_at DESC",
            (row["id"],),
        ).fetchall()
        env_vars = connection.execute(
            """
            SELECT id, project_id, key, encrypted_value, environment, created_at, updated_at
            FROM environment_variables
            WHERE project_id = ?
            ORDER BY key ASC, environment ASC
            """,
            (row["id"],),
        ).fetchall()
    return {
        "id": row["id"],
        "name": row["name"],
        "created_at": row["created_at"],
        "source_filename": row["source_filename"],
        "analysis": json.loads(row["analysis_json"]) if row["analysis_json"] else None,
        "build_config": dict(config) if config else None,
        "builds": [
            _serialize_build(build, build_stages[build["id"]], build_deployments[build["id"]])
            for build in builds
        ],
        "domains": [_serialize_domain(domain) for domain in domains],
        "env_vars": [_serialize_env_var(item) for item in env_vars],
        "repository_url": row["repository_url"] if "repository_url" in row.keys() else None,
        "default_branch": row["default_branch"] if "default_branch" in row.keys() else None,
        "last_commit_sha": row["last_commit_sha"] if "last_commit_sha" in row.keys() else None,
        "webhook_enabled": bool(row["webhook_enabled"]) if "webhook_enabled" in row.keys() else False,
    }


def _serialize_env_var(row) -> dict:
    try:
        masked = mask_secret(decrypt_secret(row["encrypted_value"]))
    except SecretCryptoError:
        masked = "••••"
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "key": row["key"],
        "masked_value": masked,
        "environment": row["environment"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _serialize_domain(domain) -> dict:
    return {
        "id": domain["id"],
        "project_id": domain["project_id"],
        "pages_project_name": domain["pages_project_name"],
        "hostname": domain["hostname"],
        "cname_target": domain["cname_target"],
        "provider_status": domain["provider_status"],
        "verification_status": domain["verification_status"],
        "ssl_status": domain["ssl_status"],
        "verification_data": (
            json.loads(domain["verification_data_json"])
            if domain["verification_data_json"]
            else {}
        ),
        "verification_error": domain["verification_error"],
        "created_at": domain["created_at"],
        "updated_at": domain["updated_at"],
        "verified_at": domain["verified_at"],
    }


def _serialize_build(build, stages, deployments) -> dict:
    artifact_path = build["artifact_path"]
    artifact_available = bool(
        build["status"] == "succeeded"
        and artifact_path
        and Path(artifact_path).is_file()
        and Path(artifact_path).resolve().parent == ARTIFACTS_DIR.resolve()
    )
    return {
        "id": build["id"],
        "project_id": build["project_id"],
        "status": build["status"],
        "current_stage": build["current_stage"],
        "created_at": build["created_at"],
        "started_at": build["started_at"],
        "finished_at": build["finished_at"],
        "cancel_requested": bool(build["cancel_requested"]),
        "error": build["error"],
        "commit_sha": build["commit_sha"] if "commit_sha" in build.keys() else None,
        "artifact_available": artifact_available,
        "artifact_url": f"/api/v1/builds/{build['id']}/artifacts" if artifact_available else None,
        "deployments": [
            {
                "id": deployment["id"],
                "project_name": deployment["project_name"],
                "branch": deployment["branch"],
                "status": deployment["status"],
                "created_at": deployment["created_at"],
                "finished_at": deployment["finished_at"],
                "deployment_url": deployment["deployment_url"],
                "error": deployment["error"],
                "log": deployment["log_text"],
                "verification_status": deployment["verification_status"],
                "http_status": deployment["http_status"],
                "verified_at": deployment["verified_at"],
                "rollback_from_deployment_id": deployment["rollback_from_deployment_id"],
            }
            for deployment in deployments
        ],
        "stages": [
            {
                "name": stage["stage_name"],
                "status": stage["status"],
                "started_at": stage["started_at"],
                "finished_at": stage["finished_at"],
                "exit_code": stage["exit_code"],
                "log": stage["log_text"],
                "error": stage["error"],
            }
            for stage in stages
        ],
    }
