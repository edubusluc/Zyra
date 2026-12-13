"""Tests de «Continuar con Apple» en la web: ``core/apple_web.py`` (sin red: claves y token de Apple simulados)."""
import hashlib
import json
from unittest import mock
from urllib.parse import parse_qs, urlparse

from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.core import signing
from django.test import override_settings
from django.urls import reverse

from api.models import AppleIdentity
from api.tests_apple import CLIENT_ID, AppleTestCase, make_token
from core import apple_web

User = get_user_model()
WEB_ID = "es.zyra.web"


@override_settings(APPLE_WEB_CLIENT_ID=WEB_ID)
class AppleWebTests(AppleTestCase):
    """Salida a Apple, vuelta con ``form_post``, «¿Ya tienes cuenta?» y vincular."""

    def begin(self):
        """Pulsa «Continuar con Apple»: devuelve la URL de Apple, el ``state`` y el nonce en claro."""
        response = self.client.post(reverse("apple_login"))
        self.assertEqual(response.status_code, 302)
        query = parse_qs(urlparse(response["Location"]).query)
        state = query["state"][0]
        raw = signing.loads(state, salt=apple_web.STATE_SALT)["n"]
        return response, query, state, raw

    def back(self, state, raw, sub="apple-sub-1", email="ana@example.com", user=None, **claims):
        """Vuelta de Apple: ``POST`` con ``id_token``, ``code`` y ``state`` (token firmado con el nonce de ``raw``)."""
        token = make_token(sub=sub, email=email, aud=WEB_ID, nonce=hashlib.sha256(raw.encode()).hexdigest(), **claims)
        body = {"id_token": token, "code": "c1", "state": state}
        if user:
            body["user"] = json.dumps(user)
        return self.client.post(reverse("apple_callback"), body)

    def confirmed_account(self):
        """Cuenta con contraseña y el email confirmado."""
        account = User.objects.create_user("ana", "ana@example.com", "pass-12345-x")
        EmailAddress.objects.create(user=account, email="ana@example.com", verified=True, primary=True)
        return account

    def test_button_needs_the_web_service_id(self):
        """Sin ``APPLE_WEB_CLIENT_ID`` no hay botón en el login y la salida responde 404."""
        self.assertContains(self.client.get(reverse("login")), "Continuar con Apple")
        with override_settings(APPLE_WEB_CLIENT_ID=""):
            self.assertNotContains(self.client.get(reverse("login")), "Continuar con Apple")
            self.assertEqual(self.client.post(reverse("apple_login")).status_code, 404)

    def test_start_redirects_to_apple_with_signed_state(self):
        """La salida lleva ``form_post``, el Services ID, la vuelta y el SHA-256 del nonce; la marca va en una cookie."""
        response, query, _state, raw = self.begin()
        self.assertTrue(response["Location"].startswith(apple_web.AUTHORIZE_URL))
        self.assertEqual((query["client_id"][0], query["response_mode"][0]), (WEB_ID, "form_post"))
        self.assertTrue(query["redirect_uri"][0].endswith("/accounts/apple/login/callback/"))
        self.assertEqual(query["nonce"][0], hashlib.sha256(raw.encode()).hexdigest())
        self.assertIn(apple_web.STATE_COOKIE, response.cookies)

    def test_start_is_post_only(self):
        """Salir a Apple es ``POST`` (con CSRF): un ``GET`` no."""
        self.assertEqual(self.client.get(reverse("apple_login")).status_code, 405)

    def test_callback_logs_in_a_linked_account(self):
        """Una identidad ya enlazada entra y va a la página principal."""
        account = self.confirmed_account()
        AppleIdentity.objects.create(user=account, subject="apple-sub-1")
        _response, _query, state, raw = self.begin()
        response = self.back(state, raw)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.session["_auth_user_id"], str(account.pk))

    def test_callback_links_account_with_same_verified_email(self):
        """El mismo email verificado en una cuenta confirmada se enlaza sola y entra."""
        account = self.confirmed_account()
        _response, _query, state, raw = self.begin()
        self.back(state, raw)
        self.assertEqual(AppleIdentity.objects.get().user, account)
        self.assertEqual(self.client.session["_auth_user_id"], str(account.pk))

    def test_callback_without_the_state_cookie_is_refused(self):
        """Sin la cookie de la salida (otro navegador) la vuelta se rechaza y no entra nadie."""
        self.confirmed_account()
        _response, _query, state, raw = self.begin()
        self.client.cookies.pop(apple_web.STATE_COOKIE)
        response = self.back(state, raw)
        self.assertRedirects(response, reverse("login"), fetch_redirect_response=False)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_callback_rejects_a_forged_state_or_token(self):
        """Un ``state`` falso o un token con otro nonce no entran."""
        self.confirmed_account()
        _response, _query, state, raw = self.begin()
        self.assertEqual(self.back(state[:-3] + "xyz", raw)["Location"], reverse("login"))
        self.assertEqual(self.back(state, "otro-nonce")["Location"], reverse("login"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_cancelled_in_apple_goes_back_to_login(self):
        """Si la persona cancela en Apple (``error``), vuelve al inicio de sesión."""
        response = self.client.post(reverse("apple_callback"), {"error": "user_cancelled_authorize"})
        self.assertRedirects(response, reverse("login"), fetch_redirect_response=False)

    def test_no_match_asks_and_creates_nothing(self):
        """Sin cuenta coincidente no se crea nada: página «¿Ya tienes cuenta?»."""
        _response, _query, state, raw = self.begin()
        response = self.back(state, raw, user={"name": {"firstName": "Ana", "lastName": "Ruiz"}})
        self.assertRedirects(response, reverse("apple_choice"), fetch_redirect_response=False)
        self.assertEqual((User.objects.count(), AppleIdentity.objects.count()), (0, 0))
        page = self.client.get(reverse("apple_choice"))
        self.assertContains(page, "¿Ya tienes cuenta en Zyra?")
        self.assertNotContains(page, 'name="first_name"')

    def test_choice_without_pending_code_goes_to_login(self):
        """Sin código en la sesión (o caducado) la página manda al inicio de sesión."""
        self.assertRedirects(self.client.get(reverse("apple_choice")), reverse("login"), fetch_redirect_response=False)

    def test_create_account_without_name_asks_for_it(self):
        """Apple no dio el nombre: la página lo pide y sin él no se crea (400)."""
        _response, _query, state, raw = self.begin()
        self.back(state, raw)
        self.assertContains(self.client.get(reverse("apple_choice")), 'name="first_name"')
        response = self.client.post(reverse("apple_choice"))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(User.objects.count(), 0)

    def test_create_account(self):
        """«No, crear una cuenta nueva»: cuenta sin contraseña, email verificado y sesión iniciada."""
        _response, _query, state, raw = self.begin()
        self.back(state, raw)
        response = self.client.post(reverse("apple_choice"), {"first_name": "Ana", "last_name": "Ruiz"})
        self.assertEqual(response.status_code, 302)
        user = User.objects.get(email="ana@example.com")
        self.assertFalse(user.has_usable_password())
        self.assertEqual(user.first_name, "Ana")
        self.assertTrue(EmailAddress.objects.filter(user=user, verified=True).exists())
        self.assertEqual(AppleIdentity.objects.get().user, user)
        self.assertEqual(self.client.session["_auth_user_id"], str(user.pk))

    def test_link_after_login(self):
        """«Sí, entrar con mi cuenta»: tras iniciar sesión, ``/accounts/apple/link/`` vincula el Apple ID guardado."""
        _response, _query, state, raw = self.begin()
        self.back(state, raw, email="oculto@privaterelay.appleid.com")
        account = self.confirmed_account()
        self.client.force_login(account)
        response = self.client.get(reverse("apple_link"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(AppleIdentity.objects.get().user, account)

    def test_link_with_unconfirmed_email_is_refused(self):
        """Con el email sin confirmar no se vincula (misma regla que en el perfil)."""
        _response, _query, state, raw = self.begin()
        self.back(state, raw, email="oculto@privaterelay.appleid.com")
        account = User.objects.create_user("beto", "beto@example.com", "pass-12345-x")
        self.client.force_login(account)
        self.client.get(reverse("apple_link"))
        self.assertEqual(AppleIdentity.objects.count(), 0)

    def test_link_requires_login(self):
        """Sin sesión, ``/accounts/apple/link/`` pide iniciarla."""
        self.assertEqual(self.client.get(reverse("apple_link")).status_code, 302)
        self.assertIn(reverse("login"), self.client.get(reverse("apple_link"))["Location"])
