import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

import app.storage as storage
from app import main


PROJECT_ID = "11111111-1111-4111-8111-111111111111"
BUILD_ID = "22222222-2222-4222-8222-222222222222"


class CreateDeploymentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        self.artifacts = root / "artifacts"
        self.artifacts.mkdir()
        self.artifact = self.artifacts / f"{BUILD_ID}.zip"
        self.artifact.write_bytes(b"validated artifact")
        self.patches = [
            patch.object(storage, "DATA_DIR", root),
            patch.object(storage, "DATABASE_PATH", root / "test.sqlite3"),
            patch.object(storage, "UPLOADS_DIR", root / "uploads"),
            patch.object(storage, "WORKSPACES_DIR", root / "workspaces"),
            patch.object(storage, "ARTIFACTS_DIR", self.artifacts),
            patch.object(storage, "BUILD_SOURCES_DIR", root / "build-sources"),
            patch.object(main, "ARTIFACTS_DIR", self.artifacts),
            patch.object(
                main,
                "cloudflare_status",
                return_value={"configured": True, "message": "ready"},
            ),
        ]
        for item in self.patches:
            item.start()
        storage.initialize()
        with storage.connect() as connection:
            connection.execute(
                "INSERT INTO projects (id, name, created_at) VALUES (?, ?, ?)",
                (PROJECT_ID, "Test project", storage.utc_now()),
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

    def test_only_successful_builds_can_be_enqueued_and_duplicate_jobs_are_blocked(self) -> None:
        deployment = main.create_deployment(
            BUILD_ID, main.CreateDeployment(project_name="my-test-site"), storage.LOCAL_OWNER_ID
        )
        self.assertEqual(deployment["status"], "queued")
        self.assertEqual(deployment["branch"], "deployai-preview")

        with self.assertRaises(HTTPException) as raised:
            main.create_deployment(
                BUILD_ID, main.CreateDeployment(project_name="my-test-site"), storage.LOCAL_OWNER_ID
            )
        self.assertEqual(raised.exception.status_code, 409)

        with storage.connect() as connection:
            connection.execute("UPDATE builds SET status = 'failed' WHERE id = ?", (BUILD_ID,))
        with self.assertRaises(HTTPException) as raised:
            main.create_deployment(
                BUILD_ID, main.CreateDeployment(project_name="other-site"), storage.LOCAL_OWNER_ID
            )
        self.assertEqual(raised.exception.status_code, 409)

    def test_rejects_missing_cloudflare_configuration_and_invalid_project_names(self) -> None:
        with patch.object(
            main,
            "cloudflare_status",
            return_value={"configured": False, "message": "Cloudflare is not configured."},
        ):
            with self.assertRaises(HTTPException) as raised:
                main.create_deployment(
                    BUILD_ID, main.CreateDeployment(project_name="my-test-site"), storage.LOCAL_OWNER_ID
                )
        self.assertEqual(raised.exception.status_code, 503)

        with self.assertRaises(HTTPException) as raised:
            main.create_deployment(
                BUILD_ID, main.CreateDeployment(project_name="Invalid Name"), storage.LOCAL_OWNER_ID
            )
        self.assertEqual(raised.exception.status_code, 422)

    def test_production_deployment_is_marked_for_worker_routing(self) -> None:
        deployment = main.create_deployment(
            BUILD_ID,
            main.CreateDeployment(project_name="my-test-site", environment="production"),
            storage.LOCAL_OWNER_ID,
        )

        self.assertEqual(deployment["status"], "queued")
        self.assertEqual(deployment["branch"], "production")
        with storage.connect() as connection:
            row = connection.execute(
                "SELECT branch FROM deployments WHERE id = ?", (deployment["id"],)
            ).fetchone()
        self.assertEqual(row["branch"], "production")


if __name__ == "__main__":
    unittest.main()
