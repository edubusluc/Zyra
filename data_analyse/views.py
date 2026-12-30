"""
Estadísticas del club: del equipo, por jugador, por parejas y advertencias.

Todas se calculan sobre los partidos cerrados del club y admiten filtro por temporada
y por tipo de partido.
"""
from collections import Counter

from match import outcomes
from django.shortcuts import render
from match.models import Match, Game
from players.models import Player, proper_name
from team.models import Team
from call.models import Call
from django.db.models import Q, Count
from django.views.decorators.http import require_GET
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.http import Http404
from django.core.paginator import Paginator
from urllib.parse import urlencode
from django.utils.translation import gettext as _
from core.decorators import club_required, club_manager_required
from core import spaces
from core.competitions import competition_for
from penalty.models import KINDS as PENALTY_KINDS, Penalty
from core.season_choice import ALL_SEASONS, choose_season
from players.models import current_season, joined_by
from . import pairs as pair_stats
from . import rivals as rival_stats
from . import records
from . import comparison, player_card, roster_table, squad_compare, team_card
from .attendance import answers_of, attendance_card
from .game_share import game_share
from .snp_curve import snp_curve
from .sets import by_game_number, by_set, filled_of, most_played, own_sets, set_stats

def _zero_state(request, title):
    """
    Con el club sin ningún enfrentamiento cerrado no hay nada que filtrar ni comparar: bajo el
    título y las pestañas de siempre se muestra una sola tarjeta que explica qué se verá y cómo
    llegar (``stats_empty.html``). None si ya hay enfrentamientos cerrados.
    """
    club = request.club
    if Match.objects.filter(club=club, draft_mode=False).exists():
        return None
    # Con varios espacios, si otro equipo del usuario sí tiene enfrentamientos cerrados la página lo dice
    # y ofrece cambiar a él (sin cambiarlo sola): si no, parecería que no hay nada guardado.
    others = [c for c in spaces.user_clubs(request) if c.id != club.id
              and Match.objects.filter(club=c, draft_mode=False).exists()] if spaces.is_multi_space(request) else []
    return render(request, 'stats_empty.html', {
        'zero_title': title,
        'has_open_matches': Match.objects.filter(club=club, draft_mode=True).exists(),
        'other_with_matches': [{"club": c, "url": f"{request.path}?{spaces.SWITCH_PARAM}={c.competition}"}
                               for c in others],
    })


# ---------------------------------------------------------------
# ESTADÍSTICAS EQUIPO
# ---------------------------------------------------------------
from match.outcomes import DRAW, LOCAL_WIN, VISITING_WIN
# DRAW: empate a puntos en la eliminatoria (p. ej. 6-6), ni victoria ni derrota.


def get_total_season(matchs):
    """Temporadas distintas de los partidos de ``matchs``."""
    return set(matchs.values_list('season', flat=True).distinct())


# ---------------------------------------------------------------
# FILTRO POR TIPO DE PARTIDO: Todos / Competitivos (enfrentamiento, reto, play off) / Amistosos
# ---------------------------------------------------------------
MATCH_TYPE_PARAM = "match_type"
COMPETITIVE = pair_stats.COMPETITIVE


def selected_match_type(request):
    """Filtro elegido en la URL (?match_type=competitivo, reto, amistoso...); None = todos."""
    value = request.GET.get(MATCH_TYPE_PARAM)
    return value if value in pair_stats.FILTER_VALUES else None


ALL_TYPES = "todos"


STATS_TYPE_SESSION_KEY = "stats_match_type"
STATS_TYPE_REMEMBERED = (ALL_TYPES, COMPETITIVE, Match.AMISTOSO)


def stats_match_type(request):
    """
    Filtro de tipo de las pantallas de Estadísticas: sin nada en la URL, el último elegido en otra pestaña de
    Estadísticas (así Yo, Equipo, Jugadores, Parejas y Rivales comparten el filtro) y, sin ninguno, ``competitivo``
    (lo que cuenta para la clasificación; los amistosos no se mezclan por defecto, igual que en «Mi forma»);
    ``?match_type=todos`` los incluye (devuelve None) y cualquier otro valor válido filtra por él. Solo se recuerdan
    Todos, Competitivos y Amistosos: los tipos concretos dependen de la competición.
    """
    value = request.GET.get(MATCH_TYPE_PARAM)
    if value in STATS_TYPE_REMEMBERED:
        request.session[STATS_TYPE_SESSION_KEY] = value
    elif value is None:
        value = request.session.get(STATS_TYPE_SESSION_KEY)
    if value == ALL_TYPES:
        return None
    return value if value in pair_stats.FILTER_VALUES else COMPETITIVE


# ---------------------------------------------------------------
# SELECTOR DE TEMPORADAS: Todas + las tres últimas + buscador para el resto
# ---------------------------------------------------------------
SEASON_PARAM = "season"
PAGE_PARAM = "page"
RECENT_SEASONS = 3


def season_filter_context(request, seasons, selected_season, all_value=ALL_SEASONS):
    """
    Chips "Todas" y las ``RECENT_SEASONS`` temporadas más recientes (``seasons`` de más nueva a
    más antigua); si la elegida es más antigua, aparece también como chip activo. Con más temporadas
    de las que caben en los chips, ``season_search`` lista todas para el buscador. Cada enlace conserva
    el resto de la URL (jugador, tipo de partido) salvo la página, que vuelve a la primera.
    ``all_value`` es el valor de "Todas" en la URL (advertencias y el listado de partidos usan
    ?season=all porque sin parámetro muestran la temporada actual).
    """
    def url(value):
        """URL de la página actual con la temporada ``value`` (sin ella para «Todas»)."""
        params = request.GET.copy()
        params.pop(PAGE_PARAM, None)
        if value:
            params[SEASON_PARAM] = value
        else:
            params.pop(SEASON_PARAM, None)
        query = params.urlencode()
        return f"{request.path}?{query}" if query else request.path

    all_active = selected_season in (None, "", all_value)
    chips = list(seasons[:RECENT_SEASONS])
    if not all_active and selected_season not in chips:
        chips.append(selected_season)
    return {
        'season_all': {'url': url(all_value), 'active': all_active},
        'season_chips': [{'label': s, 'url': url(s), 'active': s == selected_season} for s in chips],
        'season_search': list(seasons) if len(seasons) > RECENT_SEASONS else [],
        # Resto de la URL para el formulario del buscador.
        'season_keep': [(key, value) for key, values in request.GET.lists() if key not in (SEASON_PARAM, PAGE_PARAM)
                        for value in values],
    }


def match_type_context(request, match_type, by_type=False, stats=False):
    """
    Filtro por tipo de partido: chips Todos / Competitivos / Amistosos (``match_types``) y, dentro
    de Competitivos, un selector con todos los partidos competitivos o un tipo (``competitive_types``).
    Cada enlace conserva el resto de la URL (jugador, pareja, temporada); ``match_type_qs`` sirve
    para añadir el filtro a los enlaces que ya existían (temporadas). Con ``by_type`` (pantallas de una sola
    competición) los chips son Todos, un chip por tipo de la competición y Amistosos, sin «Competitivos».
    Con ``stats`` (Estadísticas) el tipo por defecto es Competitivos y «Todos» va explícito
    (``?match_type=todos``, ver ``stats_match_type``); ``match_type_param`` es el valor a conservar en los
    enlaces y formularios y ``match_type_changed`` dice si el filtro se aparta del defecto (se marca en lima).
    """
    def url(value):
        """URL de la página actual con el tipo de partido ``value`` (sin él para «Todos»)."""
        params = request.GET.copy()
        if stats:
            params[MATCH_TYPE_PARAM] = value or ALL_TYPES
        elif value:
            params[MATCH_TYPE_PARAM] = value
        else:
            params.pop(MATCH_TYPE_PARAM, None)
        query = params.urlencode()
        return f"{request.path}?{query}" if query else request.path

    competitive = match_type == COMPETITIVE or match_type in dict(Match.COMPETITIVE_TYPES)
    options = [
        {'label': _("Todos"), 'url': url(None), 'active': match_type is None},
        {'label': _("Competitivos"), 'url': url(COMPETITIVE), 'active': competitive},
        {'label': _("Amistosos"), 'url': url(Match.AMISTOSO), 'active': match_type == Match.AMISTOSO},
    ]
    # Tipos de la competición del espacio activo (Enfrentamientos, Retos, Play offs en SNP; Liga,
    # Playoffs, Fase final en LAPI).
    rules = request.club.rules if getattr(request, "club", None) is not None else competition_for(None)
    competitive_labels = [(COMPETITIVE, _("Todos los enfrentamientos"))] + [
        (value, plural) for value, _label, plural in rules.match_types]
    labels = dict(competitive_labels, **{COMPETITIVE: _("Competitivos"), Match.AMISTOSO: _("Amistosos")})
    if by_type:
        # Con el defecto de Estadísticas (Competitivos) el desplegable tiene que poder mostrarlo como elegido.
        options = ([options[0]] + ([options[1]] if stats else [])
                   + [{'label': plural, 'url': url(value), 'active': value == match_type} for value, _label, plural in rules.match_types]
                   + [options[2]])
        competitive = False
    return {
        'match_types': options,
        'competitive_types': [{'label': label, 'value': value, 'url': url(value), 'active': value == match_type}
                              for value, label in competitive_labels] if competitive else [],
        # Resto de la URL (jugador, pareja, temporada) para el formulario del selector de Competitivos.
        'match_type_keep': [(key, value) for key, values in request.GET.lists() if key != MATCH_TYPE_PARAM
                            for value in values],
        'selected_match_type': match_type,
        'selected_match_type_label': labels.get(match_type),
        'match_type_param': (match_type or ALL_TYPES) if stats else (match_type or ""),
        'match_type_changed': (match_type != COMPETITIVE) if stats else bool(match_type),
        'match_type_qs': f"&{MATCH_TYPE_PARAM}={(match_type or ALL_TYPES) if stats else match_type}" if (stats or match_type) else "",
    }


def stats_filter_context(request, seasons, selected_season, match_type=None, by_type=False, with_type=True):
    """
    Todo lo que pinta la barra de filtros de Estadísticas y Advertencias (``includes/stats_filters.html``): los chips
    de temporada y de tipo, ``filters_count`` (los que se apartan de lo que sale por defecto: temporada actual y
    Competitivos), ``filter_scope`` (textos de lo que se está viendo) y ``clear_url``. La temporada y el tipo se
    recuerdan en la sesión, así que «Borrar filtros» vuelve a ellos de forma explícita y conserva el resto de la URL
    (jugador, pareja o rival). Con ``with_type`` False (Advertencias) solo hay temporada.
    """
    selected = selected_season or ALL_SEASONS
    default = current_season() if current_season() in seasons else ALL_SEASONS
    clear = request.GET.copy()
    clear.pop(PAGE_PARAM, None)
    clear[SEASON_PARAM] = default
    season_text = (_("Todas las temporadas") if selected == ALL_SEASONS
                   else _("Temporada %(season)s") % {"season": selected})
    context = {
        **season_filter_context(request, seasons, selected_season),
        "all_seasons": ALL_SEASONS,
        "filters_count": int(selected != default),
        "filter_scope": [season_text],
    }
    if with_type:
        types = match_type_context(request, match_type, by_type=by_type, stats=True)
        context.update(types)
        context["filters_count"] += types["match_type_changed"]
        context["filter_scope"].append(types["selected_match_type_label"] or _("Todos los partidos"))
        clear[MATCH_TYPE_PARAM] = COMPETITIVE
    context["clear_url"] = f"{request.path}?{clear.urlencode()}"
    return context


def _by_type(matches, match_type, prefix=""):
    """Filtra un queryset por el filtro de tipo; ``prefix`` es la ruta hasta Match ('match__')."""
    return matches.filter(**pair_stats.match_type_lookup(match_type, prefix))


def calculate_match_statistics(season, team, match_type=None):
    """
    Enfrentamientos cerrados del club (de la temporada si se indica): (total, ganados,
    empatados, perdidos, % ganados, % empatados, % perdidos). Una eliminatoria empatada a
    puntos cuenta como empate, no como derrota.
    """
    matches = _by_type(Match.objects.filter(club=team.club, draft_mode=False), match_type)
    if season is not None:
        matches = matches.filter(season=season)
    total_matches = matches.count()
    won_local = matches.filter(local=team, result=LOCAL_WIN).count()
    won_visiting = matches.filter(visiting=team, result=VISITING_WIN).count()

    total_won = won_local + won_visiting
    drawn_matches = matches.filter(result=DRAW).count()
    lost_matches = total_matches - total_won - drawn_matches

    def pct(n):
        """``n`` como porcentaje del total, con dos decimales."""
        return round(n / total_matches * 100, 2) if total_matches > 0 else 0

    return (total_matches, total_won, drawn_matches, lost_matches,
            pct(total_won), pct(drawn_matches), pct(lost_matches))


def calculate_tiebreak_stats(season, team, match_type=None):
    """
    Eliminatorias de Reto y Play Off que quedaron 6-6 y decidió el partido 3:
    ``{'total', 'for', 'against', 'for_pct', 'against_pct'}`` según si el equipo ganó o perdió ese
    partido (porcentajes sobre el total, que suman 100).
    """
    matches = _by_type(Match.objects.filter(club=team.club, draft_mode=False, match_type__in=Match.NO_DRAW_TYPES,
                                            result_points="6/6"), match_type)
    if season is not None:
        matches = matches.filter(season=season)
    in_favor = (matches.filter(local=team, result=LOCAL_WIN).count()
                + matches.filter(visiting=team, result=VISITING_WIN).count())
    against = (matches.filter(local=team, result=VISITING_WIN).count()
               + matches.filter(visiting=team, result=LOCAL_WIN).count())
    total = in_favor + against
    for_pct = round(in_favor / total * 100) if total else 0
    return {'total': total, 'for': in_favor, 'against': against,
            'for_pct': for_pct, 'against_pct': 100 - for_pct if total else 0}


def column_chart(club, season, match_type=None):
    """Partidos de 2 y 3 puntos ganados/perdidos por jugador actual (una sola consulta)."""
    players = Player.objects.filter(club=club, in_team=True)
    names = {p.id: p.full_name for p in players}
    dicc = {
        name: {
            'Partidos de 2 puntos ganados': 0,
            'Partidos de 2 puntos perdidos': 0,
            'Partidos de 3 puntos ganados': 0,
            'Partidos de 3 puntos perdidos': 0,
        } for name in names.values()
    }

    games = Game.objects.filter(match__club=club, match__draft_mode=False, draft_mode=False,
                                winner__in=outcomes.WINNERS, n_game__in=[1, 2, 3, 4, 5])
    if season:
        games = games.filter(match__season=season)
    games = _by_type(games, match_type, "match__")
    rows = games.values_list('n_game', 'winner', 'player_1_local', 'player_2_local', 'player_1_visiting', 'player_2_visiting')
    for n_game, winner, l1, l2, v1, v2 in rows:
        kind = '3' if n_game in (1, 2) else '2'
        for pid, side in ((l1, "Local"), (l2, "Local"), (v1, "Visitante"), (v2, "Visitante")):
            if pid in names:
                outcome = 'ganados' if winner == side else 'perdidos'
                dicc[names[pid]][f'Partidos de {kind} puntos {outcome}'] += 1

    return dicc


def format_for_chart(dic):
    """Datos de ``column_chart`` como lista de {'player', 'data'} para el gráfico de columnas."""
    players = []
    for player_name, stats in dic.items():
        players.append({
            'player': player_name,
            'data': [
                stats['Partidos de 2 puntos ganados'],
                stats['Partidos de 2 puntos perdidos'],
                stats['Partidos de 3 puntos ganados'],
                stats['Partidos de 3 puntos perdidos'],
            ]
        })
    return players


ROSTER_ANCHOR = "sec-plantilla"
# Parámetros propios de la tabla de plantilla: no se arrastran al enlace de una ficha.
ROSTER_PARAMS = ("lado", "orden", "pagina")
# Jugadores por página en la tabla de plantilla (``?pagina=``).
ROSTER_PER_PAGE = 15


def roster_context(request, players, log, season, match_type, snp=None):
    """
    Datos de la tabla de plantilla (``includes/roster_table.html``) con las opciones de ``?lado=`` y
    ``?orden=``: filas, enlaces de cada opción (siempre con el resto de filtros y con el ancla
    de la tabla) y el enlace de la ficha de cada jugador. La tabla se pagina de ``ROSTER_PER_PAGE`` en
    ``ROSTER_PER_PAGE`` con ``?pagina=`` (un número fuera de rango lleva a la página válida más cercana);
    cambiar de lado o de orden vuelve a la primera página.
    """
    has_snp = request.club.rules.has_snp
    side, sort = roster_table.parse_options(request.GET, has_snp)
    snp_rows = {r["player"].id: r for r in (snp or {}).get("rows", [])}
    rows = roster_table.roster_rows(players, log, roster_table.signup_by_player(request.club, players, season, match_type, side),
                                    side, sort, snp_rows)

    paginator = Paginator(rows, ROSTER_PER_PAGE)
    page = paginator.get_page(request.GET.get("pagina"))
    rows = list(page.object_list)

    def url(**changes):
        """
        Enlace a esta misma página con ``changes`` sobre los parámetros actuales y el ancla de la tabla.
        Salvo que ``changes`` indique la página, vuelve a la primera.
        """
        params = request.GET.copy()
        if "pagina" not in changes:
            params.pop("pagina", None)
        for key, value in changes.items():
            params[key] = value
        return f"{request.path}?{params.urlencode()}#{ROSTER_ANCHOR}"

    sheet = request.GET.copy()
    for key in ROSTER_PARAMS:
        sheet.pop(key, None)
    for row in rows:
        sheet["player"] = row["player"].public_id
        row["url"] = f"{reverse('player_statistics')}?{sheet.urlencode()}"
    side_labels = {roster_table.SIDE_ALL: _("Todos"), roster_table.SIDE_LOCAL: _("Local"),
                   roster_table.SIDE_VISITING: _("Visitante")}
    return {"roster": {
        "rows": rows, "total": paginator.count, "side": side, "sort": sort, "has_snp": has_snp,
        "sides": [(value, side_labels[value], url(lado=value), value == side) for value in roster_table.SIDES],
        "sort_urls": {key: url(orden=key) for key in roster_table.SORTS},
        "anchor": ROSTER_ANCHOR,
        # Paginación: None si todo cabe en una página.
        "pages": {
            "number": page.number, "total": paginator.num_pages, "count": paginator.count,
            "previous": url(pagina=page.previous_page_number()) if page.has_previous() else None,
            "next": url(pagina=page.next_page_number()) if page.has_next() else None,
        } if paginator.num_pages > 1 else None,
        # Media del equipo y fecha de la última actualización de puntos SNP, sobre la tabla (None sin puntos).
        "snp": {"average": snp["average"], "updated": snp["updated"], "stale": snp["stale"]} if snp and snp["rows"] else None,
    }}


@spaces.consult_view
@club_required
@require_GET
def team_statistics(request):
    """
    Estadísticas del equipo propio: balance de enfrentamientos y juegos, puntos de liga o de cada
    enfrentamiento, sets, récords y mejores jugadores como local, y puntos SNP del equipo.
    Requiere pertenecer al club y solo GET. Filtra por temporada (``?season=``) y tipo de partido.

    Como el resto de pantallas de Estadísticas, es del equipo activo (``?en=`` lo cambia, ``spaces.consult_view``)
    y con varios espacios lleva el selector de competición: los equipos de cada competición no se mezclan
    (lo global de la persona está en «Mis estadísticas»).
    """
    zero = _zero_state(request, _("Estadísticas del equipo"))
    if zero:
        return zero
    seasons = get_total_season(Match.objects.filter(club=request.club))
    team = request.club.own_team
    match_type = stats_match_type(request)
    seasons = sorted(seasons, key=lambda s: int(s.split('-')[0]), reverse=True)
    selected_season = choose_season(request, seasons)
    if selected_season == ALL_SEASONS:
        selected_season = None

    dicc = column_chart(request.club, selected_season, match_type) if request.club.rules.ordered_pairs else {}
    column_chart_data = format_for_chart(dicc)

    if not team:
        return render(request, 'team_statistics.html', {"seasons": seasons, **stats_filter_context(request, seasons, selected_season, match_type)})

    (total_matches, total_won, drawn_matches, lost_matches,
     percentage_won, _percentage_drawn, _percentage_lost) = calculate_match_statistics(selected_season or None, team, match_type)

    tiebreaks = calculate_tiebreak_stats(selected_season or None, team, match_type)

    # Top 5 (jugadores actuales del equipo), respetando la temporada y el tipo de partido elegidos
    squad = list(Player.objects.filter(club=request.club, in_team=True))
    log = pair_stats.club_game_log(request.club, selected_season or None, match_type)

    context = {
        **stats_filter_context(request, seasons, selected_season, match_type, by_type=True),
        'team': team,
        'total_matches': total_matches,
        'won_matches': total_won,
        'drawn_matches': drawn_matches,
        'tiebreaks': tiebreaks,
        'lost_matches': lost_matches,
        'percentage_won': percentage_won,
        "seasons": seasons,
        "selected_season": selected_season,
    }
    context.update(team_extra_context(request.club, selected_season, match_type, log))
    context.update(roster_context(request, squad, log, selected_season, match_type, context['snp']))
    context['attendance'] = attendance_card(request.club, selected_season, match_type, names=request.membership.can_manage)
    context['balance'] = team_card.balance_rows(column_chart_data, squad)
    context.update(team_card_context(request.club, selected_season, match_type, context))

    return render(request, 'team_statistics.html', context)


@login_required
@require_GET
def my_statistics(request):
    """
    «Mis estadísticas»: lo de la persona en todas sus fichas (``spaces.my_players``): las de sus equipos
    actuales y las de equipos en los que ya no está, que no se pierden al cambiar de equipo ni al salir de
    todos. «Todas» junta sus partidos: una fila por ficha y, en los gráficos, una serie por competición
    (varias fichas de la misma competición se suman, que puntúan igual) sin sumar puntos entre
    competiciones; ``?espacio=snp`` (o lapi) lleva a su ficha de jugador actual en esa competición. Con una
    sola ficha actual va directo a ella; con ninguna (y varios equipos) explica cómo enlazarla
    (stats_mine_link.html). Filtra por temporada y tipo de partido. Renderiza stats_mine.html.
    """
    players = spaces.my_players(request)
    if not spaces.my_stats_page(request):
        if players:
            return redirect(f"{reverse('player_statistics')}?en={players[0].club.competition}&player={players[0].public_id}")
        if len(spaces.user_clubs(request)) > 1:
            return render(request, 'stats_mine_link.html')
        return redirect('team_statistics' if request.club else 'no_club')
    wanted = request.GET.get(spaces.SPACE_PARAM)
    chosen = next((p for p in players if not p.is_former and p.club.competition == wanted), None)
    if chosen:
        params = request.GET.copy()
        params.pop(spaces.SPACE_PARAM, None)
        params[spaces.SWITCH_PARAM] = chosen.club.competition
        params['player'] = chosen.public_id
        return redirect(f"{reverse('player_statistics')}?{params.urlencode()}")

    match_type = stats_match_type(request)
    clubs = [p.club for p in players]
    seasons = sorted(get_total_season(Match.objects.filter(club__in=clubs)),
                     key=lambda s: int(s.split('-')[0]), reverse=True)
    selected_season = choose_season(request, seasons)
    if selected_season == ALL_SEASONS:
        selected_season = None

    rows, all_log, logs = [], [], []
    for player in players:
        log = [g for g in build_game_log(player, match_type) if not selected_season or g['season'] == selected_season]
        logs.append(log)
        all_log += log
        summary = summarize(log)
        present, total = calls_by_season(player, match_type)
        if selected_season:
            present, total = {selected_season: present.get(selected_season, 0)}, {selected_season: total.get(selected_season, 0)}
        rows.append({"club": player.club, "player": player, "former": player.is_former, "kind": player.history_kind,
                     "played": summary['played'], "wins": summary['wins'],
                     "losses": summary['losses'], "pct": round(summary['pct']),
                     "calls": signup_summary(present, total)})
    me = summarize(all_log)
    charts = players_charts(players, logs, selected_season, match_type)

    return render(request, 'stats_mine.html', {
        **stats_filter_context(request, seasons, selected_season, match_type),
        **mine_chips(request, players, None),
        **charts,
        **season_line_charts(charts['spaces_chart']),
        'selected_season': selected_season,
        'rows': rows,
        'me': me,
    })


def mine_chips(request, players, active):
    """
    Chips de «Mis estadísticas» (Todas y una por competición con jugador enlazado) para
    ``includes/stats_tabs.html``; ``active``: código de la competición abierta o None para «Todas».
    """
    base = reverse('my_statistics')
    chips = [{"code": spaces.ALL_SPACES, "label": _("Todas"), "url": base, "active": active is None}]
    chips += [{"code": p.club.competition, "label": str(p.club.rules.name), "club": p.club, "name": p.club.rules.name,
               "url": f"{base}?{spaces.SPACE_PARAM}={p.club.competition}", "active": active == p.club.competition}
              for p in players if not getattr(p, "is_former", False)]
    return {"mine_chips": chips}


def players_charts(players, logs, season, match_type):
    """
    Gráficos de «Mis estadísticas · Todas» con cada competición al lado de la otra, nunca sumadas en
    una cifra (los puntos de un partido no valen lo mismo en SNP que en LAPI). ``logs``: partidos de
    cada jugador de ``players`` (build_game_log, ya filtrados por temporada).

    Devuelve ``set_rows`` (cada situación de sets con el % de cada competición), ``set_compare`` (las que tienen casos, para
    la tarjeta de stats_mine.html), ``set_columns`` (primer, segundo y tercer set de cada competición), ``comp_calls`` y
    ``missed_answers`` (qué respondió cuando no estuvo en la convocatoria) y ``spaces_chart``: competiciones, % de victorias como local y como visitante,
    partidos ganados por temporada (sin temporada elegida) y % de convocatorias en las que se apuntó
    por temporada (con una temporada elegida, solo esa: se dibuja con barras).
    """
    # Una serie por competición: las fichas de la misma competición (varios clubes tras un cambio de equipo)
    # se juntan, porque sus partidos puntúan igual.
    groups = {}
    for player, log in zip(players, logs):
        group = groups.setdefault(player.club.competition, {"players": [], "log": []})
        group["players"].append(player)
        group["log"] += log
    comps, sets_by_comp, local, visiting, years, attendance, comp_calls = [], [], [], [], [], [], []
    for code, group in groups.items():
        log, clubs = group["log"], []
        for player in group["players"]:
            if player.club.name not in clubs:
                clubs.append(player.club.name)
        first = group["players"][0].club
        comps.append({"code": code, "name": str(first.rules.name), "club": ", ".join(clubs)})
        sets_by_comp.append(set_stats(log))
        home = [g for g in log if g["local"] and not g.get("neutral")]
        away = [g for g in log if not g["local"] and not g.get("neutral")]
        local.append({"won": sum(g["won"] for g in home), "lost": sum(not g["won"] for g in home)})
        visiting.append({"won": sum(g["won"] for g in away), "lost": sum(not g["won"] for g in away)})
        per_year = {}
        for g in log:
            row = per_year.setdefault(g["season"], {"won": 0, "played": 0})
            row["won"] += g["won"]
            row["played"] += 1
        years.append(per_year if not season else {})
        present, total, aligned = {}, {}, {}
        for player in group["players"]:
            for key, value in aligned_by_season(player, match_type).items():
                aligned[key] = aligned.get(key, 0) + value
            p, t = calls_by_season(player, match_type)
            for key, value in p.items():
                present[key] = present.get(key, 0) + value
            for key, value in t.items():
                total[key] = total.get(key, 0) + value
        missed = [answers_of(player, season, match_type) for player in group["players"]]
        if season:
            present, total, aligned = ({season: d.get(season, 0)} for d in (present, total, aligned))
        attendance.append({s: {"pct": round(present.get(s, 0) / n * 100), "signed": present.get(s, 0), "total": n}
                           for s, n in total.items() if n})
        comp_calls.append({"code": code, "name": str(first.rules.name), "calls": {**signup_summary(present, total), "answers": {key: sum(m[key] for m in missed) for key in missed[0]}},
                           "lineup": lineup_summary(present, aligned)})

    # Las mismas situaciones de set que en Equipo, Jugador y Pareja (data_analyse.comparison.SET_ROWS).
    set_rows = [{
        "key": key, "label": label, "hint": hint,
        "comps": [{"code": c["code"], "name": c["name"],
                   "r": dict(comparison.situation(st, key), key=key, unit=comparison.SET_UNITS[key])}
                  for c, st in zip(comps, sets_by_comp)],
    } for key, label, hint in comparison.SET_ROWS]
    # Las filas sin ningún caso en ninguna competición no se enseñan.
    set_compare = [row for row in set_rows if any(c["r"]["total"] for c in row["comps"])]

    # % de victorias en casa y fuera de cada competición (None sin partidos), para «Local y visitante».
    pct = lambda r: round(100 * r["won"] / (r["won"] + r["lost"])) if r["won"] + r["lost"] else None
    totals = [{"won": a["won"] + b["won"], "lost": a["lost"] + b["lost"], "local": a, "visiting": b,
               "pct_local": pct(a), "pct_visiting": pct(b)}
              for a, b in zip(local, visiting)]

    # Una línea por competición con su balance en casa y fuera, para el texto bajo la gráfica.
    venue_notes = [{"code": c["code"], "name": c["name"], "local": a, "visiting": b,
                    "home": {**a, "pct": pct(a)}, "away": {**b, "pct": pct(b)}}
                   for c, a, b in zip(comps, local, visiting) if a["won"] + a["lost"] + b["won"] + b["lost"]]

    by_start = lambda s: int(s.split('-')[0])
    labels = sorted({y for per in years for y in per}, key=by_start)
    att_labels = sorted({s for per in attendance for s in per}, key=by_start)
    return {
        "set_rows": set_rows,
        "comp_calls": comp_calls,
        "missed_answers": {key: sum(c["calls"]["answers"][key] for c in comp_calls) for key in ("yes", "maybe", "no", "none")},
        "set_compare": set_compare,
        "set_columns": [{**c, "rows": by_set(g["log"])} for c, g in zip(comps, groups.values())],
        "sets_played": any(st["played"] for st in sets_by_comp),
        "venue_notes": venue_notes,
        "has_local": any(r["won"] or r["lost"] for r in local),
        "has_visiting": any(r["won"] or r["lost"] for r in visiting),
        "spaces_chart": {
            "comps": comps,
            "local": local,
            "visiting": visiting,
            "totals": totals,
            # % de victorias por temporada y competición (None si no jugó), con los partidos que lo respaldan.
            "years": {
                "labels": labels,
                "pct": [[round(100 * per[y]["won"] / per[y]["played"]) if y in per else None for y in labels] for per in years],
                "played": [[per[y]["played"] if y in per else 0 for y in labels] for per in years],
                "won": [[per[y]["won"] if y in per else 0 for y in labels] for per in years],
            },
            # % de convocatorias a las que se apuntó, por temporada y competición, con las cifras (apuntadas y totales)
            # que salen en el tooltip del gráfico.
            "attendance": {
                "labels": att_labels,
                "series": [[per[s]["pct"] if s in per else None for s in att_labels] for per in attendance],
                "signed": [[per[s]["signed"] if s in per else None for s in att_labels] for per in attendance],
                "total": [[per[s]["total"] if s in per else None for s in att_labels] for per in attendance],
            },
            "currentSeason": current_season(),
        },
    }


def season_line_charts(chart):
    """
    Los dos gráficos de líneas de «Yo» (``comparison.season_lines``) a partir del ``spaces_chart`` de ``players_charts``:
    ``years_chart`` (% de victorias, con ganados y perdidos) y ``calls_chart`` (% de convocatorias, con apuntadas y totales).
    """
    comps, years, calls = chart["comps"], chart["years"], chart["attendance"]
    balance = [[{"won": w, "lost": p - w, "played": p} for w, p in zip(won, played)]
               for won, played in zip(years["won"], years["played"])]
    signed = [[{"signed": s, "total": t} for s, t in zip(a, b)] for a, b in zip(calls["signed"], calls["total"])]
    return {"years_chart": comparison.season_lines(years["labels"], comps, years["pct"], balance),
            "calls_chart": comparison.season_lines(calls["labels"], comps, calls["series"], signed)}


def team_card_context(club, season, match_type, context):
    """
    Datos de las tarjetas de «Equipo» del diseño: puntos de liga o de cada enfrentamiento, plantilla y
    fases finales, no presentados y lesiones, filas de sets con su texto, y tarjetas y puntos SNP del equipo.
    ``context`` es lo ya calculado (sets, ranking SNP).
    """
    sets = context['set_stats']
    extra = {
        'team_form': team_card.form_and_streak(club, season, match_type),
        'league': team_card.league_summary(club, season or current_season()),
        'league_season': season or current_season(),
        'points_card': team_card.points_series(club, season, match_type),
        'finals': team_card.finals_roster(club, current_season()) if season in (None, current_season()) else None,
        'walkovers': team_card.walkovers(club, season, match_type),
        'set_rows': comparison.set_situation_rows(sets),
        'venue': team_card.venue_matches(club, season, match_type),
    }
    return extra


def team_extra_context(club, season, match_type, log):
    """
    Tarjetas de la página de equipo que salen del log de partidos: balance por número de
    partido, sets, récords y ranking SNP de la plantilla (de la temporada elegida o la actual).
    """
    numbers = by_game_number(log)
    snp = records.snp_ranking(club, season or current_season())
    return {
        'game_numbers': numbers,
        'game_share': game_share(numbers, key='wins'),
        'set_columns': by_set(log),
        'game_top': most_played(numbers),
        'set_stats': set_stats(log),
        'records': records.team_records(club, season, match_type, log),
        'snp': snp,
    }


# ---------------------------------------------------------------
# ESTADÍSTICAS JUGADORES
# ---------------------------------------------------------------

# Orden cronológico de los partidos del jugador (por fecha, como pairs.club_game_log).
# De esto dependen las rachas.
ORDER = ('match__start_date', 'match_id', 'n_game')

# Peso del "punto de partida" neutro (50 %) en la afinidad, medido en puntos en juego.
PRIOR_POINTS = 6


def degree_of_affinity(player, match_type=None, season=None):
    """
    Afinidad (0-100) con cada compañero con el que ha jugado en pareja.
    % de puntos ganados en pareja (cada partido pesa game.score), suavizado
    hacia el 50 % cuando hay pocos partidos.
    Incluye a los compañeros que ya no están en el equipo (in_team=False) y a los
    eliminados (por el nombre guardado en el partido); 'in_team' los distingue.
    Con ``season`` solo cuenta los partidos de esa temporada.
    Devuelve: [{'name', 'public_id' (None si ya no existe), 'affinity', 'games', 'wins', 'losses', 'in_team'}, ...] de mayor a menor.
    """
    games = Game.objects.filter(
        Q(player_1_local=player) | Q(player_2_local=player) |
        Q(player_1_visiting=player) | Q(player_2_visiting=player),
        draft_mode=False,
        match__draft_mode=False,
        winner__in=outcomes.WINNERS,
    )
    if season:
        games = games.filter(match__season=season)
    games = _by_type(games, match_type, "match__")

    people = {p.id: p for p in Player.objects.filter(club=player.club).exclude(id=player.id)}
    acc = {}

    for g in games:
        if player.id in (g.player_1_local_id, g.player_2_local_id):
            side, slots = 'Local', ('player_1_local', 'player_2_local')
        else:
            side, slots = 'Visitante', ('player_1_visiting', 'player_2_visiting')

        partner_slot = slots[1] if getattr(g, slots[0] + '_id') == player.id else slots[0]
        partner_id = getattr(g, partner_slot + '_id')
        if partner_id in people:
            partner = people[partner_id]
            key, name, in_team, public_id = partner_id, partner.full_name, partner.in_team, partner.public_id
        elif partner_id is None and g.removed_player_names.get(partner_slot):
            # Jugador eliminado: se agrupa por el nombre guardado en el partido
            name = proper_name(g.removed_player_names[partner_slot])
            key, in_team, public_id = ('removed', name), False, None
        else:
            continue

        won = g.winner == side
        weight = g.score or 1
        a = acc.setdefault(key, {'name': name, 'public_id': public_id, 'in_team': in_team, 'games': 0, 'wins': 0, 'stake': 0, 'won_pts': 0})
        a['games'] += 1
        a['wins'] += won
        a['stake'] += weight
        a['won_pts'] += weight if won else 0

    results = []
    for a in acc.values():
        rate = (a['won_pts'] + PRIOR_POINTS * 0.5) / (a['stake'] + PRIOR_POINTS)
        results.append({
            'name': a['name'],
            'public_id': a['public_id'],
            'affinity': round(rate * 100),
            'games': a['games'],
            'wins': a['wins'],
            'losses': a['games'] - a['wins'],
            'in_team': a['in_team'],
        })

    results.sort(key=lambda r: (r['affinity'], r['games']), reverse=True)
    return results


def build_game_log(player, match_type=None):
    """
    Una sola consulta (+1 prefetch): lista cronológica de los partidos (Game) del jugador.
    Cada elemento: {'season', 'match_id', 'n_game', 'local', 'won', 'points', 'sets_won', 'sets_lost', 'sets'}
    'sets_*' son los "juegos" que suma el jugador y su rival dentro del partido; 'sets', los
    sets jugados desde su lado (ver data_analyse.sets).
    """
    games = (
        Game.objects
        .filter(
            Q(player_1_local=player) | Q(player_2_local=player) |
            Q(player_1_visiting=player) | Q(player_2_visiting=player),
            draft_mode=False,
            match__draft_mode=False,
        )
        .select_related('match')
        .prefetch_related('results')
        .order_by(*ORDER)
    )
    games = _by_type(games, match_type, "match__")

    log = []
    for g in games:
        if g.winner not in outcomes.WINNERS:
            continue  # partido sin cerrar
        is_local = player.id in (g.player_1_local_id, g.player_2_local_id)
        won = (g.winner == outcomes.WINNER_LOCAL) == is_local

        sets_won = sets_lost = 0
        for r in g.results.all():
            loc = sum(filter(None, [r.set1_local, r.set2_local, r.set3_local]))
            vis = sum(filter(None, [r.set1_visiting, r.set2_visiting, r.set3_visiting]))
            mine, theirs = (loc, vis) if is_local else (vis, loc)
            sets_won += mine
            sets_lost += theirs

        log.append({
            'season': g.match.season,
            'match_id': g.match_id,
            'n_game': g.n_game,
            'local': is_local,
            'neutral': g.match.neutral_venue,
            'won': won,
            'points': g.score if won else 0,
            'possible': g.score,
            'sets_won': sets_won,
            'sets_lost': sets_lost,
            'sets': own_sets(next(iter(g.results.all()), None), is_local, played_only=True),
            'filled': filled_of(next(iter(g.results.all()), None)),
        })
    return log


def _sets_text(game, is_local):
    """Sets desde el punto de vista del club ("6-3 4-6 10-8"). Usa game.results prefetched."""
    result = next(iter(game.results.all()), None)
    if not result:
        return ""
    return " ".join(
        f"{loc}-{vis}" if is_local else f"{vis}-{loc}"
        for loc, vis in result.sets() if loc is not None and vis is not None
    )


# Partidos que enseña «Forma reciente» en las fichas de jugador y de pareja.
FORM_GAMES = 10


def form_columns(games):
    """Últimos ``FORM_GAMES`` partidos de ``season_games`` o ``pair_last_games`` para «Forma reciente», del más antiguo al más reciente."""
    return games[:FORM_GAMES][::-1]


def season_games(player, season, match_type=None):
    """
    Partidos (Game) cerrados del jugador en una temporada (``season`` None = todas), del más reciente al más antiguo.
    Solo partidos de enfrentamientos de su club: los enlaces llevan a call_for_match,
    que también exige que el enfrentamiento sea del club activo.
    Cada elemento: {'match_id', 'match_public_id', 'n_game', 'date', 'rival', 'local', 'partner', 'sets', 'won', 'points'}
    """
    games = (
        Game.objects
        .filter(
            Q(player_1_local=player) | Q(player_2_local=player) |
            Q(player_1_visiting=player) | Q(player_2_visiting=player),
            draft_mode=False,
            match__draft_mode=False,
            winner__in=outcomes.WINNERS,
            match__club=player.club,
        )
        .select_related('match__local', 'match__visiting',
                        'player_1_local', 'player_2_local', 'player_1_visiting', 'player_2_visiting')
        .prefetch_related('results')
        .order_by('-match__start_date', '-match_id', 'n_game')
    )
    if season:
        games = games.filter(match__season=season)
    games = _by_type(games, match_type, "match__")

    rows = []
    for g in games:
        is_local = player.id in (g.player_1_local_id, g.player_2_local_id)
        pair = (g.player_1_local, g.player_2_local) if is_local else (g.player_1_visiting, g.player_2_visiting)
        partner = next((p for p in pair if p and p.id != player.id), None)
        won = (g.winner == outcomes.WINNER_LOCAL) == is_local

        rows.append({
            'match_id': g.match_id,
            'match_public_id': g.match.public_id,
            'n_game': g.n_game,
            'date': g.match.start_date,
            'rival': g.match.visiting_name if is_local else g.match.local_name,
            'local': is_local,
            'neutral': g.match.neutral_venue,
            'partner': partner,
            'sets': _sets_text(g, is_local),
            'type_label': g.match.type_label,
            'round': g.match.round_number,
            'won': won,
            'points': g.score if won else 0,
            'possible': g.score,
        })
    return rows


def calls_by_season(player, match_type=None):
    """
    Convocatorias por temporada: ({temporada: a las que se apuntó}, {temporada: total}). Solo cuentan
    las de su temporada de incorporación en adelante (``Player.joined_season``) y hasta el día en que dejó
    el equipo (``Player.left_on``): antes y después no estaba en el equipo.
    """
    base = _by_type(Call.objects.filter(match__club=player.club, match__draft_mode=False, draft_mode=False,
                                        match__no_show=""), match_type, "match__")
    if player.left_on:
        base = base.filter(match__start_date__lte=player.left_on)
    total = dict(base.order_by().values_list('match__season').annotate(n=Count('id', distinct=True)))
    present = dict(
        base.filter(players__id=player.id)
        .order_by().values_list('match__season').annotate(n=Count('id', distinct=True))
    )
    keep = lambda d: {k: v for k, v in d.items() if joined_by(player.joined_season, k)}
    return keep(present), keep(total)


def aligned_by_season(player, match_type=None):
    """
    {temporada: convocatorias cerradas a las que se apuntó y en las que además jugó algún
    partido}. Junto con calls_by_season da el "apuntado y alineado".
    """
    signed = _by_type(
        Call.objects.filter(match__club=player.club, match__draft_mode=False, draft_mode=False, match__no_show="",
                            players__id=player.id), match_type, "match__"
    )
    if player.left_on:
        signed = signed.filter(match__start_date__lte=player.left_on)
    signed = signed.values_list('match_id', 'match__season')
    seasons = dict(signed)
    played = set(
        Game.objects.filter(
            Q(player_1_local=player) | Q(player_2_local=player) |
            Q(player_1_visiting=player) | Q(player_2_visiting=player),
            match_id__in=list(seasons),
        ).values_list('match_id', flat=True)
    )
    result = {}
    for match_id in played:
        if joined_by(player.joined_season, seasons[match_id]):
            result[seasons[match_id]] = result.get(seasons[match_id], 0) + 1
    return result


def lineup_summary(calls_present, aligned):
    """Totales de "apuntado y alineado": {'signed', 'aligned', 'benched', 'pct'} (pct None sin convocatorias)."""
    signed = sum(calls_present.values())
    played = sum(aligned.values())
    return {
        'signed': signed,
        'aligned': played,
        'benched': signed - played,
        'pct': round(played / signed * 100) if signed else None,
    }


def signup_summary(calls_present, calls_total):
    """Totales de convocatorias cerradas: {'total', 'signed', 'missed', 'pct'} (pct None sin convocatorias)."""
    total = sum(calls_total.values())
    signed = sum(calls_present.values())
    return {
        'total': total,
        'signed': signed,
        'missed': total - signed,
        'pct': round(signed / total * 100) if total else None,
    }


def _pct(wins, total):
    """Porcentaje con un decimal; 0 si no hay partidos."""
    return round(wins / total * 100, 1) if total else 0


def _longest_run(results, target):
    """Racha más larga de resultados iguales a ``target`` (True: victorias, False: derrotas)."""
    best = run = 0
    for r in results:
        run = run + 1 if r == target else 0
        best = max(best, run)
    return best


def _current_run(results):
    """Devuelve ('V', 4) o ('D', 2). Sin partidos: (None, 0)."""
    if not results:
        return None, 0
    last, n = results[-1], 0
    for r in reversed(results):
        if r != last:
            break
        n += 1
    return ('V' if last else 'D'), n


def summarize(log):
    """Todas las métricas a partir de un log (global o de una temporada)."""
    results = [g['won'] for g in log]
    local_games = [g for g in log if g['local'] and not g.get('neutral')]
    visiting_games = [g for g in log if not g['local'] and not g.get('neutral')]
    local = [g['won'] for g in local_games]
    visiting = [g['won'] for g in visiting_games]

    total, wins = len(results), sum(results)
    streak_type, streak_len = _current_run(results)

    local_sets_won = sum(g['sets_won'] for g in local_games)
    local_sets_lost = sum(g['sets_lost'] for g in local_games)
    visiting_sets_won = sum(g['sets_won'] for g in visiting_games)
    visiting_sets_lost = sum(g['sets_lost'] for g in visiting_games)

    return {
        'played': total,
        'wins': wins,
        'losses': total - wins,
        'pct': _pct(wins, total),
        'points': sum(g['points'] for g in log),
        'points_possible': sum(g.get('possible', 0) for g in log),

        'local_played': len(local),
        'local_wins': sum(local),
        'local_losses': len(local) - sum(local),
        'local_pct': _pct(sum(local), len(local)),
        'local_sets_won': local_sets_won,
        'local_sets_lost': local_sets_lost,
        'local_sets_total': local_sets_won + local_sets_lost,

        'visiting_played': len(visiting),
        'visiting_wins': sum(visiting),
        'visiting_losses': len(visiting) - sum(visiting),
        'visiting_pct': _pct(sum(visiting), len(visiting)),
        'visiting_sets_won': visiting_sets_won,
        'visiting_sets_lost': visiting_sets_lost,
        'visiting_sets_total': visiting_sets_won + visiting_sets_lost,

        'streak_type': streak_type,
        'streak_len': streak_len,
        'best_win_streak': _longest_run(results, True),
        'worst_loss_streak': _longest_run(results, False),
        'best_local_streak': _longest_run(local, True),
        'best_visiting_streak': _longest_run(visiting, True),

        # últimos 5, el más reciente a la derecha
        'form': results[-5:],
    }


def summarize_by_season(log, calls_present, calls_total):
    """Temporadas (ascendente) con métricas, convocatorias y variación de % vs. la anterior."""
    by_season = {}
    for g in log:
        by_season.setdefault(g['season'], []).append(g)

    rows, previous = [], None  # previous: (% , partidos) de la temporada anterior
    for season in sorted(by_season, key=lambda s: int(s.split('-')[0])):
        games = by_season[season]
        wins = sum(g['won'] for g in games)
        pct = _pct(wins, len(games))
        rows.append({
            'season': season,
            'played': len(games),
            'wins': wins,
            'losses': len(games) - wins,
            'pct': pct,
            'points': sum(g['points'] for g in games),
            'calls_present': calls_present.get(season, 0),
            'calls_total': calls_total.get(season, 0),
            # El cambio de % solo cuenta si las dos temporadas tienen muestra (comparison.MIN_TREND_GAMES).
            'delta': (round(pct - previous[0], 1) if previous and comparison.is_reliable(previous[1])
                      and comparison.is_reliable(len(games)) else None),
            'reliable': comparison.is_reliable(len(games)),
        })
        previous = (pct, len(games))
    return rows


@spaces.consult_view
@club_required
@require_GET
def statistics_per_player(request):
    """
    Estadísticas de un jugador del club (``?player=``): balance, rachas, evolución por
    temporada, afinidad con sus compañeros, puntos SNP y, con ``?season=``, el resumen, la afinidad
    y el detalle de esa temporada (combinable con ``?match_type=``). Sin jugador muestra solo el selector. Requiere pertenecer al club y solo GET.
    Quien es jugador en todos sus equipos (``spaces.plays_only``) no ve la pestaña «Resumen» de la
    ficha (la de Plantilla).
    """
    return _player_page(request, request.GET.get('player'))


@login_required
@require_GET
def my_history_player(request, player_id):
    """
    Ficha de solo lectura de una ficha propia de un equipo anterior (``spaces.my_players``): la misma de
    Estadísticas › Jugador, pero sin el selector de jugadores, sin acciones ni enlaces a otros jugadores (ya no son de
    tu equipo). Una ficha que no es tuya, o que sigue siendo la actual de un equipo activo, no se abre aquí (404 o redirige a
    la ficha de siempre). ``spaces.history_request`` deja en la petición el club de la ficha y un papel de solo lectura.
    """
    player = next((p for p in spaces.my_players(request) if p.public_id == player_id), None)
    if player is None:
        raise Http404("Ficha no encontrada")
    if not player.is_former:
        return redirect(f"{reverse('player_statistics')}?{urlencode({spaces.SWITCH_PARAM: player.club.competition, 'player': player.public_id})}")
    spaces.history_request(request, player.club)
    return _player_page(request, player.public_id, history=True)


def _player_page(request, player_id, history=False):
    """
    Cuerpo de la ficha de jugador (``?player=``) para una petición con ``request.club`` y ``request.membership``
    ya fijados: el equipo activo en ``statistics_per_player`` o, con ``history``, el club de una ficha anterior
    (``my_history_player``), que añade ``history_view`` al contexto para ocultar lo que no es de solo lectura.
    """
    # Con un jugador elegido se sigue viendo su historial de puntos SNP aunque no haya enfrentamientos cerrados.
    zero = None if player_id else _zero_state(request, _("Estadísticas de jugadores"))
    if zero:
        return zero
    players = Player.objects.none() if history else Player.objects.filter(club=request.club, in_team=True).order_by('name', 'last_name')
    match_type = stats_match_type(request)

    if not player_id:
        # Sin jugador elegido, la entrada es la tabla de plantilla: cada fila lleva a su ficha.
        seasons = sorted(get_total_season(Match.objects.filter(club=request.club)),
                         key=lambda s: int(s.split('-')[0]), reverse=True)
        selected_season = choose_season(request, seasons)
        if selected_season == ALL_SEASONS:
            selected_season = None
        log = pair_stats.club_game_log(request.club, selected_season, match_type)
        snp = records.snp_ranking(request.club, selected_season or current_season()) if request.club.rules.has_snp else None
        return render(request, 'player_statistics.html', {
            'players': players, 'selected_season': selected_season,
            **stats_filter_context(request, seasons, selected_season, match_type, by_type=True),
            **roster_context(request, list(players), log, selected_season, match_type, snp),
        })

    # Solo jugadores del club activo: los de otros clubes dan 404
    player = get_object_or_404(Player, public_id=player_id, club=request.club)

    # Chips de temporada: todas las del club
    all_seasons = sorted(get_total_season(Match.objects.filter(club=request.club)),
                         key=lambda s: int(s.split('-')[0]), reverse=True)
    log = build_game_log(player, match_type)
    # Sin las temporadas anteriores a su incorporación (salvo que haya jugado en ellas)
    played_seasons = {g['season'] for g in build_game_log(player)}
    all_seasons = [s for s in all_seasons if joined_by(player.joined_season, s) or s in played_seasons]
    selected_season = choose_season(request, all_seasons)
    if selected_season == ALL_SEASONS:
        selected_season = None

    # Resumen y afinidad siguen la temporada elegida; la evolución por temporadas usa siempre el registro completo.
    season_log = [g for g in log if g['season'] == selected_season] if selected_season else log
    summary = summarize(season_log)
    player_numbers = by_game_number(season_log)
    calls_present, calls_total = calls_by_season(player, match_type)
    rows = summarize_by_season(log, calls_present, calls_total)
    aligned = aligned_by_season(player, match_type)
    for r in rows:
        r['aligned'] = aligned.get(r['season'], 0)
    only = (lambda d: {k: v for k, v in d.items() if k == selected_season}) if selected_season else (lambda d: d)
    lineup_rate = lineup_summary(only(calls_present), only(aligned))
    signup_rate = signup_summary(only(calls_present), only(calls_total))

    # Detalle de la temporada elegida
    detail = None
    if selected_season:
        detail = summarize(season_log)
        present = calls_present.get(selected_season, 0)
        total = calls_total.get(selected_season, 0)
        detail.update({
            'calls_present': present,
            'calls_total': total,
            'calls_absent': total - present,
            'aligned': aligned.get(selected_season, 0),
        })

    clutch = set_stats(season_log)
    affinity = degree_of_affinity(player, match_type, selected_season)
    snp_updated = player.snp_history.order_by('-date').values_list('date', flat=True).first()
    curve = None
    if player.club.rules.has_snp:
        club_log = pair_stats.club_game_log(player.club, selected_season, match_type)
        curve = snp_curve(player, selected_season, [g for g in club_log if player.id in g['pair']])
    games = season_games(player, selected_season, match_type)
    is_me = bool(request.user.id in (player.user_id, player.past_user_id))
    # Lo que respondió a las convocatorias en las que no está solo lo ven él y quien gestiona el equipo.
    if is_me or request.membership.can_manage:
        signup_rate['answers'] = answers_of(player, selected_season, match_type)
    context = {
        'hero': {
            'role': player_card.role_label(player),
            'partner': player_card.usual_partner(affinity),
            'snp_score': player.snp_score,
            'snp_rank': player_card.snp_rank(player),
            'snp_updated': snp_updated,
            'snp_stale': records.snp_is_stale(snp_updated),
            'is_me': is_me,
            # Advertencias: solo las ve quien gestiona el equipo.
            'warnings': player.penalties.count() if request.membership.can_manage else 0,
        },
        'league': player_card.league_rounds(player, selected_season),
        # La elegibilidad para fases finales es de la temporada en curso, como en la tarjeta del equipo (``finals_roster``).
        'finals_eligibility': player_card.league_rounds(player, current_season()),
        'snp_curve': curve,
        **stats_filter_context(request, all_seasons, selected_season, match_type, by_type=True),
        'players': players,
        'history_view': history,
        # Inicio de los enlaces a otra temporada de esta misma ficha (se le añade ``&season=…``).
        'sheet_base': (f"{reverse('my_history_player', args=[player.public_id])}?ficha=1" if history
                       else f"{reverse('player_statistics')}?player={player.public_id}"),
        'selected_player': player.public_id,
        'player': player,
        'seasons': all_seasons,
        'selected_season': selected_season,
        's': summary,
        'd': detail,
        'games': games,
        'form_games': form_columns(games),
        'seasons_desc': list(reversed(rows)),
        'season_chart': comparison.season_chart(rows),
        # enteros para anchos de barra (evita comas decimales en style="")
        'pct_w': round(summary['pct']),
        'local_pct_w': round(summary['local_pct']),
        'visiting_pct_w': round(summary['visiting_pct']),
        'chart_affinity': affinity,
        'min_trend_games': comparison.MIN_TREND_GAMES,
        'lineup_rate': lineup_rate,
        'signup_rate': signup_rate,
        'game_numbers': player_numbers,
        'game_top': most_played(player_numbers),
        'game_share': game_share(player_numbers),
        'set_columns': by_set(season_log),
        'clutch': clutch,
        'clutch_rows': comparison.set_situation_rows(clutch),
        'venue': comparison.venue_split(
            {'won': summary['local_wins'], 'lost': summary['local_losses']},
            {'won': summary['visiting_wins'], 'lost': summary['visiting_losses']}, 'games'),
        'partners': comparison.partner_rows(affinity),
    }
    # «Frente a la plantilla»: con los mismos filtros que el resto de la ficha; no en fichas de equipos anteriores.
    if not history:
        context['squad_compare'] = _squad_compare(request, player, players, selected_season, match_type, is_me)
    # Su propio jugador, con jugador en varias competiciones: es «Mis estadísticas» de esta competición.
    if is_me and not history:
        mine = spaces.my_players(request)
        if spaces.my_stats_page(request):
            context.update(mine_chips(request, mine, request.club.competition))
    return render(request, 'player_statistics.html', context)


def _squad_compare(request, player, squad, season, match_type, is_me):
    """
    Datos de la tarjeta «Frente a la plantilla» (``squad_compare.compare_to_squad``) para ``player`` con la temporada
    y el tipo elegidos, o None si no hay con quién compararlo. ``legend`` es el nombre que lleva su marca en la barra.
    """
    squad = list(squad)
    club = request.club
    log = pair_stats.club_game_log(club, season, match_type)
    signup = roster_table.signup_by_player(club, squad, season, match_type)
    snp = None
    if club.rules.has_snp:
        snp = {r["player"].id: r for r in records.snp_ranking(club, season or current_season())["rows"]}
    league = squad_compare.league_played(club, season, squad) if club.rules.league_type and not club.rules.has_snp else None
    result = squad_compare.compare_to_squad(player, squad, log, signup, snp, league)
    if result:
        result["legend"] = _("Yo") if is_me else player.name
    return result


# ---------------------------------------------------------------
# ESTADÍSTICAS POR PAREJAS
# ---------------------------------------------------------------

@spaces.consult_view
@club_required
@require_GET
def statistics_per_pair(request):
    """
    Estadísticas por parejas: mejores y peores parejas del club y, con ``?p1=`` y ``?p2=``,
    el detalle de esa pareja y sus últimos partidos. Filtra por temporada (``?season=``) y tipo de
    partido. Un jugador de otro club da 404. Requiere pertenecer al club y solo GET.
    """
    # Con una pareja elegida (?p1=&p2=) se sigue validando que sean del club (404 si no).
    zero = None if request.GET.get('p1') or request.GET.get('p2') else _zero_state(request, _("Estadísticas por parejas"))
    if zero:
        return zero
    club_players = list(Player.objects.filter(club=request.club).order_by('name', 'last_name'))
    by_public_id = {p.public_id: p for p in club_players}
    match_type = stats_match_type(request)
    seasons = sorted(get_total_season(Match.objects.filter(club=request.club)),
                     key=lambda s: int(s.split('-')[0]), reverse=True)
    selected_season = choose_season(request, seasons)
    if selected_season == ALL_SEASONS:
        selected_season = None
    log = pair_stats.club_game_log(request.club, selected_season, match_type)

    p1_id, p2_id = request.GET.get('p1', ''), request.GET.get('p2', '')
    context = {
        **stats_filter_context(request, seasons, selected_season, match_type),
        'selected_season': selected_season,
        'players': club_players,
        'selected_p1': p1_id or None,
        'selected_p2': p2_id or None,
    }

    if context['selected_p1'] and context['selected_p2']:
        # Solo jugadores del club activo: los de otros clubes dan 404
        p1, p2 = by_public_id.get(context['selected_p1']), by_public_id.get(context['selected_p2'])
        if p1 is None or p2 is None:
            raise Http404("Jugador no encontrado")
        if p1 == p2:
            context['error'] = _("Elige dos jugadores distintos.")
        else:
            summary = pair_stats.pair_summary(log, p1.id, p2.id)
            pair_log = [g for g in log if g['pair'] == pair_stats.pair_key(p1.id, p2.id)]
            pair_sets = set_stats(pair_log)
            recent = pair_last_games(request.club, p1, p2, n=FORM_GAMES, match_type=match_type, season=selected_season)
            numbers = Counter(g['n_game'] for g in pair_log)
            context.update({
                # Con un solo partido juntos la ficha es solo el resumen y el partido (comparison.MIN_PAIR_SHEET_GAMES).
                'compact': summary['played'] < comparison.MIN_PAIR_SHEET_GAMES,
                'min_trend_games': comparison.MIN_TREND_GAMES,
                'usual_number': numbers.most_common(1)[0][0] if numbers else None,
                'set_rows': comparison.set_situation_rows(pair_sets),
                'venue': comparison.venue_split(
                    {'won': summary['local_wins'], 'lost': summary['local_losses']},
                    {'won': summary['visiting_wins'], 'lost': summary['visiting_losses']}, 'games'),
                'p1': p1,
                'p2': p2,
                's': summary,
                'last_games': recent[:PAIR_LAST_GAMES],
                'form_games': form_columns(recent),
                # Con una temporada elegida, «Detalle por temporada» lista todos los partidos de la pareja en ella.
                'season_games': (pair_last_games(request.club, p1, p2, n=None, match_type=match_type, season=selected_season)
                                 if selected_season else None),
                'pair_sets': pair_sets,
                'set_columns': by_set(pair_log),
                'pct_w': round(summary['pct']),
                'local_pct_w': round(summary['local_pct']),
                'visiting_pct_w': round(summary['visiting_pct']),
                'season_chart': comparison.season_chart(summary['seasons']),
            })
    else:
        context.update(pair_list_context(request, pair_stats.all_pairs(log, club_players)))
        # El mapa enseña qué parejas faltan por probar: es una herramienta de quien hace la alineación.
        if request.membership.can_manage:
            context['pair_map'] = pair_stats.pair_map(log, [p for p in club_players if p.in_team])

    return render(request, 'pair_statistics.html', context)


PAIRS_PER_PAGE = 15


def pair_list_context(request, pairs):
    """
    Lista de todas las parejas que han jugado juntas (entrada de Parejas sin pareja elegida): se ordena con
    ``?orden=`` (partidos, mejor %, peor % o nombre), se busca con ``?q=`` y se pagina de 15 en 15. Devuelve
    ``pair_rows`` (página), ``pair_sort_links``, ``pair_search``, ``pair_total`` y ``pair_page_extra``.
    """
    sort = request.GET.get('orden')
    sort = sort if sort in comparison.PAIR_SORTS else comparison.PAIR_SORT_PLAYED
    search = (request.GET.get('q') or '').strip()
    rows = comparison.sort_pairs(pairs, sort, search)
    keep = request.GET.copy()
    keep.pop(PAGE_PARAM, None)
    links = []
    for value, label in ((comparison.PAIR_SORT_PLAYED, _("Más partidos")), (comparison.PAIR_SORT_BEST, _("Mejor %")),
                         (comparison.PAIR_SORT_WORST, _("Peor %")), (comparison.PAIR_SORT_NAME, _("Nombre"))):
        params = keep.copy()
        params['orden'] = value
        links.append({'label': label, 'url': f"{request.path}?{params.urlencode()}", 'active': value == sort})
    return {
        'pair_rows': Paginator(rows, PAIRS_PER_PAGE).get_page(request.GET.get(PAGE_PARAM)),
        'pair_sort_links': links,
        'pair_search': search,
        'pair_total': len(rows),
        'pair_has_any': bool(pairs),
        'pair_page_extra': ("&" + keep.urlencode()) if keep else "",
        'pair_keep_fields': [(k, v) for k, v in keep.items() if k in ('season', 'orden', MATCH_TYPE_PARAM)],
    }


PAIR_LAST_GAMES = 5


def pair_last_games(club, p1, p2, n=PAIR_LAST_GAMES, match_type=None, season=None):
    """
    Últimos `n` partidos (Game) cerrados de la pareja en el club (de una temporada si se indica), del más reciente al más antiguo.
    Cada elemento: {'match_id', 'match_public_id', 'n_game', 'date', 'season', 'rival', 'local', 'sets', 'type_label', 'round', 'won', 'points'}
    """
    together = (
        Q(player_1_local=p1, player_2_local=p2) | Q(player_1_local=p2, player_2_local=p1) |
        Q(player_1_visiting=p1, player_2_visiting=p2) | Q(player_1_visiting=p2, player_2_visiting=p1)
    )
    games = (
        Game.objects
        .filter(together, draft_mode=False, match__draft_mode=False, winner__in=outcomes.WINNERS, match__club=club,
                **pair_stats.match_type_lookup(match_type, prefix='match__'))
        .select_related('match__local', 'match__visiting', 'match__club')
        .prefetch_related('results')
        .order_by('-match__start_date', '-match_id', '-n_game')
    )
    if season:
        games = games.filter(match__season=season)
    games = games[:n] if n else games
    rows = []
    for g in games:
        is_local = p1.id in (g.player_1_local_id, g.player_2_local_id)
        won = (g.winner == outcomes.WINNER_LOCAL) == is_local
        rows.append({
            'match_id': g.match_id,
            'match_public_id': g.match.public_id,
            'n_game': g.n_game,
            'date': g.match.start_date,
            'season': g.match.season,
            'rival': g.match.visiting_name if is_local else g.match.local_name,
            'local': is_local,
            'neutral': g.match.neutral_venue,
            'sets': _sets_text(g, is_local),
            'type_label': g.match.type_label,
            'round': g.match.round_number,
            'won': won,
            'points': (g.score or 0) if won else 0,
        })
    return rows


# ---------------------------------------------------------------
# ADVERTENCIAS (solo capitanes)
# ---------------------------------------------------------------



@spaces.managed_consult_view
@club_manager_required
@require_GET
def warnings_statistics(request):
    """
    Advertencias del club por jugador y su ranking. Solo capitán y gestores, y solo de los equipos que
    gestionan (``spaces.managed_consult_view``: con rol mixto se abre el equipo que gestiona y el
    selector de competición solo ofrece esos). Solo GET. Sin
    ``?season=`` muestra la temporada actual; ``?season=all``, todas.
    """
    penalties = (
        Penalty.objects
        .filter(player__club=request.club, call__match__club=request.club)
        .select_related('player', 'call__match__local', 'call__match__visiting')
        .order_by('-call__match__start_date', '-id')
    )

    seasons = set(penalties.values_list('call__match__season', flat=True)) | {current_season()}
    seasons = sorted((x for x in seasons if x and x != "NONE"), reverse=True)
    selected_season = choose_season(request, seasons)
    if selected_season != ALL_SEASONS:
        penalties = penalties.filter(call__match__season=selected_season)
    penalties = list(penalties)

    by_player = {}
    for pen in penalties:
        row = by_player.setdefault(pen.player_id, {'player': pen.player, 'count': 0, 'items': []})
        row['count'] += 1
        row['items'].append(pen)
    ranking = sorted(by_player.values(), key=lambda r: (-r['count'], r['player'].name, r['player'].last_name))
    kinds = Counter(pen.kind for pen in penalties)
    top_kind = max(kinds.values(), default=0)
    by_kind = [{'label': label, 'count': kinds.get(code, 0),
                'pct': round(100 * kinds.get(code, 0) / top_kind) if top_kind else 0}
               for code, label in PENALTY_KINDS]

    return render(request, 'warnings_statistics.html', {
        'by_kind': by_kind,
        **stats_filter_context(request, seasons, selected_season, with_type=False),
        'seasons': seasons,
        'selected_season': selected_season,
        'penalties': penalties,
        'ranking': ranking,
        'total': len(penalties),
        'players_warned': len(by_player),
        'matches_warned': len({p.call.match_id for p in penalties}),
    })


# ---------------------------------------------------------------
# RIVALES: cara a cara por rival
# ---------------------------------------------------------------
RIVALS_PER_PAGE = 15
HISTORY_PER_PAGE = 10


def _rival_query(row):
    """Parte de la URL (``team=…`` o ``name=…``) que identifica a un rival en su ficha."""
    team = row["team"]
    return urlencode({"team": team.public_id}) if team else urlencode({"name": row["label"]})


def _season_and_type(request, with_type):
    """
    (temporadas, temporada elegida o None para «Todas», filtro de tipo de partido) de la URL, con los
    mismos valores por defecto que el resto de Estadísticas: la temporada común (``choose_season``) y
    Competitivos; ``with_type`` False ignora el filtro de tipo.
    """
    seasons = sorted(get_total_season(Match.objects.filter(club=request.club)),
                     key=lambda s: int(s.split('-')[0]), reverse=True)
    selected = choose_season(request, seasons)
    return seasons, (None if selected == ALL_SEASONS else selected), (stats_match_type(request) if with_type else None)


@spaces.consult_view
@club_required
@require_GET
def rival_statistics(request):
    """
    Balance contra cada rival (enfrentamientos jugados, ganados, empatados y perdidos, puntos y último
    resultado), con la temporada y el tipo por defecto del resto de Estadísticas (temporada común y
    Competitivos: los amistosos no se mezclan salvo ``?match_type=todos``). Se ordena con ``?sort=`` (rival,
    % de victorias, peor primero o último), se busca por nombre con ``?q=`` y se pagina de 15 en 15. Requiere pertenecer al club y
    solo GET.
    """
    zero = _zero_state(request, _("Estadísticas por rival"))
    if zero:
        return zero
    seasons, selected_season, match_type = _season_and_type(request, with_type=True)
    sort = request.GET.get("sort")
    sort = sort if sort in rival_stats.SORTS else rival_stats.SORT_RIVAL
    search = (request.GET.get("q") or "").strip()
    rows = rival_stats.rival_summary(request.club, selected_season, match_type, sort)
    if search:
        rows = [r for r in rows if search.casefold() in r["label"].casefold()]
    for row in rows:
        row["query"] = _rival_query(row)
        row["balance"] = row["won"] - row["lost"]
    page = Paginator(rows, RIVALS_PER_PAGE).get_page(request.GET.get(PAGE_PARAM))
    keep = request.GET.copy()
    keep.pop(PAGE_PARAM, None)
    sort_links = []
    for value, label in ((rival_stats.SORT_RIVAL, _("Rival")), (rival_stats.SORT_PCT, _("Mejor %")),
                         (rival_stats.SORT_WORST, _("Peor primero")), (rival_stats.SORT_LAST, _("Último enfrentamiento"))):
        params = keep.copy()
        params["sort"] = value
        sort_links.append({"label": label, "url": f"{request.path}?{params.urlencode()}", "active": value == sort})
    return render(request, "rival_statistics.html", {
        **stats_filter_context(request, seasons, selected_season, match_type),
        "selected_season": selected_season,
        "rivals": page,
        "sort_links": sort_links,
        "page_extra": ("&" + keep.urlencode()) if keep else "",
        "total_rivals": len(rows),
        "search": search,
        "season_keep_fields": [(k, v) for k, v in keep.items() if k in ("season", "sort", MATCH_TYPE_PARAM)],
    })


@spaces.consult_view
@club_required
@require_GET
def rival_detail(request):
    """
    Ficha de un rival: resumen en una línea, últimos enfrentamientos, historial (con enlace a cada acta) y las
    mejores y peores parejas contra él. El rival es un equipo (``?team=<id público>``) o, en un amistoso con rival escrito a
    mano, su nombre (``?name=``). Un equipo de otro club da 404. Filtra por temporada y por tipo de partido
    (por defecto la temporada común y Competitivos, como Rivales) y pagina el historial de 10 en 10.
    """
    team = None
    name = (request.GET.get("name") or "").strip()
    if request.GET.get("team"):
        team = get_object_or_404(Team, public_id=request.GET["team"], club=request.club)
    elif not name:
        if request.GET.get("en"):
            # Al cambiar de competición desde la ficha de un rival, ese rival no existe en el otro equipo: vuelve a la lista.
            return redirect(reverse("rival_statistics"))
        raise Http404("Rival no indicado")
    seasons, selected_season, match_type = _season_and_type(request, with_type=True)
    players = list(Player.objects.filter(club=request.club))
    detail = rival_stats.rival_detail(request.club, players, team, name, selected_season, match_type)
    keep = request.GET.copy()
    keep.pop(PAGE_PARAM, None)
    history = Paginator(detail["history"], HISTORY_PER_PAGE).get_page(request.GET.get(PAGE_PARAM)) if detail else None
    return render(request, "rival_detail.html", {
        **stats_filter_context(request, seasons, selected_season, match_type),
        "selected_season": selected_season,
        "detail": detail,
        "history": history,
        "page_extra": ("&" + keep.urlencode()) if keep else "",
        "pairs_groups": ([(_("Mejores"), detail["pairs_best"]), (_("Peores"), detail["pairs_worst"])] if detail else []),
        "rival_label": detail["label"] if detail else (team.name if team else name),
        "team": team,
        "min_games_pair": pair_stats.MIN_GAMES_PAIR,
    })
