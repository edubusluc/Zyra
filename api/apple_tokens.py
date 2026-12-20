"""
Tokens de «Iniciar sesión con Apple» más allá del acceso: canjear el código de autorización por un ``refresh_token`` y
revocarlo al borrar la cuenta (la App Store exige que borrar la cuenta revoque el acceso de Apple).

Se firma con la clave ``.p8`` de «Sign in with Apple» (``APPLE_SIGNIN_*``). Sin ella ``configured()`` es falso y nada de
esto se hace; un fallo de red o de Apple se anota y nunca impide entrar ni borrar la cuenta. El ``refresh_token`` se
guarda cifrado (Fernet con una clave derivada de ``SECRET_KEY``) y se borra con la cuenta.
"""
import base64
import hashlib
import logging
import time
from pathlib import Path

import jwt
import requests
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings

from .models import AppleIdentity

logger = logging.getLogger(__name__)
AUDIENCE = "https://appleid.apple.com"
# El secreto de cliente solo se usa en cada llamada: vida corta (Apple admite hasta 6 meses).
SECRET_TTL_SECONDS = 5 * 60
TIMEOUT_SECONDS = 5


def _team_id():
    """Team ID de Apple: ``APPLE_TEAM_ID`` o, si falta, el de APNs."""
    return settings.APPLE_TEAM_ID or settings.APNS_TEAM_ID


def configured():
    """True si hay clave ``.p8`` de «Sign in with Apple», su Key ID y el Team ID."""
    return bool(settings.APPLE_SIGNIN_KEY_PATH or settings.APPLE_SIGNIN_KEY_BASE64) and bool(
        settings.APPLE_SIGNIN_KEY_ID and _team_id())


def _decode_key(value):
    """PEM a partir del valor de ``APPLE_SIGNIN_KEY_BASE64``, tolerando comillas, espacios, saltos de línea y un PEM sin codificar.

    Si no se puede decodificar lanza ``ValueError`` diciendo qué variable revisar (sin incluir el valor, que es secreto).
    """
    text = value.strip().strip("\"'").strip()
    if text.startswith("-----BEGIN"):
        return text.replace("\\n", "\n")
    compact = "".join(text.split())
    try:
        return base64.b64decode(compact, validate=True).decode()
    except ValueError as error:
        raise ValueError(
            "APPLE_SIGNIN_KEY_BASE64 no es base64 válido: vuelve a generarlo en una sola línea con "
            "`base64 -w0 AuthKey_XXX.p8` y pégalo sin comillas ni texto añadido") from error


def _read_key():
    """Contenido PEM de la clave (de ``APPLE_SIGNIN_KEY_BASE64`` o del archivo ``APPLE_SIGNIN_KEY_PATH``)."""
    if settings.APPLE_SIGNIN_KEY_BASE64:
        return _decode_key(settings.APPLE_SIGNIN_KEY_BASE64)
    return Path(settings.APPLE_SIGNIN_KEY_PATH).read_text()


def client_secret(client_id):
    """Secreto de cliente: un JWT ES256 firmado con la clave ``.p8`` para ``client_id`` (bundle id o Services ID)."""
    now = int(time.time())
    claims = {"iss": _team_id(), "iat": now, "exp": now + SECRET_TTL_SECONDS, "aud": AUDIENCE, "sub": client_id}
    return jwt.encode(claims, _read_key(), algorithm="ES256", headers={"kid": settings.APPLE_SIGNIN_KEY_ID})


def _fernet():
    """Cifrador del ``refresh_token``, con una clave derivada de ``SECRET_KEY``."""
    key = base64.urlsafe_b64encode(hashlib.sha256(f"apple-refresh:{settings.SECRET_KEY}".encode()).digest())
    return Fernet(key)


def _post(url, data):
    """POST a Apple. Devuelve la respuesta o None si no hubo respuesta (se anota)."""
    try:
        return requests.post(url, data=data, timeout=TIMEOUT_SECONDS)
    except requests.RequestException:
        logger.warning("Apple no respondió en %s", url, exc_info=True)
        return None


def _reason(response):
    """
    Motivo de un fallo de Apple para el log: el estado HTTP, su ``error`` (``invalid_client``, ``invalid_grant``…) y su
    ``error_description`` (texto de Apple, p. ej. «client_id mismatch»), nunca el resto del cuerpo.
    """
    if response is None:
        return "sin respuesta"
    try:
        body = response.json()
        error, description = body.get("error"), body.get("error_description")
    except (ValueError, AttributeError):
        error = description = None
    parts = [str(response.status_code)] + [str(part)[:200] for part in (error, description) if part]
    return " ".join(parts[:2]) + (f": {parts[2]}" if len(parts) > 2 else "")


def exchange(claims, authorization_code):
    """
    Canjea el ``authorization_code`` que dio Apple por un ``refresh_token`` y lo devuelve **cifrado** (o None si no hay
    código, ni clave ``.p8``, o Apple lo rechaza; se anota). No guarda nada: ``store`` lo asocia a una cuenta.
    """
    client_id = claims.get("aud", "")
    if not authorization_code or not configured() or not client_id:
        return None
    try:
        secret = client_secret(client_id)
    except (OSError, ValueError, jwt.PyJWTError):
        logger.exception("No se pudo firmar el secreto de cliente de Apple")
        return None
    response = _post(settings.APPLE_TOKEN_URL, {
        "client_id": client_id, "client_secret": secret, "code": authorization_code, "grant_type": "authorization_code"})
    refresh = None
    if response is not None and response.status_code == 200:
        try:
            refresh = response.json().get("refresh_token")
        except ValueError:
            refresh = None
    if not refresh:
        logger.warning("Apple no dio refresh_token al canjear el código (%s) client_id=%s código=%d caracteres",
                       _reason(response), client_id, len(authorization_code))
        return None
    return _fernet().encrypt(refresh.encode()).decode()


def store(user, claims, encrypted_refresh):
    """Guarda en la ``AppleIdentity`` de ``user`` el ``refresh_token`` cifrado que devolvió ``exchange``. True si quedó guardado."""
    identity = AppleIdentity.objects.filter(user=user, subject=claims["sub"]).first()
    client_id = claims.get("aud", "")
    if identity is None or not client_id or not encrypted_refresh:
        return False
    identity.client_id = client_id
    identity.refresh_token = encrypted_refresh
    identity.save(update_fields=["client_id", "refresh_token"])
    return True


def remember(user, claims, authorization_code):
    """
    Canjea el ``authorization_code`` que dio Apple al entrar o vincular y guarda su ``refresh_token`` (cifrado) en la
    ``AppleIdentity`` de ``user``. No hace nada sin código o sin clave ``.p8``. Devuelve True si quedó guardado.
    """
    if not AppleIdentity.objects.filter(user=user, subject=claims["sub"]).exists():
        return False
    return store(user, claims, exchange(claims, authorization_code))


def revoke(user):
    """
    Revoca en Apple el acceso de la app a la cuenta de ``user`` (si guardamos un ``refresh_token``). Se llama antes de
    borrar la cuenta. No lanza nunca: si no se puede (sin clave, sin token, Apple caída) se anota y el borrado sigue.
    Devuelve True si Apple lo revocó.
    """
    identity = AppleIdentity.objects.filter(user=user).first()
    if identity is None:
        return False
    if not identity.refresh_token or not identity.client_id:
        logger.warning("La cuenta %s tiene Apple vinculado pero sin token que revocar", user.pk)
        return False
    if not configured():
        logger.warning("Apple sin clave .p8: no se revoca el acceso de la cuenta %s al borrarla", user.pk)
        return False
    try:
        refresh = _fernet().decrypt(identity.refresh_token.encode()).decode()
        secret = client_secret(identity.client_id)
    except (InvalidToken, OSError, ValueError, jwt.PyJWTError):
        logger.exception("No se pudo preparar la revocación de Apple de la cuenta %s", user.pk)
        return False
    response = _post(settings.APPLE_REVOKE_URL, {
        "client_id": identity.client_id, "client_secret": secret, "token": refresh, "token_type_hint": "refresh_token"})
    if response is None or response.status_code != 200:
        logger.warning("Apple no revocó el acceso de la cuenta %s (%s)", user.pk, _reason(response))
        return False
    return True
