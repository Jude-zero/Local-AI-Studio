import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import LocalAIStudio


class ProtocolTests(unittest.TestCase):
    def test_session_protocol_tokens_are_unique(self):
        first = LocalAIStudio.protocol_tokens("nonce-one")
        second = LocalAIStudio.protocol_tokens("nonce-two")
        self.assertTrue(set(first.values()).isdisjoint(set(second.values())))
        self.assertIn("nonce-one", first["ready"])
        self.assertIn("nonce-two", second["done"])


class RedactionTests(unittest.TestCase):
    def redact(self, value):
        return LocalAIStudio.LocalAIStudio._redact(value)

    def test_bearer_token_is_hidden(self):
        result = self.redact("Authorization: Bearer abc.def.ghi")
        self.assertNotIn("abc.def.ghi", result)
        self.assertIn("Bearer <已隐藏>", result)

    def test_assignment_with_quoted_value_is_hidden(self):
        result = self.redact('password="long secret value" token: abc123')
        self.assertNotIn("long secret value", result)
        self.assertNotIn("abc123", result)
        self.assertEqual(result.count("<已隐藏>"), 2)

    def test_command_line_secret_argument_is_hidden(self):
        result = self.redact('tool.exe --token "secret with spaces" --api-key=abc123')
        self.assertNotIn("secret with spaces", result)
        self.assertNotIn("abc123", result)

    def test_json_credential_is_hidden(self):
        result = self.redact('{"api_key": "abc123", "region": "west"}')
        self.assertNotIn("abc123", result)
        self.assertIn("west", result)

    def test_private_key_body_is_hidden(self):
        result = self.redact("-----BEGIN PRIVATE KEY-----\\nprivate-material\\n-----END PRIVATE KEY-----")
        self.assertNotIn("private-material", result)
        self.assertIn("<已隐藏>", result)

    def test_non_secret_text_is_preserved(self):
        original = "普通输出 C:\\Projects\\NAS --mode fast region=west"
        self.assertEqual(self.redact(original), original)


if __name__ == "__main__":
    unittest.main()
