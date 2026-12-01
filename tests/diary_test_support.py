"""Isolated dependencies shared by the case diary API tests."""

import os
import base64
import hashlib
import hmac
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit

import jwt
import mongomock
from bson import ObjectId
from fastapi.testclient import TestClient

from igwa_diary import api, database, publisher, storage


USER_A = "111111111111111111111111"
USER_B = "222222222222222222222222"
SECRET = "isolated-test-signing-secret-never-used-in-production"
ORIGIN = "https://diary.test"
EVIDENCE_BLOB_ORIGIN = "https://test.private.blob.vercel-storage.com"
EVIDENCE_BLOB_TOKEN = "vercel_blob_rw_test_isolated"
BLOB_TOKEN = "vercel_blob_rw_shared_isolated"
PUBLIC_BLOB_ORIGIN = "https://test.public.blob.vercel-storage.com"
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
        self.evidence_blobs = {}
        self.evidence_delegations = {}
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, JWT_ENV))
        self.enterContext(patch.dict(os.environ, {"BASE_URL": ORIGIN}))
        self.enterContext(patch.dict(os.environ, {"BLOB_READ_WRITE_TOKEN": BLOB_TOKEN,
                                                  "EVIDENCE_BLOB_READ_WRITE_TOKEN": ""}))
        self.enterContext(patch.object(storage, "_send_with_retries", side_effect=self.fake_evidence_blob_request))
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

    def fake_evidence_blob_request(self, request, timeout, retries, action):
        target = urlsplit(request.full_url)
        headers = {key.lower(): value for key, value in request.header_items()}
        assert target.netloc == "vercel.com"
        if request.method == "PUT":
            assert headers["authorization"] == f"Bearer {BLOB_TOKEN}"
            assert headers["x-vercel-blob-store-id"] == "shared"
            assert headers["x-vercel-blob-access"] == "public"
            assert headers["x-add-random-suffix"] == "1"
            assert headers["content-type"] == headers["x-content-type"]
            pathname = parse_qs(target.query)["pathname"][0]
            assert pathname.startswith("evidences/")
            stem, dot, extension = pathname.rpartition(".")
            url = f"{PUBLIC_BLOB_ORIGIN}/{stem}-{ObjectId()}{dot}{extension}"
            self.evidence_blobs[url] = (request.data, headers["content-type"])
            return 201, json.dumps({"url": url}).encode()
        if target.path == "/api/blob/signed-token":
            assert headers["authorization"] == f"Bearer {EVIDENCE_BLOB_TOKEN}"
            scope = json.loads(request.data)
            assert scope["operations"] == ["get"]
            assert 0 < scope["validUntil"] - time.time() * 1000 <= 300_000
            delegation = str(ObjectId())
            signing_key = str(ObjectId())
            self.evidence_delegations[delegation] = (scope, signing_key)
            return 200, json.dumps({"delegationToken": delegation, "clientSigningToken": signing_key,
                                    "validUntil": scope["validUntil"]}).encode()
        assert target.path == "/api/blob/delete"
        for url in json.loads(request.data)["urls"]:
            self.evidence_blobs.pop(url, None)
        return 200, b"{}"

    def read_signed_evidence_blob(self, url):
        parsed = urlsplit(url)
        params = parse_qs(parsed.query)
        scope, signing_key = self.evidence_delegations[params["vercel-blob-delegation"][0]]
        assert parsed.path == "/" + scope["pathname"]
        assert scope["validUntil"] > time.time() * 1000
        signature = base64.urlsafe_b64decode(params["vercel-blob-signature"][0] + "=")
        canonical = f"operation=get\npathname={scope['pathname']}".encode()
        assert hmac.compare_digest(signature, hmac.new(signing_key.encode(), canonical, hashlib.sha256).digest())
        return self.evidence_blobs[parsed._replace(query="").geturl()]

    @staticmethod
    def client(user_id=USER_A):
        return TestClient(api.app, cookies={"accessToken": token(user_id)},
                          headers={"X-CSRF-Protection": "1"})
