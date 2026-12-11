"""Comando ``check_server_health``: guarda una muestra de la disponibilidad de la web y de los recursos del servidor."""
from django.core.management.base import BaseCommand

from backoffice import serverhealth


class Command(BaseCommand):
    """Mide ``/healthz/``, la base de datos, el disco, la memoria y la carga, y lo guarda como ``HealthSample``."""
    help = "Guarda una muestra de disponibilidad y recursos del servidor (la lanza el programador cada 5 minutos)."

    def handle(self, *args, **options):
        """Guarda la muestra; sin problemas escribe solo «Sin incidencias.» (el programador no registra esa ejecución)."""
        sample = serverhealth.take_sample()
        problems = []
        if sample.web_ok is False:
            problems.append("la web no responde a /healthz/")
        if sample.disk_used_pct is not None and sample.disk_used_pct >= serverhealth.DISK_WARN_PCT:
            problems.append(f"disco al {sample.disk_used_pct} %")
        if sample.mem_used_pct is not None and sample.mem_used_pct >= serverhealth.MEMORY_WARN_PCT:
            problems.append(f"memoria al {sample.mem_used_pct} %")
        self.stdout.write("Sin incidencias." if not problems else "Atención: " + ", ".join(problems) + ".")
