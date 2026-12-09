import io
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from app import cloudflare


class FakeProcess:
    def __init__(self, output: bytes, returncode: int):
        self.stdout = io.BytesIO(output)
        self.returncode = returncode

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.returncode = -9


class CloudflareDeploymentTests(unittest.TestCase):
    def test_requires_project_name_safe_for_cloudflare_cli(self) -> None:
        self.assertEqual(cloudflare.validate_project_name("my-site-2"), "my-site-2")
        for value in ("My-Site", "site name", "-site", "site-"):
            with self.subTest(value=value), self.assertRaises(cloudflare.DeploymentFailure):
                cloudflare.validate_project_name(value)

    def test_configuration_status_does_not_expose_token(self) -> None:
        with patch.dict(
            os.environ,
            {"DEPLOYAI_CLOUDFLARE_API_TOKEN": "private-token", "DEPLOYAI_CLOUDFLARE_ACCOUNT_ID": "0" * 32},
            clear=True,
        ), patch.object(cloudflare.shutil, "which", return_value="wrangler"):
            status = cloudflare.cloudflare_status()
        self.assertTrue(status["configured"])
        self.assertNotIn("private-token", str(status))

    def test_rejects_unsafe_paths_in_artifact_before_extraction(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive_path = root / "unsafe.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("../outside.txt", "unsafe")
            with self.assertRaisesRegex(cloudflare.DeploymentFailure, "unsafe path"):
                cloudflare._extract_artifact(archive_path, root / "site")

    def test_deploys_to_preview_branch_and_redacts_token_from_output(self) -> None:
        token = "cloudflare-private-token"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifact = root / "artifact.zip"
            with zipfile.ZipFile(artifact, "w") as archive:
                archive.writestr("index.html", "<h1>Preview</h1>")
            fake_process = FakeProcess(
                (
                    "Deployment complete https://deployai-preview.my-site.pages.dev "
                    f"token={token}"
                ).encode(),
                0,
            )
            with (
                patch.dict(
                    os.environ,
                    {
                        "DEPLOYAI_CLOUDFLARE_API_TOKEN": token,
                        "DEPLOYAI_CLOUDFLARE_ACCOUNT_ID": "a" * 32,
                        "PATH": os.environ.get("PATH", ""),
                    },
                    clear=True,
                ),
                patch.object(cloudflare.shutil, "which", return_value="wrangler"),
                patch.object(cloudflare, "_wrangler_entrypoint", return_value=["node", "wrangler.js"]),
                patch.object(cloudflare.subprocess, "Popen", return_value=fake_process) as run_process,
            ):
                url, log = cloudflare.deploy_artifact(artifact, "my-site", "12345678-build")

        self.assertEqual(url, "https://deployai-preview.my-site.pages.dev")
        self.assertNotIn(token, log)
        command = run_process.call_args.args[0]
        self.assertIn(cloudflare.PREVIEW_BRANCH, command)
        self.assertIn("my-site", command)
        self.assertNotIn(token, command)
        child_environment = run_process.call_args.kwargs["env"]
        self.assertEqual(child_environment["CLOUDFLARE_API_TOKEN"], token)
        self.assertNotIn("DEPLOYAI_CLOUDFLARE_API_TOKEN", child_environment)

    def test_cloudflare_failure_log_redacts_token(self) -> None:
        token = "cloudflare-private-token"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifact = root / "artifact.zip"
            with zipfile.ZipFile(artifact, "w") as archive:
                archive.writestr("index.html", "page")
            fake_process = FakeProcess(f"Deployment rejected: {token}".encode(), 1)
            with (
                patch.dict(
                    os.environ,
                    {
                        "DEPLOYAI_CLOUDFLARE_API_TOKEN": token,
                        "DEPLOYAI_CLOUDFLARE_ACCOUNT_ID": "a" * 32,
                        "PATH": os.environ.get("PATH", ""),
                    },
                    clear=True,
                ),
                patch.object(cloudflare.shutil, "which", return_value="wrangler"),
                patch.object(cloudflare, "_wrangler_entrypoint", return_value=["node", "wrangler.js"]),
                patch.object(cloudflare.subprocess, "Popen", return_value=fake_process),
            ):
                with self.assertRaises(cloudflare.DeploymentFailure) as raised:
                    cloudflare.deploy_artifact(artifact, "my-site", "12345678-build")

        self.assertNotIn(token, raised.exception.log)
        self.assertIn("[REDACTED_CLOUDFLARE_API_TOKEN]", raised.exception.log)


if __name__ == "__main__":
    unittest.main()
