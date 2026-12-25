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
        self.assertIn('Filtrar<span class="z-ml-filter-order"> | Ordenar</span>', bar)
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
        self.assertNotContains(response, "Todos los partidos")  # sin tipo elegido, la barra no lo nombra
        self.assertNotContains(response, "filtro activo")
        self.assertContains(response, 'role="dialog"', count=0)  # es un <dialog>, que ya es modal
        self.assertContains(response, '<dialog class="z-fdrawer"')

    def test_pagination_keeps_order_and_status(self):
        for day in range(1, 14):
            self.at(day)
        extra = self.get(orden="antiguos", estado="proximos").context["page_extra"]
        self.assertIn("orden=antiguos", extra)
        self.assertIn("estado=proximos", extra)

    def test_search_text_is_never_used_as_a_template(self):
        self.assertContains(self.get(q="includes/pagination.html"), "Ningún enfrentamiento coincide con la búsqueda.")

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
        self.assertContains(response, "1 enfrentamiento vencido sin cerrar")
        self.assertContains(response, 'class="z-ml-alert"')
        self.assertNotContains(response, 'id="match-pending"')

    def test_several_overdue_matches_open_the_left_panel(self):
        self.at(-5), self.at(-9), self.at(4)
        response = self.get()
        self.assertEqual(len(response.context["pending"]), 2)
        self.assertContains(response, "2 enfrentamientos vencidos sin cerrar")
        self.assertContains(response, 'id="match-pending"')
        self.assertContains(response, 'data-filters-open="match-pending"')

    def test_strip_and_hero_have_a_short_text_for_mobile(self):
        self.at(-3)
        self.at(-2)
        self.at(3)
        page = self.get("?season=all")
        self.assertContains(page, "2 vencidos sin cerrar")
        self.assertContains(page, '<span class="z-only-narrow">Siguiente</span>', html=True)

    def test_overdue_count_is_the_same_as_in_home(self):
        """UI-09: lo vencido suma lo mismo en Inicio y en la franja, aunque no quepa en una página."""
        for days in range(1, 15):
            self.at(-days)
        self.at(4)
        response = self.get(season="all")
        self.assertEqual(response.context["pending_overdue"], 14)
        self.assertEqual(len(response.context["pending"]), 14)
        self.assertContains(response, "14 enfrentamientos vencidos sin cerrar")
        home = self.client.get(reverse("home"))
        self.assertEqual(home.context["pending_overdue"], 14)
        self.assertContains(home, "14 vencidos")

    def test_player_sees_past_open_matches_as_played_with_result_pending(self):
        """UI-08: «Próximos» del jugador empieza hoy y ningún estado es una tarea del capitán."""
        late, now, near, far = self.at(-5), self.at(0), self.at(3), self.at(9)
        closed = self.at(-8)
        Match.objects.filter(pk=closed.pk).update(draft_mode=False)
        self.as_player()
        response = self.get(season="all")
        groups = {m.id: m.group for m in response.context["matches"]}
        self.assertEqual(groups, {late.id: "played", now.id: "upcoming", near.id: "upcoming", far.id: "upcoming",
                                  closed.id: "played"})
        self.assertEqual([m.id for m in response.context["matches"]], [now.id, near.id, far.id, late.id, closed.id])
        self.assertContains(response, "Resultado pendiente", count=1)
        for captain_only in ("Por convocar", "Por alinear", "Acta por cerrar", "Vencido"):
            self.assertNotContains(response, captain_only)

    def test_player_status_filter_follows_the_same_split(self):
        late, near, far = self.at(-5), self.at(3), self.at(9)
        self.as_player()
        ids = lambda status: {m.id for m in self.get(estado=status, season="all").context["matches"]}
        self.assertEqual(ids("jugados"), {late.id})
        self.assertEqual(ids("proximos"), {near.id, far.id})

    def test_players_have_no_pending_strip(self):
        self.at(-5)
        self.as_player()
        response = self.get()
        self.assertEqual(response.context["pending"], [])
        self.assertNotContains(response, "z-ml-alert")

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

    def count_page_queries(self):
        """
        Consultas del listado sin contar las del registro de actividad del back-office: se escriben cada cierto
        tiempo, así que pueden caer en una petición y no en la siguiente según lo que lleve corriendo la suite.
        """
        with CaptureQueriesContext(connection) as queries:
            self.get()
        return sum("backoffice_" not in q["sql"] and "SAVEPOINT" not in q["sql"] for q in queries)

    def test_status_costs_a_fixed_number_of_queries(self):
        self.at(2)
        self.as_player()
        few = self.count_page_queries()
        for days in range(3, 8):
            self.at(days)
        self.assertLessEqual(self.count_page_queries(), few + 1)

    def test_captain_without_a_linked_player_has_no_personal_status(self):
        self.at(5)
        context = self.get().context
        self.assertIsNone(context["hero"].mine)
