"""Vistas de jugadores: alta, lista, ficha, plantilla, cuenta SNP, «Completar equipo» y perfil propio."""
from django.shortcuts import render, redirect, get_object_or_404
from core import ratelimit, spaces
from core.decorators import club_required, club_admin_required, not_while_syncing, club_manager_required
from core.models import Club, Invitation, UserPreference
from .forms import NewOwnPlayerForm, OwnPlayerForm, PlayerEditForm, PlayerForm, SnpAccountForm, with_placeholder
from django.contrib import messages
from match.models import Game
from players.models import Player, SnpAccount, SnpLoginCheck, SnpTeamImport
from core.crypto import DecryptionError
from core.services import AltaError, RemovalError, alta_blocker, dar_de_alta, dar_de_baja, open_matches_with, removal_blocker
from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST
from django.urls import reverse
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy, ngettext
from match.list_extras import choice_chips
from . import claim, copy as player_copy, snp_import, snp_login, snp_requests, snp_service
from .scraper import SnpScrapeError
from core import similarity


# Create your views here.


@spaces.choose_managed_space("choose_space.html", title=gettext_lazy("Crear jugador"),
                            question=gettext_lazy("¿En qué equipo quieres crear el jugador?"), back="list_players")
@club_manager_required
@not_while_syncing
@spaces.team_explicit("list_players")
def create_player(request):
    """
    Alta de un jugador en el equipo propio del club. Solo capitanes (``club_admin_required``).

    GET muestra el formulario. POST lo valida y, si hay jugadores con un nombre igual o
    parecido, vuelve a mostrarlo para que se confirme antes de crearlo. Las peticiones de
    comprobación (``similarity.is_check_request``) responden en JSON si es válido y los
    parecidos, sin crear nada. Al crearlo redirige a la lista de jugadores.
    """
    similar = []
    if request.method == "POST":
        form = PlayerForm(request.POST, request.FILES, club=request.club)
        form.uploader, form.check_only = request.user, similarity.is_check_request(request)
        if form.is_valid():
            # Jugadores con nombre y apellidos iguales o parecidos: se pregunta antes de crearlo.
            similar = similarity.similar_players(request.club, form.cleaned_data['name'], form.cleaned_data['last_name'])
            if similarity.is_check_request(request):
                return JsonResponse({"valid": True, "similar": [str(p) for p in similar]})
            if not similar or similarity.confirmed(request):
                player = form.save(commit=False)
                player.club = request.club
                player.team = request.club.own_team  # save() le copia la categoría del equipo
                player.save()
                return redirect("list_players")
        else:
            if similarity.is_check_request(request):
                return JsonResponse({"valid": False, "similar": []})
            messages.error(request, _("No se ha podido crear el jugador. Revisa los datos."))
    else:
        form = PlayerForm(club=request.club)

    # Agregar clases a cada campo
    for field in form:
        field.field.widget.attrs.update({'class': 'form-control'})

    return render(request, "create_player.html", {
        "form": form,
        "similar": [str(p) for p in similar],
        "own_team": request.club.own_team,
    })


ORDER_FIELDS = {'name', '-name', 'last_name', '-last_name', 'position', '-position', 'snp_score', '-snp_score'}


_POSITION_FILTERS = [(value, label) for value, label in Player.POSITIONS if value != "NONE"]
_HAND_FILTERS = [(value, label) for value, label in Player.HAND if value != "NONE"]


def _chosen(request, param, options):
    """Valor de ``?<param>=`` si es una de ``options`` (lista de (valor, texto)); si no, vacío (sin filtrar)."""
    value = request.GET.get(param, '')
    return value if value in dict(options) else ''


def _filter_chips(request, param, options, current):
    """Chips de un filtro del panel (``choice_chips``) con el texto ya traducido y sin espacios sobrantes."""
    return [{**chip, "label": str(chip["label"]).strip()} for chip in choice_chips(request, param, options, current)]


def _roster_positions(players):
    """Jugadores del equipo por posición, ``[(texto, n)]`` sin las posiciones vacías (cifras de la portada)."""
    counts = dict(players.filter(in_team=True).values_list('position').annotate(n=Count('pk')))
    return [(str(label).strip(), counts[value]) for value, label in _POSITION_FILTERS if counts.get(value)]


@spaces.management_view
@club_required
def list_players(request):
    """
    Lista de jugadores del club con orden (``order_by``) y filtros por posición (``pos``) y mano (``hand``).
    Se envían todos y la búsqueda en vivo y la paginación (30 por página) las hace
    ``static/js/player-selector.js``, igual que en las convocatorias. Requiere pertenecer al club
    (``club_required``). Por defecto solo se listan los del equipo; los capitanes pueden elegir «Incluir fuera
    del equipo» (``team=0``) para ver también a los que ya no están en el equipo (al final) y el estado del
    botón «Completar equipo». Quien gestiona también un equipo de otra competición ve «Copiar de SNP / LAPI»
    (``players.copy``).
    """
    order_by = request.GET.get('order_by', 'name')
    if order_by not in ORDER_FIELDS:
        order_by = 'name'
    position = _chosen(request, 'pos', _POSITION_FILTERS)
    hand = _chosen(request, 'hand', _HAND_FILTERS)

    # Interruptor «solo mi equipo»: marcado por defecto; el panel envía team=0 al elegir «Incluir fuera del equipo».
    # Solo los capitanes pueden verlo desmarcado (el resto nunca ve a los que ya no están).
    only_team = request.GET.get('team', '1') != '0'
    everyone = Player.objects.filter(club=request.club)
    players = everyone
    if request.membership.can_manage and not only_team:
        players = players.order_by('-in_team', order_by)
    else:
        players = players.filter(in_team=True).order_by(order_by)
    if position:
        players = players.filter(position=position)
    if hand:
        players = players.filter(skillfull_hand=hand)
    players = list(players.select_related('copied_from__club'))
    can_manage = request.membership.can_manage
    position_label = str(dict(_POSITION_FILTERS).get(position, "")).strip()

    context = {
        'players': players,
        'team_players': [p for p in players if p.in_team],
        'other_players': [p for p in players if not p.in_team],
        'order_by': order_by,
        'only_team': only_team,
        'roster_total': everyone.filter(in_team=True).count(),
        'roster_positions': _roster_positions(everyone),
        'filter_scope': [label for label in (
            position_label or _("Todas las posiciones"), str(dict(_HAND_FILTERS).get(hand, "")).strip(),
            _("Incluye fuera del equipo") if can_manage and not only_team else "") if label],
        'space_options': [{'label': f"{item['club'].name} · {item['name']}", 'active': item['active'],
                           'url': choice_chips(request, 'en', [(item['code'], '')], None)[0]['url']}
                          for item in request.space_switcher],
        'filters_count': (order_by != 'name') + bool(position) + bool(hand) + (can_manage and not only_team),
        'order_chips': _filter_chips(request, 'order_by', [('', _("Nombre")), ('-snp_score', "SNP")],
                                    order_by if order_by == '-snp_score' else ''),
        'position_chips': _filter_chips(request, 'pos', [('', _("Todas"))] + _POSITION_FILTERS, position),
        'hand_chips': _filter_chips(request, 'hand', [('', _("Todas"))] + _HAND_FILTERS, hand),
        'team_chips': _filter_chips(request, 'team', [('', _("Solo mi equipo")), ('0', _("Incluir fuera del equipo"))],
                                   '' if only_team else '0'),
        # «Copiar de SNP / LAPI» y las fichas copiadas que esperan a que su jugador acepte.
        'copy_sources': player_copy.managed_pairs(request),
        'copy_offer': _copy_offer(request),
        'pending_copies': set(Invitation.objects.pending().filter(club=request.club, player__user__isnull=True)
                              .values_list('player_id', flat=True)) if can_manage else set(),
    }
    if request.membership.is_admin:
        context.update(_complete_team_context(request.club))
        context['snp_update_tip'] = _snp_update_tip_visible(request)
    return render(request, 'list_players.html', context)


def _copy_offer(request):
    """
    Equipo de otra competición desde el que ofrecer copiar jugadores (SNP → LAPI o LAPI → SNP), o None
    si ya se copió alguno al club activo (el aviso desaparece) o no hay de dónde copiar.
    """
    if Player.objects.filter(club=request.club, copied_from__isnull=False).exists():
        return None
    sources = player_copy.managed_pairs(request)
    return {"club": sources[0]} if sources else None


def _snp_update_tip_visible(request):
    """
    Si Jugadores muestra «¿Han llegado jugadores nuevos?»: solo mientras esta temporada no se haya
    completado el equipo (``web_import_done``), Zyra no haya atendido una petición y el capitán no lo
    haya cerrado. Vuelve al empezar la temporada siguiente.
    """
    club = request.club
    if snp_import.web_import_done(club) or snp_requests.fulfilled_this_season(club):
        return False
    return not UserPreference.snp_update_tip_closed(request.user, snp_import.season_window_start())


def _complete_team_context(club):
    """Estado del botón «Completar equipo» (solo con cuenta SNP; una sola vez y, tras varios fallos, oculto)."""
    if not SnpAccount.objects.filter(club=club).exists():
        return {}
    done = snp_import.web_import_done(club)
    active = snp_import.active_import(club)
    return {
        'snp_import_enabled': True,
        'snp_import': active,
        'snp_import_changes': bool(active) and snp_import.has_changes(active),
        'snp_import_done': done is not None,
        'snp_import_blocked': snp_import.web_blocked(club) and not active,
        'snp_import_wait': snp_import.search_limit(club),
        'snp_service_off': not snp_service.is_enabled(),
        'snp_update_request': snp_requests.open_request(club),
        # «¿Es el mismo jugador?»: jugadores sin puntos SNP a los que asignar un nombre nuevo de SNP.
        'same_options': snp_import.same_player_options(club) if active and active.to_add else [],
        'has_doubtful': bool(active and any(e.get("doubtful_id") for e in active.to_add)),
    }

def _warn_open_matches(request, match_ids):
    """Avisa de cuántos enfrentamientos abiertos se quedan con huecos en la convocatoria o la alineación tras una baja."""
    if match_ids:
        messages.warning(request, ngettext(
            "La baja deja huecos en %(n)s enfrentamiento abierto: revisa su convocatoria y su alineación.",
            "La baja deja huecos en %(n)s enfrentamientos abiertos: revisa sus convocatorias y alineaciones.",
            len(match_ids)) % {"n": len(match_ids)})


@spaces.follow_player
@club_manager_required
def edit_player(request, player_id):
    """
    Edición de un jugador del club, foto incluida. Solo capitanes. GET muestra el
    formulario; POST lo guarda si es válido y redirige a la lista de jugadores.
    """
    player = get_object_or_404(Player, public_id=player_id, club=request.club)
    form = PlayerEditForm(request.POST or None, request.FILES or None, instance=player)
    form.uploader = request.user
    if request.method == "POST":
        if form.is_valid():
            was_in_team = Player.objects.filter(pk=player.pk, in_team=True).exists()
            leaving = was_in_team and not form.cleaned_data.get('in_team')
            joining = not was_in_team and form.cleaned_data.get('in_team')
            blocker = removal_blocker(player, request.user) if leaving else (alta_blocker(player) if joining else None)
            if blocker:
                form.add_error('in_team', blocker)
                player.in_team = was_in_team  # el formulario ya lo había cambiado en memoria; no se ha guardado
            else:
                affected = open_matches_with([player.pk]) if leaving else set()
                with transaction.atomic():
                    form.save()
                    if leaving:
                        # Una baja con cuenta enlazada es echar del equipo (membresía y convocatorias abiertas).
                        dar_de_baja(form.instance, request.user, request.build_absolute_uri('/'))
                    elif joining and dar_de_alta(form.instance, request.user, request.build_absolute_uri('/')):
                        messages.success(request, _("%(player)s vuelve a la plantilla y le hemos enviado una invitación para que recupere su acceso al equipo.")
                                         % {"player": form.instance.short_name})
                if leaving:
                    _warn_open_matches(request, affected)
                    _warn_if_roster_empty(request)
                return redirect('list_players')

    context = {
        'player': player,
        'form': form,
        'positions': with_placeholder(Player.POSITIONS),
        'hands': with_placeholder(Player.HAND),
        'assignable': claim.assignable_members(player) if request.membership.is_admin else [],
    }
    return render(request, 'edit_player.html', context)


def _games_played(player):
    """Número de partidos (de cualquier enfrentamiento) en los que ha jugado ``player``."""
    return Game.objects.filter(
        Q(player_1_local=player) | Q(player_2_local=player) |
        Q(player_1_visiting=player) | Q(player_2_visiting=player)
    ).count()


@spaces.follow_player
@club_manager_required
def delete_player(request, player_id):
    """
    Elimina un jugador que nunca ha jugado, tras avisar de que se borran sus convocatorias y advertencias.
    Una ficha que ha jugado algún partido no se elimina (se borrarían sus partidos de las estadísticas del equipo y
    de sus compañeros): se da de baja (``in_team``). Tampoco una ficha de una cuenta (``user`` o ``past_user``).
    """
    player = get_object_or_404(Player, public_id=player_id, club=request.club)
    if player.user_id or player.past_user_id:
        # Una ficha de una cuenta (actual o anterior) lleva sus estadísticas: se da de baja, no se elimina.
        messages.error(request, _("Esta ficha es de una cuenta y no se puede eliminar para no borrar sus estadísticas. "
                                  "Desmarca «En el equipo» para sacarla de la plantilla."))
        return redirect("edit_player", player_id=player.public_id)
    if _games_played(player):
        messages.error(request, _("Este jugador ha jugado partidos y no se puede eliminar para no borrarlos de las "
                                  "estadísticas del equipo y de sus compañeros. Desmarca «En el equipo» para sacarlo de la plantilla."))
        return redirect("edit_player", player_id=player.public_id)
    if request.method == "POST":
        name = str(player)
        player.delete()
        messages.success(request, _("Jugador «%(name)s» eliminado.") % {"name": name})
        return redirect("list_players")

    return render(request, "confirm_delete.html", {
        "player": player,
        "calls": player.calls.count(),
        "penalties": player.penalties.count(),
    })


@spaces.follow_player
@club_required
def show_player(request, player_id):
    """
    Enlace histórico de la ficha de un jugador: la ficha es una sola, la de Estadísticas › Jugador
    (perfil arriba y estadísticas debajo), así que redirige a ella. Requiere pertenecer al club.
    """
    player = get_object_or_404(Player, public_id=player_id, club=request.club)
    return redirect(player_sheet_url(player))


def player_sheet_url(player):
    """URL de la ficha única del jugador (Estadísticas › Jugador)."""
    return f"{reverse('player_statistics')}?player={player.public_id}"


def _warn_if_roster_empty(request):
    """Avisa (sin impedirlo) de que la baja ha dejado al club sin jugadores en el equipo."""
    if not Player.objects.filter(club=request.club, in_team=True).exists():
        messages.warning(request, _("Te has quedado sin jugadores en la plantilla. Vuelve a darlos de alta "
                                    "para poder convocarlos."))


def _ids(request, key):
    """Ids enteros enviados en ``key`` (los que no son números se ignoran)."""
    return {int(i) for i in request.POST.getlist(key) if i.isdigit()}


@club_manager_required
@spaces.team_explicit("manage_roster", checked_in_view=True)
def manage_roster(request):
    """
    Altas y bajas de la plantilla del equipo.

    El formulario envía solo los cambios (``join``: pasan a alta, ``leave``: pasan a baja) y el
    equipo al que se refieren (``team``). Si el equipo no es el activo, o el envío no lo trae
    (una página abierta antes de este cambio), no se toca nada: así una página antigua o abierta
    en otra pestaña no puede dar de baja a nadie en un equipo que no estaba viendo.
    """
    players = Player.objects.filter(club=request.club).order_by('name', 'last_name')

    if request.method == "POST":
        if request.POST.get("team") != str(request.club.public_id):
            messages.error(request, _("La plantilla que estabas viendo ya no es la del equipo activo. "
                                      "No se ha guardado ningún cambio: revisa los datos y vuelve a intentarlo."))
            return redirect('manage_roster')
        join_ids = _ids(request, 'join')
        leave_ids = _ids(request, 'leave') - join_ids
        with transaction.atomic():
            joined = 0
            # Dar de alta a quien dejó una cuenta es invitarla por email a volver; si ya tiene otro equipo, no se puede.
            for joining in players.filter(id__in=join_ids, in_team=False):
                try:
                    if dar_de_alta(joining, request.user, request.build_absolute_uri('/')):
                        messages.success(request, _("%(player)s vuelve a la plantilla y le hemos enviado una invitación para que recupere su acceso al equipo.")
                                         % {"player": joining.short_name})
                    joined += 1
                except AltaError as exc:
                    messages.error(request, str(exc))
            # Las altas quitan la fecha de baja salvo en quien salió del club con su cuenta (conserva el día).
            players.filter(id__in=join_ids, in_team=True, past_user__isnull=True).update(left_on=None)
            left = 0
            affected = set()
            # Dar de baja a quien tiene cuenta es echarlo del equipo; el capitán no se puede dar de baja.
            for leaving in players.filter(id__in=leave_ids, in_team=True):
                try:
                    affected |= open_matches_with([leaving.pk])
                    dar_de_baja(leaving, request.user, request.build_absolute_uri('/'))
                    left += 1
                except RemovalError as exc:
                    messages.error(request, str(exc))
            players.filter(id__in=leave_ids, in_team=False, left_on__isnull=True).update(left_on=timezone.localdate())
        if joined or left:
            joined_text = ngettext("%(n)s alta", "%(n)s altas", joined) % {"n": joined}
            left_text = ngettext("%(n)s baja", "%(n)s bajas", left) % {"n": left}
            messages.success(request, _("Plantilla actualizada: %(joined)s y %(left)s.") % {"joined": joined_text, "left": left_text})
            if left:
                _warn_open_matches(request, affected)
                _warn_if_roster_empty(request)
        else:
            messages.info(request, _("No había cambios que guardar."))
        return redirect('manage_roster')

    return render(request, 'manage_roster.html', {
        'players': players,
        'in_team_count': sum(p.in_team for p in players),
    })


@spaces.follow_space
@club_admin_required
@spaces.team_explicit("snp_account", checked_in_view=True)
def snp_account(request):
    """
    Cuenta SNP del capitán: con ella se descargan cada semana los puntos SNP de los jugadores.
    Con la cuenta guardada se muestra una tarjeta con el usuario y la contraseña oculta; el
    formulario solo aparece al pulsar «Editar» (``?edit=1``), si todavía no hay cuenta o si
    lo enviado no es válido.

    Con ``?en=snp`` (así la abren la app y el recordatorio por correo) cambia antes al equipo de esa competición: la sesión
    del navegador puede tener activo el de LAPI. En un equipo de una competición sin SNP no se guarda ni se busca nada.
    """
    if not request.club.rules.has_snp:
        messages.error(request, _("La cuenta SNP es solo para equipos de SNP. Cambia a tu equipo de SNP para conectarla."))
        return redirect("home")
    account = SnpAccount.objects.filter(club=request.club).first()
    username = None
    if account:
        try:
            username = account.username
        except DecryptionError:
            if request.method != "POST":
                messages.error(request, _("No se ha podido leer la cuenta guardada (¿ha cambiado la clave de cifrado?). Vuelve a introducirla."))
    # SNP rechazó esta cuenta y no se ha tocado desde entonces: hay que escribir la contraseña de nuevo
    # (dejarla vacía mantendría la que SNP no aceptó) y, al guardar, se vuelve a buscar el equipo sola.
    must_retype = account is not None and snp_import.account_unchanged_after_failure(request.club)
    # Abierta desde la app (SNP apagado en ella): al guardar se lanza la búsqueda del equipo y se invita a volver a la app.
    from_app = (request.POST.get("from") or request.GET.get("from")) == "app"
    if request.method == "POST":
        stale = _stale_team_form(request, "snp_account")
        if stale:
            return stale
        form = SnpAccountForm(request.POST, has_password=account is not None and not must_retype)
        if form.is_valid():
            account = account or SnpAccount(club=request.club)
            new_password = form.cleaned_data["password"]
            unchanged = bool(account.pk and not account.team_id and username == form.cleaned_data["username"]
                             and (not new_password or _same_password(account, new_password)))
            if unchanged and must_retype:
                form.add_error("password", _("Es la misma contraseña que SNP no aceptó. Escribe la correcta."))
            elif unchanged and from_app:
                # Datos ya guardados (otro intento anterior): desde la app se sigue igual, lanzando la búsqueda y volviendo.
                return _app_done(request)
            elif unchanged:
                messages.info(request, _("No has cambiado ningún dato de la cuenta SNP."))
                return redirect("snp_account")
            else:
                account.username = form.cleaned_data["username"]
                if new_password:
                    account.password = new_password
                # El equipo ya no se pide: si la cuenta tiene varios, se elige por el nombre del equipo del club.
                account.team_id = ""
                account.updated_by = request.user
                account.save()
                # Datos corregidos: el capitán vuelve a poder lanzar «Sincronizar datos» aunque hubiera fallado varias veces.
                Club.objects.filter(pk=request.club.pk).update(snp_import_failures=0)
                if from_app:
                    return _app_done(request)
                if must_retype:
                    team_import, wait = snp_import.retry_after_account_fix(request.club, request.user)
                    if team_import:
                        messages.success(request, _("Cuenta SNP guardada. Estamos comprobándola con SNP y trayendo tu equipo."))
                        if team_import.auto_confirm:
                            return redirect("complete_team_welcome", import_id=team_import.public_id)
                        return redirect("list_players")
                    if wait:
                        messages.success(request, _("Cuenta SNP guardada. Podrás volver a buscar tu equipo a partir del %(date)s.")
                                         % {"date": f"{timezone.localtime(wait):%d/%m/%Y %H:%M}"})
                        return redirect("home")
                    messages.success(request, _("Cuenta SNP guardada."))
                    return redirect("home")
                messages.success(request, _("Cuenta SNP guardada. Los puntos se actualizarán los lunes, martes y miércoles por la mañana."))
                return redirect("snp_account")
    else:
        initial = {"username": username} if account else {}
        form = SnpAccountForm(initial=initial, has_password=account is not None and not must_retype)
    editing = account is None or username is None or request.method == "POST" or request.GET.get("edit") == "1"
    return render(request, "snp_account.html", {
        "form": form, "account": account, "username": username, "editing": editing, "from_app": from_app,
        "failure_text": _search_failure_text(request.club) if account else "",
        "card_url": reverse("snp_account") + ("?from=app" if from_app else ""),  # «Cancelar» al cambiar una cuenta ya guardada
    })


def _app_done(request):
    """
    Cuenta guardada viniendo de la app: lanza la búsqueda y enseña «Volver a la app». Sin la barra de sincronización de la web,
    que ya se ve en la app y cuyo «Cancelar» pararía la búsqueda recién lanzada.
    """
    return render(request, "snp_app_done.html", {"started": _start_app_search(request), "sync_running": None})


def _search_failure_text(club):
    """Por qué falló la última búsqueda del equipo en SNP, para «Cuenta SNP»; vacío si no ha fallado (o la canceló el capitán)."""
    failed = snp_import.failed_web_import(club)
    if failed is None or failed.status != SnpTeamImport.ERROR:
        return ""
    return snp_import.friendly_message(failed.error_kind, failed.message)


def _start_app_search(request):
    """
    Tras guardar la cuenta SNP desde la web que abre la app: lanza la búsqueda del equipo (se confirma sola, como en el alta)
    si se puede ahora (SNP encendido, sin otra en curso, sin hacerla ya ni límite). Devuelve True si se ha puesto en marcha;
    la app, al volver, enseña el avance en el Inicio (``snp_welcome``).
    """
    club = request.club
    if (not snp_service.is_enabled() or snp_import.web_import_done(club) or snp_import.web_blocked(club)
            or snp_import.active_import(club) or snp_import.search_limit(club)):
        return False
    snp_import.start_search(club, request.user, auto_confirm=True)
    return True


def _stale_team_form(request, back):
    """Atajo de ``spaces.stale_team_form``: aviso y redirección si el formulario no es del equipo activo, o None."""
    return spaces.stale_team_form(request, back)


def _same_password(account, password):
    """True si ``password`` es la contraseña SNP ya guardada (si no se puede leer, cuenta como distinta)."""
    try:
        return account.password == password
    except DecryptionError:
        return False


@club_admin_required
@require_POST
@spaces.team_explicit("snp_account", checked_in_view=True)
def snp_account_delete(request):
    """Borra la cuenta SNP del club. Solo capitanes y por POST y del equipo de la página; vuelve a la página de la cuenta SNP."""
    stale = _stale_team_form(request, "snp_account")
    if stale:
        return stale
    SnpAccount.objects.filter(club=request.club).delete()
    messages.success(request, _("Cuenta SNP borrada."))
    return redirect("snp_account")


# ---------- Comprobar la cuenta SNP antes de crear el club ----------

SNP_CHECK_LIMIT, SNP_CHECK_WINDOW = 6, 10 * 60


@require_POST
def snp_login_check(request):
    """
    Pide comprobar el usuario y la contraseña de SNP del formulario de registro (abierto a quien aún no tiene
    cuenta). Responde ``{"status": ...}``: ``pending`` con el ``id`` por el que preguntar, ``skipped`` si SNP está apagado
    (no hay nada que comprobar) o ``limited`` (429) si se pide demasiado desde la misma IP. No guarda nada salvo la
    cola cifrada de ``SnpLoginCheck`` (se borra al atenderla).
    """
    username, password = request.POST.get("username", "").strip(), request.POST.get("password", "")
    if not username or not password:
        return JsonResponse({"status": "invalid"}, status=400)
    if not snp_service.is_enabled():
        return JsonResponse({"status": "skipped"})
    if ratelimit.too_many(request, "snp-login-check", SNP_CHECK_LIMIT, SNP_CHECK_WINDOW):
        return JsonResponse({"status": "limited"}, status=429)
    check = snp_login.start(username, password)
    return JsonResponse({"status": check.status, "id": check.public_id})


@require_GET
def snp_login_check_status(request, check_id):
    """Resultado de una comprobación pedida con ``snp_login_check``: ``pending``, ``ok``, ``rejected`` o ``down``."""
    check = get_object_or_404(SnpLoginCheck, public_id=check_id)
    return JsonResponse({"status": snp_login.current(check).status})


# ---------- «Completar equipo» con los jugadores de SNP ----------

# Aviso tras traer jugadores de SNP: llegan sin posición en pista.
POSITION_NOTICE = gettext_lazy(
    "Jugadores añadidos. SNP no indica en qué lado juega cada uno, así que su posición ha quedado vacía. "
    "Cuando puedas, edítalos y elige la de cada uno: así las parejas y las alineaciones te saldrán mejor."
)

# Tras varios fallos seguidos de «Completar equipo»: la opción se oculta y el personal revisa el proceso.
BLOCKED_NOTICE = gettext_lazy(
    "«Completar equipo» ha fallado varias veces, así que ya no se ofrece. Hemos avisado al administrador "
    "de Zyra para que revise el proceso; no hace falta que hagas nada más."
)


def _web_import_closed(request):
    """
    True (y deja un mensaje) si la web ya no ofrece «Completar equipo» al club: porque ya se hizo
    una vez o porque ha fallado varias veces y se avisó al personal.
    """
    if snp_import.web_import_done(request.club):
        messages.error(request, _("Esta temporada ya has completado el equipo desde SNP. Los puntos se siguen actualizando solos cada semana."))
        return True
    if snp_import.web_blocked(request.club):
        messages.error(request, BLOCKED_NOTICE)
        return True
    return False


@club_admin_required
@require_POST
@spaces.team_explicit("list_players", checked_in_view=True)
def complete_team_start(request):
    """
    Lanza en segundo plano la búsqueda de «Completar equipo». Solo capitanes y por POST.
    Hace falta cuenta SNP; no se lanza si ya se completó una vez, está bloqueado por fallos, hay otra en curso o se
    han hecho demasiadas búsquedas seguidas (snp_import.search_limit).

    Desde la portada (``from=home``, botón «Reintentar» tras un fallo en el alta del club) se comporta como en
    el alta: confirma sola lo encontrado y lleva a la espera de «Trayendo tu equipo». Si no, redirige a la
    lista de jugadores, que va preguntando el estado.
    """
    from_home = request.POST.get("from") == "home"
    back = "home" if from_home else "list_players"
    stale = _stale_team_form(request, back)
    if stale:
        return stale
    if not SnpAccount.objects.filter(club=request.club).exists():
        messages.error(request, _("Primero registra la cuenta SNP del capitán."))
        return redirect("snp_account")
    if not snp_service.is_enabled():
        messages.error(request, snp_service.UNAVAILABLE_MESSAGE)
        return redirect(back)
    if ratelimit.too_many_user(request, "complete-team", 10, 60 * 60):
        return render(request, "429.html", status=429)
    if _web_import_closed(request) or snp_import.active_import(request.club):
        return redirect(back)
    if snp_import.account_unchanged_after_failure(request.club):
        messages.error(request, _("SNP no aceptó el usuario o la contraseña. Cámbialos en la cuenta SNP antes de volver a intentarlo."))
        return redirect("snp_account")
    wait = snp_import.search_limit(request.club)
    if wait:
        messages.error(request, _("Has buscado tu equipo en SNP varias veces seguidas. Para no saturar SNP, "
                                  "podrás volver a intentarlo a partir del %(date)s.")
                       % {"date": f"{timezone.localtime(wait):%d/%m/%Y %H:%M}"})
        return redirect(back)
    team_import = snp_import.start_search(request.club, request.user, auto_confirm=from_home)
    if from_home:
        return redirect("complete_team_welcome", import_id=team_import.public_id)
    return redirect("list_players")


@club_admin_required
@require_POST
@spaces.team_explicit("home")
def snp_update_request(request):
    """
    «Pedir actualización a Zyra»: el capitán pide al personal que complete el equipo desde SNP. Solo
    capitanes y por POST, con una nota opcional (``note``). Si ya hay una petición abierta no crea otra.
    Vuelve a la portada (``from=home``) o a la lista de jugadores.
    """
    back = "home" if request.POST.get("from") == "home" else "list_players"
    _req, created = snp_requests.create_request(request.club, request.user, request.POST.get("note", ""))
    if created:
        messages.success(request, _("Petición enviada. Zyra actualizará tu equipo desde SNP en cuanto pueda."))
    else:
        messages.info(request, _("Ya tienes una petición abierta: Zyra la está revisando."))
    return redirect(back)


@club_admin_required
@require_POST
def dismiss_snp_update_tip(request):
    """El capitán cierra el aviso «¿Han llegado jugadores nuevos?» de Jugadores hasta la próxima temporada (solo POST)."""
    UserPreference.objects.update_or_create(user=request.user, defaults={"snp_update_tip_dismissed_at": timezone.now()})
    return redirect("list_players")


@club_admin_required
def complete_team_status(request, import_id):
    """Estado en JSON de una búsqueda de «Completar equipo» (lo consulta la lista). Solo capitanes."""
    team_import = get_object_or_404(SnpTeamImport, public_id=import_id, club=request.club)
    data = {"status": team_import.status, "message": team_import.message, "redirect": "",
            "progress": team_import.progress, "stage": team_import.stage}
    if team_import.status == SnpTeamImport.ERROR and team_import.error_kind in (SnpScrapeError.ACCOUNT, SnpScrapeError.TEAM):
        data["redirect"] = reverse("complete_team_failed", args=[team_import.public_id])
    return JsonResponse(data)


@club_admin_required
@require_GET
def sync_status(request):
    """
    Estado en JSON de la sincronización con SNP en curso del club, para la barra de progreso de toda la
    web (``static/js/sync-progress.js``). ``active`` es False cuando ya no hay ninguna en marcha: la
    página se recarga para ver el resultado (hecha, con error o cancelada). Solo capitanes.
    """
    current = snp_import.active_import(request.club)
    if current is None or current.status != SnpTeamImport.RUNNING:
        return JsonResponse({"active": False})
    return JsonResponse({"active": True, "progress": current.progress, "stage": current.stage or _("En cola")})


@club_admin_required
@require_GET
def complete_team_failed(request, import_id):
    """
    Lleva al capitán a donde puede arreglar el fallo de «Completar equipo», con el motivo:
    a la cuenta SNP si SNP no acepta la cuenta, o a la edición de su equipo si no se
    encuentran jugadores. Solo capitanes.
    """
    team_import = get_object_or_404(SnpTeamImport, public_id=import_id, club=request.club, status=SnpTeamImport.ERROR)
    reason = _("No se ha podido leer el equipo de SNP: %(message)s") % {"message": snp_import.friendly_message(team_import.error_kind, team_import.message)}
    own = request.club.own_team
    if team_import.error_kind == SnpScrapeError.TEAM and own:
        hint = _("Comprueba que la configuración de tu equipo es correcta, sobre todo la nacionalidad: decide en qué país de SNP se buscan tus jugadores.")
        destination = reverse("edit_team", args=[own.public_id])
    elif team_import.error_kind == SnpScrapeError.ACCOUNT:
        hint = _("Revisa el usuario, la contraseña y el equipo de tu cuenta SNP.")
        destination = reverse("snp_account") + "?edit=1"
    else:
        hint = _("Comprueba que la configuración de tu equipo es correcta.")
        destination = reverse("list_players")
    messages.error(request, f"{reason} {hint}")
    if snp_import.web_blocked(request.club):
        messages.warning(request, BLOCKED_NOTICE)
    return redirect(destination)


@club_admin_required
@require_POST
def complete_team_confirm(request, import_id):
    """
    Confirma una búsqueda de «Completar equipo» lista para confirmar: crea los jugadores
    nuevos y actualiza los puntos SNP de los que ya estaban. Solo capitanes y por POST;
    solo si no se completó ya desde la web. Los nombres que el capitán asigna a un jugador que ya
    estaba («¿Es el mismo jugador?», ``same_<n>``) no se crean. Redirige a la lista de jugadores.
    """
    team_import = get_object_or_404(SnpTeamImport, public_id=import_id, club=request.club, source=SnpTeamImport.WEB)
    if team_import.status != SnpTeamImport.READY or not snp_import.has_changes(team_import) or _web_import_closed(request):
        return redirect("list_players")
    # «¿Es el mismo jugador?»: same_<n> es el id del jugador que el capitán eligió para el n-ésimo nombre nuevo.
    same = {}
    for n, entry in enumerate(team_import.to_add):
        value = request.POST.get(f"same_{n}", "")
        if value.isdigit():
            same[entry["snp_name"]] = int(value)
    team_import = snp_import.confirm(team_import, same=same)
    messages.success(request, _("Equipo completado: %(message)s") % {"message": team_import.message})
    if team_import.created_players:
        messages.info(request, POSITION_NOTICE)
    return redirect("list_players")


@club_admin_required
@require_POST
def complete_team_cancel(request, import_id):
    """Cancela la búsqueda de «Completar equipo» en curso o pendiente. Solo capitanes y por POST."""
    SnpTeamImport.objects.filter(
        public_id=import_id, club=request.club, source=SnpTeamImport.WEB, status__in=[SnpTeamImport.RUNNING, SnpTeamImport.READY],
    ).update(status=SnpTeamImport.CANCELLED)
    return redirect("home" if request.POST.get("from") == "home" else "list_players")


@club_admin_required
@require_GET
def complete_team_welcome(request, import_id):
    """
    Equipo traído de SNP al registrar el club. Mientras se busca, muestra una espera que va
    preguntando el estado; al terminar lleva al capitán a «¿Quién eres en el equipo?» para
    que enlace su cuenta a su jugador; si falla, explica el motivo y cómo seguir. Solo capitanes.
    """
    team_import = get_object_or_404(SnpTeamImport, public_id=import_id, club=request.club, source=SnpTeamImport.WEB)
    if team_import.status == SnpTeamImport.DONE:
        messages.success(request, _("¡Tu equipo ya está en Zyra! %(message)s") % {"message": team_import.message})
        if own_player(request):
            return redirect("list_players")
        return redirect(reverse("my_player") + f"?{WELCOME_PARAM}=1")
    own = request.club.own_team
    fix_team = team_import.error_kind == SnpScrapeError.TEAM and own
    kind = team_import.error_kind
    account_form = None
    if kind == SnpScrapeError.ACCOUNT and SnpAccount.objects.filter(club=request.club).exists():
        # El usuario se corrige aquí mismo: la contraseña siempre se escribe de nuevo.
        try:
            username = request.club.snp_account.username
        except DecryptionError:
            username = ""
        account_form = SnpAccountForm(initial={"username": username}, has_password=False)
    titles = {SnpScrapeError.ACCOUNT: _("El usuario o la contraseña de SNP no son correctos"),
              SnpScrapeError.DOWN: _("SNP no responde ahora mismo")}
    can_retry = not (snp_import.web_blocked(request.club) or snp_import.search_limit(request.club)
                     or not snp_service.is_enabled() or snp_import.account_unchanged_after_failure(request.club))
    return render(request, "complete_team_welcome.html", {
        "team_import": team_import,
        "team_fix_url": reverse("edit_team", args=[own.public_id]) if fix_team else "",
        "failure_title": titles.get(kind, _("No hemos podido traer tu equipo")),
        "failure_text": snp_import.friendly_message(kind, team_import.message) if team_import.status == SnpTeamImport.ERROR else "",
        "account_form": account_form,
        "can_retry": can_retry and kind == SnpScrapeError.DOWN,
    })


# ---------- Perfil del propio jugador ----------

# «¿Quién eres en el equipo?» recién traído el equipo de SNP al registrar el club.
WELCOME_PARAM = "bienvenida"

def own_player(request):
    """Jugador enlazado a la cuenta del usuario en el club activo (o None)."""
    return claim.own_player(request.user, request.club)


@spaces.follow_space
@club_required
@spaces.team_explicit("my_player")
def my_player(request):
    """
    «Mi jugador». Sin jugador enlazado: lista de jugadores del club para elegir «Soy yo»
    (los que ya tienen cuenta aparecen apagados y no se pueden elegir), con confirmación,
    o formulario para crear el suyo si no está. Con jugador enlazado: edita su posición,
    mano hábil y foto (el nombre y la temporada los cambia el capitán).
    """
    player = own_player(request)
    if player:
        form = OwnPlayerForm(request.POST or None, request.FILES or None, instance=player)
        form.uploader = request.user
        if request.method == "POST" and form.is_valid():
            form.save()
            messages.success(request, _("Perfil actualizado."))
            return redirect(player_sheet_url(player))
        return render(request, "my_player.html", {"player": player, "form": form})

    person = claim.person(request.user)
    new_form = NewOwnPlayerForm(request.POST or None, request.FILES or None, club=request.club, person=person)
    new_form.uploader = request.user
    if request.method == "POST" and new_form.is_valid():
        try:
            player = claim.create(request.user, request.club, new_form)
        except claim.ClaimError:  # se ha enlazado en otra pestaña mientras tanto
            return redirect("my_player")
        messages.success(request, _("Jugador creado y enlazado a tu cuenta."))
        return redirect(player_sheet_url(player))

    # Quien vuelve al club y tuvo una única ficha en él, o llega de otro equipo y hay una sola ficha libre con su
    # nombre: se le pregunta si es esa antes de enseñar la lista
    # (``todos=1`` es «No soy yo»). El enlace sigue siendo «Soy yo» (``link_player``): un alta de vuelta.
    if request.method == "GET" and not request.GET.get("q") and not request.GET.get("todos"):
        previous = claim.previous_sheet(request.user, request.club)
        if previous:
            return render(request, "confirm_previous_sheet.html", {"player": previous, "returning": True})
        suggested = claim.suggested_sheet(request.user, request.club)
        if suggested:
            return render(request, "confirm_previous_sheet.html", {"player": suggested, "returning": False})

    # Todos los jugadores del club: primero los que se pueden elegir (se ven en lima) y después los
    # ya enlazados y los que no se llaman como la persona (apagados). El buscador filtra la lista mientras se
    # escribe; ``q`` queda para quien navega sin JavaScript.
    search = request.GET.get("q", "").strip()
    candidates = claim.candidates(request.user, request.club, search)
    return render(request, "link_player.html", {
        "candidates": candidates, "search": search, "new_form": new_form,
        # Quien ya se sabe quién es y no tiene ficha con su nombre en la lista ve abierto el formulario para crearla.
        "show_new": request.method == "POST" or bool(person and not search and not any(p.available for p in candidates)),
        "person": person,
        # Recién traído el equipo de SNP: se recuerda completar la posición de cada jugador.
        "position_notice": POSITION_NOTICE if request.GET.get(WELCOME_PARAM) else "",
    })


@spaces.follow_player
@club_required
@require_POST
def link_player(request, player_id):
    """«Soy yo»: enlaza la cuenta con un jugador del club que aún no tiene cuenta."""
    try:
        player = claim.link(request.user, request.club, player_id)
    except claim.ClaimError as exc:
        (messages.info if exc.code == claim.ALREADY_LINKED else messages.error)(request, str(exc))
    else:
        messages.success(request, _("Tu cuenta está enlazada a %(player)s.") % {"player": player.short_name})
    return redirect("my_player")


@spaces.follow_player
@club_admin_required
@require_POST
def unlink_player(request, player_id):
    """El capitán quita el enlace entre un jugador y su cuenta (por si alguien se equivocó)."""
    player = get_object_or_404(Player, public_id=player_id, club=request.club)
    player.user = None
    player.save(update_fields=["user"])
    messages.success(request, _("%(player)s ya no está enlazado a ninguna cuenta.") % {"player": player.short_name})
    return redirect("edit_player", player_id=player.public_id)


@spaces.follow_player
@club_admin_required
@require_POST
def assign_player(request, player_id):
    """El capitán enlaza una ficha libre con un miembro del club sin jugador (POST ``member``)."""
    player = claim.assign(player_id, request.club, request.POST.get("member", ""))
    messages.success(request, _("%(player)s está enlazado a su cuenta.") % {"player": player.short_name})
    return redirect("edit_player", player_id=player.public_id)


@spaces.follow_player
@club_admin_required
@require_POST
def release_player(request, player_id):
    """
    El capitán libera una ficha que dejó otra cuenta (``past_user``): deja de ser de esa persona para que otra la
    pueda enlazar. Quien la tuvo pierde ese historial en «Yo», por eso solo lo hace el capitán y tras avisar.
    """
    player = get_object_or_404(Player, public_id=player_id, club=request.club)
    if player.past_user_id:
        player.past_user = None
        player.save(update_fields=["past_user"])
        messages.success(request, _("%(player)s queda libre para enlazarla con otra cuenta.") % {"player": player.short_name})
    return redirect("edit_player", player_id=player.public_id)


@spaces.follow_player
@club_admin_required
@require_POST
def toggle_player_emails(request, player_id):
    """El capitán silencia (o vuelve a activar) los recordatorios del club a un jugador desde su ficha."""
    player = get_object_or_404(Player, public_id=player_id, club=request.club)
    player.emails_muted = not player.emails_muted
    player.save(update_fields=["emails_muted"])
    if player.emails_muted:
        messages.success(request, _("%(player)s ya no recibirá los recordatorios del club por correo.") % {"player": player.short_name})
    else:
        messages.success(request, _("%(player)s vuelve a recibir los recordatorios del club por correo.") % {"player": player.short_name})
    return redirect("edit_player", player_id=player.public_id)


@club_manager_required
@spaces.team_explicit("list_players", checked_in_view=True)
def copy_players(request):
    """
    «Copiar jugadores» al equipo activo desde el de otra competición de la misma cuenta (SNP ↔
    LAPI, ``players.copy``). Hay que ser capitán o gestor en los dos; con varios, ``?desde=`` elige
    la competición de origen. En GET lista la plantilla de origen con el estado de cada uno; en POST
    copia los marcados (``players``), invita a los que tienen cuenta y avisa si la plantilla pasa
    del máximo de la competición (LAPI 15), sin impedirlo.
    """
    sources = player_copy.managed_pairs(request)
    if not sources:
        messages.info(request, _("Para copiar jugadores tienes que ser capitán o gestor también en tu equipo de otra competición."))
        return redirect("list_players")
    source = next((c for c in sources if c.competition == request.GET.get("desde")), sources[0])
    target = request.club
    if request.method == "POST":
        stale = _stale_team_form(request, "list_players")
        if stale:
            return stale
        result = player_copy.copy_players(source, target, request.POST.getlist("players"), request.user,
                                          site_url=request.build_absolute_uri("/"))
        copied, invited = len(result["copied"]), len(result["invited"])
        if copied:
            messages.success(request, ngettext("%(n)s jugador copiado.", "%(n)s jugadores copiados.", copied) % {"n": copied}
                             + (" " + ngettext("%(n)s recibirá una invitación por correo.",
                                               "%(n)s recibirán una invitación por correo.", invited) % {"n": invited}
                                if invited else ""))
        else:
            messages.info(request, _("No has elegido a nadie que se pueda copiar."))
        limit, size = target.rules.max_roster, player_copy.roster_size(target)
        if limit and size > limit:
            messages.warning(request, _("Tu plantilla de %(competition)s tiene %(n)s jugadores y el máximo es %(max)s. "
                                        "Da de baja a los que no vayan a jugar.")
                             % {"competition": target.rules.name, "n": size, "max": limit})
        return redirect("list_players")
    # Primero los que se pueden copiar y, detrás, los que ya están o juegan en otro equipo (orden estable).
    rows = sorted(player_copy.candidates(source, target),
                  key=lambda r: r["status"] not in (player_copy.MEMBER, player_copy.INVITE, player_copy.COPY))
    return render(request, "copy_players.html", {
        "source": source, "target": target, "sources": sources, "rows": rows,
        "copyable": sum(r["status"] in (player_copy.MEMBER, player_copy.INVITE, player_copy.COPY) for r in rows),
        "roster": player_copy.roster_size(target), "max_roster": target.rules.max_roster,
    })
