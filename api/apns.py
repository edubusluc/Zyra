"""
Envío de notificaciones push a Apple (APNs) por HTTP/2, autenticado con un token JWT firmado con la clave ``.p8``.

Sin dependencias de las vistas: ``ApnsClient.send`` manda un aviso a un ``PushDevice`` y devuelve qué pasó. Los ajustes
(``APNS_*``) vienen de ``settings``; sin ellos ``configured()`` es falso y no se envía nada.
"""
import base64
import time
from pathlib import Path

import httpx
import jwt
from django.conf import settings

from .models import PushDevice

HOSTS = {PushDevice.PRODUCTION: "https://api.push.apple.com", PushDevice.SANDBOX: "https://api.sandbox.push.apple.com"}
# Apple pide renovar el token de proveedor entre cada 20 y 60 minutos.
JWT_TTL_SECONDS = 40 * 60
# Resultados de ``send``.
SENT, INVALID, RETRY = "sent", "invalid", "retry"
# Motivos de Apple por los que el token del dispositivo ya no sirve y se borra el registro.
DEAD_TOKEN_REASONS = {"BadDeviceToken", "Unregistered", "DeviceTokenNotForTopic"}


class ApnsError(Exception):
    """Error que no depende del dispositivo (configuración, clave rechazada…): el proceso debe avisar."""


def configured():
    """Verdadero si están la clave (fichero o base64), su Key ID, el Team ID y el topic."""
    return bool(settings.APNS_KEY_PATH or settings.APNS_KEY_BASE64) and all(
        (settings.APNS_KEY_ID, settings.APNS_TEAM_ID, settings.APNS_TOPIC))


def _read_key():
    """Contenido de la clave .p8: ``APNS_KEY_BASE64`` si está, y si no el fichero de ``APNS_KEY_PATH``."""
    if settings.APNS_KEY_BASE64:
        try:
            return base64.b64decode(settings.APNS_KEY_BASE64, validate=True).decode()
        except (ValueError, UnicodeDecodeError) as exc:
            raise ApnsError("APNS_KEY_BASE64 no es base64 válido de la clave .p8.") from exc
    try:
        return Path(settings.APNS_KEY_PATH).read_text()
    except OSError as exc:
        raise ApnsError(f"No se puede leer la clave de APNs: {exc}") from exc


class ApnsClient:
    """Cliente de APNs: una conexión HTTP/2 reutilizada para varios envíos. Úsalo como gestor de contexto."""

    def __init__(self, transport=None):
        """``transport`` solo lo usan los tests."""
        self._http = httpx.Client(http2=True, timeout=10, transport=transport)
        self._key = None
        self._jwt = None
        self._jwt_at = 0.0

    def __enter__(self):
        """Entra en el gestor de contexto: el propio cliente."""
        return self

    def __exit__(self, *exc):
        """Sale del gestor de contexto cerrando la conexión."""
        self.close()

    def close(self):
        """Cierra la conexión."""
        self._http.close()

    def _provider_token(self):
        """Token JWT (ES256) del proveedor, renovado cuando va a caducar."""
        now = time.time()
        if self._jwt is None or now - self._jwt_at > JWT_TTL_SECONDS:
            if self._key is None:
                self._key = _read_key()
            try:
                self._jwt = jwt.encode({"iss": settings.APNS_TEAM_ID, "iat": int(now)}, self._key, algorithm="ES256",
                                       headers={"kid": settings.APNS_KEY_ID})
            except (jwt.PyJWTError, ValueError, TypeError) as exc:
                raise ApnsError(f"La clave de APNs no es válida: {exc}") from exc
            self._jwt_at = now
        return self._jwt

    def send(self, device, title, body, *, collapse_id="", expires_at=None):
        """
        Envía un aviso visible con sonido a ``device`` (``PushDevice``). Devuelve ``SENT``; ``INVALID`` si Apple dice que
        el token ya no existe (se borra el registro); ``RETRY`` ante un fallo pasajero (red, 429, 5xx). Lanza
        ``ApnsError`` si el problema es nuestro (clave o ajustes): reintentar no lo arreglaría.
        ``expires_at`` (datetime) es hasta cuándo sigue valiendo el aviso; pasado ese momento Apple lo descarta.
        """
        headers = {
            "authorization": f"bearer {self._provider_token()}",
            "apns-topic": settings.APNS_TOPIC,
            "apns-push-type": "alert",
            "apns-priority": "10",
        }
        if collapse_id:
            headers["apns-collapse-id"] = collapse_id[:64]
        if expires_at is not None:
            headers["apns-expiration"] = str(int(expires_at.timestamp()))
        payload = {"aps": {"alert": {"title": title, "body": body}, "sound": "default"}}
        try:
            response = self._http.post(f"{HOSTS[device.environment]}/3/device/{device.apns_token}", json=payload,
                                       headers=headers)
        except httpx.HTTPError:
            return RETRY
        if response.status_code == 200:
            return SENT
        try:
            reason = response.json().get("reason", "")
        except ValueError:
            reason = ""
        if response.status_code == 410 or reason in DEAD_TOKEN_REASONS:
            device.delete()
            return INVALID
        if response.status_code in (403, 401):
            self._jwt = None  # el siguiente envío firma otro token
            raise ApnsError(f"Apple rechazó la clave ({response.status_code} {reason}). Revisa APNS_KEY_ID, APNS_TEAM_ID y la clave.")
        if response.status_code == 429 or response.status_code >= 500:
            return RETRY
        raise ApnsError(f"Apple rechazó el aviso ({response.status_code} {reason}).")
