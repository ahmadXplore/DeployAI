import json
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from typing import Callable
from urllib.parse import urlparse

from .analyzer import WINDOWS_INVALID_CHARS, WINDOWS_RESERVED_NAMES
from .build_files import MAX_ARTIFACT_BYTES, MAX_FILES, MAX_LOG_BYTES, sanitize_log


WRANGLER_VERSION = "4.172.1"
PREVIEW_BRANCH = "deployai-preview"
PRODUCTION_ENVIRONMENT = "production"
PREVIEW_ENVIRONMENT = "preview"
DEPLOYMENT_TIMEOUT_SECONDS = 15 * 60
PAGES_API_TIMEOUT_SECONDS = 30
PROJECT_NAME_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,56}[a-z0-9])?$")
ACCOUNT_ID_PATTERN = re.compile(r"^[a-fA-F0-9]{32}$")
PAGES_URL_PATTERN = re.compile(r"https://[a-zA-Z0-9.-]+\.pages\.dev\b")


class DeploymentFailure(Exception):
    def __init__(self, message: str, log: str = ""):
        super().__init__(message)
        self.log = log


def cloudflare_status() -> dict:
    token = os.environ.get("DEPLOYAI_CLOUDFLARE_API_TOKEN", "").strip()
    account_id = os.environ.get("DEPLOYAI_CLOUDFLARE_ACCOUNT_ID", "").strip()
    if not token or not account_id:
        return {
            "configured": False,
            "message": (
                "Set the Cloudflare Pages API token and account ID in the API and worker environments."
            ),
        }
    if not ACCOUNT_ID_PATTERN.fullmatch(account_id):
        return {"configured": False, "message": "The Cloudflare account ID must be 32 hexadecimal characters."}
    if not shutil.which("wrangler"):
        return {
            "configured": False,
            "message": f"Install Wrangler {WRANGLER_VERSION} globally to enable Cloudflare Pages deployments.",
        }
    return {"configured": True, "message": "Cloudflare Pages deployments are ready."}


def validate_project_name(project_name: str) -> str:
    if not PROJECT_NAME_PATTERN.fullmatch(project_name):
        raise DeploymentFailure(
            "Enter a Cloudflare Pages project name using lowercase letters, numbers, and hyphens."
        )
    return project_name


def _wrangler_entrypoint(executable: str) -> list[str]:
    if os.name != "nt" or Path(executable).suffix.lower() not in {".cmd", ".bat"}:
        return [executable]

    node = shutil.which("node")
    package_entry = Path(executable).resolve().parent / "node_modules" / "wrangler" / "bin" / "wrangler.js"
    if not node or not package_entry.is_file():
        raise DeploymentFailure(
            f"Wrangler {WRANGLER_VERSION} was not found in the global npm installation."
        )
    return [node, str(package_entry)]


def _extract_artifact(artifact_path: Path, destination: Path) -> None:
    if not artifact_path.is_file():
        raise DeploymentFailure("The validated build artifact is missing.")
    if artifact_path.stat().st_size > MAX_ARTIFACT_BYTES + 1024 * 1024:
        raise DeploymentFailure("The build artifact exceeds the deployment size limit.")

    destination.mkdir(parents=True, exist_ok=False)
    root = destination.resolve()
    total_size = 0
    file_count = 0
    seen_paths: set[str] = set()
    try:
        with zipfile.ZipFile(artifact_path) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_FILES:
                raise DeploymentFailure(f"Build artifacts may contain at most {MAX_FILES} files.")
            for entry in entries:
                if entry.is_dir():
                    continue
                relative = entry.filename
                parts = PurePosixPath(relative).parts
                if (
                    not relative
                    or "\\" in relative
                    or relative.startswith("/")
                    or any(
                        part in {"", ".", ".."}
                        or part.endswith((".", " "))
                        or any(ord(char) < 32 or char in WINDOWS_INVALID_CHARS for char in part)
                        or part.split(".", 1)[0].upper() in WINDOWS_RESERVED_NAMES
                        for part in parts
                    )
                ):
                    raise DeploymentFailure("The build artifact contains an unsafe path.")
                if parts[0].casefold() == "functions" or (
                    len(parts) == 1 and parts[0].casefold() == "_worker.js"
                ):
                    raise DeploymentFailure(
                        "Cloudflare Pages Functions are not enabled in this static-site deployment phase."
                    )
                canonical = relative.casefold()
                if canonical in seen_paths:
                    raise DeploymentFailure("The build artifact contains colliding paths.")
                seen_paths.add(canonical)
                if (entry.external_attr >> 16) & 0o170000 == 0o120000:
                    raise DeploymentFailure("Symbolic links are not allowed in build artifacts.")
                if entry.file_size > 25 * 1024 * 1024:
                    raise DeploymentFailure("A build artifact file exceeds the 25 MB file-size limit.")
                total_size += entry.file_size
                file_count += 1
                if total_size > MAX_ARTIFACT_BYTES or file_count > MAX_FILES:
                    raise DeploymentFailure("Build artifacts exceed the deployment size limit.")

                target = destination.joinpath(*parts)
                if not target.resolve().is_relative_to(root):
                    raise DeploymentFailure("The build artifact contains an unsafe path.")
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(entry) as source, target.open("xb") as output:
                    while True:
                        chunk = source.read(64 * 1024)
                        if not chunk:
                            break
                        output.write(chunk)
    except DeploymentFailure:
        raise
    except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
        raise DeploymentFailure("Could not safely read the validated build artifact.") from exc

    if file_count == 0:
        raise DeploymentFailure("The build artifact contains no files to deploy.")


def _command(
    executable: str,
    site_directory: Path,
    project_name: str,
    branch: str,
    build_id: str,
) -> list[str]:
    arguments = [
        "pages",
        "deploy",
        str(site_directory),
        "--project-name",
        project_name,
        "--branch",
        branch,
        "--commit-message",
        f"DeployAI build {build_id[:8]}",
    ]
    return [*_wrangler_entrypoint(executable), *arguments]


def _pages_project_request(
    method: str,
    project_name: str,
    account_id: str,
    token: str,
    payload: dict | None = None,
) -> dict | None:
    projects_url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/pages/projects"
    if method == "GET":
        project_path = urllib.parse.quote(project_name, safe="")
        url = f"{projects_url}/{project_path}"
    else:
        url = projects_url
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        url,
        data=data,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=PAGES_API_TIMEOUT_SECONDS) as response:
            response_body = response.read(1024 * 1024 + 1)
    except urllib.error.HTTPError as exc:
        if (method == "GET" and exc.code == 404) or (method == "POST" and exc.code == 409):
            return None
        raise DeploymentFailure(
            f"Cloudflare Pages project setup failed (HTTP {exc.code}). "
            "Check that the API token has Pages: Edit permission."
        ) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise DeploymentFailure("Could not reach the Cloudflare Pages API.") from None

    if len(response_body) > 1024 * 1024:
        raise DeploymentFailure("Cloudflare returned an oversized Pages project response.")
    try:
        result = json.loads(response_body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise DeploymentFailure("Cloudflare returned an invalid Pages project response.") from None
    if not isinstance(result, dict) or result.get("success") is not True:
        raise DeploymentFailure("Cloudflare rejected the Pages project setup request.")
    project = result.get("result")
    if not isinstance(project, dict):
        raise DeploymentFailure("Cloudflare returned no Pages project details.")
    return project


def _ensure_pages_project(project_name: str, account_id: str, token: str) -> tuple[str, str]:
    project = _pages_project_request("GET", project_name, account_id, token)
    if project is None:
        project = _pages_project_request(
            "POST",
            project_name,
            account_id,
            token,
            {"name": project_name, "production_branch": "main"},
        )
    if project is None:
        project = _pages_project_request("GET", project_name, account_id, token)
    if project is None:
        raise DeploymentFailure("Could not create or find the Cloudflare Pages project.")

    production_branch = project.get("production_branch")
    if not isinstance(production_branch, str) or not production_branch.strip():
        raise DeploymentFailure("The Cloudflare Pages project has no production branch configured.")
    subdomain = project.get("subdomain")
    if (
        isinstance(subdomain, str)
        and subdomain.endswith(".pages.dev")
        and re.fullmatch(r"[a-zA-Z0-9.-]+\.pages\.dev", subdomain)
    ):
        production_url = f"https://{subdomain}"
    else:
        production_url = f"https://{project_name}.pages.dev"
    return production_branch, production_url


def _deployment_url(output: str) -> str | None:
    for candidate in PAGES_URL_PATTERN.findall(output):
        parsed = urlparse(candidate)
        if parsed.scheme == "https" and parsed.hostname and parsed.hostname.endswith(".pages.dev"):
            return candidate.rstrip(".,)")
    return None


def deploy_artifact(
    artifact_path: Path,
    project_name: str,
    build_id: str,
    heartbeat: Callable[[], None] | None = None,
    environment: str = PREVIEW_ENVIRONMENT,
) -> tuple[str, str]:
    validate_project_name(project_name)
    if environment not in {PREVIEW_ENVIRONMENT, PRODUCTION_ENVIRONMENT}:
        raise DeploymentFailure("Choose either a production or preview deployment.")
    status = cloudflare_status()
    if not status["configured"]:
        raise DeploymentFailure(status["message"])
    account_id = os.environ["DEPLOYAI_CLOUDFLARE_ACCOUNT_ID"].strip()
    token = os.environ["DEPLOYAI_CLOUDFLARE_API_TOKEN"].strip()
    executable = shutil.which("wrangler")
    if not executable:
        raise DeploymentFailure("Wrangler is not installed.")

    with tempfile.TemporaryDirectory(prefix=f"deployai-deploy-{build_id[:8]}-") as temporary:
        workspace = Path(temporary)
        site_directory = workspace / "site"
        _extract_artifact(artifact_path, site_directory)
        production_branch, production_url = _ensure_pages_project(project_name, account_id, token)
        if environment == PRODUCTION_ENVIRONMENT:
            branch = production_branch
        else:
            branch = PREVIEW_BRANCH
            production_url = None
        command = _command(executable, site_directory, project_name, branch, build_id)
        child_environment = {
            key: value
            for key, value in os.environ.items()
            if key.upper()
            in {
                "PATH",
                "SYSTEMROOT",
                "WINDIR",
                "TEMP",
                "TMP",
                "USERPROFILE",
                "APPDATA",
                "LOCALAPPDATA",
                "HOME",
            }
        }
        child_environment["CLOUDFLARE_ACCOUNT_ID"] = account_id
        child_environment["CLOUDFLARE_API_TOKEN"] = token
        child_environment["CI"] = "1"
        exit_code, output = _run_wrangler(command, workspace, child_environment, token, heartbeat)
    output = output.replace(token, "[REDACTED_CLOUDFLARE_API_TOKEN]")
    log = sanitize_log(output)
    if exit_code:
        raise DeploymentFailure("Cloudflare Pages deployment failed. Check the deployment log.", log)
    url = production_url if production_url else _deployment_url(output)
    if not url:
        raise DeploymentFailure("Wrangler finished without returning a Cloudflare Pages URL.", log)
    return url, log[:MAX_LOG_BYTES]


def _run_wrangler(
    command: list[str],
    working_directory: Path,
    environment: dict[str, str],
    token: str,
    heartbeat: Callable[[], None] | None,
) -> tuple[int, str]:
    try:
        process = subprocess.Popen(
            command,
            cwd=working_directory,
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            bufsize=0,
        )
    except OSError as exc:
        raise DeploymentFailure("Could not start Wrangler to deploy to Cloudflare Pages.") from exc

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
    deadline = time.monotonic() + DEPLOYMENT_TIMEOUT_SECONDS
    last_heartbeat = time.monotonic()
    timed_out = False
    reader_finished = False
    try:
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

            if not timed_out and time.monotonic() > deadline:
                timed_out = True
                process.kill()
            if heartbeat and time.monotonic() - last_heartbeat >= 5:
                heartbeat()
                last_heartbeat = time.monotonic()
            if process.poll() is not None and reader_finished:
                break
        process.wait(timeout=5)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        while reader.is_alive():
            try:
                chunks.get(timeout=0.1)
            except queue.Empty:
                pass
        if process.stdout:
            process.stdout.close()
        reader.join(timeout=2)

    text = output.decode("utf-8", errors="replace").replace(token, "[REDACTED_CLOUDFLARE_API_TOKEN]")
    if truncated:
        text += "\n[log truncated at 512 KiB]\n"
    if timed_out:
        raise DeploymentFailure(
            f"Cloudflare deployment exceeded the {DEPLOYMENT_TIMEOUT_SECONDS // 60}-minute time limit.",
            sanitize_log(text),
        )
    return process.returncode or 0, sanitize_log(text)
