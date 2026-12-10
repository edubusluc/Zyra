"""Tests del modo mantenimiento (``backoffice.maintenance``): quién pasa, qué responde, programación y página de control."""
import datetime

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from api.tokens import issue_token

from . import maintenance
from .middleware import flush_metrics
from .models import AuditLog, MaintenanceWindow, RouteStat

User = get_user_model()
PASSWORD = "pass-12345"


class MaintenanceTestCase(TestCase):
    """Un usuario normal, uno del personal y un superusuario."""

    def setUp(self):
        """Tres cuentas y el estado en caché limpio."""
        self.user = User.objects.create_user("ana", password=PASSWORD)
        self.staff = User.objects.create_user("staff", password=PASSWORD, is_staff=True)
        self.boss = User.objects.create_user("boss", password=PASSWORD, is_staff=True, is_superuser=True)
        maintenance.reset()
        self.addCleanup(maintenance.reset)

    def start(self, minutes=60, message=""):
        """Activa el mantenimiento ahora."""
        return maintenance.start_now(self.boss, minutes, message)


class WebBlockingTests(MaintenanceTestCase):
    """La web."""

    def test_normal_user_sees_unavailable_page_with_503(self):
        """Con mantenimiento, un usuario con sesión recibe 503 «No disponible», con Retry-After, mensaje y hora de vuelta."""
        self.start(60, "Volvemos pronto")
        self.client.login(username="ana", password=PASSWORD)
        response = self.client.get("/")
        self.assertEqual(response.status_code, 503)
        self.assertContains(response, "No disponible", status_code=503)
        self.assertContains(response, "Volvemos pronto", status_code=503)
        self.assertContains(response, "Volvemos sobre las", status_code=503)
        self.assertGreater(int(response["Retry-After"]), 3000)
        self.assertEqual(self.client.get("/privacidad/").status_code, 503)

    def test_anonymous_gets_503_and_default_message_without_end_time(self):
        """Un anónimo también; sin mensaje sale el de por defecto y, sin fin, no hay hora de vuelta."""
        self.start(0)
        response = self.client.get("/")
        self.assertContains(response, "Estamos actualizando Zyra", status_code=503)
        self.assertNotContains(response, "Volvemos sobre las", status_code=503)
        self.assertEqual(response["Retry-After"], str(maintenance.DEFAULT_RETRY_SECONDS))

    def test_staff_keeps_working(self):
        """El personal pasa con normalidad, y también el back-office."""
        self.start()
        self.client.login(username="staff", password=PASSWORD)
        self.assertEqual(self.client.get(reverse("backoffice:dashboard")).status_code, 200)
        self.assertNotEqual(self.client.get("/").status_code, 503)

    def test_exempt_routes_stay_open(self):
        """Salud, inicio de sesión y estáticos siguen abiertos para todos; el webhook de Brevo también."""
        self.start()
        self.assertEqual(self.client.get("/healthz/").status_code, 200)
        self.assertEqual(self.client.get(reverse("login")).status_code, 200)
        self.assertNotEqual(self.client.post("/backoffice/webhooks/brevo/").status_code, 503)
        self.assertNotEqual(self.client.get("/static/style.css").status_code, 503)

    def test_staff_can_log_in_through_the_open_login(self):
        """El personal entra por el login (abierto) y luego navega; un usuario normal entra pero ve «No disponible»."""
        self.start()
        self.assertEqual(self.client.post(reverse("login"), {"username": "staff", "password": PASSWORD}).status_code, 302)
        self.assertEqual(self.client.get(reverse("backoffice:dashboard")).status_code, 200)
        self.client.logout()
        self.client.post(reverse("login"), {"username": "ana", "password": PASSWORD})
        self.assertEqual(self.client.get("/").status_code, 503)

    def test_blocked_requests_are_not_counted_in_metrics(self):
        """Las peticiones rechazadas no suman a RouteStat (ni ensucian los 5xx de Salud técnica)."""
        self.start()
        self.client.get("/privacidad/")
        flush_metrics()
        self.assertFalse(RouteStat.objects.filter(errors_5xx__gt=0).exists())


class ApiBlockingTests(MaintenanceTestCase):
    """La API."""

    def token(self, user):
        """Token en claro de un dispositivo del usuario."""
        return issue_token(user, "iPhone")[1]

    def test_api_returns_json_503_for_normal_users_and_passes_staff(self):
        """Un token de usuario normal recibe 503 JSON ``maintenance``; uno del personal pasa."""
        normal, staff = self.token(self.user), self.token(self.staff)
        self.start(0)
        response = self.client.get("/api/v1/me", HTTP_AUTHORIZATION=f"Bearer {normal}")
        self.assertEqual(response.status_code, 503)
        body = response.json()
        self.assertEqual(body["error"], "maintenance")
        self.assertIn("detail", body)
        self.assertIsNone(body["ends_at"])
        self.assertIn("Retry-After", response)
        self.assertNotEqual(self.client.get("/api/v1/me", HTTP_AUTHORIZATION=f"Bearer {staff}").status_code, 503)

    def test_api_login_stays_open_and_ends_at_is_returned(self):
        """El login de la API no se bloquea; con fin previsto, el 503 trae ``ends_at``."""
        self.start(15)
        response = self.client.post("/api/v1/auth/login", {"login": "ana", "password": PASSWORD}, content_type="application/json")
        self.assertEqual(response.status_code, 201)
        token = response.json()["token"]
        blocked = self.client.get("/api/v1/me", HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(blocked.status_code, 503)
        self.assertIsNotNone(blocked.json()["ends_at"])


class WindowTests(MaintenanceTestCase):
    """Ciclo de vida: terminar, programar, caducar."""

    def test_end_now_restores_service(self):
        """Terminar lo deja en None y la web vuelve a responder."""
        self.start()
        self.assertEqual(self.client.get("/privacidad/").status_code, 503)
        self.assertEqual(maintenance.end(self.boss), 1)
        self.assertIsNone(maintenance.current())
        self.assertEqual(self.client.get("/privacidad/").status_code, 200)

    def test_expired_window_stops_blocking_by_itself(self):
        """Pasada la hora de fin, deja de bloquear sin hacer nada."""
        window = self.start(15)
        MaintenanceWindow.objects.filter(pk=window.pk).update(ends_at=timezone.now() - datetime.timedelta(seconds=1))
        self.assertIsNone(maintenance.current())
        self.assertEqual(self.client.get("/privacidad/").status_code, 200)

    def test_scheduled_window_does_not_block_until_it_starts(self):
        """Una ventana futura aparece como programada pero no bloquea; las fechas absurdas se rechazan."""
        now = timezone.now()
        self.assertIsNotNone(maintenance.schedule(self.boss, now + datetime.timedelta(hours=2), now + datetime.timedelta(hours=3)))
        self.assertIsNone(maintenance.schedule(self.boss, now + datetime.timedelta(hours=3), now + datetime.timedelta(hours=2)))
        self.assertIsNone(maintenance.schedule(self.boss, now - datetime.timedelta(hours=3), now - datetime.timedelta(hours=2)))
        self.assertEqual(maintenance.scheduled().count(), 1)
        self.assertEqual(self.client.get("/privacidad/").status_code, 200)

    def test_starting_again_ends_the_previous_one(self):
        """Activar de nuevo termina el anterior: solo hay una en curso."""
        first = self.start(60)
        self.start(15)
        first.refresh_from_db()
        self.assertIsNotNone(first.ended_at)
        self.assertEqual(MaintenanceWindow.objects.filter(ended_at__isnull=True).count(), 1)


class MaintenancePageTests(MaintenanceTestCase):
    """La página de control."""

    url = "/backoffice/maintenance/"

    def test_only_superusers_open_the_page(self):
        """Un usuario normal y uno del personal sin ser superusuario reciben 404."""
        self.assertNotEqual(self.client.get(self.url).status_code, 200)
        self.client.login(username="staff", password=PASSWORD)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.post(self.url, {"action": "start", "minutes": "15"}).status_code, 404)
        self.assertIsNone(maintenance.current())

    def test_start_message_end_and_audit(self):
        """El superusuario activa, cambia el mensaje y termina; todo queda en Auditoría y se ve el banner."""
        self.client.login(username="boss", password=PASSWORD)
        self.assertContains(self.client.get(self.url), "Activar ahora")
        self.client.post(self.url, {"action": "start", "minutes": "15", "message": "Migración"})
        window = maintenance.current()
        self.assertEqual((window.message, window.created_by), ("Migración", self.boss))
        self.assertContains(self.client.get(reverse("backoffice:dashboard")), "Modo mantenimiento activo")
        self.client.post(self.url, {"action": "message", "message": "Otro texto"})
        self.assertEqual(maintenance.current().message, "Otro texto")
        self.client.post(self.url, {"action": "end"})
        self.assertIsNone(maintenance.current())
        self.assertEqual(list(AuditLog.objects.order_by("id").values_list("action", flat=True)),
                         ["maintenance.start", "maintenance.message", "maintenance.end"])
        self.assertContains(self.client.get(self.url), "Otro texto")

    def test_invalid_duration_is_ignored_and_schedule_and_cancel_work(self):
        """Una duración rara no activa nada; programar con fechas buenas y cancelar funciona, con fechas malas avisa."""
        self.client.login(username="boss", password=PASSWORD)
        self.client.post(self.url, {"action": "start", "minutes": "99999"})
        self.assertIsNone(maintenance.current())
        start = timezone.localtime() + datetime.timedelta(days=1)
        fmt = "%Y-%m-%dT%H:%M"
        self.client.post(self.url, {"action": "schedule", "starts_at": start.strftime(fmt),
                                    "ends_at": (start + datetime.timedelta(hours=2)).strftime(fmt)})
        window = maintenance.scheduled().get()
        self.assertContains(self.client.get(self.url), "Programados")
        bad = self.client.post(self.url, {"action": "schedule", "starts_at": "nada", "ends_at": "nada"}, follow=True)
        self.assertContains(bad, "Las fechas no valen")
        self.client.post(self.url, {"action": "cancel", "id": window.pk})
        self.assertEqual(maintenance.scheduled().count(), 0)
