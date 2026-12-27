"""
Notificación del iPhone para los avisos de Amigos: solo dice quién y, si es de un partido, de qué día. Se lee con el móvil bloqueado,
así que no lleva resultado, lugar ni nada del reloj.
"""
import logging

from django.utils import translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from friends import notices, people

from . import apns
from .models import PushDevice

logger = logging.getLogger(__name__)


def message(kind, name, day, language):
    """Título y cuerpo en ``language``: «Amigos» y «Pablo Vidal ha apuntado un partido contigo · 20 de diciembre»."""
    with translation.override(language):
        body = notices.sentence(kind, name)
        if day:
            body += " · " + _("%(day)s de %(month)s") % {"day": day.day, "month": date_format(day, "F")}
        return _("Amigos"), body


def send(user, kind, actor, day=None):
    """Envía el aviso a los dispositivos de ``user``. No lanza errores: un fallo de Apple no estropea lo que se ha guardado."""
    try:
        if not apns.configured():
            return
        devices = list(PushDevice.objects.filter(device_token__user=user, device_token__revoked_at__isnull=True))
        if not devices:
            return
        name = people.names([actor.pk])[actor.pk]
        with apns.ApnsClient() as client:
            for device in devices:
                title, body = message(kind, name, day, device.language)
                client.send(device, title, body)
    except Exception:  # la red o la clave de Apple no deben romper la petición
        logger.exception("No se pudo enviar un aviso de Amigos (%s)", kind)
