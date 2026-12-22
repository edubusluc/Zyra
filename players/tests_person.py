"""Tests de «la persona es la cuenta»: con qué ficha se enlaza quien ya ha sido jugador en otro equipo."""
from django.contrib.auth import get_user_model
from django.core.cache import cache, caches
from django.test import TestCase
from django.urls import reverse

from api.tokens import issue_token
from core.models import Membership
from core.services import create_club, remove_membership
from core.testing import TeamClient
from players import claim
from players.models import Player

User = get_user_model()


class PersonTests(TestCase):
    """Eduardo Bustamante juega en el club A (SNP); el club B es otro equipo de SNP y el L, uno de LAPI."""

    client_class = TeamClient

    def setUp(self):
        """Tres clubes con su capitán y la cuenta de Eduardo enlazada a su ficha en A."""
        cache.clear()
        caches["ratelimit"].clear()
        self.captain = User.objects.create_user("capb", "b@example.com", "x")
        self.a = create_club("Club A", "Sevilla", User.objects.create_user("capa", "a@example.com", "x"))
        self.b = create_club("Club B", "Sevilla", self.captain)
        self.lapi = create_club("Club L", "Sevilla", User.objects.create_user("capl", "l@example.com", "x"), competition="lapi")
        self.user = User.objects.create_user("edu", "edu@example.com", "x")
        self.membership = self.join(self.a)
        self.edu = Player.objects.create(club=self.a, name="Eduardo", last_name="Bustamante", position="Revés",
                                         skillfull_hand="Zurdo", photo="players/edu.webp")
        claim.link(self.user, self.a, self.edu.public_id)
        self.client.force_login(self.user)

    def join(self, club):
        """Da de alta la cuenta de Eduardo como miembro de ``club``."""
        return Membership.objects.create(user=self.user, club=club, role=Membership.MEMBER)

    def move_to_b(self):
        """Eduardo deja A y entra en B."""
        remove_membership(self.membership)
        return self.join(self.b)

    def sheet(self, club, name, last_name, **extra):
        """Ficha de la plantilla de ``club``."""
        return Player.objects.create(club=club, name=name, last_name=last_name, **extra)

    def test_cannot_pick_another_person_in_the_new_team(self):
        self.move_to_b()
        antonio = self.sheet(self.b, "Antonio", "López")
        response = self.client.post(reverse("link_player", args=[antonio.public_id]), follow=True)
        antonio.refresh_from_db()
        self.assertIsNone(antonio.user)
        self.assertContains(response, "Esa ficha no tiene tu nombre")
        html = self.client.get(reverse("my_player")).content.decode()
        self.assertIn("No tiene tu nombre", html)
        self.assertNotIn(reverse("link_player", args=[antonio.public_id]), html)

    def test_sheet_with_my_name_is_suggested(self):
        self.move_to_b()
        self.sheet(self.b, "Antonio", "López")
        mine = self.sheet(self.b, "Eduardo", "Bustamante Lucena")
        response = self.client.get(reverse("my_player"))
        self.assertTemplateUsed(response, "confirm_previous_sheet.html")
        self.assertContains(response, "Esta ficha del equipo tiene tu nombre.")
        self.client.post(reverse("link_player", args=[mine.public_id]))
        mine.refresh_from_db()
        self.assertEqual((mine.user, mine.last_name), (self.user, "Bustamante Lucena"))
        self.edu.refresh_from_db()
        self.assertEqual((self.edu.past_user, self.edu.last_name), (self.user, "Bustamante"))

    def test_new_player_is_created_with_my_data(self):
        self.move_to_b()
        self.sheet(self.b, "Antonio", "López")
        response = self.client.get(reverse("my_player"))
        self.assertTrue(response.context["show_new"])
        self.assertEqual(response.context["new_form"]["position"].value(), "Revés")
        self.client.post(reverse("my_player"), {"name": "Pepe", "last_name": "Inventado", "position": "Revés", "skillfull_hand": "Zurdo"})
        player = Player.objects.get(club=self.b, user=self.user)
        self.assertEqual((player.full_name, player.photo.name), ("Eduardo Bustamante", "players/edu.webp"))

    def test_joining_another_competition_never_renames_the_first_team(self):
        self.join(self.lapi)
        antonio = self.sheet(self.lapi, "Antonio", "López")
        with self.assertRaises(claim.ClaimError):
            claim.link(self.user, self.lapi, antonio.public_id)
        mine = self.sheet(self.lapi, "Eduardo", "Bustamante Lucena", photo="players/otra.webp")
        claim.link(self.user, self.lapi, mine.public_id)
        for player in (self.edu, mine):
            player.refresh_from_db()
            self.assertEqual((player.full_name, player.photo.name), ("Eduardo Bustamante", "players/edu.webp"))

    def test_snp_name_wins_so_points_keep_loading(self):
        """De LAPI a SNP: la ficha de SNP conserva su nombre (SNP asigna los puntos por él) y la de LAPI lo toma."""
        user = User.objects.create_user("lapi", "lapi@example.com", "x")
        for club in (self.lapi, self.b):
            Membership.objects.create(user=user, club=club, role=Membership.MEMBER)
        first = self.sheet(self.lapi, "Edu", "Bustamante", photo="players/yo.webp")
        claim.link(user, self.lapi, first.public_id)
        snp = self.sheet(self.b, "Eduardo", "Bustamante")
        claim.link(user, self.b, snp.public_id)
        for player in (first, snp):
            player.refresh_from_db()
            self.assertEqual((player.full_name, player.photo.name), ("Eduardo Bustamante", "players/yo.webp"))

    def test_creating_in_another_competition_keeps_the_photo(self):
        self.join(self.lapi)
        self.client.post(reverse("my_player") + "?en=lapi", {"team": self.lapi.public_id, "position": "NONE", "skillfull_hand": "NONE"})
        self.assertTrue(Player.objects.filter(club=self.lapi, user=self.user, photo="players/edu.webp").exists())
        self.edu.refresh_from_db()
        self.assertEqual(self.edu.photo.name, "players/edu.webp")

    def test_registering_a_team_uses_the_person(self):
        club = create_club("Mi LAPI", "Sevilla", self.user, player_name="Antonio", player_last_name="López", competition="lapi")
        self.assertEqual(Player.objects.get(club=club).full_name, "Eduardo Bustamante")
        self.edu.refresh_from_db()
        self.assertEqual(self.edu.name, "Eduardo")

    def test_back_in_the_club_cannot_pick_another_person(self):
        antonio = self.sheet(self.a, "Antonio", "López")
        remove_membership(self.membership)
        self.join(self.a)
        with self.assertRaises(claim.ClaimError):
            claim.link(self.user, self.a, antonio.public_id)
        self.assertEqual(claim.link(self.user, self.a, self.edu.public_id), self.edu)

    def test_first_time_picks_any_free_sheet(self):
        new = User.objects.create_user("nuevo", "nuevo@example.com", "x")
        Membership.objects.create(user=new, club=self.b, role=Membership.MEMBER)
        antonio = self.sheet(self.b, "Antonio", "López")
        self.assertIsNone(claim.suggested_sheet(new, self.b))
        self.assertEqual(claim.link(new, self.b, antonio.public_id).user, new)

    def test_captain_links_a_sheet_with_another_name(self):
        membership = self.move_to_b()
        sheet = self.sheet(self.b, "Edu", "Busta")
        url = reverse("assign_player", args=[sheet.public_id])
        self.assertEqual(self.client.post(url, {"member": membership.public_id}).status_code, 403)
        self.client.force_login(self.captain)
        self.assertContains(self.client.get(reverse("edit_player", args=[sheet.public_id])), url)
        self.client.post(url, {"member": membership.public_id})
        sheet.refresh_from_db()
        self.assertEqual((sheet.user, sheet.full_name), (self.user, "Edu Busta"))
        self.assertContains(self.client.get(reverse("club_members")), "Edu Busta")

    def test_captain_only_links_free_members_of_the_club(self):
        self.move_to_b()
        other = User.objects.create_user("otra", "otra@example.com", "x")
        foreign = Membership.objects.create(user=other, club=self.a, role=Membership.MEMBER)
        own = Membership.objects.create(user=User.objects.create_user("c", "c@example.com", "x"), club=self.b, role=Membership.MEMBER)
        left = self.sheet(self.b, "Ana", "Ruiz", past_user=other)
        free = self.sheet(self.b, "Luis", "Gil")
        self.client.force_login(self.captain)
        for sheet, membership in ((free, foreign), (left, own)):
            response = self.client.post(reverse("assign_player", args=[sheet.public_id]), {"member": membership.public_id})
            self.assertEqual(response.status_code, 404)

    def test_api_follows_the_same_rules(self):
        self.move_to_b()
        antonio = self.sheet(self.b, "Antonio", "López")
        headers = {"HTTP_AUTHORIZATION": f"Bearer {issue_token(self.user, 'iPhone')[1]}", "content_type": "application/json"}
        team = str(self.b.public_id)
        data = self.client.get(reverse("api_own_player", args=[team]), **headers).json()
        self.assertEqual([c["taken"] for c in data["candidates"]], [True])
        response = self.client.post(reverse("api_link_player", args=[team]), {"player": str(antonio.public_id)}, **headers)
        self.assertEqual((response.status_code, response.json()["error"]), (409, "other_person"))
        response = self.client.post(reverse("api_own_player", args=[team]), {"name": "Pepe", "last_name": "X"}, **headers)
        self.assertEqual((response.status_code, response.json()["player"]["name"], response.json()["player"]["position"]),
                         (201, "Eduardo Bustamante", "Revés"))
