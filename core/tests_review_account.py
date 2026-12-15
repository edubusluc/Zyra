"""Tests del comando create_review_account (cuenta de demostración para Apple)."""
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from core.models import Club, Membership
from match.models import Match
from players.models import Player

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
