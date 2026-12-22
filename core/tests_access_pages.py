"""Hito 6 de la auditoría de interfaz: acceso, estados especiales, textos en la «i» y guardado inmediato en Equipo."""
import datetime

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from call.models import Call
from core.models import Club, Invitation, Membership
from core.services import create_club
from match.models import Match
from team.models import Team

AJAX = {"X-Requested-With": "XMLHttpRequest"}


class AccessPagesBase(TestCase):
    """Un club con capitán y un jugador."""

    @classmethod
    def setUpTestData(cls):
        """Capitán, jugador y equipo rival."""
        cls.captain = User.objects.create_user("capi", "capi@example.com", "clave-Larga-1")
        cls.club = create_club("Club Uno", "Sevilla", cls.captain)
        cls.player = User.objects.create_user("socio", "socio@example.com", "clave-Larga-1")
        Membership.objects.create(user=cls.player, club=cls.club, role=Membership.MEMBER)


class SplitPanelTests(AccessPagesBase):
    """UI-12: todo el acceso comparte la plantilla del panel dividido."""

    def assert_split_panel(self, page, back=None):
        """La página usa auth_base.html y su flecha lleva a ``back``."""
        self.assertTemplateUsed(page, "auth_base.html")
        self.assertContains(page, 'class="z-login-preview"', status_code=page.status_code)
        self.assertNotContains(page, "z-auth-card", status_code=page.status_code)
        if back:
            self.assertContains(page, f'<a class="z-l-back" href="{reverse(back)}"', status_code=page.status_code)

    def test_every_anonymous_page(self):
        invitation = Invitation.objects.create(club=self.club, created_by=self.captain)
        pages = {
            reverse("login"): "home",
            reverse("register"): "home",
            reverse("register_account"): "register",
            reverse("account_reset_password"): "login",
            reverse("account_reset_password_done"): "login",
            reverse("account_reset_password_from_key", args=["zz", "set-password"]): "login",
            reverse("account_reset_password_from_key_done"): "login",
            reverse("account_confirm_email", args=["nada"]): "home",
            reverse("invitation", args=[invitation.token]): "home",
            reverse("invitation", args=["no-existe"]): "home",
        }
        for url, back in pages.items():
            with self.subTest(url):
                self.assert_split_panel(self.client.get(url), back)

    def test_change_password_goes_back_to_the_profile(self):
        self.client.force_login(self.captain)
        self.assert_split_panel(self.client.get(reverse("account_change_password")), "my_profile")

    def test_invitation_keeps_its_expiry_visible(self):
        invitation = Invitation.objects.create(club=self.club, created_by=self.captain)
        self.assertContains(self.client.get(reverse("invitation", args=[invitation.token])), "La invitación caduca el")

    def test_field_errors_use_the_common_markup(self):
        """form-errors.js enlaza con su campo los errores con la clase errorlist."""
        self.client.force_login(self.captain)
        page = self.client.post(reverse("account_change_password"), {"oldpassword": "mal"})
        self.assertContains(page, 'class="errorlist"')


class ClosedCallTests(AccessPagesBase):
    """UI-18: la convocatoria cerrada tiene título visible y salida."""

    def test_title_and_way_out(self):
        rival = Team.objects.create(club=self.club, name="Rival", in_group=True)
        match = Match.objects.create(club=self.club, local=self.club.own_team, visiting=rival,
                                     start_date=datetime.date(2026, 1, 10))
        call = Call.objects.create(match=match)
        self.client.force_login(self.captain)
        page = self.client.get(reverse("closed_call", args=[call.public_id]))
        self.assertContains(page, "<h1>Convocatoria cerrada</h1>", html=True)
        self.assertContains(page, reverse("call_for_match", args=[match.public_id]))


class TeamPageTests(AccessPagesBase):
    """UI-19 y UI-20: Equipo sin párrafos fijos y con el interruptor que se guarda solo."""

    def test_legend_is_a_tip_only_for_who_can_configure(self):
        self.client.force_login(self.captain)
        self.assertContains(self.client.get(reverse("club_home")), 'data-tip="Aquí configuras este equipo')
        self.client.force_login(self.player)
        self.assertNotContains(self.client.get(reverse("club_home")), "Aquí configuras este equipo")

    def test_switch_form_works_with_and_without_javascript(self):
        self.client.force_login(self.captain)
        page = self.client.get(reverse("club_home"))
        self.assertContains(page, "data-autosave")
        self.assertContains(page, '<button type="submit" class="btn btn-secondary btn-sm">Guardar</button>', html=True)
        url = reverse("set_call_list_visibility")
        data = {"team": self.club.public_id, "public": "1"}
        response = self.client.post(url, data, headers=AJAX)
        self.assertEqual(response.json()["message"],
                         "Los jugadores verán la lista de convocados al cerrar la convocatoria.")
        self.assertTrue(Club.objects.get(pk=self.club.pk).call_list_public)
        self.assertRedirects(self.client.post(url, {"team": self.club.public_id}), reverse("club_home"))
        self.assertFalse(Club.objects.get(pk=self.club.pk).call_list_public)

    def test_ajax_save_leaves_no_pending_message(self):
        self.client.force_login(self.captain)
        self.client.post(reverse("set_call_list_visibility"), {"team": self.club.public_id, "public": "1"}, headers=AJAX)
        self.assertEqual(list(self.client.get(reverse("club_home")).context["messages"]), [])

    def test_players_cannot_change_it(self):
        self.client.force_login(self.player)
        response = self.client.post(reverse("set_call_list_visibility"), {"public": "1"}, headers=AJAX)
        self.assertEqual(response.status_code, 403)

    def test_management_pages_explain_in_the_tip(self):
        self.client.force_login(self.captain)
        for name in ("manage_roster", "manage_teams", "snp_account"):
            with self.subTest(name):
                page = self.client.get(reverse(name))
                self.assertContains(page, "z-title-tip")
                self.assertContains(page, "js/stats-tips.js")
