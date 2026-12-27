"""Interruptor de Amigos en el back-office, distinto del de Rendimiento. Nace apagado: sin fila en ``ServiceSwitch``, nadie puede usarlo."""
from django.utils import timezone

from core.models import ServiceSwitch


def is_enabled():
    """True si el personal ha encendido Amigos."""
    return ServiceSwitch.is_enabled(ServiceSwitch.FRIENDS, default=False)


def set_enabled(enabled, user=None, reason=""):
    """Enciende o apaga Amigos para todas las cuentas. Apagarlo no borra nada."""
    ServiceSwitch.objects.update_or_create(
        name=ServiceSwitch.FRIENDS,
        defaults={"enabled": enabled, "reason": reason[:300], "changed_at": timezone.now(), "changed_by": user},
    )
