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
from typing import Callable, Protocol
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
HOSTNAME_PATTERN = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)
IPV4_PATTERN = re.compile(r"^(?:\d{1,3}\.){3}\d{1,3}$")
VERIFY_TIMEOUT_SECONDS = 10
VERIFY_MAX_ATTEMPTS = 2


class DeploymentFailure(Exception):
    def __init__(self, message: str, log: str = ""):
        super().__init__(message)
        self.log = log


def cloudflare_status(credentials: tuple[str, str] | None = None) -> dict:
    if credentials is not None:
        account_id, token = credentials[0].strip(), credentials[1].strip()
        source = "byo"
    else:
        token = os.environ.get("DEPLOYAI_CLOUDFLARE_API_TOKEN", "").strip()
        account_id = os.environ.get("DEPLOYAI_CLOUDFLARE_ACCOUNT_ID", "").strip()
        source = "server"
    if not token or not account_id:
        return {
            "configured": False,
            "source": "none",
            "message": (
                "Set the Cloudflare Pages API token and account ID in the API and worker environments."
            ),
        }
    if not ACCOUNT_ID_PATTERN.fullmatch(account_id):
        return {
            "configured": False,
            "source": source,
            "message": "The Cloudflare account ID must be 32 hexadecimal characters.",
        }
    if not shutil.which("wrangler"):
        return {
            "configured": False,
            "source": source,
            "message": f"Install Wrangler {WRANGLER_VERSION} globally to enable Cloudflare Pages deployments.",
        }
    message = (
        "Personal Cloudflare Pages account is connected."
        if source == "byo"
        else "Cloudflare Pages deployments are ready."
    )
    return {"configured": True, "source": source, "message": message}


def validate_project_name(project_name: str) -> str:
    if not PROJECT_NAME_PATTERN.fullmatch(project_name):
        raise DeploymentFailure(
            "Enter a Cloudflare Pages project name using lowercase letters, numbers, and hyphens."
        )
    return project_name


def validate_hostname(hostname: str) -> str:
    cleaned = hostname.strip().lower().rstrip(".")
    if (
        not cleaned
        or len(cleaned) > 253
        or not HOSTNAME_PATTERN.fullmatch(cleaned)
        or IPV4_PATTERN.fullmatch(cleaned)
        or cleaned.endswith((".local", ".internal", ".localhost"))
    ):
        raise DeploymentFailure(
            "Enter a valid custom domain hostname (for example, app.example.com) without http:// or paths."
        )
    return cleaned


def cloudflare_api_credentials(credentials: tuple[str, str] | None = None) -> tuple[str, str]:
    if credentials is not None:
        account_id, token = credentials[0].strip(), credentials[1].strip()
    else:
        token = os.environ.get("DEPLOYAI_CLOUDFLARE_API_TOKEN", "").strip()
        account_id = os.environ.get("DEPLOYAI_CLOUDFLARE_ACCOUNT_ID", "").strip()
    if not token or not account_id:
        raise DeploymentFailure(
            "Set the Cloudflare Pages API token and account ID in the API and worker environments."
        )
    if not ACCOUNT_ID_PATTERN.fullmatch(account_id):
        raise DeploymentFailure("The Cloudflare account ID must be 32 hexadecimal characters.")
    return account_id, token


def verify_cloudflare_credentials(account_id: str, token: str) -> None:
    resolved_account, resolved_token = cloudflare_api_credentials((account_id, token))
    url = f"https://api.cloudflare.com/client/v4/accounts/{resolved_account}/pages/projects?per_page=1"
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {resolved_token}",
            "Content-Type": "application/json",
            "User-Agent": "DeployAI/0.3",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=PAGES_API_TIMEOUT_SECONDS) as response:
            body = response.read(1024 * 1024 + 1)
    except urllib.error.HTTPError as exc:
        raise DeploymentFailure(
            f"Cloudflare rejected those credentials (HTTP {exc.code}). Verify the Account ID and Pages: Edit token."
        ) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise DeploymentFailure("Could not reach the Cloudflare Pages API to verify credentials.") from None
    try:
        parsed = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise DeploymentFailure("Cloudflare returned an invalid verification response.") from None
    if not isinstance(parsed, dict) or parsed.get("success") is not True:
        raise DeploymentFailure("Cloudflare rejected the provided Pages API token.")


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
    if method in {"GET", "DELETE"}:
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
            "User-Agent": "DeployAI/0.3",
        },
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=PAGES_API_TIMEOUT_SECONDS) as response:
            response_body = response.read(1024 * 1024 + 1)
    except urllib.error.HTTPError as exc:
        if (method in {"GET", "DELETE"} and exc.code == 404) or (method == "POST" and exc.code == 409):
            return None
        raise DeploymentFailure(
            f"Cloudflare Pages project request failed (HTTP {exc.code}). "
            "Check that the API token has Pages: Edit permission."
        ) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise DeploymentFailure("Could not reach the Cloudflare Pages API.") from None

    if len(response_body) > 1024 * 1024:
        raise DeploymentFailure("Cloudflare returned an oversized Pages project response.")
    if method == "DELETE" and not response_body:
        return {}
    try:
        result = json.loads(response_body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise DeploymentFailure("Cloudflare returned an invalid Pages project response.") from None
    if not isinstance(result, dict) or result.get("success") is not True:
        raise DeploymentFailure("Cloudflare rejected the Pages project request.")
    if method == "DELETE":
        return {}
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
    credentials: tuple[str, str] | None = None,
) -> tuple[str, str]:
    validate_project_name(project_name)
    if environment not in {PREVIEW_ENVIRONMENT, PRODUCTION_ENVIRONMENT}:
        raise DeploymentFailure("Choose either a production or preview deployment.")
    status = cloudflare_status(credentials=credentials)
    if not status["configured"]:
        raise DeploymentFailure(status["message"])
    account_id, token = cloudflare_api_credentials(credentials=credentials)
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


def verify_deployment_url(url: str) -> dict:
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        return {
            "verification_status": "failed",
            "http_status": None,
            "error": "Invalid deployment URL scheme or hostname.",
        }

    last_error = "Health verification failed."
    for attempt in range(VERIFY_MAX_ATTEMPTS):
        request = urllib.request.Request(
            url,
            headers={"User-Agent": "DeployAI-Verifier/0.3"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=VERIFY_TIMEOUT_SECONDS) as response:
                status_code = getattr(response, "status", 200)
                if 200 <= status_code < 400:
                    return {
                        "verification_status": "verified",
                        "http_status": status_code,
                        "error": None,
                    }
                last_error = f"Site returned HTTP {status_code}."
        except urllib.error.HTTPError as exc:
            last_error = f"Site returned HTTP {exc.code}."
            if exc.code < 500:
                return {
                    "verification_status": "failed",
                    "http_status": exc.code,
                    "error": last_error,
                }
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = f"Could not reach deployed site: {exc}"
        if attempt + 1 < VERIFY_MAX_ATTEMPTS:
            time.sleep(1)

    return {
        "verification_status": "failed",
        "http_status": None,
        "error": sanitize_log(last_error)[:300],
    }


def _pages_domain_request(
    method: str,
    project_name: str,
    account_id: str,
    token: str,
    hostname: str | None = None,
    payload: dict | None = None,
) -> dict | None:
    encoded_project = urllib.parse.quote(project_name, safe="")
    base = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/pages/projects/{encoded_project}/domains"
    if hostname and method in {"GET", "DELETE"}:
        url = f"{base}/{urllib.parse.quote(hostname, safe='')}"
    else:
        url = base

    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        url,
        data=data,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "DeployAI/0.3",
        },
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=PAGES_API_TIMEOUT_SECONDS) as response:
            response_body = response.read(1024 * 1024 + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 404 and method in {"GET", "DELETE"}:
            return None
        detail = ""
        try:
            err_body = json.loads(exc.read(64 * 1024))
            errors = err_body.get("errors") if isinstance(err_body, dict) else None
            if isinstance(errors, list) and errors and isinstance(errors[0], dict):
                detail = str(errors[0].get("message") or "")
        except Exception:
            detail = ""
        message = f"Cloudflare Pages domain request failed (HTTP {exc.code})."
        if detail:
            message = f"{message} {sanitize_log(detail)[:200]}"
        raise DeploymentFailure(message) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise DeploymentFailure("Could not reach the Cloudflare Pages domain API.") from None

    if len(response_body) > 1024 * 1024:
        raise DeploymentFailure("Cloudflare returned an oversized domain response.")
    if not response_body:
        return {}
    try:
        result = json.loads(response_body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise DeploymentFailure("Cloudflare returned an invalid domain response.") from None
    if not isinstance(result, dict) or result.get("success") is not True:
        raise DeploymentFailure("Cloudflare rejected the Pages domain request.")
    domain = result.get("result")
    return domain if isinstance(domain, dict) else {}


def _normalize_domain_record(project_name: str, hostname: str, raw: dict) -> dict:
    provider_status = str(raw.get("status") or "pending").lower()
    verification_data = raw.get("verification_data")
    if not isinstance(verification_data, dict):
        verification_data = {}
    validation_data = raw.get("validation_data")
    if not isinstance(validation_data, dict):
        validation_data = {}

    ssl_status = str(raw.get("ssl_status") or raw.get("certificate_authority") or provider_status).lower()
    if provider_status == "active":
        verification_status = "active"
        ssl_status = "active"
        verification_error = None
    elif verification_data.get("error_message"):
        verification_status = "failed"
        verification_error = str(verification_data.get("error_message"))[:300]
    else:
        verification_status = "pending"
        verification_error = None

    records = {
        "cname_target": f"{project_name}.pages.dev",
        "validation_method": validation_data.get("method"),
        "txt_name": validation_data.get("txt_name"),
        "txt_value": validation_data.get("txt_value"),
    }
    return {
        "pages_project_name": project_name,
        "hostname": hostname,
        "cname_target": f"{project_name}.pages.dev",
        "provider_status": provider_status,
        "verification_status": verification_status,
        "ssl_status": ssl_status,
        "verification_data": records,
        "verification_error": verification_error,
    }


def add_pages_domain(
    project_name: str,
    hostname: str,
    credentials: tuple[str, str] | None = None,
) -> dict:
    validated_project = validate_project_name(project_name)
    validated_host = validate_hostname(hostname)
    account_id, token = cloudflare_api_credentials(credentials=credentials)
    _ensure_pages_project(validated_project, account_id, token)
    raw = _pages_domain_request(
        "POST",
        validated_project,
        account_id,
        token,
        payload={"name": validated_host},
    )
    return _normalize_domain_record(validated_project, validated_host, raw or {})


def get_pages_domain(
    project_name: str,
    hostname: str,
    credentials: tuple[str, str] | None = None,
) -> dict:
    validated_project = validate_project_name(project_name)
    validated_host = validate_hostname(hostname)
    account_id, token = cloudflare_api_credentials(credentials=credentials)
    raw = _pages_domain_request(
        "GET",
        validated_project,
        account_id,
        token,
        hostname=validated_host,
    )
    if raw is None:
        raise DeploymentFailure(
            f"Domain '{validated_host}' is not registered on Cloudflare Pages project '{validated_project}'."
        )
    return _normalize_domain_record(validated_project, validated_host, raw)


def remove_pages_domain(
    project_name: str,
    hostname: str,
    credentials: tuple[str, str] | None = None,
) -> None:
    validated_project = validate_project_name(project_name)
    validated_host = validate_hostname(hostname)
    account_id, token = cloudflare_api_credentials(credentials=credentials)
    _pages_domain_request(
        "DELETE",
        validated_project,
        account_id,
        token,
        hostname=validated_host,
    )


def delete_pages_project(
    project_name: str,
    credentials: tuple[str, str] | None = None,
) -> None:
    validated_project = validate_project_name(project_name)
    account_id, token = cloudflare_api_credentials(credentials=credentials)
    _pages_project_request("DELETE", validated_project, account_id, token)


class DeploymentProvider(Protocol):
    def deploy(
        self,
        artifact_path: Path,
        project_name: str,
        build_id: str,
        heartbeat: Callable[[], None] | None = None,
        environment: str = PREVIEW_ENVIRONMENT,
    ) -> tuple[str, str]: ...

    def verify_url(self, url: str) -> dict: ...

    def add_domain(self, project_name: str, hostname: str) -> dict: ...

    def get_domain(self, project_name: str, hostname: str) -> dict: ...

    def remove_domain(self, project_name: str, hostname: str) -> None: ...

    def delete_site(self, project_name: str) -> None: ...


class CloudflarePagesProvider:
    def deploy(
        self,
        artifact_path: Path,
        project_name: str,
        build_id: str,
        heartbeat: Callable[[], None] | None = None,
        environment: str = PREVIEW_ENVIRONMENT,
    ) -> tuple[str, str]:
        return deploy_artifact(
            artifact_path,
            project_name,
            build_id,
            heartbeat=heartbeat,
            environment=environment,
        )

    def verify_url(self, url: str) -> dict:
        return verify_deployment_url(url)

    def add_domain(self, project_name: str, hostname: str) -> dict:
        return add_pages_domain(project_name, hostname)

    def get_domain(self, project_name: str, hostname: str) -> dict:
        return get_pages_domain(project_name, hostname)

    def remove_domain(self, project_name: str, hostname: str) -> None:
        remove_pages_domain(project_name, hostname)

    def delete_site(self, project_name: str) -> None:
        delete_pages_project(project_name)


default_provider: DeploymentProvider = CloudflarePagesProvider()
