"""Comando ``purge_usage_stats``: borra las estadísticas de uso agregadas pasado su plazo (retención del roadmap de métricas)."""
import datetime

from django.core.management.base import BaseCommand
from django.utils import timezone

from backoffice.models import EmailEventStat, LoginStat, PrivacyStat, RouteStat


class Command(BaseCommand):
    """Borra telemetría por endpoint, inicios de sesión y eventos de correo de más de --days días y contadores de privacidad de más de --months meses."""
    help = ("Borra de más de --days días (400) RouteStat, LoginStat y EmailEventStat, y de más de --months meses (24) PrivacyStat. "
            "Los agregados DailyMetric (DAU/WAU/MAU) se conservan; la actividad diaria la purga purge_backoffice_data.")

    def add_arguments(self, parser):
        """Plazos: días para las estadísticas diarias y meses para los contadores de privacidad."""
        parser.add_argument("--days", type=int, default=400)
        parser.add_argument("--months", type=int, default=24)

    def handle(self, *args, days, months, **options):
        """Borra lo anterior a cada plazo y escribe cuántas filas ha borrado de cada tabla."""
        today = timezone.localdate()
        limit = today - datetime.timedelta(days=days)
        first = today.replace(day=1)
        total = first.year * 12 + first.month - 1 - months
        month_limit = datetime.date(total // 12, total % 12 + 1, 1)
        routes = RouteStat.objects.filter(date__lt=limit).delete()[0]
        logins = LoginStat.objects.filter(date__lt=limit).delete()[0]
        emails = EmailEventStat.objects.filter(date__lt=limit).delete()[0]
        privacy = PrivacyStat.objects.filter(month__lt=month_limit).delete()[0]
        self.stdout.write(f"Endpoints: {routes} · inicios de sesión: {logins} · eventos de correo: {emails} · privacidad: {privacy}")
