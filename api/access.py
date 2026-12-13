"""
Cómo entra una cuenta (contraseña, Google, Apple) y las reglas para vincular o desvincular Apple desde «Mi perfil».
Lo usan la API de la app y la web. Vincular se hace con la sesión ya iniciada: no se mira el email de Apple, la sesión es
la prueba de que la cuenta es de quien lo pide. Para cambiar cómo se entra el email de la cuenta debe estar confirmado
(así nadie añade un acceso nuevo a una cuenta cuyo email es de otra persona) y nunca se deja a la cuenta sin acceso.
"""
from allauth.socialaccount.models import SocialAccount
from django.utils.translation import gettext as _

from core import email_verification

from . import apple_tokens
from .errors import ApiError
from .models import AppleIdentity


def methods(user):
    """Métodos de acceso de la cuenta: ``{"password", "google", "apple", "email_verified"}`` (booleanos)."""
    return {
        "password": user.has_usable_password(),
        "google": SocialAccount.objects.filter(user=user, provider="google").exists(),
        "apple": AppleIdentity.objects.filter(user=user).exists(),
        "email_verified": email_verification.is_verified(user),
    }


def require_confirmed_email(user):
    """Lanza 403 ``email_unconfirmed`` si el email de la cuenta no está confirmado."""
    if not email_verification.is_verified(user):
        raise ApiError("email_unconfirmed", _("Confirma tu email antes de cambiar cómo entras en Zyra."), 403)


def link_apple(user, claims):
    """
    Enlaza la identidad de Apple (``claims`` de ``verify_identity_token``) a ``user``. 403 ``email_unconfirmed`` si el email
    no está confirmado; 409 ``apple_already_linked`` si esa identidad es de otra cuenta o la cuenta ya tiene otra
    identidad de Apple. Repetir con la misma identidad no hace nada.
    """
    require_confirmed_email(user)
    existing = AppleIdentity.objects.filter(subject=claims["sub"]).first()
    if existing is not None:
        if existing.user_id == user.id:
            return
        raise ApiError("apple_already_linked", _("Ese Apple ID ya está vinculado a otra cuenta de Zyra."), 409)
    if AppleIdentity.objects.filter(user=user).exists():
        raise ApiError("apple_already_linked", _("Tu cuenta ya tiene otro Apple ID vinculado. Desvincúlalo antes."), 409)
    AppleIdentity.objects.create(user=user, subject=claims["sub"])


def unlink_apple(user):
    """
    Quita el Apple ID de ``user``. 403 ``email_unconfirmed`` si el email no está confirmado; 404 si no tenía; 409
    ``last_access_method`` si Apple es su único modo de entrar (sin contraseña ni Google). Revoca antes el acceso en Apple
    (la app deja de salir en Ajustes > Apple ID); si Apple falla, se anota y la identidad se quita igualmente.
    """
    require_confirmed_email(user)
    identity = AppleIdentity.objects.filter(user=user).first()
    if identity is None:
        raise ApiError("not_found", _("No encontrado."), 404)
    state = methods(user)
    if not (state["password"] or state["google"]):
        raise ApiError("last_access_method", _(
            "Apple es tu única forma de entrar. Añade una contraseña antes de desvincularlo."), 409)
    apple_tokens.revoke(user)
    identity.delete()
