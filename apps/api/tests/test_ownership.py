import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from starlette.requests import Request

import app.storage as storage
from app import main


PROJECT_ID = "11111111-1111-4111-8111-111111111111"
BUILD_ID = "22222222-2222-4222-8222-222222222222"
ANALYSIS = {"framework": "react-vite", "supported": True, "package_manager": "npm"}


class ProjectOwnershipTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        self.artifacts = root / "artifacts"
        self.artifacts.mkdir()
        self.artifact = self.artifacts / f"{BUILD_ID}.zip"
        self.artifact.write_bytes(b"validated artifact")
        self.patches = [
            patch.object(storage, "DATABASE_URL", ""),
            patch.object(storage, "DATA_DIR", root),
            patch.object(storage, "DATABASE_PATH", root / "test.sqlite3"),
            patch.object(storage, "UPLOADS_DIR", root / "uploads"),
            patch.object(storage, "WORKSPACES_DIR", root / "workspaces"),
            patch.object(storage, "ARTIFACTS_DIR", self.artifacts),
            patch.object(storage, "BUILD_SOURCES_DIR", root / "build-sources"),
            patch.object(main, "ARTIFACTS_DIR", self.artifacts),
        ]
        for item in self.patches:
            item.start()
        storage.initialize()
        with storage.connect() as connection:
            connection.execute(
                """
                INSERT INTO projects (id, owner_id, name, created_at, analysis_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (PROJECT_ID, "alice", "Alice project", storage.utc_now(), json.dumps(ANALYSIS)),
            )
            connection.execute(
                """
                INSERT INTO builds (id, project_id, status, created_at, artifact_path)
                VALUES (?, ?, 'succeeded', ?, ?)
                """,
                (BUILD_ID, PROJECT_ID, storage.utc_now(), str(self.artifact)),
            )

    def tearDown(self) -> None:
        for item in reversed(self.patches):
            item.stop()
        self.temporary.cleanup()

    def test_project_list_and_creation_are_scoped_to_the_owner(self) -> None:
        created = main.create_project(main.CreateProject(name="Bob project"), "bob")
        self.assertEqual(created["name"], "Bob project")
        with storage.connect() as connection:
            owner = connection.execute(
                "SELECT owner_id FROM projects WHERE id = ?", (created["id"],)
            ).fetchone()["owner_id"]
        self.assertEqual(owner, "bob")
        self.assertEqual([project["id"] for project in main.list_projects("alice")], [PROJECT_ID])
        self.assertEqual([project["id"] for project in main.list_projects("bob")], [created["id"]])

    def test_other_owner_cannot_read_or_mutate_a_project_build_or_artifact(self) -> None:
        with self.assertRaises(HTTPException) as raised:
            main.update_build_config(
                PROJECT_ID,
                main.UpdateBuildConfig(output_directory="dist"),
                "bob",
            )
        self.assertEqual(raised.exception.status_code, 404)

        with self.assertRaises(HTTPException) as raised:
            main.create_build(PROJECT_ID, "bob")
        self.assertEqual(raised.exception.status_code, 404)

        with self.assertRaises(HTTPException) as raised:
            main.get_build(BUILD_ID, "bob")
        self.assertEqual(raised.exception.status_code, 404)

        with self.assertRaises(HTTPException) as raised:
            main.cancel_build(BUILD_ID, "bob")
        self.assertEqual(raised.exception.status_code, 404)

        with self.assertRaises(HTTPException) as raised:
            main.download_artifact(BUILD_ID, "bob")
        self.assertEqual(raised.exception.status_code, 404)

    def test_other_owner_cannot_upload_or_deploy_an_owned_project_build(self) -> None:
        request = Request(
            {
                "type": "http",
                "http_version": "1.1",
                "method": "PUT",
                "scheme": "http",
                "path": f"/api/v1/projects/{PROJECT_ID}/source",
                "raw_path": f"/api/v1/projects/{PROJECT_ID}/source".encode(),
                "query_string": b"",
                "headers": [],
                "server": ("test", 80),
                "client": ("test", 1234),
            },
            receive=lambda: None,
        )
        with self.assertRaises(HTTPException) as raised:
            asyncio.run(main.upload_source(PROJECT_ID, request, owner_id="bob"))
        self.assertEqual(raised.exception.status_code, 404)

        with patch.object(
            main,
            "cloudflare_status",
            return_value={"configured": True, "message": "ready"},
        ):
            with self.assertRaises(HTTPException) as raised:
                main.create_deployment(
                    BUILD_ID,
                    main.CreateDeployment(project_name="my-test-site"),
                    "bob",
                )
        self.assertEqual(raised.exception.status_code, 404)

    def test_other_owner_cannot_read_ai_summary_or_diagnosis(self) -> None:
        with self.assertRaises(HTTPException) as raised:
            main.create_ai_summary(
                PROJECT_ID,
                main.AIRequest(provider="ollama"),
                "bob",
            )
        self.assertEqual(raised.exception.status_code, 404)

        with self.assertRaises(HTTPException) as raised:
            main.create_ai_diagnosis(
                BUILD_ID,
                main.AIRequest(provider="ollama"),
                "bob",
            )
        self.assertEqual(raised.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
