"""Optional local verification with fresh cookies from the Node.js OTP login."""

import os
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from igwa_diary.api import app


class TestNodeIssuedCookies(unittest.TestCase):
    def check_cookie(self, variable):
        path = os.getenv(variable)
        if not path:
            self.skipTest(f"Set {variable} to a local file containing the raw cookie value.")
        value = Path(path).read_text(encoding="utf-8-sig").strip()
        self.assertTrue(value and value.isascii() and not any(c.isspace() for c in value),
                        "Expected a raw ASCII JWT cookie value.")
        # Required FIR fields are absent, so even a valid token cannot create a case.
        with TestClient(app) as client, self.assertLogs("igwa_diary.auth", "INFO") as logs:
            response = client.post("/python/api/process-fir-payload", json={}, headers={
                "Cookie": f"accessToken={value}", "X-CSRF-Protection": "1",
            })
        return response.status_code, logs.records[0].auth_event

    def test_node_access_token_is_accepted(self):
        self.assertEqual(self.check_cookie("DIARY_NODE_ACCESS_TOKEN_FILE"), (422, "authenticated"))

    def test_node_refresh_token_cannot_be_used_as_access_token(self):
        status, event = self.check_cookie("DIARY_NODE_REFRESH_TOKEN_FILE")
        self.assertEqual(status, 401)
        self.assertIn(event, {"invalid_signature", "invalid_signing_algorithm", "token_type_mismatch"})
