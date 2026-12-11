import io
import json
import unittest
import zipfile

from app.analyzer import ArchiveValidationError, analyze_zip


def make_zip(files: dict[str, bytes | str]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return output.getvalue()


class AnalyzeZipTests(unittest.TestCase):
    def test_detects_static_html(self) -> None:
        result = analyze_zip(make_zip({"index.html": "<h1>Hello</h1>"}))
        self.assertEqual(result["framework"], "static-html")
        self.assertTrue(result["supported"])
        self.assertEqual(result["output_directory"], ".")

    def test_detects_project_inside_single_wrapper_directory(self) -> None:
        result = analyze_zip(make_zip({"portfolio/index.html": "<h1>Hello</h1>"}))
        self.assertEqual(result["framework"], "static-html")
        self.assertEqual(result["source_directory"], "portfolio")

    def test_detects_non_index_html_inside_nested_github_archive_folders(self) -> None:
        result = analyze_zip(
            make_zip(
                {
                    "NewYear-main/README.md": "A simple New Year page.",
                    "NewYear-main/site/Newyear.html": "<h1>Happy New Year</h1>",
                    "NewYear-main/site/audio/song.mp3": b"audio",
                }
            )
        )
        self.assertEqual(result["framework"], "static-html")
        self.assertTrue(result["supported"])
        self.assertEqual(result["source_directory"], "NewYear-main/site")
        self.assertEqual(result["output_directory"], ".")
        self.assertIn("publish /Newyear.html as the homepage", result["warnings"][0])

    def test_detects_alternate_html_filename_at_archive_root(self) -> None:
        result = analyze_zip(make_zip({"Newyear.html": "<h1>Hello</h1>", "audio/song.mp3": b"audio"}))
        self.assertEqual(result["framework"], "static-html")
        self.assertTrue(result["supported"])
        self.assertIsNone(result["source_directory"])
        self.assertIn("publish /Newyear.html as the homepage", result["warnings"][0])

    def test_detects_vite_and_prefers_frozen_npm_install(self) -> None:
        package = json.dumps(
            {
                "dependencies": {"react": "^19.0.0", "vite": "^6.0.0"},
                "scripts": {"build": "vite build"},
            }
        )
        result = analyze_zip(
            make_zip({"package.json": package, "package-lock.json": "{}", "src/main.tsx": "export {}"})
        )
        self.assertEqual(result["framework"], "react-vite")
        self.assertEqual(result["install_command"], "npm ci")
        self.assertEqual(result["build_command"], "npm run build")
        self.assertEqual(result["output_directory"], "dist")

    def test_rejects_parent_path_before_any_extraction(self) -> None:
        with self.assertRaisesRegex(ArchiveValidationError, "unsafe file path"):
            analyze_zip(make_zip({"../outside.txt": "not safe"}))

    def test_rejects_windows_device_and_alternate_stream_paths(self) -> None:
        for path in ("CON.txt", "folder/NUL", "index.html:secret"):
            with self.subTest(path=path):
                with self.assertRaisesRegex(ArchiveValidationError, "unsafe file path"):
                    analyze_zip(make_zip({path: "not safe"}))

    def test_rejects_invalid_package_json(self) -> None:
        with self.assertRaisesRegex(ArchiveValidationError, "invalid JSON"):
            analyze_zip(make_zip({"package.json": "{broken"}))

    def test_reports_non_static_next_as_unsupported(self) -> None:
        package = json.dumps({"dependencies": {"next": "^15.0.0"}, "scripts": {"build": "next build"}})
        result = analyze_zip(make_zip({"package.json": package}))
        self.assertEqual(result["framework"], "nextjs")
        self.assertFalse(result["supported"])

    def test_requires_explicit_next_static_export(self) -> None:
        package = json.dumps({"dependencies": {"next": "^15.0.0"}, "scripts": {"build": "next build"}})
        result = analyze_zip(
            make_zip(
                {
                    "package.json": package,
                    "next.config.mjs": "const config = { output: 'export' }; export default config;",
                }
            )
        )
        self.assertEqual(result["framework"], "nextjs-static")
        self.assertTrue(result["supported"])
        self.assertEqual(result["output_directory"], "out")

    def test_ignores_next_static_export_in_comment(self) -> None:
        package = json.dumps({"dependencies": {"next": "^15.0.0"}, "scripts": {"build": "next build"}})
        result = analyze_zip(
            make_zip(
                {
                    "package.json": package,
                    "next.config.mjs": "// output: 'export'\nconst config = {}; export default config;",
                }
            )
        )
        self.assertFalse(result["supported"])

    def test_rejects_malformed_package_metadata_with_clear_error(self) -> None:
        with self.assertRaisesRegex(ArchiveValidationError, "must be JSON objects"):
            analyze_zip(make_zip({"package.json": '{"dependencies": "not-an-object"}'}))


if __name__ == "__main__":
    unittest.main()
