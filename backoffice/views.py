"""
Vistas del back-office del personal de Zyra.

Dashboard y carga, clubes, usuarios, procesos programados, fotos subidas y emails
bloqueados son para el personal (staff_required); la consola SQL y la importación de
datos, solo para superusuarios (superuser_required).
"""
import csv
import datetime
import json
import re
from urllib.parse import urlencode

from allauth.socialaccount.models import SocialAccount
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, F, OuterRef, Q, Subquery
from django.http import Http404, HttpResponse, JsonResponse
from django.urls import reverse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.text import slugify
from django.utils.translation import gettext as _, ngettext
from django.views.decorators.http import require_POST

from api import throttle as api_throttle
from api.errors import ApiError
from api.views_base import ApiView
from core import blocklist, email_verification, moderation
from core.competition_style import COLOR_RE
from core.competitions import CHOICES as COMPETITION_CHOICES, COMPETITIONS
from core.emails import send_photo_removed_email, send_unverified_account_email
from core.images import process_image
from core.ratelimit import client_ip
from core.models import BlockedEmail, Club, CompetitionStyle, Invitation, Membership, PhotoCheck, PhotoRemoval, ServiceSwitch
from match.models import Match
from core.services import CaptaincyError, delete_account, eligible_successors
from friends import switch as friends_switch
from performance import switch as performance_switch
from players import snp_import, snp_requests, snp_service
from players.models import Player, SnpAccount, SnpTeamImport, SnpUpdateRequest

from . import alerts, brevo, features, maintenance, importer, serverhealth, sql, technical, views_crm
from .audit import audit
from .csvsafe import csv_safe
from .decorators import staff_required, superuser_required
from .metrics import (
    AT_RISK_DAYS, ONLINE_MINUTES, accounts_without_club, active_users, activation_funnel, active_by_platform, app_clients, activity_summary, activity_trend, annotate_clubs, daily_trend, dashboard_kpis,
    error_summary, funnel, google_user_ids, health_metrics, load_metrics, online_users, privacy_summary, route_stats, signups_by_method, usage_metrics,
)
from .middleware import SLOW_MS, flush_metrics
from .overview import dau_footer, day_series, overview
from .models import AccountNoticeLog, ClubCrm, EmailLog, ImportJob, JobRun, MaintenanceWindow, QueryLog, SavedQuery, ScheduledJob
from .scheduler import SCHEDULER_TIME_ZONE, request_manual_run, scheduler_status, sync_jobs
from .templatetags.backoffice_tags import duration as duration_filter

User = get_user_model()

PAGE_SIZE = 25
SERVICES_URL = "backoffice:services"


def _page(request, qs):
    """Página pedida en ?page= de `qs`, de PAGE_SIZE en PAGE_SIZE."""
    return Paginator(qs, PAGE_SIZE).get_page(request.GET.get("page"))


def _extra(request, *keys):
    """Parámetros de filtro para mantenerlos en los enlaces de paginación."""
    params = {k: request.GET[k] for k in keys if request.GET.get(k)}
    return "&" + urlencode(params) if params else ""


@staff_required
def dashboard(request):
    """
    Portada del back-office (solo personal). Vuelca antes las métricas pendientes y
    muestra las cifras generales, los procesos fallidos en 24 h y si el lanzador va con retraso.
    """
    flush_metrics()
    summary = overview()
    return render(request, "backoffice/dashboard.html", {
        "section": "dashboard", "kpis": dashboard_kpis(), "at_risk_days": AT_RISK_DAYS, "overview": summary,
        "attention": summary["attention"], "dau_series": day_series(trend := daily_trend(30), "dau", "pct"), "dau_footer": dau_footer(trend),
        "peak": max((d["dau"] for d in trend), default=0), "activity_url": reverse("backoffice:activity"),
        "scheduler": scheduler_status(), "email_quota": summary["quota"], "hours": load_metrics()["hours"],
    })


@staff_required
def supervision(request):
    """
    Resumen de supervisión (solo personal): estado de la plataforma, usuarios activos, errores y tiempos de hoy, evolución de
    30 días, incidencias recientes y pantallas más usadas. Solo recompone datos de las páginas de Actividad y Salud, donde está el detalle.
    """
    flush_metrics()
    trend = daily_trend(30)
    peak_errors = max((d["errors"] for d in trend), default=0) or 1
    for day in trend:
        day["err_pct"] = round(100 * day["errors"] / peak_errors)
    return render(request, "backoffice/supervision.html", {
        "section": "supervision", "overview": overview(), "dau_series": day_series(trend, "dau", "pct"), "dau_footer": dau_footer(trend),
        "error_series": day_series(trend, "errors", "err_pct"), "activity_url": reverse("backoffice:activity"), "technical_url": reverse("backoffice:technical"),
        "peak": max((d["dau"] for d in trend), default=0),
        "peak_errors": max((d["errors"] for d in trend), default=0), "hours": load_metrics()["hours"],
        "active": {1: active_users(1), 7: active_users(7), 30: active_users(30)}, "online": online_users().count(),
        "errors": error_summary(7), "screens": features.screen_usage(7),
    })


@staff_required
def load(request):
    """Carga de la web y usuarios conectados (solo personal), con las métricas recién volcadas."""
    flush_metrics()
    return render(request, "backoffice/load.html", {
        "section": "load", "online": online_users(), "online_minutes": ONLINE_MINUTES,
        "load": load_metrics(), "slow_ms": SLOW_MS, "errors": error_summary(), "routes": route_stats(1),
    })


@staff_required
def activity(request):
    """Usuarios activos de la web y de la app (solo personal), por día, semana o mes, con su solapamiento y tendencia."""
    period = request.GET.get("p", "day")
    summary = activity_summary(period)
    return render(request, "backoffice/activity.html", {
        "section": "activity", "summary": summary, "trend": activity_trend(summary["period"]),
        "windows": [(days, active_by_platform(days)) for days in (1, 7, 30)], "clients": app_clients(),
        "signups": signups_by_method(), "activation": activation_funnel(),
    })


@staff_required
def feature_usage(request):
    """Uso por función (solo personal): pantallas más usadas (telemetría por endpoint) y lo que se hace en cada función."""
    flush_metrics()
    days = int(request.GET.get("d", 30)) if request.GET.get("d", "30").isdigit() else 30
    days = days if days in features.PERIODS else 30
    platform = request.GET.get("plat", "all")
    platform = platform if platform in features.PLATFORMS else "all"
    usage = features.function_usage(days)
    return render(request, "backoffice/features.html", {
        "section": "features", "days": days, "platform": platform, "periods": features.PERIODS,
        "platforms": features.PLATFORMS, "screens": features.screen_usage(days, platform), "usage": usage,
        "groups": features.function_groups(usage), "spark": features.weekly_closed_calls(),
        "clients": app_clients(),
    })


@staff_required
def privacy_page(request):
    """Privacidad (solo personal): cuentas borradas y descargas de datos por mes y estado de las cuentas, sin datos personales."""
    return render(request, "backoffice/privacy.html", {"section": "privacy", "privacy": privacy_summary()})


@staff_required
def technical_health(request):
    """Salud técnica (solo personal): errores y tiempos de cada endpoint, últimos errores e importaciones SNP fallidas."""
    flush_metrics()

    def choice(name, allowed, default):
        """Valor de ``?name=`` si es uno de los permitidos (los números llegan como texto); si no, el de por defecto."""
        value = request.GET.get(name, "")
        value = int(value) if value.isdigit() else value
        return value if value in allowed else default

    days = choice("d", technical.PERIODS, 7)
    platform = choice("plat", technical.PLATFORMS, "all")
    order = choice("o", technical.ORDERS, "err")
    return render(request, "backoffice/technical.html", {
        "section": "technical", "health": technical.endpoint_health(days, platform, order), "days": days, "platform": platform,
        "order": order, "periods": technical.PERIODS, "platforms": technical.PLATFORMS, "orders": technical.ORDERS,
        "events": technical.recent_events(days), "logins": technical.login_health(days, platform), "emails": technical.email_health(days), "sentry": technical.sentry_status(days), "alerts": alerts.active_alerts(), "snp": technical.snp_failures(days), "slow_ms": technical.SLOW_MS,
    })


@staff_required
def server_health(request):
    """Disponibilidad y recursos del servidor (solo personal): disponibilidad de la web, caídas, tiempos, disco, memoria y carga, de las muestras de ``check_server_health``."""
    info = serverhealth.latest()
    response_series = serverhealth.daily_series("web_ms", use_max=False)
    disk_series = serverhealth.daily_series("disk_used_pct")
    return render(request, "backoffice/server.html", {
        "section": "server", "latest": info, "sample": info["sample"],
        "availability": [serverhealth.availability(days) for days in serverhealth.PERIODS],
        "outages": serverhealth.outages(30), "alerts": [(key, text) for key, text in alerts.server_problems().items()],
        "response_series": [{**row, "value": round(row["value"])} for row in response_series], "response_peak": max((r["value"] for r in response_series), default=0),
        "disk_series": disk_series, "disk_peak": max((r["value"] for r in disk_series), default=0),
        "technical_url": reverse("backoffice:technical"), "technical_text": _("Ver salud técnica"), "warn": {"disk": serverhealth.DISK_WARN_PCT, "memory": serverhealth.MEMORY_WARN_PCT},
    })


class BrevoWebhookView(ApiView):
    """
    Webhook de Brevo (sin sesión: lo protege la clave ``BREVO_WEBHOOK_TOKEN``). Cuenta entregas, rebotes, spam y bajas. Es un
    ``ApiView`` público como el resto de endpoints sin sesión, con respuestas JSON; en lugar del límite por IP (Brevo manda ráfagas
    tras un envío masivo) frena a quien pruebe claves a ciegas con el contador de fallos de la API.
    """
    public = True

    def check_access(self, request):
        """404 si no hay clave configurada; 401 si la petición no trae la correcta (y cuenta el fallo por IP)."""
        if not settings.BREVO_WEBHOOK_TOKEN:
            raise Http404
        ip = client_ip(request)
        if api_throttle.count("authfail", ip) >= settings.API_AUTH_FAILURES_PER_MINUTE:
            raise ApiError("rate_limited", _("Demasiadas peticiones. Espera un momento."), 429)
        if not brevo.token_ok(request):
            api_throttle.hit("authfail", ip)
            raise ApiError("unauthorized", _("Clave no válida."), 401)

    def post(self, request):
        """Cuenta los eventos del cuerpo (un objeto o una lista); 400 si no es JSON."""
        try:
            payload = json.loads(request.body or b"null")
        except (ValueError, UnicodeDecodeError):
            raise ApiError("invalid_json", _("El cuerpo debe ser JSON."), 400)
        return JsonResponse({"counted": brevo.handle(payload)})


def _parse_local(value):
    """Fecha y hora de un ``datetime-local`` (en la zona horaria del servidor) o None si no es válida."""
    try:
        return timezone.make_aware(datetime.datetime.fromisoformat(value))
    except (ValueError, TypeError):
        return None


@superuser_required
def maintenance_page(request):
    """
    Modo mantenimiento (solo superusuarios): activarlo ahora durante un tiempo o hasta terminarlo a mano, programar un periodo,
    cambiar el mensaje, terminarlo y ver el historial. Cada cambio queda en Auditoría.
    """
    if request.method == "POST":
        action = request.POST.get("action", "")
        message = request.POST.get("message", "").strip()[:300]
        if action == "start":
            minutes = request.POST.get("minutes", "")
            if minutes.isdigit() and int(minutes) in maintenance.DURATIONS:
                window = maintenance.start_now(request.user, int(minutes), message)
                audit(request, "maintenance.start", window, label=str(window), minutes=int(minutes), message=message)
                messages.success(request, _("Modo mantenimiento activado: solo el personal puede usar Zyra."))
        elif action == "schedule":
            starts, ends = _parse_local(request.POST.get("starts_at")), _parse_local(request.POST.get("ends_at"))
            window = maintenance.schedule(request.user, starts, ends, message) if starts and ends else None
            if window:
                audit(request, "maintenance.schedule", window, label=str(window), message=message)
                messages.success(request, _("Mantenimiento programado."))
            else:
                messages.error(request, _("Las fechas no valen: el fin debe ser posterior al inicio y futuro."))
        elif action == "end":
            window = maintenance.current()
            if maintenance.end(request.user, window):
                audit(request, "maintenance.end", window, label=str(window) if window else "")
                messages.success(request, _("Modo mantenimiento terminado: Zyra vuelve a estar disponible."))
        elif action == "cancel":
            window = MaintenanceWindow.objects.filter(pk=request.POST.get("id") or 0).first()
            if window and maintenance.end(request.user, window):
                audit(request, "maintenance.end", window, label=str(window), cancelled=True)
                messages.success(request, _("Mantenimiento programado cancelado."))
        elif action == "message":
            window = maintenance.current()
            if window:
                MaintenanceWindow.objects.filter(pk=window.pk).update(message=message)
                maintenance.invalidate()
                audit(request, "maintenance.message", window, label=str(window), message=message)
                messages.success(request, _("Mensaje guardado."))
        return redirect("backoffice:maintenance")
    window = maintenance.current()
    return render(request, "backoffice/maintenance.html", {
        "section": "maintenance", "window": window, "scheduled": maintenance.scheduled(), "durations": maintenance.DURATIONS,
        "history": MaintenanceWindow.objects.select_related("created_by", "ended_by")[:10],
        "default_message": maintenance.default_message(), "now": timezone.now(),
    })


@staff_required
def usage(request):
    """Uso de la plataforma (solo personal): actividad por semana, adopción por club y clubes más activos."""
    return render(request, "backoffice/usage.html", {"section": "usage", "usage": usage_metrics(), "funnel": funnel()})


@staff_required
def health(request):
    """Salud de los servicios (solo personal): informes por email, sincronización SNP, procesos y errores."""
    flush_metrics()
    return render(request, "backoffice/health.html", {"section": "health", "health": health_metrics()})


CLUB_ORDERINGS = {
    "recent": F("created_at").desc(),
    "name": F("name").asc(),
    "members": F("n_members").desc(nulls_last=True),
    "activity": F("last_match").desc(nulls_last=True),
}


@staff_required
def club_list(request):
    """
    Lista de clubes (solo personal) con sus contadores. Filtros por GET: ``q`` (nombre o
    slug), ``competition`` (SNP o LAPI), ``activity`` (active/inactive según AT_RISK_DAYS) y ``order`` (CLUB_ORDERINGS).
    """
    q = request.GET.get("q", "").strip()
    activity = request.GET.get("activity", "")
    order = request.GET.get("order", "recent")
    competition = request.GET.get("competition", "")

    clubs = annotate_clubs(Club.objects.all())
    if competition in dict(COMPETITION_CHOICES):
        clubs = clubs.filter(competition=competition)
    else:
        competition = ""
    if q:
        clubs = clubs.filter(Q(name__icontains=q) | Q(slug__icontains=q))
    today = timezone.localdate()
    recent = today - datetime.timedelta(days=AT_RISK_DAYS)
    if activity == "active":
        clubs = clubs.filter(last_match__gte=recent)
    elif activity == "inactive":
        clubs = clubs.filter(Q(last_match__lt=recent) | Q(last_match__isnull=True))

    if order not in CLUB_ORDERINGS:
        order = "recent"
    clubs = clubs.order_by(CLUB_ORDERINGS[order], "name")

    return render(request, "backoffice/club_list.html", {
        "section": "clubs", "page": _page(request, clubs), "q": q, "activity": activity, "order": order,
        "competition": competition, "competitions": COMPETITION_CHOICES,
        "extra": _extra(request, "q", "activity", "order", "competition"), "at_risk_days": AT_RISK_DAYS,
    })


@staff_required
def club_detail(request, club_id):
    """Ficha de un club (solo personal): miembros, jugadores, partidos, invitaciones y emails bloqueados."""
    club = get_object_or_404(annotate_clubs(Club.objects.all()), public_id=club_id)
    today = timezone.localdate()
    matches = Match.objects.filter(club=club).select_related("local", "visiting")
    players = Player.objects.filter(club=club)
    roster = list(players.select_related("user", "past_user").order_by("name", "last_name"))

    return render(request, "backoffice/club_detail.html", {
        "section": "clubs",
        "club": club,
        "memberships": club.memberships.select_related("user").order_by("role", "user__username"),
        "players_total": players.count(),
        "players_active": players.filter(in_team=True).count(),
        "rivals": club.teams.filter(is_own=False).count(),
        "past_matches": matches.filter(start_date__lte=today).order_by("-start_date")[:10],
        "closed_matches": matches.filter(draft_mode=False).order_by("-start_date")[:50],
        "upcoming_matches": matches.filter(start_date__gt=today).order_by("start_date")[:5],
        "invitations": club.invitations.select_related("created_by", "used_by")[:10],
        "edit_teams": club.teams.order_by("-is_own", "name"),
        "players_in_team": [p for p in roster if p.in_team],
        "players_left": [p for p in roster if not p.in_team],
        "snp_account": SnpAccount.objects.filter(club=club).first(),
        "snp_max_failures": snp_import.MAX_FAILED_SEARCHES,
        "blocked_emails": club.blocked_emails.all(),
        "now": timezone.now(),
        "crm": ClubCrm.objects.filter(club=club).first() or ClubCrm(club=club),
        "lifecycles": ClubCrm.LIFECYCLES,
        "notes": club.crm_notes.all()[:20],
        "tasks": club.crm_tasks.filter(done_at__isnull=True),
        "successors": eligible_successors(club),
        "contact_templates": {k: {"subject": subj, "body": body} for k, (subj, body) in views_crm.contact_templates(club).items()},
        "emails": EmailLog.objects.filter(
            Q(to__in=[m.user.email for m in club.memberships.select_related("user") if m.user.email])
        )[:10],
    })


@staff_required
def snp_request_list(request):
    """Peticiones de actualización desde SNP de los capitanes (solo personal): abiertas arriba y las últimas atendidas."""
    open_requests = SnpUpdateRequest.objects.filter(status=SnpUpdateRequest.OPEN).select_related("club", "requested_by")
    done_requests = SnpUpdateRequest.objects.filter(status=SnpUpdateRequest.DONE).select_related("club", "done_by").order_by("-done_at")[:20]
    return render(request, "backoffice/snp_request_list.html", {
        "section": "snp_requests", "open_requests": open_requests, "done_requests": done_requests,
        "alert_threshold": snp_requests.ALERT_OPEN_REQUESTS,
    })


@staff_required
@require_POST
def snp_request_run(request, request_id):
    """
    «Completar equipo» para el club de una petición (solo personal, POST): lanza el proceso
    ``complete_snp_team`` con el equipo propio del club y lleva a su ejecución. La petición sigue abierta
    hasta que el personal la marca como hecha.
    """
    update = get_object_or_404(SnpUpdateRequest, public_id=request_id)
    job = get_object_or_404(ScheduledJob, name="complete_snp_team")
    own = update.club.own_team
    if own is None or not SnpAccount.objects.filter(club=update.club).exists():
        messages.error(request, _("El club necesita un equipo propio y una cuenta SNP para completar el equipo."))
        return redirect("backoffice:snp_request_list")
    run, state = request_manual_run(job, request.user, [own.public_id])
    if state == "busy":
        messages.error(request, _("%(job)s ya se está ejecutando o ya está pedido.") % {"job": job.name})
        return redirect("backoffice:snp_request_list")
    audit(request, "snp_request.run", obj=update.club, label=job.name, queued=state == "queued")
    if state == "queued":
        messages.success(request, _("%(job)s pedido: el lanzador lo recogerá en menos de un minuto.") % {"job": job.name})
        return redirect("backoffice:job_detail", name=job.name)
    return redirect("backoffice:run_detail", run_id=run.public_id)


@staff_required
@require_POST
def snp_request_done(request, request_id):
    """Marca como hecha la petición de actualización (solo personal, POST): el paso de SNP del club queda cumplido."""
    update = get_object_or_404(SnpUpdateRequest, public_id=request_id)
    if snp_requests.finish(update, request.user):
        audit(request, "snp_request.done", obj=update.club)
        messages.success(request, _("Petición de %(club)s marcada como hecha.") % {"club": update.club.name})
    return redirect("backoffice:snp_request_list")


@staff_required
@require_POST
def club_toggle_suspended(request, club_id):
    """Suspende (o reactiva) un club: sus miembros no pueden entrar en él. No se borra nada."""
    club = get_object_or_404(Club, public_id=club_id)
    # La acción va en el formulario: un doble envío o una pestaña antigua no deshacen la anterior.
    suspend = request.POST.get("action") == "suspend"
    if suspend == club.is_suspended:
        messages.info(request, _("El club ya estaba suspendido.") if suspend else _("El club ya estaba activo."))
        return redirect("backoffice:club_detail", club_id=club.public_id)
    audit(request, "club.suspend" if suspend else "club.reactivate", club, reason=request.POST.get("reason", "").strip()[:500])
    if not suspend:
        club.suspended_at, club.suspension_reason = None, ""
        # Se desbloquean los emails que se bloquearon al suspenderlo.
        unblocked = blocklist.unblock_club(club)
        messages.success(request, _("Club reactivado.") + (" " + ngettext(
            "%(n)s email desbloqueado.", "%(n)s emails desbloqueados.", unblocked) % {"n": unblocked} if unblocked else ""))
    else:
        club.suspended_at = timezone.now()
        club.suspension_reason = request.POST.get("reason", "").strip()[:500]
        # Emails de los miembros marcados (por defecto, los capitanes): no podrán crear
        # otro club ni unirse a ninguno.
        member_ids = [i for i in request.POST.getlist("block") if i.isdigit()]
        blocked = 0
        for m in club.memberships.filter(user_id__in=member_ids).select_related("user"):
            if m.user.email:
                blocked += blocklist.block(
                    m.user.email, user=m.user, club=club, blocked_by=request.user,
                    reason=club.suspension_reason or _("Club %(club)s suspendido") % {"club": club.name},
                )
        messages.success(request, _("Club suspendido: sus miembros ya no pueden entrar.") + (" " + ngettext(
            "%(n)s email bloqueado.", "%(n)s emails bloqueados.", blocked) % {"n": blocked} if blocked else ""))
    club.save(update_fields=["suspended_at", "suspension_reason"])
    return redirect("backoffice:club_detail", club_id=club.public_id)


@staff_required
@require_POST
def club_toggle_snp_unlimited(request, club_id):
    """
    Marca o desmarca un club como «sin límites» en «Completar equipo» (el equipo de pruebas).
    Solo el personal puede hacerlo: ya no depende del nombre del club.
    """
    club = get_object_or_404(Club, public_id=club_id)
    club.snp_unlimited = request.POST.get("action") == "enable"
    club.save(update_fields=["snp_unlimited"])
    audit(request, "club.snp_unlimited", club, enabled=club.snp_unlimited)
    messages.success(request, _("Este club ya no tiene límites en «Completar equipo».") if club.snp_unlimited
                     else _("Este club vuelve a tener los límites normales en «Completar equipo»."))
    return redirect("backoffice:club_detail", club_id=club.public_id)


@staff_required
def services(request):
    """
    Servicios de la plataforma que el personal puede apagar (solo personal): Rendimiento, SNP en la app y la lectura de SNP. De esta
    muestra su estado, los fallos seguidos, la cola de búsquedas de «Completar equipo» y el interruptor.
    """
    switch = ServiceSwitch.objects.filter(name=ServiceSwitch.SNP).select_related("changed_by").first()
    queued = SnpTeamImport.objects.filter(
        source=SnpTeamImport.WEB, status=SnpTeamImport.RUNNING, started_at__isnull=True,
    ).count()
    app_switch = ServiceSwitch.objects.filter(name=ServiceSwitch.SNP_APP).select_related("changed_by").first()
    performance_row = ServiceSwitch.objects.filter(name=ServiceSwitch.PERFORMANCE).select_related("changed_by").first()
    friends_row = ServiceSwitch.objects.filter(name=ServiceSwitch.FRIENDS).select_related("changed_by").first()
    return render(request, "backoffice/services.html", {
        "friends_enabled": friends_switch.is_enabled(), "friends_switch": friends_row,
        "performance_enabled": performance_switch.is_enabled(), "performance_switch": performance_row,
        "section": "services", "snp_enabled": snp_service.is_enabled(), "switch": switch, "queued": queued,
        "snp_app_enabled": snp_service.app_enabled(), "app_switch": app_switch,
        "alert_after": snp_service.ALERT_AFTER_FAILURES,
    })


@staff_required
@require_POST
def service_snp_toggle(request):
    """Apaga o enciende la lectura de SNP. Apagada, los capitanes ven que no está disponible y no se lanza ninguna lectura."""
    enable = request.POST.get("action") == "enable"
    snp_service.set_enabled(enable, user=request.user, reason=request.POST.get("reason", "").strip())
    audit(request, "service.snp", label="SNP", enabled=enable, reason=request.POST.get("reason", "").strip()[:300])
    messages.success(request, _("Servicio de SNP activado.") if enable else _("Servicio de SNP apagado: los capitanes verán que no está disponible."))
    return redirect(SERVICES_URL)


@staff_required
@require_POST
def service_snp_app_toggle(request):
    """
    Permite o impide que la app móvil use SNP (cuenta, importar, sincronizar y comprobar la cuenta al registrarse). Apagado,
    la app lo oculta y manda a la web; la web no cambia.
    """
    enable = request.POST.get("action") == "enable"
    reason = request.POST.get("reason", "").strip()
    snp_service.set_app_enabled(enable, user=request.user, reason=reason)
    audit(request, "service.snp_app", label="SNP en la app", enabled=enable, reason=reason[:300])
    messages.success(request, _("SNP activado en la app móvil.") if enable
                     else _("SNP apagado en la app móvil: esas opciones se hacen desde la web."))
    return redirect(SERVICES_URL)


@staff_required
@require_POST
def service_performance_toggle(request):
    """Enciende o apaga Rendimiento (los datos del reloj) para todas las cuentas. Apagarlo no borra ninguna grabación."""
    enable = request.POST.get("action") == "enable"
    reason = request.POST.get("reason", "").strip()
    performance_switch.set_enabled(enable, user=request.user, reason=reason)
    audit(request, "service.performance", label="Rendimiento", enabled=enable, reason=reason[:300])
    messages.success(request, _("Rendimiento activado.") if enable else _("Rendimiento apagado: nadie puede enviar ni ver datos del reloj."))
    return redirect(SERVICES_URL)


@staff_required
@require_POST
def service_friends_toggle(request):
    """Enciende o apaga Amigos (perfiles y partidos compartidos) para todas las cuentas. Apagarlo no borra nada."""
    enable = request.POST.get("action") == "enable"
    reason = request.POST.get("reason", "").strip()
    friends_switch.set_enabled(enable, user=request.user, reason=reason)
    audit(request, "service.friends", label="Amigos", enabled=enable, reason=reason[:300])
    messages.success(request, _("Amigos activado.") if enable else _("Amigos apagado: nadie puede entrar y no se borra nada."))
    return redirect(SERVICES_URL)


@staff_required
def user_list(request):
    """
    Lista de usuarios (solo personal). Filtros por GET: ``q`` (usuario, email o nombre) y
    ``kind`` (staff, google, no_club o inactive: sin entrar en 30 días).
    """
    q = request.GET.get("q", "").strip()
    kind = request.GET.get("kind", "")

    users = User.objects.annotate(n_clubs=Count("memberships")).order_by("-date_joined")
    if q:
        users = users.filter(
            Q(username__icontains=q) | Q(email__icontains=q) | Q(first_name__icontains=q) | Q(last_name__icontains=q)
        )
    month_ago = timezone.now() - datetime.timedelta(days=30)
    if kind == "staff":
        users = users.filter(is_staff=True)
    elif kind == "google":
        users = users.filter(pk__in=google_user_ids())
    elif kind == "no_club":
        # Las cuentas que esperan una invitación (sin club, sin personal ni desactivadas), las más antiguas primero.
        users = accounts_without_club(users).order_by("date_joined")
    elif kind == "inactive":
        users = users.filter(Q(last_login__lt=month_ago) | Q(last_login__isnull=True))

    page = _page(request, users)
    google_ids = set(
        SocialAccount.objects.filter(provider="google", user__in=[u.pk for u in page]).values_list("user_id", flat=True)
    )
    for u in page:
        u.uses_google = u.pk in google_ids

    return render(request, "backoffice/user_list.html", {
        "section": "users", "page": page, "q": q, "kind": kind, "extra": _extra(request, "q", "kind"),
    })


@staff_required
def user_detail(request, user_id):
    """
    Ficha de un usuario (solo personal): clubes, formas de entrar, invitaciones, fotos en uso
    y fotos que se le han eliminado. Incluye los jugadores a los que está enlazada la cuenta.
    """
    member = get_object_or_404(User, pk=user_id)
    providers = SocialAccount.objects.filter(user=member).values_list("provider", flat=True)
    login_methods = ([_("Contraseña")] if member.has_usable_password() else []) + [p.capitalize() for p in providers]
    return render(request, "backoffice/user_detail.html", {
        "section": "users",
        "member": member,
        "memberships": Membership.objects.filter(user=member).select_related("club").order_by("club__name"),
        "login_methods": login_methods,
        "invitation_used": Invitation.objects.filter(used_by=member).select_related("club", "created_by").first(),
        "invitations_sent": Invitation.objects.filter(created_by=member).count(),
        "linked_players": member.players.select_related("team", "team__club").order_by("team__club__name", "name"),
        "photo_checks": [
            c for c in PhotoCheck.objects.for_user(member).select_related("team", "player", "friendprofile__user", "club") if c.in_use
        ],
        "photo_removals": PhotoRemoval.objects.filter(user=member).select_related("club", "removed_by"),
        "emails": EmailLog.objects.filter(to__icontains=member.email)[:10] if member.email else [],
        "unverified": email_verification.unverified_users().filter(pk=member.pk).exists(),
        "can_impersonate": member.is_active and not member.is_staff and not member.is_superuser and member != request.user,
    })


# ---------- Procesos programados ----------

def _last_runs(jobs):
    """
    Última ejecución de cada proceso, indexada por el id del proceso. Pide una sola fila por
    proceso (sin cargar la salida ni el error de las demás ejecuciones).
    """
    last_pk = JobRun.objects.filter(job=OuterRef("pk")).order_by("-started_at").values("pk")[:1]
    pks = [pk for pk in ScheduledJob.objects.filter(pk__in=[j.pk for j in jobs]).annotate(last_pk=Subquery(last_pk))
           .values_list("last_pk", flat=True) if pk]
    return {run.job_id: run for run in JobRun.objects.filter(pk__in=pks).defer("output", "error")}


def _back(request):
    """Vuelve a la página desde la que se pulsó el botón (solo rutas de este sitio)."""
    target = request.POST.get("next", "")
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        return redirect(target)
    return redirect("backoffice:job_list")


@staff_required
def job_list(request):
    """Lista de procesos programados con su última ejecución y las ejecuciones recientes (solo personal)."""
    jobs = list(sync_jobs())
    last = _last_runs(jobs)
    day_ago = timezone.now() - datetime.timedelta(hours=24)
    for job in jobs:
        job.last_run = last.get(job.pk)
    return render(request, "backoffice/job_list.html", {
        "section": "jobs", "jobs": jobs, "scheduler": scheduler_status(), "time_zone": SCHEDULER_TIME_ZONE,
        "failed_24h": JobRun.objects.filter(status=JobRun.ERROR, started_at__gte=day_ago).count(),
        "recent_runs": JobRun.objects.select_related("job")[:10],
    })


@staff_required
def job_detail(request, name):
    """Ficha de un proceso con sus ejecuciones paginadas (solo personal)."""
    sync_jobs()
    job = get_object_or_404(ScheduledJob, name=name)
    runs = job.runs.select_related("triggered_by")
    return render(request, "backoffice/job_detail.html", {
        "section": "jobs", "job": job, "page": _page(request, runs), "time_zone": SCHEDULER_TIME_ZONE,
        "ok_count": runs.filter(status=JobRun.OK).count(), "error_count": runs.filter(status=JobRun.ERROR).count(),
    })


@staff_required
def run_list(request):
    """Log de ejecuciones de todos los procesos (solo personal), filtrable por ``status`` y ``job``."""
    status = request.GET.get("status", "")
    job_name = request.GET.get("job", "")
    runs = JobRun.objects.select_related("job", "triggered_by")
    if status in dict(JobRun.STATUSES):
        runs = runs.filter(status=status)
    if job_name:
        runs = runs.filter(job__name=job_name)
    return render(request, "backoffice/run_list.html", {
        "section": "jobs", "page": _page(request, runs), "status": status, "job_name": job_name,
        "statuses": JobRun.STATUSES, "jobs": sync_jobs(), "extra": _extra(request, "status", "job"),
    })


@staff_required
def run_detail(request, run_id):
    """Detalle de una ejecución (solo personal); la salida en directo la pide la página a run_live."""
    run = get_object_or_404(JobRun.objects.select_related("job", "triggered_by"), public_id=run_id)
    return render(request, "backoffice/run_detail.html", {"section": "jobs", "run": run})


@staff_required
@require_POST
def job_toggle(request, name):
    """Activa o pone en pausa un proceso (solo personal, POST) y vuelve a la página de origen."""
    job = get_object_or_404(ScheduledJob, name=name)
    job.enabled = not job.enabled
    job.save(update_fields=["enabled"])
    audit(request, "job.toggle", label=job.name, enabled=job.enabled)
    if job.enabled:
        messages.success(request, _("%(job)s: activado.") % {"job": job.name})
    else:
        messages.success(request, _("%(job)s: en pausa.") % {"job": job.name})
    return _back(request)


@staff_required
@require_POST
def job_run_now(request, name):
    """
    "Ejecutar ahora" (solo personal, POST). Valida los datos (``params``) y opciones del
    proceso que llegan en el formulario y lo lanza en segundo plano. Redirige a la página
    de la ejecución, o de vuelta con un error si algún dato no es válido o ya estaba en marcha.
    """
    job = get_object_or_404(ScheduledJob, name=name)
    args = []
    for param in job.spec.params if job.spec else ():
        value = request.POST.get(param.name, "").strip()
        if not re.fullmatch(param.pattern, value):
            messages.error(request, _("Indica un valor válido para «%(field)s».") % {"field": param.label})
            return redirect("backoffice:job_detail", name=job.name)
        args.append(value)
    for option in job.spec.options if job.spec else ():
        value = request.POST.get(option.name, "").strip()
        if not option.pattern:
            if value:
                args.append(option.flag)
        elif value:
            if not re.fullmatch(option.pattern, value):
                messages.error(request, _("Indica un valor válido para «%(field)s».") % {"field": option.label})
                return redirect("backoffice:job_detail", name=job.name)
            args += [option.flag, value]
    run, state = request_manual_run(job, request.user, args)
    if state == "busy":
        messages.error(request, _("%(job)s ya se está ejecutando o ya está pedido.") % {"job": job.name})
        return _back(request)
    audit(request, "job.run", label=job.name, args=args, queued=state == "queued")
    if state == "queued":
        messages.success(request, _("%(job)s pedido: el lanzador lo recogerá en menos de un minuto.") % {"job": job.name})
        return redirect("backoffice:job_detail", name=job.name)
    return redirect("backoffice:run_detail", run_id=run.public_id)


@staff_required
def run_live(request, run_id):
    """Salida de una ejecución a partir de `offset`, para la consola en directo."""
    run = get_object_or_404(JobRun, public_id=run_id)
    try:
        offset = max(int(request.GET.get("offset", 0)), 0)
    except ValueError:
        offset = 0
    output = run.output or ""
    return JsonResponse({
        "status": run.status,
        "status_label": run.get_status_display(),
        "finished": run.status != JobRun.RUNNING,
        "output": output[offset:],
        "offset": len(output),
        "error": run.error if run.status == JobRun.ERROR else "",
        "duration": duration_filter(run.duration) if run.finished_at else "",
    })


# ---------- Consola SQL ----------

def _csv_response(result, filename):
    """CSV que Excel abre bien en español: UTF-8 con BOM y separador punto y coma."""
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response.write("﻿")
    writer = csv.writer(response, delimiter=";")
    writer.writerow([csv_safe(c) for c in result.columns])
    for row in result.rows:
        writer.writerow([csv_safe(v) for v in row])
    return response


def _export_name(saved):
    """Nombre del CSV exportado: el de la consulta guardada (o 'consulta') con la fecha y hora."""
    base = slugify(saved.name) if saved else "consulta"
    return f"zyra-{base}-{timezone.localtime():%Y%m%d-%H%M}.csv"


@superuser_required
def sql_console(request):
    """
    Consola SQL de solo lectura (solo superusuarios).

    GET muestra la consola (con la consulta guardada de ``?saved=`` si se indica). POST
    según ``action``: ``run`` ejecuta la consulta y ``export`` la descarga en CSV (ambas
    quedan en QueryLog); ``save`` la valida y la guarda o actualiza por nombre, y redirige
    a la consola con ella cargada.
    """
    saved = None
    if request.GET.get("saved"):
        saved = SavedQuery.objects.filter(public_id=request.GET["saved"]).first()
    query = request.POST.get("sql") if request.method == "POST" else (saved.sql if saved else "")
    action = request.POST.get("action", "")
    result = error = None

    if request.method == "POST" and action in ("run", "export"):
        export = action == "export"
        log = QueryLog(user=request.user, sql=query or "", exported=export)
        try:
            result = sql.run(query, limit=sql.EXPORT_LIMIT if export else sql.DISPLAY_LIMIT)
            log.row_count, log.duration_ms = result.row_count, result.duration_ms
        except sql.QueryError as exc:
            error = log.error = str(exc)
        log.save()
        audit(request, "sql.export" if export else "sql.run", label=(query or "")[:150], rows=log.row_count, error=log.error[:200])
        if export and result:
            return _csv_response(result, _export_name(saved))

    elif request.method == "POST" and action == "save":
        name = request.POST.get("name", "").strip()
        try:
            sql.validate(query)
        except sql.QueryError as exc:
            error = str(exc)
        else:
            if not name:
                error = _("Ponle un nombre a la consulta para guardarla.")
            else:
                every = request.POST.get("export_every", "")
                recipients = [e.strip().lower() for e in request.POST.get("export_to", "").replace(";", ",").split(",") if e.strip()]
                staff_emails = set(User.objects.filter(is_staff=True, is_active=True).exclude(email="").values_list("email", flat=True))
                staff_lower = {e.lower() for e in staff_emails}
                if every not in dict(SavedQuery.EXPORT_EVERY):
                    every = ""
                if every and (not recipients or any(r not in staff_lower for r in recipients)):
                    messages.error(request, _("La exportación programada solo puede enviarse a emails del personal de Zyra."))
                    return redirect("backoffice:sql_console")
                saved, created = SavedQuery.objects.update_or_create(
                    name=name, defaults={"sql": sql.clean(query), "description": request.POST.get("description", "").strip()[:255],
                                         "created_by": request.user, "export_every": every,
                                         "export_to": ", ".join(recipients) if every else ""},
                )
                audit(request, "sql.save", saved, label=saved.name, created=created, export_every=every, recipients=recipients if every else [])
                if created:
                    messages.success(request, _("Consulta «%(name)s» guardada.") % {"name": saved.name})
                else:
                    messages.success(request, _("Consulta «%(name)s» actualizada.") % {"name": saved.name})
                return redirect(f'{reverse("backoffice:sql_console")}?saved={saved.public_id}')

    return render(request, "backoffice/sql_console.html", {
        "section": "sql", "console_available": sql.available(), "query": query or "", "result": result, "error": error, "saved": saved,
        "saved_queries": SavedQuery.objects.all(), "schema": sql.schema(),
        "history": QueryLog.objects.filter(user=request.user)[:15],
        "export_choices": SavedQuery.EXPORT_EVERY, "display_limit": sql.DISPLAY_LIMIT, "export_limit": sql.EXPORT_LIMIT, "timeout": sql.TIMEOUT_SECONDS,
    })


@superuser_required
@require_POST
def sql_delete_saved(request, query_id):
    """Borra una consulta guardada (solo superusuarios, POST) y vuelve a la consola."""
    saved = get_object_or_404(SavedQuery, public_id=query_id)
    audit(request, "sql.delete", saved, label=saved.name)
    saved.delete()
    messages.success(request, _("Consulta «%(name)s» borrada.") % {"name": saved.name})
    return redirect("backoffice:sql_console")


@superuser_required
def sql_log(request):
    """Auditoría de las consultas lanzadas o exportadas desde la consola (solo superusuarios)."""
    return render(request, "backoffice/sql_log.html", {
        "section": "sql", "page": _page(request, QueryLog.objects.select_related("user")),
    })


# ---------- Importación de datos ----------

PREVIEW_ROWS = 100


@superuser_required
def import_list(request):
    """
    Importación de datos, primer paso (solo superusuarios).

    GET muestra el formulario y las importaciones anteriores. POST recibe objeto, modo,
    club y fichero CSV, comprueba que se puede leer, crea el ImportJob en borrador con un
    emparejamiento de columnas propuesto y redirige a import_map.
    """
    if request.method == "POST":
        entity_key, mode = request.POST.get("entity"), request.POST.get("mode")
        club_id = request.POST.get("club", "")
        club = Club.objects.filter(pk=club_id).first() if club_id.isdigit() else None
        upload = request.FILES.get("file")
        error = None
        if entity_key not in importer.ENTITIES or mode not in dict(importer.MODES) or club is None:
            error = _("Elige qué importar, a qué club y cómo.")
        elif upload is None:
            error = _("Sube un fichero CSV.")
        else:
            try:
                text = importer.decode(upload.read())
                headers, _rows = importer.read_csv(text)
            except importer.ImportFileError as exc:
                error = str(exc)
        if error:
            messages.error(request, error)
            return redirect("backoffice:import_list")
        job = ImportJob.objects.create(
            user=request.user, club=club, entity=entity_key, mode=mode, filename=upload.name[:255], content=text,
            mapping=importer.guess_mapping(importer.ENTITIES[entity_key], headers),
        )
        return redirect("backoffice:import_map", job_id=job.public_id)

    return render(request, "backoffice/import_list.html", {
        "section": "import", "entities": importer.ENTITIES.values(), "modes": importer.MODES,
        "clubs": Club.objects.order_by("name"), "page": _page(request, ImportJob.objects.select_related("club", "user")),
        "max_rows": importer.MAX_ROWS,
    })


def _draft(job_id):
    """ImportJob en borrador con ese id público, o 404 (ya confirmada o deshecha)."""
    return get_object_or_404(ImportJob.objects.select_related("club"), public_id=job_id, status=ImportJob.DRAFT)


@superuser_required
def import_map(request, job_id):
    """
    Emparejamiento de columnas del fichero con los campos (solo superusuarios). GET muestra
    las columnas y unas filas de muestra; POST guarda el emparejamiento y redirige a la
    previsualización.
    """
    job = _draft(job_id)
    entity = job.entity_spec
    headers, rows = importer.read_csv(job.content)
    if request.method == "POST":
        mapping = {}
        for f in entity.all_fields():
            value = request.POST.get(f"map_{f.name}", "")
            if value.isdigit() and int(value) < len(headers):
                mapping[f.name] = int(value)
        job.mapping = mapping
        job.save(update_fields=["mapping"])
        return redirect("backoffice:import_preview", job_id=job.public_id)
    return render(request, "backoffice/import_map.html", {
        "section": "import", "job": job, "entity": entity, "headers": list(enumerate(headers)),
        "sample": rows[:3], "fields": [(f, job.mapping.get(f.name)) for f in entity.all_fields()],
    })


def _show(value):
    """Valor para mostrar en la previsualización (sí/no en lugar de True/False)."""
    if isinstance(value, bool):
        return _("sí") if value else _("no")
    return value


def _validate(job):
    """Valida todas las filas del fichero de la importación sin guardar nada."""
    headers, rows = importer.read_csv(job.content)
    return importer.process(job.entity_spec, job.club, job.mode, headers, rows, job.mapping)


@superuser_required
def import_preview(request, job_id):
    """
    Previsualización de una importación (solo superusuarios): valida todas las filas y
    muestra las que tienen errores (o, si no hay, las primeras PREVIEW_ROWS). Con
    ``?errors=csv`` descarga los errores en CSV. Si falla el fichero entero, vuelve a import_map.
    """
    job = _draft(job_id)
    try:
        results = _validate(job)
    except importer.ImportFileError as exc:
        messages.error(request, str(exc))
        return redirect("backoffice:import_map", job_id=job.public_id)

    if request.GET.get("errors") == "csv":
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="errores-{slugify(job.filename)}.csv"'
        response.write("﻿")
        writer = csv.writer(response, delimiter=";")
        writer.writerow([_("Línea"), _("Errores")])
        for r in results:
            if not r.ok:
                writer.writerow([r.line, csv_safe(" | ".join(r.errors))])
        return response

    errors = [r for r in results if not r.ok]
    entity = job.entity_spec
    fields = [f for f in entity.all_fields() if f.name in job.mapping]
    return render(request, "backoffice/import_preview.html", {
        "section": "import", "job": job, "entity": entity, "fields": fields,
        "rows": [(r, [_show(r.values.get(f.name, "")) for f in fields]) for r in (errors or results)[:PREVIEW_ROWS]],
        "total": len(results), "errors": len(errors),
        "creates": sum(r.action == importer.CREATE for r in results if r.ok),
        "updates": sum(r.action == importer.UPDATE for r in results if r.ok),
        "preview_rows": PREVIEW_ROWS,
    })


@superuser_required
@require_POST
def import_confirm(request, job_id):
    """
    Confirma una importación (solo superusuarios, POST). Si alguna fila falla no se guarda
    nada y vuelve a la previsualización; si va bien, marca la importación como hecha.
    """
    job = _draft(job_id)
    try:
        results = importer.run_import(job)
    except importer.ImportFileError as exc:
        messages.error(request, str(exc))
        return redirect("backoffice:import_map", job_id=job.public_id)
    if any(not r.ok for r in results):
        messages.error(request, _("Hay filas con errores: no se ha importado nada."))
        return redirect("backoffice:import_preview", job_id=job.public_id)
    job.status, job.finished_at = ImportJob.DONE, timezone.now()
    audit(request, "import.confirm", job, label=job.filename, entity=job.entity, club=job.club.name, mode=job.mode)
    job.created_count = len(job.result["created"])
    job.updated_count = len(job.result["updated"])
    job.save()
    messages.success(request, _("Importación hecha: %(created)s creados y %(updated)s actualizados.") % {
        "created": job.created_count, "updated": job.updated_count,
    })
    return redirect("backoffice:import_list")


@superuser_required
@require_POST
def import_undo(request, job_id):
    """Deshace una importación (solo superusuarios, POST): borra lo creado y restaura lo cambiado."""
    job = get_object_or_404(ImportJob, public_id=job_id, status=ImportJob.DONE)
    deleted, restored = importer.undo_import(job)
    audit(request, "import.undo", job, label=job.filename, deleted=deleted, restored=restored)
    job.status, job.undone_at = ImportJob.UNDONE, timezone.now()
    job.save(update_fields=["status", "undone_at"])
    messages.success(request, _("Importación deshecha: %(deleted)s borrados y %(restored)s restaurados.") % {
        "deleted": deleted, "restored": restored,
    })
    return redirect("backoffice:import_list")


@superuser_required
def import_template(request, entity):
    """Descarga la plantilla CSV de un objeto importable (solo superusuarios); 404 si no existe."""
    spec = importer.ENTITIES.get(entity)
    if spec is None:
        raise Http404
    response = HttpResponse(importer.template_csv(spec), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="plantilla-{entity}.csv"'
    return response


# ---------- Fotos subidas ----------
# El personal revisa las fotos que suben los usuarios (escudos y fotos de jugador) y
# elimina las que no cumplen los términos y condiciones: se avisa por email al jugador
# (o a quien subió el escudo) y queda registrado (PhotoRemoval). Las veces que le ha
# pasado a cada usuario se ven aquí y en su ficha. Rekognition (core/moderation.py) es
# opcional y está desactivado por defecto: sin él todas las fotos llegan «Sin validar».

PHOTO_FILTERS = [PhotoCheck.UNCHECKED, PhotoCheck.REJECTED, PhotoCheck.APPROVED]


def _remove_photo(check):
    """Quita la foto del equipo o jugador (el fichero se borra al guardar, core/images.py)."""
    subject = check.subject
    if check.in_use:
        subject.photo = None
        subject.save(update_fields=["photo"])
        return True
    return False


def _remove_and_notify(request, checks, reason=""):
    """
    Elimina las fotos en uso de ``checks``, registra cada una (PhotoRemoval) y manda un
    solo correo a cada afectado. Devuelve (fotos eliminadas, avisados, sin poder avisar).
    """
    by_owner = {}
    removed_photos = set()
    for check in checks:
        subject, owner, club = check.subject_label, check.owner, check.club
        # Una misma foto puede tener más de un registro: se cuenta una sola vez.
        if check.photo not in removed_photos and _remove_photo(check):
            removed_photos.add(check.photo)
            by_owner.setdefault(owner, []).append((subject, club))
        check.delete()
    removed = notified = not_notified = 0
    for owner, items in by_owner.items():
        removals = [
            PhotoRemoval.objects.create(
                user=owner, club=club, subject=subject, reason=reason, removed_by=request.user,
            )
            for subject, club in items
        ]
        removed += len(removals)
        total = PhotoRemoval.objects.filter(user=owner).count() if owner else 0
        sent = send_photo_removed_email(
            owner, [subject for subject, _club in items], reason=reason, removals=total,
            site_url=request.build_absolute_uri("/"),
        )
        if sent:
            PhotoRemoval.objects.filter(pk__in=[r.pk for r in removals]).update(email_sent=True)
            notified += 1
        else:
            not_notified += 1
    return removed, notified, not_notified


def _report_removal(request, removed, notified, not_notified):
    """Mensajes para el personal con el resultado de eliminar fotos."""
    if not removed:
        messages.info(request, _("Esa foto ya no se usaba."))
        return
    messages.success(request, ngettext("%(n)s foto eliminada.", "%(n)s fotos eliminadas.", removed) % {"n": removed})
    if notified:
        messages.success(request, _("Usuario avisado por email."))
    if not_notified:
        messages.warning(request, _("No se ha podido avisar por email (el usuario no tiene email o falló el envío)."))


@staff_required
def photo_list(request):
    """
    Revisión de fotos subidas (solo personal), filtradas por estado (``status``, por
    defecto sin validar). Muestra cuántas fotos se le han eliminado ya a cada usuario y el
    estado de Rekognition.
    """
    status = request.GET.get("status", PhotoCheck.UNCHECKED)
    if status not in PHOTO_FILTERS:
        status = PhotoCheck.UNCHECKED
    checks = (
        PhotoCheck.objects.filter(status=status)
        .select_related("club", "uploaded_by", "team", "player__user", "friendprofile__user")
        .order_by("-created_at")
    )
    # Las rechazadas no se guardan; del resto solo importan las que siguen en uso.
    if status != PhotoCheck.REJECTED:
        checks = checks.in_use()
    page = _page(request, checks)
    owners = {c.owner.pk for c in page if c.owner}
    strikes = dict(
        PhotoRemoval.objects.filter(user__in=owners).values_list("user").annotate(n=Count("id")).order_by()
    )
    for c in page:
        c.strikes = strikes.get(c.owner.pk, 0) if c.owner else 0
    # Las rechazadas no tienen foto guardada; del resto solo cuentan las que llegaron a guardarse.
    counts = dict(PhotoCheck.objects.in_use().values_list("status").annotate(n=Count("id")).order_by())
    counts[PhotoCheck.REJECTED] = PhotoCheck.objects.filter(status=PhotoCheck.REJECTED).count()
    return render(request, "backoffice/photo_list.html", {
        "section": "photos",
        "status": status,
        "filters": [(s, label, counts.get(s, 0)) for s, label in PhotoCheck.STATUSES],
        "page": page,
        "recent_removals": PhotoRemoval.objects.select_related("user", "club", "removed_by")[:10],
        "rekognition_enabled": settings.REKOGNITION_ENABLED,
        "calls_this_month": moderation.calls_this_month(),
        "monthly_limit": settings.REKOGNITION_MONTHLY_LIMIT,
        "free_until": settings.REKOGNITION_FREE_UNTIL,
        "not_validating": moderation.free_tier_status(),
    })


@staff_required
@require_POST
def photo_delete(request, check_id):
    """
    Elimina una foto (solo personal, POST) con el motivo indicado, avisa por email a su
    dueño y vuelve a la página de origen.
    """
    check = get_object_or_404(PhotoCheck.objects.select_related("team", "player__user", "friendprofile__user", "uploaded_by", "club"), public_id=check_id)
    audit(request, "photo.delete", check, label=check.subject_label, reason=request.POST.get("reason", "").strip()[:500])
    _report_removal(request, *_remove_and_notify(request, [check], request.POST.get("reason", "").strip()[:500]))
    return _back_to(request, "backoffice:photo_list")


@staff_required
@require_POST
def photo_approve(request, check_id):
    """El personal da por buena una foto pendiente: queda «Validada», como las que aprueba Rekognition."""
    check = get_object_or_404(PhotoCheck, public_id=check_id)
    check.status = PhotoCheck.APPROVED
    check.save(update_fields=["status"])
    audit(request, "photo.approve", check, label=check.subject_label)
    messages.success(request, _("Foto marcada como validada."))
    return _back_to(request, "backoffice:photo_list")


@staff_required
@require_POST
def user_photos_delete(request, user_id):
    """Elimina todas las fotos que ha subido un usuario (o de su jugador) y siguen en uso."""
    member = get_object_or_404(User, pk=user_id)
    checks = (
        PhotoCheck.objects.for_user(member).select_related("team", "player__user", "friendprofile__user", "uploaded_by", "club")
    )
    audit(request, "user.photos_delete", member, label=member.get_username(), reason=request.POST.get("reason", "").strip()[:500])
    _report_removal(request, *_remove_and_notify(request, list(checks), request.POST.get("reason", "").strip()[:500]))
    return redirect("backoffice:user_detail", user_id=member.pk)


@staff_required
@require_POST
def user_toggle_active(request, user_id):
    """Suspende (o reactiva) la cuenta de un usuario: suspendida, no puede iniciar sesión."""
    member = get_object_or_404(User, pk=user_id)
    if member == request.user or member.is_superuser:
        messages.error(request, _("No puedes suspender esta cuenta."))
    elif (request.POST.get("action") == "activate") == member.is_active:
        messages.info(request, _("La cuenta ya estaba activa.") if member.is_active else _("La cuenta ya estaba suspendida."))
    else:
        member.is_active = not member.is_active
        member.save(update_fields=["is_active"])
        audit(request, "user.activate" if member.is_active else "user.deactivate", member, label=member.get_username())
        messages.success(request, _("Cuenta reactivada.") if member.is_active else _("Cuenta suspendida: ya no puede iniciar sesión."))
    return redirect("backoffice:user_detail", user_id=member.pk)


def _back_to(request, default):
    """Vuelve a la página de ``next`` si es de este sitio; si no, a la vista `default`."""
    target = request.POST.get("next", "")
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        return redirect(target)
    return redirect(default)


# ---------- Emails bloqueados ----------

@staff_required
def blocked_email_list(request):
    """Lista de emails bloqueados (solo personal), con búsqueda por ``q``."""
    q = request.GET.get("q", "").strip()
    emails = BlockedEmail.objects.select_related("club", "blocked_by")
    if q:
        # Por el principio del email normalizado (usa el índice) o por cualquier parte del
        # email tal y como se escribió (p. ej. el dominio). Solo afecta a esta página: la
        # comprobación al registrarse o unirse es siempre una búsqueda exacta por índice.
        emails = emails.filter(Q(email__startswith=blocklist.normalize_email(q)) | Q(original_email__icontains=q))
    return render(request, "backoffice/blocked_email_list.html", {
        "section": "blocked", "page": _page(request, emails), "q": q,
        "extra": "&" + urlencode({"q": q}) if q else "",
    })


@staff_required
@require_POST
def blocked_email_add(request):
    """Bloquea un email a mano (solo personal, POST) y vuelve a la lista."""
    email = request.POST.get("email", "").strip()
    if "@" not in email:
        messages.error(request, _("Escribe un email válido."))
    elif blocklist.block(email, reason=request.POST.get("reason", "").strip(), blocked_by=request.user):
        audit(request, "email.block", label=email, reason=request.POST.get("reason", "").strip()[:300])
        messages.success(request, _("%(email)s bloqueado.") % {"email": email})
    else:
        messages.info(request, _("%(email)s ya estaba bloqueado.") % {"email": email})
    return redirect("backoffice:blocked_email_list")


@staff_required
@require_POST
def blocked_email_delete(request, blocked_id):
    """Desbloquea un email (solo personal, POST) y vuelve a la página de origen."""
    blocked = get_object_or_404(BlockedEmail, public_id=blocked_id)
    audit(request, "email.unblock", label=blocked.original_email)
    blocked.delete()
    messages.success(request, _("%(email)s desbloqueado.") % {"email": blocked.original_email})
    return _back_to(request, "backoffice:blocked_email_list")


# ---------- Cuentas con el email sin confirmar ----------

def _deadline_days(request):
    """Días de plazo del aviso: el ``days`` del formulario (1 a 60) o el valor por defecto de los ajustes."""
    raw = request.POST.get("days", "")
    if raw.isdigit() and 1 <= int(raw) <= 60:
        return int(raw)
    return settings.UNVERIFIED_ACCOUNT_DEADLINE_DAYS


def _with_last_deadline(users):
    """Anota en cada cuenta ``last_deadline``: el plazo de su último aviso (None si no se le ha avisado)."""
    last = AccountNoticeLog.objects.filter(action=AccountNoticeLog.WARNING, user=OuterRef("pk")).order_by("-created_at")
    return users.annotate(last_deadline=Subquery(last.values("deadline_at")[:1]))


def _pending_user_or_404(user_id):
    """Cuenta sin confirmar con ese id (con ``last_deadline``); 404 si no existe, ya está confirmada o es del personal."""
    return get_object_or_404(_with_last_deadline(email_verification.unverified_users()), pk=user_id)


@staff_required
def unverified_list(request):
    """
    Cuentas con el email sin confirmar (solo personal): cuándo se registraron, el último aviso
    enviado y su plazo, con las acciones de avisar y eliminar, y debajo el registro de avisos y
    eliminaciones. Filtros por GET: ``q`` (usuario o email) y ``state`` (``no_notice`` sin avisar,
    ``waiting`` avisadas dentro de plazo, ``overdue`` avisadas con el plazo vencido).
    """
    q = request.GET.get("q", "").strip()
    state = request.GET.get("state", "")
    now = timezone.now()
    users = _with_last_deadline(email_verification.unverified_users())
    if q:
        users = users.filter(Q(username__icontains=q) | Q(email__icontains=q))
    if state == "no_notice":
        users = users.filter(last_deadline__isnull=True)
    elif state == "waiting":
        users = users.filter(last_deadline__gt=now)
    elif state == "overdue":
        users = users.filter(last_deadline__lte=now)
    page = _page(request, users)
    for u in page:
        u.overdue = bool(u.last_deadline and u.last_deadline <= now)
    return render(request, "backoffice/unverified_list.html", {
        "section": "unverified", "page": page, "q": q, "state": state, "extra": _extra(request, "q", "state"),
        "default_days": settings.UNVERIFIED_ACCOUNT_DEADLINE_DAYS,
        "log": AccountNoticeLog.objects.all()[:50],
    })


@staff_required
@require_POST
def unverified_warn(request, user_id):
    """
    Envía el aviso de cuenta sin confirmar (solo personal, POST): el correo lleva el enlace de
    confirmación y el plazo (``days``, por defecto el de los ajustes) tras el cual se podrá eliminar la
    cuenta. Queda anotado en el registro con quién lo envió, aunque el correo falle.
    """
    member = _pending_user_or_404(user_id)
    deadline = timezone.now() + datetime.timedelta(days=_deadline_days(request))
    sent = send_unverified_account_email(member, email_verification.confirmation_url(request, member), deadline)
    audit(request, "account.warn", member, label=member.get_username(), deadline=deadline.date().isoformat(), email_sent=sent)
    AccountNoticeLog.objects.create(
        action=AccountNoticeLog.WARNING, user=member, username=member.username, email=member.email,
        joined_at=member.date_joined, deadline_at=deadline, email_sent=sent,
        performed_by=request.user, performed_by_name=request.user.username,
    )
    if sent:
        messages.success(request, _("Aviso enviado a %(email)s.") % {"email": member.email})
    else:
        messages.error(request, _("No se pudo enviar el correo a %(email)s; queda anotado en el registro.") % {"email": member.email})
    return _back_to(request, "backoffice:unverified_list")


@staff_required
@require_POST
def unverified_delete(request, user_id):
    """
    Elimina una cuenta sin confirmar (solo personal, POST). Solo se permite si su último aviso ya
    venció, y hay que repetir su nombre de usuario como confirmación. Se usa ``delete_account``, así que
    una cuenta con capitanía pendiente no se borra. Queda anotado en el registro.
    """
    member = _pending_user_or_404(user_id)
    if member.last_deadline is None or member.last_deadline > timezone.now():
        messages.error(request, _("Solo se puede eliminar una cuenta a la que se ha avisado y cuyo plazo ha vencido."))
    elif request.POST.get("typed_target", "").strip().casefold() != member.username.casefold():
        messages.error(request, _("Escribe el nombre de usuario para confirmar la eliminación."))
    else:
        entry = AccountNoticeLog(
            action=AccountNoticeLog.DELETED, username=member.username, email=member.email, joined_at=member.date_joined,
            performed_by=request.user, performed_by_name=request.user.username,
        )
        try:
            delete_account(member)
        except CaptaincyError as error:
            messages.error(request, str(error))
        else:
            entry.save()
            audit(request, "account.delete", label=entry.username, email=entry.email)
            messages.success(request, _("Cuenta %(username)s eliminada.") % {"username": entry.username})
    return _back_to(request, "backoffice:unverified_list")


# ---------- Aspecto de las competiciones ----------

@staff_required
def competition_list(request):
    """Color y escudo en imagen de cada competición (solo personal). Las reglas siguen en el código."""
    rows = {row.code: row for row in CompetitionStyle.objects.all()}
    items = []
    for rules in COMPETITIONS.values():
        row = rows.get(rules.code)
        items.append({
            "rules": rules,
            "color": row.color if row and COLOR_RE.match(row.color) else rules.color,
            "default_color": rules.color,
            "crest": row.crest.url if row and row.crest else "",
        })
    return render(request, "backoffice/competition_list.html", {"section": "competitions", "items": items})


@staff_required
@require_POST
def competition_style_save(request, code):
    """Guarda el color y el escudo de una competición (solo personal, POST) y vuelve a la lista."""
    rules = COMPETITIONS.get(code)
    if rules is None:
        raise Http404
    color = request.POST.get("color", "").strip()
    if color and not COLOR_RE.match(color):
        messages.error(request, _("El color tiene que ser un hexadecimal como #DBA400."))
        return redirect("backoffice:competition_list")
    row, _created = CompetitionStyle.objects.get_or_create(code=code)
    changes = {}
    # Sin ajuste propio (la casilla o el mismo color de la ficha) se guarda vacío y vale el de la ficha.
    if request.POST.get("reset_color") or color.lower() == rules.color.lower():
        color = ""
    if color != row.color:
        changes["color"] = color or "—"
        row.color = color
    upload = request.FILES.get("crest")
    old_crest = row.crest.name if row.crest else ""
    if upload:
        try:
            content = process_image(upload)
        except ValidationError as error:
            messages.error(request, error.messages[0])
            return redirect("backoffice:competition_list")
        row.crest.save(content.name, content, save=False)
        changes["crest"] = "nuevo"
    elif request.POST.get("remove_crest") and old_crest:
        row.crest = None
        changes["crest"] = "quitado"
    row.save()
    # El fichero anterior se borra una vez guardado el cambio.
    if old_crest and (row.crest.name if row.crest else "") != old_crest:
        row._meta.get_field("crest").storage.delete(old_crest)
    if changes:
        audit(request, "competition.style", label=str(rules.name), **changes)
        messages.success(request, _("%(name)s guardada.") % {"name": rules.name})
    return redirect("backoffice:competition_list")
