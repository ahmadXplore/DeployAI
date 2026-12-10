import io
import json
import re
import zipfile
from dataclasses import asdict, dataclass
from pathlib import PurePosixPath


MAX_ARCHIVE_BYTES = 20 * 1024 * 1024
MAX_FILES = 2_000
MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_COMPRESSION_RATIO = 100
MAX_PACKAGE_JSON_BYTES = 1024 * 1024
WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}
WINDOWS_INVALID_CHARS = set('<>:"|?*')


class ArchiveValidationError(ValueError):
    pass


@dataclass(frozen=True)
class BuildPlan:
    framework: str
    supported: bool
    package_manager: str | None
    install_command: str | None
    build_command: str | None
    output_directory: str
    confidence: float
    warnings: list[str]
    source_directory: str | None = None


def _validate_archive(data: bytes) -> tuple[zipfile.ZipFile, dict[str, zipfile.ZipInfo]]:
    if not data:
        raise ArchiveValidationError("The uploaded ZIP file is empty.")
    if len(data) > MAX_ARCHIVE_BYTES:
        raise ArchiveValidationError("ZIP files must be 20 MB or smaller.")

    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        entries = archive.infolist()
    except (OSError, zipfile.BadZipFile) as exc:
        raise ArchiveValidationError("The uploaded file is not a valid ZIP archive.") from exc

    if len(entries) > MAX_FILES:
        raise ArchiveValidationError(f"ZIP archives may contain at most {MAX_FILES} files.")

    total_size = 0
    by_name: dict[str, zipfile.ZipInfo] = {}
    seen_paths: set[str] = set()
    for entry in entries:
        normalized = entry.filename.replace("\\", "/")
        parts = normalized.rstrip("/").split("/")
        if (
            not normalized
            or normalized.startswith("/")
            or re.match(r"^[A-Za-z]:", normalized)
            or any(
                part in {"", ".", ".."}
                or part.endswith((".", " "))
                or any(ord(char) < 32 or char in WINDOWS_INVALID_CHARS for char in part)
                or part.split(".", 1)[0].upper() in WINDOWS_RESERVED_NAMES
                for part in parts
            )
        ):
            archive.close()
            raise ArchiveValidationError("The ZIP contains an unsafe file path.")
        canonical = normalized.rstrip("/").casefold()
        if canonical in seen_paths:
            archive.close()
            raise ArchiveValidationError("The ZIP contains duplicate file paths.")
        seen_paths.add(canonical)
        if (entry.external_attr >> 16) & 0o170000 == 0o120000:
            archive.close()
            raise ArchiveValidationError("Symbolic links are not allowed in uploaded ZIP files.")
        if entry.file_size > MAX_FILE_BYTES:
            archive.close()
            raise ArchiveValidationError("A file in the ZIP exceeds the 25 MB file-size limit.")
        total_size += entry.file_size
        if total_size > MAX_UNCOMPRESSED_BYTES:
            archive.close()
            raise ArchiveValidationError("The uncompressed ZIP contents exceed the 100 MB limit.")
        if entry.file_size and entry.compress_size == 0:
            archive.close()
            raise ArchiveValidationError("The ZIP contains an invalid compressed file.")
        if entry.compress_size and entry.file_size / entry.compress_size > MAX_COMPRESSION_RATIO:
            archive.close()
            raise ArchiveValidationError("The ZIP exceeds the allowed compression ratio.")
        by_name[normalized] = entry

    return archive, by_name


def analyze_zip(data: bytes) -> dict:
    archive, files = _validate_archive(data)
    try:
        actual_files = {name: entry for name, entry in files.items() if not entry.is_dir()}
        source_directory = _find_project_root(actual_files)
        if source_directory:
            prefix = f"{source_directory}/"
            files = {
                name[len(prefix) :]: entry
                for name, entry in actual_files.items()
                if name.startswith(prefix)
            }

        root_files = {PurePosixPath(name).name: entry for name, entry in files.items() if "/" not in name}
        package_entry = root_files.get("package.json")
        package = {}
        if package_entry:
            if package_entry.file_size > MAX_PACKAGE_JSON_BYTES:
                raise ArchiveValidationError("The root package.json exceeds the 1 MB limit.")
            try:
                package = json.loads(archive.read(package_entry))
            except (UnicodeDecodeError, json.JSONDecodeError, OSError, RuntimeError, zipfile.BadZipFile) as exc:
                raise ArchiveValidationError("The root package.json is invalid JSON.") from exc
            if not isinstance(package, dict):
                raise ArchiveValidationError("The root package.json must contain a JSON object.")

        result = asdict(_build_plan(files, package, archive))
        result["source_directory"] = source_directory
        scripts = package.get("scripts") or {}
        result["available_scripts"] = sorted(scripts) if isinstance(scripts, dict) else []
        return result
    finally:
        archive.close()


def _find_project_root(files: dict[str, zipfile.ZipInfo]) -> str | None:
    def is_project_entry(name: str) -> bool:
        return name == "package.json" or name.casefold().endswith(".html")

    if any("/" not in name and is_project_entry(name) for name in files):
        return None

    candidates: set[str] = set()
    for name in files:
        parts = PurePosixPath(name).parts
        for index in range(1, len(parts)):
            prefix = PurePosixPath(*parts[:index]).as_posix()
            if is_project_entry(parts[index]):
                candidates.add(prefix)

    if not candidates:
        return None
    shallowest_depth = min(candidate.count("/") for candidate in candidates)
    shallowest = [candidate for candidate in candidates if candidate.count("/") == shallowest_depth]
    return shallowest[0] if len(shallowest) == 1 else None


def _build_plan(files: dict[str, zipfile.ZipInfo], package: dict, archive: zipfile.ZipFile) -> BuildPlan:
    root_files = {PurePosixPath(name).name for name in files if "/" not in name}
    warnings: list[str] = []
    package_manager = None
    install_command = None
    build_command = None
    output_directory = "."

    if "pnpm-lock.yaml" in root_files:
        package_manager = "pnpm"
        install_command = "pnpm install --frozen-lockfile"
    elif "yarn.lock" in root_files:
        package_manager = "yarn"
        install_command = "yarn install --frozen-lockfile"
    elif "package-lock.json" in root_files or "npm-shrinkwrap.json" in root_files:
        package_manager = "npm"
        install_command = "npm ci"
    elif "package.json" in root_files:
        package_manager = "npm"
        install_command = "npm install"
        warnings.append("No lockfile was found; dependency versions may not be reproducible.")

    if "package.json" in root_files:
        dependencies = package.get("dependencies") or {}
        dev_dependencies = package.get("devDependencies") or {}
        scripts = package.get("scripts") or {}
        if not all(isinstance(value, dict) for value in (dependencies, dev_dependencies, scripts)):
            raise ArchiveValidationError("package.json dependencies and scripts must be JSON objects.")
        dependencies = {**dependencies, **dev_dependencies}
        if "next" in dependencies:
            next_config = next(
                (entry for name, entry in files.items() if name in {"next.config.js", "next.config.mjs", "next.config.ts"}),
                None,
            )
            config_text = ""
            if next_config:
                try:
                    if next_config.file_size <= MAX_PACKAGE_JSON_BYTES:
                        config_text = archive.read(next_config).decode("utf-8", errors="replace")
                except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
                    raise ArchiveValidationError("Could not read the Next.js configuration file.") from exc
            config_without_comments = re.sub(
                r"/\*.*?\*/|//[^\r\n]*", "", config_text, flags=re.DOTALL
            )
            is_static_export = bool(
                re.search(r"\boutput\s*:\s*['\"]export['\"]", config_without_comments)
            )
            if not is_static_export:
                warnings.append("Next.js is supported only when next.config sets output: 'export'.")
                return BuildPlan(
                    "nextjs", False, package_manager, install_command, None, "out", 0.65, warnings
                )
            build_command = _script_command(package_manager, scripts, "build")
            if not build_command:
                warnings.append("No build script was found in package.json.")
            return BuildPlan(
                "nextjs-static",
                bool(build_command),
                package_manager,
                install_command,
                build_command,
                "out",
                0.95 if build_command else 0.75,
                warnings,
            )

        if "vite" in dependencies and "react" in dependencies:
            build_command = _script_command(package_manager, scripts, "build")
            if not build_command:
                warnings.append("No build script was found in package.json.")
            return BuildPlan(
                "react-vite",
                bool(build_command),
                package_manager,
                install_command,
                build_command,
                "dist",
                0.95 if build_command else 0.75,
                warnings,
            )

        warnings.append("This JavaScript project is not in the initial supported framework set.")
        return BuildPlan(
            "unsupported-node-project",
            False,
            package_manager,
            install_command,
            None,
            "dist",
            0.6,
            warnings,
        )

    html_files = sorted(
        (name for name in root_files if name.casefold().endswith(".html")),
        key=str.casefold,
    )
    if html_files:
        if "index.html" not in html_files:
            warnings.append(
                f"No index.html was found; the page will be available at /{html_files[0]}. "
                "Rename it to index.html to use the site's root URL."
            )
        return BuildPlan(
            "static-html",
            True,
            None,
            None,
            None,
            ".",
            0.98 if "index.html" in html_files else 0.9,
            warnings,
        )

    warnings.append("No supported root entry point was found.")
    return BuildPlan("unsupported-project", False, None, None, None, ".", 0.3, warnings)


def _script_command(package_manager: str | None, scripts: dict, script: str) -> str | None:
    if script not in scripts:
        return None
    runner = package_manager or "npm"
    return f"{runner} run {script}"
