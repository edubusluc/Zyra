"""Interruptor de Rendimiento en el back-office. Nace apagado: sin fila en ``ServiceSwitch``, nadie puede usarlo."""
from django.utils import timezone

from core.models import ServiceSwitch


def is_enabled():
    """True si el personal ha encendido Rendimiento."""
    return ServiceSwitch.is_enabled(ServiceSwitch.PERFORMANCE, default=False)


def set_enabled(enabled, user=None, reason=""):
    """Enciende o apaga Rendimiento para todas las cuentas. Apagarlo no borra ninguna grabación."""
    ServiceSwitch.objects.update_or_create(
        name=ServiceSwitch.PERFORMANCE,
        defaults={"enabled": enabled, "reason": reason[:300], "changed_at": timezone.now(), "changed_by": user},
    )
