"""Vistas de las advertencias de una convocatoria."""
from django.shortcuts import get_object_or_404, render
from call.models import Call
from players.models import Player
from penalty.models import Penalty, KINDS
from django.views.decorators.http import require_http_methods
from core import spaces
from core.decorators import club_required

# Create your views here.
@spaces.follow_call
@club_required
@require_http_methods(["GET", "POST"])
def view_call_log(request, call_id):
    """
    Muestra las advertencias de una convocatoria del club y deja poner nuevas a los jugadores que siguen
    en el equipo (el capitán puede quitarlas).
    Requiere pertenecer al club. Si la convocatoria no existe o es de otro club, responde 404.
    """
    call = get_object_or_404(Call.objects.select_related("match__local", "match__visiting"),
                             public_id=call_id, match__club=request.club)
    penalties = Penalty.objects.filter(call=call).select_related("player").order_by("-id")
    warnings = {}
    for penalty in penalties:
        warnings.setdefault(penalty.player_id, []).append(penalty.display_reason)
    called = set(call.players.values_list("id", flat=True))
    # Solo los jugadores que siguen en el equipo, por orden alfabético; se señala a los convocados y lo que ya tienen
    players = list(Player.objects.filter(club=request.club, in_team=True).order_by('name', 'last_name'))
    for player in players:
        player.is_called = player.id in called
        player.call_warnings = warnings.get(player.id, [])

    return render(request, "view_call_log.html", {
        "match": call.match,
        "players": players,
        "has_called": any(player.is_called for player in players),
        "call_id": call_id,
        "penalties": penalties,
        "penalty_kinds": KINDS,
    })
