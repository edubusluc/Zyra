"""
Tarjeta «Puntos SNP» de la ficha del jugador: una curva con cada actualización de sus puntos (``SnpScoreHistory``), su
puesto en el equipo ese día y los partidos que había jugado desde la anterior. Con todas las temporadas, la curva es
continua y se añade el resumen de cada una.
"""
import datetime

from django.utils.translation import gettext_lazy as _

from players.models import SnpScoreHistory, current_season

# Actualizaciones mínimas para dibujar la curva.
MIN_POINTS = 2
# Días que cuentan los partidos de la primera actualización, que no tiene otra antes (se actualiza cada semana).
FIRST_WEEK = datetime.timedelta(days=7)
# Lo que enseña la curva: clave de la fila, nombre y si el valor menor va arriba (en el puesto, el 1.º).
MODES = (('score', _("Puntos"), False), ('rank', _("Puesto en el equipo"), True))


def _heights(values, low_is_top):
    """Altura de cada valor en % desde arriba, entre el menor y el mayor; todos en medio si son iguales."""
    low, high = min(values), max(values)
    if low == high:
        return [50.0] * len(values)
    return [100 * ((v - low) if low_is_top else (high - v)) / (high - low) for v in values]


def _steps(heights):
    """Puntos de la línea en escalón: los puntos no cambian hasta la siguiente actualización."""
    points, n = [], len(heights)
    for i, y in enumerate(heights):
        x = f"{100 * (i + .5) / n:.2f}"
        if i:
            points.append(f"{x},{heights[i - 1]:.2f}")
        points.append(f"{x},{y:.2f}")
    return " ".join(points)


def _edge(i, n):
    """Clase de las dos primeras y las dos últimas de ``n`` columnas."""
    if i < 2:
        return 'is-first'
    return 'is-last' if i > n - 3 else ''


def _updates(history, team, games):
    """
    Una fila por actualización: ``date``, ``season``, ``score``, ``change`` (None en la primera), ``rank``, ``games``,
    ``month`` (lleva el nombre del mes: la primera de cada uno, salvo que la siguiente ya sea de otro y se pisaran),
    ``new_season`` y ``edge``, para que la cifra de los extremos no se salga.
    """
    rows, previous = [], None
    for i, h in enumerate(history):
        since = previous.date if previous else h.date - FIRST_WEEK
        following = history[i + 1].date.month if i + 1 < len(history) else h.date.month
        rows.append({
            'date': h.date, 'season': h.season, 'score': h.score,
            'change': round(h.score - previous.score) if previous else None,
            'rank': 1 + sum(score > h.score for score in team[h.date]),
            'games': [g for g in games if since < g['date'] <= h.date],
            'month': (previous is None or previous.date.month != h.date.month) and following == h.date.month,
            'new_season': previous is not None and previous.season != h.season,
            'edge': _edge(i, len(history)),
        })
        previous = h
    return rows


def _by_season(rows):
    """Resumen de cada temporada, la más reciente primero: puntos al final, cambio, máximo, mejor puesto y puesto final."""
    seasons = []
    for season in dict.fromkeys(r['season'] for r in rows):
        own = [r for r in rows if r['season'] == season]
        start = seasons[-1]['score'] if seasons else own[0]['score']
        seasons.append({'season': season, 'score': own[-1]['score'], 'change': round(own[-1]['score'] - start),
                        'top': max(r['score'] for r in own), 'best_rank': min(r['rank'] for r in own),
                        'rank': own[-1]['rank'], 'current': season == current_season()})
    return seasons[::-1]


def snp_curve(player, season, games):
    """
    Datos de la tarjeta para ``player`` en ``season`` (None: todas). ``games``: partidos suyos de ``pairs.club_game_log``.

    Devuelve ``{'size', 'score', 'change', 'rank', 'first_rank', 'first_season', 'season', 'modes', 'seasons'}``: ``modes``
    trae una curva por cada ``MODES`` (``key``, ``name``, ``line`` y ``rows``, con ``y``) y ``seasons`` solo sale con más de una
    temporada. None con menos de ``MIN_POINTS`` actualizaciones.
    """
    only = {'season': season} if season else {}
    history = list(SnpScoreHistory.objects.filter(player=player, **only).order_by('date'))
    if len(history) < MIN_POINTS:
        return None
    team = {}
    for date, score in SnpScoreHistory.objects.filter(player__club=player.club, **only).values_list('date', 'score'):
        team.setdefault(date, []).append(score)
    rows = _updates(history, team, games)
    modes = []
    for key, name, low_is_top in MODES:
        heights = _heights([r[key] for r in rows], low_is_top)
        modes.append({'key': key, 'name': name, 'line': _steps(heights),
                      'rows': [dict(r, y=f"{y:.2f}") for r, y in zip(rows, heights)]})
    seasons = _by_season(rows)
    first, last = rows[0], rows[-1]
    return {'size': len(rows), 'score': last['score'], 'change': round(last['score'] - first['score']), 'rank': last['rank'],
            'first_rank': first['rank'], 'first_season': first['season'], 'season': last['season'], 'modes': modes,
            'seasons': seasons if len(seasons) > 1 else None}
