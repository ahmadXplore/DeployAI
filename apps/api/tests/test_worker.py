import unittest
import tempfile
from pathlib import Path

from app.worker import BuildFailure, _parse_install_command, _workspace_limit_exceeded


class WorkerCommandTests(unittest.TestCase):
    def test_maps_only_fixed_install_commands_to_process_arguments(self) -> None:
        self.assertEqual(_parse_install_command("npm", "npm ci"), ("npm", ["ci"]))
        self.assertEqual(
            _parse_install_command("pnpm", "pnpm install --frozen-lockfile"),
            ("corepack", ["pnpm", "install", "--frozen-lockfile"]),
        )

    def test_rejects_unrecognized_install_commands(self) -> None:
        with self.assertRaisesRegex(BuildFailure, "not allowed"):
            _parse_install_command("npm", "npm ci; whoami")

    def test_detects_workspace_size_and_entry_limits(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "one.txt").write_text("1234", encoding="utf-8")
            (root / "two.txt").write_text("5678", encoding="utf-8")
            self.assertTrue(_workspace_limit_exceeded(root, max_bytes=7))
            self.assertTrue(_workspace_limit_exceeded(root, max_entries=1))
            self.assertFalse(_workspace_limit_exceeded(root, max_bytes=8, max_entries=2))


if __name__ == "__main__":
    unittest.main()
