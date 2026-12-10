import io
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

import app.storage as storage
from app import main
from app.github_import import GitHubImportError, RepositoryArchive


def _static_site_archive() -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("demo-main/index.html", "<h1>Imported</h1>")
    return output.getvalue()


class GitHubImportAPITests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        self.uploads = root / "uploads"
        self.patches = [
            patch.object(storage, "DATA_DIR", root),
            patch.object(storage, "DATABASE_PATH", root / "test.sqlite3"),
            patch.object(storage, "UPLOADS_DIR", self.uploads),
            patch.object(storage, "WORKSPACES_DIR", root / "workspaces"),
            patch.object(storage, "ARTIFACTS_DIR", root / "artifacts"),
            patch.object(storage, "BUILD_SOURCES_DIR", root / "build-sources"),
            patch.object(main, "UPLOADS_DIR", self.uploads),
        ]
        for item in self.patches:
            item.start()
        storage.initialize()

    def tearDown(self) -> None:
        for item in reversed(self.patches):
            item.stop()
        self.temporary.cleanup()

    def test_import_creates_analyzed_project_without_queuing_a_build(self) -> None:
        archive = RepositoryArchive("octo", "demo", "main", _static_site_archive())
        with patch.object(main, "download_public_repository", return_value=archive):
            result = main.import_github_project(
                main.ImportGitHubProject(
                    name="Imported site",
                    repository_url="https://github.com/octo/demo",
                ),
                storage.LOCAL_OWNER_ID,
            )

        self.assertEqual(result["name"], "Imported site")
        self.assertEqual(result["analysis"]["framework"], "static-html")
        self.assertEqual(result["source_filename"], archive.filename)
        self.assertEqual(result["build_config"]["output_directory"], ".")
        with storage.connect() as connection:
            project = connection.execute(
                "SELECT source_path, owner_id FROM projects WHERE id = ?", (result["id"],)
            ).fetchone()
            builds = connection.execute(
                "SELECT COUNT(*) AS count FROM builds WHERE project_id = ?", (result["id"],)
            ).fetchone()["count"]
        self.assertEqual(Path(project["source_path"]).read_bytes(), archive.data)
        self.assertEqual(project["owner_id"], storage.LOCAL_OWNER_ID)
        self.assertEqual(builds, 0)

    def test_github_errors_keep_their_clear_status_and_do_not_create_projects(self) -> None:
        with patch.object(
            main,
            "download_public_repository",
            side_effect=GitHubImportError("Only public repositories can be imported.", 404),
        ):
            with self.assertRaises(HTTPException) as raised:
                main.import_github_project(
                    main.ImportGitHubProject(
                        name="Private site",
                        repository_url="https://github.com/octo/private",
                    ),
                    storage.LOCAL_OWNER_ID,
                )
        self.assertEqual(raised.exception.status_code, 404)
        self.assertEqual(raised.exception.detail, "Only public repositories can be imported.")
        with storage.connect() as connection:
            count = connection.execute("SELECT COUNT(*) AS count FROM projects").fetchone()["count"]
        self.assertEqual(count, 0)

    def test_invalid_archive_does_not_create_a_project(self) -> None:
        archive = RepositoryArchive("octo", "demo", "main", b"not a zip file")
        with patch.object(main, "download_public_repository", return_value=archive):
            with self.assertRaises(HTTPException) as raised:
                main.import_github_project(
                    main.ImportGitHubProject(
                        name="Invalid archive",
                        repository_url="https://github.com/octo/demo",
                    ),
                    storage.LOCAL_OWNER_ID,
                )
        self.assertEqual(raised.exception.status_code, 422)
        with storage.connect() as connection:
            count = connection.execute("SELECT COUNT(*) AS count FROM projects").fetchone()["count"]
        self.assertEqual(count, 0)

    def test_failed_database_save_removes_the_downloaded_archive(self) -> None:
        archive = RepositoryArchive("octo", "demo", "main", _static_site_archive())
        with patch.object(main, "download_public_repository", return_value=archive), patch.object(
            main, "connect", side_effect=sqlite3.OperationalError("database unavailable")
        ):
            with self.assertRaises(HTTPException) as raised:
                main.import_github_project(
                    main.ImportGitHubProject(
                        name="Imported site",
                        repository_url="https://github.com/octo/demo",
                    ),
                    storage.LOCAL_OWNER_ID,
                )
        self.assertEqual(raised.exception.status_code, 500)
        self.assertEqual(list(self.uploads.glob("*")), [])


if __name__ == "__main__":
    unittest.main()
