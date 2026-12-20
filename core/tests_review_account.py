"""Tests del comando create_review_account (cuenta de demostración para Apple)."""
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.utils import timezone

from core.models import Club, Membership
from match.models import Match
from players.models import Player
from team.models import Team

User = get_user_model()
PASSWORD = "Zyra-Demo-2026-xk"


class CreateReviewAccountTests(TestCase):
    """El comando crea capitán, club, jugadores ficticios y un partido, y no pisa cuentas."""

    def run_command(self, password=PASSWORD, repeat=None):
        """Lanza el comando con las contraseñas tecleadas simuladas."""
        with mock.patch("getpass.getpass", side_effect=[password, repeat or password]):
            call_command("create_review_account", stdout=StringIO())

    def test_creates_captain_club_players_and_match(self):
        """Crea todo y la cuenta puede entrar con la contraseña."""
        self.run_command()
        user = User.objects.get(username="revisor.apple")
        self.assertTrue(user.check_password(PASSWORD))
        club = Club.objects.get(name="ZYRA PADEL")
        self.assertEqual(Membership.objects.get(user=user, club=club).role, Membership.ADMIN)
        self.assertEqual(Player.objects.filter(club=club).count(), 8)
        self.assertEqual(Match.objects.filter(club=club).count(), 1)

    def test_refuses_existing_user(self):
        """Si el usuario ya existe no toca nada."""
        User.objects.create_user("revisor.apple", "otro@example.com", PASSWORD)
        with self.assertRaises(CommandError):
            self.run_command()
        self.assertFalse(Club.objects.exists())

    def test_rejects_mismatched_or_weak_password(self):
        """Contraseñas distintas o débiles abortan sin crear nada."""
        with self.assertRaises(CommandError):
            self.run_command(repeat="otra-distinta-123")
        with self.assertRaises(CommandError):
            self.run_command(password="1234")
        self.assertFalse(User.objects.filter(username="revisor.apple").exists())


class SeedReviewDataTests(TestCase):
    """seed_review_data añade dos enfrentamientos cerrados con resultados, una sola vez."""

    def setUp(self):
        """Cuenta de demostración ya creada."""
        with mock.patch("getpass.getpass", side_effect=[PASSWORD, PASSWORD]):
            call_command("create_review_account", stdout=StringIO())

    def test_adds_two_closed_matches_with_results(self):
        """Crea dos actas cerradas con cinco partidos y resultado cada una; ejecutarlo otra vez no duplica."""
        with mock.patch("match.result_email.get_connection") as send:
            call_command("seed_review_data", stdout=StringIO())
        send.assert_not_called()
        club = Club.objects.get(name="ZYRA PADEL")
        closed = Match.objects.filter(club=club, draft_mode=False)
        self.assertEqual(closed.count(), 2)
        for match in closed:
            self.assertEqual(match.games.count(), 5)
            self.assertTrue(all(game.results.exists() for game in match.games.all()))
            self.assertTrue(match.result)
        out = StringIO()
        call_command("seed_review_data", stdout=out)
        self.assertEqual(Match.objects.filter(club=club, draft_mode=False).count(), 2)
        self.assertIn("no se toca nada", out.getvalue())

    def test_requires_existing_account(self):
        """Sin la cuenta no hace nada."""
        with self.assertRaises(CommandError):
            call_command("seed_review_data", "--usuario", "nadie", stdout=StringIO())


class SeedTeamDataTests(TestCase):
    """seed_team_data rellena un equipo propio de un club de pruebas con un único usuario, una sola vez."""

    def setUp(self):
        """Club de pruebas con su capitán."""
        from core.services import create_club
        self.user = User.objects.create_user("capi", "capi@example.com", PASSWORD)
        self.club = create_club("Club Test", "Pistas", self.user, country="ES")
        self.own = Team.objects.get(club=self.club, is_own=True)

    def run_seed(self, team=None, *options):
        """Lanza el comando con el correo bloqueado y devuelve lo escrito."""
        out = StringIO()
        with mock.patch("match.result_email.get_connection") as send:
            call_command("seed_team_data", "--team", team or self.own.public_id, *options, stdout=out)
        send.assert_not_called()
        return out.getvalue()

    def test_creates_players_rivals_closed_and_upcoming_matches(self):
        """Crea ocho jugadores, tres actas cerradas con resultados y un enfrentamiento abierto."""
        self.run_seed()
        self.assertEqual(Player.objects.filter(club=self.club, team=self.own).count(), 8)
        closed = Match.objects.filter(club=self.club, draft_mode=False)
        self.assertEqual(closed.count(), 3)
        for match in closed:
            self.assertEqual(match.games.count(), 5)
            self.assertTrue(all(game.results.exists() for game in match.games.all()))
            self.assertTrue(match.result)
        upcoming = Match.objects.get(club=self.club, draft_mode=True)
        self.assertGreater(upcoming.start_date, timezone.localdate())
        self.assertEqual(Team.objects.filter(club=self.club, is_own=False).count(), 3)

    def test_keeps_existing_players_and_is_idempotent(self):
        """Respeta los jugadores que ya hay y no duplica al repetirlo."""
        Player.objects.create(club=self.club, team=self.own, name="Real", last_name="Uno", position="Derecha", snp_score=70)
        self.run_seed()
        self.assertEqual(Player.objects.filter(club=self.club, team=self.own).count(), 8)
        self.assertTrue(Player.objects.filter(club=self.club, last_name="Uno").exists())
        self.assertIn("no se toca nada", self.run_seed())
        self.assertEqual(Match.objects.filter(club=self.club).count(), 4)

    def test_team_id_ignores_case(self):
        """El identificador vale en mayúsculas, como se suele copiar."""
        self.run_seed(team=self.own.public_id.upper())
        self.assertEqual(Match.objects.filter(club=self.club).count(), 4)

    def test_refuses_unknown_rival_or_shared_club(self):
        """No actúa con un identificador inexistente, un rival ni un club con más usuarios."""
        with self.assertRaises(CommandError):
            self.run_seed(team="TEAINEXISTENTE")
        rival = Team.objects.create(club=self.club, name="Otro", location="X", is_own=False)
        with self.assertRaises(CommandError):
            self.run_seed(team=rival.public_id)
        other = User.objects.create_user("otro", "otro@example.com", PASSWORD)
        Membership.objects.create(user=other, club=self.club, role=Membership.MEMBER)
        with self.assertRaises(CommandError):
            self.run_seed()
        self.assertFalse(Match.objects.filter(club=self.club).exists())
        self.run_seed(None, "--con-otros-usuarios")
        self.assertEqual(Match.objects.filter(club=self.club).count(), 4)
