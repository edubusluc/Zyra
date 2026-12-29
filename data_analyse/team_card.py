"""
Piezas de «Estadísticas · Equipo» que no salen del log de partidos: puntos de cada enfrentamiento o
jornada, elegibilidad para las fases finales, no presentados y lesiones.

Todas devuelven datos simples para la plantilla y respetan los mismos filtros de temporada y tipo que el
resto de la página.
"""
from django.db.models import Q

from core.templatetags.zyra_format import season_short
from match.models import Game, Match, Result
from players.models import Player, proper_name

from . import rivals
from .pairs import match_type_lookup

# Barras que se dibujan en «Puntos de liga» (las últimas jornadas o enfrentamientos).
LAST_BARS = 7


# Clase de cada columna según el resultado: ganado, perdido o empatado.
TONES = {rivals.WIN: 'w', rivals.LOSS: 'l', rivals.DRAW: 'd'}
# Parte mínima de la columna para que su cifra quepa dentro de la barra.
INSIDE = .2


def _height(value, top):
    """Alto de una barra en % de ``top``, con punto decimal (apto para CSS en cualquier idioma)."""
    return f"{100 * value / top:.1f}" if top else "0"


def _match_bar(m, points, top):
    """Columna de un enfrentamiento de «Puntos por enfrentamiento»: sus puntos, su resultado y su detalle."""
    own, other = rivals.own_points(m)
    outcome = rivals.outcome(m)
    return {'value': points, 'height': _height(points, top), 'inside': points >= INSIDE * top, 'tone': TONES[outcome], 'outcome': outcome,
            'date': m.start_date, 'rival': m.rival_label, 'own': own, 'other': other, 'local': m.own_is_local,
            'neutral': m.neutral_venue, 'match': str(m.public_id)}


def _season_bar(season, rows, top):
    """Columna de una temporada: media de puntos por enfrentamiento (las temporadas no tienen los mismos)."""
    total = sum(points for _m, points in rows)
    average = total / len(rows)
    return {'value': round(average, 1), 'height': _height(average, top), 'inside': average >= INSIDE * top,
            'tone': 'w' if 2 * average >= top else 'l',
            'season': season, 'total': total, 'played': len(rows),
            'won': sum(rivals.outcome(m) == rivals.WIN for m, _points in rows)}


def points_series(club, season=None, match_type=None, last=LAST_BARS):
    """
    Puntos ganados en cada enfrentamiento cerrado (los que dan puntos de liga si la competición tiene liga).

    Devuelve ``{'league', 'by_season', 'labels', 'values', 'total', 'played', 'average', 'possible',
    'best', 'max', 'stake', 'won', 'lost', 'drawn', 'bars'}``. Con una temporada elegida hay una barra por jornada o enfrentamiento («J1»…, «E1»…); con
    «Todas», una barra por temporada (la suma de sus puntos, las ``last`` últimas). Con liga (LAPI) son
    puntos de liga; sin ella (SNP), los de cada enfrentamiento de los ``possible`` en juego. ``total``,
    ``played`` (jornadas o enfrentamientos), ``average`` (por jornada o enfrentamiento) y ``best``
    (mejor barra y su etiqueta) usan todos. ``max`` son los puntos más altos de un enfrentamiento y ``stake``, los que había
    en juego en todos. ``bars`` es lo que dibuja la web: una columna por enfrentamiento (``_match_bar``) o, con «Todas»,
    la media por enfrentamiento de cada temporada (``_season_bar``). None si no hay ninguno.
    """
    rules = club.rules
    league = bool(rules.league_type)
    rows = []
    for m in rivals.closed_matches(club, season, match_type):
        points = m.league_points if league else rivals.own_points(m)[0]
        if points is not None:
            rows.append((m, points))
    if not rows:
        return None
    by_season = not season
    top = rules.league_points[0] if league else rules.total_points
    if by_season:
        per_season = {}
        for m, points in rows:
            per_season.setdefault(m.season, []).append((m, points))
        ordered = sorted(per_season, key=lambda s: int(str(s).split('-')[0]))
        labels = [season_short(s) for s in ordered]
        values = [sum(points for _m, points in per_season[s]) for s in ordered]
        bars = [_season_bar(s, per_season[s], top) for s in ordered[-last:]]
    else:
        labels = [f"{'J' if league else 'E'}{m.round_number if league and m.round_number else i}"
                  for i, (m, _points) in enumerate(rows, start=1)]
        values = [points for _m, points in rows]
        bars = [_match_bar(m, points, top) for m, points in rows]
    outcomes = [rivals.outcome(m) for m, _points in rows]
    best = max(range(len(values)), key=lambda i: values[i])
    total = sum(points for _m, points in rows)
    return {
        'league': league,
        'by_season': by_season,
        'labels': labels[-last:] if by_season else labels,
        'values': values[-last:] if by_season else values,
        'total': total,
        'played': len(rows),
        'average': round(total / len(rows), 1),
        'possible': None if league else rules.total_points,
        'best': {'value': values[best], 'label': labels[best]},
        'max': top,
        'stake': top * len(rows),
        'won': outcomes.count(rivals.WIN),
        'lost': outcomes.count(rivals.LOSS),
        'drawn': outcomes.count(rivals.DRAW),
        'bars': bars,
    }


# Partículas que no sirven como apellido al abreviar un nombre.
PARTICLES = {'de', 'del', 'la', 'las', 'los', 'y', 'da', 'do', 'dos', 'van', 'von'}


def initial_name(player):
    """Inicial y primer apellido de un jugador («Eduardo», «de la Torre Gil» → «E. Torre»), para las filas del móvil."""
    surname = next((w for w in player.last_name.split() if w.lower() not in PARTICLES), None)
    return proper_name(f"{player.name[0]}. {surname}") if surname and player.name else player.full_name


def balance_rows(chart, players=()):
    """
    «Balance de partidos por jugador» a partir de ``views.format_for_chart`` y de los jugadores, para su nombre corto: ``{'rows', 'lost_side', 'won_side'}``. Lo
    perdido crece hacia la izquierda y lo ganado hacia la derecha desde un eje común, con la misma escala en los dos
    lados: ``lost_side`` y ``won_side`` son el ancho de cada lado (%) y cada fila lleva ``lost_width`` y ``won_width``
    (% de su lado), los partidos de 3 y 2 puntos (``won3``, ``won2``, ``lost3``, ``lost2``), ``won``, ``lost``,
    ``played`` y ``pct``. De más a menos partidos. None sin jugadores.
    """
    short = {p.full_name: initial_name(p) for p in players}
    rows = []
    for item in chart:
        won2, lost2, won3, lost3 = item['data']
        won, lost = won2 + won3, lost2 + lost3
        rows.append({'name': item['player'], 'initial': short.get(item['player'], item['player']), 'won3': won3, 'won2': won2,
                     'lost3': lost3, 'lost2': lost2, 'won': won, 'lost': lost, 'played': won + lost,
                     'pct': round(100 * won / (won + lost)) if won + lost else None})
    if not rows:
        return None
    most_won = max(r['won'] for r in rows) or 1
    most_lost = max(r['lost'] for r in rows) or 1
    for r in rows:
        r['won_width'], r['lost_width'] = _height(r['won'], most_won), _height(r['lost'], most_lost)
    rows.sort(key=lambda r: (-r['played'], -r['won'], r['name'].casefold()))
    return {'rows': rows, 'lost_side': _height(most_lost, most_lost + most_won),
            'won_side': _height(most_won, most_lost + most_won)}


def venue_matches(club, season=None, match_type=None):
    """
    Enfrentamientos cerrados como local y como visitante: ``{'local', 'visiting'}``, cada uno con
    ``{'won', 'lost', 'drawn', 'total'}`` desde el punto de vista del equipo propio.
    """
    out = {'local': dict.fromkeys(('won', 'lost', 'drawn', 'total'), 0),
           'visiting': dict.fromkeys(('won', 'lost', 'drawn', 'total'), 0)}
    for m in rivals.closed_matches(club, season, match_type):
        if m.neutral_venue:
            continue  # sede neutral: ni local ni visitante
        row = out['local' if m.own_is_local else 'visiting']
        row['total'] += 1
        outcome = rivals.outcome(m)
        row[{rivals.WIN: 'won', rivals.LOSS: 'lost', rivals.DRAW: 'drawn'}[outcome]] += 1
    return out


def finals_roster(club, season):
    """
    Plantilla y elegibilidad para las fases finales (reglamento LAPI 8.2: haber jugado al menos
    ``finals_min_regular`` enfrentamientos de liga con el equipo esa temporada).

    ``{'season', 'squad', 'max', 'eligible', 'minimum', 'missing'}``; ``missing`` son quienes aún no llegan,
    ``{'name', 'played', 'left'}`` con las jornadas de liga jugadas y las que les faltan. None si la competición no
    tiene esa regla.
    """
    rules = club.rules
    if not (rules.finals_min_regular and rules.league_type):
        return None
    squad = list(Player.objects.filter(club=club, in_team=True))
    slots = ('player_1_local', 'player_2_local', 'player_1_visiting', 'player_2_visiting')
    games = Game.objects.filter(match__club=club, match__season=season, match__draft_mode=False,
                                match__match_type=rules.league_type, draft_mode=False)
    played = {}
    for row in games.values('match_id', *(f'{s}_id' for s in slots)):
        for slot in slots:
            if row[f'{slot}_id']:
                played.setdefault(row[f'{slot}_id'], set()).add(row['match_id'])
    short = [p for p in squad if len(played.get(p.id, ())) < rules.finals_min_regular]
    short.sort(key=lambda p: (-len(played.get(p.id, ())), p.name, p.last_name))
    return {
        'season': season,
        'squad': len(squad),
        'max': rules.max_roster,
        'eligible': len(squad) - len(short),
        'minimum': rules.finals_min_regular,
        'missing': [{'name': p.short_name, 'played': n, 'left': rules.finals_min_regular - n}
                    for p in short for n in [len(played.get(p.id, ()))]],
    }


def league_summary(club, season=None):
    """
    Resumen de la liga regular para el bloque «Liga» de Equipo (solo competiciones con liga): jornadas con
    puntos de la temporada ``season`` (todas con None) y la última de ellas.

    ``{'played', 'last'}``; ``last`` es ``{'label', 'points', 'outcome', 'rival'}`` de la última jornada
    cerrada (``label`` «J5», o «E5» si no consta la jornada). None si no hay liga o no hay jornadas.
    """
    rules = club.rules
    if not rules.league_type:
        return None
    rows = [m for m in rivals.closed_matches(club, season, rules.league_type) if m.league_points is not None]
    if not rows:
        return None
    last = rows[-1]
    rival = last.visiting if last.own_is_local else last.local
    return {
        'played': len(rows),
        'last': {
            'label': f"J{last.round_number}" if last.round_number else f"E{len(rows)}",
            'points': last.league_points,
            'outcome': rivals.outcome(last),
            'rival': rival.name if rival else (last.rival_name or ''),
        },
    }


def form_and_streak(club, season=None, match_type=None, size=5):
    """
    Forma del equipo: resultados ('V', 'E', 'D') de los últimos ``size`` enfrentamientos cerrados, del más
    antiguo al más reciente, y la racha actual ``{'kind', 'length'}`` (los últimos resultados iguales).
    None si no hay ninguno.
    """
    results = [rivals.outcome(m) for m in rivals.closed_matches(club, season, match_type)]
    if not results:
        return None
    kind, length = results[-1], 0
    for r in reversed(results):
        if r != kind:
            break
        length += 1
    return {'form': results[-size:], 'streak': {'kind': kind, 'length': length}}


def walkovers(club, season=None, match_type=None):
    """
    No presentados y lesiones de los enfrentamientos cerrados: ``{'rival', 'own', 'injuries'}`` (rival o
    nuestro equipo sin presentarse y partidos terminados por lesión) y ``any``, si hay alguno. None si la competición no tiene ni
    «No presentado» ni lesiones que completar.
    """
    rules = club.rules
    if not (rules.no_show or rules.injury_completes):
        return None
    matches = Match.objects.filter(club=club, draft_mode=False, **match_type_lookup(match_type))
    if season:
        matches = matches.filter(season=season)
    injuries = Result.objects.filter(game__match__in=matches, game__draft_mode=False).exclude(
        Q(injured_side='') | Q(injured_side__isnull=True)).values('game_id').distinct().count()
    rival = matches.filter(no_show=Match.NO_SHOW_RIVAL).count()
    own = matches.filter(no_show=Match.NO_SHOW_OWN).count()
    return {'rival': rival, 'own': own, 'injuries': injuries, 'any': bool(rival or own or injuries)}
