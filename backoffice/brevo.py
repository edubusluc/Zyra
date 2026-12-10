"""
Webhook de Brevo: cuenta lo que el proveedor informa de cada correo (entregado, rebote, bloqueo, spam, baja) en
``EmailEventStat``, por día y tipo. Solo agregados: nunca se guarda la dirección ni se cuentan aperturas o clics.
"""
import hmac

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from .models import EmailEventStat

# Eventos de Brevo → contador. ``invalid_email`` y ``blocked`` son lo mismo para nosotros: Brevo no llegó a enviarlo.
EVENTS = {
    "delivered": "delivered", "hard_bounce": "hard_bounce", "soft_bounce": "soft_bounce", "blocked": "blocked",
    "invalid_email": "blocked", "spam": "spam", "unsubscribed": "unsubscribed",
}


def token_ok(request):
    """Si la petición trae la clave del webhook (``Authorization: Bearer`` o ``?token=``); falsa si no hay clave configurada."""
    expected = settings.BREVO_WEBHOOK_TOKEN
    if not expected:
        return False
    header = request.headers.get("Authorization", "")
    given = header[7:] if header.lower().startswith("bearer ") else request.GET.get("token", "")
    return hmac.compare_digest(given.encode(), expected.encode())


def record(event, today=None):
    """Suma 1 al contador de hoy de este evento."""
    lookup = {"date": today or timezone.localdate(), "event": event}
    try:
        if EmailEventStat.objects.filter(**lookup).update(count=F("count") + 1):
            return
        with transaction.atomic():
            EmailEventStat.objects.create(**lookup, count=1)
    except IntegrityError:
        EmailEventStat.objects.filter(**lookup).update(count=F("count") + 1)


def handle(payload):
    """Cuenta los eventos de un cuerpo de Brevo (un objeto o una lista de ellos); ignora los que no interesan. Devuelve cuántos contó."""
    items = payload if isinstance(payload, list) else [payload]
    counted = 0
    for item in items:
        name = EVENTS.get(str(item.get("event", "")).lower()) if isinstance(item, dict) else None
        if name:
            record(name)
            counted += 1
    return counted
