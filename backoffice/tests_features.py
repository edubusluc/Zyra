"""Tests de «Uso por función» (``backoffice.features``): pantallas desde RouteStat y funciones desde los datos de cada una."""
import datetime

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from call.models import Call
from core.models import Invitation
from core.services import create_club
from match.models import Match
from players.models import SnpTeamImport
from team.models import Team

from . import features
from .models import RouteStat

User = get_user_model()
PASSWORD = "pass-12345"


class ScreenUsageTests(TestCase):
    """Pantallas agrupadas desde la telemetría por endpoint."""

    def stat(self, route, platform, requests, day=None):
        """Fila de RouteStat de hoy (o de ``day``)."""
        RouteStat.objects.create(date=day or timezone.localdate(), platform=platform, route=route, requests=requests)

    def test_web_and_api_routes_of_one_screen_are_grouped(self):
        """«home» (web) y «api_home» (app) suman en Inicio; lo que no es pantalla (login) no cuenta."""
        self.stat("home", "web", 3)
        self.stat("api_home", "app", 7)
        self.stat("login", "web", 50)
        self.stat("list_match", "web", 2)
        usage = features.screen_usage(30)
        self.assertEqual([(r["label"], r["requests"]) for r in usage["rows"]], [("Inicio", 10), ("Partidos", 2)])
        self.assertEqual((usage["total"], usage["screens"]), (12, 2))
        home = usage["rows"][0]
        self.assertEqual((home["web_pct"], home["app_pct"]), (30, 70))

    def test_platform_filter_and_change_against_previous_period(self):
        """Filtrar por plataforma deja solo la suya; la variación compara con los mismos días anteriores."""
        today = timezone.localdate()
        self.stat("api_home", "app", 8)
        self.stat("api_home", "app", 4, today - datetime.timedelta(days=10))
        self.stat("home", "web", 5)
        app = features.screen_usage(7, "app")
        self.assertEqual([(r["label"], r["requests"], r["change"]) for r in app["rows"]], [("Inicio", 8, 100)])  # 4 en los 7 días anteriores
        both = features.screen_usage(30)
        self.assertEqual(both["rows"][0]["requests"], 17)
        self.assertIsNone(features.screen_usage(30, "web")["rows"][0]["change"])
        self.assertEqual(features.screen_usage(7)["rows"][0]["requests"], 13)


class FunctionUsageTests(TestCase):
    """Funciones desde los datos de dominio y la página."""

    def setUp(self):
        """Un club con un enfrentamiento hoy, su convocatoria cerrada, una importación hecha y fallida e invitaciones."""
        self.staff = User.objects.create_user("staff", password=PASSWORD, is_staff=True)
        self.captain = User.objects.create_user("capi", password=PASSWORD)
        self.club = create_club("Club A", "Sevilla", self.captain, player_name="Capi", player_last_name="Tan")
        rival = Team.objects.create(club=self.club, name="Rival", location="X")
        self.match = Match.objects.create(club=self.club, local=self.club.own_team, visiting=rival, start_date=timezone.localdate())
        Call.objects.create(match=self.match, draft_mode=False)

    def test_counts_by_function(self):
        """Convocatorias, importaciones SNP e invitaciones salen de sus tablas."""
        SnpTeamImport.objects.create(club=self.club, status=SnpTeamImport.DONE)
        SnpTeamImport.objects.create(club=self.club, status=SnpTeamImport.ERROR)
        Invitation.objects.create(club=self.club, created_by=self.captain, email="a@example.com", used_at=timezone.now())
        Invitation.objects.create(club=self.club, created_by=self.captain, email="b@example.com")
        usage = features.function_usage(30)
        self.assertEqual((usage["convocatoria"]["created"], usage["convocatoria"]["closed"]), (1, 1))
        self.assertEqual((usage["snp"]["started"], usage["snp"]["done"], usage["snp"]["failed"]), (2, 1, 1))
        self.assertEqual((usage["invitations"]["sent"], usage["invitations"]["accepted"], usage["invitations"]["accepted_pct"]), (2, 1, 50))
        self.assertEqual(sum(w["n"] for w in features.weekly_closed_calls()), 1)

    def test_old_matches_are_outside_the_window(self):
        """Un enfrentamiento anterior al periodo no cuenta."""
        Match.objects.filter(pk=self.match.pk).update(start_date=timezone.localdate() - datetime.timedelta(days=40))
        self.assertEqual(features.function_usage(30)["convocatoria"]["created"], 0)
        self.assertEqual(features.function_usage(90)["convocatoria"]["created"], 1)

    def test_page_renders_with_every_filter_and_needs_staff(self):
        """La página sirve cualquier periodo y plataforma (y valores raros caen en los de por defecto); a un usuario normal lo rechaza."""
        self.assertNotEqual(self.client.get(reverse("backoffice:features")).status_code, 200)
        self.client.login(username="staff", password=PASSWORD)
        RouteStat.objects.create(date=timezone.localdate(), platform="web", route="home", requests=4)
        for query in ("", "?d=7&plat=app", "?d=90&plat=web", "?d=abc&plat=zzz", "?d=5"):
            response = self.client.get(reverse("backoffice:features") + query)
            self.assertContains(response, "Uso por función")
        self.assertContains(response, "Convocatorias cerradas por semana")
