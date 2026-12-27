"""Variables de plantilla del back-office: aviso de «Entrar como» y contadores del menú."""
import datetime

from django.core.cache import cache
from django.utils import timezone

from .impersonation import MAX_DURATION, SESSION_KEY


def impersonation(request):
    """Datos del modo «Entrar como» para la franja de aviso de la web (vacío si no está activo)."""
    impersonator = getattr(request, "impersonator", None)
    if impersonator is None:
        return {}
    data = request.session.get(SESSION_KEY, {})
    started = datetime.datetime.fromisoformat(data["started"]) if data.get("started") else timezone.now()
    return {
        "impersonator": impersonator,
        "impersonation_ends": started + MAX_DURATION,
    }


# Grupo del menú de cada página (por el nombre de su URL) y qué contadores suma cada grupo.
NAV_GROUPS = {
    "supervision": {"supervision", "load", "activity", "features", "usage", "health", "technical", "server"},
    "operation": {"job_list", "run_list", "run_detail", "job_detail", "maintenance", "services", "competition_list"},
    "mail": {"email_log", "email_compose", "email_queue", "unverified_list", "blocked_email_list"},
    "clients": {"club_list", "club_detail", "user_list", "user_detail", "task_list", "snp_request_list", "search"},
    "moderation": {"photo_list", "friend_report_list", "privacy", "audit_list", "audit_day"},
    "data": {"sql_console", "sql_log", "import_list", "import_map", "import_preview"},
}


def nav_state(request, counters):
    """Grupo del menú que contiene la página actual (``group``) y la suma de avisos de cada grupo (``counts``)."""
    name = getattr(getattr(request, "resolver_match", None), "url_name", "") or ""
    group = next((key for key, names in NAV_GROUPS.items() if name in names), "")
    c = counters
    return {"group": group, "counts": {
        "supervision": c["reports_failed"] + c["results_failed"] + c["snp_failing"],
        "operation": c["jobs_failed"] + (1 if c["scheduler_late"] else 0),
        "mail": c["unverified_overdue"],
        "clients": c["tasks_due"] + c["snp_requests"],
        # Con .get: lo guardado en caché antes de actualizar puede no traerlo.
        "moderation": c["photos"] + c.get("friend_reports", 0),
    }}


def menu_counters(request):
    """
    Contadores del menú del back-office (fotos sin validar, cuentas sin confirmar vencidas, procesos
    con error en 24 h, tareas de hoy), en caché 60 s. Solo se calculan dentro de /backoffice/.
    """
    if not request.path.startswith("/backoffice/"):
        return {}
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated or not user.is_staff:
        return {}
    counters = cache.get("backoffice:menu_counters")
    if counters is None:
        from .metrics import attention_counts
        counters = attention_counts()
        cache.set("backoffice:menu_counters", counters, 60)
    return {"bo_counters": counters, "bo_nav": nav_state(request, counters)}


def maintenance_banner(request):
    """Mantenimiento en curso para la franja roja del back-office (solo dentro de /backoffice/ y para el personal)."""
    user = getattr(request, "user", None)
    if not request.path.startswith("/backoffice/") or user is None or not user.is_authenticated or not user.is_staff:
        return {}
    from . import maintenance
    return {"maintenance_window": maintenance.current()}
