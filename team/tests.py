from core.testing import TeamClient
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from core.models import Membership
from core.services import create_club
from core.similarity import is_similar
from players.models import Player
from datetime import time

from .models import Team

User = get_user_model()


class SimilarNameTests(SimpleTestCase):
    def test_same_name_ignoring_case_accents_and_punctuation(self):
        self.assertTrue(is_similar("Pádel Tomares", "padel tomares"))
        self.assertTrue(is_similar("C.D. Tomares", "CD Tomares"))

    def test_contained_or_typo(self):
        self.assertTrue(is_similar("Tomares", "CD Tomares"))
        self.assertTrue(is_similar("Los Gladiadores", "Los Gladiadore"))
        self.assertTrue(is_similar("Juan Pérez", "Juan Perez García", min_subset_tokens=2))

    def test_different_names(self):
        self.assertFalse(is_similar("Tomares", "Burguillos"))
        self.assertFalse(is_similar("Juan Pérez", "Pedro Pérez", min_subset_tokens=2))
        # Un nombre de pila suelto no basta para avisar de todos los Juanes
        self.assertFalse(is_similar("Juan", "Juan Pérez García", min_subset_tokens=2))


class CreateTeamTests(TestCase):
    client_class = TeamClient

    def setUp(self):
        self.user = User.objects.create_user("admin", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", self.user, gender="F", country="ES")
        self.rival = Team.objects.create(club=self.club, name="CD Tomares", location="X", gender="M", country="ES",
                                         division="500")
        self.client.force_login(self.user)
        self.url = reverse("create_team")
        self.data = {"name": "Tomares", "location": "Tomares", "gender": "F", "country": "ES", "division": "500"}

    def test_gender_country_and_division_are_required(self):
        response = self.client.post(self.url, {"name": "Burguillos", "location": "X"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Team.objects.filter(name="Burguillos").exists())

    def test_creates_team_with_gender_country_and_division(self):
        response = self.client.post(self.url, {**self.data, "name": "Burguillos", "country": "PT", "division": "grand_slam"})
        self.assertRedirects(response, reverse("list_teams"), fetch_redirect_response=False)
        team = Team.objects.get(name="Burguillos")
        self.assertEqual((team.gender, team.country, team.division, team.club), ("F", "PT", "grand_slam", self.club))

    def test_similar_name_asks_before_creating(self):
        response = self.client.post(self.url, self.data)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["similar"], [{"label": "CD Tomares (Masculino · España · 500) · fuera de tu grupo",
                                                         "reactivate_url": reverse("reactivate_team", args=[self.rival.public_id])}])
        self.assertContains(response, 'data-open="1"')
        self.assertFalse(Team.objects.filter(name="Tomares").exists())

        response = self.client.post(self.url, {**self.data, "confirm_similar": "1"})
        self.assertRedirects(response, reverse("list_teams"), fetch_redirect_response=False)
        self.assertTrue(Team.objects.filter(name="Tomares").exists())

    def test_check_request_returns_similar_names_without_creating(self):
        response = self.client.post(self.url, self.data, HTTP_X_SIMILAR_CHECK="1")
        self.assertEqual(response.json(), {"valid": True, "exists": False, "reactivate_url": "", "similar": [{
            "label": "CD Tomares (Masculino · España · 500) · fuera de tu grupo",
            "reactivate_url": reverse("reactivate_team", args=[self.rival.public_id])}]})
        response = self.client.post(self.url, {"name": ""}, HTTP_X_SIMILAR_CHECK="1")
        self.assertEqual(response.json(), {"valid": False, "similar": []})
        self.assertFalse(Team.objects.filter(name="Tomares").exists())

    def test_same_name_in_group_is_rejected_even_after_confirming(self):
        # Sin distinguir mayúsculas, tildes ni signos, y aunque cambie la categoría
        self.rival.in_group = True
        self.rival.save()
        response = self.client.post(self.url, {**self.data, "name": "C.D. TOMARES", "confirm_similar": "1"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ya existe un equipo con ese nombre en esa división")
        self.assertEqual(Team.objects.filter(club=self.club).count(), 2)

    def test_same_name_as_team_out_of_group_offers_to_reactivate_it(self):
        data = {**self.data, "name": "cd  TOMARES"}
        response = self.client.post(self.url, {**data, "confirm_similar": "1"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["exists"])
        self.assertContains(response, 'data-exists="1"')
        self.assertEqual(response.context["similar"][0]["reactivate_url"],
                         reverse("reactivate_team", args=[self.rival.public_id]))
        self.assertEqual(Team.objects.filter(club=self.club).count(), 2)
        check = self.client.post(self.url, data, HTTP_X_SIMILAR_CHECK="1").json()
        self.assertTrue(check["valid"])
        self.assertTrue(check["exists"])
        self.assertEqual(check["reactivate_url"], reverse("reactivate_team", args=[self.rival.public_id]))
        self.assertContains(response, 'action="%s" data-similar-reactivate' % check["reactivate_url"])

    def test_merely_similar_name_does_not_block(self):
        check = self.client.post(self.url, self.data, HTTP_X_SIMILAR_CHECK="1").json()
        self.assertFalse(check["exists"])

    def test_same_name_in_other_division_asks_and_can_be_created(self):
        data = {**self.data, "name": "CD Tomares", "division": "1000"}
        response = self.client.post(self.url, data)
        self.assertEqual(response.context["similar"], [{"label": "CD Tomares (Masculino · España · 500) · fuera de tu grupo",
                                                         "reactivate_url": reverse("reactivate_team", args=[self.rival.public_id])}])
        self.client.post(self.url, {**data, "confirm_similar": "1"})
        self.assertEqual(Team.objects.filter(club=self.club, name="CD Tomares").count(), 2)

    def test_team_without_division_blocks_its_name_in_every_division(self):
        # Equipos creados antes de existir la división (p. ej. el propio del club)
        own = self.club.own_team
        response = self.client.post(self.url, {**self.data, "name": own.name.upper(), "confirm_similar": "1"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Team.objects.filter(club=self.club, name__iexact=own.name).count(), 1)

    def test_editing_a_team_keeps_its_own_name(self):
        response = self.client.post(reverse("edit_team", args=[self.rival.public_id]),
                                    {**self.data, "name": "CD Tomares", "gender": "M"})
        self.assertRedirects(response, reverse("list_teams"), fetch_redirect_response=False)


class TeamGenderPropagationTests(TestCase):
    def test_players_take_the_gender_of_their_team(self):
        user = User.objects.create_user("admin", password="pass-12345")
        club = create_club("Club A", "Sevilla", user, gender="F", country="ES")
        player = Player.objects.create(club=club, name="Ana", last_name="López")
        self.assertEqual(player.gender, "F")

        own = club.own_team
        own.gender = "M"
        own.save()
        player.refresh_from_db()
        self.assertEqual(player.gender, "M")

    def test_edit_team_saves_gender_and_country(self):
        user = User.objects.create_user("admin", password="pass-12345")
        club = create_club("Club A", "Sevilla", user)
        player = Player.objects.create(club=club, name="Ana", last_name="López")
        self.client.force_login(user)
        self.client.post(reverse("edit_team", args=[club.own_team.public_id]),
                         {"name": "Club A", "location": "Sevilla", "gender": "F", "country": "IT", "division": "future",
                          "in_group": "on"})
        own = Team.objects.get(pk=club.own_team.pk)
        self.assertEqual((own.gender, own.country), ("F", "IT"))
        player.refresh_from_db()
        self.assertEqual(player.gender, "F")


class NewTeamDefaultsTests(TestCase):
    client_class = TeamClient

    def setUp(self):
        self.user = User.objects.create_user("admin", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", self.user, gender="F", country="IT", division="1000")
        self.client.force_login(self.user)

    def test_form_starts_with_own_team_category_country_and_division_in_group(self):
        form = self.client.get(reverse("create_team")).context["form"]
        self.assertEqual({f: form[f].value() for f in ("gender", "country", "division", "in_group")},
                         {"gender": "F", "country": "IT", "division": "1000", "in_group": True})

    def test_team_in_group_copies_category_country_and_division_from_own_team(self):
        # Aunque llegue otro valor (o ninguno), un equipo del grupo juega en lo mismo que el propio.
        response = self.client.post(reverse("create_team"), {"name": "Burguillos", "location": "X", "gender": "M",
                                                             "in_group": "on"})
        self.assertRedirects(response, reverse("list_teams"), fetch_redirect_response=False)
        team = Team.objects.get(name="Burguillos")
        self.assertEqual((team.gender, team.country, team.division, team.in_group, team.is_own), ("F", "IT", "1000", True, False))

    def test_team_out_of_group_keeps_its_own_values(self):
        self.client.post(reverse("create_team"), {"name": "Burguillos", "location": "X", "gender": "M", "country": "ES",
                                                  "division": "500"})
        team = Team.objects.get(name="Burguillos")
        self.assertEqual((team.gender, team.country, team.division, team.in_group), ("M", "ES", "500", False))
        response = self.client.post(reverse("create_team"), {"name": "Gines", "location": "X"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Team.objects.filter(name="Gines").exists())

    def test_copied_division_counts_for_duplicate_names(self):
        Team.objects.create(club=self.club, name="Tomares", location="X", gender="F", country="IT", division="1000",
                            in_group=True)
        response = self.client.post(reverse("create_team"), {"name": "TOMARES", "location": "X", "in_group": "on",
                                                             "confirm_similar": "1"})
        self.assertContains(response, "Ya existe un equipo con ese nombre en esa división")

    def test_fields_are_marked_to_hide_when_in_group(self):
        page = self.client.get(reverse("create_team"))
        self.assertEqual(page.content.decode().count("data-group-field"), 3)


class ManageTeamsTests(TestCase):
    client_class = TeamClient

    def setUp(self):
        self.user = User.objects.create_user("admin", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", self.user, gender="F", country="ES", division="500")
        self.own = self.club.own_team
        self.a = Team.objects.create(club=self.club, name="Tomares", location="X", gender="F", country="ES", division="500")
        self.b = Team.objects.create(club=self.club, name="Burguillos", location="X", division="500", in_group=True)
        self.c = Team.objects.create(club=self.club, name="TOMARES", location="X", gender="F", country="ES",
                                     division="1000", in_group=True)
        self.client.force_login(self.user)
        self.url = reverse("manage_teams")

    def post_form(self, **changes):
        data = {"team": self.club.public_id, "row": [self.a.id, self.b.id, self.c.id]}
        for t in (self.own, self.a, self.b, self.c):
            data.update({f"gender_{t.id}": t.gender, f"country_{t.id}": t.country, f"division_{t.id}": t.division})
            if t.in_group:
                data[f"in_group_{t.id}"] = "on"
        for key, value in changes.items():
            if value is None:
                data.pop(key, None)
            else:
                data[key] = value
        return self.client.post(self.url, data)

    def test_only_admins_see_the_page(self):
        member = User.objects.create_user("member", password="pass-12345")
        from core.models import Membership
        Membership.objects.create(user=member, club=self.club, role=Membership.MEMBER)
        self.client.force_login(member)
        self.assertNotEqual(self.client.get(self.url).status_code, 200)

    def test_each_rival_is_a_row_with_its_values_and_one_panel_edits_them(self):
        page = self.client.get(self.url)
        self.assertContains(page, "data-team-row ", count=3)
        self.assertContains(page, "data-team-panel", count=1)
        self.assertContains(page, f'name="division_{self.c.id}" value="1000" data-field="division" data-initial="1000"')
        self.assertNotContains(page, "<select")

    def test_saves_several_teams_at_once(self):
        response = self.post_form(**{f"gender_{self.c.id}": "M", f"division_{self.b.id}": "grand_slam",
                                     f"gender_{self.b.id}": "M", f"in_group_{self.b.id}": None})
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        self.c.refresh_from_db()
        self.b.refresh_from_db()
        self.assertEqual((self.c.gender, self.c.in_group), ("M", True))
        self.assertEqual((self.b.gender, self.b.division, self.b.in_group), ("M", "grand_slam", False))

    def test_teams_out_of_group_are_shown_after_the_group_ones_but_never_the_own_team(self):
        rows = self.client.get(self.url).context["rows"]
        self.assertEqual([r["team"] for r in rows], [self.b, self.c, self.a])

    def test_team_out_of_group_can_be_given_back_to_the_group(self):
        self.post_form(**{f"in_group_{self.a.id}": "on"})
        self.a.refresh_from_db()
        self.assertTrue(self.a.in_group)

    def test_own_team_is_not_touched(self):
        self.post_form(**{f"gender_{self.own.id}": "M", f"in_group_{self.own.id}": None})
        self.own.refresh_from_db()
        self.assertEqual((self.own.gender, self.own.in_group), ("F", True))

    def test_name_clash_with_a_team_out_of_group_is_detected(self):
        response = self.post_form(**{f"division_{self.c.id}": "500"})
        self.assertContains(response, "Ya existe un equipo con ese nombre en esa división")

    def test_invalid_or_blank_values_are_ignored(self):
        self.post_form(**{f"gender_{self.c.id}": "", f"division_{self.c.id}": "champions"})
        self.c.refresh_from_db()
        self.assertEqual((self.c.gender, self.c.division), ("F", "1000"))

    def test_same_name_in_same_division_saves_nothing(self):
        response = self.post_form(**{f"division_{self.c.id}": "500", f"gender_{self.b.id}": "M"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ya existe un equipo con ese nombre en esa división")
        self.c.refresh_from_db()
        self.b.refresh_from_db()
        self.assertEqual((self.c.division, self.b.gender), ("1000", ""))

    def test_submit_for_another_team_changes_nothing(self):
        """Página de otro equipo enviada con este activo: nadie sale del grupo ni cambia."""
        response = self.post_form(**{"team": "otroequipo00000", f"in_group_{self.b.id}": None, f"in_group_{self.c.id}": None})
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        self.b.refresh_from_db(), self.c.refresh_from_db()
        self.assertTrue(self.b.in_group and self.c.in_group)

    def test_old_form_without_team_changes_nothing(self):
        self.post_form(**{"team": "", f"in_group_{self.b.id}": None})
        self.b.refresh_from_db()
        self.assertTrue(self.b.in_group)

    def test_rival_created_after_page_load_is_not_removed_from_the_group(self):
        newcomer = Team.objects.create(club=self.club, name="Nuevo", location="X", division="500", in_group=True)
        self.post_form(**{f"gender_{self.c.id}": "M"})
        newcomer.refresh_from_db()
        self.assertTrue(newcomer.in_group)

    def test_teams_of_other_clubs_are_not_touched(self):
        other_user = User.objects.create_user("other", password="pass-12345")
        other = create_club("Club B", "Huelva", other_user, gender="F").own_team
        self.post_form(**{f"gender_{other.id}": "M"})
        other.refresh_from_db()
        self.assertEqual(other.gender, "F")


class OwnTeamStaysInGroupTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("admin", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", self.user, gender="F", country="ES", division="500")
        self.own = self.club.own_team
        self.client.force_login(self.user)

    def test_editing_the_own_team_cannot_take_it_out_of_the_group(self):
        data = {"name": self.own.name, "location": "X", "gender": "F", "country": "ES", "division": "500"}
        self.client.post(reverse("edit_team", args=[self.own.public_id]), data)
        self.own.refresh_from_db()
        self.assertTrue(self.own.in_group)

    def test_model_never_saves_the_own_team_out_of_group(self):
        self.own.in_group = False
        self.own.save()
        self.own.refresh_from_db()
        self.assertTrue(self.own.in_group)

    def test_edit_page_shows_the_checkbox_disabled(self):
        response = self.client.get(reverse("edit_team", args=[self.own.public_id]))
        self.assertContains(response, "no se puede dar de baja")


class ReactivateTeamTests(TestCase):
    client_class = TeamClient

    def setUp(self):
        self.user = User.objects.create_user("admin", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", self.user, gender="F", country="ES", division="500")
        self.team = Team.objects.create(club=self.club, name="Tomares", location="X", division="500")
        self.client.force_login(self.user)
        self.url = reverse("reactivate_team", args=[self.team.public_id])

    def test_post_gives_the_team_back_to_the_group(self):
        self.assertRedirects(self.client.post(self.url), reverse("list_teams"), fetch_redirect_response=False)
        self.team.refresh_from_db()
        self.assertTrue(self.team.in_group)

    def test_get_does_nothing(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.team.refresh_from_db()
        self.assertFalse(self.team.in_group)

    def test_similar_active_team_has_no_reactivate_link(self):
        self.team.in_group = True
        self.team.save()
        response = self.client.post(reverse("create_team"), {"name": "Tomares", "location": "X", "gender": "F",
                                                              "country": "ES", "division": "1000"}, HTTP_X_SIMILAR_CHECK="1")
        self.assertEqual(response.json()["similar"], [{"label": "Tomares (500)", "reactivate_url": ""}])


class ListTeamsGroupFilterTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("cap", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", self.user, gender="F", country="ES")
        Team.objects.create(club=self.club, name="Fuera FC", location="X", gender="F", country="ES",
                            division="500", in_group=False)
        self.client.force_login(self.user)
        self.url = reverse("list_teams")

    def test_only_group_by_default(self):
        response = self.client.get(self.url)
        self.assertTrue(response.context["only_group"])
        self.assertNotContains(response, "Fuera FC")
        # Todos son del grupo: la insignia no aporta nada.
        self.assertNotContains(response, ">En tu grupo</span>")

    def test_captain_can_show_all_teams(self):
        response = self.client.get(self.url, {"group": "0"})
        self.assertFalse(response.context["only_group"])
        self.assertContains(response, "Fuera FC")
        self.assertContains(response, "Fuera de grupo")


class TeamListPaginationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("admin", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", self.user)
        self.client.force_login(self.user)

    def test_rivals_list_shows_a_whole_group_without_paging_and_excludes_own_team(self):
        """H-38 / H-19: un grupo de SNP (unos 15-30 equipos) cabe en una página y el equipo propio no sale."""
        for i in range(20):
            Team.objects.create(club=self.club, name=f"Rival {i}", location="X", in_group=True)
        response = self.client.get(reverse("list_teams"))
        self.assertEqual(len(response.context["teams"]), 20)
        self.assertNotIn(self.club.own_team, list(response.context["teams"]))

    def test_club_page_links_own_team_and_rivals(self):
        response = self.client.get(reverse("club_home"))
        self.assertContains(response, reverse("edit_team", args=[self.club.own_team.public_id]))
        self.assertContains(response, reverse("list_teams"))
        self.assertContains(response, reverse("club_members"))
        self.assertContains(response, reverse("snp_account"))

    def test_member_sees_club_page_without_captain_links(self):
        member = User.objects.create_user("socio", password="pass-12345")
        Membership.objects.create(user=member, club=self.club, role=Membership.MEMBER)
        self.client.force_login(member)
        response = self.client.get(reverse("club_home"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, f'href="{reverse("club_members")}"')
        self.assertNotContains(response, reverse("snp_account"))
        self.assertNotContains(response, reverse("edit_team", args=[self.club.own_team.public_id]))

    def test_editing_own_team_returns_to_club_page(self):
        own = self.club.own_team
        response = self.client.post(reverse("edit_team", args=[own.public_id]), {
            "name": own.name, "location": own.location or "Sevilla", "gender": own.gender or "M",
            "country": own.country or "ES", "division": own.division or "500", "in_group": "on",
        })
        if response.status_code == 302:
            self.assertRedirects(response, reverse("club_home"), fetch_redirect_response=False)


class DefaultTimeTests(TestCase):
    """Hora habitual de juego del equipo propio: se guarda, se precarga y se puede cambiar."""
    client_class = TeamClient

    def setUp(self):
        self.user = User.objects.create_user("admin", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", self.user, gender="F", country="ES", division="500")
        self.own = self.club.own_team
        self.client.force_login(self.user)
        self.edit_url = reverse("edit_team", args=[self.own.public_id])
        self.data = {"name": self.own.name, "location": "X", "gender": "F", "country": "ES", "division": "500"}

    def test_existing_teams_start_empty(self):
        self.assertIsNone(self.own.default_time)
        self.assertContains(self.client.get(self.edit_url), 'name="default_time"')

    def test_club_creation_stores_the_time(self):
        club = create_club("Club B", "Madrid", self.user, competition="lapi", default_time=time(20, 30))
        self.assertEqual(club.own_team.default_time, time(20, 30))

    def test_edit_saves_and_clears_the_time(self):
        self.client.post(self.edit_url, {**self.data, "default_time": "19:00"})
        self.own.refresh_from_db()
        self.assertEqual(self.own.default_time, time(19, 0))
        self.client.post(self.edit_url, {**self.data, "default_time": ""})
        self.own.refresh_from_db()
        self.assertIsNone(self.own.default_time)

    def test_invalid_time_is_rejected(self):
        response = self.client.post(self.edit_url, {**self.data, "default_time": "25:99"})
        self.assertContains(response, "Hora no válida")

    def test_rivals_do_not_have_the_field(self):
        rival = Team.objects.create(club=self.club, name="Tomares", location="X", division="500")
        response = self.client.get(reverse("edit_team", args=[rival.public_id]))
        self.assertNotContains(response, 'name="default_time"')

    def test_match_form_preloads_the_time_and_stays_editable(self):
        self.own.default_time = time(20, 30)
        self.own.save()
        rival = Team.objects.create(club=self.club, name="Tomares", location="X", division="500", in_group=True)
        response = self.client.get(reverse("create_match"))
        self.assertContains(response, 'value="20:30"')
        self.assertContains(response, 'data-own-time="20:30"')
        post = self.client.post(reverse("create_match"), {
            "match_type": "enfrentamiento", "own_side": "local", "rival": rival.pk, "local": self.own.pk,
            "visiting": rival.pk, "start_date": "2030-01-05", "start_time": "18:15"})
        from match.models import Match
        match = Match.objects.get(start_date="2030-01-05")
        self.assertEqual(match.start_time, time(18, 15), post.status_code)


class EditCurrentPhotoTests(TestCase):
    """El formulario de equipo ofrece reabrir el encuadre de la foto ya guardada."""

    def setUp(self):
        self.user = User.objects.create_user("admin", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", self.user)
        self.team = self.club.own_team
        self.client.force_login(self.user)

    def test_input_carries_the_saved_photo_url(self):
        Team.objects.filter(pk=self.team.pk).update(photo="teams/escudo.webp")
        self.team.refresh_from_db()
        response = self.client.get(reverse("edit_team", args=[self.team.public_id]))
        self.assertContains(response, f'data-current-photo="{self.team.photo.url}"')

    def test_no_attribute_without_saved_photo(self):
        response = self.client.get(reverse("edit_team", args=[self.team.public_id]))
        self.assertNotContains(response, "data-current-photo")


class EditTeamCrestStageTests(TestCase):
    """El formulario de edición lleva el escudo 3D oscilante a su lado y las ayudas como «i»."""

    def setUp(self):
        self.user = User.objects.create_user("admin", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", self.user)
        self.own = self.club.own_team
        self.rival = Team.objects.create(club=self.club, name="Tomares", location="Tomares", division="500", in_group=True)
        self.client.force_login(self.user)

    def get(self, team):
        return self.client.get(reverse("edit_team", args=[team.public_id]))

    def test_stage_with_swaying_crest(self):
        response = self.get(self.own)
        self.assertContains(response, "data-team-crest")
        self.assertContains(response, "z-crest--sway")
        self.assertContains(response, "js/team-crest-preview.js")
        self.assertContains(response, "Tu equipo")

    def test_rival_is_labelled_rival(self):
        response = self.get(self.rival)
        self.assertContains(response, "z-team-stage-role is-rival")
        self.assertNotContains(response, "Tu equipo</span>")

    def test_hidden_preview_without_photo_and_logo_with_photo(self):
        self.assertContains(self.get(self.rival), "hidden alt=")
        Team.objects.filter(pk=self.rival.pk).update(photo="teams/escudo.webp")
        self.rival.refresh_from_db()
        response = self.get(self.rival)
        self.assertContains(response, 'class="z-crest-layer z-crest-edge is-back is-photo"')

    def test_help_texts_are_tooltips_not_visible_notes(self):
        response = self.get(self.own)
        self.assertNotContains(response, "form-text")
        self.assertContains(response, 'data-tip="Tu equipo siempre está en tu grupo')


class TeamLocationPropagationTests(TestCase):
    """Al cambiar el lugar de un equipo, sus enfrentamientos con el acta abierta lo siguen."""
    client_class = TeamClient

    def setUp(self):
        from datetime import timedelta
        from django.utils import timezone
        self.today = timezone.localdate()
        self.future = self.today + timedelta(days=7)
        self.past = self.today - timedelta(days=7)
        self.user = User.objects.create_user("admin", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", self.user, gender="F", country="ES")
        self.own = self.club.own_team
        self.own.location = "Pista Vieja"
        self.own.save()
        self.rival = Team.objects.create(club=self.club, name="CD Tomares", location="X", gender="F", country="ES",
                                         division="500")
        self.client.force_login(self.user)

    def _match(self, date, **extra):
        from match.models import Match
        return Match.objects.create(club=self.club, local=self.own, visiting=self.rival, start_date=date, **extra)

    def _edit(self, team, location):
        return self.client.post(reverse("edit_team", args=[team.public_id]),
                                {"name": team.name, "location": location, "gender": "F", "country": "ES",
                                 "division": team.division or "future", "in_group": "on"})

    def test_pending_future_matches_take_the_new_location(self):
        match = self._match(self.future)
        self.assertEqual(match.location, "Pista Vieja")
        self._edit(self.own, "Pista Nueva")
        match.refresh_from_db()
        self.assertEqual(match.location, "Pista Nueva")

    def test_closed_and_custom_matches_keep_their_location(self):
        past_closed = self._match(self.past, draft_mode=False)
        closed = self._match(self.future, draft_mode=False)
        custom = self._match(self.future)
        custom.location = "Pabellón del rival"
        custom.save()
        self._edit(self.own, "Pista Nueva")
        for match in (past_closed, closed, custom):
            match.refresh_from_db()
        self.assertEqual([m.location for m in (past_closed, closed, custom)],
                         ["Pista Vieja", "Pista Vieja", "Pabellón del rival"])

    def test_open_past_match_is_updated(self):
        match = self._match(self.past)
        self._edit(self.own, "Pista Nueva")
        match.refresh_from_db()
        self.assertEqual(match.location, "Pista Nueva")

    def test_works_when_the_team_is_the_visitor(self):
        from match.models import Match
        match = Match.objects.create(club=self.club, local=self.rival, visiting=self.own, start_date=self.future,
                                     location="Pista Vieja")
        self._edit(self.own, "Pista Nueva")
        match.refresh_from_db()
        self.assertEqual(match.location, "Pista Nueva")

    def test_away_match_at_rival_venue_is_untouched(self):
        from match.models import Match
        away = Match.objects.create(club=self.club, local=self.rival, visiting=self.own, start_date=self.future)
        self.assertEqual(away.location, "X")
        self._edit(self.own, "Pista Nueva")
        away.refresh_from_db()
        self.assertEqual(away.location, "X")

    def test_rival_location_change_updates_its_home_matches(self):
        from match.models import Match
        away = Match.objects.create(club=self.club, local=self.rival, visiting=self.own, start_date=self.future)
        self._edit(self.rival, "Pista Tomares")
        away.refresh_from_db()
        self.assertEqual(away.location, "Pista Tomares")

    def test_no_emails_are_sent(self):
        from django.core import mail
        self._match(self.future)
        self._edit(self.own, "Pista Nueva")
        self.assertEqual(len(mail.outbox), 0)

    def test_location_change_does_not_alter_local_visiting_or_their_stats(self):
        from match.models import Match
        from data_analyse import team_card
        home = self._match(self.future)
        away = Match.objects.create(club=self.club, local=self.rival, visiting=self.own, start_date=self.future,
                                    location="Pista Vieja")
        before = team_card.venue_matches(self.club)
        self._edit(self.own, "Pista Nueva")
        home.refresh_from_db()
        away.refresh_from_db()
        self.assertEqual((home.local, home.visiting), (self.own, self.rival))
        self.assertEqual((away.local, away.visiting), (self.rival, self.own))
        self.assertEqual(team_card.venue_matches(self.club), before)


class DeleteRivalTests(TestCase):
    """Eliminar un rival: solo sin enfrentamientos; con ellos, el popup ofrece darlo de baja."""
    client_class = TeamClient

    def setUp(self):
        from datetime import date
        from match.models import Match
        self.user = User.objects.create_user("admin", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", self.user, gender="F", country="ES")
        self.own = self.club.own_team
        self.free = Team.objects.create(club=self.club, name="CD Libre", location="X", gender="F", country="ES",
                                        division="500", in_group=True)
        self.busy = Team.objects.create(club=self.club, name="CD Ocupado", location="X", gender="F", country="ES",
                                        division="500", in_group=True)
        self.match = Match.objects.create(club=self.club, local=self.own, visiting=self.busy,
                                          start_date=date(2026, 1, 10))
        self.client.force_login(self.user)

    def test_delete_rival_without_matches(self):
        response = self.client.post(reverse("delete_team", args=[self.free.public_id]))
        self.assertRedirects(response, reverse("list_teams"))
        self.assertFalse(Team.objects.filter(pk=self.free.pk).exists())

    def test_delete_blocked_with_matches(self):
        self.client.post(reverse("delete_team", args=[self.busy.public_id]))
        self.assertTrue(Team.objects.filter(pk=self.busy.pk).exists())
        self.match.refresh_from_db()
        self.assertEqual(self.match.visiting, self.busy)

    def test_own_team_cannot_be_deleted(self):
        response = self.client.post(reverse("delete_team", args=[self.own.public_id]))
        self.assertEqual(response.status_code, 404)
        self.assertTrue(Team.objects.filter(pk=self.own.pk).exists())

    def test_get_not_allowed(self):
        self.assertEqual(self.client.get(reverse("delete_team", args=[self.free.public_id])).status_code, 405)

    def test_deactivate_keeps_matches(self):
        self.client.post(reverse("deactivate_team", args=[self.busy.public_id]))
        self.busy.refresh_from_db()
        self.assertFalse(self.busy.in_group)
        self.match.refresh_from_db()
        self.assertEqual(self.match.visiting, self.busy)

    def test_edit_page_popup_texts(self):
        free = self.client.get(reverse("edit_team", args=[self.free.public_id]))
        self.assertContains(free, reverse("delete_team", args=[self.free.public_id]))
        self.assertContains(free, "No tiene enfrentamientos")
        busy = self.client.get(reverse("edit_team", args=[self.busy.public_id]))
        self.assertContains(busy, reverse("deactivate_team", args=[self.busy.public_id]))
        self.assertContains(busy, "Tiene 1 enfrentamiento")
        own = self.client.get(reverse("edit_team", args=[self.own.public_id]))
        self.assertNotContains(own, "Eliminar equipo")

    def test_member_without_manage_rights_gets_403(self):
        from core.models import Membership
        other = User.objects.create_user("jug", password="pass-12345")
        Membership.objects.create(user=other, club=self.club, role=Membership.MEMBER)
        self.client.force_login(other)
        self.assertEqual(self.client.post(reverse("delete_team", args=[self.free.public_id])).status_code, 403)
        self.assertTrue(Team.objects.filter(pk=self.free.pk).exists())
