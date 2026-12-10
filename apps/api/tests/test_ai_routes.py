import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

import app.storage as storage
from app import main


PROJECT_ID = "11111111-1111-4111-8111-111111111111"
BUILD_ID = "22222222-2222-4222-8222-222222222222"
ANALYSIS = {"framework": "react-vite", "supported": True, "package_manager": "npm"}
CONFIG = {"build_script": "build", "test_script": None, "output_directory": "dist"}


class AIRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        self.patches = [
            patch.object(storage, "DATA_DIR", root),
            patch.object(storage, "DATABASE_PATH", root / "test.sqlite3"),
            patch.object(storage, "UPLOADS_DIR", root / "uploads"),
            patch.object(storage, "WORKSPACES_DIR", root / "workspaces"),
            patch.object(storage, "ARTIFACTS_DIR", root / "artifacts"),
            patch.object(storage, "BUILD_SOURCES_DIR", root / "build-sources"),
        ]
        for item in self.patches:
            item.start()
        storage.initialize()
        with storage.connect() as connection:
            connection.execute(
                "INSERT INTO projects (id, name, created_at, analysis_json) VALUES (?, ?, ?, ?)",
                (PROJECT_ID, "Test project", storage.utc_now(), json.dumps(ANALYSIS)),
            )
            connection.execute(
                """
                INSERT INTO builds
                    (id, project_id, status, created_at, analysis_json, config_json)
                VALUES (?, ?, 'failed', ?, ?, ?)
                """,
                (BUILD_ID, PROJECT_ID, storage.utc_now(), json.dumps(ANALYSIS), json.dumps(CONFIG)),
            )

    def tearDown(self) -> None:
        for item in reversed(self.patches):
            item.stop()
        self.temporary.cleanup()

    def test_project_summary_uses_saved_analysis_without_reading_source_files(self) -> None:
        with patch.object(main, "summarize_project", return_value="Project summary") as summarize:
            response = main.create_ai_summary(
                PROJECT_ID, main.AIRequest(provider="ollama"), storage.LOCAL_OWNER_ID
            )

        self.assertEqual(response, {"provider": "ollama", "summary": "Project summary"})
        self.assertEqual(summarize.call_args.args[0], ANALYSIS)
        self.assertIsNone(summarize.call_args.args[1])

    def test_build_diagnosis_is_limited_to_failed_builds_and_uses_immutable_snapshot(self) -> None:
        with storage.connect() as connection:
            connection.execute(
                "INSERT INTO build_stages (build_id, stage_name, status, exit_code, log_text) VALUES (?, ?, ?, ?, ?)",
                (BUILD_ID, "build", "failed", 1, "Module not found"),
            )
        with patch.object(main, "diagnose_build", return_value="Likely missing dependency") as diagnose:
            response = main.create_ai_diagnosis(
                BUILD_ID, main.AIRequest(provider="groq"), storage.LOCAL_OWNER_ID
            )

        self.assertEqual(response, {"provider": "groq", "diagnosis": "Likely missing dependency"})
        self.assertEqual(diagnose.call_args.args[0], ANALYSIS)
        self.assertEqual(diagnose.call_args.args[1], CONFIG)
        self.assertEqual(diagnose.call_args.args[3][0]["stage_name"], "build")

        with storage.connect() as connection:
            connection.execute("UPDATE builds SET status = 'succeeded' WHERE id = ?", (BUILD_ID,))
        with self.assertRaises(HTTPException) as raised:
            main.create_ai_diagnosis(
                BUILD_ID, main.AIRequest(provider="groq"), storage.LOCAL_OWNER_ID
            )
        self.assertEqual(raised.exception.status_code, 409)

    def test_ai_provider_errors_are_reported_as_service_errors(self) -> None:
        with patch.object(main, "summarize_project", side_effect=main.AIUnavailableError("Start Ollama.")):
            with self.assertRaises(HTTPException) as raised:
                main.create_ai_summary(
                    PROJECT_ID, main.AIRequest(provider="ollama"), storage.LOCAL_OWNER_ID
                )
        self.assertEqual(raised.exception.status_code, 503)
        self.assertEqual(raised.exception.detail, "Start Ollama.")


if __name__ == "__main__":
    unittest.main()
