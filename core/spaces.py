"""
Vistas que unen los espacios de una cuenta (su equipo en cada competición: SNP, LAPI…): lo que se
consulta (Enfrentamientos, Calendario, Inicio, Estadísticas) junta los espacios con un filtro
«Todas · SNP · LAPI»; lo que se gestiona (Plantilla, Club, crear, convocar…) sigue siendo del
espacio activo.

El filtro va en la URL (``?espacio=snp``) y se recuerda en la sesión; por defecto, «Todas». Quien
solo tiene un espacio no ve el filtro y todo funciona como antes. En la interfaz no se habla de
«espacios» sino de equipos y competiciones, y el espacio activo cambia sin avisar: al abrir un
enfrentamiento, al elegir una competición o al ir a Plantilla, Club o Rivales.
"""
from functools import wraps

from django.utils.translation import gettext as _

from .competitions import COMPETITIONS
from .middleware import SESSION_KEY

SPACE_PARAM = "espacio"
ALL_SPACES = "todas"
SESSION_FILTER_KEY = "space_filter"


def user_clubs(request):
    """Clubes (espacios) del usuario sin los suspendidos, en el orden de las competiciones (SNP, LAPI…)."""
    order = list(COMPETITIONS)
    clubs = [m.club for m in getattr(request, "user_memberships", [])]
    return sorted(clubs, key=lambda c: order.index(c.competition) if c.competition in order else len(order))


def is_multi_space(request):
    """True si el usuario tiene más de un espacio (entonces se ven el filtro y las etiquetas)."""
    return len(getattr(request, "user_memberships", [])) > 1


def membership_for(request, club):
    """Membresía del usuario en ``club`` (de las ya cargadas por el middleware) o None."""
    return next((m for m in getattr(request, "user_memberships", []) if m.club_id == club.id), None)


def selected_spaces(request, allow_all=True, session_key=SESSION_FILTER_KEY):
    """
    Espacios que se consultan: (código elegido, clubes). El código es «todas» o el de una
    competición en la que el usuario tiene espacio; viene de ``?espacio=`` (y se recuerda en la
    sesión, en ``session_key``) o, si no, de lo último elegido. Con un solo espacio devuelve
    (None, [club activo]).

    Sin ``allow_all`` (páginas que no mezclan competiciones, como Estadísticas › Equipo) siempre es
    una competición: la primera vez, la del primer equipo que gestiona o, si no gestiona ninguno,
    la primera (SNP).
    """
    if not is_multi_space(request):
        return None, [request.club] if request.club else []
    clubs = user_clubs(request)
    codes = {c.competition for c in clubs}
    valid = codes | ({ALL_SPACES} if allow_all else set())
    wanted = request.GET.get(SPACE_PARAM)
    if wanted in valid:
        request.session[session_key] = wanted
    else:
        wanted = request.session.get(session_key)
        if wanted not in valid:
            if allow_all:
                wanted = ALL_SPACES
            else:
                managed = managed_clubs(request, clubs)
                wanted = (managed or clubs)[0].competition
    if wanted == ALL_SPACES:
        # La página junta todos los equipos: su título no nombra uno solo (context_processors.title_club).
        request.title_all_spaces = True
        return ALL_SPACES, clubs
    chosen = [c for c in clubs if c.competition == wanted]
    # El título de la pestaña nombra el equipo filtrado aunque el activo sea otro (context_processors.title_club).
    request.title_space_club = chosen[0] if chosen else None
    return wanted, chosen


def plays_only(request):
    """
    True si la cuenta tiene varios equipos y en todos es jugador (no gestiona ninguno): no ve
    Plantilla ni el listado de jugadores de Estadísticas, solo lo suyo («Mis estadísticas»).
    """
    memberships = getattr(request, "user_memberships", [])
    return len(memberships) > 1 and not any(m.can_manage for m in memberships)


def linked_players(request):
    """
    Jugadores enlazados a la cuenta en sus espacios, en el orden de las competiciones (uno por
    competición). «Mis estadísticas» existe cuando hay dos o más.
    """
    from players.models import Player
    clubs = user_clubs(request)
    players = Player.objects.filter(user=request.user, club__in=clubs).select_related("club") \
        if clubs and request.user.is_authenticated else []
    return sorted(players, key=lambda p: clubs.index(p.club) if p.club in clubs else len(clubs))


def my_players(request):
    """
    Todas las fichas de la persona: las enlazadas a su cuenta en sus equipos actuales y las que tuvo en
    equipos que ya no son suyos (``Player.past_user``: salió del club o la sacaron). Es lo que ve en «Mis
    estadísticas»: sus datos no se pierden al cambiar de equipo, y puede tener varias fichas de la misma
    competición (una por club). Cada ficha lleva ``is_former`` (True si no es la ficha actual en un equipo
    activo) y ``history_kind``: ``current``, ``team`` (ya no está en ese equipo), ``sheet`` (sigue en el club
    pero con otra ficha) o ``suspended`` (equipo suspendido por el personal). Van en el orden de las
    competiciones, las actuales antes que las anteriores y, entre estas, las más recientes primero.
    """
    if not request.user.is_authenticated:
        return []
    if hasattr(request, "_my_players"):
        return request._my_players
    request._my_players = player_history(request.user, {c.id for c in user_clubs(request)},
                                         {c.id for c in getattr(request, "suspended_clubs", [])})
    return request._my_players


def player_history(user, current_club_ids, suspended_club_ids=()):
    """
    Las fichas de ``user`` (ver ``my_players``) a partir de los clubes actuales de la cuenta y de los suspendidos, sin
    necesitar una petición web: la usa también la API (``/me/stats``), que no tiene sesión.
    """
    from django.db.models import Q
    from players.models import Player
    players = list(Player.objects.filter(Q(user=user) | Q(past_user=user)).select_related("club"))
    order = list(COMPETITIONS)
    for p in players:
        p.is_former = not (p.user_id == user.id and p.club_id in current_club_ids)
        if not p.is_former:
            p.history_kind = "current"
        elif p.club_id in suspended_club_ids:
            p.history_kind = "suspended"
        elif p.club_id in current_club_ids:
            p.history_kind = "sheet"
        else:
            p.history_kind = "team"
    return sorted(players, key=lambda p: (
        order.index(p.club.competition) if p.club.competition in order else len(order),
        p.is_former, -(p.left_on.toordinal() if p.left_on else 0), p.pk))


def history_request(request, club):
    """
    Prepara ``request`` para abrir, de solo lectura, una pantalla de un club en el que la persona ya no está (su
    historial en «Mis estadísticas»): ``request.club`` pasa a ser ese club y ``request.membership`` un papel de
    jugador sin guardar (``can_manage`` y ``is_admin`` falsos), así las vistas y plantillas de la ficha enseñan lo que ve un
    jugador y nada de gestión. Solo cambia esta petición: no toca la sesión ni el espacio activo.
    """
    from .models import Membership
    # El menú y la cabecera siguen siendo los del espacio real de la persona (o ninguno), no los del club anterior.
    request.history_chrome = (getattr(request, "club", None), getattr(request, "membership", None))
    request.club = club
    request.membership = Membership(user=request.user, club=club, role=Membership.MEMBER)
    request.history_view = True


def my_stats_page(request):
    """True si «Mis estadísticas» tiene página propia: dos o más fichas, o alguna de un equipo anterior."""
    players = my_players(request)
    return len(players) > 1 or any(p.is_former for p in players)


def space_filter_context(request, selected, allow_all=True):
    """
    Chips «Todas» (salvo sin ``allow_all``) y una por competición (``space_chips``) para la plantilla
    ``match/templates/includes/match_filters_panel.html``; vacío con un solo espacio. Cada enlace conserva el resto de la
    URL salvo la página.
    """
    if selected is None:
        return {"space_chips": [], "space_selected": None, "multi_space": False}

    def url(value):
        """URL de la página actual con el espacio ``value``."""
        params = request.GET.copy()
        params.pop("page", None)
        params[SPACE_PARAM] = value
        return f"{request.path}?{params.urlencode()}"

    chips = [{"code": ALL_SPACES, "label": _("Todas"), "url": url(ALL_SPACES), "active": selected == ALL_SPACES}] \
        if allow_all else []
    seen = set()
    for club in user_clubs(request):
        if club.competition in seen:
            continue
        seen.add(club.competition)
        chips.append({"code": club.competition, "label": str(club.rules.name), "url": url(club.competition),
                      "club": club, "name": club.rules.name, "active": selected == club.competition})
    ctx = {"space_chips": chips, "space_selected": selected, "multi_space": True, "space_separate": not allow_all}
    if allow_all and selected != ALL_SPACES:
        # Un filtro que se recuerda entre páginas tiene que verse como filtro y poder quitarse (H-25).
        ctx.update(space_only_name=next((c["label"] for c in chips if c["active"]), ""), space_all_url=url(ALL_SPACES))
    return ctx


def managed_clubs(request, clubs=None):
    """De ``clubs`` (por defecto, todos los del usuario), los que puede gestionar (capitán o gestor)."""
    clubs = user_clubs(request) if clubs is None else clubs
    return [c for c in clubs if (m := membership_for(request, c)) and m.can_manage]


def switch_to(request, club):
    """
    Hace activo el espacio ``club`` (debe ser de los del usuario) para el resto de la petición y
    las siguientes, sin avisar: la página ya dice de qué competición es. No hace nada si ya era el
    activo. Devuelve True si cambia.
    """
    if request.club is not None and club.id == request.club.id:
        return False
    membership = membership_for(request, club)
    if membership is None:
        return False
    request.session[SESSION_KEY] = club.id
    request.club = club
    request.membership = membership
    return True


SWITCH_PARAM = "en"


def follow_space(view_func):
    """
    Decorador para vistas de un espacio concreto enlazadas desde una vista unida: con ``?en=lapi``
    cambia antes al espacio de esa competición (si el usuario lo tiene), así los permisos que se
    comprueban después (``club_manager_required``…) son los de ese espacio. Va encima de ellos.
    """
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        """Cambia al espacio de ``?en=`` y sigue con la vista."""
        code = request.GET.get(SWITCH_PARAM)
        if code and getattr(request, "user_memberships", None):
            club = next((c for c in user_clubs(request) if c.competition == code), None)
            if club is not None:
                switch_to(request, club)
        return view_func(request, *args, **kwargs)
    return wrapper


# Parámetros de las páginas de consulta que llevan el id público de un objeto y el modelo al que apuntan.
QUERY_OBJECTS = {"player": "players.Player", "p1": "players.Player", "p2": "players.Player", "team": "team.Team"}


def follow_query_objects(request):
    """
    Cambia al equipo del usuario al que pertenece el jugador, la pareja o el rival que llevan los parámetros
    de la página (``?player=``, ``?p1=&p2=``, ``?team=``), si es de otro de sus equipos: así el enlace sigue
    funcionando aunque en otra pestaña, con «Atrás» o en un enlace compartido se haya abierto otro equipo.
    Con ``?en=`` manda lo que dice el enlace y no se hace nada.
    """
    if request.GET.get(SWITCH_PARAM) or not is_multi_space(request):
        return
    from django.apps import apps
    clubs = user_clubs(request)
    for param, model_label in QUERY_OBJECTS.items():
        value = request.GET.get(param)
        if not value:
            continue
        club_id = (apps.get_model(model_label).objects.filter(public_id=value, club__in=clubs)
                   .values_list("club", flat=True).first())
        club = next((c for c in clubs if c.id == club_id), None)
        if club is not None:
            switch_to(request, club)
            return


def stale_team_form(request, back):
    """
    Redirección (con un aviso y sin guardar nada) si el formulario enviado no es del equipo activo: lo trae del
    campo oculto ``team`` (id público del club). Una página abierta en otra pestaña con otro equipo, o antigua y
    sin el campo, no puede cambiar nada en el equipo que no estaba viendo. ``back`` es el nombre de la URL a la
    que vuelve. Devuelve None si coincide (o si la petición no tiene equipo activo).
    """
    club = getattr(request, "club", None)
    if club is None or request.POST.get("team") == str(club.public_id):
        return None
    from django.contrib import messages
    from django.shortcuts import redirect
    messages.error(request, _("La página que estabas viendo ya no es la del equipo activo. "
                              "No se ha guardado ningún cambio: revisa los datos y vuelve a intentarlo."))
    return redirect(back)


def team_explicit(back, checked_in_view=False):
    """
    Decorador de las vistas que escriben sobre el equipo activo sin llevar un objeto en la URL (altas, abandonar
    el equipo, pedir una actualización): en POST exigen que el envío diga a qué equipo se refiere, con el campo
    oculto ``team`` (``stale_team_form``) o con ``?en=`` en la dirección (``follow_space`` ya cambió a ese equipo).
    Si no, no se toca nada y se vuelve a ``back``. Va justo encima de la función, debajo de los permisos.

    Con ``checked_in_view=True`` solo marca la vista: la comprobación la hace ella misma (con su propio aviso).
    ``test_team_explicit`` recorre todas las rutas y exige que cada una sea de un objeto, esté marcada aquí o esté
    en su lista de excepciones razonadas.
    """
    def decorator(view_func):
        """Envuelve la vista del POST."""
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            """Rechaza el POST que no dice a qué equipo se refiere."""
            if request.method == "POST" and not checked_in_view and not request.GET.get(SWITCH_PARAM):
                stale = stale_team_form(request, back)
                if stale:
                    return stale
            return view_func(request, *args, **kwargs)
        wrapper.team_explicit = True
        return wrapper
    return decorator


def management_view(view_func):
    """
    Decorador de Plantilla, Club y Rivales, que son de un solo espacio. Con ``?en=`` cambia a ese
    espacio (follow_space). Si el usuario gestiona unos espacios y en otros solo juega, estas
    páginas son solo de los que gestiona: si el activo es uno en el que juega, cambia al primero
    que gestiona. Quien gestiona todos sus espacios (capitán o gestor en SNP y en LAPI) o es jugador
    en todos elige desde la página: deja en ``request.space_switcher`` sus espacios; para los demás
    (gestiona unos y juega en otros), vacío y ``request.space_current`` lleva el equipo mostrado.
    """
    @follow_space
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        """Elige el espacio de la página y prepara el selector."""
        request.space_switcher = []
        request.space_current = None
        if getattr(request, "club", None) is not None and is_multi_space(request):
            clubs = user_clubs(request)
            managed = managed_clubs(request, clubs)
            if managed and len(managed) < len(clubs):
                if request.club not in managed:
                    switch_to(request, managed[0])
                # Sin selector (gestiona unos y juega en otros): la página dice de qué equipo es (S-03).
                request.space_current = request.club
            else:
                request.space_switcher = [
                    {"club": c, "code": c.competition, "name": c.rules.name, "active": c.id == request.club.id}
                    for c in clubs]
        return view_func(request, *args, **kwargs)
    return wrapper


def consult_view(view_func):
    """
    Decorador de las páginas de consulta de un solo espacio (estadísticas de jugador, parejas,
    rivales…): con ``?en=`` cambia a ese espacio (follow_space) y deja en
    ``request.space_switcher`` todos los espacios del usuario para cambiar desde la página. Sin ``?en=``,
    el jugador, la pareja o el rival del enlace deciden el equipo (``follow_query_objects``).
    """
    @follow_space
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        """Sigue al equipo del objeto del enlace y prepara el selector con todos los espacios."""
        follow_query_objects(request)
        request.space_switcher = []
        if getattr(request, "club", None) is not None and is_multi_space(request):
            request.space_switcher = [
                {"club": c, "code": c.competition, "name": c.rules.name, "active": c.id == request.club.id}
                for c in user_clubs(request)]
        return view_func(request, *args, **kwargs)
    return wrapper


def follow_object(model_label, kwarg, club_path="club"):
    """
    Decorador de las vistas de un objeto concreto (enfrentamiento, convocatoria, partido, jugador…):
    si el objeto ``kwarg`` (su ``public_id`` en la URL) es de otro equipo del usuario, cambia antes a
    ese equipo, así la página funciona aunque en otra pestaña o con «Atrás» se haya abierto otro
    equipo. Los permisos que se comprueban después (``club_manager_required``…) son los de ese equipo.
    ``model_label`` es «app.Modelo» y ``club_path`` el camino hasta su club (``match__club`` en una
    convocatoria). Va encima de los decoradores de permisos.
    """
    def decorator(view_func):
        """Envuelve la vista para que siga al equipo del objeto."""
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            """Cambia al equipo del objeto de la URL, si es de otro equipo del usuario."""
            value = kwargs.get(kwarg)
            if value and is_multi_space(request):
                from django.apps import apps
                clubs = user_clubs(request)
                club_id = (apps.get_model(model_label).objects
                           .filter(public_id=value, **{f"{club_path}__in": clubs})
                           .values_list(club_path, flat=True).first())
                club = next((c for c in clubs if c.id == club_id), None)
                if club is not None:
                    switch_to(request, club)
            return view_func(request, *args, **kwargs)
        return wrapper
    return decorator


def follow_match(view_func):
    """``follow_object`` para las vistas con ``match_id``."""
    return follow_object("match.Match", "match_id")(view_func)


def follow_call(view_func):
    """``follow_object`` para las vistas con ``call_id`` (convocatoria)."""
    return follow_object("call.Call", "call_id", "match__club")(view_func)


def follow_game(view_func):
    """``follow_object`` para las vistas con ``game_id`` (partido de un enfrentamiento)."""
    return follow_object("match.Game", "game_id", "match__club")(view_func)


def follow_player(view_func):
    """``follow_object`` para las vistas con ``player_id``."""
    return follow_object("players.Player", "player_id")(view_func)


def choose_managed_space(choose_template, admin_only=False, title=None, question=None, back=None):
    """
    Decorador de las altas que se hacen en un equipo (crear un enfrentamiento, un rival o un jugador,
    invitar): con ``?en=`` cambia a ese equipo (follow_space); sin él, si el usuario puede hacerlo en un
    solo equipo pasa a ese (aunque el activo sea uno en el que solo juega) y si puede en varios pinta
    ``choose_template`` con ``clubs`` para que elija en cuál, sin dar por hecho el equipo activo (UX-002).
    ``admin_only`` limita los equipos a los que capitanea (invitar es solo del capitán). ``title``,
    ``question`` y ``back`` (nombre de la URL a la que vuelve «Cancelar») rellenan la plantilla genérica
    ``choose_space.html``. Va encima de los permisos.
    """
    def decorator(view_func):
        """Envuelve la vista del alta."""
        @follow_space
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            """Elige el equipo del alta o pregunta."""
            if is_multi_space(request) and not request.GET.get(SWITCH_PARAM) and request.method == "GET":
                managed = managed_clubs(request)
                if admin_only:
                    managed = [c for c in managed if membership_for(request, c).is_admin]
                if len(managed) > 1:
                    from django.shortcuts import render
                    return render(request, choose_template, {
                        "clubs": managed, "choose_title": title, "choose_question": question,
                        "choose_back": back, "choose_path": request.path})
                if managed:
                    switch_to(request, managed[0])
            return view_func(request, *args, **kwargs)
        return wrapper
    return decorator


def managed_consult_view(view_func):
    """
    Decorador de las páginas de consulta reservadas a quien gestiona (Estadísticas › Advertencias): con
    ``?en=`` cambia a ese equipo; si el activo es uno en el que solo juega, pasa al primero que
    gestiona; el selector de competición (``request.space_switcher``) solo ofrece los equipos que
    gestiona, y no sale si gestiona uno. Va encima de los permisos.
    """
    @follow_space
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        """Elige un equipo gestionado y prepara el selector."""
        request.space_switcher = []
        if getattr(request, "club", None) is not None and is_multi_space(request):
            managed = managed_clubs(request)
            if managed and request.club not in managed:
                switch_to(request, managed[0])
            if len(managed) > 1:
                request.space_switcher = [
                    {"club": c, "code": c.competition, "name": c.rules.name, "active": c.id == request.club.id}
                    for c in managed]
        return view_func(request, *args, **kwargs)
    return wrapper
