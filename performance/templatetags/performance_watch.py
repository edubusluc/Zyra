"""«Tu reloj» dentro de los partidos de Amigos: lo pinta Rendimiento con las grabaciones de quien mira, y de nadie más."""
from django import template

from performance import panels, queries, switch, watch

register = template.Library()


def _viewer(context):
    """La cuenta que mira, o None si Rendimiento está apagado o el personal ve Zyra como otra persona."""
    request = context["request"]
    return request.user if switch.is_enabled() and not getattr(request, "impersonator", None) else None


@register.inclusion_tag("includes/performance_watch.html", takes_context=True)
def watch_choices(context, day=None, form=""):
    """
    Grabaciones propias que se pueden unir al partido que se está apuntando o aceptando. Con ``day`` solo las de ese día, en su tarjeta y
    enviadas con el formulario ``form``; sin él, las recientes, que js/friends-match.js filtra por el día escrito.
    """
    user = _viewer(context)
    return {"choices": panels.cards(user, list(watch.linkable(user, day))) if user else [], "day": day, "form": form}


@register.inclusion_tag("includes/performance_watch.html", takes_context=True)
def watch_match(context, match_id, day):
    """Lo que grabó mi reloj en el partido ``match_id`` o, si no hay nada unido, mis grabaciones de ese día para unir una."""
    user = _viewer(context)
    recording = queries.recordings(user).filter(friend_match__public_id=match_id).first() if user else None
    if recording:
        return {"data": panels.detail(user, recording), "match_id": match_id, "csrf_token": context.get("csrf_token")}
    return {"choices": panels.cards(user, list(watch.linkable(user, day))) if user else [], "day": day, "form": "fr-watch",
            "match_id": match_id, "csrf_token": context.get("csrf_token")}
