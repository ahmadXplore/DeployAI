import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app.storage as storage


class StorageTests(unittest.TestCase):
    def test_existing_analyzed_projects_receive_default_build_configs(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with (
                patch.object(storage, "DATA_DIR", root),
                patch.object(storage, "DATABASE_PATH", root / "test.sqlite3"),
                patch.object(storage, "UPLOADS_DIR", root / "uploads"),
                patch.object(storage, "WORKSPACES_DIR", root / "workspaces"),
                patch.object(storage, "ARTIFACTS_DIR", root / "artifacts"),
            ):
                storage.initialize()
                with storage.connect() as connection:
                    connection.execute(
                        """
                        INSERT INTO projects (id, name, created_at, source_filename, source_path, analysis_json)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            "project-legacy",
                            "Existing project",
                            storage.utc_now(),
                            "source.zip",
                            str(root / "uploads" / "source.zip"),
                            json.dumps(
                                {
                                    "framework": "react-vite",
                                    "install_command": "npm ci",
                                    "build_command": "npm run build",
                                    "output_directory": "dist",
                                }
                            ),
                        ),
                    )
                storage.initialize()
                with storage.connect() as connection:
                    config = connection.execute(
                        "SELECT * FROM build_configs WHERE project_id = ?", ("project-legacy",)
                    ).fetchone()
                    tables = {
                        row["name"]
                        for row in connection.execute(
                            "SELECT name FROM sqlite_master WHERE type = 'table'"
                        ).fetchall()
                    }
                self.assertEqual(config["install_command"], "npm ci")
                self.assertEqual(config["build_script"], "build")
                self.assertEqual(config["output_directory"], "dist")
                self.assertIn("deployments", tables)


if __name__ == "__main__":
    unittest.main()
