"""
Alertas por correo al personal: se avisa cuando un problema empieza, un recordatorio si sigue
pasado un día, y otra vez cuando se resuelve (no en cada pasada). Lo ejecuta ``send_staff_alerts``.
"""
import datetime

from django.contrib.auth import get_user_model
from django.db.models import Sum
from django.utils import timezone
from django.utils.translation import gettext as _

from django.utils.html import format_html

from core.emails import build_email
from players import snp_requests

from . import serverhealth, technical
from .metrics import attention_counts, email_quota
from .models import AlertState, DailyMetric, RequestMetric, ScheduledJob

REMIND_EVERY = datetime.timedelta(hours=24)
FAILING_JOB_RUNS = 3
SNP_FAILING_CLUBS = 3
ERRORS_PER_HOUR = 10
# Alertas de salud técnica y uso (de las métricas de hoy): umbral y mínimo de datos para que no salten con cifras pequeñas.
SERVER_ERROR_PCT, SERVER_ERROR_MIN_REQUESTS = 2.0, 100
SLOW_P95_MS, SLOW_MIN_REQUESTS = 2000, 30
BOUNCE_PCT, BOUNCE_MIN_EVENTS = 5.0, 20
LOGINS_LOCKED = 20
APP_DROP_RATIO, APP_DROP_MIN_AVERAGE = 0.5, 5
# Alertas que el panel de Salud técnica marca como críticas (el resto, como aviso).
CRITICAL = {"scheduler", "web_errors", "server_errors", "jobs_stuck", "web_down", "disk_full"}


def current_problems(now=None, counts=None):
    """Problemas de ahora mismo: dict {clave: texto}. Una clave que no aparece está resuelta. ``counts``: contadores ya calculados."""
    now = now or timezone.now()
    counts = counts or attention_counts()
    problems = {}
    if counts["scheduler_late"]:
        problems["scheduler"] = _("El lanzador de procesos no está en marcha.")
    if counts["results_failed"]:
        problems["results"] = _("Hay %(n)s avisos de resultado fallidos en los últimos 7 días.") % {"n": counts["results_failed"]}
    if counts["reports_failed"]:
        problems["reports"] = _("Hay %(n)s informes de convocatoria fallidos en los últimos 7 días.") % {"n": counts["reports_failed"]}
    if counts["snp_requests"] > snp_requests.ALERT_OPEN_REQUESTS:
        problems["snp_requests"] = _("Hay %(n)s peticiones de actualización desde SNP esperando.") % {"n": counts["snp_requests"]}
    if counts["snp_failing"] >= SNP_FAILING_CLUBS:
        problems["snp"] = _("%(n)s clubes tienen la sincronización de SNP fallando.") % {"n": counts["snp_failing"]}
    quota = email_quota(now)
    if quota["state"] != "ok":
        problems["email_quota"] = _("Quedan %(n)s correos de %(limit)s hoy.") % {"n": quota["remaining"], "limit": quota["limit"]}
    errors = RequestMetric.objects.filter(minute__gte=now - datetime.timedelta(hours=1)).aggregate(n=Sum("errors"))["n"] or 0
    if errors >= ERRORS_PER_HOUR:
        problems["web_errors"] = _("%(n)s errores 500 en la última hora.") % {"n": errors}
    problems.update(technical_problems(now))
    problems.update(server_problems())
    failing = list(ScheduledJob.objects.filter(consecutive_failures__gte=FAILING_JOB_RUNS).values_list("name", flat=True))
    if failing:
        problems["jobs"] = _("Procesos fallando varias veces seguidas: %(jobs)s.") % {"jobs": ", ".join(failing)}
    stuck = stuck_jobs(now)
    if stuck:
        problems["jobs_stuck"] = _("Procesos que llevan demasiado tiempo en marcha: %(jobs)s.") % {
            "jobs": ", ".join(f"{name} ({minutes} min)" for name, minutes in stuck)}
    return problems


def app_drop(today):
    """
    ``(ayer, media)`` de usuarios activos de la app si ayer fueron menos de ``APP_DROP_RATIO`` de la media de los 7 días anteriores
    (con una media de al menos ``APP_DROP_MIN_AVERAGE``, para no avisar con pocos usuarios); si no, None.
    """
    yesterday = today - datetime.timedelta(days=1)
    last = DailyMetric.objects.filter(date=yesterday).values_list("dau_app", flat=True).first()
    before = list(DailyMetric.objects.filter(date__gte=yesterday - datetime.timedelta(days=7), date__lt=yesterday)
                  .values_list("dau_app", flat=True))
    if last is None or not before:
        return None
    average = sum(before) / len(before)
    return (last, round(average)) if average >= APP_DROP_MIN_AVERAGE and last < average * APP_DROP_RATIO else None


def technical_problems(now=None):
    """Alertas de salud técnica y uso con las cifras de hoy: errores 5xx, endpoint lento, spam y rebotes, bloqueos de login y caída de la app."""
    today = timezone.localtime(now or timezone.now()).date()
    problems = {}
    health = technical.endpoint_health(1, today=today)
    if health["requests"] >= SERVER_ERROR_MIN_REQUESTS and health["pct_5xx"] >= SERVER_ERROR_PCT:
        problems["server_errors"] = _("%(pct)s %% de errores 5xx hoy (%(n)s de %(total)s peticiones).") % {
            "pct": health["pct_5xx"], "n": health["errors_5xx"], "total": health["requests"]}
    slow = [r for r in health["rows"] if r["requests"] >= SLOW_MIN_REQUESTS and r["p95"] > SLOW_P95_MS]
    if slow:
        worst = max(slow, key=lambda r: r["p95"])
        problems["slow_endpoint"] = _("Endpoint lento: %(route)s, p95 de %(ms)s ms (%(n)s peticiones hoy).") % {
            "route": worst["route"], "ms": worst["p95"], "n": worst["requests"]}
    emails = technical.email_health(1, today=today)
    hard = next((r["n"] for r in emails["rows"] if r["event"] == "hard_bounce"), 0)
    if emails["spam"] or (emails["total"] >= BOUNCE_MIN_EVENTS and 100 * hard / emails["total"] >= BOUNCE_PCT):
        problems["brevo"] = _("Brevo informa de %(spam)s avisos de spam y %(hard)s rebotes definitivos hoy.") % {"spam": emails["spam"], "hard": hard}
    locked = technical.login_health(1, today=today)["locked"]
    if locked >= LOGINS_LOCKED:
        problems["login_locked"] = _("%(n)s inicios de sesión bloqueados por demasiados intentos hoy.") % {"n": locked}
    drop = app_drop(today)
    if drop:
        problems["app_drop"] = _("Ayer hubo %(last)s usuarios activos en la app, frente a una media de %(avg)s en los 7 días anteriores.") % {
            "last": drop[0], "avg": drop[1]}
    return problems


def server_problems():
    """Alertas de disponibilidad y recursos con las muestras de ``check_server_health``: web caída, disco casi lleno y memoria alta."""
    problems = {}
    if serverhealth.web_is_down():
        problems["web_down"] = _("La web no responde a la comprobación de disponibilidad (/healthz/).")
    sample = serverhealth.latest()["sample"]
    if sample is None:
        return problems
    if sample.disk_used_pct is not None and sample.disk_used_pct >= serverhealth.DISK_WARN_PCT:
        key = "disk_full" if sample.disk_used_pct >= serverhealth.DISK_CRITICAL_PCT else "disk_low"
        problems[key] = _("El disco del servidor está al %(pct)s %% (quedan %(free)s MB).") % {"pct": sample.disk_used_pct, "free": sample.disk_free_mb}
    if sample.mem_used_pct is not None and sample.mem_used_pct >= serverhealth.MEMORY_WARN_PCT:
        problems["memory_high"] = _("La memoria del servidor está al %(pct)s %%.") % {"pct": sample.mem_used_pct}
    return problems


def active_alerts(now=None, counts=None):
    """Alertas activas para el panel de Salud técnica: ``key``, ``text``, ``critical`` y desde cuándo (``since``, si ya estaba anotada)."""
    problems = current_problems(now, counts)
    since = dict(AlertState.objects.filter(active=True, name__in=problems).values_list("name", "since"))
    return [{"key": key, "text": text, "critical": key in CRITICAL, "since": since.get(key)} for key, text in problems.items()]


def stuck_jobs(now=None):
    """Procesos en ejecución más tiempo que su ``max_minutes``: lista de ``(nombre, minutos)``."""
    from .jobs import get_spec
    now = now or timezone.now()
    stuck = []
    for job in ScheduledJob.objects.filter(running_since__isnull=False).order_by("running_since"):
        spec = get_spec(job.name)
        minutes = int((now - job.running_since).total_seconds() // 60)
        if spec and minutes > spec.max_minutes:
            stuck.append((job.name, minutes))
    return stuck


def staff_emails():
    """Emails del personal activo."""
    return list(get_user_model().objects.filter(is_staff=True, is_active=True).exclude(email="").values_list("email", flat=True))


def _send(subject, text):
    """Envía un correo corto al personal; devuelve si salió."""
    recipients = staff_emails()
    if not recipients:
        return False
    try:
        build_email(subject, text, format_html("<p>{}</p>", text), to=recipients).send(fail_silently=False)
    except Exception:
        return False
    return True


def evaluate(now=None):
    """
    Compara los problemas actuales con su estado guardado y envía los avisos que toquen (inicio,
    recordatorio y resolución). Devuelve la lista de avisos enviados como textos.
    """
    now = now or timezone.now()
    problems = current_problems(now)
    sent = []
    for name, text in problems.items():
        state, _created = AlertState.objects.get_or_create(name=name)
        if not state.active or state.notified_at is None or now - state.notified_at >= REMIND_EVERY:
            if _send(_("Zyra · Alerta: %(text)s") % {"text": text}, text):
                sent.append(text)
                state.notified_at = now
        if not state.active:
            state.since = now
        state.active = True
        state.save()
    for state in AlertState.objects.filter(active=True).exclude(name__in=problems):
        text = _("Resuelto: %(name)s ya no da problemas.") % {"name": state.name}
        if _send(_("Zyra · %(text)s") % {"text": text}, text):
            sent.append(text)
        state.active, state.since, state.notified_at = False, None, None
        state.save()
    return sent
