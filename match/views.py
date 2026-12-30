"""Vistas de partidos: listado y alta de enfrentamientos, convocatorias, alineación de
los 5 partidos, resultados, cierre del acta e informe PDF de la convocatoria.

Todas las vistas trabajan solo con datos del club activo (``request.club``).
"""
from . import outcomes
from backoffice.audit import audit
from core.competitions import competition_for
from core import spaces
from core.models import Invitation, UserPreference
from core.season_choice import ALL_SEASONS, choose_season
from django.shortcuts import render, redirect, get_object_or_404
from core import ratelimit
from core.decorators import club_required, not_while_syncing, club_manager_required
from django.contrib import messages
from .forms import MatchForm, MatchDateForm
from .models import Match, Game, Result
from .ordering import PLAYED_ORDER, UPCOMING_ORDER
from . import list_extras
from . import league, lineup, month_view, pair_no_show, phase as match_phase
from .notifications import admin_emails, is_old_match, is_past_match, send_call_report, report_filename
from .result_email import notify_match_closed, recipients as result_recipients
from call.models import ReportDelivery
from .pairing import store as pairing_store
from .report import build_report, suggested_lineups
from .report_pdf import render_report
from .lineup_image import build_lineup_jpeg
from .result_image import build_result_jpeg
from django.core.exceptions import PermissionDenied
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse, JsonResponse
from django.views.decorators.http import require_GET
from django.views.decorators.http import require_POST
from django.utils.translation import gettext as _, gettext_lazy, ngettext
import logging

logger = logging.getLogger(__name__)
from players.models import Player, current_season
from call.models import Call, Availability
from call import availability as call_availability
from datetime import timedelta
from . import no_show_backup
from penalty.models import Penalty
import re
from urllib.parse import urlencode
from django.core.paginator import Paginator, PageNotAnInteger, EmptyPage
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, F, Q
from django.utils import timezone
from django.urls import reverse
from data_analyse.views import season_filter_context, match_type_context, selected_match_type
from data_analyse.pairs import match_type_lookup


CREATE_MATCH_HTML = "create_match.html"
# Create your views here.


@spaces.follow_match
def club_match(request, match_id):
    """Partido del club activo o 404: nunca se accede a partidos de otros clubes."""
    return get_object_or_404(Match, public_id=match_id, club=request.club)


@spaces.follow_match
def space_match(request, match_id):
    """
    Partido de cualquiera de los espacios del usuario o 404. Si es de otro espacio, ese pasa a ser
    el activo (sin aviso), así el rol y las acciones de la página son los de ese espacio. Solo para
    vistas de consulta: las de gestión usan club_match, que no cambia de espacio.
    """
    match = get_object_or_404(Match.objects.select_related("club"), public_id=match_id,
                              club__in=spaces.user_clubs(request))
    spaces.switch_to(request, match.club)
    return match


def club_call(request, **filters):
    """Convocatoria del club activo que cumpla ``filters`` o 404."""
    return get_object_or_404(Call, match__club=request.club, **filters)


def club_players(request, ids, keep=()):
    """
    Jugadores del club activo cuyos ids vienen del formulario (ignora ids ajenos) y que están en el equipo:
    quien está de baja no se convoca aunque llegue por POST. ``keep`` son los ya convocados, que se admiten
    aunque ya no estén en el equipo (para poder conservarlos o quitarlos al editar).
    """
    return Player.objects.filter(club=request.club, id__in=[i for i in ids if str(i).isdigit()]).filter(
        Q(in_team=True) | Q(id__in=list(keep)))


MATCHES_PER_PAGE = 12
# Por defecto el listado no enseña lo programado más allá de estos días (calendario completo con ?ver=todo).
LIST_HORIZON_DAYS = 14
FULL_CALENDAR = "todo"


def match_outcome(match):
    """'V', 'D' o 'E' desde el punto de vista del club; None si el acta sigue abierta."""
    if match.draft_mode or match.result in ("", outcomes.NONE, None):
        return None
    if match.result == outcomes.LOCAL_WIN:
        return "V" if match.own_is_local else "D"
    if match.result == outcomes.VISITING_WIN:
        return "V" if match.own_is_visiting else "D"
    return "E"


def _tied_on_points(match):
    """True si el acta cerrada de ``match`` quedó empatada a puntos (6/6 en la SNP)."""
    local, visiting = split_points(match.result_points)
    return local is not None and local == visiting


def split_points(result_points):
    """Puntos de local y visitante a partir de ``result_points`` ('5/7'; los antiguos, '7-5').

    Devuelve dos cadenas, o (None, None) si no hay marcador legible.
    """
    parts = re.split(r"[/-]", result_points or "")
    if len(parts) != 2 or not all(x.strip().isdigit() for x in parts):
        return None, None
    return parts[0].strip(), parts[1].strip()


def club_score(match):
    """Puntos (propios, del rival) de un acta cerrada, o (None, None) si no hay marcador legible."""
    local, visiting = split_points(match.result_points)
    if local is None:
        return None, None
    return (local, visiting) if match.own_is_local else (visiting, local)


OUTCOME_LABELS = {"V": gettext_lazy("Victoria"), "D": gettext_lazy("Derrota"), "E": gettext_lazy("Empate")}


DATE_FORMAT = "%d/%m/%Y"


def rival_names(club_matches):
    """Rivales distintos de los partidos (equipos ajenos y rivales escritos a mano), por orden alfabético."""
    names = set()
    for m in club_matches:
        if m.local_id or m.visiting_id or m.rival_name:
            names.add(m.rival_label)
    return sorted((n for n in names if n), key=str.casefold)


def filter_by_rival(matches, rival):
    """Partidos contra ``rival``: un equipo ajeno con ese nombre o un rival escrito a mano."""
    return matches.filter(
        Q(local__name=rival, local__is_own=False) | Q(visiting__name=rival, visiting__is_own=False) | Q(rival_name=rival)
    )


def search_matches(matches, text):
    """Partidos cuyo equipo local, visitante, rival escrito a mano o ubicación contienen ``text``."""
    query = Q()
    for word in text.split():
        query &= (Q(local__name__icontains=word) | Q(visiting__name__icontains=word)
                  | Q(rival_name__icontains=word) | Q(location__icontains=word))
    return matches.filter(query)


def spaces_filtered(space):
    """True si el listado se limita a un solo equipo (no es «Todas» ni hay un único espacio)."""
    return space not in (None, spaces.ALL_SPACES)


def _common_filters(request, space, club_matches, managed, today):
    """
    Filtros que comparten la lista y el calendario: equipo, tipo, estado y rival. Devuelve el contexto de la barra y del
    panel (``common_count`` son los activos) y una función que los aplica a una consulta de enfrentamientos.
    """
    rivals = rival_names(club_matches)
    rival = request.GET.get('rival', '').strip()
    rival = rival if rival in rivals else ''
    match_type = selected_match_type(request)
    status = list_extras.chosen_status(request)
    # Lo ya jugado para quien mira: el acta cerrada y, en los equipos donde solo juega, también lo pasado sin cerrar.
    played = Q(draft_mode=False) | Q(start_date__lt=today) & ~Q(club__in=managed)

    def apply(matches):
        """``matches`` con el tipo, el rival y el estado elegidos."""
        matches = matches.filter(**match_type_lookup(match_type))
        if rival:
            matches = filter_by_rival(matches, rival)
        if status == list_extras.STATUS_UPCOMING:
            return matches.exclude(played)
        return matches.filter(played) if status == list_extras.STATUS_PLAYED else matches

    return {
        'rival': rival,
        'rivals': rivals,
        'match_type': match_type,
        **match_type_context(request, match_type),
        'status': status,
        'status_chips': list_extras.status_chips(request, status),
        **spaces.space_filter_context(request, space),
        # Equipos donde puede crear (todos, no solo los del filtro): con uno, el botón dice cuál; con
        # varios, pregunta siempre.
        'create_spaces': spaces.managed_clubs(request),
        'own_name': request.club.name,
        'view_urls': list_extras.view_urls(request),
        'common_count': sum([spaces_filtered(space), bool(match_type), bool(rival), bool(status)]),
    }, apply


def _list_group(match, order, dual_role, today):
    """
    Grupo de ``match`` en el listado: ``all`` (orden pedido), ``played``, ``action`` (lo que gestiona quien lo ve) o
    ``upcoming``. ``dual_role``: quien gestiona unos equipos y juega en otros ve en ``action`` también lo futuro. Para un jugador, lo pasado con el acta abierta (``match.awaiting``) ya está jugado: falta el resultado.
    """
    if order:
        return 'all'
    if not match.draft_mode or match.awaiting:
        return 'played'
    if match.can_manage and (dual_role or match.start_date < today):
        return 'action'
    return 'upcoming'


@club_required
def list_match(request):
    """Listado paginado de los enfrentamientos del club, filtrable por temporada, tipo, rival y nombre.

    Requiere pertenecer al club (club_required). Por GET ``season`` elige la temporada
    (por defecto la actual; 'all' muestra todas) y ``page`` la página. El selector muestra
    «Todas», las tres temporadas más recientes y un buscador para las demás
    (data_analyse.views.season_filter_context). ``rival`` deja solo los partidos contra ese
    rival, ``match_type`` el tipo (todos, competitivos, amistosos o uno concreto; mismos valores
    y chips que las estadísticas) y ``q`` busca por coincidencia en los nombres de los equipos y la ubicación; al
    buscar o elegir rival sin indicar temporada se buscan en todas. Renderiza list_match.html
    con el resultado, la temporada de cada partido y un resumen de ganados, empatados,
    perdidos y pendientes de lo filtrado. Cada partido de la página lleva además los puntos
    de cada lado, cuántos convocados tiene y si es un partido próximo (sin resultado y con
    fecha de hoy en adelante) y si solo le falta cerrar el acta (``pending_close``: 5 o más partidos,
    todos con resultado) para pintar su tarjeta.

    Por defecto no enseña los enfrentamientos abiertos que quedan a más de ``LIST_HORIZON_DAYS`` días
    (``hidden_far``, resumidos por mes en ``far_months``, con enlace a ``?ver=todo``, el calendario completo); al buscar o filtrar por rival
    se ven todos. No cambia el resumen.

    Con varios espacios junta los enfrentamientos de todos (``?espacio=``, core.spaces): cada
    tarjeta lleva la etiqueta de su competición y sus acciones según el rol en ese espacio, y
    «Nuevo enfrentamiento» dice dónde se crea o pregunta la competición.
    """
    space, clubs = spaces.selected_spaces(request)
    club_matches = Match.objects.filter(club__in=clubs).select_related('local', 'visiting', 'club')
    # Temporadas para el selector (desc), incluida la actual aunque aún no tenga partidos
    seasons = set(club_matches.values_list('season', flat=True)) | {current_season()}
    seasons = sorted((x for x in seasons if x and x != "NONE"), reverse=True)
    managed = spaces.managed_clubs(request, clubs)
    today = timezone.localdate()
    filters, apply_filters = _common_filters(request, space, club_matches, managed, today)
    rival, match_type = filters['rival'], filters['match_type']
    search = request.GET.get('q', '').strip()[:100]

    # Por defecto, la temporada actual; "all" muestra todas. Al buscar, todas.
    season = choose_season(request, seasons, default_all=bool(search or rival))

    matches = club_matches.order_by(*PLAYED_ORDER)
    if season != ALL_SEASONS:
        matches = matches.filter(season=season)
    matches = apply_filters(matches)
    if search:
        matches = search_matches(matches, search)
    order = list_extras.chosen_order(request)

    outcomes = [match_outcome(m) for m in matches]
    summary = {
        'played': sum(o is not None for o in outcomes),
        'won': outcomes.count('V'),
        'drawn': outcomes.count('E'),
        'lost': outcomes.count('D'),
        'pending': outcomes.count(None),
    }

    # Orden por lo que importa (UX-015): primero lo que requiere acción (acta abierta con la fecha pasada,
    # el más antiguo primero), luego los próximos (el más cercano primero) y al final los jugados (el
    # más reciente primero). Se pagina ya ordenado, así los grupos no se parten entre páginas distintas.
    open_matches = matches.filter(draft_mode=True)
    # Con muchos enfrentamientos programados (calendario de liga cargado entero) se ocultan los que quedan a más
    # de LIST_HORIZON_DAYS días; al buscar, filtrar por rival o pedir el calendario completo se ven todos.
    horizon_end = today + timedelta(days=LIST_HORIZON_DAYS)
    show_all = request.GET.get('ver') == FULL_CALENDAR or bool(search or rival)
    upcoming_open = open_matches.filter(start_date__gte=today)
    far_dates = [] if show_all else list(upcoming_open.filter(start_date__gt=horizon_end)
                                         .order_by('start_date').values_list('start_date', flat=True))
    hidden_far = len(far_dates)
    # Resumen de lo que queda programado más adelante (por mes), para que se vea que el calendario existe.
    far_months = [{'month': day, 'n': sum(1 for d in far_dates if (d.year, d.month) == (day.year, day.month))}
                  for day in dict.fromkeys(d.replace(day=1) for d in far_dates)]
    if hidden_far:
        upcoming_open = upcoming_open.filter(start_date__lte=horizon_end)
    matches = [*open_matches.filter(start_date__lt=today).order_by(*UPCOMING_ORDER),
               *upcoming_open.order_by(*UPCOMING_ORDER),
               *matches.filter(draft_mode=False).order_by(*PLAYED_ORDER)]
    # Los enfrentamientos abiertos con fecha pasada solo van aparte para quien gestiona su equipo; para los
    # jugadores están en «Jugados», con el resultado pendiente.
    # Quien es capitán en un equipo y jugador en otro: en los que gestiona, todo enfrentamiento sin acta cerrada
    # va aparte (aunque su fecha sea futura) y los de jugador, en «Próximos».
    all_clubs = spaces.user_clubs(request)
    n_managed = len(spaces.managed_clubs(request, all_clubs))
    dual_role = 0 < n_managed < len(all_clubs)
    waiting = match_phase.waiting_ids(m for m in matches if m.club in managed) if dual_role else set()
    for m in matches:
        m.can_manage = m.club in managed
        m.overdue = m.draft_mode and m.start_date < today
        m.awaiting = m.overdue and not m.can_manage
        m.group = _list_group(m, order, dual_role and m.id not in waiting, today)
    if order:
        # Orden pedido por fecha: sin grupos (``group`` = ``all``).
        matches.sort(key=list_extras.sort_key, reverse=order == list_extras.ORDER_NEW)
    else:
        by_group = {key: [m for m in matches if m.group == key] for key in ('action', 'upcoming', 'played')}
        by_group['played'].sort(key=list_extras.played_key, reverse=True)
        matches = [m for rows in by_group.values() for m in rows]
    # Lo que gestiona y sigue abierto: la franja y su panel lo cuentan entero, sea cual sea la página.
    managed_open = [m for m in matches if m.group == 'action']
    paginator = Paginator(matches, MATCHES_PER_PAGE)
    page = request.GET.get('page')
    try:
        matches = paginator.page(page)
    except PageNotAnInteger:
        matches = paginator.page(1)
    except EmptyPage:
        matches = paginator.page(paginator.num_pages)

    called = dict(Call.objects.filter(match__in=list(matches))
                  .annotate(n=Count('players')).values_list('match_id', 'n'))
    # Reto y Play Off cerrados 6-6: la pareja del partido de desempate decidió la eliminatoria (una sola consulta).
    tied = [m for m in matches if m.no_draw and m.club.rules.tiebreak_game and _tied_on_points(m)]
    tiebreak_pairs = {
        g.match_id: g.pair_label for g in Game.objects.filter(match__in=tied).select_related(
            'player_1_local', 'player_2_local', 'player_1_visiting', 'player_2_visiting', 'match__club')
        if g.n_game == g.match.club.rules.tiebreak_game}
    # Actas abiertas con todos sus partidos con resultado: solo falta cerrarlas (dos consultas).
    open_ids = [m.id for m in matches if m.draft_mode]
    games_count = dict(Game.objects.filter(match_id__in=open_ids).values('match_id').annotate(n=Count('id'))
                       .values_list('match_id', 'n'))
    with_result = dict(Game.objects.filter(match_id__in=open_ids).filter(Q(results__isnull=False) | ~Q(no_show='')).values('match_id')
                       .annotate(n=Count('id', distinct=True)).values_list('match_id', 'n'))
    # Estado de cada enfrentamiento abierto (mismas palabras que la ficha y el inicio: match.phase).
    phases = match_phase.phases_for({m.id: m for m in [*managed_open, *matches]}.values())
    for m in managed_open:
        m.phase = phases[m.id]
    for m in matches:
        m.outcome = match_outcome(m)
        m.phase = phases[m.id]
        n = games_count.get(m.id, 0)
        m.pending_close = m.draft_mode and n >= m.club.rules.games and with_result.get(m.id, 0) == n
        m.state_label = m.phase.label_for(m.can_manage, m.overdue)
        # Las acciones de otro espacio llevan ?en= para que se abran en él (core.spaces.follow_space).
        m.space_query = f"?{spaces.SWITCH_PARAM}={m.club.competition}" if m.club != request.club else ""
        m.tiebreak = m.id in tiebreak_pairs and m.outcome in ("V", "D")
        m.tiebreak_pair = tiebreak_pairs.get(m.id, "")
        m.local_points, m.visiting_points = split_points(m.result_points) if m.outcome else (None, None)
        # Marcador desde nuestro equipo («1-2») para la línea del enfrentamiento cerrado; el rival, con su nombre.
        m.own_points, m.rival_points = club_score(m) if m.outcome else (None, None)
        m.called = called.get(m.id)
        m.upcoming = m.outcome is None and not m.pending_close and m.start_date >= today
    list_extras.personal_status(request.user, matches)
    heroes = list_extras.next_matches(matches) if matches.number == 1 else []
    # Solo quien gestiona: van en la franja y su panel, no en una sección de la lista. Los vencidos son los mismos
    # que cuenta «Pendiente» en el Inicio.
    pending = [m for m in managed_open if m not in heroes]
    pending_overdue = sum(m.overdue for m in pending)
    groups = list_extras.grouped(matches, [*heroes, *pending])

    # Resto de filtros para la paginación y para los formularios de búsqueda.
    keep = {'season': season, 'q': search, 'rival': rival, 'match_type': match_type,
            list_extras.ORDER_PARAM: order, list_extras.STATUS_PARAM: filters['status'],
            'ver': FULL_CALENDAR if request.GET.get('ver') == FULL_CALENDAR else ''}
    filtering = bool(search or rival or match_type)
    total = matches.paginator.count
    scope = list_extras.scope(filters, _("Todas las temporadas") if season == ALL_SEASONS
                              else _("Temporada %(season)s") % {'season': season})
    if filtering:
        scope.append(ngettext("%(n)s enfrentamiento", "%(n)s enfrentamientos", total) % {'n': total})
    return render(request, "list_match.html", {
        **filters,
        'view_tab': 'list',
        'clear_url': list_extras.clear_url(request, filters, season=current_season()),
        'filter_total': total,
        'filter_scope': scope,
        'matches': matches,
        'seasons': seasons,
        'selected_season': season,
        'all_seasons': ALL_SEASONS,
        'summary': summary,
        'hidden_far': hidden_far,
        'horizon_end': horizon_end,
        'far_months': far_months,
        'far_last': far_dates[-1] if far_dates else None,
        'has_upcoming_group': any(g['key'] == 'upcoming' for g in groups),
        'full_calendar_url': list_extras.option_url(request, ver=FULL_CALENDAR),
        'short_calendar_url': list_extras.option_url(request, ver=''),
        'full_calendar': request.GET.get('ver') == FULL_CALENDAR and not (search or rival),
        'has_draws': any(c.rules.has_draws for c in clubs),
        'search': search,
        'filtering': filtering,
        'rival_filtering': bool(search or rival),
        'page_extra': '&' + urlencode({k: v for k, v in keep.items() if v}),
        **season_filter_context(request, seasons, season, all_value=ALL_SEASONS),
        'hero': heroes[0] if heroes else None,
        'heroes': heroes,
        'pending': pending,
        'pending_overdue': pending_overdue,
        'pending_ahead': len(pending) - pending_overdue,
        'groups': groups,
        'order': order,
        'order_chips': list_extras.order_chips(request, order),
        'filters_count': filters['common_count'] + (season != current_season()) + bool(order),
    })

@club_required
@require_GET
def calendar_match(request):
    """
    Calendario mensual de los enfrentamientos del club (solo lectura, para todos los miembros). ``?month=AAAA-MM``
    elige el mes (por defecto el actual). Cada enfrentamiento enlaza a su página y se ve su hora, rival,
    estado (próximo, jugado con marcador, o amistoso) sin enviar nada. En pantallas estrechas se pinta como
    agenda por días. Con varios espacios junta los de todos (``?espacio=``, core.spaces), cada uno
    con la etiqueta de su competición. Acepta los filtros de la lista salvo la temporada y el orden (tipo, estado y rival) y
    conserva el resto de la URL, para volver a la lista tal como estaba.
    """
    today = timezone.localdate()
    first = month_view.parse_month(request.GET.get(month_view.MONTH_PARAM), today)
    weeks = month_view.month_weeks(first)
    space, clubs = spaces.selected_spaces(request)
    club_matches = Match.objects.filter(club__in=clubs)
    managed = spaces.managed_clubs(request, clubs)
    filters, apply_filters = _common_filters(request, space, club_matches, managed, today)
    by_day = month_view.month_events(clubs, weeks, apply_filters(club_matches))
    phases = match_phase.phases_for(m for ms in by_day.values() for m in ms)
    for matches in by_day.values():
        for m in matches:
            m.outcome = match_outcome(m)
            m.phase = phases[m.id]
            m.state_label = m.phase.label_for(m.club in managed, m.draft_mode and m.start_date < today)
            m.own_points, m.rival_points = club_score(m) if m.outcome else (None, None)
            m.upcoming = m.outcome is None and m.start_date >= today
    grid = [[{"date": d, "in_month": d.month == first.month, "today": d == today, "matches": by_day.get(d, [])}
             for d in week] for week in weeks]
    agenda = [{"date": d, "today": d == today, "matches": ms}
              for d, ms in sorted(by_day.items()) if d.month == first.month]
    month_prev, month_next = (month_view.month_key(month_view.shift_month(first, step)) for step in (-1, 1))
    month = "" if first == today.replace(day=1) else month_view.month_key(first)
    return render(request, "calendar_match.html", {
        **filters,
        "month_first": first,
        "month_prev": month_prev,
        "month_next": month_next,
        "month_prev_url": list_extras.option_url(request, **{month_view.MONTH_PARAM: month_prev}),
        "month_next_url": list_extras.option_url(request, **{month_view.MONTH_PARAM: month_next}),
        "today_url": list_extras.option_url(request, **{month_view.MONTH_PARAM: ""}),
        "is_current_month": first == today.replace(day=1),
        "weekdays": weeks[0],
        "grid": grid,
        "agenda": agenda,
        "view_tab": "calendar",
        "clear_url": list_extras.clear_url(request, filters, **{month_view.MONTH_PARAM: month}),
        "filter_total": sum(len(day["matches"]) for day in agenda),
        "filter_scope": list_extras.scope(filters),
        "filters_count": filters["common_count"],
    })


@spaces.choose_managed_space("create_match_choose.html")
@club_manager_required
@not_while_syncing
@spaces.team_explicit("list_match")
def create_match(request):
    """Alta de un enfrentamiento.

    Para el capitán o los gestores del equipo. Quien gestiona equipos de varias competiciones elige
    primero en cuál (``create_match_choose.html``) y llega al formulario con ``?en=`` (el formulario se
    envía también con ``?en=``, así se crea en ese equipo aunque en otra pestaña se haya abierto otro).
    En GET muestra el formulario; en POST lo valida (las reglas están en MatchForm), lo guarda y
    redirige a la página del partido recién creado.
    """
    managed = spaces.managed_clubs(request)
    form = MatchForm(request.POST or None, club=request.club, user=request.user)
    if request.method == "POST" and form.is_valid():
        match = form.save()
        messages.success(request, _("Enfrentamiento creado."))
        return redirect("call_for_match", match.public_id)
    return render(request, CREATE_MATCH_HTML, {"form": form, "can_change_team": len(managed) > 1})

@spaces.follow_match
@club_manager_required
def edit_match_date(request, match_id):
    """Cambia la fecha y la hora de un partido que aún no está cerrado.

    Solo para administradores del club. Con el acta cerrada hay que reabrirla antes (el acta
    cerrada es inmutable). Recalcula la temporada y vuelve a la página del partido.
    """
    match = club_match(request, match_id)
    if not match.draft_mode:
        messages.error(request, _("Reabre el acta para cambiar la fecha y la hora del enfrentamiento."))
        return redirect("call_for_match", match.public_id)
    form = MatchDateForm(request.POST or None, instance=match)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, _("Fecha y hora del enfrentamiento actualizadas."))
        return redirect("call_for_match", match.public_id)
    return render(request, "edit_match_date.html", {"form": form, "match": match})

@spaces.follow_match
@spaces.follow_space
@club_manager_required
def delete_match(request, match_id):
    """Borrado de un enfrentamiento que aún no está cerrado.

    Para el capitán y los gestores. En GET pide confirmación (delete_match.html);
    en POST lo borra. Si el acta ya está cerrada, avisa y vuelve al listado. Con ``?desde=ficha``
    (se llega desde la página del enfrentamiento) «Cancelar» vuelve a esa página.

    Un enfrentamiento cuya acta estuvo cerrada y se reabrió (``was_closed``) solo lo borra el
    capitán: el gestor puede reabrir un acta para corregirla, pero nunca borrar ese enfrentamiento.
    """
    match = club_match(request, match_id)
    if match.was_closed and not request.membership.is_admin:
        messages.error(request, _("Este enfrentamiento ya tuvo el acta cerrada: solo el capitán puede eliminarlo. "
                                  "Puedes corregir el acta y volver a cerrarla."))
        return redirect('call_for_match', match_id=match.public_id)
    if match.draft_mode == False:
        messages.error(request, _("No se puede eliminar un enfrentamiento ya confirmado"))
        return redirect('list_match')
    if request.method == 'POST':
        # Antes de borrar se anota quién, cuándo y qué (el registro de auditoría sobrevive al enfrentamiento).
        audit(request, "match.delete", match, label=str(match)[:200], club=request.club.name,
              date=match.start_date.isoformat() if match.start_date else None, season=match.season,
              games=match.games.count(), was_closed=match.was_closed or None)
        match.delete()
        messages.success(request, _("Enfrentamiento eliminado."))
        return redirect('list_match')

    from_match = request.GET.get('desde') == 'ficha'
    return render(request, 'delete_match.html', {'match': match, 'from_match': from_match})


def selectable_players(club, include_ids=()):
    """
    Jugadores para el selector de convocatorias: los que están en el equipo
    (más los ya convocados aunque ya no estén), por puntos SNP de mayor a menor, con sus
    sanciones de la temporada actual en `penalty_reasons` y cuántos de los enfrentamientos cerrados de la temporada
    actual ha jugado (`played`, sobre `season_total`) para decidir sin salir de la pantalla.
    """
    players = list(
        Player.objects.filter(club=club)
        .filter(Q(in_team=True) | Q(id__in=list(include_ids)))
        .order_by(F('snp_score').desc(nulls_last=True), 'name', 'last_name')
    )
    reasons = {}
    for pen in Penalty.objects.filter(player__in=players, call__match__season=current_season()):
        reasons.setdefault(pen.player_id, []).append(pen.display_reason)
    closed = list(Match.objects.filter(club=club, season=current_season(), draft_mode=False).values_list('id', flat=True))
    played = {}
    for match_id, *slots in Game.objects.filter(match_id__in=closed).values_list(
            'match_id', 'player_1_local_id', 'player_2_local_id', 'player_1_visiting_id', 'player_2_visiting_id'):
        for pid in set(slots) - {None}:
            played.setdefault(pid, set()).add(match_id)
    # Fichas copiadas de otro equipo cuya invitación aún no se ha aceptado (Z-06): se pueden convocar,
    # pero la persona no recibe nada hasta que acepte.
    waiting = set(Invitation.objects.pending().filter(club=club, player__in=players, player__user__isnull=True)
                  .values_list("player_id", flat=True))
    for p in players:
        p.penalty_reasons = reasons.get(p.id, [])
        p.copy_pending = p.id in waiting
        p.played = len(played.get(p.id, ()))
        p.season_total = len(closed)
    return players


def annotate_availability(match, players):
    """Pone en cada jugador su respuesta al enlace de disponibilidad (``availability``: respuesta, comentario)."""
    badges = call_availability.availability_badges(match)
    for p in players:
        p.availability = badges.get(p.id)
    return bool(badges)


EMPTY_CALL_ERROR = gettext_lazy("Apunta al menos a un jugador.")


@spaces.follow_match
@club_manager_required
def create_call(request, match_id):
    """Crea la convocatoria de un enfrentamiento.

    Solo para administradores del club. Si ya existe convocatoria o el acta está
    cerrada, redirige a existing_call. En POST guarda los jugadores elegidos (al menos 10) y
    lleva a la página de la convocatoria; si no, muestra create_call.html con el error.
    """
    match = club_match(request, match_id)
    if Call.objects.filter(match=match).exists() or match.draft_mode == False:
        return redirect('existing_call', match.public_id)

    selected_ids = []
    players = selectable_players(request.club)
    has_availability = annotate_availability(match, players)
    if request.method == 'POST':
        chosen = club_players(request, request.POST.getlist('players'))
        selected_ids = list(chosen.values_list('id', flat=True))
        if not selected_ids:
            messages.error(request, EMPTY_CALL_ERROR)
        elif not _finals_rule_ok(request, match, chosen):
            pass
        else:
            call = Call.objects.create(match=match)
            call.players.set(selected_ids)
            messages.success(request, _("Convocatoria creada con %(n)s jugadores.") % {"n": len(selected_ids)})
            return redirect('call_for_match', match.public_id)

    else:
        # Los «Sí» del enlace de disponibilidad llegan marcados; el capitán decide.
        listed = {p.id for p in players}
        selected_ids = [i for i in call_availability.yes_player_ids(match) if i in listed]

    return render(request, "create_call.html", {
        "players": players,
        "has_availability": has_availability,
        "selected_players": selected_ids,
        "match": match,
        "min_call_players": competition_for(match).min_call_players,
        **_finals_context(match, players, selected_ids),
    })


def _finals_context(match, players, selected=()):
    """
    Regla de las fases finales (LAPI 8.2) para la plantilla de la convocatoria: el mínimo de
    enfrentamientos de liga y los jugadores de ``players`` que no lo cumplen (``includes/finals_rule.html``).
    """
    if not league.applies_finals_rule(match):
        return {}
    short = league.finals_shortfall(match, players)
    # Marca en el selector a quien no llega (los jugadores son los mismos objetos que pinta).
    for player, played in short:
        player.finals_short, player.finals_played = True, played
    chosen = set(selected or ())
    return {"finals_minimum": match.club.rules.finals_min_regular, "finals_short": short, "finals_label": match.type_label,
            # Los que no cumplen, separados de quienes aún no están apuntados (los primeros son los que importan).
            "finals_short_chosen": [(p, n) for p, n in short if p.id in chosen],
            "finals_short_others": [(p, n) for p, n in short if p.id not in chosen]}


def _finals_rule_ok(request, match, chosen):
    """
    En Playoffs y Fase final (LAPI), convocar a quien no ha jugado el mínimo de enfrentamientos de
    liga exige marcar «Convocarlos igualmente» (``force_finals``); si no, deja el error y devuelve False.
    """
    short = league.finals_shortfall(match, chosen)
    if not short or request.POST.get("force_finals"):
        return True
    messages.error(request, _("Según el reglamento, en esta fase solo pueden jugar quienes han jugado al menos "
                              "%(n)s enfrentamientos de liga esta temporada. No lo cumplen: %(names)s. Marca "
                              "«Convocarlos igualmente» si la organización lo ha autorizado.") % {
        "n": match.club.rules.finals_min_regular, "names": ", ".join(p.full_name for p, _n in short)})
    return False


def validate_call(call, allow_short=False):
    """
    Comprueba si la convocatoria se puede cerrar: (True, None) o (False, mensaje de error). Hace falta al
    menos un apuntado; por debajo del mínimo de la competición solo se cierra con ``allow_short`` (el aviso
    de la ficha, por ejemplo cuando hay bajas por lesión) y solo si la competición admite «pareja no
    presentada» y hay al menos una pareja que formar (``lineup.short_call_allowed``): el servidor lo vuelve a
    comprobar, no se fía del formulario.
    """
    min_call = competition_for(call.match).min_call_players
    count = call.players.all().count()
    if not count:
        return False, EMPTY_CALL_ERROR
    if count < min_call:
        if not lineup.short_call_allowed(call.match.club.rules, count):
            return False, _("Para cerrar la convocatoria hacen falta al menos %(n)s jugadores") % {"n": min_call}
        if not allow_short:
            return False, ngettext(
                "Falta %(n)s jugador para el mínimo de la competición: confirma el aviso para cerrar igualmente.",
                "Faltan %(n)s jugadores para el mínimo de la competición: confirma el aviso para cerrar igualmente.",
                min_call - count) % {"n": min_call - count}
    if call.draft_mode == False:
        return False, _("Esta convocatoria está cerrada")
    
    return True, None

@spaces.follow_match
@club_manager_required
def close_call(request, match_id):
    """Cierra la convocatoria de un enfrentamiento y envía el informe a los capitanes.

    Solo para administradores del club. Por debajo del mínimo de la competición solo cierra si el aviso
    de la ficha se ha confirmado (``allow_short``) y siempre hace falta que siga abierta. Solo cierra en
    POST; siempre vuelve a la página de la convocatoria.
    """
    call = club_call(request, match__public_id=match_id)
    is_valid, error_message = validate_call(call, allow_short=request.POST.get("allow_short") == "1")

    if not is_valid:
        messages.error(request, error_message)
        return redirect(call_for_match, match_id=match_id)

    # Fases finales (LAPI 8.2): se vuelve a comprobar la regla al cerrar, con el mismo «Convocarlos igualmente».
    if request.method == "POST" and not _finals_rule_ok(request, call.match, call.players.all()):
        return redirect(call_for_match, match_id=match_id)

    if request.method == "POST":
        # Tras reabrir y volver a cerrar no se repite el informe salvo que el capitán marque «Volver a enviar el
        # informe» (o la casilla de las fases finales, que ocupa su lugar en el aviso).
        already_sent = call.report_deliveries.filter(status=ReportDelivery.SENT).exists()
        resend = request.POST.get("resend_report") == "1" or bool(request.POST.get("force_finals"))
        # Cierre atómico: si otra petición (doble pulsación, dos capitanes) la cerró en el mismo instante, esta no repite el informe.
        if not Call.objects.filter(pk=call.pk, draft_mode=True).update(draft_mode=False):
            messages.info(request, _("La convocatoria ya estaba cerrada."))
            return redirect('call_for_match', call.match.public_id)
        call.draft_mode = False
        pairing_store.refresh(call)
        if is_past_match(call.match) and not already_sent and not resend:
            messages.success(request, _("Convocatoria cerrada. La fecha del enfrentamiento ya pasó: no se ha enviado el informe "
                                        "por email, pero puedes descargarlo desde esta página."))
        elif already_sent and not resend:
            messages.success(request, _("Convocatoria cerrada. El informe no se ha vuelto a enviar."))
        else:
            _send_report(request, call, _("Convocatoria cerrada"))
        return redirect('call_for_match', call.match.public_id)

    return redirect('call_for_match', call.match.public_id)


@spaces.follow_match
@club_manager_required
@require_POST
def reopen_call(request, match_id):
    """
    Reabre una convocatoria cerrada para poder cambiar los apuntados (y que el enlace de disponibilidad
    vuelva a estar activo). Solo POST, capitán o gestor, con el acta abierta y sin parejas alineadas
    (si las hay, habría que rehacerlas). Queda anotado en el registro de la convocatoria.
    """
    call = club_call(request, match__public_id=match_id)
    if not call.match.draft_mode:
        messages.error(request, _("El acta está cerrada: reábrela primero."))
    elif call.draft_mode:
        messages.info(request, _("La convocatoria ya estaba abierta."))
    elif call.match.games.exists():
        messages.error(request, _("Ya hay parejas alineadas: elimínalas antes de reabrir la convocatoria."))
    else:
        call.draft_mode = True
        call.save()
        pairing_store.invalidate(call)
        messages.success(request, _("Convocatoria reabierta."))
    return redirect("call_for_match", call.match.public_id)


def _send_report(request, call, done):
    """
    Informe PDF a los capitanes: se intenta al momento y lo que falle se reintenta
    solo (send_call_reports). Si falla el envío, la convocatoria queda cerrada igualmente.
    """
    try:
        deliveries = send_call_report(call, sender=request.user)
    except Exception:
        logger.exception("No se pudo enviar el informe de la convocatoria %s", call.pk)
        messages.warning(request, _("%(done)s, pero no se pudo enviar el informe por email. "
                                    "Puedes descargarlo desde esta página.") % {"done": done})
        return
    if not deliveries:
        messages.info(request, _("%(done)s. Ningún capitán tiene email: añádelo en "
                                 "Miembros para recibir el informe automáticamente.") % {"done": done})
        return
    sent = [d.email for d in deliveries if d.status == ReportDelivery.SENT]
    pending = [d.email for d in deliveries if d.status != ReportDelivery.SENT]
    if sent:
        messages.success(request, _("%(done)s. Informe enviado a %(emails)s.") % {"done": done, "emails": ", ".join(sent)})
    if pending:
        if sent:
            text = _("No se pudo enviar el informe a %(emails)s: se reintentará automáticamente. "
                     "Mientras, puedes descargarlo desde esta página.")
        else:
            text = _("%(done)s. No se pudo enviar el informe a %(emails)s: se reintentará automáticamente. "
                     "Mientras, puedes descargarlo desde esta página.")
        messages.warning(request, text % {"done": done, "emails": ", ".join(pending)})


@spaces.follow_match
@club_manager_required
def resend_call_report(request, match_id):
    """Vuelve a enviar el informe de una convocatoria cerrada a los capitanes."""
    call = club_call(request, match__public_id=match_id)
    if request.method == "POST" and ratelimit.too_many_user(request, "resend-report", 10, 60 * 60):
        return render(request, "429.html", status=429)
    if request.method == "POST" and not call.draft_mode:
        _send_report(request, call, _("Informe reenviado"))
    return redirect('call_for_match', call.match.public_id)


@spaces.follow_match
@club_manager_required
def call_report_pdf(request, match_id):
    """Descarga manual del informe de convocatoria."""
    if ratelimit.too_many_user(request, "report-pdf", 30, 60):
        return render(request, "429.html", status=429)
    call = club_call(request, match__public_id=match_id)
    pdf = render_report(build_report(call))
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{report_filename(call.match)}"'
    return response

def _edit_call_problem(call, selected, current, min_call):
    """
    Motivo por el que no se puede guardar la convocatoria editada (``selected`` jugadores nuevos, ``current`` los
    de ahora), o ``""``. Siempre hace falta alguien. Con la convocatoria ya cerrada no se pueden dejar por
    debajo del mínimo (salvo que se cerrara corta y no se reduzca) ni quitar a quien ya está en una pareja:
    primero hay que cambiar las parejas.
    """
    if not selected:
        return EMPTY_CALL_ERROR
    if call.draft_mode:
        return ""
    if len(selected) < min_call and not (
            lineup.short_call_allowed(call.match.club.rules, len(selected)) and len(selected) >= len(current)):
        return _("La convocatoria está cerrada: no puede quedarse por debajo de %(n)s jugadores.") % {"n": min_call}
    in_games = set()
    for game in call.match.games.all():
        in_games.update(i for i in (game.player_1_local_id, game.player_2_local_id,
                                    game.player_1_visiting_id, game.player_2_visiting_id) if i)
    if (current - selected) & in_games:
        return _("Hay jugadores quitados que están en una pareja: cámbialos primero en «Editar parejas».")
    return ""


@spaces.follow_call
@club_manager_required
def edit_call(request, call_id):
    """Edición de los jugadores de una convocatoria.

    Solo para administradores del club y mientras el acta del enfrentamiento esté
    abierta (si no, vuelve a la convocatoria). En POST guarda los jugadores; en GET muestra edit_call.html.
    """
    call = club_call(request, public_id=call_id)
    selected_players = list(call.players.values_list('id', flat=True))
    all_players = selectable_players(request.club, include_ids=selected_players)
    has_availability = annotate_availability(call.match, all_players)

    if call.match.draft_mode == False:
        return redirect('call_for_match', call.match.public_id)
    elif match_phase.has_results(call.match):
        messages.error(request, _("Ya hay resultados guardados: la convocatoria no se puede cambiar. "
                                  "Borra antes los resultados si necesitas corregirla."))
        return redirect('call_for_match', call.match.public_id)
    else:
        if request.method == "POST":
            selected_players_ids = list(club_players(request, request.POST.getlist("players"), keep=selected_players)
                                        .values_list('id', flat=True))
            selected_set = set(selected_players_ids)
            call_set = set(selected_players)
            min_call = competition_for(call.match).min_call_players
            problem = _edit_call_problem(call, selected_set, call_set, min_call)
            if problem or not _finals_rule_ok(
                    request, call.match, Player.objects.filter(id__in=selected_set - call_set)):
                if problem:
                    messages.error(request, problem)
                return render(request, 'edit_call.html', {
                    'call': call, 'all_players': all_players, 'selected_players': list(selected_set),
                    'has_availability': has_availability,
                    'min_call_players': min_call, **_finals_context(call.match, all_players, list(selected_set)),
                })

            # Actualizar la convocatoria con los jugadores seleccionados
            call.players.set(selected_players_ids)
            call.save()
            pairing_store.refresh_if_closed(call)
            messages.success(request, _("Convocatoria actualizada."))
            return redirect('call_for_match', call.match.public_id)



    context = {
        'call': call,
        'all_players': all_players,
        'has_availability': has_availability,
        'selected_players': selected_players,
        'min_call_players': competition_for(call.match).min_call_players,
        **_finals_context(call.match, all_players, selected_players),
    }
    return render(request, 'edit_call.html', context)

@spaces.follow_call
@club_manager_required
def closed_call(request, call_id):
    """Aviso al intentar modificar una convocatoria ya cerrada (solo administradores del club)."""
    call = club_call(request, public_id=call_id)
    return render(request, 'closed_call.html', {'match': call.match})


@spaces.follow_match
@club_manager_required
def existing_call_view(request, match_id):
    """Aviso al intentar crear una convocatoria que ya existe (solo administradores del club)."""
    match = club_match(request, match_id)
    return render(request, 'existing_call.html', {'match': match})


def call_roster(call, games):
    """
    Convocados de ``call`` para la lista de la ficha: primero quienes juegan, ordenados por partido,
    y después los suplentes por nombre. Cada jugador lleva ``pair_n`` (número de partido o ``None``),
    ``partner`` (su pareja, si la tiene), ``is_playing`` e ``is_sub`` (suplente: convocatoria cerrada con
    parejas ya alineadas y sin partido).
    """
    slots = []
    for g in games:
        slots.append((g.n_game, g.player_1_local, g.player_2_local))
        slots.append((g.n_game, g.player_1_visiting, g.player_2_visiting))
    players = list(call.players.order_by("name", "last_name"))
    for p in players:
        p.pair_n, p.partner = None, None
        for n, first, second in slots:
            if first and first.id == p.id:
                p.pair_n, p.partner = n, second
            elif second and second.id == p.id:
                p.pair_n, p.partner = n, first
        p.is_playing = p.pair_n is not None
        p.is_sub = bool(games) and not p.is_playing
    players.sort(key=lambda p: (p.pair_n is None, p.pair_n or 0))
    return players


def own_call_figure(my_status):
    """Lo que dice la primera tarjeta de estado a un jugador que no ve la lista: solo si está apuntado o convocado.

    Sin contador ni nombres. Vacío si su cuenta no tiene ficha de jugador enlazada.
    """
    if my_status is None:
        return ""
    if not my_status["has_call"]:
        return _("Sin crear")
    if my_status["called"]:
        return _("Estás convocado") if my_status["closed"] else _("Te has apuntado")
    return _("No convocado") if my_status["closed"] else _("Sin apuntar")


def status_cards(phase, call_figure=None, missed=False):
    """
    Las cuatro tarjetas de estado de la ficha: ``[{"label", "figure", "pct", "state"}]`` con state «done»,
    «cur» o «». La convocatoria cuenta apuntados contra el mínimo; parejas y resultados, partidos contra
    el total; el acta es «Cerrada» o «Abierta». ``call_figure`` sustituye el texto de la convocatoria y ``missed`` marca la primera tarjeta
    como «no convocado» (cruz roja en lugar del check).
    """
    total = phase.total_games or 1
    figures = [
        (_("%(n)s de %(total)s") % {"n": phase.called, "total": phase.min_call} if phase.called <= phase.min_call
         else str(phase.called), min(phase.called / (phase.min_call or 1), 1)),
        (_("%(n)s de %(total)s") % {"n": phase.games, "total": phase.total_games}, min(phase.games / total, 1)),
        (_("%(n)s de %(total)s") % {"n": phase.results, "total": phase.total_games}, min(phase.results / total, 1)),
        (_("Cerrada") if phase.step >= 4 else _("Abierta"), 1 if phase.step >= 4 else 0),
    ]
    if call_figure is not None:  # jugador sin acceso a la lista: sin contador, la barra solo dice si la fase está hecha
        figures[0] = (call_figure, 1 if phase.step >= 1 else 0)
    return [
        {"label": label, "figure": figure, "pct": round(pct * 100), "missed": missed and i == 0,
         "state": "done" if i < phase.step else "cur" if i == phase.step else ""}
        for i, (label, (figure, pct)) in enumerate(zip(match_phase.STEPS, figures))
    ]


def match_kind(match):
    """Banner del tipo de enfrentamiento: título («Liga · Jornada 2») y subtítulo con la competición."""
    title = match.type_label
    if match.round_number and match.is_league:
        title = _("Jornada %(n)s") % {"n": match.round_number}
        title = f"{match.type_label} · {title}" if match.type_label else title
    return {"title": title, "subtitle": match.club.rules.name}




def players_see_list(request, match, call):
    """True si quien mira la ficha puede ver los nombres de la convocatoria.

    Capitán y gestores siempre. Los jugadores solo con la convocatoria cerrada y si el capitán publica la lista
    (``Club.call_list_public``); los apuntados nunca se les enseñan.
    """
    if request.membership.can_manage:
        return True
    return bool(call and not call.draft_mode and match.club.call_list_public)


def stage_card(match, call, convocados, games, rows, min_call, show_names=True):
    """Contenido de la tarjeta sobre el VS de la ficha: apuntados, convocados o parejas.

    Sin convocatoria o con el acta cerrada no hay tarjeta (devuelve None): el marcador ya cuenta
    el desenlace. ``rows`` son las parejas propias (``lineup_rows``) y ``min_call`` los apuntados
    que pide la competición. Con ``show_names`` falso (jugador sin acceso a la lista) no hay tarjeta de
    apuntados ni de convocados: ni nombres ni contador; las parejas sí se enseñan.
    """
    if not call or not match.draft_mode:
        return None
    if rows:
        return {"kind": "pairs", "title": _("Parejas"), "meta": "", "rows": rows}
    players = [{"name": p.short_name, "sub": p.is_sub, "me": getattr(p, "is_me", False)} for p in convocados]
    count = len(players)
    if not show_names and not rows:
        return None
    if call.draft_mode:
        return {"kind": "open", "title": _("Apuntados"),
                "meta": _("%(n)s de %(total)s") % {"n": count, "total": min_call},
                "pct": min(100, round(100 * count / min_call)) if min_call else 0,
                "players": players}
    subs = sum(1 for p in convocados if p.is_sub)
    meta = _("%(n)s · %(s)s suplentes") % {"n": count, "s": subs} if subs else str(count)
    return {"kind": "called", "title": _("Convocados"), "meta": meta,
            "players": players}


def stage_countdown(match, today):
    """Texto de cuenta atrás bajo el VS («Hoy», «Mañana», «Faltan 3 días»); None si ya se jugó o el acta está cerrada."""
    days = (match.start_date - today).days
    if not match.draft_mode or days < 0:
        return None
    if days == 0:
        return _("Hoy")
    if days == 1:
        return _("Mañana")
    return ngettext("Falta %(n)s día", "Faltan %(n)s días", days) % {"n": days}


def lineup_rows(match, games, me_id=None):
    """Parejas propias de cada partido alineado, para la previa de la ficha: [{"n", "label"}].

    Solo con el acta abierta (con ella cerrada, los resultados ya muestran las parejas) y sin
    contar los partidos con pareja no presentada o sin jugadores propios. ``state`` es «win»,
    «loss» o vacío si el partido aún no tiene resultado.
    """
    if not match.draft_mode:
        return []
    rows = []
    for game in games:
        label = game.local_pair_label if match.own_is_local else game.visiting_pair_label
        if label and not game.no_show:
            own = outcomes.WINNER_LOCAL if match.own_is_local else outcomes.WINNER_VISITING
            state = "" if not game.winner else ("win" if game.winner == own else "loss")
            own_ids = (game.player_1_local_id, game.player_2_local_id) if match.own_is_local else (game.player_1_visiting_id, game.player_2_visiting_id)
            rows.append({"n": game.n_game, "label": label, "state": state, "me": bool(me_id) and me_id in own_ids})
    return rows


@club_required
@require_POST
def set_stage_view(request, match_id):
    """Guarda si el usuario quiere la ficha con escudos 3D o la clásica y vuelve a la ficha.

    Es el mismo ajuste que «Mi perfil»; ``on`` activa el 3D y cualquier otro valor lo desactiva.
    Solo cambia la preferencia de quien lo pide.
    """
    match = club_match(request, match_id)
    UserPreference.objects.update_or_create(
        user=request.user, defaults={"match_stage_view": request.POST.get("stage") == "on"})
    return redirect('call_for_match', match_id=match.public_id)


@login_required
@require_POST
def set_stage_view_history(request, match_id):
    """Igual que ``set_stage_view`` desde la ficha histórica: vuelve a ella (solo si jugó en el enfrentamiento)."""
    match = _history_match_or_404(request, match_id)
    UserPreference.objects.update_or_create(
        user=request.user, defaults={"match_stage_view": request.POST.get("stage") == "on"})
    return redirect('history_match', match_id=match.public_id)


def _history_match_or_404(request, match_id):
    """Enfrentamiento de un club anterior en el que alguna ficha de la persona jugó algún partido, o 404."""
    match = get_object_or_404(Match.objects.select_related("club"), public_id=match_id)
    ids = [p.id for p in spaces.my_players(request) if p.club_id == match.club_id]
    played = ids and Game.objects.filter(match=match).filter(
        Q(player_1_local__in=ids) | Q(player_2_local__in=ids)
        | Q(player_1_visiting__in=ids) | Q(player_2_visiting__in=ids)).exists()
    if not played:
        raise Http404
    return match


@login_required
@require_GET
def my_history_match(request, match_id):
    """Ficha de un enfrentamiento de un equipo anterior, de solo lectura y con la misma vista (3D o clásica) que la actual.

    Solo la ve quien jugó en él con una ficha suya (con cuenta enlazada o anterior). Si el club sigue siendo
    suyo, vuelve a la ficha normal.
    """
    match = _history_match_or_404(request, match_id)
    if spaces.membership_for(request, match.club) is not None:
        return redirect('call_for_match', match_id=match.public_id)
    spaces.history_request(request, match.club)
    return _ficha_page(request, match, history=True)


@club_required
def call_for_match(request, match_id):
    """Página de un enfrentamiento: convocatoria, partidos y resultados.

    Requiere pertenecer al club (club_required). Agrupa a los convocados por posición
    (derecha, revés y mixtos), marca los que ya juegan algún partido y muestra el
    estado de los envíos del informe. Si el enfrentamiento es de otro espacio del usuario, cambia a
    ese espacio (space_match). Renderiza call_for_match.html.
    """
    match = space_match(request, match_id)
    return _ficha_page(request, match)


def _ficha_page(request, match, history=False):
    """Cuerpo de la ficha del enfrentamiento; con ``history`` es la consulta de solo lectura de un equipo anterior."""
    call = Call.objects.filter(match=match).first()
    games = list(
        Game.objects.filter(match=match).order_by("n_game")
        .select_related("player_1_local", "player_2_local", "player_1_visiting", "player_2_visiting")
        .prefetch_related("results")
    )
    for g in games:
        g.result = next(iter(g.results.all()), None)  # usa el prefetch: sin consulta extra por partido

    convocados = call_roster(call, games) if call else []

    phase = match_phase.phase_for(match)
    today = timezone.localdate()
    outcome = match_outcome(match)
    own_points, rival_points = club_score(match)
    # Qué le toca a quien mira la página, tenga o no jugador enlazado (H-06).
    me_filter = Q(user=request.user) | Q(past_user=request.user) if history else Q(user=request.user)
    me = Player.objects.filter(me_filter, club=request.club).first()
    my_status = match_phase.player_status(me, call, games) if me else None
    if me:
        for p in convocados:
            p.is_me = p.id == me.id

    stage_pairs = lineup_rows(match, games, me.id if me else None)
    show_names = players_see_list(request, match, call)
    return render(request, "call_for_match.html", {
        "history_view": history,
        "my_availability": Availability.objects.filter(match=match, player=me).first() if me else None,
        "can_answer": bool(me and not history and match.draft_mode and call_availability.is_open(match)),
        # Cuenta de jugador sin ficha enlazada: en lugar de «¿Puedes jugar?» se le pide enlazarla.
        "must_link": bool(not me and not history and not request.membership.can_manage
                          and match.draft_mode and call_availability.is_open(match)),
        "availability": availability_context(request, match) if request.membership.can_manage else None,
        "call_for_match": call,
        "match_id": match.public_id,
        "game_for_match": games,
        "games_count": len(games),
        "results_locked": any(g.result for g in games),
        "close_warning": close_warning(close_preview(match)) if match_phase.CLOSE_MATCH == phase.action and request.membership.can_manage else "",
        "results_games_label": ", ".join(_("Partido %(n)s") % {"n": g.n_game} for g in games if g.result),
        "match": match,
        "convocados": convocados,
        "players_count": len(convocados),
        "subs_count": sum(1 for p in convocados if p.is_sub),
        "show_names": show_names,
        # Jugador sin acceso a la lista con la convocatoria abierta (o sin crear): las tarjetas de fase no le dicen nada.
        "hide_phase_cards": bool(not show_names and match.draft_mode and not (call and not call.draft_mode)
                                 and not (not me and not history and not request.membership.can_manage)),
        "rosters": [{"players": [p for p in convocados if not p.is_sub], "is_subs": False},
                    {"players": [p for p in convocados if p.is_sub], "is_subs": True}] if show_names else [],
        "status_cards": status_cards(phase, None if show_names else own_call_figure(my_status),
                                     missed=bool(not show_names and my_status and my_status["closed"] and not my_status["called"])),
        "kind": match_kind(match),
        "report_deliveries": list(call.report_deliveries.order_by("email")) if call else [],
        "phase": phase,
        "state_label": phase.label_for(request.membership.can_manage, match.draft_mode and match.start_date < timezone.localdate()),
        "outcome": outcome,
        "outcome_label": OUTCOME_LABELS.get(outcome, ""),
        "own_points": own_points, "rival_points": rival_points,
        "score_local": split_points(match.result_points)[0] if outcome else None,
        "score_visiting": split_points(match.result_points)[1] if outcome else None,
        "is_future": match.start_date > today,
        "old_match": is_old_match(match),
        "past_match": is_past_match(match),
        "stage_view": UserPreference.match_stage_for(request.user),
        "countdown": stage_countdown(match, today),
        "stage_card": stage_card(match, call, convocados, games, stage_pairs,
                                 competition_for(match).min_call_players, show_names),
        "my_status": my_status,
        "report_emails": ", ".join(admin_emails(request.club)) if call else "",
        "report_already_sent": bool(call and call.report_deliveries.filter(status=ReportDelivery.SENT).exists()),
        "min_call_players": competition_for(match).min_call_players,
        # Regla de fases finales (LAPI 8.2) a la vista donde se decide: apuntados que no la cumplen.
        "finals_minimum": match.club.rules.finals_min_regular if league.applies_finals_rule(match) else 0,
        "finals_call_short": league.finals_shortfall(match, call.players.all()) if call and match.draft_mode and request.membership.can_manage else [],
    })


@club_required
def result_image(request, match_id):
    """imagen vertical (JPEG) con el resultado de un enfrentamiento cerrado, para compartirlo por WhatsApp.

    Solo capitán o gestor (como el botón «Compartir resultado»). 404 si el acta sigue abierta.
    """
    match = space_match(request, match_id)
    if not request.membership.can_manage:
        raise PermissionDenied
    if match.draft_mode:
        raise Http404
    games = list(
        Game.objects.filter(match=match).order_by("n_game")
        .select_related("player_1_local", "player_2_local", "player_1_visiting", "player_2_visiting")
        .prefetch_related("results")
    )
    response = HttpResponse(build_result_jpeg(match, games, match_outcome(match)), content_type="image/jpeg")
    response["Content-Disposition"] = 'inline; filename="resultado-zyra.jpg"'
    response["Cache-Control"] = "private, no-store"
    return response


@club_required
def lineup_image(request, match_id):
    """imagen vertical (JPEG) con las parejas alineadas de un enfrentamiento abierto, para compartirla por WhatsApp.

    Solo capitán o gestor (como el botón de la tarjeta «Parejas»). 404 si el acta está cerrada o no hay parejas.
    """
    match = space_match(request, match_id)
    if not request.membership.can_manage:
        raise PermissionDenied
    games = list(
        Game.objects.filter(match=match).order_by("n_game")
        .select_related("player_1_local", "player_2_local", "player_1_visiting", "player_2_visiting")
    )
    if not match.draft_mode or not lineup_rows(match, games):
        raise Http404
    response = HttpResponse(build_lineup_jpeg(match, games), content_type="image/jpeg")
    response["Content-Disposition"] = 'inline; filename="alineacion-zyra.jpg"'
    response["Cache-Control"] = "private, no-store"
    return response


def availability_context(request, match):
    """Datos de la tarjeta «Disponibilidad» de la ficha: enlace, texto de WhatsApp, respuestas y opciones."""
    url = call_availability.link_url(request, match)
    return {"url": url, "whatsapp": call_availability.whatsapp_url(call_availability.share_text(match, url)),
            "board": call_availability.board(match),
            "open": call_availability.is_open(match), "can_remind": request.membership.is_admin,
            "pending": len(call_availability.pending_players(match))}


def validate_game_for_match(call):
    """Comprueba si se pueden crear los partidos: hace falta una convocatoria cerrada con
    los convocados mínimos de la competición. Devuelve (True, None) o (False, mensaje de error).
    """
    if not call:
        return False, _("No hay convocatoria, así que no se pueden alinear parejas.")
    min_call = competition_for(call.match).min_call_players
    count = call.players.all().count()
    # Con la convocatoria cerrada por debajo del mínimo se alinean las parejas que se puedan formar
    # y el resto queda como «pareja no presentada» (si la competición lo admite).
    short_ok = call.match.club.rules.pair_no_show and count >= 2
    if count < min_call and not short_ok:
        return False, _("Para alinear las parejas hacen falta al menos %(n)s jugadores") % {"n": min_call}
    if call.draft_mode != False:
        return False, _("Cierra la convocatoria para poder alinear las parejas")

    
    return True, None

def _lineup_context(match, call):
    """Lo que necesita el formulario de parejas (``includes/lineup_form.html``) además de sus huecos."""
    rules = competition_for(match)
    return {
        "call": call,
        "match": match,
        "players": call.players.order_by('name', 'last_name'),
        "required_pairs": lineup.required_pairs(call),
        "players_per_lineup": rules.players_per_lineup,
        "pair_points": [rules.points_for(n) for n in range(1, rules.games + 1)],
    }


@spaces.follow_match
@club_manager_required
def create_game_for_match(request, match_id):
    """Crea los partidos (parejas y orden) de un enfrentamiento.

    Solo para administradores del club, con la convocatoria cerrada. Si los partidos
    ya existen, redirige a su edición. En POST valida y guarda la alineación (ver
    match.lineup); en GET muestra create_game.html con los convocados.
    """
    match = club_match(request, match_id)
    call = Call.objects.filter(match=match).first()

    is_valid, error_message = validate_game_for_match(call)
    if not is_valid:
        messages.error(request, error_message)
        return redirect('call_for_match', match_id=match_id)

    if match.games.exists():
        messages.info(request, _("Las parejas ya están alineadas: puedes cambiarlas desde aquí."))
        return redirect('edit_games_match', match_id=match.public_id)

    if request.method == "POST":
        try:
            lineup.create_games(match, lineup.parse_lineup(request.POST.get("ordered_games"), call))
        except lineup.LineupError as e:
            messages.error(request, str(e))
            return redirect('create_game', match_id=match.public_id)
        messages.success(request, _("Parejas alineadas."))
        return redirect('call_for_match', match_id=match.public_id)

    return render(request, "create_game.html", {
        "lineup_slots": range(1, competition_for(match).games + 1), **_lineup_context(match, call),
    })


@spaces.follow_match
@club_manager_required
@require_GET
def suggested_lineup(request, match_id):
    """
    Alineaciones sugeridas (JSON) para rellenar las parejas del formulario de partidos.

    Solo administradores del club y con la convocatoria cerrada. Devuelve
    ``{"lineups": [...]}`` (ver match.report.suggested_lineups) o ``{"error": ...}``
    con estado 400 si no se puede sugerir.
    """
    match = club_match(request, match_id)
    call = Call.objects.filter(match=match).first()
    is_valid, error_message = validate_game_for_match(call)
    if not is_valid:
        return JsonResponse({"error": str(error_message)}, status=400)
    lineups = suggested_lineups(call)
    if not lineups:
        return JsonResponse({"error": _("Hacen falta al menos %(n)s convocados para sugerir una alineación.")
                             % {"n": competition_for(match).players_per_lineup}}, status=400)
    return JsonResponse({"lineups": lineups})


SET_FIELDS = ('set1_local', 'set1_visiting', 'set2_local', 'set2_visiting', 'set3_local', 'set3_visiting')


def _save_result(request, game, result, template):
    """Valida y guarda el resultado de un partido; si hay errores, vuelve al formulario."""
    values = {f: request.POST.get(f, '').strip() for f in SET_FIELDS}
    for field, value in values.items():
        setattr(result, field, value)
    result.retired = request.POST.get('retired') == 'on'
    result.injured_side = request.POST.get('injured_side', '')
    values.update(retired=result.retired, injured_side=result.injured_side)
    try:
        result.full_clean(exclude=['game', 'result', 'retired', 'injured_side'] + list(SET_FIELDS), validate_unique=False)
        result.result = result.determine_winner()
        result.save()
    except ValidationError as e:
        return render(request, template, {"game": game, "result": result, "values": values, "errors": e.messages})

    game.winner = outcomes.winner_of(result.result)
    game.save(update_fields=['winner'])
    messages.success(request, _("Resultado del partido %(n)s guardado.") % {"n": game.n_game})
    return redirect(reverse('call_for_match', args=[game.match.public_id]) + f"#partido-{game.n_game}")


@spaces.follow_game
@club_manager_required
def create_result(request, game_id):
    """Añade el resultado de un partido.

    Solo para administradores del club y con el acta abierta. Si el partido ya tiene
    resultado, redirige a su edición. En POST lo valida y guarda; en GET muestra
    create_result.html.
    """
    game = get_object_or_404(Game.objects.select_related('match__local', 'match__visiting'), public_id=game_id, match__club=request.club)
    if not game.match.draft_mode:
        messages.error(request, _("No se pueden añadir resultados a un enfrentamiento ya confirmado"))
        return redirect('call_for_match', match_id=game.match.public_id)
    if game.results.exists():
        return redirect('edit_result', game_id=game.public_id)

    if request.method == "POST":
        return _save_result(request, game, Result(game=game), "create_result.html")
    return render(request, "create_result.html", {"game": game, "values": {}})


@spaces.follow_game
@club_manager_required
def edit_result(request, game_id):
    """Edita el resultado de un partido.

    Solo para administradores del club y con el acta abierta. En POST lo valida y
    guarda; en GET muestra edit_result.html con los sets actuales.
    """
    game = get_object_or_404(Game.objects.select_related('match__local', 'match__visiting'), public_id=game_id, match__club=request.club)
    match = game.match
    result = get_object_or_404(Result, game=game)

    if not match.draft_mode:
        messages.error(request, _("No se pueden editar los resultados de un enfrentamiento ya confirmado"))
        return redirect('call_for_match', match_id=match.public_id)

    if request.method == "POST":
        return _save_result(request, game, result, "edit_result.html")
    values = {f: '' if getattr(result, f) is None else getattr(result, f) for f in SET_FIELDS}
    values.update(retired=result.retired, injured_side=result.injured_side)
    return render(request, "edit_result.html", {"game": game, "result": result, "values": values})



@spaces.follow_game
@club_manager_required
@require_POST
def delete_result(request, game_id):
    """Borra el resultado de un partido (solo POST, capitán o gestor, con el acta abierta).

    Es la salida del bloqueo por resultados: con algún resultado guardado la convocatoria y las
    parejas de los partidos con resultado no se pueden cambiar; borrando el resultado vuelven a poder.
    Con ``X-Requested-With: XMLHttpRequest`` (static/js/delete-result.js) responde JSON y no deja mensajes:
    la pantalla se limpia sin recargar.
    """
    game = get_object_or_404(Game.objects.select_related('match'), public_id=game_id, match__club=request.club)
    ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"
    if not game.match.draft_mode:
        error = _("No se pueden borrar los resultados de un enfrentamiento ya confirmado")
        if ajax:
            return JsonResponse({"ok": False, "error": str(error)}, status=409)
        messages.error(request, error)
    elif not game.results.exists():
        if ajax:
            return JsonResponse({"ok": True})
        messages.info(request, _("Este partido no tiene resultado."))
    else:
        with transaction.atomic():
            game.results.all().delete()
            game.winner = None
            game.save(update_fields=['winner'])
        if ajax:
            return JsonResponse({"ok": True})
        messages.success(request, _("Resultado del partido %(n)s borrado.") % {"n": game.n_game})
    if request.POST.get("next") == "results":
        return redirect(reverse('enter_results', args=[game.match.public_id]) + f"#partido-{game.n_game}")
    return redirect(reverse('call_for_match', args=[game.match.public_id]) + f"#partido-{game.n_game}")


RESULT_FIELDS = SET_FIELDS


# Lo que devuelve ``_parse_game_results`` para un partido con pareja no presentada.
NO_SHOW_MARK = object()


def _parse_game_results(request, game):
    """
    Casillas de un partido en la pantalla de resultados: ``(valores, resultado o None, errores)``,
    con la casilla de lesión y la pareja lesionada (``retired``, ``injured_side``) y la pareja no
    presentada (``no_show``, SNP; entonces el resultado es ``NO_SHOW_MARK``). Si las seis casillas
    de juegos están vacías y se jugó, el partido no se toca (``resultado`` None y sin errores).
    """
    prefix = f"g{game.n_game}_"
    values = {f: request.POST.get(prefix + f, '').strip() for f in RESULT_FIELDS}
    values["retired"] = request.POST.get(prefix + "retired") == "on"
    values["injured_side"] = request.POST.get(prefix + "injured_side", "")
    values["no_show"] = request.POST.get(prefix + "no_show", "")
    if values["no_show"] not in dict(Game.NO_SHOW_CHOICES) or not game.match.club.rules.pair_no_show:
        values["no_show"] = ""
    if values["no_show"]:
        return values, NO_SHOW_MARK, []
    if not any(values[f] for f in RESULT_FIELDS):
        return values, None, []
    result = game.results.first() or Result(game=game)
    for field in RESULT_FIELDS:
        setattr(result, field, values[field])
    result.retired, result.injured_side = values["retired"], values["injured_side"]
    try:
        result.full_clean(exclude=['game', 'result', 'retired', 'injured_side'] + list(RESULT_FIELDS), validate_unique=False)
        result.result = result.determine_winner()
    except ValidationError as e:
        return values, None, e.messages
    return values, result, []


def _mark_pair_no_show(game, side):
    """
    Marca que la pareja ``side`` (``Game.NO_SHOW_*``) no se presentó a ``game``: se borra su
    resultado y sus jugadores (no jugaron: no cuenta para jugadores ni parejas). El ganador y los
    puntos los pone ``pair_no_show.apply`` al cerrar el acta.
    """
    game.results.all().delete()
    game.no_show, game.winner = side, None
    game.player_1_local = game.player_2_local = game.player_1_visiting = game.player_2_visiting = None
    game.save(update_fields=['no_show', 'winner', 'player_1_local', 'player_2_local',
                             'player_1_visiting', 'player_2_visiting'])


@spaces.follow_match
@club_manager_required
def enter_results(request, match_id):
    """
    «Poner resultados»: los 5 partidos del enfrentamiento en una sola pantalla (H-04).

    Solo capitanes y con el acta abierta. En POST valida todos los partidos con casillas
    rellenas (los vacíos se dejan como estén) y solo guarda si todos son correctos; con
    ``action=close`` y los 5 resultados guardados, cierra además el acta; si no se puede cerrar
    (faltan resultados o la fecha es futura sin confirmar), lo guardado se queda y vuelve a esta
    pantalla con el aviso. En GET muestra los resultados actuales.
    """
    match = club_match(request, match_id)
    if not match.draft_mode:
        messages.error(request, _("No se pueden editar los resultados de un enfrentamiento ya confirmado"))
        return redirect('call_for_match', match_id=match.public_id)
    games = list(match.games.order_by('n_game').prefetch_related('results'))
    if not games:
        messages.error(request, _("Primero hay que alinear las parejas."))
        return redirect('call_for_match', match_id=match.public_id)

    rows = []
    to_save = []
    failed = False
    for game in games:
        result = next(iter(game.results.all()), None)
        if request.method == "POST":
            values, parsed, errors = _parse_game_results(request, game)
            failed = failed or bool(errors)
            if parsed is not None:
                to_save.append((game, parsed))
            elif game.no_show and f"g{game.n_game}_no_show" in request.POST:
                to_save.append((game, None))  # «Sí, se jugó» sin sets: se quita la marca
        else:
            values = {f: '' if result is None or getattr(result, f) is None else getattr(result, f) for f in RESULT_FIELDS}
            values["retired"] = bool(result and result.retired)
            values["injured_side"] = result.injured_side if result else ""
            values["no_show"] = game.no_show
            errors = []
        rows.append({"game": game, "values": values, "errors": errors, "has_result": result is not None or bool(game.no_show), "has_saved_result": result is not None,
                     "prefix": f"g{game.n_game}_"})

    if request.method == "POST" and not failed:
        with transaction.atomic():
            for game, result in to_save:
                if result is NO_SHOW_MARK:
                    _mark_pair_no_show(game, request.POST.get(f"g{game.n_game}_no_show"))
                    continue
                if result is None:
                    game.no_show = ""
                    game.save(update_fields=['no_show'])
                    continue
                result.save()
                game.winner, game.no_show = outcomes.winner_of(result.result), ""
                game.save(update_fields=['winner', 'no_show'])
        if request.POST.get("action") == "close":
            # Si el acta no se puede cerrar, se queda en los resultados para completarlos.
            if do_close_match(request, match):
                return redirect('call_for_match', match_id=match.public_id)
            return redirect('enter_results', match_id=match.public_id)
        messages.success(request, _("Resultados guardados."))
        return redirect('call_for_match', match_id=match.public_id)
    if request.method == "POST":
        messages.error(request, _("Revisa los resultados marcados: no se ha guardado nada."))

    return render(request, "enter_results.html", {
        "match": match, "rows": rows, "is_future": match.start_date > timezone.localdate(),
        "old_match": is_old_match(match),
        "past_match": is_past_match(match),
        # Para el reparto previsto con una pareja no presentada (SNP, 20.2) en result-form.js.
        "no_show_points": [match.club.rules.points_for(g.n_game) for g in games],
        "own_is_local": match.own_is_local,
        "min_close": len(games) == competition_for(match).games,
    })


def calculate_points(games):
    """Suma los puntos de los partidos ganados por cada lado: (puntos_local, puntos_visitante)."""
    points_local = 0
    points_visiting = 0
    
    for g in games:
        if g.winner == outcomes.WINNER_VISITING:
            points_visiting = points_visiting + (g.score or 0)
        elif g.winner == outcomes.WINNER_LOCAL:
            points_local = points_local + (g.score or 0)
    
    return points_local, points_visiting

def determine_match_result(points_local, points_visiting, match=None, games=()):
    """'Victoria Local', 'Victoria Visitante' o 'EMPATE' (valor de Match.POSSIBLE_RESULT) según los puntos.

    En Reto y Play Off no hay empate: si quedan empatados (6-6 en la SNP) gana quien ganó el
    partido de desempate de la competición (el 3 en la SNP).
    """
    result = outcomes.from_points(points_local, points_visiting)
    if result == outcomes.DRAW and match is not None and match.no_draw:
        tiebreak_game = competition_for(match).tiebreak_game
        tiebreak = next((g for g in games if g.n_game == tiebreak_game and g.winner in outcomes.WINNERS), None)
        if tiebreak is not None:
            return outcomes.tiebreak_result(tiebreak.winner)
    return result
   
def valid_close_match(games,match):
    """Comprueba si se puede cerrar el acta: el enfrentamiento sigue abierto y tiene todos los
    partidos de su competición, todos con resultado. Devuelve (True, None) o (False, mensaje de error).
    """
    if match.draft_mode == False:
        return False, _("El acta de este enfrentamiento ya está cerrada.")
    total = competition_for(match).games
    if len(games) < total:
        return False, _("No se pueden cerrar actas, se requieren al menos %(n)s partidos.") % {"n": total}
    
    # Un partido con pareja no presentada no lleva resultado (``match.pair_no_show``).
    missing = [g.n_game for g in games if not g.no_show and not g.results.all()]  # .all() usa el prefetch
    if missing:
        names = [_("Partido %(n)s") % {"n": n} for n in sorted(missing)]
        return False, _("No se puede cerrar el acta: falta el resultado de %(games)s.") % {
            "games": (", ".join(names[:-1]) + _(" y ") + names[-1]) if len(names) > 1 else names[0]}

    return True, None

def close_preview(match):
    """
    Marcador con el que se cerraría el acta de ``match``, sin guardar nada (lo usa la hoja «Cerrar acta» de la app).

    Devuelve ``{"can_close", "reason", "outcome", "own_points", "rival_points", "own_missing", "rival_missing",
    "tiebreak", "rule", "recipients"}``: ``outcome`` es «V», «D» o «E» desde el punto de vista del club (None si no se puede
    cerrar); ``own_missing`` y ``rival_missing`` cuentan las parejas no presentadas de cada equipo; ``tiebreak``
    es True si el empate a puntos lo decide el partido de desempate (Reto y Play Off); ``recipients`` es a
    cuántas cuentas llegaría el correo del resultado (0 si no se envía); ``note`` explica la regla de parejas no
    presentadas que cambia el marcador (cadena vacía si no aplica) y ``rule`` es el caso que se aplica
    (``pair_no_show.rule_kind``).
    """
    games = list(match.games.prefetch_related("results"))
    valid, reason = valid_close_match(games, match)
    data = {"can_close": bool(valid), "reason": "" if valid else str(reason), "outcome": None, "own_points": None,
            "rival_points": None, "own_missing": 0, "rival_missing": 0, "tiebreak": False, "rule": "", "recipients": 0, "note": ""}
    if not valid:
        return data
    competition = competition_for(match)
    forced = pair_no_show.apply(match, games, competition) if competition.pair_no_show else None
    if competition.pair_no_show:
        data["note"] = pair_no_show.explain(match, games)
        data["rule"] = pair_no_show.rule_kind(games)
    points_local, points_visiting = calculate_points(games)
    result = forced or determine_match_result(points_local, points_visiting, match, games)
    own_local = match.own_is_local
    own_points, rival_points = (points_local, points_visiting) if own_local else (points_visiting, points_local)
    if result == outcomes.LOCAL_WIN:
        outcome = "V" if own_local else "D"
    elif result == outcomes.VISITING_WIN:
        outcome = "V" if match.own_is_visiting else "D"
    else:
        outcome = "E"
    data.update(
        outcome=outcome, own_points=own_points, rival_points=rival_points,
        own_missing=sum(1 for g in games if g.no_show in (Game.NO_SHOW_OWN, Game.NO_SHOW_BOTH)),
        rival_missing=sum(1 for g in games if g.no_show in (Game.NO_SHOW_RIVAL, Game.NO_SHOW_BOTH)),
        tiebreak=bool(match.no_draw and points_local == points_visiting and not forced),
        rule=pair_no_show.rule_kind(games) if competition.pair_no_show else "")
    notifies = match.reopened_at is None and not is_old_match(match)
    data["recipients"] = len(result_recipients(match)) if notifies else 0
    return data


def close_warning(preview):
    """Aviso de la web al cerrar el acta con parejas no presentadas (marcador previsto), o cadena vacía si no hace falta."""
    if not preview.get("can_close") or not (preview["own_missing"] or preview["rival_missing"]):
        return ""
    return _("Hay parejas sin presentar (SNP 20.2): el acta se cerrará con %(outcome)s %(own)s-%(rival)s.") % {
        "outcome": OUTCOME_LABELS[preview["outcome"]], "own": preview["own_points"], "rival": preview["rival_points"]}


def close_match_now(match, confirm_future=False, resend_email=False):
    """
    Cierra el acta de ``match`` sin tocar mensajes ni sesión (la usan la web y la API). Devuelve ``(código, mensaje)``:
    ``("closed", resumen)``, ``("invalid", motivo)`` (faltan partidos o resultados, o ya estaba cerrada) o
    ``("future", aviso)`` (la fecha es futura y no llegó ``confirm_future``).

    Exige todos los partidos con resultado. Calcula los puntos y el resultado final; todo o nada.
    """
    games = match.games.prefetch_related("results")

    # Validar si se pueden cerrar las actas
    is_valid, error_message = valid_close_match(games, match)
    if not is_valid:
        return "invalid", error_message

    if match.start_date > timezone.localdate() and not confirm_future:
        return "future", _("La fecha de %(local)s – %(visiting)s es el %(date)s y aún no se ha jugado. "
                           "Comprueba que es el enfrentamiento correcto antes de cerrar el acta.") % {
            "local": match.local_name, "visiting": match.visiting_name, "date": match.start_date.strftime(DATE_FORMAT)}

    # Parejas no presentadas (SNP 20.2): reparto de puntos en cada partido antes de sumarlos.
    games = list(games)
    forced = pair_no_show.apply(match, games, competition_for(match)) if competition_for(match).pair_no_show else None

    # Calcular puntos y actualizar ganadores
    points_local, points_visiting = calculate_points(games)

    # Todo o nada: si algo falla a medias, el acta sigue abierta y se puede volver a cerrar.
    with transaction.atomic():
        # Con el enfrentamiento bloqueado se vuelve a comprobar que sigue abierto: dos cierres a la vez no suman ni avisan dos veces.
        if not Match.objects.select_for_update().get(pk=match.pk).draft_mode:
            return "invalid", _("El acta de este enfrentamiento ya está cerrada.")
        # Dar por finalizado los juegos
        for game in games:
            game.draft_mode = False
            game.save()

        # Determinar el resultado del partido
        match.result = forced or determine_match_result(points_local, points_visiting, match, games)
        match.result_points = f"{points_local}/{points_visiting}"
        match.draft_mode = False
        match.save()
        # Las observaciones del enlace de disponibilidad son texto libre (pueden hablar de salud): al cerrar el acta se borran.
        Availability.objects.filter(match=match).exclude(comment="").update(comment="")

    # Aviso del resultado a los miembros del club; si falla, el acta sigue cerrada y el envío se reintenta.
    notify_match_closed(match, resend=resend_email)

    own_points, rival_points = club_score(match)
    label = OUTCOME_LABELS.get(match_outcome(match), "")
    return "closed", _("Acta cerrada: %(outcome)s %(own)s-%(rival)s") % {
        "outcome": label, "own": own_points, "rival": rival_points}


def do_close_match(request, match):
    """Intenta cerrar el acta de ``match`` y apunta en mensajes lo que ocurra; True si se ha cerrado.

    Exige todos los partidos con resultado y, si la fecha del enfrentamiento es futura, que el
    formulario traiga ``confirm_future`` (las páginas lo envían tras avisar de la fecha y los
    rivales). Calcula los puntos y el resultado final; todo o nada (ver ``close_match_now``).
    """
    code, message = close_match_now(match, confirm_future=bool(request.POST.get("confirm_future")),
                                    resend_email=bool(request.POST.get("resend_email")))
    if code == "closed":
        messages.success(request, message)
        return True
    messages.error(request, message)
    return False


@spaces.follow_match
@club_manager_required
@require_POST
def close_match(request, match_id):
    """Cierra el acta de un enfrentamiento (solo POST, administradores del club).

    Si algo falla (faltan partidos o resultados, o la fecha es futura sin confirmar) avisa y
    vuelve al enfrentamiento; si cierra, se queda en él con el marcador (ver ``do_close_match``).
    """
    match = club_match(request, match_id)
    do_close_match(request, match)
    return redirect('call_for_match', match_id=match.public_id)


@spaces.follow_match
@club_manager_required
@require_POST
def reopen_match(request, match_id):
    """Reabre el acta de un enfrentamiento cerrado para corregirla (solo POST, capitán o gestor).

    El partido y sus parejas vuelven a estar abiertos: se pueden editar los resultados y las
    parejas, o eliminar el enfrentamiento. Mientras está abierto no cuenta en las estadísticas;
    hay que volver a cerrar el acta. Queda anotado quién la reabrió y cuándo.
    """
    match = club_match(request, match_id)
    if match.draft_mode:
        messages.info(request, _("El acta ya estaba abierta."))
        return redirect('call_for_match', match_id=match.public_id)

    with transaction.atomic():
        match.games.update(draft_mode=True)
        match.result, match.result_points, match.draft_mode = outcomes.NONE, outcomes.NONE, True
        match.no_show = ""
        match.reopened_at, match.reopened_by, match.was_closed = timezone.now(), request.user, True
        match.save()
    messages.success(request, _("Acta reabierta. Corrige lo que haga falta y vuelve a cerrarla."))
    return redirect('call_for_match', match_id=match.public_id)


def no_show_score(match, side):
    """(resultado, «local/visitante») de un enfrentamiento en que ``side`` (``Match.NO_SHOW_OWN`` o
    ``NO_SHOW_RIVAL``) no se presentó: el otro equipo gana todos los puntos (3-0 en la LAPI)."""
    total = competition_for(match).total_points
    own_wins = side == Match.NO_SHOW_RIVAL
    local_wins = own_wins == match.own_is_local
    points = (total, 0) if local_wins else (0, total)
    return (outcomes.LOCAL_WIN if local_wins else outcomes.VISITING_WIN), f"{points[0]}/{points[1]}"


@spaces.follow_match
@club_manager_required
@require_POST
def mark_no_show(request, match_id):
    """Marca un enfrentamiento como «No presentado» y cierra su acta (solo POST, capitán o gestor).

    Solo en las competiciones que lo tienen (LAPI), en enfrentamientos competitivos con el acta
    abierta, sea cual sea su fase. ``side`` dice quién no se presentó (``own`` o ``rival``): el
    otro gana todos los puntos. Las parejas y resultados que hubiera se quitan (se guardan en
    ``Match.no_show_backup`` para devolverlos al deshacer), así no cuenta para jugadores ni parejas; la convocatoria se queda pero no cuenta en la asistencia. No envía
    el correo del resultado.
    """
    match = club_match(request, match_id)
    side = request.POST.get("side")
    if not competition_for(match).no_show or match.is_friendly or side not in (Match.NO_SHOW_OWN, Match.NO_SHOW_RIVAL):
        messages.error(request, _("Este enfrentamiento no se puede marcar como no presentado."))
        return redirect('call_for_match', match_id=match.public_id)
    if not match.draft_mode:
        messages.error(request, _("El acta ya está cerrada: reábrela antes de marcarlo como no presentado."))
        return redirect('call_for_match', match_id=match.public_id)

    with transaction.atomic():
        no_show_backup.snapshot(match)  # quitar «No presentado» devuelve las parejas y los resultados
        match.games.all().delete()
        match.result, match.result_points = no_show_score(match, side)
        match.no_show, match.draft_mode = side, False
        match.save()
    messages.success(request, _("Marcado como no presentado: %(team)s.") % {"team": match.no_show_team})
    return redirect('call_for_match', match_id=match.public_id)


@spaces.follow_match
@club_manager_required
@require_POST
def undo_no_show(request, match_id):
    """Quita el «No presentado» de un enfrentamiento (solo POST, capitán o gestor): el acta vuelve
    a estar abierta en la fase en que estaba su convocatoria, con las parejas y resultados que tenía al marcarlo."""
    match = club_match(request, match_id)
    if not match.no_show:
        messages.info(request, _("Este enfrentamiento no está marcado como no presentado."))
        return redirect('call_for_match', match_id=match.public_id)
    with transaction.atomic():
        match.no_show = ""
        match.result, match.result_points, match.draft_mode = outcomes.NONE, outcomes.NONE, True
        match.was_closed = True
        recovered = no_show_backup.restore(match)
        match.save()
    messages.success(request, _("Ya no está marcado como no presentado: el acta vuelve a estar abierta.")
                     + (" " + _("Se han recuperado las parejas y los resultados que había.") if recovered else ""))
    return redirect('call_for_match', match_id=match.public_id)


@spaces.follow_match
@club_manager_required
def edit_game_match(request, match_id):
    """Cambia las parejas y el orden de los partidos ya creados.

    Solo para administradores del club y con el acta abierta. Si aún no hay partidos,
    redirige a crearlos. En POST guarda la nueva alineación; en GET muestra
    edit_game_match.html con la alineación actual.
    """
    match = club_match(request, match_id)

    if not match.draft_mode:
        messages.error(request, _("No se pueden editar los partidos de un enfrentamiento ya confirmado"))
        return redirect('call_for_match', match_id=match_id)

    games = list(Game.objects.filter(match=match).order_by('n_game').prefetch_related('results'))
    if not games:
        return redirect('create_game', match_id=match.public_id)
    call = club_call(request, match__public_id=match_id)

    if request.method == "POST":
        try:
            lineup.update_games(match, lineup.parse_lineup(request.POST.get("ordered_games"), call, match_games=games))
        except lineup.LineupError as e:
            messages.error(request, str(e))
            return redirect('edit_games_match', match_id=match.public_id)
        messages.success(request, _("Parejas actualizadas."))
        return redirect('call_for_match', match_id=match.public_id)

    games_data = [
        {
            'gameId': game.id,
            'n_game': game.n_game,
            'player1Id': game.player_1_local_id or game.player_1_visiting_id,
            'player2Id': game.player_2_local_id or game.player_2_visiting_id,
            # Con resultado, ni la pareja ni su número se pueden cambiar (match.lineup.update_games)
            'result': " ".join(result.score_text for result in game.results.all()),
        }
        for game in games
    ]

    return render(request, "edit_game_match.html", {"games": games_data, **_lineup_context(match, call)})








    

    



    





