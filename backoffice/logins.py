"""
Contadores agregados de inicio de sesión (``LoginStat``): por día, plataforma, método y resultado. Nunca guardan usuario,
correo ni IP. Se suman al ocurrir, con una escritura pequeña; si falla, solo se pierde la cuenta, nunca el inicio de sesión.
"""
from contextlib import contextmanager

from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from api.errors import ApiError

from . import signup
from .models import LoginStat


def record(method, outcome):
    """Suma 1 al contador de hoy, de la plataforma de la petición en curso (``backoffice.signup``), el método y el resultado."""
    lookup = {"date": timezone.localdate(), "platform": signup.current()[1], "method": method, "outcome": outcome}
    try:
        if LoginStat.objects.filter(**lookup).update(count=F("count") + 1):
            return
        with transaction.atomic():
            LoginStat.objects.create(**lookup, count=1)
    except IntegrityError:
        LoginStat.objects.filter(**lookup).update(count=F("count") + 1)
    except Exception:
        pass


@contextmanager
def tracking(method):
    """Dentro del bloque, si termina bien cuenta un inicio correcto; si lanza ``ApiError``, un fallo del proveedor (y la relanza)."""
    try:
        yield
    except ApiError:
        record(method, LoginStat.PROVIDER)
        raise
    record(method, LoginStat.OK)
