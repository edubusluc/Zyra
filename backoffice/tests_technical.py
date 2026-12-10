"""Tests de «Salud técnica» (``backoffice.technical``): salud por endpoint desde RouteStat, últimos eventos y fallos de SNP."""
import datetime

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.services import create_club
from players.models import SnpLoginCheck, SnpTeamImport

from . import technical
from .models import ErrorEvent, RouteStat

User = get_user_model()
PASSWORD = "pass-12345"


class EndpointHealthTests(TestCase):
    """Totales, orden, endpoints lentos e histograma."""

    def stat(self, route, platform="web", day=None, **fields):
        """Fila de RouteStat de hoy (o de ``day``); ``b2``, ``b9``… son las cuentas del histograma."""
        RouteStat.objects.create(date=day or timezone.localdate(), platform=platform, route=route, **fields)

    def test_totals_percentages_and_sort_orders(self):
        """Suma peticiones y errores; el orden por defecto pone primero los 5xx, y los otros ordenes cambian la lista."""
        self.stat("home", requests=100, errors_4xx=4, b2=100)
        self.stat("save", requests=50, errors_4xx=1, errors_5xx=5, b2=50)
        self.stat("slow", requests=20, b9=20)
        health = technical.endpoint_health(7)
        self.assertEqual((health["requests"], health["errors_4xx"], health["errors_5xx"]), (170, 5, 5))
        self.assertEqual((health["pct_4xx"], health["pct_5xx"], health["endpoints"]), (2.9, 2.94, 3))
        self.assertEqual([r["route"] for r in health["rows"]], ["save", "home", "slow"])
        self.assertEqual([r["route"] for r in technical.endpoint_health(7, order="req")["rows"]], ["home", "save", "slow"])
        self.assertEqual(technical.endpoint_health(7, order="p95")["rows"][0]["route"], "slow")
        self.assertEqual(health["rows"][0]["error_pct"], 12.0)

    def test_slow_flag_needs_enough_requests(self):
        """Con pocas peticiones, aunque tarden mucho, no se marca como lento; con suficientes, sí."""
        self.stat("few", requests=3, b9=3)
        self.stat("many", requests=30, b9=30)
        health = technical.endpoint_health(7)
        flags = {r["route"]: r["slow"] for r in health["rows"]}
        self.assertEqual(flags, {"few": False, "many": True})
        self.assertEqual(health["slow"], 1)

    def test_platform_and_period_filters(self):
        """Filtra por plataforma y deja fuera los días anteriores al periodo."""
        today = timezone.localdate()
        self.stat("home", "web", requests=5)
        self.stat("api_home", "app", requests=7)
        self.stat("home", "web", day=today - datetime.timedelta(days=3), requests=11)
        self.assertEqual(technical.endpoint_health(7, "app")["requests"], 7)
        self.assertEqual(technical.endpoint_health(1)["requests"], 12)
        self.assertEqual(technical.endpoint_health(7)["requests"], 23)

    def test_histogram_tones_and_empty_period(self):
        """Los cubos lentos salen en ámbar o rojo; sin datos todo es 0 y la lista, vacía."""
        self.stat("x", requests=10, b0=10, b6=5, b8=2)
        hist = technical.endpoint_health(7)["histogram"]
        self.assertEqual(len(hist), 12)
        self.assertEqual((hist[0]["tone"], hist[6]["tone"], hist[8]["tone"]), ("ok", "warn", "bad"))
        self.assertEqual(hist[0]["pct"], 100)
        empty = technical.endpoint_health(7, "app")
        self.assertEqual((empty["requests"], empty["rows"], empty["p95"]), (0, [], 0))


class EventsAndSnpTests(TestCase):
    """Últimos eventos y fallos de SNP agrupados."""

    def setUp(self):
        """Un club para colgar las importaciones."""
        owner = User.objects.create_user("capi", password=PASSWORD)
        self.club = create_club("Club A", "Sevilla", owner, player_name="Capi", player_last_name="Tan")

    def test_recent_events_respect_period_and_limit(self):
        """Devuelve los más recientes primero, hasta el límite, y no los de fuera del periodo."""
        for i in range(7):
            ErrorEvent.objects.create(path=f"/p{i}", method="GET", status=500)
        old = ErrorEvent.objects.create(path="/old", method="GET", status=500)
        ErrorEvent.objects.filter(pk=old.pk).update(created_at=timezone.now() - datetime.timedelta(days=20))
        events = technical.recent_events(7)
        self.assertEqual(len(events), 5)
        self.assertNotIn("/old", [e.path for e in events])
        self.assertEqual(len(technical.recent_events(30, limit=10)), 8)

    def test_snp_failures_group_by_reason(self):
        """Une importaciones con error (por tipo) y comprobaciones rechazadas o caídas; ignora las correctas."""
        for kind in ("account", "account", "down", "team", ""):
            SnpTeamImport.objects.create(club=self.club, status=SnpTeamImport.ERROR, error_kind=kind)
        SnpTeamImport.objects.create(club=self.club, status=SnpTeamImport.DONE)
        SnpLoginCheck.objects.create(status=SnpLoginCheck.REJECTED)
        SnpLoginCheck.objects.create(status=SnpLoginCheck.DOWN)
        SnpLoginCheck.objects.create(status=SnpLoginCheck.OK)
        failures = dict(technical.snp_failures(7))
        self.assertEqual(sum(failures.values()), 7)
        self.assertEqual(failures["Cuenta rechazada por SNP"], 2)
        self.assertEqual(technical.snp_failures(7)[0], ("Cuenta rechazada por SNP", 2))
        self.assertEqual(technical.snp_failures(1)[0][1], 2)


class TechnicalPageTests(TestCase):
    """La página: filtros, valores raros y acceso."""

    def test_page_renders_with_every_filter_and_needs_staff(self):
        """Sirve cualquier periodo, plataforma y orden (los raros caen en los de por defecto) y rechaza a un usuario normal."""
        User.objects.create_user("staff", password=PASSWORD, is_staff=True)
        self.assertNotEqual(self.client.get(reverse("backoffice:technical")).status_code, 200)
        self.client.login(username="staff", password=PASSWORD)
        RouteStat.objects.create(date=timezone.localdate(), platform="app", route="api_home", requests=12, errors_5xx=1, b9=12)
        ErrorEvent.objects.create(path="/api/v1/home/", method="GET", status=500, exception="Boom")
        for query in ("", "?d=1&plat=app&o=p95", "?d=30&plat=web&o=req", "?d=abc&plat=zzz&o=nope", "?d=5"):
            response = self.client.get(reverse("backoffice:technical") + query)
            self.assertContains(response, "Salud técnica")
        response = self.client.get(reverse("backoffice:technical") + "?d=7&plat=app")
        self.assertContains(response, "api_home")
        self.assertContains(response, "Boom")
        self.assertContains(response, "Endpoints lentos")
