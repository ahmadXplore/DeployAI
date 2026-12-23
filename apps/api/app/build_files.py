from collections.abc import Iterable
import os
import re
import zipfile
from pathlib import Path, PurePosixPath

from .analyzer import (
    MAX_FILE_BYTES,
    MAX_FILES,
    ArchiveValidationError,
    WINDOWS_INVALID_CHARS,
    WINDOWS_RESERVED_NAMES,
    _validate_archive,
)


MAX_LOG_BYTES = 512 * 1024
MAX_ARTIFACT_BYTES = 100 * 1024 * 1024
SECRET_PATTERNS = (
    (re.compile(r"(?i)(authorization:\s*bearer\s+)[^\s]+"), r"\1[REDACTED]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"\bgsk_[A-Za-z0-9_-]{20,}\b"), "[REDACTED_GROQ_API_KEY]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (
        re.compile(r"(?i)\b(password|secret|token|api[_-]?key)\s*[=:]\s*(['\"]?)[^\s,'\";]+"),
        r"\1=[REDACTED]",
    ),
)
EXCLUDED_DIRECTORIES = {".git", "node_modules", ".next", ".deployai"}


def sanitize_log(text: str, extra_secrets: Iterable[str] = ()) -> str:
    secrets = sorted(
        {secret for secret in extra_secrets if secret and len(secret) >= 3},
        key=len,
        reverse=True,
    )
    for secret in secrets:
        text = text.replace(secret, "[REDACTED]")
    for pattern, replacement in SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    encoded = text.encode("utf-8", errors="replace")
    if len(encoded) > MAX_LOG_BYTES:
        text = encoded[:MAX_LOG_BYTES].decode("utf-8", errors="ignore")
        text += "\n[log truncated at 512 KiB]\n"
    return text


def extract_project(data: bytes, destination: Path, source_directory: str | None) -> None:
    archive, _ = _validate_archive(data)
    destination.mkdir(parents=True, exist_ok=False)
    root = destination.resolve()
    prefix = f"{source_directory}/" if source_directory else ""
    try:
        for entry in archive.infolist():
            normalized = entry.filename.replace("\\", "/")
            if entry.is_dir() or (prefix and not normalized.startswith(prefix)):
                continue
            relative = normalized[len(prefix) :] if prefix else normalized
            parts = PurePosixPath(relative).parts
            if not parts or any(part in {"", ".", ".."} for part in parts):
                raise ArchiveValidationError("The ZIP contains an unsafe file path.")
            target = destination.joinpath(*parts)
            resolved = target.resolve()
            if not resolved.is_relative_to(root):
                raise ArchiveValidationError("The ZIP contains a file outside the build workspace.")
            target.parent.mkdir(parents=True, exist_ok=True)
            if any(parent.is_symlink() for parent in (target.parent, *target.parents) if parent != root.parent):
                raise ArchiveValidationError("Symbolic links are not allowed in uploaded ZIP files.")
            with archive.open(entry) as source, target.open("xb") as output:
                copied = 0
                while True:
                    chunk = source.read(64 * 1024)
                    if not chunk:
                        break
                    copied += len(chunk)
                    if copied > MAX_FILE_BYTES:
                        raise ArchiveValidationError("A file in the ZIP exceeds the 25 MB file-size limit.")
                    output.write(chunk)
    except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
        raise ArchiveValidationError("Could not safely prepare the ZIP workspace.") from exc
    finally:
        archive.close()


def create_artifact(output_directory: Path, destination: Path) -> tuple[int, int]:
    root = output_directory.resolve(strict=True)
    if not root.is_dir():
        raise ArchiveValidationError("The configured output path is not a directory.")
    total_bytes = 0
    file_count = 0
    seen_paths: dict[str, tuple[str, bool]] = {}
    root_html_files: list[Path] = []
    root_has_index = False
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as artifact:
        for current, directories, filenames in os.walk(root, followlinks=False):
            current_path = Path(current)
            safe_directories = []
            for name in directories:
                if name.casefold() in EXCLUDED_DIRECTORIES:
                    continue
                directory = current_path / name
                if directory.is_symlink():
                    raise ArchiveValidationError("Build output contains a symbolic link.")
                safe_directories.append(name)
            directories[:] = safe_directories
            for name in filenames:
                source = current_path / name
                if name.casefold().startswith(".env"):
                    continue
                if source.is_symlink():
                    raise ArchiveValidationError("Build output contains a symbolic link.")
                resolved = source.resolve(strict=True)
                if not resolved.is_relative_to(root):
                    raise ArchiveValidationError("Build output contains a file outside its output directory.")
                if current_path == root:
                    if name == "index.html":
                        root_has_index = True
                    elif name.casefold().endswith(".html"):
                        root_html_files.append(source)
                size = source.stat().st_size
                total_bytes += size
                file_count += 1
                if size > MAX_FILE_BYTES or total_bytes > MAX_ARTIFACT_BYTES:
                    raise ArchiveValidationError("Build artifacts exceed the 100 MB output limit.")
                if file_count > MAX_FILES:
                    raise ArchiveValidationError(f"Build output may contain at most {MAX_FILES} files.")
                parts = source.relative_to(root).parts
                if any(
                    not part
                    or part in {".", ".."}
                    or "\\" in part
                    or any(ord(char) < 32 or char in WINDOWS_INVALID_CHARS for char in part)
                    or part.endswith((".", " "))
                    or part.split(".", 1)[0].upper() in WINDOWS_RESERVED_NAMES
                    for part in parts
                ):
                    raise ArchiveValidationError("Build output contains a path unsafe for ZIP extraction.")
                relative = PurePosixPath(*parts).as_posix()
                for index in range(len(parts)):
                    entry_path = PurePosixPath(*parts[: index + 1]).as_posix()
                    is_directory = index < len(parts) - 1
                    canonical = entry_path.casefold()
                    existing = seen_paths.get(canonical)
                    if existing and existing != (entry_path, is_directory):
                        raise ArchiveValidationError("Build output contains colliding file paths.")
                    seen_paths[canonical] = (entry_path, is_directory)
                artifact.write(source, relative)
        if not root_has_index and root_html_files:
            homepage = min(root_html_files, key=lambda path: path.name.casefold())
            homepage_size = homepage.stat().st_size
            if file_count >= MAX_FILES or total_bytes + homepage_size > MAX_ARTIFACT_BYTES:
                raise ArchiveValidationError(
                    "Adding the generated index.html homepage would exceed the artifact size limit."
                )
            artifact.write(homepage, "index.html")
            file_count += 1
            total_bytes += homepage_size
    if file_count == 0:
        destination.unlink(missing_ok=True)
        raise ArchiveValidationError("The configured output directory contains no files.")
    return file_count, total_bytes
