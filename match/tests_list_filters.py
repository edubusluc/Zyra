"""Listado de enfrentamientos: «Filtrar | Ordenar», siguiente enfrentamiento y estado personal por rol."""
import datetime

from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from call.models import Availability, Call
from core.models import Membership
from match.models import Match
from match.tests_ux import UxBase
from players.models import Player

User = get_user_model()


class ListBase(UxBase):
    """Ayudas comunes de las pruebas del listado."""

    def at(self, days, **extra):
        """Enfrentamiento abierto a ``days`` días de hoy (en la temporada actual)."""
        match = self.match(date=timezone.localdate() + datetime.timedelta(days=days))
        for key, value in extra.items():
            setattr(match, key, value)
        match.save()
        return match

    def get(self, query="", **params):
        """Listado con los parámetros dados."""
        return self.client.get(reverse("list_match") + query, params)

    def as_player(self):
        """Entra como un socio con jugador enlazado y sin permisos de gestión."""
        member = User.objects.create_user("socio", password="pass-12345")
        Membership.objects.create(user=member, club=self.club, role=Membership.MEMBER)
        player = Player.objects.create(club=self.club, name="Jugador", last_name="Uno", user=member)
        self.client.force_login(member)
        return player



class ListFiltersTests(ListBase):
    """Barra con el botón de filtros, panel lateral con los valores por defecto y orden por fecha."""

    def test_filter_button_and_actions_share_one_bar_for_managers(self):
        self.at(5)
        html = self.get().content.decode()
        bar = html[html.index('class="z-ml-bar"'):html.index("<dialog")]
        self.assertIn("data-filters-open", bar)
        self.assertIn("Filtrar | Ordenar", bar)
        self.assertIn("Equipos rivales", bar)
        self.assertIn("Nuevo enfrentamiento", bar)

    def test_players_get_the_filter_button_but_no_actions(self):
        self.at(5)
        self.as_player()
        html = self.get().content.decode()
        self.assertContains(self.get(), "data-filters-open")
        self.assertNotIn("Equipos rivales", html)
        self.assertNotIn("Nuevo enfrentamiento", html)

    def test_defaults_are_current_season_all_teams_and_all_matches(self):
        self.at(5)
        response = self.get()
        self.assertEqual(response.context["filters_count"], 0)
        self.assertContains(response, "Todos los partidos")
        self.assertNotContains(response, "filtro activo")
        self.assertContains(response, 'role="dialog"', count=0)  # es un <dialog>, que ya es modal
        self.assertContains(response, '<dialog class="z-fdrawer"')

    def test_active_filters_are_counted_on_the_button(self):
        self.at(5)
        response = self.get(orden="recientes", estado="jugados")
        self.assertEqual(response.context["filters_count"], 2)
        self.assertContains(response, "2 filtros activos")

    def test_drawer_filter_options_are_links_that_keep_the_rest(self):
        self.at(5)
        html = self.get(estado="proximos").content.decode()
        self.assertIn('class="z-fchip is-active" href="/match/list_match?estado=proximos" aria-current="page">Próximos', html)
        self.assertIn("estado=proximos&amp;orden=recientes", html)

    def test_order_by_date_has_no_groups_and_status_filters_work(self):
        near, far = self.at(3), self.at(9)
        closed = self.at(-2, draft_mode=False)
        newest = self.get(orden="recientes").context
        self.assertEqual([g["key"] for g in newest["groups"]], ["all"])
        rows = [m.id for g in newest["groups"] for m in g["rows"]] + [m.id for m in newest["heroes"]]
        self.assertEqual(sorted(rows), sorted([near.id, far.id, closed.id]))
        self.assertEqual([m.id for m in self.get(orden="recientes").context["groups"][0]["rows"]][0], far.id)
        self.assertEqual([m.id for m in self.get(orden="antiguos").context["groups"][0]["rows"]][0], closed.id)
        played = self.get(estado="jugados").context
        self.assertEqual([m.id for g in played["groups"] for m in g["rows"]], [closed.id])
        upcoming = self.get(estado="proximos").context
        self.assertNotIn(closed.id, [m.id for g in upcoming["groups"] for m in g["rows"]])

    def test_unknown_order_or_status_is_ignored(self):
        self.at(5)
        context = self.get(orden="x", estado="y").context
        self.assertEqual((context["order"], context["status"], context["filters_count"]), ("", "", 0))

    def test_hero_is_the_nearest_upcoming_match_and_is_not_repeated_in_the_rows(self):
        near, far = self.at(3), self.at(9)
        context = self.get().context
        self.assertEqual(context["hero"].id, near.id)
        self.assertEqual([m.id for g in context["groups"] for m in g["rows"]], [far.id])
        self.assertContains(self.get(), 'class="z-ml-hero"')

    def test_two_matches_on_the_same_day_are_both_featured(self):
        first, second, later = self.at(3), self.at(3), self.at(9)
        context = self.get().context
        self.assertEqual({m.id for m in context["heroes"]}, {first.id, second.id})
        self.assertEqual([m.id for g in context["groups"] for m in g["rows"]], [later.id])
        self.assertContains(self.get(), 'class="z-ml-hero"', count=2)

    def test_one_overdue_match_is_a_red_strip_linking_straight_to_it(self):
        late = self.at(-5)
        response = self.get()
        self.assertEqual([m.id for m in response.context["pending"]], [late.id])
        self.assertEqual([m.id for g in response.context["groups"] for m in g["rows"]], [])
        self.assertContains(response, "1 enfrentamiento pendiente de acción")
        self.assertContains(response, 'class="z-ml-alert"')
        self.assertNotContains(response, 'id="match-pending"')

    def test_several_overdue_matches_open_the_left_panel(self):
        self.at(-5), self.at(-9), self.at(4)
        response = self.get()
        self.assertEqual(len(response.context["pending"]), 2)
        self.assertContains(response, "2 enfrentamientos pendientes de acción")
        self.assertContains(response, 'id="match-pending"')
        self.assertContains(response, 'data-filters-open="match-pending"')

    def test_players_have_no_pending_strip(self):
        self.at(-5)
        self.as_player()
        response = self.get()
        self.assertEqual(response.context["pending"], [])
        self.assertNotContains(response, "z-ml-alert")

    def test_every_season_is_its_own_option_without_a_search_box(self):
        for season in ("2020-2021", "2021-2022", "2022-2023", "2023-2024", "2024-2025"):
            self.at(-400, season=season, draft_mode=False)
        response = self.get()
        labels = [chip["label"] for chip in response.context["season_chips"]]
        for season in ("2020-2021", "2022-2023", "2024-2025"):
            self.assertIn(season, labels)
        self.assertEqual(response.context["season_search"], [])
        self.assertNotContains(response, 'id="season-search"')

    def test_no_hero_when_nothing_is_upcoming(self):
        self.at(-30, draft_mode=False)
        self.assertNotContains(self.get(), 'class="z-ml-hero"')

    def test_captain_hero_shows_the_track_and_player_hero_shows_only_his_status(self):
        self.at(4)
        hero = self.get().content.decode()
        hero = hero[hero.index('class="z-ml-hero"'):hero.index("</section>", hero.index('class="z-ml-hero"'))]
        self.assertIn("z-flow4", hero)
        self.assertNotIn("Tu estado", hero)
        self.as_player()
        hero = self.get().content.decode()
        hero = hero[hero.index('class="z-ml-hero"'):hero.index("</section>", hero.index('class="z-ml-hero"'))]
        self.assertNotIn("z-flow4", hero)
        self.assertIn("Tu estado", hero)
        self.assertIn("Aún sin convocatoria", hero)


class PersonalStatusTests(ListBase):
    """Lo que ve el jugador de sí mismo en cada enfrentamiento abierto (sin nombres ni cifras de los demás)."""

    def status_of(self, match):
        """Texto del estado personal de ``match`` en el listado del jugador."""
        for m in self.get().context["groups"]:
            for row in m["rows"]:
                if row.id == match.id:
                    return row.mine and row.mine["text"]
        hero = self.get().context["hero"]
        return hero.mine["text"] if hero and hero.id == match.id else None

    def test_status_follows_the_call_and_the_own_answer(self):
        first, second = self.at(3), self.at(10)
        player = self.as_player()
        self.assertEqual(self.status_of(first), "Aún sin convocatoria")
        Call.objects.create(match=first)
        self.assertEqual(self.status_of(first), "Pendiente de tu respuesta")
        Availability.objects.create(match=first, player=player, answer=Availability.YES)
        self.assertEqual(self.status_of(first), "Te has apuntado")
        Availability.objects.filter(match=first).update(answer=Availability.NO)
        self.assertEqual(self.status_of(first), "No puedes jugar")
        closed = Call.objects.get(match=first)
        closed.draft_mode = False
        closed.save()
        self.assertEqual(self.status_of(first), "No convocado")
        closed.players.add(player)
        self.assertEqual(self.status_of(first), "Estás convocado")
        self.assertEqual(self.status_of(second), "Aún sin convocatoria")

    def test_status_costs_a_fixed_number_of_queries(self):
        self.at(2)
        self.as_player()
        with CaptureQueriesContext(connection) as few:
            self.get()
        for days in range(3, 8):
            self.at(days)
        with CaptureQueriesContext(connection) as many:
            self.get()
        self.assertLessEqual(len(many), len(few) + 1)

    def test_captain_without_a_linked_player_has_no_personal_status(self):
        self.at(5)
        context = self.get().context
        self.assertIsNone(context["hero"].mine)
