import asyncio
import hashlib
import hmac
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from app import crypto, main, storage, worker
from app.github_import import RepositoryArchive


def _make_static_zip(top_folder: str = "acme-site-abc1234") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{top_folder}/index.html", "<!doctype html><h1>Hello</h1>")
    return buf.getvalue()


class _FakeRequest:
    def __init__(self, body: bytes, headers: dict[str, str]) -> None:
        self._body = body
        self.headers = headers

    async def stream(self):
        yield self._body


class Drop2ProviderAndWebhookTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        root = Path(self.tempdir.name)
        self.patches = [
            patch.dict(os.environ, {"DEPLOYAI_AUTH_MODE": "local", "DATABASE_URL": ""}),
            patch.object(storage, "DATABASE_URL", ""),
            patch.object(storage, "DATA_DIR", root),
            patch.object(storage, "DATABASE_PATH", root / "deployai.sqlite3"),
            patch.object(storage, "UPLOADS_DIR", root / "uploads"),
            patch.object(storage, "WORKSPACES_DIR", root / "workspaces"),
            patch.object(storage, "ARTIFACTS_DIR", root / "artifacts"),
            patch.object(storage, "BUILD_SOURCES_DIR", root / "build-sources"),
            patch.object(main, "UPLOADS_DIR", root / "uploads"),
            patch.object(main, "BUILD_SOURCES_DIR", root / "build-sources"),
            patch.object(main, "ARTIFACTS_DIR", root / "artifacts"),
            patch.object(worker, "WORKSPACES_DIR", root / "workspaces"),
            patch.object(worker, "ARTIFACTS_DIR", root / "artifacts"),
        ]
        for active_patch in self.patches:
            active_patch.start()
        crypto.clear_crypto_cache()
        storage.initialize()

    def tearDown(self) -> None:
        crypto.clear_crypto_cache()
        for active_patch in reversed(self.patches):
            active_patch.stop()
        self.tempdir.cleanup()

    def test_byo_cloudflare_connection_lifecycle_isolation_and_worker_routing(self) -> None:
        account_id = "0123456789abcdef0123456789abcdef"
        raw_token = "cf-secret-token-9876543210"

        with patch.object(main, "verify_cloudflare_credentials") as mock_verify, patch.object(
            main.shutil, "which", return_value="wrangler"
        ):
            connected = main.upsert_cloudflare_connection(
                main.UpsertCloudflareConnection(
                    account_id=account_id,
                    api_token=raw_token,
                    label="Alice CF",
                ),
                "alice",
            )
            mock_verify.assert_called_once_with(account_id, raw_token)

        self.assertEqual(connected["masked_token"], "••••3210")
        self.assertNotIn(raw_token, str(connected))

        with patch.object(main.shutil, "which", return_value="wrangler"):
            alice_status = main.list_provider_connections("alice")
            bob_status = main.list_provider_connections("bob")

        self.assertEqual(len(alice_status["connections"]), 1)
        self.assertEqual(alice_status["effective_cloudflare"]["source"], "byo")
        self.assertTrue(alice_status["effective_cloudflare"]["configured"])
        self.assertEqual(len(bob_status["connections"]), 0)

        # Verify worker picks up Alice's BYO Cloudflare credentials
        created = main.create_project(main.CreateProject(name="BYO Deploy Site"), "alice")
        artifact_path = worker.ARTIFACTS_DIR / "build-byo.zip"
        artifact_path.parent.mkdir(parents=True, exist_ok=True)
        artifact_path.write_bytes(b"zip")
        build_id = "11111111-1111-4111-8111-111111111111"
        dep_id = "22222222-2222-4222-8222-222222222222"
        with storage.connect() as conn:
            conn.execute(
                """
                INSERT INTO builds (id, project_id, status, created_at, artifact_path)
                VALUES (?, ?, 'succeeded', ?, ?)
                """,
                (build_id, created["id"], storage.utc_now(), str(artifact_path)),
            )
            conn.execute(
                """
                INSERT INTO deployments (id, build_id, project_name, branch, status, created_at)
                VALUES (?, ?, 'alice-byo-site', 'production', 'queued', ?)
                """,
                (dep_id, build_id, storage.utc_now()),
            )

        with patch.object(
            worker,
            "deploy_artifact",
            return_value=("https://alice-byo-site.pages.dev", "ok"),
        ) as mock_deploy, patch.object(
            worker,
            "verify_deployment_url",
            return_value={"verification_status": "verified", "http_status": 200, "error": None},
        ):
            worker._run_deployment({"id": dep_id})

        self.assertEqual(
            mock_deploy.call_args.kwargs.get("credentials"),
            (account_id, raw_token),
        )

        # Bob cannot revoke Alice's connection
        with self.assertRaises(HTTPException) as bad_revoke:
            main.revoke_provider_connection(connected["id"], "bob")
        self.assertEqual(bad_revoke.exception.status_code, 404)

        revoked = main.revoke_provider_connection(connected["id"], "alice")
        self.assertTrue(revoked["revoked"])
        self.assertEqual(len(main.list_provider_connections("alice")["connections"]), 0)

        audit = main.list_audit_events("alice")
        actions = [item["action"] for item in audit]
        self.assertIn("provider.connected", actions)
        self.assertIn("provider.revoked", actions)
        self.assertNotIn(raw_token, str(audit))

    def test_github_webhook_signature_replay_protection_and_auto_build(self) -> None:
        # Non-GitHub project cannot enable webhook
        plain = main.create_project(main.CreateProject(name="Plain ZIP"), "alice")
        with self.assertRaises(HTTPException) as no_repo:
            main.enable_github_webhook(plain["id"], "alice")
        self.assertEqual(no_repo.exception.status_code, 409)

        initial_archive = RepositoryArchive(
            owner="acme",
            repository="site",
            branch="main",
            data=_make_static_zip("acme-site-1111111"),
            commit_sha="1111111",
        )
        with patch.object(main, "download_public_repository", return_value=initial_archive):
            imported = main.import_github_project(
                main.ImportGitHubProject(
                    name="Acme Site",
                    repository_url="https://github.com/acme/site",
                    branch="main",
                ),
                "alice",
            )

        project_id = imported["id"]
        self.assertEqual(imported["last_commit_sha"], "1111111")

        # Enable webhook & obtain one-time secret
        webhook_info = main.enable_github_webhook(project_id, "alice")
        secret = webhook_info["secret"]
        self.assertTrue(webhook_info["webhook_enabled"])

        # Project payload never exposes the raw webhook secret
        fetched = main.list_projects("alice")[0]
        self.assertTrue(fetched["webhook_enabled"])
        self.assertNotIn(secret, str(fetched))

        # Invalid signature rejected (401)
        bad_body = json.dumps({"ref": "refs/heads/main", "after": "a" * 40}).encode("utf-8")
        with self.assertRaises(HTTPException) as bad_sig:
            asyncio.run(
                main.receive_github_webhook(
                    project_id,
                    _FakeRequest(
                        bad_body,
                        {
                            "X-Hub-Signature-256": "sha256=" + "0" * 64,
                            "X-GitHub-Delivery": "deliv-bad",
                            "X-GitHub-Event": "push",
                        },
                    ),
                )
            )
        self.assertEqual(bad_sig.exception.status_code, 401)

        def sign(payload: bytes) -> str:
            digest = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
            return f"sha256={digest}"

        # Other branch push is ignored safely
        other_branch_body = json.dumps(
            {"ref": "refs/heads/dev", "after": "b" * 40}
        ).encode("utf-8")
        ignored = asyncio.run(
            main.receive_github_webhook(
                project_id,
                _FakeRequest(
                    other_branch_body,
                    {
                        "X-Hub-Signature-256": sign(other_branch_body),
                        "X-GitHub-Delivery": "deliv-dev-1",
                        "X-GitHub-Event": "push",
                    },
                ),
            )
        )
        self.assertTrue(ignored["ignored"])

        # Matching branch push fetches update, queues build with commit_sha, and blocks replay
        push_sha = "deadbeef" * 5
        push_body = json.dumps({"ref": "refs/heads/main", "after": push_sha}).encode("utf-8")
        updated_archive = RepositoryArchive(
            owner="acme",
            repository="site",
            branch="main",
            data=_make_static_zip(f"acme-site-{push_sha[:7]}"),
            commit_sha=push_sha[:7],
        )
        headers = {
            "X-Hub-Signature-256": sign(push_body),
            "X-GitHub-Delivery": "deliv-main-1",
            "X-GitHub-Event": "push",
        }
        with patch.object(main, "download_public_repository", return_value=updated_archive):
            accepted = asyncio.run(
                main.receive_github_webhook(project_id, _FakeRequest(push_body, headers))
            )
        self.assertTrue(accepted["accepted"])
        self.assertEqual(accepted["commit_sha"], push_sha)
        self.assertIsNotNone(accepted["build"])
        self.assertEqual(accepted["build"]["commit_sha"], push_sha)

        # Duplicate delivery replay rejected with 409
        with self.assertRaises(HTTPException) as replay:
            asyncio.run(
                main.receive_github_webhook(project_id, _FakeRequest(push_body, headers))
            )
        self.assertEqual(replay.exception.status_code, 409)

        # Disabling webhook blocks future deliveries
        disabled = main.disable_github_webhook(project_id, "alice")
        self.assertFalse(disabled["webhook_enabled"])
        with self.assertRaises(HTTPException) as after_disable:
            asyncio.run(
                main.receive_github_webhook(project_id, _FakeRequest(push_body, headers))
            )
        self.assertEqual(after_disable.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
