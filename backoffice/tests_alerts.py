"""Tests de H9: alertas de salud técnica y uso, panel de alertas, líneas del resumen semanal y purga de estadísticas."""
import datetime
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from . import alerts, digest
from .models import AlertState, DailyMetric, EmailEventStat, LoginStat, PrivacyStat, RouteStat

User = get_user_model()
PASSWORD = "pass-12345"


class TechnicalAlertsTests(TestCase):
    """Cada alerta salta con su umbral y su mínimo de datos."""

    def route(self, route="home", **fields):
        """Fila de RouteStat de hoy."""
        RouteStat.objects.create(date=timezone.localdate(), platform="web", route=route, **fields)

    def test_server_errors_need_percentage_and_minimum_requests(self):
        """2 % de 5xx salta con 100 peticiones; con menos peticiones o menos porcentaje, no."""
        self.route("few", requests=50, errors_5xx=10, b2=50)
        self.assertNotIn("server_errors", alerts.technical_problems())  # solo 50 peticiones
        RouteStat.objects.all().delete()
        self.route("ok", requests=200, errors_5xx=3, b2=200)
        self.assertNotIn("server_errors", alerts.technical_problems())  # 1,5 %
        self.route("bad", requests=100, errors_5xx=10, b2=100)
        problem = alerts.technical_problems()["server_errors"]
        self.assertIn("13 de 300", problem)

    def test_slow_endpoint_names_the_worst_one(self):
        """p95 de más de 2 s con 30 peticiones salta y nombra el peor; con pocas peticiones, no."""
        self.route("few", requests=5, b10=5)
        self.assertNotIn("slow_endpoint", alerts.technical_problems())
        self.route("slow", requests=40, b9=40)  # 1,5-2 s: en el límite, no pasa de 2 s
        self.assertNotIn("slow_endpoint", alerts.technical_problems())
        self.route("slower", requests=40, b10=40)  # 2-3 s
        self.assertIn("slower", alerts.technical_problems()["slow_endpoint"])

    def test_brevo_spam_or_bounce_rate(self):
        """Cualquier spam salta; los rebotes definitivos, a partir del 5 % con 20 eventos."""
        today = timezone.localdate()
        EmailEventStat.objects.create(date=today, event="delivered", count=18)
        EmailEventStat.objects.create(date=today, event="hard_bounce", count=1)
        self.assertNotIn("brevo", alerts.technical_problems())  # 1 de 19
        EmailEventStat.objects.filter(event="delivered").update(count=19)
        EmailEventStat.objects.create(date=today, event="spam", count=0)
        self.assertIn("brevo", alerts.technical_problems())  # 1 de 20 = 5 %
        EmailEventStat.objects.all().delete()
        EmailEventStat.objects.create(date=today, event="spam", count=1)
        self.assertIn("brevo", alerts.technical_problems())

    def test_locked_logins_threshold(self):
        """20 inicios de sesión bloqueados hoy saltan; 19, no."""
        today = timezone.localdate()
        LoginStat.objects.create(date=today, platform="web", method="password", outcome="locked", count=19)
        self.assertNotIn("login_locked", alerts.technical_problems())
        LoginStat.objects.filter(outcome="locked").update(count=20)
        self.assertIn("login_locked", alerts.technical_problems())

    def test_app_drop_compares_yesterday_with_previous_week(self):
        """Ayer con menos de la mitad de la media de los 7 días anteriores salta; con media pequeña o sin datos, no."""
        today = timezone.localdate()
        self.assertIsNone(alerts.app_drop(today))
        for i in range(2, 9):
            DailyMetric.objects.create(date=today - datetime.timedelta(days=i), dau_app=20)
        DailyMetric.objects.create(date=today - datetime.timedelta(days=1), dau_app=12)
        self.assertIsNone(alerts.app_drop(today))  # 12 de 20 = 60 %
        DailyMetric.objects.filter(date=today - datetime.timedelta(days=1)).update(dau_app=9)
        self.assertEqual(alerts.app_drop(today), (9, 20))
        self.assertIn("app_drop", alerts.technical_problems())
        DailyMetric.objects.exclude(date=today - datetime.timedelta(days=1)).update(dau_app=4)
        self.assertIsNone(alerts.app_drop(today))  # media de 4: pocos usuarios

    def test_quiet_day_has_no_technical_problems(self):
        """Sin datos no salta nada."""
        self.assertEqual(alerts.technical_problems(), {})

    def test_evaluate_sends_one_email_per_new_technical_problem(self):
        """Una alerta técnica nueva se avisa una vez por correo al personal (y no se repite en la pasada siguiente)."""
        User.objects.create_user("staff", password=PASSWORD, is_staff=True, email="staff@example.com")
        self.route("bad", requests=100, errors_5xx=10, b2=100)
        sent = alerts.evaluate()
        self.assertTrue(any("5xx" in text for text in sent))
        self.assertEqual(len(mail.outbox), len(sent))
        self.assertEqual(alerts.evaluate(), [])


class AlertPanelTests(TestCase):
    """El panel de Salud técnica."""

    def test_panel_lists_active_alerts_with_severity_and_says_all_clear(self):
        """Sin alertas dice «Todo en orden»; con una crítica y otra de aviso, las lista con su gravedad y desde cuándo."""
        User.objects.create_user("staff", password=PASSWORD, is_staff=True)
        self.client.login(username="staff", password=PASSWORD)
        with mock.patch.object(alerts, "current_problems", return_value={}):
            response = self.client.get(reverse("backoffice:technical"))
        self.assertContains(response, "Alertas activas")
        self.assertContains(response, "Todo en orden")
        today = timezone.localdate()
        RouteStat.objects.create(date=today, platform="web", route="bad", requests=100, errors_5xx=10, b2=100)
        LoginStat.objects.create(date=today, platform="web", method="password", outcome="locked", count=25)
        AlertState.objects.create(name="server_errors", active=True, since=timezone.now())
        found = {a["key"]: a for a in alerts.active_alerts()}
        self.assertTrue(found["server_errors"]["critical"])
        self.assertIsNotNone(found["server_errors"]["since"])
        self.assertFalse(found["login_locked"]["critical"])
        response = self.client.get(reverse("backoffice:technical"))
        self.assertContains(response, "crítica")
        self.assertContains(response, "aviso")
        self.assertNotContains(response, "Todo en orden")


class DigestTests(TestCase):
    """Líneas nuevas del resumen semanal."""

    def test_digest_includes_platform_and_health_lines(self):
        """El resumen trae activos por plataforma, altas por método, p95/5xx, inicios de sesión y correos (si Brevo informa)."""
        today = timezone.localdate()
        RouteStat.objects.create(date=today, platform="app", route="api_home", requests=10, errors_5xx=1, b2=10)
        LoginStat.objects.create(date=today, platform="app", method="google", outcome="ok", count=3)
        LoginStat.objects.create(date=today, platform="app", method="google", outcome="provider", count=1)
        text = "\n".join(digest.build_digest())
        self.assertIn("por plataforma: web 0 · app 0 · ambas 0", text)
        self.assertIn("Altas de la semana por método", text)
        self.assertIn("Tiempo de respuesta p95", text)
        self.assertIn("Inicios de sesión fallidos: 1 de 4, 0 bloqueados", text)
        self.assertNotIn("Correos:", text)
        EmailEventStat.objects.create(date=today, event="delivered", count=7)
        self.assertIn("Correos: 7 entregados", "\n".join(digest.build_digest()))


class PurgeUsageStatsTests(TestCase):
    """Retención: 400 días y 24 meses."""

    def test_purge_deletes_only_what_is_past_its_term(self):
        """Borra estadísticas de más de 400 días y contadores de privacidad de más de 24 meses; conserva lo reciente y DailyMetric."""
        today = timezone.localdate()
        old, recent = today - datetime.timedelta(days=401), today - datetime.timedelta(days=399)
        for day in (old, recent):
            RouteStat.objects.create(date=day, platform="web", route="home", requests=1)
            LoginStat.objects.create(date=day, platform="web", method="password", outcome="ok", count=1)
            EmailEventStat.objects.create(date=day, event="delivered", count=1)
        DailyMetric.objects.create(date=old, dau=5)
        this_month = today.replace(day=1)
        months_ago = lambda n: datetime.date((this_month.year * 12 + this_month.month - 1 - n) // 12, (this_month.month - 1 - n) % 12 + 1, 1)
        PrivacyStat.objects.create(month=months_ago(25), platform="web", kind="data_export", count=1)
        PrivacyStat.objects.create(month=months_ago(23), platform="web", kind="data_export", count=1)
        out = StringIO()
        call_command("purge_usage_stats", stdout=out)
        self.assertEqual(RouteStat.objects.get().date, recent)
        self.assertEqual(LoginStat.objects.get().date, recent)
        self.assertEqual(EmailEventStat.objects.get().date, recent)
        self.assertEqual(PrivacyStat.objects.get().month, months_ago(23))
        self.assertEqual(DailyMetric.objects.count(), 1)
        self.assertIn("Endpoints: 1 · inicios de sesión: 1 · eventos de correo: 1 · privacidad: 1", out.getvalue())

    def test_job_is_registered_daily(self):
        """El proceso está en la lista de procesos programados."""
        from .jobs import get_spec
        spec = get_spec("purge_usage_stats")
        self.assertEqual((spec.command, spec.schedule), ("purge_usage_stats", "25 3 * * *"))
