import io
import json
import re
import zipfile
from pathlib import PurePosixPath

from .analyzer import ArchiveValidationError, analyze_zip


SCRIPT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:_-]{0,63}$")
MAX_OUTPUT_DIRECTORY_LENGTH = 180


def default_config(analysis: dict) -> dict:
    build_command = analysis.get("build_command")
    build_script = build_command.rsplit(" ", 1)[-1] if build_command else None
    return {
        "install_command": analysis.get("install_command"),
        "build_script": build_script,
        "test_script": None,
        "output_directory": analysis.get("output_directory", "."),
    }


def validate_config(archive_data: bytes, proposed: dict) -> dict:
    analysis = analyze_zip(archive_data)
    if not analysis["supported"]:
        raise ArchiveValidationError("This project type is not supported by the build worker.")

    package_manager = analysis["package_manager"]
    install_command = proposed.get("install_command")
    if package_manager is None:
        if install_command not in (None, ""):
            raise ArchiveValidationError("Static HTML projects do not use an install command.")
        install_command = None
    else:
        allowed_install_commands = {
            "npm": {"npm ci", "npm install"},
            "pnpm": {"pnpm install --frozen-lockfile", "pnpm install"},
            "yarn": {"yarn install --frozen-lockfile", "yarn install"},
        }.get(package_manager, set())
        if install_command not in allowed_install_commands:
            raise ArchiveValidationError("Choose an allowed install command for the detected package manager.")

    package, scripts = _read_package_scripts(archive_data, analysis.get("source_directory"))
    if package_manager is None:
        if proposed.get("build_script") or proposed.get("test_script"):
            raise ArchiveValidationError("Static HTML projects cannot configure package scripts.")
        build_script = None
        test_script = None
    else:
        build_script = _validate_script(proposed.get("build_script"), scripts, "Build")
        test_script = _validate_script(proposed.get("test_script"), scripts, "Test", optional=True)
    if analysis["framework"] in {"react-vite", "nextjs-static"} and not build_script:
        raise ArchiveValidationError("A build script is required for this framework.")
    output_directory = _validate_output_directory(proposed.get("output_directory"))
    if analysis["framework"] == "react-vite" and output_directory == ".":
        raise ArchiveValidationError("React + Vite output must be a subdirectory, such as dist.")
    if analysis["framework"] == "nextjs-static" and output_directory == ".":
        raise ArchiveValidationError("Next.js static export output must be a subdirectory, such as out.")
    return {
        "package_manager": package_manager,
        "install_command": install_command,
        "build_script": build_script,
        "test_script": test_script,
        "output_directory": output_directory,
    }


def _read_package_scripts(archive_data: bytes, source_directory: str | None) -> tuple[dict | None, dict]:
    try:
        with zipfile.ZipFile(io.BytesIO(archive_data)) as archive:
            prefix = f"{source_directory}/" if source_directory else ""
            package_path = f"{prefix}package.json"
            try:
                package = json.loads(archive.read(package_path))
            except KeyError:
                return None, {}
    except (OSError, zipfile.BadZipFile, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ArchiveValidationError("Could not read the project package metadata.") from exc
    if not isinstance(package, dict):
        raise ArchiveValidationError("The root package.json must contain a JSON object.")
    scripts = package.get("scripts") or {}
    if not isinstance(scripts, dict) or any(not isinstance(key, str) for key in scripts):
        raise ArchiveValidationError("package.json scripts must be a JSON object.")
    return package, scripts


def _validate_script(value: object, scripts: dict, label: str, optional: bool = False) -> str | None:
    if optional and value in (None, ""):
        return None
    if not isinstance(value, str) or not SCRIPT_NAME.fullmatch(value):
        raise ArchiveValidationError(f"Choose a valid {label.lower()} script from package.json.")
    if value not in scripts:
        raise ArchiveValidationError(f"The selected {label.lower()} script is not defined in package.json.")
    return value


def _validate_output_directory(value: object) -> str:
    if not isinstance(value, str) or len(value) > MAX_OUTPUT_DIRECTORY_LENGTH:
        raise ArchiveValidationError("Output directory must be a relative path under 180 characters.")
    normalized = value.replace("\\", "/")
    if value == ".":
        return "."
    path = PurePosixPath(normalized)
    if (
        not normalized
        or normalized.startswith("/")
        or path.is_absolute()
        or ":" in normalized
        or any(part in {"", ".", ".."} for part in normalized.split("/"))
        or normalized.startswith(".")
    ):
        raise ArchiveValidationError("Output directory must be a safe project-relative path.")
    return normalized
