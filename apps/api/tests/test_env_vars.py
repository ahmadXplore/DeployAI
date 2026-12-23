import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from app import crypto, main, storage, worker
from app.build_files import sanitize_log


class EnvVarsAndCryptoTests(unittest.TestCase):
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

    def test_encrypt_decrypt_mask_and_tamper_detection(self) -> None:
        with patch.dict(os.environ, {"DEPLOYAI_ENCRYPTION_KEY": "test-passphrase-for-deployai"}):
            crypto.clear_crypto_cache()
            encrypted = crypto.encrypt_secret("super-secret-token-9988")
            self.assertNotIn("super-secret-token-9988", encrypted)
            self.assertEqual(crypto.decrypt_secret(encrypted), "super-secret-token-9988")
            self.assertEqual(crypto.mask_secret("super-secret-token-9988"), "••••9988")
            self.assertEqual(crypto.mask_secret("abc"), "••••")

            tampered = encrypted[:-4] + "AAAA"
            with self.assertRaises(crypto.SecretCryptoError):
                crypto.decrypt_secret(tampered)

    def test_local_key_file_persisted_when_env_key_unset(self) -> None:
        with patch.dict(os.environ, {"DEPLOYAI_ENCRYPTION_KEY": ""}):
            crypto.clear_crypto_cache()
            encrypted = crypto.encrypt_secret("auto-key-secret-5566")
            self.assertTrue((storage.DATA_DIR / ".encryption.key").is_file())
            self.assertEqual(crypto.decrypt_secret(encrypted), "auto-key-secret-5566")

    def test_sanitize_log_scrubs_custom_secrets(self) -> None:
        log = "Deploying with API key superSecretValue123 and secondary=xyz789!\nDone."
        cleaned = sanitize_log(log, extra_secrets=["superSecretValue123", "xyz789!"])
        self.assertNotIn("superSecretValue123", cleaned)
        self.assertNotIn("xyz789!", cleaned)
        self.assertIn("[REDACTED]", cleaned)

    def test_env_var_crud_ownership_validation_and_audit(self) -> None:
        created = main.create_project(main.CreateProject(name="Env Project"), "alice")
        project_id = created["id"]

        # Reject invalid or reserved variable keys and newline injection
        with self.assertRaises(HTTPException) as bad_key:
            main.upsert_env_var(
                project_id,
                main.UpsertEnvVar(key="lowercase_key", value="abc", environment="all"),
                "alice",
            )
        self.assertEqual(bad_key.exception.status_code, 400)

        with self.assertRaises(HTTPException) as reserved:
            main.upsert_env_var(
                project_id,
                main.UpsertEnvVar(key="NODE_OPTIONS", value="--inspect", environment="all"),
                "alice",
            )
        self.assertEqual(reserved.exception.status_code, 400)

        with self.assertRaises(HTTPException) as newline_val:
            main.upsert_env_var(
                project_id,
                main.UpsertEnvVar(key="VITE_TOKEN", value="abc\nINJECTED=1", environment="all"),
                "alice",
            )
        self.assertEqual(newline_val.exception.status_code, 400)

        # Save variable and ensure plaintext is masked
        saved = main.upsert_env_var(
            project_id,
            main.UpsertEnvVar(
                key="VITE_API_KEY",
                value="secret-value-4321",
                environment="production",
            ),
            "alice",
        )
        self.assertEqual(saved["key"], "VITE_API_KEY")
        self.assertEqual(saved["masked_value"], "••••4321")
        self.assertNotIn("secret-value-4321", str(saved))

        # Upsert updates encrypted value without duplicating row
        updated = main.upsert_env_var(
            project_id,
            main.UpsertEnvVar(
                key="VITE_API_KEY",
                value="rotated-value-7777",
                environment="production",
            ),
            "alice",
        )
        self.assertEqual(updated["masked_value"], "••••7777")

        listing = main.list_env_vars(project_id, "alice")
        self.assertEqual(len(listing), 1)
        self.assertNotIn("rotated-value-7777", str(listing))

        # Cross-owner access blocked
        with self.assertRaises(HTTPException) as other_list:
            main.list_env_vars(project_id, "bob")
        self.assertEqual(other_list.exception.status_code, 404)

        with self.assertRaises(HTTPException) as other_del:
            main.delete_env_var(project_id, saved["id"], "bob")
        self.assertEqual(other_del.exception.status_code, 404)

        # Delete variable and verify audit trail has no plaintext secret
        deleted = main.delete_env_var(project_id, saved["id"], "alice")
        self.assertTrue(deleted["deleted"])

        audit = main.list_audit_events("alice")
        actions = [item["action"] for item in audit]
        self.assertIn("env_var.updated", actions)
        self.assertIn("env_var.deleted", actions)
        serialized_audit = str(audit)
        self.assertNotIn("rotated-value-7777", serialized_audit)
        self.assertNotIn("secret-value-4321", serialized_audit)

    def test_worker_loads_production_scope_and_scrubs_docker_logs(self) -> None:
        created = main.create_project(main.CreateProject(name="Worker Env"), "alice")
        project_id = created["id"]

        main.upsert_env_var(
            project_id,
            main.UpsertEnvVar(key="SHARED_KEY", value="from-all-1111", environment="all"),
            "alice",
        )
        main.upsert_env_var(
            project_id,
            main.UpsertEnvVar(key="OVERRIDE_KEY", value="from-all-2222", environment="all"),
            "alice",
        )
        main.upsert_env_var(
            project_id,
            main.UpsertEnvVar(key="OVERRIDE_KEY", value="from-prod-3333", environment="production"),
            "alice",
        )
        main.upsert_env_var(
            project_id,
            main.UpsertEnvVar(key="PREVIEW_ONLY", value="preview-4444", environment="preview"),
            "alice",
        )

        env_vars = worker._load_build_env_vars(project_id)
        self.assertEqual(env_vars["SHARED_KEY"], "from-all-1111")
        self.assertEqual(env_vars["OVERRIDE_KEY"], "from-prod-3333")
        self.assertNotIn("PREVIEW_ONLY", env_vars)

        workspace = worker.WORKSPACES_DIR / "ws"
        workspace.mkdir(parents=True, exist_ok=True)
        captured_env_files: list[Path] = []
        captured_env_contents: list[str] = []

        class FakeProcess:
            def __init__(self, command, **_kwargs):
                if "--env-file" in command:
                    env_idx = command.index("--env-file") + 1
                    env_path = Path(command[env_idx])
                    captured_env_files.append(env_path)
                    captured_env_contents.append(env_path.read_text(encoding="utf-8"))
                self.returncode = 0
                self.stdout = self._Reader(b"Building with from-prod-3333 and from-all-1111\n")

            class _Reader:
                def __init__(self, payload: bytes) -> None:
                    self._payload = payload
                    self._done = False

                def read(self, _n: int) -> bytes:
                    if self._done:
                        return b""
                    self._done = True
                    return self._payload

                def close(self) -> None:
                    pass

            def poll(self):
                return 0

            def wait(self, timeout=None):
                return 0

        with patch.object(worker, "_is_cancel_requested", return_value=False), patch.object(
            worker.subprocess, "Popen", side_effect=FakeProcess
        ):
            exit_code, cleaned_log = worker._docker_command(
                "build-1",
                workspace,
                "npm",
                ["run", "build"],
                env_vars=env_vars,
            )

        self.assertEqual(exit_code, 0)
        self.assertEqual(len(captured_env_files), 1)
        self.assertFalse(captured_env_files[0].exists())
        self.assertIn("OVERRIDE_KEY=from-prod-3333", captured_env_contents[0])
        self.assertNotIn("from-prod-3333", cleaned_log)
        self.assertNotIn("from-all-1111", cleaned_log)
        self.assertIn("[REDACTED]", cleaned_log)


if __name__ == "__main__":
    unittest.main()
