import io
import tempfile
import unittest
import zipfile
from pathlib import Path

from app.analyzer import ArchiveValidationError, analyze_zip
from app.build_files import create_artifact, extract_project, sanitize_log


def make_zip(files: dict[str, str | bytes]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return output.getvalue()


class BuildFilesTests(unittest.TestCase):
    def test_extracts_only_the_detected_wrapper_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "source"
            extract_project(
                make_zip({"portfolio/index.html": "<h1>Hi</h1>", "readme.txt": "not in the wrapper"}),
                destination,
                "portfolio",
            )
            self.assertTrue((destination / "index.html").is_file())
            self.assertFalse((destination / "readme.txt").exists())

    def test_extracts_nested_alternate_html_entry_and_its_audio_assets(self) -> None:
        archive = make_zip(
            {
                "NewYear-main/site/Newyear.html": "<h1>Happy New Year</h1>",
                "NewYear-main/site/audio/song.mp3": b"audio bytes",
            }
        )
        analysis = analyze_zip(archive)
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "source"
            extract_project(archive, destination, analysis["source_directory"])
            self.assertTrue((destination / "Newyear.html").is_file())
            self.assertEqual((destination / "audio/song.mp3").read_bytes(), b"audio bytes")

    def test_rejects_traversal_before_extracting(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "source"
            with self.assertRaisesRegex(ArchiveValidationError, "unsafe file path"):
                extract_project(make_zip({"../outside.txt": "no"}), destination, None)
            self.assertFalse((Path(temporary) / "outside.txt").exists())

    def test_artifact_excludes_environment_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "dist"
            root.mkdir()
            (root / "index.html").write_text("<h1>Hi</h1>", encoding="utf-8")
            (root / ".env.production").write_text("API_KEY=not-for-artifact", encoding="utf-8")
            artifact_path = Path(temporary) / "artifact.zip"
            file_count, _ = create_artifact(root, artifact_path)
            with zipfile.ZipFile(artifact_path) as artifact:
                self.assertEqual(file_count, 1)
                self.assertEqual(artifact.namelist(), ["index.html"])

    def test_artifact_uses_single_alternate_html_as_the_site_homepage(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "dist"
            root.mkdir()
            homepage = root / "Newyear.html"
            homepage.write_text("<h1>Happy New Year</h1>", encoding="utf-8")
            (root / "audio").mkdir()
            (root / "audio" / "song.mp3").write_bytes(b"audio")
            artifact_path = Path(temporary) / "artifact.zip"

            create_artifact(root, artifact_path)

            with zipfile.ZipFile(artifact_path) as artifact:
                self.assertEqual(
                    set(artifact.namelist()),
                    {"Newyear.html", "audio/song.mp3", "index.html"},
                )
                self.assertEqual(artifact.read("index.html"), homepage.read_bytes())

    def test_redacts_credentials_and_limits_log_size(self) -> None:
        redacted = sanitize_log(
            "Authorization: Bearer abc123\nAPI_KEY=top-secret\ngsk_123456789012345678901234"
        )
        self.assertNotIn("abc123", redacted)
        self.assertNotIn("top-secret", redacted)
        self.assertNotIn("gsk_123456789012345678901234", redacted)
        self.assertIn("[REDACTED]", redacted)
        limited = sanitize_log("x" * (512 * 1024 + 20))
        self.assertLessEqual(len(limited.encode()), 512 * 1024 + 40)
        self.assertIn("log truncated", limited)


if __name__ == "__main__":
    unittest.main()
