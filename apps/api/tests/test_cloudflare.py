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
                patch.object(
                    cloudflare,
                    "_ensure_pages_project",
                    return_value=("main", "https://my-site.pages.dev"),
                ) as ensure_project,
                patch.object(cloudflare.subprocess, "Popen", return_value=fake_process) as run_process,
            ):
                url, log = cloudflare.deploy_artifact(artifact, "my-site", "12345678-build")

        self.assertEqual(url, "https://deployai-preview.my-site.pages.dev")
        ensure_project.assert_called_once_with("my-site", "a" * 32, token)
        self.assertNotIn(token, log)
        command = run_process.call_args.args[0]
        self.assertIn(cloudflare.PREVIEW_BRANCH, command)
        self.assertIn("my-site", command)
        self.assertNotIn(token, command)
        self.assertNotIn("--config", command)
        child_environment = run_process.call_args.kwargs["env"]
        self.assertEqual(child_environment["CLOUDFLARE_ACCOUNT_ID"], "a" * 32)
        self.assertEqual(child_environment["CLOUDFLARE_API_TOKEN"], token)
        self.assertNotIn("DEPLOYAI_CLOUDFLARE_API_TOKEN", child_environment)

    def test_creates_missing_pages_project_and_deploys_to_production_branch(self) -> None:
        token = "cloudflare-private-token"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifact = root / "artifact.zip"
            with zipfile.ZipFile(artifact, "w") as archive:
                archive.writestr("index.html", "<h1>Live site</h1>")
            fake_process = FakeProcess(
                b"Deployment complete https://build-123.my-site.pages.dev",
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
                patch.object(
                    cloudflare,
                    "_ensure_pages_project",
                    return_value=("release", "https://my-site.pages.dev"),
                ) as get_project,
                patch.object(cloudflare.subprocess, "Popen", return_value=fake_process) as run_process,
            ):
                url, _ = cloudflare.deploy_artifact(
                    artifact,
                    "my-site",
                    "12345678-build",
                    environment=cloudflare.PRODUCTION_ENVIRONMENT,
                )

        self.assertEqual(url, "https://my-site.pages.dev")
        get_project.assert_called_once_with("my-site", "a" * 32, token)
        command = run_process.call_args.args[0]
        self.assertIn("--branch", command)
        self.assertIn("release", command)

    def test_creates_pages_project_on_main_production_branch(self) -> None:
        with patch.object(
            cloudflare,
            "_pages_project_request",
            side_effect=[
                None,
                {"production_branch": "main", "subdomain": "my-site.pages.dev"},
            ],
        ) as request:
            branch, url = cloudflare._ensure_pages_project("my-site", "a" * 32, "private-token")

        self.assertEqual(branch, "main")
        self.assertEqual(url, "https://my-site.pages.dev")
        self.assertEqual(request.call_args_list[1].args[:3], ("POST", "my-site", "a" * 32))
        self.assertEqual(
            request.call_args_list[1].args[4],
            {"name": "my-site", "production_branch": "main"},
        )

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
                patch.object(
                    cloudflare,
                    "_ensure_pages_project",
                    return_value=("main", "https://my-site.pages.dev"),
                ),
                patch.object(cloudflare.subprocess, "Popen", return_value=fake_process),
            ):
                with self.assertRaises(cloudflare.DeploymentFailure) as raised:
                    cloudflare.deploy_artifact(artifact, "my-site", "12345678-build")

        self.assertNotIn(token, raised.exception.log)
        self.assertIn("[REDACTED_CLOUDFLARE_API_TOKEN]", raised.exception.log)

    def test_validates_custom_domain_hostnames_strictly(self) -> None:
        self.assertEqual(cloudflare.validate_hostname("App.Example.COM."), "app.example.com")
        for invalid in ("https://app.example.com", "127.0.0.1", "*.example.com", "localhost", "a/b.com"):
            with self.subTest(invalid=invalid), self.assertRaises(cloudflare.DeploymentFailure):
                cloudflare.validate_hostname(invalid)

    def test_verifies_live_deployment_url_status(self) -> None:
        class OkResponse:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        with patch.object(cloudflare.urllib.request, "urlopen", return_value=OkResponse()):
            ok = cloudflare.verify_deployment_url("https://my-site.pages.dev")
        self.assertEqual(ok["verification_status"], "verified")
        self.assertEqual(ok["http_status"], 200)

        err = cloudflare.urllib.error.HTTPError("https://my-site.pages.dev", 404, "Not Found", {}, None)
        with patch.object(cloudflare.urllib.request, "urlopen", side_effect=err):
            bad = cloudflare.verify_deployment_url("https://my-site.pages.dev")
        self.assertEqual(bad["verification_status"], "failed")
        self.assertEqual(bad["http_status"], 404)

    def test_pages_domain_lifecycle_normalizes_dns_records(self) -> None:
        raw_pending = {
            "status": "pending",
            "ssl_status": "initializing",
            "validation_data": {
                "method": "txt",
                "txt_name": "_cf-custom-hostname.app.example.com",
                "txt_value": "verify-token-123",
            },
        }
        with (
            patch.dict(
                os.environ,
                {"DEPLOYAI_CLOUDFLARE_API_TOKEN": "token", "DEPLOYAI_CLOUDFLARE_ACCOUNT_ID": "a" * 32},
                clear=True,
            ),
            patch.object(cloudflare, "_ensure_pages_project", return_value=("main", "https://my-site.pages.dev")),
            patch.object(cloudflare, "_pages_domain_request", return_value=raw_pending),
        ):
            added = cloudflare.add_pages_domain("my-site", "app.example.com")
        self.assertEqual(added["cname_target"], "my-site.pages.dev")
        self.assertEqual(added["verification_status"], "pending")
        self.assertEqual(added["verification_data"]["txt_value"], "verify-token-123")

    def test_deletes_cloudflare_pages_project_via_api(self) -> None:
        with (
            patch.dict(
                os.environ,
                {"DEPLOYAI_CLOUDFLARE_API_TOKEN": "token", "DEPLOYAI_CLOUDFLARE_ACCOUNT_ID": "a" * 32},
                clear=True,
            ),
            patch.object(cloudflare, "_pages_project_request", return_value={}) as request,
        ):
            cloudflare.delete_pages_project("my-site")
        request.assert_called_once_with("DELETE", "my-site", "a" * 32, "token")


if __name__ == "__main__":
    unittest.main()
