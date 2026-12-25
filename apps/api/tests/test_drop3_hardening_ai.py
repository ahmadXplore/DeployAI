import io
import json
import os
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from app import main, rate_limit, retention, storage, worker


def _make_vite_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "package.json",
            json.dumps(
                {
                    "name": "sample-vite",
                    "scripts": {"build": "vite build", "build:prod": "vite build", "test": "vitest run"},
                    "dependencies": {"react": "^18.2.0"},
                    "devDependencies": {"vite": "^5.0.0"},
                }
            ),
        )
        zf.writestr("vite.config.js", "export default {}")
        zf.writestr("src/main.jsx", "console.log('hi')")
    return buf.getvalue()


class Drop3HardeningAndAITests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        root = Path(self.tempdir.name)
        self.patches = [
            patch.dict(
                os.environ,
                {
                    "DEPLOYAI_AUTH_MODE": "local",
                    "DATABASE_URL": "",
                    "DEPLOYAI_RATE_LIMIT_ENABLED": "true",
                },
            ),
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
        rate_limit.limiter.reset()
        storage.initialize()

    def tearDown(self) -> None:
        rate_limit.limiter.reset()
        for active_patch in reversed(self.patches):
            active_patch.stop()
        self.tempdir.cleanup()

    def test_idempotency_key_deduplicates_builds_and_detects_conflicts(self) -> None:
        created = main.create_project(main.CreateProject(name="Idem Project"), "alice")
        project_id = created["id"]
        zip_data = _make_vite_zip()
        from app.analyzer import analyze_zip

        analysis = analyze_zip(zip_data)
        main._store_project_source(project_id, "alice", zip_data, analysis, "app.zip")

        first = main.create_build(project_id, "alice", idempotency_key="build-req-1")
        # Repeating same key returns the exact cached build even though a build is queued
        second = main.create_build(project_id, "alice", idempotency_key="build-req-1")
        self.assertEqual(first["id"], second["id"])

        # Reusing same key for a different project payload conflicts (409)
        other = main.create_project(main.CreateProject(name="Other Project"), "alice")
        with self.assertRaises(HTTPException) as mismatch:
            main.create_build(other["id"], "alice", idempotency_key="build-req-1")
        self.assertEqual(mismatch.exception.status_code, 409)

    def test_rate_limiter_enforces_429_and_retry_after(self) -> None:
        with patch.dict(rate_limit.RATE_LIMIT_RULES, {"ai": (2, 60)}):
            rate_limit.enforce_rate_limit("ai", "alice")
            rate_limit.enforce_rate_limit("ai", "alice")
            with self.assertRaises(HTTPException) as blocked:
                rate_limit.enforce_rate_limit("ai", "alice")
            self.assertEqual(blocked.exception.status_code, 429)
            self.assertEqual(blocked.exception.detail["error_code"], "RATE_LIMIT_EXCEEDED")
            self.assertIn("Retry-After", blocked.exception.headers)
            # Independent user stays unaffected
            rate_limit.enforce_rate_limit("ai", "bob")

    def test_retention_cleanup_prunes_old_files_while_keeping_deployed_targets(self) -> None:
        created = main.create_project(main.CreateProject(name="Retention App"), "alice")
        project_id = created["id"]
        storage.BUILD_SOURCES_DIR.mkdir(parents=True, exist_ok=True)
        storage.ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)

        deployed_build_id = "00000000-0000-4000-8000-000000000001"
        stale_build_id = "00000000-0000-4000-8000-000000000002"
        recent_build_id = "00000000-0000-4000-8000-000000000003"

        files = {}
        for bid, ts in (
            (deployed_build_id, "2026-01-01T00:00:00+00:00"),
            (stale_build_id, "2026-01-02T00:00:00+00:00"),
            (recent_build_id, "2026-01-03T00:00:00+00:00"),
        ):
            src = storage.BUILD_SOURCES_DIR / f"{bid}.zip"
            art = storage.ARTIFACTS_DIR / f"{bid}.zip"
            src.write_bytes(b"src")
            art.write_bytes(b"art")
            files[bid] = (src, art)
            with storage.connect() as conn:
                conn.execute(
                    """
                    INSERT INTO builds (id, project_id, status, created_at, source_path, artifact_path)
                    VALUES (?, ?, 'succeeded', ?, ?, ?)
                    """,
                    (bid, project_id, ts, str(src), str(art)),
                )

        # Attach a succeeded deployment to the oldest build so it must stay protected
        with storage.connect() as conn:
            conn.execute(
                """
                INSERT INTO deployments (id, build_id, project_name, branch, status, created_at)
                VALUES ('dep-keep', ?, 'my-site', 'production', 'succeeded', '2026-01-01T01:00:00+00:00')
                """,
                (deployed_build_id,),
            )

        stats = retention.cleanup_old_build_files(owner_id="alice", max_builds_per_project=1)
        self.assertEqual(stats["cleaned_builds"], 1)
        self.assertEqual(stats["removed_files"], 2)

        # Old stale un-deployed build removed; deployed oldest build + newest build kept
        self.assertFalse(files[stale_build_id][0].exists())
        self.assertFalse(files[stale_build_id][1].exists())
        self.assertTrue(files[deployed_build_id][0].exists())
        self.assertTrue(files[recent_build_id][0].exists())

    def test_ai_config_suggestion_validates_against_allowlist_and_blocks_unsafe_output(self) -> None:
        created = main.create_project(main.CreateProject(name="AI Fix App"), "alice")
        project_id = created["id"]
        zip_data = _make_vite_zip()
        from app.analyzer import analyze_zip

        analysis = analyze_zip(zip_data)
        main._store_project_source(project_id, "alice", zip_data, analysis, "app.zip")

        build_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        snapshot = storage.BUILD_SOURCES_DIR / f"{build_id}.zip"
        snapshot.write_bytes(zip_data)
        with storage.connect() as conn:
            conn.execute(
                """
                INSERT INTO builds (id, project_id, status, created_at, source_path, analysis_json, config_json, error)
                VALUES (?, ?, 'failed', ?, ?, ?, ?, 'Missing output')
                """,
                (
                    build_id,
                    project_id,
                    storage.utc_now(),
                    str(snapshot),
                    json.dumps(analysis),
                    json.dumps(
                        {
                            "package_manager": "npm",
                            "install_command": "npm ci",
                            "build_script": "build",
                            "test_script": None,
                            "output_directory": "wrong-dir",
                        }
                    ),
                ),
            )

        # Valid AI proposal passes validate_config and requires explicit user approval
        valid_ai_payload = {
            "install_command": "npm ci",
            "build_script": "build:prod",
            "test_script": "test",
            "output_directory": "dist",
            "rationale": "Vite writes to dist and build:prod matches production settings.",
        }
        with patch.object(main, "suggest_build_config", return_value=valid_ai_payload):
            result = main.create_ai_config_suggestion(
                build_id, main.AIRequest(provider="ollama"), "alice"
            )
        self.assertTrue(result["requires_user_approval"])
        self.assertEqual(result["suggested_config"]["build_script"], "build:prod")
        self.assertEqual(result["suggested_config"]["output_directory"], "dist")

        # Unsafe AI proposal (path traversal / nonexistent script) is rejected (422)
        unsafe_ai_payload = {
            "install_command": "npm ci",
            "build_script": "build",
            "test_script": None,
            "output_directory": "../../etc",
            "rationale": "malicious path",
        }
        with patch.object(main, "suggest_build_config", return_value=unsafe_ai_payload):
            with self.assertRaises(HTTPException) as unsafe_exc:
                main.create_ai_config_suggestion(
                    build_id, main.AIRequest(provider="ollama"), "alice"
                )
        self.assertEqual(unsafe_exc.exception.status_code, 422)


if __name__ == "__main__":
    unittest.main()
