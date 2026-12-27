"""
Uso por pantalla y por función (página «Uso por función»): las pantallas salen de la telemetría por endpoint (``RouteStat``)
y las funciones, de los datos de cada una (convocatorias, importaciones SNP, invitaciones...). Solo agregados, sin datos personales.
"""
import datetime

from django.utils import timezone
from django.utils.translation import gettext as _

from call.models import Availability, Call, ReportDelivery
from core.models import Invitation
from match.models import Game, Result
from players.models import SnpTeamImport, SnpUpdateRequest

from .metrics import _weekly as weekly_counts
from .models import RouteStat

PERIODS = (7, 30, 90)
PLATFORMS = ("all", "web", "app")

# Nombre de URL (web y API) → pantalla. Lo que no está aquí (acceso, correos, back-office...) no cuenta como pantalla.
SCREENS = {
    "Inicio": ("home", "api_home", "api_home_my_form", "api_home_dismiss"),
    "Partidos": ("list_match", "calendar_match", "history_match", "api_matches", "api_matches_calendar"),
    "Ficha de enfrentamiento": ("call_for_match", "existing_call", "closed_call", "api_match", "api_match_report", "api_match_lineup",
                                "suggested_lineup"),
    "Nuevo enfrentamiento": ("create_match", "api_match_new"),
    "Convocatoria": ("create_call", "edit_call", "close_call", "availability", "availability_answer", "api_match_call",
                     "api_match_close_call", "api_match_availability", "api_match_availability_link"),
    "Resultados": ("enter_results", "create_result", "edit_result", "close_match", "api_match_results", "api_game_result",
                   "api_match_close", "api_match_close_preview"),
    "Estadísticas": ("team_statistics", "player_statistics", "pair_statistics", "rival_statistics", "my_statistics",
                     "warnings_statistics", "api_team_stats", "api_player_stats", "api_pairs_stats", "api_pair_stats",
                     "api_rivals_stats", "api_rival_stats"),
    "Rendimiento": ("api_performance", "api_recordings", "api_recording", "api_watch_matches", "api_performance_settings",
                    "api_performance_pulse", "performance", "performance_comparison", "performance_recordings", "performance_recording",
                    "performance_training", "performance_options"),
    "Amigos": ("api_friends", "api_friends_profile", "api_friends_people", "api_friends_person", "api_friends_person_matches",
               "api_friends_follow_requests", "api_friends_notices", "api_friend_matches", "api_friend_match", "friends", "friends_person", "friends_people", "friends_me", "friends_requests", "friends_notices",
               "friends_matches", "friends_match", "friends_note", "friends_propose"),
    "Plantilla": ("list_players", "manage_roster", "show_player", "api_roster"),
    "Club y equipos": ("club_home", "club_members", "list_teams", "manage_teams", "api_own_team", "api_rivals", "api_rival"),
    "Importar SNP": ("snp_account", "complete_team_start", "complete_team_status", "complete_team_confirm", "api_snp_account",
                     "api_snp_import", "api_snp_import_confirm"),
    "Invitaciones": ("invitation", "create_invitation", "create_invitation_link", "api_invitation", "api_invitation_accept"),
    "Perfil y cuenta": ("my_profile", "my_player", "api_profile", "api_profile_preferences", "api_profile_email",
                        "api_profile_password", "api_profile_export", "export_my_data"),
}
SCREEN_OF = {route: label for label, routes in SCREENS.items() for route in routes}


def _screen_totals(first, last, platform):
    """``{pantalla: peticiones}`` entre dos fechas (ambas incluidas), de una plataforma o de todas."""
    rows = RouteStat.objects.filter(date__gte=first, date__lte=last, route__in=SCREEN_OF)
    if platform != "all":
        rows = rows.filter(platform=platform)
    totals = {}
    for route, requests in rows.values_list("route", "requests"):
        totals[SCREEN_OF[route]] = totals.get(SCREEN_OF[route], 0) + requests
    return totals


def screen_usage(days, platform="all", today=None):
    """
    Pantallas con peticiones en los últimos ``days`` días, más usadas primero: peticiones, reparto web/app (de todas
    las plataformas), variación frente a los ``days`` anteriores y el total.
    """
    today = today or timezone.localdate()
    first = today - datetime.timedelta(days=days - 1)
    before_last = first - datetime.timedelta(days=1)
    now = _screen_totals(first, today, platform)
    before = _screen_totals(before_last - datetime.timedelta(days=days - 1), before_last, platform)
    both = {p: _screen_totals(first, today, p) for p in ("web", "app")}
    rows = []
    for label, n in sorted(now.items(), key=lambda item: -item[1]):
        web, app = both["web"].get(label, 0), both["app"].get(label, 0)
        previous = before.get(label, 0)
        rows.append({
            "label": label, "requests": n, "web_pct": round(100 * web / (web + app)) if web + app else 0,
            "app_pct": round(100 * app / (web + app)) if web + app else 0,
            "change": round(100 * (n - previous) / previous) if previous else None,
        })
    total, previous_total = sum(now.values()), sum(before.values())
    return {"rows": rows, "total": total, "screens": len(now), "screens_total": len(SCREENS),
            "change": round(100 * (total - previous_total) / previous_total) if previous_total else None}


def function_usage(days, today=None):
    """
    Lo que los clubes hacen en la plataforma en los últimos ``days`` días, a partir de los datos de cada función. Los
    enfrentamientos, convocatorias, alineaciones y resultados se cuentan por la fecha del enfrentamiento (como «Uso de la plataforma»).
    """
    today = today or timezone.localdate()
    first = today - datetime.timedelta(days=days - 1)
    since = timezone.make_aware(datetime.datetime.combine(first, datetime.time.min))
    in_window = {"start_date__gte": first, "start_date__lte": today}
    calls = Call.objects.filter(**{f"match__{k}": v for k, v in in_window.items()})
    imports = SnpTeamImport.objects.filter(created_at__gte=since)
    sent = Invitation.objects.filter(created_at__gte=since).count()
    accepted = Invitation.objects.filter(used_at__gte=since).count()
    return {
        "convocatoria": {
            "created": calls.count(), "closed": calls.filter(draft_mode=False).count(),
            "answers": Availability.objects.filter(updated_at__gte=since).count(),
            "lineups": Game.objects.filter(**{f"match__{k}": v for k, v in in_window.items()}).count(),
            "results": Result.objects.filter(**{f"game__match__{k}": v for k, v in in_window.items()}).count(),
            "reports": ReportDelivery.objects.filter(status=ReportDelivery.SENT, sent_at__gte=since).count(),
        },
        "snp": {
            "started": imports.count(), "done": imports.filter(status=SnpTeamImport.DONE).count(),
            "failed": imports.filter(status=SnpTeamImport.ERROR).count(),
            "requests": SnpUpdateRequest.objects.filter(created_at__gte=since).count(),
        },
        "invitations": {
            "sent": sent, "accepted": accepted, "accepted_pct": round(100 * accepted / sent) if sent else None,
            "expired": Invitation.objects.filter(used_at__isnull=True, reusable=False,
                                                 expires_at__gte=since, expires_at__lt=timezone.now()).count(),
        },
    }


def function_groups(usage):
    """Las funciones de ``function_usage`` como grupos de filas ``(título, [(etiqueta, valor)])`` para la plantilla."""
    c, s, i = usage["convocatoria"], usage["snp"], usage["invitations"]
    return [
        (_("Convocatoria"), [(_("Convocatorias creadas"), c["created"]), (_("Cerradas"), c["closed"]),
                             (_("Respuestas de jugadores"), c["answers"])]),
        (_("Resultados y alineaciones"), [(_("Alineaciones hechas"), c["lineups"]), (_("Resultados metidos"), c["results"]),
                                          (_("Informes enviados"), c["reports"])]),
        (_("Importar SNP"), [(_("Importaciones iniciadas"), s["started"]), (_("Terminadas"), s["done"]),
                             (_("Fallidas"), s["failed"]), (_("Peticiones de actualización"), s["requests"])]),
        (_("Invitaciones"), [(_("Enviadas"), i["sent"]), (_("Aceptadas"), i["accepted"]), (_("Caducadas sin usar"), i["expired"])]),
    ]


def weekly_closed_calls(weeks=6, today=None):
    """Convocatorias cerradas por semana (lunes) de las últimas ``weeks`` semanas, con la barra relativa a la mayor."""
    today = today or timezone.localdate()
    this_monday = today - datetime.timedelta(days=today.weekday())
    mondays = [this_monday - datetime.timedelta(weeks=i) for i in range(weeks - 1, -1, -1)]
    dates = Call.objects.filter(draft_mode=False, match__start_date__gte=mondays[0], match__start_date__lte=today) \
        .values_list("match__start_date", flat=True)
    return weekly_counts(dates, mondays)
