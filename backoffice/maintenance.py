"""
Modo mantenimiento: durante un periodo (``MaintenanceWindow``) solo el personal del back-office puede usar Zyra; el resto ve
«No disponible» (503). El estado está en la base de datos, para que valga en todos los procesos y sobreviva a reinicios, y se
lee con una caché en memoria de unos segundos: sin consulta por petición.
"""
import datetime
import time

from django.conf import settings
from django.db.models import Q
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext as _

from api.auth import bearer_token
from api.errors import ApiError
from api.responses import json_error
from api.tokens import resolve_token

from .models import MaintenanceWindow

DEFAULT_RETRY_SECONDS = 300
DURATIONS = (15, 60, 180, 0)  # minutos; 0 = hasta terminarlo a mano
# Rutas que siguen abiertas para todos: estáticos, comprobación de salud, webhook de Brevo, el inicio de sesión (para que el
# personal pueda entrar) y el idioma. El resto (incluidos los altas y el resto de la API) responde 503 a quien no es del personal.
EXEMPT_PREFIXES = (
    "/healthz/", "/backoffice/webhooks/", "/core/login/", "/core/logout/", "/accounts/", "/api/v1/auth/login", "/api/v1/auth/google",
    "/api/v1/auth/apple", "/i18n/", "/jsi18n/", "/favicon.ico", "/robots.txt",
)

# En los tests la caché arranca como «sin mantenimiento, ya consultado» (``MAINTENANCE_CACHE_SECONDS`` es enorme): así ninguna
# petición de otros tests gasta una consulta de más. Los tests del modo la reponen con ``reset()``.
_cache = {"checked": time.monotonic() if settings.TESTING else float("-inf"), "window": None}


def invalidate():
    """Olvida el estado en caché de este proceso (al cambiar el modo desde el back-office)."""
    _cache["checked"] = float("-inf")


def reset():
    """Deja la caché como «sin mantenimiento, recién consultado» (para tests)."""
    _cache.update(checked=time.monotonic(), window=None)


def current(now=None):
    """El mantenimiento en curso (o None). Se consulta la base de datos como mucho cada ``MAINTENANCE_CACHE_SECONDS``."""
    now = now or timezone.now()
    window = _cache["window"]
    fresh = time.monotonic() - _cache["checked"] < settings.MAINTENANCE_CACHE_SECONDS
    if fresh and (window is None or window.ends_at is None or window.ends_at > now):
        return window
    window = MaintenanceWindow.objects.filter(ended_at__isnull=True, starts_at__lte=now).filter(
        Q(ends_at__isnull=True) | Q(ends_at__gt=now)).order_by("-starts_at").first()
    _cache.update(checked=time.monotonic(), window=window)
    return window


def scheduled(now=None):
    """Mantenimientos programados que aún no han empezado."""
    return MaintenanceWindow.objects.filter(ended_at__isnull=True, starts_at__gt=now or timezone.now()).order_by("starts_at")


def start_now(user, minutes, message=""):
    """Empieza un mantenimiento ahora (``minutes`` 0 = hasta terminarlo a mano). Termina antes el que estuviera en curso."""
    end(user)
    now = timezone.now()
    window = MaintenanceWindow.objects.create(
        starts_at=now, ends_at=now + datetime.timedelta(minutes=minutes) if minutes else None, message=message[:300], created_by=user)
    invalidate()
    return window


def schedule(user, starts_at, ends_at, message=""):
    """Programa un mantenimiento futuro. Devuelve None si las fechas no valen (el fin debe ser posterior al inicio y futuro)."""
    if ends_at <= starts_at or ends_at <= timezone.now():
        return None
    window = MaintenanceWindow.objects.create(starts_at=starts_at, ends_at=ends_at, message=message[:300], created_by=user)
    invalidate()
    return window


def end(user, window=None):
    """Termina ahora el mantenimiento en curso (o el ``window`` dado, también uno programado). Devuelve cuántos terminó."""
    windows = MaintenanceWindow.objects.filter(pk=window.pk) if window else MaintenanceWindow.objects.filter(starts_at__lte=timezone.now())
    count = windows.filter(ended_at__isnull=True).filter(Q(ends_at__isnull=True) | Q(ends_at__gt=timezone.now())).update(
        ended_at=timezone.now(), ended_by=user)
    invalidate()
    return count


def default_message():
    """Texto que ven los usuarios si el personal no escribió otro."""
    return _("Estamos actualizando Zyra. Volvemos enseguida.")


def _is_staff_request(request):
    """Si la petición es de una persona del personal: sesión en la web o token de dispositivo en la API."""
    if request.path.startswith("/api/"):
        raw = bearer_token(request)
        device = resolve_token(raw) if raw else None
        user = device.user if device else None
    else:
        user = getattr(request, "user", None)
    return bool(user is not None and user.is_authenticated and user.is_active and user.is_staff)


def _retry_after(window):
    """Segundos hasta el fin previsto del mantenimiento (o un valor por defecto si no tiene fin)."""
    if window.ends_at is None:
        return DEFAULT_RETRY_SECONDS
    return max(1, int((window.ends_at - timezone.now()).total_seconds()))


def blocked_response(request, window):
    """Respuesta 503 «No disponible»: JSON con código ``maintenance`` en la API, página en la web. Con ``Retry-After``."""
    message = window.message or default_message()
    headers = {"Retry-After": str(_retry_after(window))}
    if request.path.startswith("/api/"):
        response = json_error(ApiError("maintenance", message, 503, headers,
                                       {"ends_at": window.ends_at.isoformat() if window.ends_at else None}))
        response["Cache-Control"] = "no-store"
    else:
        response = render(request, "maintenance.html", {
            "message": message, "ends_at": timezone.localtime(window.ends_at) if window.ends_at else None}, status=503)
        response["Cache-Control"] = "no-store"
        for name, value in headers.items():
            response[name] = value
    response.zyra_maintenance = True  # ActivityMiddleware no la cuenta en las métricas
    return response


class MaintenanceMiddleware:
    """Con un mantenimiento en curso, responde 503 a todo el que no sea del personal (salvo las rutas abiertas)."""

    def __init__(self, get_response):
        """Guarda la siguiente capa de la cadena de middleware."""
        self.get_response = get_response

    def __call__(self, request):
        """Deja pasar si no hay mantenimiento, la ruta está abierta (o es un estático) o quien llama es del personal."""
        window = current()
        if window is None or request.path.startswith((settings.STATIC_URL, *EXEMPT_PREFIXES)) or _is_staff_request(request):
            return self.get_response(request)
        return blocked_response(request, window)
