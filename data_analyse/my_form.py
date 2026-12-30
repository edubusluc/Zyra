"""
«Mi forma»: resumen personal de un jugador para la tarjeta del Inicio.

Solo cuenta partidos competitivos (los amistosos no entran en nada). Todo es de la temporada actual: los
últimos partidos, la racha, el balance y las convocatorias, sumando las competiciones en las que la cuenta
tiene jugador (SNP y LAPI). Los puntos SNP salen del histórico que ya se guarda en ``SnpScoreHistory``.
"""
import datetime

from call.models import Call
from match.models import Match
from players.models import Player, current_season, joined_by

from . import pairs

LAST_GAMES = 5
SNP_WINDOW_DAYS = 30
CHART_WIDTH = 300
CHART_HEIGHT = 80
CHART_PAD = 8
# Perímetro del anillo del balance (SVG, radio 26).
RING_LENGTH = 163.4
# Hueco entre victorias y derrotas en el anillo.
RING_GAP = 3
# Estados de una convocatoria, en el orden en que se apilan: jugada, apuntado sin jugar y sin apuntarse.
CALL_STATES = ("played", "bench", "out")


def _snp(player, today):
    """
    Puntos SNP actuales y su gráfica de los últimos 30 días (o None sin puntos). Los puntos solo cambian
    cuando hay una actualización, así que la gráfica es escalonada: cada valor se mantiene (línea horizontal)
    hasta la siguiente actualización y el último llega hasta hoy. Si hay una actualización anterior a los 30
    días, su valor es el de partida; si el histórico es más reciente, la gráfica empieza en su primera
    actualización (el eje no deja un hueco vacío). ``line`` y ``area`` (puntos SVG de un lienzo de
    ``CHART_WIDTH`` x ``CHART_HEIGHT``), ``dot`` (posición en % del valor de hoy), ``high`` y ``low``,
    ``start`` y ``end`` (fechas del eje), ``points`` (cada actualización con su posición en %, puntos y
    fecha, para el indicador al pasar el ratón) y ``delta`` (variación de la última actualización respecto a la
    anterior, igual que la columna «Evolución» de la tabla de plantilla); sin gráfica si no hay al menos dos
    días de histórico.
    """
    if player.snp_score is None:
        return None
    window_start = today - datetime.timedelta(days=SNP_WINDOW_DAYS)
    history = player.snp_history.filter(date__lte=today)
    inside = list(history.filter(date__gte=window_start).order_by("date"))
    before = history.filter(date__lt=window_start).order_by("-date").first()
    known = ([before] if before else []) + inside
    data = {"score": player.snp_score, "delta": None, "chart": None}
    if not known:
        return data
    if len(known) >= 2:
        data["delta"] = round(known[-1].score - known[-2].score, 1)
    start = window_start if before else known[0].date
    days = (today - start).days
    if days < 1:
        return data
    scores = [h.score for h in known]
    low, high = min(scores), max(scores)
    span = high - low

    def x_of(date):
        """Posición horizontal de ``date`` en el lienzo (las anteriores al eje quedan en el borde izquierdo)."""
        return max(date - start, datetime.timedelta(0)).days / days * CHART_WIDTH

    def y_of(score):
        """Posición vertical de ``score`` (línea centrada si no hay variación, con margen arriba y abajo)."""
        if not span:
            return CHART_HEIGHT / 2
        return CHART_PAD + (high - score) / span * (CHART_HEIGHT - 2 * CHART_PAD)

    xs = [x_of(h.date) for h in known]
    ys = [y_of(h.score) for h in known]
    path = [(xs[0], ys[0])]
    for x, y in zip(xs[1:], ys[1:]):
        path += [(x, path[-1][1]), (x, y)]
    path.append((CHART_WIDTH, ys[-1]))
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in path)
    # La web une las actualizaciones con una línea recta, con un punto en cada una; el último valor sigue hasta hoy.
    route = " ".join(f"{x:.1f},{y:.1f}" for x, y in [*zip(xs, ys), (CHART_WIDTH, ys[-1])])

    data["chart"] = {
        "route": route, "route_area": f"{route} {CHART_WIDTH},{CHART_HEIGHT} {xs[0]:.1f},{CHART_HEIGHT}",
        "line": line,
        "area": f"{line} {CHART_WIDTH},{CHART_HEIGHT} {path[0][0]:.1f},{CHART_HEIGHT}",
        "dot": {"x": 100.0, "y": round(ys[-1] / CHART_HEIGHT * 100, 1)},
        "high": high, "low": low, "start": start, "end": today,
        "points": [{"x": round(x / CHART_WIDTH * 100, 1), "y": round(y / CHART_HEIGHT * 100, 1),
                    "score": h.score, "date": h.date}
                   for x, y, h in zip(xs, ys, known) if h.date >= window_start],
    }
    return data


def _ring(wins, losses):
    """
    Trazos del anillo del balance: ``{"win", "loss", "offset"}`` (largo de cada arco y desplazamiento del de derrotas),
    con un hueco entre los dos si hay victorias y derrotas. None sin partidos.
    """
    total = wins + losses
    if not total:
        return None
    gap = RING_GAP if wins and losses else 0
    won = RING_LENGTH * wins / total
    return {"win": round(max(won - gap, 0), 1), "loss": round(max(RING_LENGTH - won - gap, 0), 1), "offset": round(-won, 1)}


def _form_games(entries, mine):
    """
    Los últimos partidos con lo que enseña la web al elegir cada uno: ``won``, ``code``, ``name`` (competición), ``rival``,
    ``date``, ``match`` (id público), ``score`` (sets) y ``partner`` (compañero; ``mine``: ids del propio jugador).
    """
    partner_of = {id(g): next((pid for pid in g["pair"] if pid not in mine), None) for g in entries}
    names = {p.id: p.short_name for p in Player.objects.filter(id__in=[pid for pid in partner_of.values() if pid])}
    return [{"won": g["won"], "code": g["code"], "name": g["name"], "rival": g["rival"], "date": g["date"],
             "match": str(g["match_public_id"]), "score": " ".join(f"{a}-{b}" for a, b in g["sets"]),
             "partner": names.get(partner_of[id(g)], "")} for g in entries]


def _season_entries(club, player, season):
    """Partidos competitivos de ``player`` en ``club`` esta temporada (orden cronológico) y los enfrentamientos a los que se apuntó."""
    log = [g for g in pairs.club_game_log(club, match_type=pairs.COMPETITIVE) if player.id in g["pair"]]
    season_log = [g for g in log if g["season"] == season]
    called = set(Call.objects.filter(
        match__club=club, match__season=season, match__draft_mode=False, match__no_show="", players=player,
        match__match_type__in=[value for value, _label in Match.COMPETITIVE_TYPES],
    ).values_list("match_id", flat=True))
    return season_log, called


def _season_calls(player, season, played_ids):
    """
    Las convocatorias cerradas de la temporada mientras ``player`` estaba en el equipo (``joined_season`` y ``left_on``, como
    ``views.calls_by_season``): lista de ``(fecha, estado)``, con el estado de ``CALL_STATES``.
    """
    if not joined_by(player.joined_season, season):
        return []
    calls = Call.objects.filter(
        match__club=player.club, match__season=season, match__draft_mode=False, draft_mode=False, match__no_show="",
        match__match_type__in=[value for value, _label in Match.COMPETITIVE_TYPES])
    if player.left_on:
        calls = calls.filter(match__start_date__lte=player.left_on)
    signed = set(calls.filter(players=player).values_list("match_id", flat=True))

    def state(match_id):
        """Qué pasó con el jugador en ese enfrentamiento (si jugó sin haberse apuntado, cuenta como jugada)."""
        if match_id in played_ids:
            return "played"
        return "bench" if match_id in signed else "out"

    return [(date, state(match_id)) for match_id, date in calls.values_list("match_id", "match__start_date")]


def _calls_by_month(calls):
    """
    Resumen de ``calls`` (``_season_calls``): ``total``, cuántas hay de cada estado, ``months`` (del primer mes al último, también
    los que no tienen ninguna: ``date``, día 1, ``total`` y cuántas de cada estado) y ``month_max`` (las del mes con más).
    """
    def summary(states):
        """Cuántas hay y cuántas de cada estado."""
        return {"total": len(states), **{state: states.count(state) for state in CALL_STATES}}

    months = {}
    if calls:
        month, last = min(date for date, _s in calls).replace(day=1), max(date for date, _s in calls)
        while month <= last:
            months[month] = []
            month = (month + datetime.timedelta(days=32)).replace(day=1)
        for date, state in calls:
            months[date.replace(day=1)].append(state)
    return {**summary([state for _date, state in calls]),
            "months": [{"date": month, **summary(states)} for month, states in months.items()],
            "month_max": max((len(states) for states in months.values()), default=0)}


def my_form(club, player, today=None, others=()):
    """
    Datos de «Mi forma» de ``player``: ``last`` (últimos 5 partidos, True = victoria, del más antiguo al
    más reciente), ``run`` (``('V' | 'D', n)``, o ``(None, 0)``), ``season`` (ganados, perdidos, %), ``called``
    y ``played`` (a cuántos enfrentamientos cerrados de la temporada se apuntó y en cuántos de ellos jugó),
    ``win_arc`` (largo del arco de victorias del anillo del balance), ``played_pct``, ``snp`` y ``empty``.

    ``others``: jugadores de la misma cuenta en otras competiciones (cada uno en su club). Sus partidos y
    convocatorias se suman (son partidos ganados y perdidos, no puntos); entonces ``last_games`` dice la
    competición de cada uno de los últimos partidos (y siempre su enfrentamiento, ``match_id``) y ``by_competition`` trae el desglose (``code``,
    ``name``, ``wins``, ``losses``, ``called``, ``played``, ``called_pct``: tramo de la barra). Los puntos
    SNP son del jugador de la SNP. Solo para la web: ``form_games`` (``_form_games``), ``ring`` (``_ring``) y ``calls`` (todas las
    convocatorias cerradas, también a las que no se apuntó: ``_calls_by_month``, con ``by_competition`` si hay varias).
    """
    today = today or datetime.date.today()
    season = current_season()
    entries, by_competition, called_total, played_total = [], [], 0, 0
    season_calls, calls_by_competition = [], []
    for p in [player, *others]:
        season_log, called = _season_entries(p.club, p, season)
        with_game = {g["match_id"] for g in season_log}
        played = called & with_game
        code = p.club.competition
        entries += [{**g, "code": code, "name": p.club.rules.name} for g in season_log]
        wins = sum(g["won"] for g in season_log)
        by_competition.append({"code": code, "name": p.club.rules.name, "wins": wins,
                               "losses": len(season_log) - wins, "called": len(called), "played": len(played)})
        own_calls = _season_calls(p, season, with_game)
        season_calls += own_calls
        if own_calls:
            calls_by_competition.append({"code": code, "name": p.club.rules.name, "total": len(own_calls),
                                         "played": sum(state == "played" for _date, state in own_calls)})
        called_total += len(called)
        played_total += len(played)
    entries.sort(key=lambda g: (g["date"], g["match_id"], g["n_game"]))
    for row in by_competition:
        row["played_pct"] = round(row["played"] / called_total * 100) if called_total else 0
    results = [g["won"] for g in entries]
    wins = sum(results)
    snp_player = next((p for p in [player, *others] if p.club.rules.has_snp), None)
    return {
        "last": results[-LAST_GAMES:],
        "last_games": [{"won": g["won"], "code": g["code"], "rival": g["rival"], "date": g["date"].isoformat() if g["date"] else None,
                        "match_id": str(g["match_public_id"])}
                       for g in entries[-LAST_GAMES:]],
        "form_games": _form_games(entries[-LAST_GAMES:], {p.id for p in [player, *others]}),
        "ring": _ring(wins, len(entries) - wins),
        "calls": {**_calls_by_month(season_calls), "by_competition": calls_by_competition if others else []},
        "by_competition": by_competition if others else [],
        "run": pairs._current_run(results),
        "wins": wins,
        "losses": len(entries) - wins,
        "win_pct": round(wins / len(entries) * 100) if entries else 0,
        "called": called_total,
        "played": played_total,
        "win_arc": round(RING_LENGTH * wins / len(entries), 1) if entries else 0,
        "played_pct": round(played_total / called_total * 100) if called_total else 0,
        "snp": _snp(snp_player, today) if snp_player else None,
        "empty": not results,
    }
