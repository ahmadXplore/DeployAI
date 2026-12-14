import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

import app.storage as storage
from app import main


PROJECT_ID = "11111111-1111-4111-8111-111111111111"
BUILD_ID = "22222222-2222-4222-8222-222222222222"
DEPLOYMENT_ID = "33333333-3333-4333-8333-333333333333"


class Phase4And5RouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        self.uploads = root / "uploads"
        self.build_sources = root / "build-sources"
        self.artifacts = root / "artifacts"
        self.uploads.mkdir()
        self.build_sources.mkdir()
        self.artifacts.mkdir()

        self.upload_file = self.uploads / f"{PROJECT_ID}-src.zip"
        self.snapshot_file = self.build_sources / f"{BUILD_ID}.zip"
        self.artifact_file = self.artifacts / f"{BUILD_ID}.zip"
        self.upload_file.write_bytes(b"zip")
        self.snapshot_file.write_bytes(b"zip")
        self.artifact_file.write_bytes(b"artifact")

        self.patches = [
            patch.dict(os.environ, {"DEPLOYAI_AUTH_MODE": "local"}),
            patch.object(storage, "DATABASE_URL", ""),
            patch.object(storage, "DATA_DIR", root),
            patch.object(storage, "DATABASE_PATH", root / "test.sqlite3"),
            patch.object(storage, "UPLOADS_DIR", self.uploads),
            patch.object(storage, "WORKSPACES_DIR", root / "workspaces"),
            patch.object(storage, "ARTIFACTS_DIR", self.artifacts),
            patch.object(storage, "BUILD_SOURCES_DIR", self.build_sources),
            patch.object(main, "UPLOADS_DIR", self.uploads),
            patch.object(main, "BUILD_SOURCES_DIR", self.build_sources),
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
                """
                INSERT INTO projects (id, owner_id, name, created_at, source_filename, source_path, analysis_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    PROJECT_ID,
                    "alice",
                    "Alice site",
                    storage.utc_now(),
                    "src.zip",
                    str(self.upload_file),
                    json.dumps({"framework": "static-html", "supported": True}),
                ),
            )
            connection.execute(
                """
                INSERT INTO builds (id, project_id, status, created_at, source_path, artifact_path)
                VALUES (?, ?, 'succeeded', ?, ?, ?)
                """,
                (BUILD_ID, PROJECT_ID, storage.utc_now(), str(self.snapshot_file), str(self.artifact_file)),
            )
            connection.execute(
                """
                INSERT INTO deployments (id, build_id, project_name, branch, status, created_at, deployment_url)
                VALUES (?, ?, 'alice-site', 'production', 'succeeded', ?, 'https://alice-site.pages.dev')
                """,
                (DEPLOYMENT_ID, BUILD_ID, storage.utc_now()),
            )

    def tearDown(self) -> None:
        for item in reversed(self.patches):
            item.stop()
        self.temporary.cleanup()

    def test_rollback_queues_new_deployment_and_records_audit_event(self) -> None:
        with self.assertRaises(HTTPException) as raised:
            main.rollback_deployment(DEPLOYMENT_ID, "bob")
        self.assertEqual(raised.exception.status_code, 404)

        queued = main.rollback_deployment(DEPLOYMENT_ID, "alice")
        self.assertEqual(queued["status"], "queued")
        self.assertEqual(queued["rollback_from_deployment_id"], DEPLOYMENT_ID)
        self.assertEqual(queued["branch"], "production")

        events = main.list_audit_events("alice")
        self.assertEqual(events[0]["action"], "deployment.rollback")
        self.assertEqual(events[0]["metadata"]["from_deployment_id"], DEPLOYMENT_ID)

    def test_custom_domain_lifecycle_and_ownership_isolation(self) -> None:
        domain_payload = {
            "pages_project_name": "alice-site",
            "hostname": "app.example.com",
            "cname_target": "alice-site.pages.dev",
            "provider_status": "pending",
            "verification_status": "pending",
            "ssl_status": "initializing",
            "verification_data": {"cname_target": "alice-site.pages.dev"},
            "verification_error": None,
        }
        with patch.object(main, "add_pages_domain", return_value=domain_payload):
            created = main.create_domain(
                PROJECT_ID,
                main.CreateDomain(pages_project_name="alice-site", hostname="app.example.com"),
                "alice",
            )
        self.assertEqual(created["hostname"], "app.example.com")
        self.assertEqual(created["verification_status"], "pending")

        with self.assertRaises(HTTPException) as raised:
            main.list_domains(PROJECT_ID, "bob")
        self.assertEqual(raised.exception.status_code, 404)

        verified_payload = {**domain_payload, "provider_status": "active", "verification_status": "active", "ssl_status": "active"}
        with patch.object(main, "get_pages_domain", return_value=verified_payload):
            verified = main.verify_domain(PROJECT_ID, created["id"], "alice")
        self.assertEqual(verified["verification_status"], "active")
        self.assertIsNotNone(verified["verified_at"])

        with patch.object(main, "remove_pages_domain"):
            removed = main.delete_domain(PROJECT_ID, created["id"], "alice")
        self.assertTrue(removed["deleted"])
        self.assertEqual(main.list_domains(PROJECT_ID, "alice"), [])

    def test_delete_project_blocks_active_builds_and_cleans_up_files(self) -> None:
        with storage.connect() as connection:
            connection.execute("UPDATE builds SET status = 'running' WHERE id = ?", (BUILD_ID,))
        with self.assertRaises(HTTPException) as raised:
            main.delete_project(PROJECT_ID, "alice")
        self.assertEqual(raised.exception.status_code, 409)

        with storage.connect() as connection:
            connection.execute("UPDATE builds SET status = 'succeeded' WHERE id = ?", (BUILD_ID,))

        with self.assertRaises(HTTPException) as raised:
            main.delete_project(PROJECT_ID, "bob")
        self.assertEqual(raised.exception.status_code, 404)

        deleted = main.delete_project(PROJECT_ID, "alice")
        self.assertTrue(deleted["deleted"])
        self.assertFalse(self.upload_file.exists())
        self.assertFalse(self.snapshot_file.exists())
        self.assertFalse(self.artifact_file.exists())
        self.assertEqual(main.list_projects("alice"), [])

        events = main.list_audit_events("alice")
        self.assertEqual(events[0]["action"], "project.deleted")
        self.assertEqual(events[0]["metadata"]["name"], "Alice site")

    def test_delete_live_site_removes_pages_project_updates_deployments_and_audits(self) -> None:
        with self.assertRaises(HTTPException) as raised:
            main.delete_live_site(PROJECT_ID, "alice-site", "bob")
        self.assertEqual(raised.exception.status_code, 404)

        with self.assertRaises(HTTPException) as raised:
            main.delete_live_site(PROJECT_ID, "unrelated-site", "alice")
        self.assertEqual(raised.exception.status_code, 404)

        with patch.object(main, "delete_pages_project") as delete_cf:
            result = main.delete_live_site(PROJECT_ID, "alice-site", "alice")
        delete_cf.assert_called_once_with("alice-site")
        self.assertTrue(result["deleted"])

        with storage.connect() as connection:
            dep = connection.execute(
                "SELECT status, deployment_url FROM deployments WHERE id = ?",
                (DEPLOYMENT_ID,),
            ).fetchone()
        self.assertEqual(dep["status"], "removed")
        self.assertIsNone(dep["deployment_url"])

        events = main.list_audit_events("alice")
        self.assertEqual(events[0]["action"], "deployment.site_deleted")
        self.assertEqual(events[0]["metadata"]["pages_project_name"], "alice-site")


if __name__ == "__main__":
    unittest.main()
