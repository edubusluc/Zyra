"""Comando ``purge_pending_recordings``: borra las grabaciones del reloj que nadie ha asignado en 30 días."""
from django.core.management.base import BaseCommand

from performance.services import PENDING_DAYS, purge_pending


class Command(BaseCommand):
    """Borra de Zyra las grabaciones pendientes de asignar pasado su plazo (en Salud siguen estando)."""
    help = "Borra las grabaciones del reloj que llevan más de --days días (30) sin asignar a un entrenamiento o enfrentamiento."

    def add_arguments(self, parser):
        """``--days``: días de espera."""
        parser.add_argument("--days", type=int, default=PENDING_DAYS)

    def handle(self, *args, days, **options):
        """Borra y escribe cuántas."""
        count = purge_pending(days)
        self.stdout.write(f"Grabaciones pendientes borradas: {count}" if count else "Sin grabaciones pendientes que borrar.")
