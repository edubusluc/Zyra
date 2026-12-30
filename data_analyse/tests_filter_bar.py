"""Tests de la barra de filtros común en Estadísticas y Advertencias: contador, ámbito, «Borrar filtros» y búsqueda."""
import datetime

from django.urls import reverse

from core import spaces
from core.models import Membership
from core.services import create_club
from core.season_choice import SESSION_KEY as SEASON_KEY
from data_analyse.tests_rivals import RivalsBase
from data_analyse.views import STATS_TYPE_SESSION_KEY
from players.models import current_season

STATS_PAGES = ("team_statistics", "player_statistics", "pair_statistics", "rival_statistics")


class StatsFilterBarTests(RivalsBase):
    """Todas las pantallas de Estadísticas y Advertencias comparten la barra y sus reglas."""

    def setUp(self):
        super().setUp()
        self.match(self.norte, datetime.date.today(), 8, 4, games=[(1, True)])
        self.match(self.sur, datetime.date(2022, 10, 1), 4, 8, games=[(1, False)])

    def test_every_screen_uses_the_common_bar(self):
        for name in (*STATS_PAGES, "warnings_statistics"):
            page = self.client.get(reverse(name))
            self.assertTemplateUsed(page, "includes/filter_bar.html")
            self.assertContains(page, 'data-filters-open="stats-filters"', count=1)
            # Lleva gráficos: la página se recarga y el panel se reabre.
            self.assertContains(page, "data-filters-reload", count=1)

    def test_defaults_count_as_no_filter(self):
        for name in STATS_PAGES:
            page = self.client.get(reverse(name))
            self.assertEqual(page.context["filters_count"], 0, name)
            self.assertEqual(page.context["filter_scope"], [f"Temporada {current_season()}", "Competitivos"], name)
            self.assertNotContains(page, "Borrar filtros")

    def test_each_filter_counts_and_is_named(self):
        page = self.client.get(reverse("team_statistics"), {"season": "all", "match_type": "todos"})
        self.assertEqual(page.context["filters_count"], 2)
        self.assertContains(page, "Todas las temporadas · Todos los partidos")

    def test_clear_goes_back_to_defaults_and_keeps_the_player(self):
        page = self.client.get(reverse("player_statistics"),
                               {"player": self.a.public_id, "season": "all", "match_type": "amistoso"})
        self.assertIn(f"player={self.a.public_id}", page.context["clear_url"])
        cleared = self.client.get(page.context["clear_url"])
        self.assertEqual(cleared.context["filters_count"], 0)
        # Lo recordado en la sesión también vuelve a lo de siempre.
        self.assertEqual(self.client.session[SEASON_KEY], current_season())
        self.assertEqual(self.client.session[STATS_TYPE_SESSION_KEY], "competitivo")

    def test_warnings_has_its_own_button_and_only_season(self):
        page = self.client.get(reverse("warnings_statistics"), {"season": "all"})
        self.assertContains(page, "Ver advertencias")
        self.assertNotContains(page, "Ver estadísticas")
        self.assertEqual((page.context["filters_count"], page.context["filter_scope"]), (1, ["Todas las temporadas"]))

    def test_warnings_only_offers_managed_teams(self):
        other = create_club("Club L", "Sevilla", self.user, competition="lapi")
        page = self.client.get(reverse("warnings_statistics") + "?en=snp")
        self.assertContains(page, 'class="z-team-sw"')
        Membership.objects.filter(user=self.user, club=other).update(role=Membership.MEMBER)
        page = self.client.get(reverse("warnings_statistics") + f"?{spaces.SWITCH_PARAM}=snp")
        self.assertNotContains(page, 'class="z-team-sw"')

    def test_search_marks_the_parts_that_change(self):
        for name, prefix in (("rival_statistics", "rival"), ("pair_statistics", "pair")):
            page = self.client.get(reverse(name), {"q": "zzz"})
            self.assertContains(page, "data-live-search")
            for part in ("results", "clear", "status"):
                self.assertContains(page, f'id="{prefix}-{part}" data-live-part')
            # Sin JavaScript, el botón sigue.
            self.assertContains(page, '<noscript><button class="st-btn" type="submit">Buscar</button></noscript>', html=True)
