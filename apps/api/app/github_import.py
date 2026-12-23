import io
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from urllib.parse import urlsplit

from .analyzer import MAX_ARCHIVE_BYTES


GITHUB_API = "https://api.github.com"
MAX_METADATA_BYTES = 1024 * 1024
REQUEST_TIMEOUT_SECONDS = 20
OWNER_PATTERN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
REPOSITORY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
ALLOWED_REDIRECT_HOSTS = {"api.github.com", "codeload.github.com"}


class GitHubImportError(RuntimeError):
    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class RepositoryArchive:
    owner: str
    repository: str
    branch: str
    data: bytes
    commit_sha: str | None = None

    @property
    def canonical_url(self) -> str:
        return f"https://github.com/{self.owner}/{self.repository}"

    @property
    def filename(self) -> str:
        branch_part = re.sub(r"[^A-Za-z0-9_.-]", "-", self.branch)[:40]
        return f"github-{self.owner}-{self.repository}-{branch_part}.zip"[:120]


def _extract_zipball_commit_sha(data: bytes) -> str | None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for name in archive.namelist():
                top = name.split("/", 1)[0]
                match = re.search(r"-([0-9a-fA-F]{7,40})$", top)
                if match:
                    return match.group(1).lower()
                break
    except (zipfile.BadZipFile, OSError):
        pass
    return None


class _SafeGitHubRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        target = urlsplit(new_url)
        try:
            target_port = target.port
        except ValueError as exc:
            raise GitHubImportError("GitHub returned an unsafe archive redirect.", 502) from exc
        if (
            target.scheme != "https"
            or target.hostname not in ALLOWED_REDIRECT_HOSTS
            or target.username
            or target.password
            or target_port not in (None, 443)
        ):
            raise GitHubImportError("GitHub returned an unsafe archive redirect.", 502)
        return super().redirect_request(request, file_pointer, code, message, headers, new_url)


def _parse_repository_url(repository_url: str) -> tuple[str, str]:
    try:
        parsed = urlsplit(repository_url.strip())
        port = parsed.port
    except ValueError as exc:
        raise GitHubImportError("Enter a valid public GitHub repository URL.", 422) from exc
    if (
        parsed.scheme != "https"
        or parsed.hostname != "github.com"
        or parsed.username
        or parsed.password
        or port not in (None, 443)
        or parsed.query
        or parsed.fragment
    ):
        raise GitHubImportError("Use a repository URL in the form https://github.com/owner/repository.", 422)

    parts = [urllib.parse.unquote(part) for part in parsed.path.strip("/").split("/")]
    if len(parts) != 2 or not OWNER_PATTERN.fullmatch(parts[0]):
        raise GitHubImportError("Use a repository URL in the form https://github.com/owner/repository.", 422)
    repository = parts[1][:-4] if parts[1].endswith(".git") else parts[1]
    if (
        not REPOSITORY_PATTERN.fullmatch(repository)
        or repository in {".", ".."}
        or repository.endswith(".")
    ):
        raise GitHubImportError("The GitHub repository URL contains an invalid repository name.", 422)
    return parts[0], repository


def _validate_branch(branch: str | None) -> str | None:
    if branch is None or not branch.strip():
        return None
    value = branch.strip()
    if (
        len(value) > 200
        or value.startswith(("/", "-"))
        or value.endswith(("/", "."))
        or "//" in value
        or ".." in value
        or "@{" in value
        or value.endswith(".lock")
        or any(ord(character) < 32 or character in " ~^:?*[\\" for character in value)
    ):
        raise GitHubImportError("Enter a valid branch name.", 422)
    return value


def _open_github_url(url: str, maximum_bytes: int, not_found_message: str) -> tuple[bytes, object]:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "DeployAI-local",
        },
    )
    opener = urllib.request.build_opener(_SafeGitHubRedirectHandler())
    try:
        with opener.open(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            content_length = response.headers.get("Content-Length")
            if content_length:
                try:
                    if int(content_length) > maximum_bytes:
                        raise GitHubImportError(
                            "The GitHub repository archive exceeds the 20 MB import limit.", 413
                        )
                except ValueError as exc:
                    raise GitHubImportError("GitHub returned an invalid content length.", 502) from exc

            data = bytearray()
            while True:
                chunk = response.read(min(64 * 1024, maximum_bytes + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
                if len(data) > maximum_bytes:
                    raise GitHubImportError(
                        "The GitHub repository archive exceeds the 20 MB import limit.", 413
                    )
            headers = dict(response.headers.items())
            return bytes(data), headers
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise GitHubImportError(not_found_message, 404) from exc
        if exc.code == 403 and exc.headers.get("X-RateLimit-Remaining") == "0":
            raise GitHubImportError(
                "GitHub's public API rate limit was reached. Wait and try again later.", 429
            ) from exc
        if exc.code == 429:
            raise GitHubImportError("GitHub is rate limiting imports. Wait and try again later.", 429) from exc
        raise GitHubImportError(f"GitHub returned HTTP {exc.code} while importing the repository.") from exc
    except GitHubImportError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise GitHubImportError("Could not reach GitHub. Check your connection and try again.") from exc


def _validate_default_branch(data: bytes) -> str:
    try:
        metadata = json.loads(data)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise GitHubImportError("GitHub returned invalid repository metadata.") from exc
    if not isinstance(metadata, dict) or metadata.get("private"):
        raise GitHubImportError("Only public GitHub repositories can be imported.", 404)
    branch = metadata.get("default_branch")
    if not isinstance(branch, str) or not branch:
        raise GitHubImportError("GitHub did not provide a valid default branch.")
    validated_branch = _validate_branch(branch)
    if validated_branch is None:
        raise GitHubImportError("GitHub did not provide a valid default branch.")
    return validated_branch


def download_public_repository(repository_url: str, branch: str | None = None) -> RepositoryArchive:
    owner, repository = _parse_repository_url(repository_url)
    requested_branch = _validate_branch(branch)
    encoded_owner = urllib.parse.quote(owner, safe="")
    encoded_repository = urllib.parse.quote(repository, safe="")
    metadata_url = f"{GITHUB_API}/repos/{encoded_owner}/{encoded_repository}"
    metadata_bytes, _ = _open_github_url(
        metadata_url,
        MAX_METADATA_BYTES,
        "Repository was not found or is private. Only public repositories can be imported.",
    )
    default_branch = _validate_default_branch(metadata_bytes)
    resolved_branch = requested_branch or default_branch
    encoded_branch = urllib.parse.quote(resolved_branch, safe="")
    archive_url = (
        f"{GITHUB_API}/repos/{encoded_owner}/{encoded_repository}/zipball/{encoded_branch}"
    )
    archive_bytes, _ = _open_github_url(
        archive_url,
        MAX_ARCHIVE_BYTES,
        "The requested branch was not found in this public repository.",
    )
    return RepositoryArchive(
        owner,
        repository,
        resolved_branch,
        archive_bytes,
        commit_sha=_extract_zipball_commit_sha(archive_bytes),
    )
