import io
import json
import unittest
import urllib.request
import zipfile
from unittest.mock import patch

from app import github_import


def _static_site_archive() -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("demo-main/index.html", "<h1>GitHub import</h1>")
    return output.getvalue()


class FakeResponse:
    def __init__(self, data: bytes):
        self.data = data
        self.offset = 0
        self.headers = {"Content-Length": str(len(data))}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            size = len(self.data)
        chunk = self.data[self.offset : self.offset + size]
        self.offset += len(chunk)
        return chunk


class FakeOpener:
    def __init__(self, responses: list[FakeResponse]):
        self.responses = iter(responses)
        self.urls: list[str] = []

    def open(self, request, timeout: int):
        self.urls.append(request.full_url)
        return next(self.responses)


class GitHubImportTests(unittest.TestCase):
    def test_only_accepts_canonical_public_github_repository_urls(self) -> None:
        self.assertEqual(
            github_import._parse_repository_url("https://github.com/octo/demo.git"),
            ("octo", "demo"),
        )
        for value in (
            "http://github.com/octo/demo",
            "https://github.com.evil.test/octo/demo",
            "https://github.com/octo/demo/tree/main",
            "https://user@github.com/octo/demo",
        ):
            with self.subTest(value=value), self.assertRaises(github_import.GitHubImportError):
                github_import._parse_repository_url(value)

    def test_import_uses_default_branch_and_downloads_from_github(self) -> None:
        archive = _static_site_archive()
        opener = FakeOpener(
            [
                FakeResponse(json.dumps({"private": False, "default_branch": "main"}).encode()),
                FakeResponse(archive),
            ]
        )
        with patch.object(github_import.urllib.request, "build_opener", return_value=opener):
            result = github_import.download_public_repository("https://github.com/octo/demo")

        self.assertEqual(result.owner, "octo")
        self.assertEqual(result.repository, "demo")
        self.assertEqual(result.branch, "main")
        self.assertEqual(result.data, archive)
        self.assertTrue(opener.urls[0].startswith("https://api.github.com/repos/octo/demo"))
        self.assertTrue(opener.urls[1].endswith("/zipball/main"))

    def test_explicit_branch_is_encoded_as_one_path_parameter(self) -> None:
        opener = FakeOpener(
            [
                FakeResponse(json.dumps({"private": False, "default_branch": "main"}).encode()),
                FakeResponse(_static_site_archive()),
            ]
        )
        with patch.object(github_import.urllib.request, "build_opener", return_value=opener):
            result = github_import.download_public_repository(
                "https://github.com/octo/demo", "feature/preview"
            )

        self.assertEqual(result.branch, "feature/preview")
        self.assertTrue(opener.urls[1].endswith("/zipball/feature%2Fpreview"))

    def test_rejects_private_repositories_and_unsafe_branches(self) -> None:
        with self.assertRaisesRegex(github_import.GitHubImportError, "valid branch"):
            github_import._validate_branch("../main")
        with self.assertRaisesRegex(github_import.GitHubImportError, "Only public"):
            github_import._validate_default_branch(
                json.dumps({"private": True, "default_branch": "main"}).encode()
            )

    def test_rejects_oversized_archives(self) -> None:
        opener = FakeOpener(
            [
                FakeResponse(json.dumps({"private": False, "default_branch": "main"}).encode()),
                FakeResponse(b"12345"),
            ]
        )
        with (
            patch.object(github_import, "MAX_ARCHIVE_BYTES", 4),
            patch.object(github_import.urllib.request, "build_opener", return_value=opener),
            self.assertRaises(github_import.GitHubImportError) as raised,
        ):
            github_import.download_public_repository("https://github.com/octo/demo")
        self.assertEqual(raised.exception.status_code, 413)

    def test_redirect_handler_rejects_untrusted_hosts(self) -> None:
        handler = github_import._SafeGitHubRedirectHandler()
        request = urllib.request.Request("https://api.github.com/repos/octo/demo/zipball/main")
        for target in (
            "https://attacker.example/archive.zip",
            "https://codeload.github.com:invalid/archive.zip",
        ):
            with self.subTest(target=target), self.assertRaisesRegex(
                github_import.GitHubImportError, "unsafe archive redirect"
            ):
                handler.redirect_request(request, None, 302, "Found", {}, target)


if __name__ == "__main__":
    unittest.main()
