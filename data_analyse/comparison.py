"""
Piezas comunes de las comparaciones de estadísticas (fase 6 de la auditoría).

Un mismo conjunto de situaciones de set, un mismo bloque «Local y visitante» con su unidad y las
reglas de muestra mínima de las tendencias, para que Equipo, Jugador, Pareja y «Mis estadísticas»
midan y nombren lo mismo.
"""
from django.utils.translation import gettext_lazy as _

# Partidos que necesita una temporada para entrar en una tendencia (evolución o cambio de % entre temporadas).
MIN_TREND_GAMES = 5

# Partidos juntos que necesita una pareja para que su ficha enseñe más que el resumen y los últimos partidos.
MIN_PAIR_SHEET_GAMES = 2

# Situaciones de set que ve cada vista: (clave de set_stats, título literal, explicación). «bagels» no sale de
# set_stats: su % es sobre los sets jugados (ver set_situation_rows).
SET_ROWS = (
    ('first_set', _("Tras ganar el 1.er set"), _("Partidos ganados tras ganar el primer set.")),
    ('comeback', _("Tras perder el 1.er set"), _("Partidos ganados tras perder el primer set.")),
    ('tiebreak', _("Tie-breaks"), _("Sets que llegan a 6-6 y acaban 7-6.")),
    ('third', _("Set decisivo"), _("Tercer set, a set normal o a super tie-break.")),
    ('bagels', _("Roscos a favor"), _("Sets ganados por 6-0.")),
)


def bagels_situation(st):
    """
    Los roscos a favor de ``st`` (set_stats) con la forma de una situación de set:
    ``{'wins', 'losses', 'total', 'pct'}`` sobre los sets jugados (``pct`` None sin sets).
    """
    total = st['sets_won'] + st['sets_lost']
    wins = st['bagels_for']
    return {'wins': wins, 'losses': total - wins, 'total': total,
            'pct': round(100 * wins / total) if total else None}


# Unidad sobre la que se cuenta cada situación de set («N de M <unidad>»): partidos o sets.
SET_UNITS = {'first_set': 'games', 'comeback': 'games', 'third': 'games', 'tiebreak': 'sets', 'bagels': 'sets'}


def set_situation_rows(st):
    """
    Filas ``(título, explicación, situación)`` de ``SET_ROWS`` para un set_stats ``st``; las mismas en todas
    las vistas. Las situaciones sin ningún caso salen con ``empty`` True (la plantilla muestra «Sin datos
    suficientes» en lugar de un 0 que parecería un dato real); sin ningún caso en ninguna, lista vacía.
    """
    rows = []
    for key, label, hint in SET_ROWS:
        situation = bagels_situation(st) if key == 'bagels' else st[key]
        rows.append((label, hint, dict(situation, key=key, unit=SET_UNITS[key], empty=not situation['total'])))
    return rows if any(not r['empty'] for _l, _h, r in rows) else []


def _share(won, total):
    """% entero de ``won`` sobre ``total``; None sin casos."""
    return round(100 * won / total) if total else None


def venue_split(local, visiting, unit):
    """
    Bloque «Local y visitante» de `includes/venue_split.html`. ``local`` y ``visiting`` son diccionarios con
    ``won`` y ``lost`` (y ``drawn`` si hay empates); ``unit``: 'matches' (enfrentamientos) o 'games' (partidos).
    Devuelve ``{'unit', 'rows'}``; cada fila lleva ``label``, ``won``, ``lost``, ``drawn``, ``total`` y ``pct``.
    """
    rows = []
    for label, side in ((_("Como local"), local), (_("Como visitante"), visiting)):
        won, lost, drawn = side.get('won', 0), side.get('lost', 0), side.get('drawn', 0)
        total = won + lost + drawn
        rows.append({'label': label, 'won': won, 'lost': lost, 'drawn': drawn, 'total': total, 'pct': _share(won, total)})
    return {'unit': unit, 'rows': rows}


def is_reliable(played):
    """True si una temporada con ``played`` partidos tiene muestra para figurar en una tendencia."""
    return played >= MIN_TREND_GAMES


def trend(rows):
    """
    Evolución del % de victorias por temporada para el gráfico: solo las temporadas con muestra suficiente
    (``MIN_TREND_GAMES``). ``rows``: temporadas ascendentes con ``season``, ``played`` y ``pct``.
    Devuelve ``{'labels', 'pct', 'played'}``, o None con menos de dos temporadas válidas (no hay tendencia).
    """
    valid = [r for r in rows if is_reliable(r['played'])]
    if len(valid) < 2:
        return None
    return {'labels': [r['season'] for r in valid], 'pct': [r['pct'] for r in valid], 'played': [r['played'] for r in valid]}


def _css(value):
    """Número con punto decimal, apto para CSS y SVG en cualquier idioma."""
    return f"{value:.2f}"


def _center(i, n):
    """Centro de la columna ``i`` de ``n`` columnas iguales, en % del ancho."""
    return 100 * (i + .5) / n


# Parte mínima de la barra más alta para que su cifra quepa dentro.
INSIDE = .3


def season_chart(rows):
    """
    «Temporada a temporada» de las fichas de jugador y pareja: el % de victorias y, en el mismo eje, los partidos
    ganados (hacia arriba) y perdidos (hacia abajo). ``rows``: temporadas ascendentes con ``season``, ``played``,
    ``wins``, ``losses`` y ``pct``. Salen todas las temporadas: las que tienen menos de ``MIN_TREND_GAMES`` partidos
    llevan ``few`` (punto hueco) y sus tramos de línea, ``dotted``.

    Devuelve ``{'cols', 'links'}``: ``cols`` son las filas con ``y`` (altura del punto), ``won_height`` y
    ``lost_height`` (% de la barra más alta) y ``won_in``/``lost_in`` (la cifra cabe dentro); ``links``, los tramos
    (``x1``, ``y1``, ``x2``, ``y2``, en % del lienzo). None sin temporadas.
    """
    if not rows:
        return None
    top = max(max(r['wins'], r['losses']) for r in rows) or 1
    cols = [{**r, 'y': _css(100 - r['pct']), 'few': not is_reliable(r['played']),
             'won_height': _css(100 * r['wins'] / top), 'lost_height': _css(100 * r['losses'] / top),
             'won_in': r['wins'] >= INSIDE * top, 'lost_in': r['losses'] >= INSIDE * top} for r in rows]
    links = [{'x1': _css(_center(i, len(cols))), 'y1': a['y'], 'x2': _css(_center(i + 1, len(cols))), 'y2': b['y'],
              'dotted': a['few'] or b['few']} for i, (a, b) in enumerate(zip(cols, cols[1:]))]
    return {'cols': cols, 'links': links}


def score_chart(labels, scores):
    """
    «Puntos SNP por temporada»: ``{'cols', 'line'}`` con una columna por temporada (``season``, ``score``, ``change``
    respecto a la anterior, None en la primera, e ``y``, su altura entre el menor y el mayor) y los puntos de la línea.
    None con menos de dos temporadas.
    """
    if len(scores) < 2:
        return None
    low, high = min(scores), max(scores)
    span = high - low
    cols = [{'season': season, 'score': score, 'change': round(score - scores[i - 1]) if i else None,
             'y': _css(100 * (high - score) / span if span else 50)}
            for i, (season, score) in enumerate(zip(labels, scores))]
    return {'cols': cols, 'line': ' '.join(f"{_css(_center(i, len(cols)))},{c['y']}" for i, c in enumerate(cols))}


# Diferencia (en puntos de %) por debajo de la cual dos puntos de una misma escala se separan para que se vean los dos.
OVERLAP = 5


def season_lines(labels, comps, values, extra):
    """
    Gráfico de líneas por temporada de «Yo», una línea por competición. ``values[c][i]`` es el % (o None) de la
    competición ``c`` en la temporada ``i`` y ``extra[c][i]``, los datos que se añaden a su detalle.

    Devuelve ``{'cols', 'lines'}``: cada columna lleva ``season`` y ``marks`` (una por competición: ``code``, ``name``,
    ``value``, ``y``, ``close``, si se pisa con otra, y lo de ``extra``); cada línea, ``code`` y ``points``.
    """
    n = len(labels)
    cols = []
    for i, season in enumerate(labels):
        shown = [v[i] for v in values if v[i] is not None]
        close = len(shown) > 1 and max(shown) - min(shown) < OVERLAP
        cols.append({'season': season, 'marks': [
            {**extra[c][i], 'code': comp['code'], 'name': comp['name'], 'value': values[c][i], 'close': close,
             'y': None if values[c][i] is None else _css(100 - values[c][i])} for c, comp in enumerate(comps)]})
    lines = [{'code': comp['code'], 'points': ' '.join(
        f"{_css(_center(i, n))},{_css(100 - v)}" for i, v in enumerate(values[c]) if v is not None)}
        for c, comp in enumerate(comps)]
    return {'cols': cols, 'lines': lines}


def dumbbell(comps):
    """
    Una situación de set con todas las competiciones en la misma escala de 0 a 100: ``{'left', 'width', 'close'}`` del
    tramo que une los puntos (``close``: casi iguales, se colocan uno sobre otro). ``comps``: dicts con ``r['pct']``.
    """
    pcts = [c['r']['pct'] for c in comps if c['r']['pct'] is not None]
    if not pcts:
        return {'left': 0, 'width': 0, 'close': False}
    low, high = min(pcts), max(pcts)
    return {'left': low, 'width': high - low, 'close': len(pcts) > 1 and high - low < OVERLAP}


def partner_rows(affinity, limit=None):
    """
    Compañeros para la lista «Compañeros» de la ficha: los que siguen en el equipo, con su balance y su % real de
    victorias (la afinidad suavizada solo ordena a igualdad de partidos). Más partidos primero, así que el
    primero es la pareja habitual del encabezado. ``affinity``: salida de ``degree_of_affinity``.
    Cada fila añade ``pct`` y ``pips`` (un valor por partido, True los ganados) a lo que ya trae; ``best``/``worst`` marcan el mejor y el peor % entre quienes
    tienen ``MIN_TREND_GAMES`` partidos o más (si hay al menos dos).
    """
    rows = [dict(a, pct=_share(a['wins'], a['games']), pips=[True] * a['wins'] + [False] * a['losses']) for a in affinity if a.get('in_team')]
    rows.sort(key=lambda r: (-r['games'], -r['affinity'], r['name']))
    valid = [r for r in rows if is_reliable(r['games'])]
    if len(valid) >= 2:
        ranked = sorted(valid, key=lambda r: (-r['pct'], -r['games'], r['name']))
        if ranked[0]['pct'] != ranked[-1]['pct']:
            ranked[0]['best'] = True
            ranked[-1]['worst'] = True
    return rows[:limit] if limit else rows


# Orden de la lista de parejas (?orden=): más partidos, mejor %, peor % o nombre.
PAIR_SORT_PLAYED, PAIR_SORT_BEST, PAIR_SORT_WORST, PAIR_SORT_NAME = 'jugados', 'mejor', 'peor', 'nombre'
PAIR_SORTS = (PAIR_SORT_PLAYED, PAIR_SORT_BEST, PAIR_SORT_WORST, PAIR_SORT_NAME)


def pair_name(row):
    """Nombre de una pareja de ``pairs.all_pairs`` («Nombre Apellido / Nombre Apellido») para buscar y ordenar."""
    return f"{row['p1'].short_name} / {row['p2'].short_name}"


def sort_pairs(rows, sort, search=''):
    """
    Lista de parejas de ``pairs.all_pairs`` filtrada por ``search`` (texto en el nombre de cualquiera de los dos,
    sin distinguir mayúsculas) y ordenada por ``sort`` (``PAIR_SORTS``; otro valor, el de partidos). Todas las
    parejas que han jugado juntas, sin mínimo: la base va en cada fila y el % solo ordena.
    """
    if search:
        needle = search.casefold()
        rows = [r for r in rows if needle in pair_name(r).casefold()]
    if sort == PAIR_SORT_BEST:
        key = lambda r: (-r['pct'], -r['played'], pair_name(r).casefold())  # noqa: E731
    elif sort == PAIR_SORT_WORST:
        key = lambda r: (r['pct'], -r['played'], pair_name(r).casefold())  # noqa: E731
    elif sort == PAIR_SORT_NAME:
        key = lambda r: pair_name(r).casefold()  # noqa: E731
    else:
        key = lambda r: (-r['played'], -r['pct'], pair_name(r).casefold())  # noqa: E731
    return sorted(rows, key=key)
