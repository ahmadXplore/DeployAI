import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.storage import _load_local_environment


class LocalEnvironmentTests(unittest.TestCase):
    def test_loads_values_and_preserves_existing_process_environment(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            dotenv_path = Path(temporary) / ".env"
            dotenv_path.write_text(
                "DEPLOYAI_TEST_FROM_DOTENV=loaded\nDEPLOYAI_TEST_OVERRIDE=from-file\n",
                encoding="utf-8",
            )
            with patch.dict(
                os.environ,
                {"DEPLOYAI_TEST_OVERRIDE": "from-process"},
                clear=False,
            ):
                os.environ.pop("DEPLOYAI_TEST_FROM_DOTENV", None)
                _load_local_environment(dotenv_path)
                self.assertEqual(os.environ["DEPLOYAI_TEST_FROM_DOTENV"], "loaded")
                self.assertEqual(os.environ["DEPLOYAI_TEST_OVERRIDE"], "from-process")


if __name__ == "__main__":
    unittest.main()
