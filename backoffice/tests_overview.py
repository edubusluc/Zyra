"""Tests del resumen del dashboard (``backoffice.overview``): estado global, estado de los módulos y consultas."""
import datetime

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from . import overview
from .audit import audit
from .middleware import flush_metrics
from .models import JobRun, ScheduledJob

User = get_user_model()


class OverviewTests(TestCase):
    """El estado global y el de cada módulo salen de los contadores y alertas que ya existían."""

    def setUp(self):
        self.staff = User.objects.create_user("staff", password="pass-12345", is_staff=True)
        self.client.login(username="staff", password="pass-12345")

    def modules(self):
        """Estado de los módulos por clave."""
        return {m["key"]: m for m in overview.overview()["modules"]}

    def test_modules_are_ok_without_problems(self):
        """Sin errores, fallos ni pendientes todos los módulos salen correctos (el lanzador aún no ha pasado: no se mide aquí)."""
        modules = self.modules()
        self.assertEqual({m["level"] for k, m in modules.items() if k != "jobs"}, {overview.OK})

    def test_failed_job_marks_processes_and_status(self):
        """Una ejecución con error en 24 h pone «Procesos» en aviso y lo enlaza a las ejecuciones con error."""
        job = ScheduledJob.objects.create(name="send_call_reports")
        JobRun.objects.create(job=job, status=JobRun.ERROR, started_at=timezone.now() - datetime.timedelta(hours=1))
        modules = self.modules()
        self.assertIn(modules["jobs"]["level"], (overview.WARN, overview.BAD))
        self.assertIn(overview.overview()["status"]["level"], (overview.WARN, overview.BAD))

    def test_recent_actions_use_the_label_of_each_action(self):
        """La actividad reciente enseña el texto de la acción, no su clave."""
        request = type("R", (), {"user": self.staff, "META": {"REMOTE_ADDR": "127.0.0.1"}, "headers": {}})()
        audit(request, "club.suspend", label="Club X")
        recent = overview.recent_actions()
        self.assertEqual(recent[0]["label"], "Club suspendido")

    def test_dashboard_renders_status_modules_and_charts(self):
        """El dashboard enseña el estado global, los módulos, las tarjetas técnicas y la actividad reciente."""
        html = self.client.get(reverse("backoffice:dashboard")).content.decode()
        for text in ("Estado de los módulos", "Errores 5xx hoy", "Tiempo p95 hoy", "Peticiones por hora (24 h)", "Actividad reciente del personal", "Qué atender"):
            self.assertIn(text, html)

    def test_dashboard_query_budget(self):
        """Los contadores de atención y la cuota se calculan una vez: el dashboard no pasa de un presupuesto de consultas."""
        flush_metrics()  # Lo que dejaron en memoria otros tests no puede volcarse dentro de esta petición.
        with CaptureQueriesContext(connection) as queries:
            self.client.get(reverse("backoffice:dashboard"))
        self.assertLess(len(queries), 100, len(queries))


class MenuTests(TestCase):
    """Menú por grupos: abre el de la página actual y suma los avisos de cada grupo."""

    def setUp(self):
        User.objects.create_user("staff", password="pass-12345", is_staff=True)
        self.client.login(username="staff", password="pass-12345")

    def test_group_of_current_page_is_open_and_others_closed(self):
        """En «Salud técnica» solo el grupo Supervisión viene abierto."""
        import re
        html = self.client.get(reverse("backoffice:technical")).content.decode()
        opened = re.findall(r'<details class="bo-nav-section" data-group="(\w+)" open>', html)
        self.assertEqual(opened, ["supervision"])

    def test_every_page_has_a_group(self):
        """Las páginas principales caen en algún grupo del menú (el dashboard no tiene)."""
        from .context_processors import NAV_GROUPS
        names = {n for group in NAV_GROUPS.values() for n in group}
        for name in ("load", "activity", "features", "usage", "health", "technical", "job_list", "email_log", "unverified_list",
                     "club_list", "user_list", "task_list", "photo_list", "friend_report_list", "privacy", "audit_list", "sql_console", "competition_list"):
            self.assertIn(name, names)

    def test_menu_has_the_toggle_for_small_screens(self):
        """El botón «Menú» enlaza con el panel que lo contiene, para móvil y teclado."""
        html = self.client.get(reverse("backoffice:dashboard")).content.decode()
        self.assertIn('aria-controls="bo-nav-panel"', html)
        self.assertIn('id="bo-nav-panel"', html)


class SupervisionTests(TestCase):
    """Resumen de supervisión y pestañas comunes de Actividad y Salud."""

    def setUp(self):
        User.objects.create_user("staff", password="pass-12345", is_staff=True)
        self.client.login(username="staff", password="pass-12345")

    def test_summary_shows_status_charts_and_incidents(self):
        """El resumen reúne estado, tarjetas, evolución, alertas, módulos, incidencias y pantallas."""
        html = self.client.get(reverse("backoffice:supervision")).content.decode()
        for text in ("Estado general", "Errores 5xx por día (30 días)", "Alertas activas", "Estado de los módulos",
                     "Incidencias recientes", "Pantallas más usadas (7 días)"):
            self.assertIn(text, html)

    def test_every_supervision_page_has_the_tabs(self):
        """Las seis páginas de detalle llevan las pestañas y marcan la suya como actual."""
        pages = {"activity": "Actividad web y app", "load": "Carga y conectados", "features": "Uso por función",
                 "usage": "Uso de la plataforma", "technical": "Salud técnica", "health": "Salud de los servicios"}
        for name, label in pages.items():
            html = self.client.get(reverse(f"backoffice:{name}")).content.decode()
            self.assertIn('class="bo-tabs"', html, name)
            self.assertRegex(html, r'<a href="[^"]*" aria-current="page" class="is-active">' + label, name)

    def test_menu_group_is_supervision_for_every_page(self):
        """El menú abre Supervisión en el resumen y en las páginas de detalle."""
        import re
        for name in ("supervision", "activity", "load", "features", "usage", "technical", "health"):
            html = self.client.get(reverse(f"backoffice:{name}")).content.decode()
            self.assertEqual(re.findall(r'data-group="(\w+)" open>', html), ["supervision"], name)


class ClubTabsTests(TestCase):
    """La ficha del club reparte sus bloques en pestañas sin perder ninguno."""

    def test_club_detail_has_tabs_and_all_blocks(self):
        """Hay cinco paneles y los bloques con ancla (CRM, correo, gestión) siguen en la página."""
        from core.models import Club
        User.objects.create_user("staff", password="pass-12345", is_staff=True)
        self.client.login(username="staff", password="pass-12345")
        club = Club.objects.create(name="Club Pestañas")
        html = self.client.get(reverse("backoffice:club_detail", args=[club.public_id])).content.decode()
        self.assertEqual(html.count('class="bo-tabpanel"'), 5)
        for anchor in ("crm", "notas", "aviso-resultado", "contactar", "gestion", "suspender", "club-config", "snp-unlimited"):
            self.assertIn(f'id="{anchor}"', html)
