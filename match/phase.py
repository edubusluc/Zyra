"""
Fase de un enfrentamiento: una única regla para saber en qué punto del ciclo está y cuál es
el siguiente paso (convocatoria, parejas, resultados, acta). La usan la página del partido,
el inicio («Pendiente») y el listado, para que todas digan lo mismo.

Estado visible (``MatchPhase.label``): dice lo que falta y es el mismo en la ficha, el listado, el
calendario y el inicio: «Por convocar», «Convocatoria abierta», «Por alinear», «Faltan 2 resultados»,
«Acta por cerrar» y «Acta cerrada». Con las parejas alineadas y hasta el día del enfrentamiento es «Parejas listas»: no hay nada
que hacer (``MatchPhase.waiting``) y no cuenta como tarea. Quien no gestiona el equipo lee otro, sin tareas del capitán (``MatchPhase.label_for``).
"""
from dataclasses import dataclass

from django.db.models import Count, Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _, ngettext

from call.models import Availability, Call
from core.competitions import competition_for, get_competition
from core.models import Club
from .models import Game, Result

DRAFT, CALLED, LINED_UP, PLAYED, CLOSED = "draft", "called", "lined_up", "played", "closed"

# Siguiente acción de cada estado (clave que interpretan las plantillas y el inicio).
CREATE_CALL, CLOSE_CALL, CREATE_GAMES, ENTER_RESULTS, CLOSE_MATCH, NOTHING = (
    "create_call", "close_call", "create_games", "enter_results", "close_match", "nothing")

# Estado visible de cada siguiente acción (el de «Poner resultados» lleva cuántos faltan: MatchPhase.label).
ACTION_LABELS = {
    CREATE_CALL: _("Por convocar"),
    CLOSE_CALL: _("Convocatoria abierta"),
    CREATE_GAMES: _("Por alinear"),
    CLOSE_MATCH: _("Acta por cerrar"),
    NOTHING: _("Acta cerrada"),
}

# Los mismos estados para quien solo juega: cómo va el enfrentamiento, sin las tareas del capitán.
PLAYER_LABELS = {
    CREATE_CALL: _("Sin convocatoria"),
    CLOSE_CALL: _("Convocatoria abierta"),
    CREATE_GAMES: _("Convocatoria cerrada"),
    ENTER_RESULTS: _("Parejas decididas"),
    CLOSE_MATCH: _("Resultado pendiente"),
    NOTHING: _("Acta cerrada"),
}

# Pasos del indicador de fases, en orden.
STEPS = (_("Convocatoria"), _("Parejas"), _("Resultados"), _("Acta"))
# Los mismos pasos con etiqueta corta para el recorrido de la tarjeta del listado.
SHORT_STEPS = (_("Convoc."), _("Parejas"), _("Result."), _("Acta"))


@dataclass(frozen=True)
class MatchPhase:
    """Fase de un enfrentamiento: estado, paso actual (0-3; 4 = todo hecho) y siguiente acción.

    ``min_call`` y ``total_games`` vienen de la ficha de la competición del enfrentamiento.
    """
    state: str
    step: int
    action: str
    has_call: bool
    called: int
    games: int
    results: int
    min_call: int
    total_games: int
    pair_no_show: bool = False
    # Parejas alineadas, sin ningún resultado y con el enfrentamiento por jugar (de mañana en adelante): no hay tarea.
    waiting: bool = False

    @property
    def label(self):
        """Estado para mostrar, según lo que falta: «Por convocar», «Convocatoria abierta», «Faltan 2 resultados»..."""
        if self.waiting:
            return _("Parejas listas")
        if self.action == ENTER_RESULTS:
            missing = max(self.total_games - self.results, 0)
            return ngettext("Falta %(n)s resultado", "Faltan %(n)s resultados", missing) % {"n": missing}
        return ACTION_LABELS[self.action]

    def label_for(self, can_manage, past=False):
        """
        Estado según quién mira: ``label`` para quien gestiona el equipo y, para el jugador, uno sin tareas del
        capitán («Sin convocatoria», «Parejas decididas»...). Con la fecha pasada (``past``) y el acta abierta,
        el jugador lee «Resultado pendiente».
        """
        if can_manage:
            return self.label
        return PLAYER_LABELS[CLOSE_MATCH if past and self.action != NOTHING else self.action]

    @property
    def track(self):
        """Recorrido de cuatro pasos para pintar: ``[{"label", "state"}]`` con state «done», «cur» o «»."""
        return [{"label": label, "state": "done" if i < self.step else "cur" if i == self.step else ""}
                for i, label in enumerate(SHORT_STEPS)]

    @property
    def missing_players(self):
        """Convocados que faltan para poder cerrar la convocatoria (0 si ya hay suficientes)."""
        return max(self.min_call - self.called, 0)

    @property
    def blocked_by_min(self):
        """True si faltan convocados y la competición no deja cerrar corta (sin «pareja no presentada» o con menos de dos)."""
        return bool(self.missing_players) and not (self.pair_no_show and self.called >= 2)

    @property
    def pending_label(self):
        """
        Siguiente acción con su progreso, con cada número explicado: «Cerrar convocatoria · 8 apuntados
        (mín. 6)», «Faltan 2 para cerrar la convocatoria (4 de 6)», «Poner resultados · faltan 2»...
        Con las parejas listas y el enfrentamiento por jugar no hay siguiente acción: vacío.
        """
        if self.waiting:
            return ""
        if self.action == CREATE_CALL:
            return _("Convocar")
        if self.action == CLOSE_CALL:
            if self.missing_players:
                return ngettext(
                    "Falta %(missing)s para cerrar la convocatoria (%(n)s de %(total)s)",
                    "Faltan %(missing)s para cerrar la convocatoria (%(n)s de %(total)s)",
                    self.missing_players) % {"missing": self.missing_players, "n": self.called, "total": self.min_call}
            return ngettext("Cerrar convocatoria · %(n)s apuntado (mín. %(total)s)",
                            "Cerrar convocatoria · %(n)s apuntados (mín. %(total)s)",
                            self.called) % {"n": self.called, "total": self.min_call}
        if self.action == CREATE_GAMES:
            return _("Alinear parejas")
        if self.action == ENTER_RESULTS:
            missing = max(self.total_games - self.results, 0)
            return ngettext("Poner resultados · falta %(n)s", "Poner resultados · faltan %(n)s", missing) % {"n": missing}
        if self.action == CLOSE_MATCH:
            return _("Cerrar acta")
        return ""


def has_results(match):
    """True si el enfrentamiento ya tiene algún resultado guardado: desde entonces la convocatoria y las
    parejas de los partidos con resultado no se tocan (hay que borrar antes el resultado)."""
    return Result.objects.filter(game__match=match).exists()


def phase_of(match, *, has_call, call_closed, called, games, results, competition=None):
    """Fase de ``match`` a partir de los recuentos de su convocatoria, partidos y resultados.

    ``competition`` es la ficha de su competición; si no se da, se pide a ``competition_for``.
    """
    competition = competition or competition_for(match)
    counts = (has_call, called, games, results, competition.min_call_players, competition.games,
              competition.pair_no_show)
    if not match.draft_mode:
        return MatchPhase(CLOSED, 4, NOTHING, *counts)
    if games >= competition.games and results >= competition.games:
        return MatchPhase(PLAYED, 3, CLOSE_MATCH, *counts)
    if games:
        # Un enfrentamiento adelantado se puede apuntar antes de su fecha: con el primer resultado vuelve a ser una tarea.
        waiting = not results and match.start_date > timezone.localdate()
        return MatchPhase(LINED_UP, 2, ENTER_RESULTS, *counts, waiting=waiting)
    if has_call and call_closed:
        return MatchPhase(CALLED, 1, CREATE_GAMES, *counts)
    if has_call:
        return MatchPhase(DRAFT, 0, CLOSE_CALL, *counts)
    return MatchPhase(DRAFT, 0, CREATE_CALL, *counts)


def phases_for(matches):
    """
    Fase de cada enfrentamiento de ``matches`` (iterable): ``{match.id: MatchPhase}``.
    Hace cuatro consultas en total, sea cual sea el número de enfrentamientos.
    """
    matches = list(matches)
    ids = [m.id for m in matches]
    club_rules = {pk: get_competition(code) for pk, code in
                  Club.objects.filter(pk__in={m.club_id for m in matches}).values_list("pk", "competition")}
    calls = {c.match_id: c for c in Call.objects.filter(match_id__in=ids).annotate(n_players=Count("players"))}
    games = dict(Game.objects.filter(match_id__in=ids).values_list("match_id").annotate(n=Count("id")))
    # Un partido con la pareja no presentada no lleva resultado: cuenta como resuelto (si no, con menos jugadores
    # de los necesarios los partidos «sin pareja» impedirían llegar nunca a «Cerrar acta»).
    results = dict(Game.objects.filter(match_id__in=ids).filter(Q(results__isnull=False) | ~Q(no_show=""))
                   .values_list("match_id").annotate(n=Count("id", distinct=True)))
    phases = {}
    for m in matches:
        call = calls.get(m.id)
        phases[m.id] = phase_of(
            m, has_call=bool(call), call_closed=bool(call and not call.draft_mode),
            called=call.n_players if call else 0, games=games.get(m.id, 0), results=results.get(m.id, 0),
            competition=club_rules.get(m.club_id),
        )
    return phases


def waiting_ids(matches):
    """Ids de los enfrentamientos de ``matches`` por jugar con las parejas ya listas (``MatchPhase.waiting``)."""
    today = timezone.localdate()
    phases = phases_for(m for m in matches if m.draft_mode and m.start_date > today)
    return {pk for pk, phase in phases.items() if phase.waiting}


def phase_for(match):
    """Fase de un solo enfrentamiento."""
    return phases_for([match])[match.id]


def _own_game(player, games):
    """Partido de ``games`` en el que juega ``player`` y su pareja: ``(partido, pareja)`` o ``(None, None)``."""
    game = next((g for g in games if player.id in (
        g.player_1_local_id, g.player_2_local_id, g.player_1_visiting_id, g.player_2_visiting_id)), None)
    partner = None
    if game:
        partner = next((p for p in (game.player_1_local, game.player_2_local, game.player_1_visiting,
                                    game.player_2_visiting) if p and p.id != player.id), None)
    return game, partner


def player_status(player, call, games):
    """
    Qué le toca a un jugador en un enfrentamiento: ``{"has_call", "answer", "called", "closed",
    "game", "partner"}``. ``answer`` es lo que respondió el propio jugador (yes, no, maybe) mientras la
    convocatoria está abierta, o vacío: que el capitán lo apuntara no es una respuesta suya. (La pareja y el partido solo existen cuando ya están alineadas). ``games`` son
    los partidos del enfrentamiento con sus jugadores cargados.
    """
    game, partner = _own_game(player, games)
    answer = ""
    if call and call.draft_mode:  # convocatoria abierta: lo que dijo el propio jugador, no lo que apuntó el capitán
        answer = Availability.objects.filter(match_id=call.match_id, player=player).values_list("answer", flat=True).first() or ""
    return {
        "has_call": bool(call),
        "answer": answer,
        "called": bool(call and call.players.filter(id=player.id).exists()),
        "closed": bool(call and not call.draft_mode),
        "game": game,
        "partner": partner,
    }


def player_statuses(players, matches):
    """
    ``player_status`` de cada enfrentamiento de ``matches`` cuyo club tenga ficha en ``players`` (``{club_id: jugador}``):
    ``{match.id: estado}``. Para listados: cuatro consultas en total, sea cual sea el número de enfrentamientos. ``answer`` es
    siempre lo que respondió el jugador, también sin convocatoria, y ``has_games`` dice si ya hay parejas alineadas.
    """
    matches = [m for m in matches if m.club_id in players]
    if not matches:
        return {}
    ids, own = [m.id for m in matches], [p.id for p in players.values()]
    calls = {c.match_id: c for c in Call.objects.filter(match_id__in=ids)}
    called = set(Call.players.through.objects.filter(call__match_id__in=ids, player_id__in=own)
                 .values_list("call__match_id", flat=True))
    answers = dict(Availability.objects.filter(match_id__in=ids, player_id__in=own).values_list("match_id", "answer"))
    games = {}
    for game in Game.objects.filter(match_id__in=ids).select_related(
            "player_1_local", "player_2_local", "player_1_visiting", "player_2_visiting"):
        games.setdefault(game.match_id, []).append(game)
    out = {}
    for m in matches:
        call = calls.get(m.id)
        game, partner = _own_game(players[m.club_id], games.get(m.id, []))
        out[m.id] = {"has_call": bool(call), "answer": answers.get(m.id, ""), "called": m.id in called,
                     "closed": bool(call and not call.draft_mode), "game": game, "partner": partner,
                     "has_games": m.id in games}
    return out
