"""Comando ``send_match_reminders``: aviso push «¿Estás preparado?» 2 horas antes del enfrentamiento (lo lanza el programador cada 5 minutos)."""
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from api import apns, push_reminders

IDLE = "Sin avisos que enviar."
NOT_CONFIGURED = "Notificaciones push sin configurar (APNS_*)."


class Command(BaseCommand):
    """Envía los avisos de enfrentamiento que tocan ahora; falla solo si Apple rechaza la clave."""
    help = "Avisa por push a los jugadores convocados 2 horas antes de su enfrentamiento (ver api/push_reminders.py)."

    def handle(self, *args, **options):
        """Una pasada: sin ajustes de APNs o sin nada que enviar, termina en silencio; con la clave rechazada, falla."""
        if not apns.configured():
            self.stdout.write(NOT_CONFIGURED)
            return
        if not push_reminders.due_matches(timezone.now()):
            self.stdout.write(IDLE)
            return
        try:
            with apns.ApnsClient() as client:
                report = push_reminders.send_due(client)
        except apns.ApnsError as exc:
            raise CommandError(str(exc)) from exc
        for line in report.lines:
            self.stdout.write(line)
        if not (report.sent or report.invalid or report.retry):
            self.stdout.write(IDLE)
            return
        self.stdout.write(f"Enviados: {report.sent} · tokens caducados: {report.invalid} · a reintentar: {report.retry}")
