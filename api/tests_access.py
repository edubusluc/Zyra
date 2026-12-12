"""Tests de «cómo entras»: ``/api/v1/account/access``, vincular/desvincular Apple (API y web) y su salvaguarda del email."""
import json
import time

from allauth.account.models import EmailAddress
from allauth.socialaccount.models import SocialAccount
from django.contrib.auth import get_user_model
from django.urls import reverse

from api import access, tokens
from api.models import AppleIdentity
from api.tests_apple import NONCE, AppleTestCase, make_token

User = get_user_model()
PASSWORD = "pass-12345-x"


class AccessTestCase(AppleTestCase):
    """Base: una cuenta con contraseña y email confirmado, con su token de dispositivo."""

    def setUp(self):
        """Crea la cuenta, su email confirmado y el token."""
        super().setUp()
        self.user = User.objects.create_user("ana", "ana@example.com", PASSWORD)
        EmailAddress.objects.create(user=self.user, email="ana@example.com", verified=True, primary=True)
        _device, self.raw = tokens.issue_token(self.user, "iPhone")
        self.link_url = reverse("api_account_apple")

    def auth(self):
        """Cabecera de autorización del dispositivo."""
        return {"HTTP_AUTHORIZATION": f"Bearer {self.raw}"}

    def link(self, sub="sub-ana", **extra):
        """POST de vinculación con un token de Apple válido."""
        body = {"identity_token": make_token(sub=sub, **extra), "nonce": NONCE}
        return self.client.post(self.link_url, json.dumps(body), content_type="application/json", **self.auth())

    def unlink(self):
        """DELETE de desvinculación."""
        return self.client.delete(self.link_url, **self.auth())


class AccessMethodsTests(AccessTestCase):
    """``GET /account/access``."""

    def test_lists_methods(self):
        """Contraseña y email confirmado; sin Google ni Apple."""
        data = self.client.get(reverse("api_account_access"), **self.auth()).json()
        self.assertEqual(data, {"password": True, "google": False, "apple": False, "email_verified": True,
                                "apple_available": True})

    def test_requires_token(self):
        """Sin token, 401."""
        self.assertEqual(self.client.get(reverse("api_account_access")).status_code, 401)


class LinkAppleTests(AccessTestCase):
    """Vincular Apple con la sesión iniciada."""

    def test_link_ignores_apple_email(self):
        """Enlaza aunque el correo de Apple sea otro (el correo oculto): la sesión es la prueba."""
        response = self.link(email="xyz@privaterelay.appleid.com")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["apple"])
        self.assertEqual(AppleIdentity.objects.get(user=self.user).subject, "sub-ana")

    def test_link_twice_same_identity_is_idempotent(self):
        """Repetir con el mismo Apple ID no falla."""
        self.link()
        self.assertEqual(self.link(exp=int(time.time()) + 900).status_code, 200)
        self.assertEqual(AppleIdentity.objects.count(), 1)

    def test_identity_of_another_account_is_refused(self):
        """Un Apple ID ya vinculado a otra cuenta da 409 y no se mueve."""
        other = User.objects.create_user("beto", "beto@example.com", PASSWORD)
        AppleIdentity.objects.create(user=other, subject="sub-ana")
        response = self.link()
        self.assertEqual((response.status_code, response.json()["error"]), (409, "apple_already_linked"))
        self.assertEqual(AppleIdentity.objects.get(subject="sub-ana").user, other)

    def test_account_with_other_apple_id_is_refused(self):
        """Si la cuenta ya tiene otro Apple ID, hay que desvincularlo antes."""
        AppleIdentity.objects.create(user=self.user, subject="otro")
        self.assertEqual(self.link().json()["error"], "apple_already_linked")

    def test_unconfirmed_email_blocks_link(self):
        """Con el email sin confirmar no se vincula."""
        EmailAddress.objects.filter(user=self.user).update(verified=False)
        response = self.link()
        self.assertEqual((response.status_code, response.json()["error"]), (403, "email_unconfirmed"))
        self.assertFalse(AppleIdentity.objects.exists())

    def test_bad_token_is_refused(self):
        """Un token de otra app da 401."""
        self.assertEqual(self.link(aud="com.otra.app").status_code, 401)

    def test_disabled_without_configuration(self):
        """Sin ``APPLE_CLIENT_IDS`` responde 404."""
        with self.settings(APPLE_CLIENT_IDS=""):
            self.assertEqual(self.link().status_code, 404)


class UnlinkAppleTests(AccessTestCase):
    """Desvincular Apple."""

    def test_unlink(self):
        """Con contraseña, se puede quitar."""
        AppleIdentity.objects.create(user=self.user, subject="s")
        response = self.unlink()
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["apple"])
        self.assertFalse(AppleIdentity.objects.exists())

    def test_unlink_without_apple_is_404(self):
        """Sin Apple vinculado, 404."""
        self.assertEqual(self.unlink().status_code, 404)

    def test_last_access_method_is_kept(self):
        """Sin contraseña ni Google, Apple no se puede quitar."""
        self.user.set_unusable_password()
        self.user.save()
        AppleIdentity.objects.create(user=self.user, subject="s")
        response = self.unlink()
        self.assertEqual((response.status_code, response.json()["error"]), (409, "last_access_method"))
        self.assertTrue(AppleIdentity.objects.exists())

    def test_google_is_enough_to_unlink(self):
        """Con Google vinculado y sin contraseña sí se puede."""
        self.user.set_unusable_password()
        self.user.save()
        SocialAccount.objects.create(user=self.user, provider="google", uid="g1")
        AppleIdentity.objects.create(user=self.user, subject="s")
        self.assertEqual(self.unlink().status_code, 200)

    def test_unconfirmed_email_blocks_unlink(self):
        """Con el email sin confirmar tampoco se desvincula."""
        AppleIdentity.objects.create(user=self.user, subject="s")
        EmailAddress.objects.filter(user=self.user).update(verified=False)
        self.assertEqual(self.unlink().json()["error"], "email_unconfirmed")
        self.assertTrue(AppleIdentity.objects.exists())


class WebProfileTests(AccessTestCase):
    """«Mi perfil» en la web: cómo entras y desvincular Apple."""

    def test_apple_only_account_is_not_shown_as_google(self):
        """Una cuenta solo de Apple ve «Entras con Apple», no «Entras con Google»."""
        self.user.set_unusable_password()
        self.user.save()
        AppleIdentity.objects.create(user=self.user, subject="s")
        self.client.force_login(self.user)
        html = self.client.get(reverse("my_profile")).content.decode()
        self.assertIn("Entras con Apple", html)
        self.assertNotIn("Entras con Google", html)

    def test_unlink_from_profile(self):
        """El botón desvincula y vuelve al perfil."""
        AppleIdentity.objects.create(user=self.user, subject="s")
        self.client.force_login(self.user)
        response = self.client.post(reverse("unlink_apple"))
        self.assertRedirects(response, reverse("my_profile"), fetch_redirect_response=False)
        self.assertFalse(AppleIdentity.objects.exists())

    def test_unlink_refused_keeps_identity(self):
        """Sin otra forma de entrar, no se quita y se avisa."""
        self.user.set_unusable_password()
        self.user.save()
        AppleIdentity.objects.create(user=self.user, subject="s")
        self.client.force_login(self.user)
        response = self.client.post(reverse("unlink_apple"), follow=True)
        self.assertTrue(AppleIdentity.objects.exists())
        self.assertContains(response, "única forma de entrar")

    def test_unlink_requires_post_and_login(self):
        """GET no hace nada y anónimo va al login."""
        self.assertEqual(self.client.post(reverse("unlink_apple")).status_code, 302)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("unlink_apple")).status_code, 405)

    def test_methods_helper(self):
        """``access.methods`` refleja los tres métodos."""
        AppleIdentity.objects.create(user=self.user, subject="s")
        self.assertTrue(access.methods(self.user)["apple"])
