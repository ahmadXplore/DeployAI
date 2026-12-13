import json
import os
import unittest
from unittest.mock import patch

from app import ai_assistant


class AIProviderTests(unittest.TestCase):
    def test_status_reports_configuration_without_exposing_credentials(self) -> None:
        secret = "gsk_private_test_key"
        with patch.dict(os.environ, {"DEPLOYAI_GROQ_API_KEY": secret}, clear=True):
            status = ai_assistant.provider_status()

        self.assertTrue(status["ollama"]["configured"])
        self.assertTrue(status["groq"]["configured"])
        self.assertNotIn(secret, str(status))

    def test_groq_diagnosis_sends_only_safe_diagnostic_signals(self) -> None:
        stages = [
            {
                "stage_name": "build",
                "status": "failed",
                "exit_code": 1,
                "error": "Compilation failed",
                "log_text": (
                    "Module not found: private-source-snippet "
                    "Authorization: Bearer gsk_private_test_key"
                ),
            }
        ]
        with patch.object(ai_assistant, "_complete", return_value="Diagnosis") as complete:
            result = ai_assistant.diagnose_build(
                {"framework": "react-vite", "package_manager": "npm"},
                {"build_script": "build", "test_script": None, "output_directory": "dist"},
                {"status": "failed"},
                stages,
                "groq",
            )

        sent_context = complete.call_args.args[2]
        self.assertEqual(result, "Diagnosis")
        self.assertEqual(sent_context["stages"][0]["diagnostic_signals"], ["dependency_resolution"])
        self.assertNotIn("log_text", str(sent_context))
        self.assertNotIn("private-source-snippet", str(sent_context))
        self.assertNotIn("gsk_private_test_key", str(sent_context))

    def test_ollama_diagnosis_uses_only_local_sanitized_logs(self) -> None:
        stages = [
            {
                "stage_name": "build",
                "status": "failed",
                "exit_code": 1,
                "error": None,
                "log_text": "Authorization: Bearer local-secret\nModule not found: vite",
            }
        ]
        with patch.object(ai_assistant, "_complete", return_value="Diagnosis") as complete:
            ai_assistant.diagnose_build(
                {"framework": "react-vite", "package_manager": "npm"},
                {"build_script": "build", "test_script": None, "output_directory": "dist"},
                {"status": "failed"},
                stages,
                "ollama",
            )

        local_log = complete.call_args.args[2]["stages"][0]["local_log_excerpt"]
        self.assertIn("Module not found: vite", local_log)
        self.assertNotIn("local-secret", local_log)

    def test_groq_request_uses_server_side_key_and_default_model(self) -> None:
        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return b'{"choices":[{"message":{"content":"Summary"}}]}'

        with (
            patch.dict(os.environ, {"DEPLOYAI_GROQ_API_KEY": "gsk_test"}, clear=True),
            patch.object(ai_assistant.urllib.request, "urlopen", return_value=FakeResponse()) as urlopen,
        ):
            result = ai_assistant._complete("groq", "Summarize safely.", {"framework": "static-html"})

        request = urlopen.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(result, "Summary")
        self.assertEqual(request.full_url, ai_assistant.GROQ_API_URL)
        self.assertEqual(request.get_header("Authorization"), "Bearer gsk_test")
        self.assertEqual(request.get_header("User-agent"), "DeployAI/0.3")
        self.assertEqual(payload["model"], ai_assistant.DEFAULT_GROQ_MODEL)

    def test_groq_requires_api_key(self) -> None:
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(ai_assistant.AIUnavailableError):
            ai_assistant._complete("groq", "Summarize safely.", {})

    def test_groq_distinguishes_401_and_403_errors(self) -> None:
        for code, expected in (
            (401, "Groq rejected the API key. Check DEPLOYAI_GROQ_API_KEY in .env."),
            (403, "Groq denied the request (HTTP 403). Check your Groq API key permissions or model access."),
        ):
            error = ai_assistant.urllib.error.HTTPError(
                ai_assistant.GROQ_API_URL, code, "Forbidden", {}, None
            )
            with (
                self.subTest(code=code),
                patch.dict(os.environ, {"DEPLOYAI_GROQ_API_KEY": "gsk_test"}, clear=True),
                patch.object(ai_assistant.urllib.request, "urlopen", side_effect=error),
                self.assertRaises(ai_assistant.AIRequestError) as raised,
            ):
                ai_assistant._complete("groq", "Summarize safely.", {})
            self.assertEqual(str(raised.exception), expected)


if __name__ == "__main__":
    unittest.main()
