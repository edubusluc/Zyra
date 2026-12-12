"""
Disponibilidad y recursos del servidor: una muestra cada pocos minutos (``check_server_health``) y las cifras que salen de ellas
(disponibilidad, caídas, tiempos, disco, memoria y carga). Solo se muestra lo que se ha medido de verdad: sin muestras no hay cifras.
"""
import datetime
import os
import shutil
import time
import urllib.error
import urllib.request

from django.conf import settings
from django.db import connection
from django.db.models import Avg, Max
from django.db.models.functions import TruncDate
from django.utils import timezone

from .models import HealthSample

# Cada cuántos minutos corre el proceso y cuántas muestras seguidas fallidas hacen falta para dar la web por caída.
INTERVAL_MINUTES = 5
DOWN_AFTER_FAILURES = 2
WEB_TIMEOUT = 10
# Umbrales de aviso del disco y la memoria (porcentaje usado).
DISK_WARN_PCT, DISK_CRITICAL_PCT = 85, 95
MEMORY_WARN_PCT = 90
# Una muestra más antigua que esto se considera que ya no es reciente (el lanzador está parado o el proceso falla).
STALE_MINUTES = 15
PERIODS = (1, 7, 30)


def _web_probe():
    """Prueba ``/healthz/`` de la web pública (``SITE_URL``): ``(ok, milisegundos)``; ``(None, None)`` si no hay ``SITE_URL``."""
    base = settings.SITE_URL
    if not base.startswith(("https://", "http://")):
        return None, None
    request = urllib.request.Request(f"{base}/healthz/", headers={"User-Agent": "zyra-health-check"})
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=WEB_TIMEOUT) as response:  # noqa: S310 - URL de los ajustes, solo http(s)
            ok = response.status == 200
    except (urllib.error.URLError, OSError):
        return False, None
    return ok, round((time.monotonic() - started) * 1000)


def _memory_used_pct():
    """Porcentaje de memoria usada según ``/proc/meminfo``; ``None`` donde no existe (Windows, macOS)."""
    try:
        with open("/proc/meminfo", encoding="ascii") as handle:
            values = {line.split(":")[0]: int(line.split()[1]) for line in handle if ":" in line}
        return round(100 * (1 - values["MemAvailable"] / values["MemTotal"]), 1)
    except (OSError, KeyError, ValueError, ZeroDivisionError):
        return None


def _load_1m():
    """Carga media del último minuto; ``None`` donde el sistema no la da (Windows)."""
    try:
        return round(os.getloadavg()[0], 2)
    except (AttributeError, OSError):
        return None


def take_sample(now=None):
    """Mide la web, la base de datos y la máquina y guarda un ``HealthSample``."""
    web_ok, web_ms = _web_probe()
    started = time.monotonic()
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    db_ms = round((time.monotonic() - started) * 1000)
    disk = shutil.disk_usage(settings.BASE_DIR)
    return HealthSample.objects.create(
        at=now or timezone.now(), web_ok=web_ok, web_ms=web_ms, db_ms=db_ms,
        disk_used_pct=round(100 * disk.used / disk.total, 1), disk_free_mb=disk.free // (1024 * 1024),
        mem_used_pct=_memory_used_pct(), load_1m=_load_1m(),
    )


def availability(days, now=None):
    """
    Disponibilidad de la web en los últimos ``days`` días: muestras con respuesta correcta sobre las medidas (``pct``, ``None``
    si no hay), caídas, y la cobertura (muestras recibidas sobre las esperadas) para no dar por buena una época sin datos.
    """
    now = now or timezone.now()
    samples = HealthSample.objects.filter(at__gte=now - datetime.timedelta(days=days), web_ok__isnull=False)
    measured = samples.count()
    failed = samples.filter(web_ok=False).count()
    expected = days * 24 * 60 // INTERVAL_MINUTES
    avg = samples.filter(web_ok=True).aggregate(avg=Avg("web_ms"))["avg"]
    return {
        "days": days, "samples": measured, "failed": failed, "avg_ms": round(avg) if avg is not None else None,
        "pct": round(100 * (measured - failed) / measured, 2) if measured else None,
        "coverage_pct": min(round(100 * measured / expected), 100) if expected else 0,
    }


def outages(days=30, now=None, limit=10):
    """Caídas de la web de los últimos ``days`` días: rachas de muestras fallidas seguidas (``start``, ``end``, ``samples``), la más reciente primero."""
    now = now or timezone.now()
    rows = HealthSample.objects.filter(at__gte=now - datetime.timedelta(days=days), web_ok__isnull=False).order_by("at").values_list("at", "web_ok")
    runs, current = [], None
    for at, ok in rows:
        if ok:
            current = None
        elif current is None:
            current = {"start": at, "end": at, "samples": 1}
            runs.append(current)
        else:
            current["end"], current["samples"] = at, current["samples"] + 1
    for run in runs:
        run["minutes"] = max(run["samples"] * INTERVAL_MINUTES, 1)
    return runs[::-1][:limit]


def latest(now=None):
    """Última muestra con su antigüedad: ``sample`` (o None), ``stale`` (más de ``STALE_MINUTES`` minutos) y ``age_minutes``."""
    now = now or timezone.now()
    sample = HealthSample.objects.first()
    if sample is None:
        return {"sample": None, "stale": True, "age_minutes": None}
    age = int((now - sample.at).total_seconds() // 60)
    return {"sample": sample, "stale": age > STALE_MINUTES, "age_minutes": age}


def web_is_down():
    """Verdadero si las últimas ``DOWN_AFTER_FAILURES`` muestras con medida de web fallaron (una sola no basta: puede ser un reinicio)."""
    recent = list(HealthSample.objects.filter(web_ok__isnull=False).values_list("web_ok", flat=True)[:DOWN_AFTER_FAILURES])
    return len(recent) == DOWN_AFTER_FAILURES and not any(recent)


def daily_series(field, days=30, today=None, use_max=True):
    """
    Serie diaria para las barras: ``date``, ``value`` y ``pct`` (de la mayor del periodo) del máximo (o la media) de ``field`` de
    cada día con muestras. Solo salen los días medidos.
    """
    today = today or timezone.localdate()
    aggregate = Max(field) if use_max else Avg(field)
    rows = list(
        HealthSample.objects.filter(at__date__gte=today - datetime.timedelta(days=days - 1), **{f"{field}__isnull": False})
        .annotate(day=TruncDate("at")).values("day").annotate(value=aggregate).order_by("day")
    )
    peak = max((r["value"] for r in rows), default=0) or 1
    return [{"date": r["day"], "value": round(r["value"], 1), "pct": round(100 * r["value"] / peak)} for r in rows]
