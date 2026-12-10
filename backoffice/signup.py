"""
Cómo y desde dónde se da de alta cada cuenta. El método y la plataforma no viajan por los 8 caminos de alta (web, Google,
Apple, API, invitación...): se apuntan en estas variables de contexto y la señal ``post_save`` del usuario
(``backoffice.signals``) guarda ``SignupInfo`` al crear la cuenta, sea cual sea el camino.
"""
from contextlib import contextmanager
from contextvars import ContextVar

PASSWORD, GOOGLE, APPLE = "password", "google", "apple"
WEB, APP, UNKNOWN = "web", "app", "unknown"

_platform = ContextVar("signup_platform", default=UNKNOWN)
_method = ContextVar("signup_method", default=PASSWORD)


def set_platform(platform):
    """Apunta la plataforma de la petición en curso (lo hace ``ActivityMiddleware``); devuelve el testigo para ``reset_platform``."""
    return _platform.set(platform)


def reset_platform(token):
    """Deja la plataforma como estaba antes de ``set_platform``."""
    _platform.reset(token)


@contextmanager
def via(method):
    """Dentro del bloque, las cuentas que se creen se anotan con este método (``google`` o ``apple``); sin él, ``password``."""
    token = _method.set(method)
    try:
        yield
    finally:
        _method.reset(token)


def current():
    """``(método, plataforma)`` con los que se anotaría una cuenta creada ahora."""
    return _method.get(), _platform.get()
