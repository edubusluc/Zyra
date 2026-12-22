"""Tests de la página Miembros: nombres, orden y filtros del listado, menú de cada persona y pestaña de invitaciones."""
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.models import Invitation, Membership
from core.services import create_club
from core.testing import TeamClient
from players.models import Player

User = get_user_model()
PASSWORD = "pass-12345"


class MembersPageTests(TestCase):
    client_class = TeamClient

    def setUp(self):
        self.captain = User.objects.create_user("zcapitan", password=PASSWORD, email="capitan@example.com")
        self.club = create_club("Club A", "Sevilla", self.captain)
        self.manager = self.member("gestora", Membership.MANAGER, "Zoe", "Ruiz")
        self.linked = self.member("usuario1", Membership.MEMBER, "Álvaro", "Gil")
        self.unlinked = self.member("beto", Membership.MEMBER)
        self.client.login(username="zcapitan", password=PASSWORD)

    def member(self, username, role, name="", last_name=""):
        user = User.objects.create_user(username, password=PASSWORD, email=f"{username}@example.com")
        if name:
            Player.objects.create(club=self.club, name=name, last_name=last_name, user=user)
        return Membership.objects.create(user=user, club=self.club, role=role)

    def page(self, **params):
        return self.client.get(reverse("club_members"), params)

    def test_captain_first_then_managers_and_players_by_name(self):
        context = self.page().context
        self.assertEqual([m.user for m in context["management"]], [self.captain, self.manager.user])
        self.assertEqual([m.display_name for m in context["players"]], ["Álvaro Gil", "beto"])

    def test_filters_count_people_without_a_linked_player(self):
        response = self.page()
        self.assertEqual((response.context["members_total"], response.context["unlinked_total"]),
                         (4, 1 + int(not Player.objects.filter(user=self.captain).exists())))
        self.assertContains(response, 'name="member-filter" value="unlinked"')

    def test_unlinked_filter_is_hidden_when_everyone_is_linked(self):
        for user in User.objects.filter(memberships__club=self.club, players__isnull=True):
            Player.objects.create(club=self.club, name="Ana", last_name=user.username, user=user)
        self.assertNotContains(self.page(), 'value="unlinked"')

    def test_menu_offers_each_action_and_says_why_captaincy_is_not_available(self):
        response = self.page()
        for name in ("set_manager", "remove_member"):
            for membership in (self.manager, self.linked, self.unlinked):
                self.assertContains(response, reverse(name, args=[membership.public_id]))
        self.assertContains(response, reverse("transfer_captaincy", args=[self.linked.public_id]))
        self.assertNotContains(response, reverse("transfer_captaincy", args=[self.unlinked.public_id]))
        self.assertContains(response, "Falta enlazar su jugador", count=1)

    def test_players_of_other_clubs_do_not_link(self):
        other = create_club("Club B", "Madrid", User.objects.create_user("otro", password=PASSWORD))
        Player.objects.create(club=other, name="Ajeno", last_name="Club", user=self.unlinked.user)
        self.assertNotContains(self.page(), "Ajeno")

    def test_queries_do_not_grow_with_members(self):
        self.page()
        with CaptureQueriesContext(connection) as before:
            self.page()
        for i in range(5):
            self.member(f"extra{i}", Membership.MEMBER, f"Extra{i}", "Prueba")
        with self.assertNumQueries(len(before)):
            self.page()

    def test_shared_link_is_apart_from_the_email_list(self):
        link = Invitation.objects.create(club=self.club, created_by=self.captain, reusable=True)
        email = Invitation.objects.create(club=self.club, created_by=self.captain, email="eva@example.com")
        response = self.page()
        self.assertEqual([inv for inv, *_ in response.context["invitations"]], [email])
        self.assertEqual((response.context["active_link"], response.context["pending_total"]), (link, 2))
        self.assertContains(response, f'Anular <span class="visually-hidden">{email.email}</span>')

    def test_search_and_pages_open_the_invitations_tab(self):
        self.assertFalse(self.page().context["show_invitations"])
        self.assertTrue(self.page(q="eva").context["show_invitations"])
        self.assertTrue(self.page(page=1).context["show_invitations"])

    def test_rejected_email_reopens_the_panel_with_its_error(self):
        self.assertNotContains(self.page(), "data-dialog-autoopen")
        response = self.client.post(reverse("create_invitation"), {"email": "beto@example.com"})
        self.assertContains(response, "data-dialog-autoopen")
        self.assertContains(response, "Ese email ya pertenece a un miembro del club.")
