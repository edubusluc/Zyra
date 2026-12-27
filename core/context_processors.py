"""
Procesadores de contexto: variables disponibles en todas las plantillas (club activo,
sección de la navegación y si el inicio de sesión con Google está activado).
"""
from functools import cache

from django.conf import settings
from django.utils.text import get_text_list
from django.utils.translation import gettext as _

from api import apple
from friends import menu as friends_menu
from performance import switch as performance_switch

from . import seo
from .competitions import COMPETITIONS
from .spaces import linked_players, my_players, plays_only
from .services import is_last_admin, is_only_member


def _once(compute):
    """La función sin argumentos ``compute``, que se calcula como mucho una vez aunque la plantilla la use en varios sitios."""
    return cache(compute)


def club(request):
    """
    Club activo, clubes del usuario (sus espacios), sus equipos para «Tus equipos» del menú (en el
    orden de las competiciones), competiciones en las que aún no tiene equipo, si es capitán
    (``is_club_admin``) o capitán/gestor (``can_manage``) del club activo y si al abandonarlo se
    eliminaría el club (es su único miembro). Esto último y ``team_competitions`` se calculan solo
    si la plantilla los usa, igual que ``my_stats_available`` (tiene «Mis estadísticas»).
    """
    membership = getattr(request, "membership", None)
    current = getattr(request, "club", None)
    if getattr(request, "history_view", False):  # consulta de un equipo anterior: la cabecera es la del espacio real
        current, membership = getattr(request, "history_chrome", (None, None))
    memberships = getattr(request, "user_memberships", [])
    order = list(COMPETITIONS)
    teams = sorted(memberships, key=lambda m: order.index(m.club.competition)
                   if m.club.competition in order else len(order))
    return {
        "current_club": current,
        # Equipo del título de la pestaña: el filtrado, ninguno con «Todas» o, si no hay filtro, el activo.
        "title_club": None if getattr(request, "title_all_spaces", False)
        else getattr(request, "title_space_club", None) or current,
        "user_memberships": memberships,
        "user_teams": teams,
        "is_club_admin": bool(membership and membership.is_admin),
        # Rol en el club activo («Capitán», «Jugador»…) para el botón de usuario de la cabecera.
        "current_role": membership.team_role_label if membership else "",
        # Competiciones en las que aún no tiene equipo («Añadir equipo» en el menú, una entrada por competición).
        "free_competitions": [c for code, c in COMPETITIONS.items()
                              if code not in {m.club.competition for m in memberships}],
        # «Ya tienes equipo en SNP y LAPI» cuando ya no le queda competición libre.
        "team_competitions": lambda: get_text_list([str(m.club.rules.name) for m in teams], _("y")),
        "can_manage": bool(membership and membership.can_manage),
        # Jugador en todos sus equipos (y tiene varios): Plantilla y el listado de jugadores de
        # Estadísticas no le aportan nada y salen del menú.
        "hide_roster_nav": plays_only(request),
        # «Mis estadísticas» (y Estadísticas abre en ella) con jugador enlazado en dos o más equipos actuales: las fichas
        # de equipos anteriores no cambian a dónde lleva el menú (se llega a ellas con la pestaña «Yo»).
        # La pestaña «Yo» se ve con jugador enlazado en algún equipo o con dos o más equipos (sin ficha enlazada
        # explica cómo enlazarla, Z-05).
        "my_stats_tab": lambda: len(memberships) > 1 or bool(my_players(request)),
        "my_stats_available": lambda: len(memberships) > 1 and len(linked_players(request)) > 1,
        # Pestaña «Rendimiento»: solo con el interruptor encendido y nunca al ver Zyra como otra persona.
        "performance_tab": lambda: not getattr(request, "impersonator", None) and performance_switch.is_enabled(),
        # Pestaña «Amigos» y campana: ``{"bell", "unread"}`` o None si está apagado o se ve Zyra como otra persona.
        "friends_menu": _once(lambda: friends_menu.state(request)),
        "leaving_deletes_club": lambda: bool(membership and is_last_admin(membership) and is_only_member(membership)),
    }


def sync_bar(request):
    """
    La sincronización con SNP en marcha del club (solo para capitanes): la barra de progreso de
    ``includes/sync_bar.html`` se ve en toda la web mientras dura. Una consulta por página de capitán.
    """
    membership = getattr(request, "membership", None)
    if not (membership and membership.is_admin):
        return {"sync_running": None}
    from players.models import SnpTeamImport
    return {"sync_running": SnpTeamImport.objects.filter(
        club=request.club, source=SnpTeamImport.WEB, status=SnpTeamImport.RUNNING).first()}


# Sección de la navegación a la que pertenece cada app
NAV_SECTIONS = {
    "players": "players",
    "team": "club",
    "match": "matches",
    "call": "matches",
    "callLog": "matches",
    "penalty": "matches",
    "data_analyse": "stats",
    "performance": "stats",
    "friends": "friends",
}


# Vistas que cuelgan de «Club» aunque vivan en otra app: miembros, invitaciones y cuenta SNP.
CLUB_URL_NAMES = {
    "club_home", "club_members", "create_invitation", "create_invitation_link", "revoke_invitation",
    "snp_account", "snp_account_delete", "complete_team_start", "complete_team_status",
    "complete_team_confirm", "complete_team_cancel", "sync_status",
}


def navigation(request):
    """Sección de la navegación que se marca como activa, según la app de la vista (el historial, siempre «Estadísticas»)."""
    match = getattr(request, "resolver_match", None)
    if getattr(request, "history_view", False):  # ficha o partido de un equipo anterior: cuelgan de «Estadísticas»
        return {"nav_section": "stats"}
    if match and match.url_name == "home":
        return {"nav_section": "home"}
    if match and match.url_name == "warnings_statistics":  # las advertencias se gestionan desde Plantilla
        return {"nav_section": "players"}
    if match and match.url_name in CLUB_URL_NAMES:
        return {"nav_section": "club"}
    app = match.func.__module__.split(".")[0] if match else ""
    return {"nav_section": NAV_SECTIONS.get(app, "")}


# Prefijo del User-Agent de la app iOS («ZyraApp/1.0 …»). Solo cambia la presentación (se oculta la cabecera y el
# menú de la web, que la app ya trae): no da ningún permiso, así que no importa que cualquiera pueda enviarlo.
APP_USER_AGENT_PREFIX = "ZyraApp/"


def is_app_request(request):
    """True si la petición viene de la app iOS (User-Agent que empieza por ``ZyraApp/``, sin distinguir versión)."""
    return request.META.get("HTTP_USER_AGENT", "").startswith(APP_USER_AGENT_PREFIX)


def app_mode(request):
    """
    ``is_app``: la web se ve dentro de la app, sin cabecera ni menú (``core/templates/base.html``).
    ``app_store_url``: enlace de la pastilla «Descargar» de la cabecera.
    """
    return {"is_app": is_app_request(request), "app_store_url": settings.APP_STORE_URL}


def google_login(request):
    """
    Si se muestran los botones de iniciar sesión con Google y con Apple. Dentro de la app no: Google bloquea su pantalla de acceso en
    una WebView (``disallowed_useragent``), así que allí se entra con usuario y contraseña o con Apple.
    """
    return {
        "google_login_enabled": settings.GOOGLE_LOGIN_ENABLED and not is_app_request(request),
        # «Continuar con Apple» en la web: hace falta el Services ID (APPLE_WEB_CLIENT_ID); en la app, tampoco (allí es nativo).
        "apple_login_enabled": bool(settings.APPLE_WEB_CLIENT_ID) and apple.enabled() and not is_app_request(request),
    }


def site(request):
    """
    URL canónica de la página (SITE_URL o el dominio de la petición, sin parámetros salvo
    ``?lang=`` en inglés), sus versiones en cada idioma para hreflang, la ruta a la que
    vuelve el selector de idioma y el correo de contacto, para el <head> y el pie.
    """
    base = seo.site_base(request)
    alternates = seo.alternate_urls(request)
    language = seo.url_language(request)
    return {
        "site_url": base,
        "canonical_url": dict(alternates)[language] if language else base + request.path,
        "alternate_urls": alternates,
        "default_language_url": base + request.path,
        "language_next": seo.path_without_language(request),
        "contact_email": settings.CONTACT_EMAIL,
    }
