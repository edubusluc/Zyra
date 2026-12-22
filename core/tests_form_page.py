"""Plantilla común de los formularios (z-form-page): cabecera, «Cancelar», opciones a la vista y errores bajo su campo."""
from datetime import date
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from call.models import Call
from core.services import create_club
from core.testing import TeamClient
from match.models import Match
from penalty.models import OTHER, Penalty
from players.models import Player
from team.models import Team


class FormPageTests(TestCase):
    """Todos los formularios de crear y editar comparten estructura (UI-10) y sitio para los errores (UI-27)."""
    client_class = TeamClient

    def setUp(self):
        user = User.objects.create_user("admin", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", user, gender="F", country="ES", division="500")
        self.rival = Team.objects.create(club=self.club, name="Tomares", location="X", in_group=True)
        self.player = Player.objects.create(club=self.club, name="Ana", last_name="Ruiz", position="Revés")
        self.match = Match.objects.create(club=self.club, local=self.club.own_team, visiting=self.rival, start_date=date(2026, 11, 15))
        call = Call.objects.create(match=self.match)
        self.penalty = Penalty.objects.create(player=self.player, call=call, kind="late", reason="")
        self.client.force_login(user)

    def test_every_form_has_back_link_outer_title_and_cancel(self):
        pages = {
            reverse("create_match"): reverse("list_match"),
            reverse("edit_match_date", args=[self.match.public_id]): reverse("call_for_match", args=[self.match.public_id]),
            reverse("create_team"): reverse("list_teams"),
            reverse("edit_team", args=[self.rival.public_id]): reverse("list_teams"),
            reverse("edit_team", args=[self.club.own_team.public_id]): reverse("club_home"),
            reverse("create_player"): reverse("list_players"),
            reverse("edit_player", args=[self.player.public_id]): reverse("list_players"),
            reverse("snp_account"): reverse("club_home"),
            reverse("edit_penalty", args=[self.penalty.public_id]): reverse("view_call_log", args=[self.penalty.call.public_id]),
            reverse("club_members"): reverse("club_home"),
        }
        for url, back in pages.items():
            with self.subTest(url=url):
                page = self.client.get(url)
                self.assertContains(page, "form-page.css")
                self.assertContains(page, f'<a href="{back}" class="z-eyebrow">')
                self.assertContains(page, f'<a href="{back}" class="btn btn-secondary">Cancelar</a>', html=True)

    def test_errors_go_under_their_field(self):
        cases = [
            (reverse("create_team"), {"name": "", "in_group": "on"}, "name"),
            (reverse("create_player"), {"name": "", "last_name": "Ruiz"}, "name"),
            (reverse("edit_player", args=[self.player.public_id]), {"name": "Ana", "last_name": ""}, "last_name"),
            (reverse("edit_team", args=[self.rival.public_id]), {"name": "Tomares"}, "gender"),
        ]
        for url, data, field in cases:
            with self.subTest(url=url):
                page = self.client.post(url, data)
                html = page.content.decode()
                self.assertTrue(page.context["form"].errors[field])
                block = html[html.index(f'name="{field}"'):]
                self.assertLess(block.index('class="errorlist"'), block.index("z-fp-actions"))

    def test_penalty_errors_say_which_field(self):
        url = reverse("edit_penalty", args=[self.penalty.public_id])
        self.assertEqual(list(self.client.post(url, {"kind": OTHER, "reason": ""}).context["errors"]), ["reason"])
        self.assertEqual(list(self.client.post(url, {"kind": "x"}).context["errors"]), ["kind"])

    def test_position_and_hand_can_be_left_empty_or_chosen(self):
        # El campo oculto «NONE» va antes que las opciones: si se elige una, vale la última
        page = self.client.get(reverse("create_player")).content.decode()
        self.assertLess(page.index('name="position" value="NONE"'), page.index('name="position" value="Revés"'))
        data = {"name": "Eva", "last_name": "Gil", "position": ["NONE", "Mixto"], "skillfull_hand": ["NONE"]}
        self.client.post(reverse("create_player"), data)
        eva = Player.objects.get(name__iexact="Eva")
        self.assertEqual((eva.position, eva.skillfull_hand), ("Mixto", "NONE"))

    def test_rivals_travel_with_photo_and_place_for_the_picker(self):
        page = self.client.get(reverse("create_match"))
        self.assertContains(page, 'data-location="X"')
        self.assertContains(page, "data-rival-picker")
        self.assertContains(page, "?volver=enfrentamiento")


class FormScriptTests(SimpleTestCase):
    """Reglas de los scripts comunes que no se ven en el HTML."""

    def test_browser_bubble_is_replaced_by_the_message_under_the_field(self):
        js = (Path(settings.BASE_DIR) / "static" / "js" / "form-errors.js").read_text(encoding="utf-8")
        self.assertIn("addEventListener('invalid'", js)
        self.assertIn("event.preventDefault()", js)
        self.assertIn("[data-wizard]", js)
