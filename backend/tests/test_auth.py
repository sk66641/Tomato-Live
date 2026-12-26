from datetime import datetime, timedelta, timezone

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException

from app.core import security
from app.core.config import settings


def test_supabase_es256_access_token_is_verified_with_project_key(monkeypatch):
    private_key = ec.generate_private_key(ec.SECP256R1())
    public_key = private_key.public_key()
    token = security.jwt.encode(
        {
            "sub": "user-1",
            "iss": "https://project.supabase.co/auth/v1",
            "aud": "authenticated",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
            "app_metadata": {"tomato_role": "customer"},
        },
        private_key,
        algorithm="ES256",
        headers={"kid": "project-key"},
    )

    class FakeJwksClient:
        def get_signing_key_from_jwt(self, received_token):
            assert received_token == token
            return type("SigningKey", (), {"key": public_key})()

    monkeypatch.setattr(settings, "supabase_url", "https://project.supabase.co")
    monkeypatch.setattr(settings, "supabase_jwt_audience", "authenticated")
    monkeypatch.setattr(security, "_jwks_client", lambda _: FakeJwksClient())

    assert security.decode_access_token(token) == {
        "id": "user-1",
        "role": "customer",
        "roles": ["customer"],
    }


def test_supabase_access_token_uses_server_managed_role(monkeypatch):
    claims = {
        "sub": "user-1",
        "iss": "https://project.supabase.co/auth/v1",
        "aud": "authenticated",
        "app_metadata": {"tomato_role": "customer"},
        "user_metadata": {"tomato_role": "admin"},
    }

    class FakeJwksClient:
        def get_signing_key_from_jwt(self, token):
            assert token == "supabase-token"
            return type("SigningKey", (), {"key": "public-key"})()

    monkeypatch.setattr(settings, "supabase_url", "https://project.supabase.co")
    monkeypatch.setattr(security, "_jwks_client", lambda _: FakeJwksClient())
    monkeypatch.setattr(security.jwt, "decode", lambda *_args, **_kwargs: claims)

    assert security.decode_access_token("supabase-token") == {
        "id": "user-1",
        "role": "customer",
        "roles": ["customer"],
    }


def test_missing_supabase_role_defaults_to_customer_not_user_metadata(monkeypatch):
    claims = {
        "sub": "user-1",
        "user_metadata": {"tomato_role": "admin"},
    }

    class FakeJwksClient:
        def get_signing_key_from_jwt(self, _token):
            return type("SigningKey", (), {"key": "public-key"})()

    monkeypatch.setattr(settings, "supabase_url", "https://project.supabase.co")
    monkeypatch.setattr(security, "_jwks_client", lambda _: FakeJwksClient())
    monkeypatch.setattr(security.jwt, "decode", lambda *_args, **_kwargs: claims)

    assert security.decode_access_token("supabase-token") == {
        "id": "user-1",
        "role": "customer",
        "roles": ["customer"],
    }


def test_unknown_supabase_app_role_does_not_remove_customer_access(monkeypatch):
    claims = {
        "sub": "user-1",
        "app_metadata": {"tomato_role": "superadmin"},
    }

    class FakeJwksClient:
        def get_signing_key_from_jwt(self, _token):
            return type("SigningKey", (), {"key": "public-key"})()

    monkeypatch.setattr(settings, "supabase_url", "https://project.supabase.co")
    monkeypatch.setattr(security, "_jwks_client", lambda _: FakeJwksClient())
    monkeypatch.setattr(security.jwt, "decode", lambda *_args, **_kwargs: claims)

    assert security.decode_access_token("supabase-token") == {
        "id": "user-1",
        "role": "customer",
        "roles": ["customer"],
    }


def test_workspace_header_selects_only_a_server_granted_role(monkeypatch):
    claims = {
        "sub": "user-1",
        "app_metadata": {
            "tomato_role": "customer",
            "tomato_roles": ["restaurant", "rider"],
        },
    }

    class FakeJwksClient:
        def get_signing_key_from_jwt(self, _token):
            return type("SigningKey", (), {"key": "public-key"})()

    monkeypatch.setattr(settings, "supabase_url", "https://project.supabase.co")
    monkeypatch.setattr(security, "_jwks_client", lambda _: FakeJwksClient())
    monkeypatch.setattr(security.jwt, "decode", lambda *_args, **_kwargs: claims)

    assert security.decode_access_token("supabase-token", "rider") == {
        "id": "user-1",
        "role": "rider",
        "roles": ["customer", "restaurant", "rider"],
    }
    with pytest.raises(HTTPException) as error:
        security.decode_access_token("supabase-token", "admin")
    assert error.value.status_code == 403


def test_supabase_unknown_signing_key_identifies_project_url_mismatch(monkeypatch):
    class FakeJwksClient:
        def get_signing_key_from_jwt(self, _token):
            raise security.jwt.PyJWKClientError("signing key not found")

    monkeypatch.setattr(settings, "supabase_url", "https://wrong-project.supabase.co")
    monkeypatch.setattr(security, "_jwks_client", lambda _: FakeJwksClient())

    with pytest.raises(HTTPException) as error:
        security.decode_access_token("supabase-token")

    assert error.value.status_code == 401
    assert "SUPABASE_URL matches the token issuer" in error.value.detail
