"""Piezas del listado de enfrentamientos: orden y estado elegidos, «Siguiente enfrentamiento», grupos y el
estado personal del jugador en cada enfrentamiento abierto (sin consultas por fila)."""
import datetime
from urllib.parse import urlencode

from django.urls import reverse
from django.utils.translation import gettext as _

from call.models import Availability, Call
from core.spaces import SPACE_PARAM
from players.models import Player

ORDER_PARAM = "orden"
ORDER_NEW, ORDER_OLD = "recientes", "antiguos"
STATUS_PARAM = "estado"
STATUS_UPCOMING, STATUS_PLAYED = "proximos", "jugados"


def chosen_order(request):
    """Orden pedido en ``?orden=``: ``recientes``, ``antiguos`` o vacío (el de siempre, por grupos)."""
    value = request.GET.get(ORDER_PARAM, "")
    return value if value in (ORDER_NEW, ORDER_OLD) else ""


def chosen_status(request):
    """Estado pedido en ``?estado=``: ``proximos`` (acta abierta), ``jugados`` (acta cerrada) o vacío (todos)."""
    value = request.GET.get(STATUS_PARAM, "")
    return value if value in (STATUS_UPCOMING, STATUS_PLAYED) else ""


def option_url(request, **changes):
    """URL de la página actual con los parámetros de ``changes`` (vacío o ``None`` los quita) y sin ``page``."""
    params = request.GET.copy()
    params.pop("page", None)
    for key, value in changes.items():
        if value:
            params[key] = value
        else:
            params.pop(key, None)
    query = params.urlencode()
    return f"{request.path}?{query}" if query else request.path


def view_urls(request):
    """Enlaces de las pestañas Lista y Calendario: cambian de vista con los mismos parámetros, salvo la página."""
    params = request.GET.copy()
    params.pop("page", None)
    query = params.urlencode()
    return {key: f"{reverse(name)}?{query}" if query else reverse(name)
            for key, name in (("list", "list_match"), ("calendar", "calendar_match"))}


def clear_url(request, context, **keep):
    """
    Enlace «Borrar filtros». La temporada se recuerda en la sesión, así que quitarla de la URL no basta: vuelve de forma
    explícita a lo que diga ``keep`` (la temporada actual o el mes del calendario). El equipo no es un filtro del panel,
    se elige en la cabecera: se queda el que esté.
    """
    params = {key: value for key, value in keep.items() if value}
    if context["multi_space"]:
        params[SPACE_PARAM] = context["space_selected"]
    return f"{request.path}?{urlencode(params)}" if params else request.path


def scope(context, *extra):
    """
    Ámbito que resume la barra de Enfrentamientos: el equipo (con varios lo dice el selector de la cabecera) y, si se eligieron, tipo, estado y rival. ``context`` es el
    de los filtros comunes (``match.views._common_filters``) y ``extra`` va delante (la temporada, solo en la lista).
    """
    team = "" if context["multi_space"] else context["own_name"]
    types = context["match_types"]
    chosen = next((option for option in types if option["active"]), types[0])
    kind = "" if chosen is types[0] else str(chosen["label"])
    status = next((chip["label"] for chip in context["status_chips"][1:] if chip["active"]), "")
    return [text for text in (*extra, team, kind, status, context["rival"]) if text]


def choice_chips(request, param, options, current):
    """Chips ``{label, url, active}`` de un parámetro: ``options`` es una lista de (valor, texto); el primero es el defecto."""
    return [{"label": label, "url": option_url(request, **{param: value}), "active": value == current}
            for value, label in options]


def order_chips(request, current):
    """Opciones de «Ordenar por»."""
    return choice_chips(request, ORDER_PARAM, [("", _("Por defecto")), (ORDER_NEW, _("Más recientes")),
                                               (ORDER_OLD, _("Más antiguos"))], current)


def status_chips(request, current):
    """Opciones de «Estado»."""
    return choice_chips(request, STATUS_PARAM, [("", _("Todos")), (STATUS_UPCOMING, _("Próximos")),
                                                (STATUS_PLAYED, _("Jugados"))], current)


def sort_key(match):
    """Clave de orden por fecha y hora (sin hora, a primera hora)."""
    return match.start_date, match.start_time or datetime.time.min


def played_key(match):
    """Clave de «Jugados»; en orden inverso equivale a ``PLAYED_ORDER`` (lo más reciente primero, sin hora al final)."""
    return *sort_key(match), match.id


def next_match(matches):
    """El enfrentamiento próximo más cercano de ``matches`` (los de ``upcoming``) o ``None``."""
    upcoming = [m for m in matches if m.upcoming]
    return min(upcoming, key=sort_key) if upcoming else None


def next_matches(matches):
    """Los enfrentamientos próximos del día más cercano (varios si coinciden el mismo día), por hora; ``[]`` si no hay."""
    first = next_match(matches)
    if first is None:
        return []
    same_day = [m for m in matches if m.upcoming and m.start_date == first.start_date]
    return sorted(same_day, key=sort_key)


def grouped(matches, heroes=()):
    """Filas agrupadas en orden de aparición: ``[{"key", "rows"}]`` sin los enfrentamientos destacados ``heroes``."""
    featured = {id(m) for m in heroes}
    groups = []
    for match in matches:
        if id(match) in featured:
            continue
        if not groups or groups[-1]["key"] != match.group:
            groups.append({"key": match.group, "rows": []})
        groups[-1]["rows"].append(match)
    return groups


def personal_status(user, matches):
    """
    Pone ``match.mine`` (``{"text", "kind"}`` o ``None``) en los enfrentamientos abiertos del usuario con jugador
    enlazado en ese equipo: lo que le toca a él, sin nombres ni cifras de los demás. Cuatro consultas como mucho.
    ``kind`` es ``ok`` (convocado o apuntado), ``warn`` (falta su respuesta) o ``muted``.
    """
    for match in matches:
        match.mine = None
    open_matches = [m for m in matches if m.draft_mode]
    if not open_matches or not getattr(user, "is_authenticated", False):
        return
    mine = {p.club_id: p.id for p in Player.objects.filter(user=user, club_id__in={m.club_id for m in open_matches})}
    open_matches = [m for m in open_matches if m.club_id in mine]
    if not open_matches:
        return
    ids = [m.id for m in open_matches]
    calls = {c.match_id: c for c in Call.objects.filter(match_id__in=ids)}
    called = set(Call.players.through.objects.filter(call__match_id__in=ids, player_id__in=mine.values())
                 .values_list("call__match_id", flat=True))
    answers = dict(Availability.objects.filter(match_id__in=ids, player_id__in=mine.values())
                   .values_list("match_id", "answer"))
    for match in open_matches:
        call = calls.get(match.id)
        if not call:
            match.mine = {"text": _("Aún sin convocatoria"), "kind": "muted"}
        elif not call.draft_mode:
            match.mine = ({"text": _("Estás convocado"), "kind": "ok"} if match.id in called
                          else {"text": _("No convocado"), "kind": "muted"})
        else:
            answer = answers.get(match.id, "")
            texts = {Availability.YES: (_("Te has apuntado"), "ok"), Availability.NO: (_("No puedes jugar"), "muted"),
                     Availability.MAYBE: (_("Aún no lo sabes"), "warn")}
            text, kind = texts.get(answer, (_("Pendiente de tu respuesta"), "warn"))
            match.mine = {"text": text, "kind": kind}
