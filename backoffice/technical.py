"""
Salud técnica (página «Salud técnica»): inicios de sesión por método (``LoginStat``), errores y velocidad de cada endpoint (de ``RouteStat``), reparto de tiempos, últimos
errores y lentas (``ErrorEvent``) e importaciones SNP fallidas. Solo agregados.
"""
import datetime

from django.conf import settings
from django.db.models import Count, Sum
from django.utils import timezone
from django.utils.translation import gettext as _

from players.models import SnpLoginCheck, SnpTeamImport

from .models import EmailEventStat, EmailLog, ErrorEvent, LoginStat, RouteStat
from .routestats import BUCKET_LIMITS, BUCKETS, percentile

PERIODS = (1, 7, 30)
PLATFORMS = ("all", "web", "app")
ORDERS = ("err", "p95", "req")
# Un endpoint cuenta como «lento» si su p95 pasa de esto (ms) con al menos MIN_REQUESTS peticiones (con pocas, el p95 es ruido).
SLOW_MS = 1000
MIN_REQUESTS = 10
ROWS = 20


def _limit_label(ms):
    """Etiqueta corta de una cota de tiempo: ``750`` o ``1,5 s``."""
    return f"{ms} ms" if ms < 1000 else f"{str(ms / 1000).replace('.0', '').replace('.', ',')} s"


def _sort_key(order):
    """Clave de orden de las filas: más errores (5xx pesan más), más lentos o más usados."""
    if order == "p95":
        return lambda r: -r["p95"]
    if order == "req":
        return lambda r: -r["requests"]
    return lambda r: (-r["errors_5xx"], -r["error_pct"])


def endpoint_health(days=7, platform="all", order="err", today=None):
    """
    Salud de los endpoints de los últimos ``days`` días (hoy incluido): una fila por endpoint (peticiones, 4xx, 5xx, % de error, p50
    y p95), cifras globales, el histograma global de tiempos y cuántos endpoints son lentos. ``platform`` filtra web o app.
    """
    today = today or timezone.localdate()
    rows = RouteStat.objects.filter(date__gte=today - datetime.timedelta(days=days - 1), date__lte=today)
    if platform != "all":
        rows = rows.filter(platform=platform)
    merged = {}
    for row in rows:
        item = merged.setdefault(row.route, {"route": row.route, "requests": 0, "errors_4xx": 0, "errors_5xx": 0,
                                             "buckets": [0] * BUCKETS})
        for key in ("requests", "errors_4xx", "errors_5xx"):
            item[key] += getattr(row, key)
        item["buckets"] = [a + b for a, b in zip(item["buckets"], row.buckets)]
    total = {"requests": 0, "errors_4xx": 0, "errors_5xx": 0, "buckets": [0] * BUCKETS}
    for item in merged.values():
        n = item["requests"]
        item["error_pct"] = round(100 * (item["errors_4xx"] + item["errors_5xx"]) / n, 1) if n else 0
        item["p50"], item["p95"] = percentile(item["buckets"], 0.5), percentile(item["buckets"], 0.95)
        item["slow"] = n >= MIN_REQUESTS and item["p95"] > SLOW_MS
        for key in ("requests", "errors_4xx", "errors_5xx"):
            total[key] += item[key]
        total["buckets"] = [a + b for a, b in zip(total["buckets"], item["buckets"])]
    n = total["requests"]
    peak = max(total["buckets"], default=0) or 1
    labels = [_limit_label(ms) for ms in BUCKET_LIMITS] + [">" + _limit_label(BUCKET_LIMITS[-1])]
    return {
        "days": days, "platform": platform, "order": order,
        "rows": sorted(merged.values(), key=_sort_key(order))[:ROWS],
        "endpoints": len(merged), "slow": sum(1 for item in merged.values() if item["slow"]),
        "requests": n, "errors_4xx": total["errors_4xx"], "errors_5xx": total["errors_5xx"],
        "pct_4xx": round(100 * total["errors_4xx"] / n, 1) if n else 0, "pct_5xx": round(100 * total["errors_5xx"] / n, 2) if n else 0,
        "p50": percentile(total["buckets"], 0.5), "p95": percentile(total["buckets"], 0.95),
        "histogram": [{"label": label, "n": count, "pct": round(100 * count / peak),
                       "tone": "bad" if index >= 8 else "warn" if index >= 6 else "ok"}
                      for index, (label, count) in enumerate(zip(labels, total["buckets"]))],
    }


def recent_events(days=7, limit=5):
    """Últimos errores 5xx y peticiones lentas guardados (``ErrorEvent``) de los últimos ``days`` días."""
    since = timezone.now() - datetime.timedelta(days=days)
    return list(ErrorEvent.objects.filter(created_at__gte=since).order_by("-created_at")[:limit])


def snp_failures(days=7):
    """
    Importaciones SNP fallidas de los últimos ``days`` días agrupadas por motivo: ``(texto, cuántas)``, las más frecuentes primero.
    Une las búsquedas de equipo con error (por tipo de fallo) y las comprobaciones de cuenta que SNP rechaza o no responde.
    """
    since = timezone.now() - datetime.timedelta(days=days)
    reasons = {"account": _("Cuenta rechazada por SNP"), "down": _("SNP no responde"), "team": _("Equipo no encontrado o con datos que corregir")}
    counts = {}
    for kind, n in SnpTeamImport.objects.filter(status=SnpTeamImport.ERROR, created_at__gte=since) \
            .values_list("error_kind").annotate(n=Count("pk")).order_by():
        label = reasons.get(kind, _("Otro fallo"))
        counts[label] = counts.get(label, 0) + n
    for status, n in SnpLoginCheck.objects.filter(status__in=(SnpLoginCheck.REJECTED, SnpLoginCheck.DOWN), created_at__gte=since) \
            .values_list("status").annotate(n=Count("pk")).order_by():
        label = (_("Cuenta rechazada al comprobarla en el alta") if status == SnpLoginCheck.REJECTED
                 else _("SNP no responde al comprobar la cuenta"))
        counts[label] = counts.get(label, 0) + n
    return sorted(counts.items(), key=lambda item: -item[1])


METHODS = ("password", "google", "apple")


def login_health(days=7, platform="all", today=None):
    """
    Inicios de sesión de los últimos ``days`` días (``LoginStat``; ``platform`` filtra web o app): una fila por método
    (intentos, correctos, datos incorrectos, bloqueados, fallos de Google o Apple y % de fallo), totales y los fallos de cada
    día para el gráfico (``pct`` respecto al peor día).
    """
    today = today or timezone.localdate()
    first = today - datetime.timedelta(days=days - 1)
    stats = LoginStat.objects.filter(date__gte=first, date__lte=today)
    if platform != "all":
        stats = stats.filter(platform=platform)
    methods = {m: {"method": m, LoginStat.OK: 0, LoginStat.INVALID: 0, LoginStat.LOCKED: 0, LoginStat.PROVIDER: 0} for m in METHODS}
    failures = {}
    for stat in stats:
        if stat.method in methods:
            methods[stat.method][stat.outcome] += stat.count
        if stat.outcome != LoginStat.OK:
            failures[stat.date] = failures.get(stat.date, 0) + stat.count
    rows = []
    for item in methods.values():
        item["failed"] = item[LoginStat.INVALID] + item[LoginStat.LOCKED] + item[LoginStat.PROVIDER]
        item["attempts"] = item[LoginStat.OK] + item["failed"]
        item["fail_pct"] = round(100 * item["failed"] / item["attempts"], 1) if item["attempts"] else None
        rows.append(item)
    attempts, failed = sum(r["attempts"] for r in rows), sum(r["failed"] for r in rows)
    shown = min(days, 14)
    series = [(today - datetime.timedelta(days=i),) for i in range(shown - 1, -1, -1)]
    series = [(day, failures.get(day, 0)) for (day,) in series]
    peak = max((n for _day, n in series), default=0) or 1
    return {
        "rows": rows, "attempts": attempts, "ok": attempts - failed, "failed": failed,
        "locked": sum(r[LoginStat.LOCKED] for r in rows),
        "fail_pct": round(100 * failed / attempts, 1) if attempts else None,
        "daily": [{"day": day, "n": n, "pct": round(100 * n / peak)} for day, n in series],
    }


def email_health(days=7, today=None):
    """
    Correos de los últimos ``days`` días: los que Zyra envió o no pudo entregar a Brevo (``EmailLog``) y lo que Brevo informó
    después (``EmailEventStat``, con su % sobre el total informado). ``configured`` es falso mientras Brevo no haya enviado
    ningún evento, para avisar en lugar de enseñar ceros.
    """
    today = today or timezone.localdate()
    first = today - datetime.timedelta(days=days - 1)
    counts = dict(EmailEventStat.objects.filter(date__gte=first, date__lte=today).values_list("event").annotate(n=Sum("count")).order_by())
    total = sum(counts.values())
    rows = [{"event": key, "label": label, "n": counts.get(key, 0), "pct": round(100 * counts.get(key, 0) / total, 1) if total else 0}
            for key, label in EmailEventStat.EVENTS]
    logs = EmailLog.objects.filter(created_at__date__gte=first, created_at__date__lte=today)
    return {
        "configured": EmailEventStat.objects.exists(), "rows": rows, "total": total,
        "sent": logs.filter(status=EmailLog.SENT).count(), "failed": logs.filter(status=EmailLog.FAILED).count(),
        "delivered": counts.get("delivered", 0), "bounces": counts.get("hard_bounce", 0) + counts.get("soft_bounce", 0),
        "spam": counts.get("spam", 0),
    }


def sentry_status(days=7):
    """Estado de Sentry en el servidor (activo si hay ``SENTRY_DSN``), entorno, versión, enlace al proyecto y errores 5xx de Zyra en ``days`` días."""
    since = timezone.now() - datetime.timedelta(days=days)
    return {
        "enabled": bool(settings.SENTRY_DSN), "environment": settings.SENTRY_ENVIRONMENT, "release": settings.SENTRY_RELEASE,
        "url": settings.SENTRY_PROJECT_URL if settings.SENTRY_PROJECT_URL.startswith("https://") else "",
        "errors_5xx": ErrorEvent.objects.filter(status__gte=500, created_at__gte=since).count(),
    }
