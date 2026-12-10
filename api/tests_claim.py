"""Tests de «¿Quién eres en el equipo?» en la API: ``/api/v1/teams/<id>/me/player`` (GET y POST) y ``…/link``."""
from django.contrib.auth import get_user_model
from django.core.cache import cache, caches
from django.test import TestCase
from django.urls import reverse

from api.tokens import issue_token
from core.models import Membership
from core.services import create_club
from players.models import Player
from players.test_own_player import MediaMixin

User = get_user_model()
PASSWORD = "Clave-Segura-123"


class ClaimPlayerApiTests(MediaMixin, TestCase):
    """Marta acaba de unirse al club: hay una ficha libre (Ana) y otra ya enlazada (Luis)."""

    def setUp(self):
        """Capitán con club, dos fichas y una cuenta recién llegada, sin nombre."""
        self.use_temp_media()
        cache.clear()
        caches["ratelimit"].clear()
        captain = User.objects.create_user("capi", "capi@example.com", PASSWORD)
        self.club = create_club("Club Norte", "Gijón", captain, player_name="Carla", player_last_name="Sol")
        other = User.objects.create_user("luis", "luis@example.com", PASSWORD)
        Membership.objects.create(user=other, club=self.club, role=Membership.MEMBER)
        self.taken = Player.objects.create(club=self.club, name="Luis", last_name="Gil", user=other)
        self.free = Player.objects.create(club=self.club, name="Ana", last_name="Ruiz", position="Revés")
        self.user = User.objects.create_user("marta", "marta@example.com", PASSWORD)
        Membership.objects.create(user=self.user, club=self.club, role=Membership.MEMBER)
        _, self.token = issue_token(self.user, "iPhone")

    def call(self, method, name, data=None, team=None, token=None):
        """Llama al endpoint ``name`` del equipo con el token de Marta."""
        url = reverse(name, args=[team or self.club.public_id])
        return getattr(self.client, method)(url, data=data, content_type="application/json",
                                            HTTP_AUTHORIZATION=f"Bearer {token or self.token}")

    def link(self, player):
        """«Soy yo» sobre ``player``."""
        return self.call("post", "api_link_player", {"player": str(player.public_id)})

    def test_candidates_mark_who_is_taken(self):
        """Sin ficha: la plantilla entera, primero las libres, sin datos de las cuentas ajenas."""
        data = self.call("get", "api_own_player").json()
        self.assertIsNone(data["player"])
        self.assertIsNone(data["previous"])
        self.assertEqual(data["team"]["name"], "Club Norte")
        self.assertEqual([(c["name"], c["taken"]) for c in data["candidates"]],
                         [("Ana Ruiz", False), ("Carla Sol", True), ("Luis Gil", True)])
        self.assertEqual(set(data["candidates"][0]), {"id", "name", "photo", "position", "taken", "previous"})
        # Siempre booleanos (nunca null): la app los decodifica como Bool.
        self.assertTrue(all(isinstance(c["taken"], bool) and isinstance(c["previous"], bool) for c in data["candidates"]))

    def test_link_takes_the_name_and_shows_the_sheet(self):
        """Enlazar devuelve la ficha, da nombre a la cuenta y deja de ofrecer la plantilla."""
        response = self.link(self.free)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["player"]["name"], "Ana Ruiz")
        self.free.refresh_from_db()
        self.user.refresh_from_db()
        self.assertEqual((self.free.user, self.user.first_name), (self.user, "Ana"))
        data = self.call("get", "api_own_player").json()
        self.assertEqual((data["player"]["name"], data["candidates"]), ("Ana Ruiz", []))

    def test_link_errors(self):
        """Ficha ocupada, segunda ficha, jugador de otro club y cuerpo sin jugador."""
        response = self.link(self.taken)
        self.assertEqual((response.status_code, response.json()["error"]), (409, "player_taken"))
        captain = User.objects.create_user("c2", "c2@example.com", PASSWORD)
        foreign = Player.objects.create(club=create_club("Club Sur", "Huelva", captain), name="Eva", last_name="Sanz")
        self.assertEqual(self.link(foreign).status_code, 404)
        self.assertEqual(self.call("post", "api_link_player", {}).status_code, 400)
        self.assertEqual(self.link(self.free).status_code, 200)
        again = self.link(self.taken)
        self.assertEqual((again.status_code, again.json()["error"]), (409, "already_linked"))

    def test_returning_member_gets_the_previous_sheet(self):
        """Quien vuelve ve su ficha anterior y al enlazarla regresa a la plantilla."""
        Player.objects.filter(pk=self.free.pk).update(past_user=self.user, in_team=False)
        data = self.call("get", "api_own_player").json()
        self.assertEqual((data["previous"]["name"], data["previous"]["previous"]), ("Ana Ruiz", True))
        self.assertEqual(self.link(self.free).status_code, 200)
        self.free.refresh_from_db()
        self.assertTrue(self.free.in_team)

    def test_sheet_left_by_someone_else_is_taken(self):
        """Una ficha que dejó otra cuenta solo la libera el capitán."""
        Player.objects.filter(pk=self.free.pk).update(past_user=User.objects.get(username="luis"))
        data = self.call("get", "api_own_player").json()
        self.assertTrue(next(c for c in data["candidates"] if c["name"] == "Ana Ruiz")["taken"])
        self.assertEqual(self.link(self.free).json()["error"], "player_taken")

    def test_create_own_player(self):
        """Crea el jugador, ya enlazado y en la plantilla."""
        response = self.call("post", "api_own_player", {"name": "Marta", "last_name": "López", "hand": "Zurdo"})
        self.assertEqual(response.status_code, 201, response.content)
        player = Player.objects.get(name="Marta")
        self.assertEqual((player.user, player.team, player.position, player.skillfull_hand, player.in_team),
                         (self.user, self.club.own_team, "NONE", "Zurdo", True))
        again = self.call("post", "api_own_player", {"name": "Marta", "last_name": "López"})
        self.assertEqual((again.status_code, again.json()["error"]), (409, "already_linked"))

    def test_create_validates_like_the_web(self):
        """Nombre repetido o vacío: 400 con ``fields``."""
        repeated = self.call("post", "api_own_player", {"name": "ana", "last_name": "Ruiz"})
        self.assertEqual(repeated.status_code, 400)
        self.assertIn("Ya existe un jugador", repeated.json()["fields"]["__all__"][0])
        empty = self.call("post", "api_own_player", {"name": "", "last_name": ""})
        self.assertEqual(set(empty.json()["fields"]), {"name", "last_name"})
        wrong = self.call("post", "api_own_player", {"name": "Marta", "last_name": "López", "hand": "x"})
        self.assertEqual(set(wrong.json()["fields"]), {"hand"})
        self.assertFalse(Player.objects.filter(user=self.user).exists())

    def test_only_members_of_the_team(self):
        """Una cuenta de fuera recibe 404 en las tres llamadas."""
        outsider = User.objects.create_user("fuera", "fuera@example.com", PASSWORD)
        _, token = issue_token(outsider, "iPhone")
        self.assertEqual(self.call("get", "api_own_player", token=token).status_code, 404)
        self.assertEqual(self.call("post", "api_own_player", {"name": "A", "last_name": "B"}, token=token).status_code, 404)
        self.assertEqual(self.call("post", "api_link_player", {"player": str(self.free.public_id)}, token=token).status_code, 404)
