"""
Qué enfrentamientos le tocan a una cuenta en Rendimiento: los que se mandan al reloj, los que puede unir a una grabación y su
resultado visto desde ella.

Regla: solo los **convocados**, con la convocatoria cerrada. Un suplente (convocado, con las parejas ya puestas y sin partido) no
lo recibe hasta que entra en una pareja.
"""
import datetime

from django.db.models import Q
from django.utils import timezone

from call.models import Call
from friends.results import sets_won
from friends.services import seen
from match import outcomes
from match.models import Game, Match
from match.ordering import UPCOMING_ORDER
from players.models import Player


WATCH_LIMIT = 10


def sheets_of(user):
    """Fichas de la cuenta, también las de equipos que dejó."""
    return Player.objects.filter(Q(user=user) | Q(past_user=user))


def _slot(game, own):
    """Posición (``player_1_local``…) que ocupa en ``game`` una de las fichas ``own`` (ids), o None."""
    return next((slot for slot in Game.PLAYER_SLOTS if getattr(game, f"{slot}_id") in own), None)


def own_games(matches, own):
    """``({match_id: (partido, posición)}, {match_id con parejas})`` de las fichas ``own`` en ``matches``."""
    mine, with_games = {}, set()
    for game in Game.objects.filter(match__in=matches).select_related(*Game.PLAYER_SLOTS).prefetch_related("results"):
        with_games.add(game.match_id)
        slot = _slot(game, own)
        if slot and game.match_id not in mine:
            mine[game.match_id] = (game, slot)
    return mine, with_games


def called_matches(matches, own):
    """De ``matches``, los ids en los que alguna ficha ``own`` juega o puede jugar (convocada, cerrada y no suplente)."""
    called = set(Call.players.through.objects.filter(
        call__match__in=matches, call__draft_mode=False, player_id__in=own).values_list("call__match_id", flat=True))
    mine, with_games = own_games(matches, own)
    return {match_id for match_id in called if match_id in mine or match_id not in with_games}


def watch_matches(user, clubs):
    """Próximos enfrentamientos para el reloj, el más cercano primero: ``[(enfrentamiento, compañero o "")]``."""
    own = set(Player.objects.filter(user=user, club__in=clubs).values_list("pk", flat=True))
    if not own:
        return []
    matches = list(Match.objects.filter(club__in=clubs, draft_mode=True, start_date__gte=timezone.localdate(),
                                        match__players__in=own, match__draft_mode=False)
                   .select_related("club", "local", "visiting").order_by(*UPCOMING_ORDER).distinct())
    called = called_matches(matches, own)
    mine, _with_games = own_games(matches, own)
    return [(m, partner_name(*mine[m.id]) if m.id in mine else "") for m in matches if m.id in called][:WATCH_LIMIT]


def linkable_match(user, public_id):
    """El enfrentamiento ``public_id`` si la cuenta fue convocada y puede unirle una grabación; si no, None."""
    own = set(sheets_of(user).values_list("pk", flat=True))
    match = Match.objects.filter(public_id=public_id).select_related("club", "local", "visiting").first()
    return match if match and called_matches([match], own) else None


def suggestions(user, recordings):
    """
    Enfrentamientos que se proponen para cada grabación pendiente: ``{id: [enfrentamiento]}``, los de ese día que aún no tienen otra
    grabación, el de hora más cercana primero.
    """
    days = {r.id: timezone.localtime(r.started_at).date() for r in recordings}
    if not days:
        return {}
    own = set(sheets_of(user).values_list("pk", flat=True))
    taken = user.recordings.filter(match__isnull=False).values("match_id")
    matches = list(Match.objects.filter(start_date__in=set(days.values()), match__players__in=own).exclude(pk__in=taken)
                   .select_related("club", "local", "visiting").distinct())
    called = called_matches(matches, own)

    def distance(recording, match):
        """Segundos entre el inicio de la grabación y la hora del enfrentamiento (sin hora, al final)."""
        if match.start_time is None:
            return float("inf")
        return abs((starts_at(match) - recording.started_at).total_seconds())

    def options(recording):
        """Enfrentamientos de ese día en los que está convocado, el más cercano primero."""
        same_day = [m for m in matches if m.id in called and m.start_date == days[recording.id]]
        return sorted(same_day, key=lambda m: distance(recording, m))

    return {r.id: options(r) for r in recordings}


def starts_at(match):
    """Fecha y hora del enfrentamiento con zona horaria; None si no tiene hora."""
    if match.start_time is None:
        return None
    return timezone.make_aware(datetime.datetime.combine(match.start_date, match.start_time))


def partner_name(game, slot):
    """Nombre del compañero de quien ocupa ``slot`` en ``game`` ('' si no hay)."""
    other = slot.replace("_1_", "_2_") if "_1_" in slot else slot.replace("_2_", "_1_")
    return game.player_name(other)


def _team_result(game, slot):
    """Lo que cambia en ``results`` por el partido ``game``, visto desde la pareja de quien ocupa ``slot``."""
    local = slot.endswith("local")
    data = {"partner": partner_name(game, slot), "game": game.n_game}
    result = next(iter(game.results.all()), None)
    if result:
        data["sets"] = [(a, b) if local else (b, a) for a, b in result.sets() if None not in (a, b)]
        data["incomplete"] = result.filled_sets > 0
        data["won"] = (game.winner == outcomes.WINNER_LOCAL) == local if game.winner else None
    return data


def results(user, recordings):
    """
    Resultado de cada grabación visto desde su dueño: ``{id: {"sets", "won", "incomplete", "partner", "rivals", "game"}}``. El de un
    enfrentamiento es el de su partido en Zyra; el de un entrenamiento, el que escribió. ``incomplete``: hubo una lesión y Zyra
    completó el marcador.
    """
    own = set(sheets_of(user).values_list("pk", flat=True))
    match_ids = {r.match_id for r in recordings if r.match_id}
    mine = own_games(Match.objects.filter(pk__in=match_ids), own)[0] if match_ids else {}
    trainings = seen(user, [r.friend_match for r in recordings if r.friend_match])
    out = {}
    for r in recordings:
        data = {"sets": [], "won": None, "incomplete": False, "partner": "", "rivals": [], "game": None}
        if r.kind == r.TRAINING:
            played = trainings.get(r.friend_match_id) or r.NO_TRAINING_DATA
            sets = [tuple(s) for s in played["sets"]]
            data.update(sets=sets, won=sets_won(sets), partner=played["partner"], rivals=played["rivals"])
        elif r.match_id in mine:
            data.update(_team_result(*mine[r.match_id]))
        out[r.id] = data
    return out

