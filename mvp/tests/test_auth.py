"""
Tests for auth utilities: hashing, JWT encode/decode.
Uses FastAPI TestClient for endpoint-level tests.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from fastapi.testclient import TestClient

from app.auth import create_access_token, decode_token, hash_password, verify_password
from app.main import app

client = TestClient(app)


# ── Password hashing ──────────────────────────────────────────────────────────

class TestPasswordHashing:
    def test_hash_is_not_plaintext(self):
        h = hash_password("secret123")
        assert h != "secret123"

    def test_verify_correct_password(self):
        h = hash_password("correct_horse")
        assert verify_password("correct_horse", h) is True

    def test_verify_wrong_password(self):
        h = hash_password("correct_horse")
        assert verify_password("battery_staple", h) is False

    def test_same_password_different_hashes(self):
        # bcrypt includes a random salt
        h1 = hash_password("same_pw")
        h2 = hash_password("same_pw")
        assert h1 != h2

    def test_both_verify_to_true(self):
        pw = "shared_pw"
        assert verify_password(pw, hash_password(pw)) is True


# ── JWT ───────────────────────────────────────────────────────────────────────

class TestJWT:
    def test_encode_decode_roundtrip(self):
        token = create_access_token("user_42")
        data = decode_token(token)
        assert data is not None
        assert data["sub"] == "user_42"

    def test_admin_claim_in_token(self):
        token = create_access_token("admin_user", is_admin=True)
        data = decode_token(token)
        assert data["admin"] is True

    def test_non_admin_claim(self):
        token = create_access_token("regular_user", is_admin=False)
        data = decode_token(token)
        assert data["admin"] is False

    def test_invalid_token_returns_none(self):
        assert decode_token("not.a.valid.jwt") is None

    def test_tampered_token_returns_none(self):
        token = create_access_token("user_x")
        tampered = token[:-4] + "xxxx"
        assert decode_token(tampered) is None

    def test_empty_token_returns_none(self):
        assert decode_token("") is None


# ── API endpoints ─────────────────────────────────────────────────────────────

class TestAuthEndpoints:
    def setup_method(self):
        import time
        self._uid = f"test_user_{int(time.time() * 1000) % 1_000_000}"
        self._pw  = "TestP@ss_99"

    def test_register_new_user(self):
        r = client.post("/auth/register", json={"user_id": self._uid, "password": self._pw})
        assert r.status_code == 200
        assert r.json()["result"] == "ok"

    def test_register_duplicate_idempotent(self):
        client.post("/auth/register", json={"user_id": self._uid, "password": self._pw})
        r = client.post("/auth/register", json={"user_id": self._uid, "password": self._pw})
        assert r.status_code == 200

    def test_login_success(self):
        client.post("/auth/register", json={"user_id": self._uid, "password": self._pw})
        r = client.post("/auth/login", json={"user_id": self._uid, "password": self._pw})
        assert r.status_code == 200
        assert "access_token" in r.json()

    def test_login_wrong_password(self):
        client.post("/auth/register", json={"user_id": self._uid, "password": self._pw})
        r = client.post("/auth/login", json={"user_id": self._uid, "password": "wrong!"})
        assert r.status_code == 401

    def test_login_unknown_user(self):
        r = client.post("/auth/login", json={"user_id": "ghost_9999", "password": "pw"})
        assert r.status_code == 401

    def test_set_flags_requires_auth(self):
        r = client.post("/auth/set_flags", json={"subscribed": True})
        assert r.status_code == 401

    def test_set_flags_with_valid_token(self):
        client.post("/auth/register", json={"user_id": self._uid, "password": self._pw})
        login = client.post("/auth/login", json={"user_id": self._uid, "password": self._pw})
        token = login.json()["access_token"]
        r = client.post(
            "/auth/set_flags",
            json={"subscribed": True, "execution_enabled": True},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r.status_code == 200
        assert r.json()["subscribed"] is True


# ── Signal endpoints ──────────────────────────────────────────────────────────

class TestSignalEndpoints:
    def test_health(self):
        r = client.get("/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"

    def test_run_sample_mode_no_auth(self):
        r = client.post("/signals/run", json={
            "symbol": "EURUSD", "timeframe": "1H",
            "account_equity": 10000, "mode": "sample", "demo_force": True,
        })
        assert r.status_code == 200
        body = r.json()
        assert "signal" in body

    def test_run_live_mode_requires_subscription(self):
        r = client.post("/signals/run", json={
            "symbol": "EURUSD", "timeframe": "1H",
            "account_equity": 10000, "mode": "live",
        })
        assert r.status_code == 403

    def test_invalid_equity_rejected(self):
        r = client.post("/signals/run", json={
            "symbol": "EURUSD", "timeframe": "1H",
            "account_equity": -500, "mode": "sample",
        })
        assert r.status_code == 422

    def test_latest_signal_after_run(self):
        client.post("/signals/run", json={
            "symbol": "EURUSD", "timeframe": "1H",
            "account_equity": 10000, "mode": "sample", "demo_force": True,
        })
        r = client.get("/signals/latest")
        assert r.status_code == 200
