"""
Consultas y piezas comunes de Rendimiento: las usan la API (``api.views_performance``) y la web (``performance.views``), para que
los dos sitios enseñen lo mismo.
"""
from django.utils import timezone

from players.models import SEASON_START_MONTH, current_season

from . import calc, matches
from .models import Recording

FRIENDLY_SIDE = ("friendly", Recording.TRAINING)
SIDES = ("competitive", "friendly")
TYPES = ("competitive", *FRIENDLY_SIDE, Recording.PENDING)
# Límites de lo que la persona puede escribir, iguales en la app y en la web.
MAX_PULSE_RANGE = (120, 230)
MAX_SETS = 5
MAX_GAMES = 30


def recordings(user):
    """Grabaciones de la cuenta, la más reciente primero, con lo que hace falta para pintarlas."""
    return Recording.objects.filter(user=user).select_related("user", "match__club", "match__local", "match__visiting") \
        .order_by("-started_at", "-id")


def season_of(recording):
    """Temporada en la que se grabó (de agosto a julio), como ``2026-2027``."""
    day = timezone.localtime(recording.started_at).date()
    first = day.year if day.month >= SEASON_START_MONTH else day.year - 1
    return f"{first}-{first + 1}"


def seasons(found):
    """Temporadas con grabaciones, más la actual, la más reciente primero."""
    return sorted({season_of(r) for r in found} | {current_season()}, reverse=True)


def side_of(recording):
    """Lado de la comparativa: ``competitive`` o ``friendly`` (amistosos y entrenamientos); None si está pendiente."""
    if recording.category == "competitive":
        return "competitive"
    return "friendly" if recording.category in FRIENDLY_SIDE else None


def with_results(user, found):
    """``[(grabación, ganado)]`` de las que no están pendientes."""
    known = [r for r in found if r.kind != Recording.PENDING]
    results = matches.results(user, known)
    return [(r, results[r.id]["won"]) for r in known]


def by_side(items):
    """``{"competitive": [...], "friendly": [...]}`` con los elementos de ``with_results``."""
    return {side: [i for i in items if side_of(i[0]) == side] for side in SIDES}


def average_of_side(user, recording):
    """Media de los demás partidos del mismo lado que ``recording`` (``None`` si no hay o está pendiente)."""
    side = side_of(recording)
    if side is None:
        return None
    others = [i for i in with_results(user, list(recordings(user))) if side_of(i[0]) == side and i[0].id != recording.id]
    return calc.averages(others)


def sets_of(recording, result, curve):
    """Los sets con su tramo y su pulso: ``(origen, [set])``."""
    seconds = recording.elapsed_seconds
    origin, starts = calc.split_sets(seconds, result["sets"], recording.set_marks, recording.set_adjusted, result["incomplete"])
    scored = result["sets"] if len(result["sets"]) == len(starts) and not result["incomplete"] else [None] * len(starts)
    out = []
    for i, (start, end) in enumerate(zip(starts, starts[1:] + [seconds])):
        avg, high = calc.pulse_between(curve.points, curve.every_seconds, start, end) if curve else (None, None)
        out.append({"start": start, "end": end, "score": list(scored[i]) if scored[i] else None, "pulse_avg": avg, "pulse_max": high})
    return origin, out
