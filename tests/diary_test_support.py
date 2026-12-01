"""Isolated dependencies shared by the case diary API tests."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import URLError

import jwt
import mongomock
from bson import ObjectId
from fastapi.testclient import TestClient

from igwa_diary import api, database, publisher


USER_A = "111111111111111111111111"
USER_B = "222222222222222222222222"
SECRET = "isolated-test-signing-secret-never-used-in-production"
ORIGIN = "https://diary.test"
JWT_ENV = {
    "DIARY_JWT_ALGORITHM": "HS256",
    "DIARY_JWT_ACCESS_SECRET": SECRET,
    "DIARY_JWT_USER_CLAIM": "sub",
    "DIARY_JWT_TYPE_CLAIM": "tokenType",
    "DIARY_JWT_ACCESS_TYPE": "access",
    "DIARY_JWT_ISSUER": "test-issuer",
    "DIARY_JWT_AUDIENCE": "test-audience",
    "DIARY_JWT_REQUIRED_CLAIMS": "",
}


def token(user_id=USER_A, *, key=SECRET, algorithm="HS256", **overrides):
    claims = {
        "sub": user_id, "exp": int(time.time()) + 300, "tokenType": "access",
        "iss": "test-issuer", "aud": "test-audience",
    }
    claims.update(overrides)
    return jwt.encode(claims, key, algorithm=algorithm)


class IsolatedDiaryTest(unittest.TestCase):
    def setUp(self):
        self.db = mongomock.MongoClient()["test_diary"]
        self.blobs = {}  # fake Blob storage: URL -> PDF bytes
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, JWT_ENV))
        self.enterContext(patch.dict(os.environ, {"BASE_URL": ORIGIN}))
        # mongomock has no sessions. Exercise the transaction's writes with its
        # in-memory collections; a real replica set is needed for rollback semantics.
        session = self.enterContext(patch.object(self.db.client, "start_session"))
        session.return_value.__enter__.return_value = SimpleNamespace(
            with_transaction=lambda callback, **kwargs: callback(None),
        )
        self.enterContext(patch.object(database, "get_mongo_client", return_value=self.db.client))
        self.enterContext(patch.object(database, "get_db_name", return_value=self.db.name))
        self.enterContext(patch.object(api, "OUTPUT_DIR", str(folder)))
        self.enterContext(patch.object(api, "EVIDENCE_DIR", str(folder / "evidence")))
        self.enterContext(patch.object(api, "GENERATED_PDFS", {}))
        self.enterContext(patch.object(api, "_PDF_CACHE_GENERATION", {}))
        self.enterContext(patch("urllib.request.urlopen", side_effect=URLError("Offline test")))
        self.upload = self.enterContext(patch.object(publisher, "upload_pdf_to_blob", side_effect=self.fake_upload))
        self.delete = self.enterContext(patch.object(publisher, "delete_blob", return_value=True))
        self.download = self.enterContext(patch.object(publisher, "download_blob", side_effect=self.blobs_get))
        self.enterContext(patch.object(api, "upload_pdf_to_blob", return_value=None))

    def fake_upload(self, data, filename, **kwargs):
        assert data.startswith(b"%PDF")
        url = f"https://test.public.blob.vercel-storage.com/case_diaries/{ObjectId()}-{filename}"
        self.blobs[url] = data
        return url

    def blobs_get(self, url, **kwargs):
        return self.blobs.get(url)

    @staticmethod
    def client(user_id=USER_A):
        return TestClient(api.app, cookies={"accessToken": token(user_id)},
                          headers={"X-CSRF-Protection": "1"})
