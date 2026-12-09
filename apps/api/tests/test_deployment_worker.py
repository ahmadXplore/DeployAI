import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app.storage as storage
from app import worker


PROJECT_ID = "11111111-1111-4111-8111-111111111111"
BUILD_ID = "22222222-2222-4222-8222-222222222222"
DEPLOYMENT_ID = "33333333-3333-4333-8333-333333333333"


class DeploymentWorkerTests(unittest.TestCase):
    def test_claims_and_persists_successful_preview_deployment(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifacts = root / "artifacts"
            artifacts.mkdir()
            artifact = artifacts / f"{BUILD_ID}.zip"
            artifact.write_bytes(b"validated artifact")
            with (
                patch.object(storage, "DATA_DIR", root),
                patch.object(storage, "DATABASE_PATH", root / "test.sqlite3"),
                patch.object(storage, "UPLOADS_DIR", root / "uploads"),
                patch.object(storage, "WORKSPACES_DIR", root / "workspaces"),
                patch.object(storage, "ARTIFACTS_DIR", artifacts),
                patch.object(storage, "BUILD_SOURCES_DIR", root / "build-sources"),
                patch.object(worker, "ARTIFACTS_DIR", artifacts),
            ):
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
                        (BUILD_ID, PROJECT_ID, storage.utc_now(), str(artifact)),
                    )
                    connection.execute(
                        """
                        INSERT INTO deployments
                            (id, build_id, project_name, branch, status, created_at)
                        VALUES (?, ?, ?, ?, 'queued', ?)
                        """,
                        (DEPLOYMENT_ID, BUILD_ID, "my-site", "deployai-preview", storage.utc_now()),
                    )

                deployment = worker._claim_deployment()
                self.assertEqual(deployment["status"], "running")
                with patch.object(
                    worker,
                    "deploy_artifact",
                    return_value=("https://deployai-preview.my-site.pages.dev", "Upload complete."),
                ):
                    worker._run_deployment(deployment)

                with storage.connect() as connection:
                    result = connection.execute(
                        "SELECT * FROM deployments WHERE id = ?", (DEPLOYMENT_ID,)
                    ).fetchone()
                self.assertEqual(result["status"], "succeeded")
                self.assertEqual(result["deployment_url"], "https://deployai-preview.my-site.pages.dev")
                self.assertEqual(result["log_text"], "Upload complete.")


if __name__ == "__main__":
    unittest.main()
