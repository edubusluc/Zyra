"""Tests del acceso de Apple más allá del login: canjear el código, guardar el token cifrado y revocarlo al borrar la cuenta."""
import base64
import json
from unittest import mock

import jwt
import requests
from allauth.account.models import EmailAddress
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import reverse

from api import access, apple_tokens, tokens
from api.models import AppleIdentity
from api.tests_apple import CLIENT_ID, NONCE, AppleTestCase, make_token
from core.services import delete_account

User = get_user_model()
PASSWORD = "pass-12345-x"
EC_KEY = ec.generate_private_key(ec.SECP256R1())
PEM = EC_KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                           serialization.NoEncryption()).decode()
SIGNIN = {"APPLE_SIGNIN_KEY_BASE64": base64.b64encode(PEM.encode()).decode(), "APPLE_SIGNIN_KEY_ID": "KEY123",
          "APPLE_TEAM_ID": "TEAM123456"}


def reply(status=200, body=None):
    """Respuesta simulada de Apple."""
    response = mock.Mock(status_code=status)
    response.json.return_value = body if body is not None else {}
    return response


@override_settings(**SIGNIN)
class AppleTokensTests(AppleTestCase):
    """Con la clave .p8 configurada."""

    def setUp(self):
        """Cuenta de Apple ya vinculada y Apple simulado."""
        super().setUp()
        self.user = User.objects.create_user("ana", "ana@example.com", PASSWORD)
        EmailAddress.objects.create(user=self.user, email="ana@example.com", verified=True, primary=True)
        self.identity = AppleIdentity.objects.create(user=self.user, subject="sub-ana")
        self.claims = {"sub": "sub-ana", "aud": CLIENT_ID, "email": "ana@example.com", "email_verified": True}

    def test_client_secret_is_signed_for_the_app(self):
        """El secreto de cliente es un ES256 con el Team ID, el Key ID y la app."""
        secret = apple_tokens.client_secret(CLIENT_ID)
        self.assertEqual(jwt.get_unverified_header(secret)["kid"], "KEY123")
        data = jwt.decode(secret, EC_KEY.public_key(), algorithms=["ES256"], audience=apple_tokens.AUDIENCE)
        self.assertEqual((data["iss"], data["sub"]), ("TEAM123456", CLIENT_ID))

    def test_client_secret_tolerates_malformed_base64_setting(self):
        """Comillas, saltos de línea, espacios o el PEM sin codificar en la variable siguen firmando bien."""
        good = SIGNIN["APPLE_SIGNIN_KEY_BASE64"]
        wrapped = "\n".join(good[i:i + 64] for i in range(0, len(good), 64))
        for value in (f'"{good}"', f"'{good}'", f"  {good}\n", wrapped, PEM, PEM.replace("\n", "\\n")):
            with self.subTest(value=value[:20]), override_settings(APPLE_SIGNIN_KEY_BASE64=value):
                secret = apple_tokens.client_secret(CLIENT_ID)
                jwt.decode(secret, EC_KEY.public_key(), algorithms=["ES256"], audience=apple_tokens.AUDIENCE)

    @override_settings(APPLE_SIGNIN_KEY_BASE64="no-es-base64!!" + "A" * 8 + "=extra")
    def test_invalid_key_logs_which_setting_to_check_and_does_not_break_login(self):
        """Una clave irrecuperable se anota nombrando la variable y el canje devuelve None (el acceso no se rompe)."""
        with self.assertLogs("api.apple_tokens", level="ERROR") as logs:
            self.assertIsNone(apple_tokens.exchange(self.claims, "code-1"))
        self.assertIn("No se pudo firmar el secreto de cliente de Apple", logs.output[0])
        self.assertIn("APPLE_SIGNIN_KEY_BASE64", logs.output[0])

    def test_remember_stores_encrypted_refresh_token(self):
        """El código se canjea y el refresh_token se guarda cifrado, con la app que lo pidió."""
        with mock.patch("api.apple_tokens.requests.post", return_value=reply(body={"refresh_token": "r-123"})) as post:
            self.assertTrue(apple_tokens.remember(self.user, self.claims, "code-1"))
        data = post.call_args.kwargs["data"]
        self.assertEqual((data["grant_type"], data["code"], data["client_id"]), ("authorization_code", "code-1", CLIENT_ID))
        self.identity.refresh_from_db()
        self.assertEqual(self.identity.client_id, CLIENT_ID)
        self.assertNotIn("r-123", self.identity.refresh_token)
        self.assertTrue(self.identity.refresh_token)

    def test_remember_without_code_does_nothing(self):
        """Sin código no se llama a Apple."""
        with mock.patch("api.apple_tokens.requests.post") as post:
            self.assertFalse(apple_tokens.remember(self.user, self.claims, ""))
        post.assert_not_called()

    def test_remember_survives_apple_errors(self):
        """Un fallo de Apple o de red no lanza nada ni guarda nada."""
        for result in (reply(400, {"error": "invalid_grant"}), requests.ConnectionError()):
            with self.subTest(result=result), mock.patch("api.apple_tokens.requests.post") as post:
                post.side_effect = result if isinstance(result, Exception) else None
                post.return_value = result
                self.assertFalse(apple_tokens.remember(self.user, self.claims, "c"))
        self.identity.refresh_from_db()
        self.assertEqual(self.identity.refresh_token, "")

    def test_the_log_says_why_apple_refused(self):
        """El aviso lleva el estado y el ``error`` de Apple (nunca el cuerpo entero ni secretos)."""
        body = {"error": "invalid_client", "error_description": "client_id mismatch", "x": "secreto"}
        with mock.patch("api.apple_tokens.requests.post", return_value=reply(400, body)):
            with self.assertLogs("api.apple_tokens", "WARNING") as logs:
                apple_tokens.remember(self.user, self.claims, "c")
        self.assertIn("400 invalid_client: client_id mismatch", logs.output[0])
        self.assertNotIn("secreto", logs.output[0])

    def store(self):
        """Guarda un refresh_token como lo haría el login."""
        with mock.patch("api.apple_tokens.requests.post", return_value=reply(body={"refresh_token": "r-123"})):
            apple_tokens.remember(self.user, self.claims, "c")

    def test_delete_account_revokes_at_apple(self):
        """Borrar la cuenta revoca el refresh_token (con el secreto de la app) y borra la identidad."""
        self.store()
        with mock.patch("api.apple_tokens.requests.post", return_value=reply()) as post:
            delete_account(self.user)
        post.assert_called_once()
        self.assertEqual(post.call_args.args[0], "https://appleid.apple.com/auth/revoke")
        data = post.call_args.kwargs["data"]
        self.assertEqual((data["token"], data["token_type_hint"], data["client_id"]), ("r-123", "refresh_token", CLIENT_ID))
        self.assertFalse(AppleIdentity.objects.exists())
        self.assertFalse(User.objects.filter(pk=self.user.pk).exists())

    def test_unlink_revokes_at_apple(self):
        """Desvincular revoca el refresh_token en Apple y quita la identidad, pero conserva la cuenta."""
        self.store()
        with mock.patch("api.apple_tokens.requests.post", return_value=reply()) as post:
            access.unlink_apple(self.user)
        self.assertEqual(post.call_args.args[0], "https://appleid.apple.com/auth/revoke")
        self.assertEqual(post.call_args.kwargs["data"]["token"], "r-123")
        self.assertFalse(AppleIdentity.objects.exists())
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())

    def test_unlink_still_unlinks_if_apple_fails(self):
        """Si Apple no responde, el vínculo se quita igual."""
        self.store()
        with mock.patch("api.apple_tokens.requests.post", side_effect=requests.Timeout()):
            access.unlink_apple(self.user)
        self.assertFalse(AppleIdentity.objects.exists())

    def test_delete_account_still_deletes_if_apple_fails(self):
        """Si Apple no responde, la cuenta se borra igual."""
        self.store()
        with mock.patch("api.apple_tokens.requests.post", side_effect=requests.Timeout()):
            delete_account(self.user)
        self.assertFalse(User.objects.filter(pk=self.user.pk).exists())

    def test_delete_account_without_apple_does_not_call_apple(self):
        """Una cuenta sin Apple no llama a Apple."""
        other = User.objects.create_user("beto", "beto@example.com", PASSWORD)
        with mock.patch("api.apple_tokens.requests.post") as post:
            delete_account(other)
        post.assert_not_called()

    def test_login_with_code_stores_token(self):
        """``POST /auth/apple`` con ``authorization_code`` guarda el token de la cuenta."""
        body = {"identity_token": make_token(sub="sub-ana"), "nonce": NONCE, "authorization_code": "code-9"}
        with mock.patch("api.apple_tokens.requests.post", return_value=reply(body={"refresh_token": "r-9"})):
            response = self.client.post(reverse("api_apple"), json.dumps(body), content_type="application/json")
        self.assertEqual(response.status_code, 201)
        self.identity.refresh_from_db()
        self.assertTrue(self.identity.refresh_token)

    def test_first_access_keeps_the_token_until_the_account_exists(self):
        """Sin cuenta coincidente el código se canjea al llegar y su token se guarda al crear la cuenta."""
        body = {"identity_token": make_token(sub="sub-nuevo", email="otra@example.com"), "nonce": NONCE,
                "authorization_code": "code-5", "first_name": "Eva"}
        with mock.patch("api.apple_tokens.requests.post", return_value=reply(body={"refresh_token": "r-5"})) as post:
            response = self.client.post(reverse("api_apple"), json.dumps(body), content_type="application/json")
            self.assertEqual(response.json()["error"], "apple_no_account")
            created = self.client.post(reverse("api_apple_create"), json.dumps({"link_code": response.json()["link_code"]}),
                                       content_type="application/json")
        self.assertEqual(created.status_code, 201)
        post.assert_called_once()
        identity = AppleIdentity.objects.get(subject="sub-nuevo")
        self.assertEqual(apple_tokens._fernet().decrypt(identity.refresh_token.encode()).decode(), "r-5")

    def test_link_with_code_stores_token(self):
        """``POST /account/apple`` también guarda el token."""
        self.identity.delete()
        _device, raw = tokens.issue_token(self.user, "iPhone")
        body = {"identity_token": make_token(sub="sub-nuevo"), "nonce": NONCE, "authorization_code": "code-7"}
        with mock.patch("api.apple_tokens.requests.post", return_value=reply(body={"refresh_token": "r-7"})):
            response = self.client.post(reverse("api_account_apple"), json.dumps(body), content_type="application/json",
                                        HTTP_AUTHORIZATION=f"Bearer {raw}")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(AppleIdentity.objects.get(user=self.user).refresh_token)


class WithoutKeyTests(AppleTestCase):
    """Sin clave .p8: nada se canjea ni se revoca, y todo sigue funcionando."""

    def test_not_configured(self):
        """``configured()`` es falso y borrar la cuenta no llama a Apple."""
        user = User.objects.create_user("ana", "ana@example.com", PASSWORD)
        AppleIdentity.objects.create(user=user, subject="s", client_id=CLIENT_ID, refresh_token="x")
        self.assertFalse(apple_tokens.configured())
        with mock.patch("api.apple_tokens.requests.post") as post:
            delete_account(user)
        post.assert_not_called()
        self.assertFalse(User.objects.filter(pk=user.pk).exists())
