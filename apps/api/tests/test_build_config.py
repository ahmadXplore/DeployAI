import io
import json
import unittest
import zipfile

from app.analyzer import ArchiveValidationError
from app.build_config import default_config, validate_config


def make_zip(files: dict[str, str]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return output.getvalue()


class BuildConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        package = {
            "dependencies": {"react": "^19.0.0", "vite": "^6.0.0"},
            "scripts": {"build": "vite build", "test": "vitest run", "preview": "vite preview"},
        }
        self.source = make_zip(
            {"package.json": json.dumps(package), "package-lock.json": "{}", "src/main.tsx": "export {}"}
        )

    def test_default_vite_config_uses_detected_scripts_and_output(self) -> None:
        from app.analyzer import analyze_zip

        config = default_config(analyze_zip(self.source))
        self.assertEqual(config["install_command"], "npm ci")
        self.assertEqual(config["build_script"], "build")
        self.assertEqual(config["output_directory"], "dist")
        self.assertIsNone(config["test_script"])

    def test_accepts_selected_package_scripts(self) -> None:
        config = validate_config(
            self.source,
            {
                "install_command": "npm ci",
                "build_script": "build",
                "test_script": "test",
                "output_directory": "dist",
            },
        )
        self.assertEqual(config["test_script"], "test")

    def test_rejects_shell_metacharacters_in_script_selection(self) -> None:
        with self.assertRaisesRegex(ArchiveValidationError, "valid build script"):
            validate_config(
                self.source,
                {
                    "install_command": "npm ci",
                    "build_script": "build && whoami",
                    "test_script": None,
                    "output_directory": "dist",
                },
            )

    def test_rejects_script_not_declared_in_package_json(self) -> None:
        with self.assertRaisesRegex(ArchiveValidationError, "not defined"):
            validate_config(
                self.source,
                {
                    "install_command": "npm ci",
                    "build_script": "missing",
                    "test_script": None,
                    "output_directory": "dist",
                },
            )

    def test_rejects_output_path_traversal_and_absolute_paths(self) -> None:
        for output_directory in ("../outside", "/tmp/out", r"..\outside"):
            with self.subTest(output_directory=output_directory):
                with self.assertRaisesRegex(ArchiveValidationError, "safe project-relative"):
                    validate_config(
                        self.source,
                        {
                            "install_command": "npm ci",
                            "build_script": "build",
                            "test_script": None,
                            "output_directory": output_directory,
                        },
                    )

    def test_static_html_keeps_empty_build_plan_valid(self) -> None:
        source = make_zip({"index.html": "<h1>Static</h1>"})
        config = validate_config(
            source,
            {
                "install_command": None,
                "build_script": None,
                "test_script": None,
                "output_directory": ".",
            },
        )
        self.assertIsNone(config["package_manager"])
        self.assertEqual(config["output_directory"], ".")


if __name__ == "__main__":
    unittest.main()
