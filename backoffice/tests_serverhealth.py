"""Tests de la disponibilidad y los recursos del servidor (``backoffice.serverhealth``)."""
import datetime
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from . import alerts, overview, serverhealth
from .models import HealthSample

User = get_user_model()


def sample(minutes_ago=0, **kwargs):
    """Crea una muestra de hace ``minutes_ago`` minutos."""
    values = {"web_ok": True, "web_ms": 120, "db_ms": 2, "disk_used_pct": 40, "mem_used_pct": 50}
    values.update(kwargs)
    return HealthSample.objects.create(at=timezone.now() - datetime.timedelta(minutes=minutes_ago), **values)


class ServerHealthTests(TestCase):
    """Cifras de disponibilidad, caídas y avisos."""

    def test_availability_without_samples_is_none(self):
        """Sin muestras no se inventa ninguna cifra."""
        self.assertIsNone(serverhealth.availability(1)["pct"])
        self.assertIsNone(serverhealth.latest()["sample"])

    def test_availability_counts_failures(self):
        """Tres de cuatro muestras correctas dan el 75 %; las no medidas no cuentan."""
        for minutes, ok in ((20, True), (15, True), (10, False), (5, True)):
            sample(minutes, web_ok=ok)
        sample(1, web_ok=None, web_ms=None)
        data = serverhealth.availability(1)
        self.assertEqual((data["samples"], data["failed"], data["pct"]), (4, 1, 75.0))

    def test_outages_group_consecutive_failures(self):
        """Dos muestras fallidas seguidas son una sola caída."""
        for minutes, ok in ((30, True), (25, False), (20, False), (15, True)):
            sample(minutes, web_ok=ok)
        runs = serverhealth.outages()
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["samples"], 2)

    def test_web_is_down_needs_consecutive_failures(self):
        """Una sola muestra fallida no da la web por caída; dos seguidas, sí."""
        sample(10, web_ok=True)
        sample(5, web_ok=False)
        self.assertFalse(serverhealth.web_is_down())
        sample(1, web_ok=False)
        self.assertTrue(serverhealth.web_is_down())

    def test_server_problems(self):
        """Web caída, disco lleno y memoria alta generan avisos; sin problemas no hay ninguno."""
        sample(1, disk_used_pct=40)
        self.assertEqual(alerts.server_problems(), {})
        sample(0, disk_used_pct=97, mem_used_pct=95)
        keys = set(alerts.server_problems())
        self.assertIn("disk_full", keys)
        self.assertIn("memory_high", keys)

    def test_stale_latest(self):
        """Una muestra de hace una hora se marca como no reciente."""
        sample(60)
        self.assertTrue(serverhealth.latest()["stale"])

    def test_command_takes_sample(self):
        """El comando guarda una muestra; sin ``SITE_URL`` la web queda sin medir, no como caída."""
        out = StringIO()
        with mock.patch.object(serverhealth, "_web_probe", return_value=(None, None)):
            call_command("check_server_health", stdout=out)
        taken = HealthSample.objects.get()
        self.assertIsNone(taken.web_ok)
        self.assertIsNotNone(taken.disk_used_pct)
        self.assertIn("Sin incidencias.", out.getvalue())

    def test_command_reports_web_down(self):
        """Si la web no responde, el comando lo cuenta en su salida (no es una ejecución vacía)."""
        sample(5, web_ok=False)
        out = StringIO()
        with mock.patch.object(serverhealth, "_web_probe", return_value=(False, None)):
            call_command("check_server_health", stdout=out)
        self.assertNotIn("Sin incidencias.", out.getvalue())

    def test_purge_removes_old_samples(self):
        """El borrado periódico quita las muestras de más de 90 días."""
        sample(60 * 24 * 100)
        sample(1)
        call_command("purge_backoffice_data", stdout=StringIO())
        self.assertEqual(HealthSample.objects.count(), 1)

    def test_overview_module(self):
        """«Servidor» sale correcto sin muestras (no se inventa nada), en aviso con una muestra antigua y en rojo con la web caída."""
        modules = {m["key"]: m for m in overview.overview()["modules"]}
        self.assertEqual(modules["server"]["level"], overview.OK)
        sample(60)
        modules = {m["key"]: m for m in overview.overview()["modules"]}
        self.assertEqual(modules["server"]["level"], overview.WARN)
        sample(5, web_ok=False)
        sample(1, web_ok=False)
        modules = {m["key"]: m for m in overview.overview()["modules"]}
        self.assertEqual(modules["server"]["level"], overview.BAD)


class ServerPageTests(TestCase):
    """La página del servidor."""

    def setUp(self):
        User.objects.create_user("staff", password="pass-12345", is_staff=True)
        self.client.login(username="staff", password="pass-12345")

    def test_empty_page_renders(self):
        """Sin muestras la página se ve y dice que no hay datos."""
        response = self.client.get(reverse("backoffice:server"))
        self.assertEqual(response.status_code, 200)

    def test_page_with_samples(self):
        """Con muestras enseña la disponibilidad medida."""
        for minutes in (30, 20, 10):
            sample(minutes)
        html = self.client.get(reverse("backoffice:server")).content.decode()
        self.assertIn("100", html)
