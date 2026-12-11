import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from controller.multi_api_router import MultiAPIRouter
from controller.scrubber import scrub_data, scrub_text_with_stats


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class _CaptureClient:
    def __init__(self, captured):
        self._captured = captured

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def post(self, url, headers=None, json=None):
        self._captured.append({"url": url, "headers": headers, "json": json})
        return _FakeResponse(
            {
                "choices": [{"message": {"content": "ok", "tool_calls": []}}],
                "usage": {"total_tokens": 12},
            }
        )


class TestMultiAPIScrubber(unittest.TestCase):
    def test_scrubber_redacts_keys_tokens_passwords_cookies_and_emails(self):
        raw = (
            "key=" + "sk-" + "proj-abcdefghijklmnopqrstuvwxyz123456 "
            "gh=" + "ghp_" + "1234567890abcdefghij123456 "
            "Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.payload "
            "password: SuperSecret123 "
            "mail: philip@example.nl "
            "Cookie: session=abc123"
        )
        scrubbed, count = scrub_text_with_stats(raw)
        self.assertGreaterEqual(count, 5)
        self.assertNotIn("sk-" + "proj-abcdefghijklmnopqrstuvwxyz123456", scrubbed)
        self.assertNotIn("ghp_" + "1234567890abcdefghij123456", scrubbed)
        self.assertNotIn("SuperSecret123", scrubbed)
        self.assertNotIn("philip@example.nl", scrubbed)
        self.assertNotIn("session=abc123", scrubbed)
        self.assertIn("[REDACTED_API_KEY]", scrubbed)
        self.assertIn("[REDACTED_EMAIL]", scrubbed)

    def test_multi_api_router_scrubs_outbound_cloud_prompt_system_and_history(self):
        captured = []
        router = MultiAPIRouter(
            api_keys={"openai": "sk-test-router-key"},
            client_factory=lambda: _CaptureClient(captured),
        )
        result = asyncio.run(
            router.route_chat(
                provider="openai",
                model="gpt-4o-mini",
                prompt="Gebruik key " + "sk-" + "abcdefghijklmnopqrstuvwxyz123456 en mail alice@example.com",
                system_prompt="wachtwoord: Geheim99",
                history=[{"role": "user", "content": "Bearer eyJhbGciOiJIUzI1NiJ9.abcdef123456"}],
            )
        )
        self.assertEqual(result["status"], "success")
        self.assertTrue(result["scrubber_applied"])
        self.assertGreaterEqual(result["scrubber_redactions"], 4)
        self.assertEqual(len(captured), 1)
        sent = str(captured[0]["json"])
        self.assertNotIn("sk-" + "abcdefghijklmnopqrstuvwxyz123456", sent)
        self.assertNotIn("alice@example.com", sent)
        self.assertNotIn("Geheim99", sent)
        self.assertNotIn("eyJhbGciOiJIUzI1NiJ9.abcdef123456", sent)

    def test_vps_model_selection_prefers_gemma4_and_qwen25_over_phi3(self):
        from controller.ollama_router import select_ollama_model
        from controller.ouroboros_model import select_base_model

        vps_models = [
            "ouroboros:latest",
            "gemma4:latest",
            "qwen2.5:14b",
            "mistral:7b",
            "llama3:8b",
            "phi3:latest",
        ]
        self.assertEqual(select_base_model(vps_models), "llama3:8b")
        self.assertEqual(select_ollama_model(role="code", list_models=lambda: vps_models), "qwen2.5:14b")
        self.assertEqual(select_ollama_model(role="critic", list_models=lambda: vps_models), "qwen2.5:14b")
        self.assertEqual(select_ollama_model(role="default", list_models=lambda: vps_models), "llama3:8b")
        self.assertEqual(select_ollama_model(role="quick", list_models=lambda: vps_models), "phi3:latest")


if __name__ == "__main__":
    unittest.main()
