"""Modelos de la API."""
from django.conf import settings
from django.db import models
from django.utils import timezone

from core.public_id import PublicIdModel


class DeviceTokenQuerySet(models.QuerySet):
    """QuerySet de DeviceToken con filtros propios."""

    def active(self, now=None):
        """Tokens que se pueden usar: sin revocar y sin caducar."""
        return self.filter(revoked_at__isnull=True, expires_at__gt=now or timezone.now())


class DeviceToken(PublicIdModel):
    """
    Credencial de un dispositivo de una cuenta para la API. Solo se guarda el hash SHA-256 del token
    (``api.tokens``): el token en claro se entrega una vez al crearlo y no se puede recuperar. Es
    revocable y caduca; el uso lo renueva (caducidad deslizante) y anota ``last_used_at``.
    """
    PUBLIC_ID_PREFIX = "DVT"
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="device_tokens")
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    device_name = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    # Lo que la app anuncia en su User-Agent (``api.client_info``); vacío hasta la primera petición con la versión nueva.
    app_version = models.CharField(max_length=32, blank=True)
    app_build = models.CharField(max_length=12, blank=True)
    os_version = models.CharField(max_length=12, blank=True)

    objects = DeviceTokenQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user", "revoked_at"])]

    def is_active(self, now=None):
        """True si no está revocado ni caducado."""
        return self.revoked_at is None and self.expires_at > (now or timezone.now())

    def __str__(self):
        """Nombre del dispositivo y su identificador público (nunca el token)."""
        return f"{self.device_name or 'Dispositivo'} ({self.public_id})"


class WebLoginTicket(models.Model):
    """
    Ticket de un solo uso para abrir la web dentro de la app sin pedir la contraseña (``api.web_session``): vale
    ``TICKET_TTL_SECONDS`` y se gasta al canjearlo. Solo se guarda el hash del ticket. Tras canjearlo apunta
    a la sesión web que creó (``session_key``), para cerrarla cuando se revoca el token del dispositivo.
    """
    device_token = models.ForeignKey(DeviceToken, on_delete=models.CASCADE, related_name="web_tickets")
    ticket_hash = models.CharField(max_length=64, unique=True, editable=False)
    next_path = models.CharField(max_length=500, default="/")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    session_key = models.CharField(max_length=40, blank=True)
    # Pedido con ``browser``: lo abre el navegador del teléfono (Safari), no la app, así que se canjea con cualquier User-Agent.
    any_browser = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at"]


class PushDevice(models.Model):
    """
    Registro para notificaciones push del dispositivo de la app (token de APNs). Uno por ``DeviceToken``; el token
    de APNs es único: si el mismo teléfono entra con otra cuenta, pasa a esta. Aún no se envía nada: solo se guarda
    para cuando haya envío. Desaparece al revocar el token del dispositivo o al eliminar la cuenta.
    """
    SANDBOX = "sandbox"
    PRODUCTION = "production"
    ENVIRONMENTS = (SANDBOX, PRODUCTION)

    device_token = models.OneToOneField(DeviceToken, on_delete=models.CASCADE, related_name="push_device")
    apns_token = models.CharField(max_length=200, unique=True)
    environment = models.CharField(max_length=10, default=PRODUCTION)
    app_version = models.CharField(max_length=32, blank=True)
    # Idioma de la app al registrarse (``es`` o ``en``): los avisos se escriben en él.
    language = models.CharField(max_length=5, default="es")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class MatchPushNotice(models.Model):
    """
    Aviso push «2 horas antes» ya enviado a una cuenta para un enfrentamiento (``api.push_reminders``). Hace de
    registro para no repetirlo; ``start_at`` es el momento de inicio avisado, así que si cambia la hora se avisa
    de nuevo a la nueva. Desaparece con el enfrentamiento o la cuenta.
    """
    match = models.ForeignKey("match.Match", on_delete=models.CASCADE, related_name="push_notices")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="match_push_notices")
    start_at = models.DateTimeField()
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["match", "user", "start_at"], name="unique_match_push_notice")]


class AppleIdentity(models.Model):
    """
    Enlace de una cuenta con su identidad de «Iniciar sesión con Apple». ``subject`` es el identificador estable
    de Apple para esa persona y esa app (``sub`` del ``identity_token``): se usa para reconocerla aunque cambie de
    email. Se borra con la cuenta.
    """
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="apple_identity")
    subject = models.CharField(max_length=255, unique=True, editable=False)
    #: App o Services ID con el que se obtuvo el ``refresh_token`` (Apple exige el mismo para revocarlo).
    client_id = models.CharField(max_length=255, blank=True, editable=False)
    #: Token para revocar el acceso al borrar la cuenta, cifrado (``api.apple_tokens``). Vacío si no hay clave .p8.
    refresh_token = models.TextField(blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
