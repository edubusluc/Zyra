"""
Contadores agregados de privacidad: cuentas que se borran, descargas de datos y descargas que frena el límite. Guardan
solo mes, plataforma, tipo y un número: nunca usuario, correo, IP ni club (ver ``PrivacyStat``).
"""
import datetime

from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from . import signup
from .models import PrivacyStat

ACCOUNT_DELETED, DATA_EXPORT, EXPORT_BLOCKED = "account_deleted", "data_export", "export_blocked"


def record(kind):
    """
    Suma 1 al contador del mes actual, de este tipo y de la plataforma de la petición en curso (``backoffice.signup``). Nunca
    rompe lo que se está haciendo: si la base de datos falla, solo se pierde la cuenta del contador.
    """
    month = timezone.localdate().replace(day=1)
    lookup = {"month": month, "platform": signup.current()[1], "kind": kind}
    try:
        if PrivacyStat.objects.filter(**lookup).update(count=F("count") + 1):
            return
        with transaction.atomic():
            PrivacyStat.objects.create(**lookup, count=1)
    except IntegrityError:
        PrivacyStat.objects.filter(**lookup).update(count=F("count") + 1)
    except Exception:
        pass


def months_back(count, today=None):
    """Primer día de cada uno de los últimos ``count`` meses (el actual incluido), del más antiguo al más reciente."""
    today = (today or timezone.localdate()).replace(day=1)
    months = [today]
    for _ in range(count - 1):
        months.insert(0, (months[0] - datetime.timedelta(days=1)).replace(day=1))
    return months
