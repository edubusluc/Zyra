"""
Resumen del dashboard del back-office: estado global, estado de cada módulo, cifras técnicas de hoy y
actividad reciente. Solo recompone datos que ya existen (contadores de atención, alertas, métricas por
endpoint y auditoría); no calcula ni guarda nada nuevo.
"""
import datetime

from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _, ngettext

from . import alerts, serverhealth, technical
from .audit import ACTIONS
from .metrics import active_users, attention_counts, attention_items, email_quota
from .models import AuditLog

OK, WARN, BAD = "ok", "warn", "bad"
RECENT_ACTIONS = 8


def _module(key, name, level, text, url):
    """Una fila del estado de módulos: ``level`` ok, warn o bad y el texto que lo explica."""
    return {"key": key, "name": name, "level": level, "text": text, "url": url}


def _moderation(counts):
    """La fila de moderación: fotos por validar y denuncias por revisar; lleva a lo que haya."""
    parts = []
    if counts["photos"]:
        parts.append(ngettext("%(n)s foto por validar", "%(n)s fotos por validar", counts["photos"]) % {"n": counts["photos"]})
    if counts["friend_reports"]:
        parts.append(ngettext("%(n)s denuncia por revisar", "%(n)s denuncias por revisar", counts["friend_reports"]) % {"n": counts["friend_reports"]})
    url = reverse("backoffice:friend_report_list" if counts["friend_reports"] and not counts["photos"] else "backoffice:photo_list")
    return _module("photos", _("Moderación"), WARN if parts else OK, " · ".join(parts) or _("Sin fotos ni denuncias pendientes"), url)


def modules(counts, quota, health, server=None):
    """
    Estado de cada módulo a partir de los contadores de atención, la cuota de correos y la salud de los endpoints de hoy:
    web, procesos, correos, sincronización SNP, moderación y cuentas.
    """
    rows = []
    if health["requests"]:
        text = _("%(pct)s %% de errores 5xx · p95 %(ms)s ms") % {"pct": health["pct_5xx"], "ms": health["p95"]}
        level = BAD if health["pct_5xx"] >= alerts.SERVER_ERROR_PCT and health["requests"] >= alerts.SERVER_ERROR_MIN_REQUESTS else (
            WARN if health["slow"] else OK)
    else:
        text, level = _("Sin peticiones medidas hoy"), OK
    rows.append(_module("web", _("Web y app"), level, text, reverse("backoffice:technical")))

    if server is not None:
        rows.append(server_module(server))

    if counts["scheduler_late"]:
        rows.append(_module("jobs", _("Procesos"), BAD, _("El lanzador no está en marcha"), reverse("backoffice:job_list")))
    elif counts["jobs_failed"]:
        rows.append(_module("jobs", _("Procesos"), WARN,
                            ngettext("%(n)s ejecución con error en 24 h", "%(n)s ejecuciones con error en 24 h", counts["jobs_failed"]) % {"n": counts["jobs_failed"]},
                            reverse("backoffice:run_list") + "?status=error"))
    else:
        rows.append(_module("jobs", _("Procesos"), OK, _("Sin errores en 24 h"), reverse("backoffice:job_list")))

    failed = counts["reports_failed"] + counts["results_failed"]
    if quota["state"] == "exhausted" or failed:
        level = BAD
    elif quota["state"] == "low":
        level = WARN
    else:
        level = OK
    text = _("%(used)s de %(limit)s hoy") % {"used": quota["used"], "limit": quota["limit"]}
    if failed:
        text += " · " + ngettext("%(n)s envío fallido en 7 días", "%(n)s envíos fallidos en 7 días", failed) % {"n": failed}
    rows.append(_module("emails", _("Correos"), level, text, reverse("backoffice:health")))

    if counts["snp_failing"] or counts["snp_requests"]:
        parts = []
        if counts["snp_failing"]:
            parts.append(ngettext("%(n)s club con error", "%(n)s clubes con error", counts["snp_failing"]) % {"n": counts["snp_failing"]})
        if counts["snp_requests"]:
            parts.append(ngettext("%(n)s petición abierta", "%(n)s peticiones abiertas", counts["snp_requests"]) % {"n": counts["snp_requests"]})
        rows.append(_module("snp", _("Sincronización SNP"), WARN, " · ".join(parts),
                            reverse("backoffice:health") if counts["snp_failing"] else reverse("backoffice:snp_request_list")))
    else:
        rows.append(_module("snp", _("Sincronización SNP"), OK, _("Sin errores ni peticiones"), reverse("backoffice:health")))

    rows.append(_moderation(counts))

    pending = counts["unverified_overdue"] + counts["tasks_due"]
    if pending:
        parts = []
        if counts["unverified_overdue"]:
            parts.append(ngettext("%(n)s cuenta sin confirmar vencida", "%(n)s cuentas sin confirmar vencidas", counts["unverified_overdue"]) % {"n": counts["unverified_overdue"]})
        if counts["tasks_due"]:
            parts.append(ngettext("%(n)s tarea para hoy", "%(n)s tareas para hoy", counts["tasks_due"]) % {"n": counts["tasks_due"]})
        rows.append(_module("accounts", _("Cuentas y seguimiento"), WARN, " · ".join(parts),
                            reverse("backoffice:unverified_list") + "?state=overdue" if counts["unverified_overdue"] else reverse("backoffice:task_list")))
    else:
        rows.append(_module("accounts", _("Cuentas y seguimiento"), OK, _("Nada pendiente"), reverse("backoffice:unverified_list")))
    return rows


def server_module(server):
    """Fila «Servidor»: web caída o disco casi lleno (crítico), memoria o disco altos o muestras antiguas (aviso) y, si no, la disponibilidad de 24 h."""
    url = reverse("backoffice:server")
    sample = server["sample"]
    if sample is None:
        return _module("server", _("Servidor"), OK, _("Sin muestras todavía"), url)
    problems = alerts.server_problems()
    if "web_down" in problems or "disk_full" in problems:
        return _module("server", _("Servidor"), BAD, next(iter(problems.values())), url)
    if problems:
        return _module("server", _("Servidor"), WARN, next(iter(problems.values())), url)
    if server["stale"]:
        return _module("server", _("Servidor"), WARN, _("Última muestra hace %(n)s min") % {"n": server["age_minutes"]}, url)
    day = serverhealth.availability(1)
    text = _("Disponibilidad 24 h: %(pct)s %%") % {"pct": day["pct"]} if day["pct"] is not None else _("Sin comprobación de la web")
    return _module("server", _("Servidor"), OK, text, url)


def recent_actions(limit=RECENT_ACTIONS):
    """Últimas acciones del personal (auditoría), con el texto de cada acción ya traducido."""
    labels = {key: _(text) for key, text in ACTIONS.items()}
    return [{"log": log, "label": labels.get(log.action, log.action)} for log in AuditLog.objects.all()[:limit]]


# Alertas que ya aparecen en la franja del lanzador o en la bandeja «Qué atender»: no se repiten en la lista.
COVERED_ALERTS = {"scheduler", "results", "reports", "snp", "snp_requests", "email_quota"}
ALERT_PAGES = {"jobs": "backoffice:job_list", "jobs_stuck": "backoffice:job_list", "web_down": "backoffice:server", "disk_full": "backoffice:server",
               "disk_low": "backoffice:server", "memory_high": "backoffice:server"}


def extra_alerts(active):
    """Alertas activas que la bandeja de atención no cubre (técnicas), con la página donde profundizar."""
    return [{**a, "url": reverse(ALERT_PAGES.get(a["key"], "backoffice:technical"))} for a in active if a["key"] not in COVERED_ALERTS]


def overview():
    """
    Todo lo que el dashboard necesita además de ``dashboard_kpis``: ``status`` (nivel global y resumen), ``alerts``,
    ``attention`` (bandeja), ``modules``, ``health`` (endpoints de hoy), ``quota`` y ``recent`` (auditoría). Los contadores
    de atención y la cuota se calculan una sola vez y se reutilizan.
    """
    counts = attention_counts()
    quota = email_quota()
    health = technical.endpoint_health(1)
    active = alerts.active_alerts(counts=counts)
    items = attention_items(counts, quota)
    module_rows = modules(counts, quota, health, serverhealth.latest())
    critical = [a for a in active if a["critical"]]
    bad = [m for m in module_rows if m["level"] == BAD]
    if critical or bad:
        level = BAD
    elif active or items or any(m["level"] == WARN for m in module_rows):
        level = WARN
    else:
        level = OK
    today = timezone.localdate()
    return {
        "status": {"level": level, "critical": len(critical), "alerts": len(active), "pending": len(items)},
        "alerts": extra_alerts(active), "all_alerts": active, "attention": items, "modules": module_rows, "health": health, "quota": quota,
        "active_yesterday": active_users(1, today - datetime.timedelta(days=1)),
        "recent": recent_actions(),
    }


def day_series(trend, value_key, pct_key):
    """Serie de barras diarias (``date``, ``value`` y ``pct`` de la barra) a partir de las filas de ``daily_trend``."""
    return [{"date": row["date"], "value": row[value_key], "pct": row[pct_key]} for row in trend]


def dau_footer(trend):
    """Resumen bajo el gráfico de usuarios activos: activos en 7 y 30 días y cuentas sin club al principio y al final. Vacío sin datos."""
    if not trend:
        return ""
    first, last = trend[0], trend[-1]
    return _("%(wau)s activos en 7 días · %(mau)s en 30 días · cuentas sin club: %(now)s (el %(since)s: %(then)s)") % {
        "wau": last["wau"], "mau": last["mau"], "now": last["without_club"], "then": first["without_club"], "since": f'{first["date"].day}/{first["date"].month:02d}'}
