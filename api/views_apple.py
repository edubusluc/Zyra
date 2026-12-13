"""Vista de ``/api/v1/auth/apple``: iniciar sesión con Apple. Existe siempre, pero responde 404 si no está configurado."""
from django.http import Http404
from django.utils.translation import gettext as _

from backoffice import logins, signup

from core import ratelimit

from . import apple, apple_accounts, apple_link_code, apple_tokens
from .errors import ApiError
from .fields import text_field
from .views_auth import REGISTER_LIMIT, REGISTER_WINDOW, token_response
from .views_base import ApiView

MAX_TOKEN_LENGTH = 8192


class AppleView(ApiView):
    """``POST /api/v1/auth/apple``: ``identity_token`` de Apple → token de dispositivo."""
    public = True

    def post(self, request):
        """
        Cuerpo ``{"identity_token", "nonce", "first_name"?, "last_name"?, "device_name"?, "authorization_code"?}``. ``nonce`` es el valor en
        claro cuyo SHA-256 la app pasó a Apple. Con ``authorization_code`` (y la clave .p8 configurada) se canjea y se
        guarda el token con el que se revocará el acceso al borrar la cuenta; un fallo ahí no impide entrar. Con éxito, 201 como el login normal. 401 ``invalid_apple_token`` si
        el token no es válido o ya se usó; 503 ``apple_unavailable`` si no hay claves de Apple.
        """
        if not apple.enabled():
            raise Http404
        body = self.json_body(request)
        token = text_field(body, "identity_token", max_length=MAX_TOKEN_LENGTH)
        nonce = text_field(body, "nonce", max_length=256)
        first_name = text_field(body, "first_name", required=False, max_length=150).strip()
        last_name = text_field(body, "last_name", required=False, max_length=150).strip()
        device_name = text_field(body, "device_name", required=False, max_length=100)
        code = text_field(body, "authorization_code", required=False, max_length=MAX_TOKEN_LENGTH)
        with logins.tracking(signup.APPLE):
            try:
                claims = apple.verify_identity_token(token, nonce)
            except apple.AppleTokenError:
                raise ApiError("invalid_apple_token", _("No se pudo iniciar sesión con Apple."), 401)
            except apple.AppleUnavailable:
                raise ApiError("apple_unavailable", _("Apple no responde. Inténtalo de nuevo en un momento."), 503)
            try:
                user = apple_accounts.resolve_user(claims)
            except apple_accounts.NoAccountYet:
                link_code = apple_link_code.issue(claims, first_name, last_name, apple_tokens.exchange(claims, code))
                raise ApiError("apple_no_account", _(
                    "No hay ninguna cuenta de Zyra con el correo de tu Apple ID. ¿Ya tienes cuenta con otro correo?"), 409,
                    extra={"link_code": link_code, "needs_name": not (first_name or last_name)})
        apple_tokens.remember(user, claims, code)
        return token_response(user, device_name)


class AppleCreateView(ApiView):
    """``POST /api/v1/auth/apple/create``: crea la cuenta nueva de una identidad de Apple sin coincidencias."""
    public = True

    def post(self, request):
        """
        Cuerpo ``{"link_code", "first_name"?, "last_name"?, "device_name"?}``. El nombre de Apple (si lo dio) va dentro
        del código; si no hay ninguno ni en el código ni en el cuerpo, 400 ``name_required`` (la app pregunta «¿Cómo te
        llamas?»). 201 como el login. 401 ``invalid_link_code``; 403 ``email_blocked``; 409 ``apple_already_linked`` o
        ``apple_account_exists``; 429 con el mismo límite de altas que el registro.
        """
        if not apple.enabled():
            raise Http404
        body = self.json_body(request)
        link_code = text_field(body, "link_code", max_length=MAX_TOKEN_LENGTH)
        device_name = text_field(body, "device_name", required=False, max_length=100)
        claims, first_name, last_name, encrypted = apple_link_code.read(link_code)
        first_name = text_field(body, "first_name", required=False, max_length=150).strip() or first_name
        last_name = text_field(body, "last_name", required=False, max_length=150).strip() or last_name
        if not (first_name or last_name):
            raise ApiError("name_required", _("Dinos cómo te llamas."), 400)
        if ratelimit.too_many(request, "register-account", REGISTER_LIMIT, REGISTER_WINDOW):
            raise ApiError("rate_limited", _("Demasiados intentos. Inténtalo más tarde."), 429)
        with logins.tracking(signup.APPLE):
            user = apple_accounts.create_account(claims, first_name, last_name)
        apple_tokens.store(user, claims, encrypted)
        return token_response(user, device_name)
