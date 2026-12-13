"""Vistas de ``/api/v1/account/access`` y ``/api/v1/account/apple``: cómo entra la cuenta y vincular o desvincular Apple."""
from django.http import Http404
from django.utils.translation import gettext as _

from . import access, apple, apple_link_code, apple_tokens
from .errors import ApiError
from .fields import text_field
from .responses import json_ok
from .views_apple import MAX_TOKEN_LENGTH
from .views_base import ApiView


class AccessView(ApiView):
    """``GET /api/v1/account/access``: métodos de acceso de la cuenta."""

    def get(self, request):
        """Devuelve ``{"password", "google", "apple", "email_verified", "apple_available"}`` (booleanos)."""
        return json_ok({**access.methods(request.user), "apple_available": apple.enabled()})


class AppleLinkView(ApiView):
    """``POST``/``DELETE /api/v1/account/apple``: vincular o desvincular el Apple ID de la cuenta con sesión iniciada."""

    def post(self, request):
        """
        Cuerpo ``{"identity_token", "nonce", "authorization_code"?}`` como en ``/auth/apple``, o ``{"link_code"}`` (el de un ``409 apple_no_account``, para vincular tras iniciar sesión). Vincula sin mirar el email de Apple. 404 si Apple
        no está configurado; 401 ``invalid_apple_token``; 503 ``apple_unavailable``; 403 ``email_unconfirmed``; 409
        ``apple_already_linked``. Devuelve los métodos de acceso.
        """
        if not apple.enabled():
            raise Http404
        body = self.json_body(request)
        link_code = text_field(body, "link_code", required=False, max_length=MAX_TOKEN_LENGTH)
        if link_code:
            claims, _first, _last, encrypted = apple_link_code.read(link_code)
            access.link_apple(request.user, claims)
            apple_tokens.store(request.user, claims, encrypted)
            return json_ok(access.methods(request.user))
        token = text_field(body, "identity_token", max_length=MAX_TOKEN_LENGTH)
        nonce = text_field(body, "nonce", max_length=256)
        code = text_field(body, "authorization_code", required=False, max_length=MAX_TOKEN_LENGTH)
        try:
            claims = apple.verify_identity_token(token, nonce)
        except apple.AppleTokenError:
            raise ApiError("invalid_apple_token", _("No se pudo iniciar sesión con Apple."), 401)
        except apple.AppleUnavailable:
            raise ApiError("apple_unavailable", _("Apple no responde. Inténtalo de nuevo en un momento."), 503)
        access.link_apple(request.user, claims)
        apple_tokens.remember(request.user, claims, code)
        return json_ok(access.methods(request.user))

    def delete(self, request):
        """Desvincula el Apple ID. 403 ``email_unconfirmed``, 404 si no hay, 409 ``last_access_method``. Devuelve los métodos."""
        access.unlink_apple(request.user)
        return json_ok(access.methods(request.user))
