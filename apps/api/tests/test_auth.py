import os
import unittest
from unittest.mock import Mock, patch

from fastapi import HTTPException
from jwt.exceptions import InvalidTokenError, PyJWKClientConnectionError

from app import auth


class AuthenticationTests(unittest.TestCase):
    def test_local_mode_returns_the_fixed_local_owner(self) -> None:
        with patch.dict(os.environ, {"DEPLOYAI_AUTH_MODE": "local"}):
            self.assertEqual(auth.current_owner_id(None), auth.storage.LOCAL_OWNER_ID)

    def test_neon_mode_requires_a_bearer_token(self) -> None:
        with (
            patch.dict(os.environ, {"DEPLOYAI_AUTH_MODE": "neon"}),
            patch.object(auth, "validate_auth_configuration"),
            patch.object(auth, "_auth_origin", return_value="https://auth.example.test"),
        ):
            with self.assertRaises(HTTPException) as raised:
                auth.current_owner_id(None)
        self.assertEqual(raised.exception.status_code, 401)
        self.assertEqual(raised.exception.headers["WWW-Authenticate"], "Bearer")

    def test_valid_neon_token_resolves_owner_and_checks_expected_claims(self) -> None:
        key = Mock(key="verification-key")
        jwks_client = Mock()
        jwks_client.get_signing_key_from_jwt.return_value = key
        claims = {
            "sub": "neon-user-123",
            "exp": 2_000_000_000,
            "iss": "https://auth.example.test",
            "aud": "https://auth.example.test",
        }
        with (
            patch.dict(
                os.environ,
                {
                    "DEPLOYAI_AUTH_MODE": "neon",
                    "NEON_AUTH_JWKS_URL": "https://auth.example.test/.well-known/jwks.json",
                },
            ),
            patch.object(auth, "validate_auth_configuration"),
            patch.object(auth, "_auth_origin", return_value="https://auth.example.test"),
            patch.object(auth, "_jwks_client", return_value=jwks_client),
            patch.object(auth.jwt, "decode", return_value=claims) as decode,
        ):
            owner_id = auth.current_owner_id("Bearer signed-token")

        self.assertEqual(owner_id, "neon-user-123")
        self.assertEqual(decode.call_args.kwargs["algorithms"], ["EdDSA"])
        self.assertEqual(decode.call_args.kwargs["issuer"], "https://auth.example.test")
        self.assertEqual(decode.call_args.kwargs["audience"], "https://auth.example.test")
        self.assertEqual(decode.call_args.kwargs["options"]["require"], ["exp", "iss", "aud", "sub"])

    def test_banned_neon_user_is_denied(self) -> None:
        jwks_client = Mock()
        jwks_client.get_signing_key_from_jwt.return_value = Mock(key="verification-key")
        with (
            patch.dict(os.environ, {"DEPLOYAI_AUTH_MODE": "neon"}),
            patch.object(auth, "validate_auth_configuration"),
            patch.object(auth, "_auth_origin", return_value="https://auth.example.test"),
            patch.object(auth, "_jwks_client", return_value=jwks_client),
            patch.object(auth.jwt, "decode", return_value={"sub": "banned-user", "banned": True}),
        ):
            with self.assertRaises(HTTPException) as raised:
                auth.current_owner_id("Bearer signed-token")
        self.assertEqual(raised.exception.status_code, 403)

    def test_invalid_neon_token_is_unauthorized(self) -> None:
        jwks_client = Mock()
        jwks_client.get_signing_key_from_jwt.return_value = Mock(key="verification-key")
        with (
            patch.dict(os.environ, {"DEPLOYAI_AUTH_MODE": "neon"}),
            patch.object(auth, "validate_auth_configuration"),
            patch.object(auth, "_auth_origin", return_value="https://auth.example.test"),
            patch.object(auth, "_jwks_client", return_value=jwks_client),
            patch.object(auth.jwt, "decode", side_effect=InvalidTokenError("invalid")),
        ):
            with self.assertRaises(HTTPException) as raised:
                auth.current_owner_id("Bearer invalid-token")
        self.assertEqual(raised.exception.status_code, 401)

    def test_neon_key_service_failure_is_reported_as_unavailable(self) -> None:
        jwks_client = Mock()
        jwks_client.get_signing_key_from_jwt.side_effect = PyJWKClientConnectionError("offline")
        with (
            patch.dict(os.environ, {"DEPLOYAI_AUTH_MODE": "neon"}),
            patch.object(auth, "validate_auth_configuration"),
            patch.object(auth, "_auth_origin", return_value="https://auth.example.test"),
            patch.object(auth, "_jwks_client", return_value=jwks_client),
        ):
            with self.assertRaises(HTTPException) as raised:
                auth.current_owner_id("Bearer signed-token")
        self.assertEqual(raised.exception.status_code, 503)


if __name__ == "__main__":
    unittest.main()
