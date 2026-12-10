"""
Peticiones agregadas por endpoint, día y plataforma: cuántas, cuántas 4xx y 5xx y cómo se reparte su tiempo de respuesta
en cubos fijos (de ahí salen p50 y p95 sin guardar cada petición). Como las métricas por minuto (``middleware._Buffer``),
cada proceso acumula en memoria y vuelca cada ``FLUSH_EVERY`` segundos con un ``UPDATE`` por fila, así que no hay
escrituras por petición.
"""
import bisect
import threading
import time

from django.db import IntegrityError, transaction
from django.db.models import F

from .models import RouteStat

# Cota superior (ms) de cada cubo del histograma; el último (sin cota) recoge lo que pasa de la última.
BUCKET_LIMITS = (25, 50, 100, 200, 300, 500, 750, 1000, 1500, 2000, 3000)
BUCKETS = len(BUCKET_LIMITS) + 1
FLUSH_EVERY = 60
# Tope de filas distintas en memoria: las rutas salen de nombres de URL (acotadas), esto solo protege de un caso raro.
MAX_KEYS = 500
OTHER = "other"


def bucket_index(ms):
    """Posición del cubo del histograma que corresponde a ``ms`` milisegundos."""
    return bisect.bisect_left(BUCKET_LIMITS, ms)


def percentile(buckets, q):
    """
    Tiempo (ms) bajo el que queda la fracción ``q`` (0-1) de las peticiones del histograma ``buckets`` (cuentas por cubo), por
    interpolación lineal dentro del cubo. 0 si no hay peticiones; el último cubo, sin cota, se da por su límite inferior.
    """
    total = sum(buckets)
    if not total:
        return 0
    target, seen = q * total, 0
    for index, count in enumerate(buckets):
        if count and seen + count >= target:
            low = BUCKET_LIMITS[index - 1] if index else 0
            if index >= len(BUCKET_LIMITS):
                return low
            return round(low + (BUCKET_LIMITS[index] - low) * (target - seen) / count)
        seen += count
    return BUCKET_LIMITS[-1]


class _RouteBuffer:
    """Contadores por (día, plataforma, ruta) de este proceso, pendientes de volcar a la base de datos."""

    def __init__(self):
        """Buffer vacío; el intervalo de volcado empieza a contar ahora."""
        self.lock = threading.Lock()
        self.rows = {}
        self.flushed_at = time.monotonic()

    def add(self, day, platform, route, ms, status):
        """Suma una petición; si toca volcar, guarda lo acumulado fuera del cerrojo."""
        key = (day, platform, route)
        pending = None
        with self.lock:
            if key not in self.rows and len(self.rows) >= MAX_KEYS:
                key = (day, platform, OTHER)
            row = self.rows.setdefault(key, [0, 0, 0, 0] + [0] * BUCKETS)
            row[0] += 1
            row[1] += 400 <= status < 500
            row[2] += status >= 500
            row[3] += ms
            row[4 + bucket_index(ms)] += 1
            if time.monotonic() - self.flushed_at >= FLUSH_EVERY:
                pending = self._take()
        if pending:
            _save(pending)

    def take(self):
        """Saca lo acumulado (con el cerrojo) y deja el buffer vacío."""
        with self.lock:
            return self._take()

    def _take(self):
        """Como take, sin cerrojo."""
        rows, self.rows = self.rows, {}
        self.flushed_at = time.monotonic()
        return rows


route_buffer = _RouteBuffer()


def _fields(row):
    """Nombre de campo de ``RouteStat`` → valor, para una fila del buffer."""
    names = ["requests", "errors_4xx", "errors_5xx", "total_ms"] + [f"b{i}" for i in range(BUCKETS)]
    return dict(zip(names, row))


def _save(rows):
    """Suma los contadores a su fila (varios procesos pueden escribir en la misma; la primera se crea)."""
    for (day, platform, route), row in rows.items():
        values = _fields(row)
        changes = {name: F(name) + value for name, value in values.items()}
        lookup = {"date": day, "platform": platform, "route": route}
        if RouteStat.objects.filter(**lookup).update(**changes):
            continue
        try:
            with transaction.atomic():
                RouteStat.objects.create(**lookup, **values)
        except IntegrityError:
            RouteStat.objects.filter(**lookup).update(**changes)


def flush_route_stats():
    """Vuelca ya lo acumulado (tests, páginas del back-office y cierre del proceso)."""
    rows = route_buffer.take()
    if rows:
        _save(rows)
