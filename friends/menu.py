"""Lo que el menú de la web necesita saber de Amigos."""
from . import notices, people, switch


def state(request):
    """
    ``{"bell", "unread"}``: si sale la campana (la persona ya ha entrado en Amigos) y cuántos avisos tiene sin leer. None si Amigos está
    apagado, no hay sesión o el personal ve Zyra como otra persona.
    """
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated or getattr(request, "impersonator", None) or not switch.is_enabled():
        return None
    if people.profile_of(user) is None:
        return {"bell": False, "unread": 0}
    return {"bell": True, "unread": notices.visible(user, people.blocked_ids(user)).filter(read=False).count()}
