"""
Código de un solo uso de «Continuar con Apple»: cuando una identidad de Apple entra por primera vez y ninguna cuenta
coincide, el servidor no crea nada; devuelve este código (firmado, 10 minutos) con la identidad ya verificada y la app o la
web preguntan «¿Ya tienes cuenta?». El código sirve para vincular la cuenta con sesión (``POST /account/apple``) o para
crear una cuenta nueva (``POST /auth/apple/create``). Solo vale una vez porque la identidad queda enlazada a una cuenta.
"""
from django.core import signing
from django.utils.translation import gettext as _

from .errors import ApiError

SALT = "api.apple-link-code"
MAX_AGE_SECONDS = 10 * 60


def issue(claims, first_name="", last_name="", encrypted_refresh=None):
    """Código firmado con la identidad (``sub``, ``aud``, email), el nombre que dio Apple y el token ya cifrado (si se canjeó)."""
    payload = {
        "sub": claims["sub"], "aud": claims["aud"], "email": claims["email"], "email_verified": claims["email_verified"],
        "first_name": first_name, "last_name": last_name, "rt": encrypted_refresh or "",
    }
    return signing.dumps(payload, salt=SALT, compress=True)


def read(code):
    """
    Datos de un código válido: ``(claims, first_name, last_name, encrypted_refresh)``. 401 ``invalid_link_code`` si está
    manipulado o caducó (la app vuelve a pedir la hoja de Apple).
    """
    try:
        payload = signing.loads(code, salt=SALT, max_age=MAX_AGE_SECONDS)
        claims = {key: payload[key] for key in ("sub", "aud", "email", "email_verified")}
        return claims, payload["first_name"], payload["last_name"], payload["rt"] or None
    except (signing.BadSignature, KeyError, TypeError):
        raise ApiError("invalid_link_code", _("El acceso con Apple caducó. Vuelve a empezar."), 401)
