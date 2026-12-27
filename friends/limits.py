"""Límites por cuenta de Amigos. La app y la web usan los mismos y comparten la cuenta."""
from django.utils.translation import gettext as _

from api.errors import ApiError
from core import ratelimit

HOUR = 60 * 60
# Veces y segundos. El buscador se teclea letra a letra; lo demás frena a quien quiera molestar o recorrer perfiles.
LIMITS = {"search": (60, 60), "profile": (200, HOUR), "follow": (40, HOUR), "link": (30, HOUR), "report": (10, HOUR), "note": (30, HOUR),
          "answer": (60, HOUR), "photo": (10, HOUR)}


def check(request, scope):
    """Cuenta una petición de ``scope`` y lanza 429 si la cuenta ha pasado de su límite."""
    times, window = LIMITS[scope]
    if ratelimit.too_many_user(request, f"friends-{scope}", times, window):
        raise ApiError("rate_limited", _("Demasiadas peticiones. Espera un momento."), 429, {"Retry-After": str(window)})
