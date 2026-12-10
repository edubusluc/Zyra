"""Fase 5 de la auditoría de estadísticas: la tabla de plantilla de Equipo y de la entrada de Jugadores."""
import datetime
from unittest import mock

from django.http import QueryDict
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from data_analyse import pairs as pair_stats
from data_analyse import records, roster_table
from data_analyse.tests_extra import ClubDataMixin
from players.models import Player, SnpScoreHistory


class RosterOptionsTests(SimpleTestCase):
    def test_defaults_and_invalid_values(self):
        self.assertEqual(roster_table.parse_options(QueryDict(""), True), ("todos", "pct"))
        bad = QueryDict("lado=raro&orden=zzz")
        self.assertEqual(roster_table.parse_options(bad, True), ("todos", "pct"))
        self.assertEqual(roster_table.parse_options(QueryDict("lado=local&orden=signup"), True), ("local", "signup"))

    def test_points_sort_needs_snp(self):
        self.assertEqual(roster_table.parse_options(QueryDict("orden=snp"), True)[1], "snp")
        self.assertEqual(roster_table.parse_options(QueryDict("orden=snp"), False)[1], "pct")


class RosterRowsTests(ClubDataMixin, TestCase):
    """A y B ganan 2 de 2 (uno en casa y otro fuera); C gana 1 de 2 y D, 1 de 2; E no juega."""

    def _rows(self, **options):
        squad = list(Player.objects.filter(club=self.club, in_team=True))
        log = pair_stats.club_game_log(self.club)
        signup = roster_table.signup_by_player(self.club, squad)
        return {r["player"].name: r for r in roster_table.roster_rows(squad, log, signup, **options)}

    def test_balance_percentage_and_signup(self):
        rows = self._rows()
        self.assertEqual((rows["A"]["played"], rows["A"]["wins"], rows["A"]["losses"], rows["A"]["pct"]), (2, 2, 0, 100))
        self.assertEqual((rows["C"]["played"], rows["C"]["pct"]), (2, 50))
        self.assertEqual((rows["E"]["played"], rows["E"]["pct"]), (0, None))
        # Los cinco se apuntaron a las dos convocatorias cerradas.
        self.assertEqual((rows["E"]["signed"], rows["E"]["calls"], rows["E"]["signup"]), (2, 2, 100))

    def test_side_counts_only_that_side(self):
        local = self._rows(side="local")
        self.assertEqual((local["A"]["played"], local["A"]["pct"]), (1, 100))
        self.assertEqual((local["C"]["played"], local["C"]["wins"]), (1, 0))
        away = self._rows(side="visitante")
        self.assertEqual((away["C"]["played"], away["C"]["wins"]), (1, 1))

    def test_matches_in_log_is_the_total_for_the_played_percentage(self):
        """Total de enfrentamientos con partidos jugados, con el mismo criterio de lado que las filas."""
        log = pair_stats.club_game_log(self.club)
        self.assertEqual(roster_table.matches_in_log(log), 2)
        self.assertEqual(roster_table.matches_in_log(log, "local"), 1)
        self.assertEqual(roster_table.matches_in_log(log, "visitante"), 1)
        self.assertEqual(roster_table.matches_in_log([]), 0)

    def test_below_the_minimum_goes_after_in_the_pct_order(self):
        """Con el mínimo en 2, A-D (2 partidos) encabezan y E (0) va detrás; con el de verdad (3) nadie llega."""
        squad = list(Player.objects.filter(club=self.club, in_team=True))
        log = pair_stats.club_game_log(self.club)
        signup = roster_table.signup_by_player(self.club, squad)
        self.assertEqual(roster_table.MIN_RANKED_GAMES, 3)
        self.assertFalse(any(r["enough"] for r in roster_table.roster_rows(squad, log, signup)))
        with mock.patch.object(roster_table, "MIN_RANKED_GAMES", 2):
            rows = roster_table.roster_rows(squad, log, signup)
        self.assertEqual({r["player"].name for r in rows if r["enough"]}, {"A", "B", "C", "D"})
        self.assertEqual(rows[-1]["player"].name, "E")

    def test_no_minimum_everyone_who_played_counts_and_the_rest_go_last(self):
        squad = list(Player.objects.filter(club=self.club, in_team=True))
        log = pair_stats.club_game_log(self.club)
        signup = roster_table.signup_by_player(self.club, squad)
        rows = roster_table.roster_rows(squad, log, signup)
        self.assertEqual([r["player"].name for r in rows][-1], "E")  # no ha jugado
        self.assertTrue(all(r["enough"] == (r["played"] >= roster_table.MIN_RANKED_GAMES) for r in rows))
        self.assertFalse(rows[-1]["enough"])
        self.assertEqual(rows[0]["pct"], 100)
        names = [r["player"].name for r in roster_table.roster_rows(squad, log, signup, sort="name")]
        self.assertEqual(names, sorted(names))

    def test_signup_ignores_calls_before_joining(self):
        late = Player.objects.get(club=self.club, name="E")
        late.joined_season = "2099-2100"
        late.save()
        squad = list(Player.objects.filter(club=self.club, in_team=True))
        self.assertEqual(roster_table.signup_by_player(self.club, squad)[late.id], {"signed": 0, "total": 0, "pct": None})


class RosterPagesTests(ClubDataMixin, TestCase):
    def test_team_page_has_the_table_instead_of_top_5(self):
        page = self.client.get(reverse("team_statistics"), {"season": "all", "match_type": "todos"})
        self.assertContains(page, 'id="sec-plantilla"')
        self.assertNotContains(page, "Top 5")
        self.assertNotContains(page, "Mejores jugadores como local")
        roster = page.context["roster"]
        self.assertEqual((roster["side"], roster["sort"]), ("todos", "pct"))
        self.assertEqual([s[0] for s in roster["sides"]], ["todos", "local", "visitante"])
        # Cada opción conserva los demás filtros y vuelve a la tabla.
        local_url = roster["sides"][1][2]
        self.assertIn("lado=local", local_url)
        self.assertIn("season=all", local_url)
        self.assertTrue(local_url.endswith("#sec-plantilla"))
        self.assertContains(page, "Se apunta")

    def test_options_are_read_from_the_query(self):
        page = self.client.get(reverse("team_statistics"), {"lado": "local", "orden": "played",
                                                           "season": "all", "match_type": "todos"})
        roster = page.context["roster"]
        self.assertEqual((roster["side"], roster["sort"]), ("local", "played"))
        self.assertTrue(all(r["enough"] == (r["played"] >= roster_table.MIN_RANKED_GAMES) for r in roster["rows"]))

    def test_rows_link_to_the_player_sheet_without_table_params(self):
        page = self.client.get(reverse("team_statistics"), {"lado": "local", "season": "all", "match_type": "todos"})
        url = page.context["roster"]["rows"][0]["url"]
        self.assertTrue(url.startswith(reverse("player_statistics")))
        self.assertIn("player=", url)
        self.assertNotIn("lado=", url)

    def test_snp_block_is_gone_and_its_summary_sits_over_the_table(self):
        page = self.client.get(reverse("team_statistics"))
        self.assertNotContains(page, "snp-title")
        self.assertNotContains(page, "chartSnpTeam")
        self.assertTrue(page.context["roster"]["has_snp"])
        self.assertContains(page, "orden=snp")
        # La media del equipo y la fecha de actualización (si hay puntos) van en una línea sobre la tabla.
        self.assertContains(page, "Media del equipo:")
        self.assertIsNotNone(page.context["roster"]["snp"]["average"])

    def test_charts_live_under_profundizar_folded(self):
        page = self.client.get(reverse("team_statistics"))
        self.assertContains(page, "Profundizar")
        self.assertContains(page, 'class="st-fold"')
        self.assertNotContains(page, 'open class="st-fold"')

    def test_records_are_the_five_of_the_design(self):
        page = self.client.get(reverse("team_statistics"), {"season": "all", "match_type": "todos"})
        self.assertContains(page, "Mayor victoria")
        self.assertContains(page, "Pareja con más victorias")
        for gone in ("Partidos ganados seguidos", "Más victorias", "Más partidos jugados"):
            self.assertNotContains(page, gone)

    def test_players_entry_is_the_roster_table(self):
        page = self.client.get(reverse("player_statistics"), {"season": "all", "match_type": "todos"})
        self.assertContains(page, 'id="sec-plantilla"')
        self.assertNotContains(page, "st-player-grid")
        self.assertNotContains(page, "Pulsa en un jugador")
        self.assertEqual(len(page.context["roster"]["rows"]), Player.objects.filter(club=self.club, in_team=True).count())


class RosterSideAndMinimumTests(ClubDataMixin, TestCase):
    def test_there_is_no_minimum_selector(self):
        page = self.client.get(reverse("team_statistics"), {"season": "all", "match_type": "todos"})
        rows = page.context["roster"]["rows"]
        self.assertTrue(all(r["enough"] == (r["played"] >= roster_table.MIN_RANKED_GAMES) for r in rows))
        self.assertNotContains(page, "minimo=")
        self.assertNotContains(page, "Mínimo")

    def test_signup_follows_the_side_filter(self):
        squad = list(Player.objects.filter(club=self.club, in_team=True))
        everything = roster_table.signup_by_player(self.club, squad)
        local = roster_table.signup_by_player(self.club, squad, side="local")
        away = roster_table.signup_by_player(self.club, squad, side="visitante")
        # Hay una convocatoria como local (10/10) y otra como visitante (01/11).
        self.assertEqual((everything[self.a.id]["total"], local[self.a.id]["total"], away[self.a.id]["total"]), (2, 1, 1))
        self.assertEqual(local[self.a.id], {"signed": 1, "total": 1, "pct": 100})

    def test_page_passes_the_side_to_the_signup_column(self):
        page = self.client.get(reverse("team_statistics"), {"lado": "local", "season": "all", "match_type": "todos"})
        row = next(r for r in page.context["roster"]["rows"] if r["player"] == self.a)
        self.assertEqual(row["calls"], 1)


@mock.patch("data_analyse.records.current_season", new=lambda: "2025-2026")  # los datos de prueba son de esa temporada
class SnpEvolutionTests(ClubDataMixin, TestCase):
    """«Evolución»: mini gráfico de cada jugador y puestos que sube o baja en el ranking SNP."""

    def test_rank_movement_between_the_last_two_updates(self):
        season = "2025-2026"
        for pid, first, second in ((self.a, 40, 20), (self.b, 30, 35), (self.c, 20, 50)):
            for day, score in ((1, first), (8, second)):
                SnpScoreHistory.objects.create(player=pid, season=season, date=datetime.date(2025, 10, day), score=score)
        rows = {r["player"]: r for r in records.snp_ranking(self.club, season)["rows"]}
        # Antes: A, B, C. Ahora: C, B, A.
        self.assertEqual((rows[self.c]["rank_delta"], rows[self.b]["rank_delta"], rows[self.a]["rank_delta"]), (2, 0, -2))
        self.assertEqual(rows[self.a]["delta"], -20)
        self.assertIsNone(rows[self.e]["rank_delta"])  # sin histórico

    def test_table_shows_the_trend_column_only_for_snp(self):
        SnpScoreHistory.objects.create(player=self.a, season="2025-2026", date=datetime.date(2025, 10, 1), score=40)
        SnpScoreHistory.objects.create(player=self.a, season="2025-2026", date=datetime.date(2025, 10, 8), score=45)
        page = self.client.get(reverse("team_statistics"), {"season": "2025-2026", "match_type": "todos"})
        self.assertContains(page, "st-roster-evo")
        self.assertNotContains(page, "<polyline")
        self.assertContains(page, "▲ +5")

    def test_unchanged_last_update_keeps_the_last_real_change(self):
        season = "2025-2026"
        for pid, scores in ((self.a, (40, 45, 45)), (self.b, (30, 30, 30))):
            for day, score in zip((1, 8, 15), scores):
                SnpScoreHistory.objects.create(player=pid, season=season, date=datetime.date(2025, 10, day), score=score)
        rows = {r["player"]: r for r in records.snp_ranking(self.club, season)["rows"]}
        self.assertEqual((rows[self.a]["delta"], rows[self.b]["delta"]), (5, 0))
        self.assertIsNone(rows[self.e]["delta"])
        page = self.client.get(reverse("team_statistics"), {"season": season, "match_type": "todos"})
        self.assertContains(page, "▲ +5")

    def test_nothing_ever_changed_shows_equal(self):
        season = "2025-2026"
        for day in (1, 8):
            SnpScoreHistory.objects.create(player=self.a, season=season, date=datetime.date(2025, 10, day), score=40)
        rows = {r["player"]: r for r in records.snp_ranking(self.club, season)["rows"]}
        self.assertEqual(rows[self.a]["delta"], 0)


class RosterPaginationTests(ClubDataMixin, TestCase):
    """La tabla de plantilla se pagina de 15 en 15 con ``?pagina=`` y conserva lado y orden."""

    def setUp(self):
        super().setUp()
        for i in range(15):  # 5 de la plantilla base + 15 = 20 jugadores
            Player.objects.create(club=self.club, name="Extra%02d" % i, last_name="X", joined_season="2020-2021")
        self.client.login(username="admin", password="pass-12345")
        self.params = dict(season="2025-2026", match_type="todos", orden="name")

    def _roster(self, **extra):
        return self.client.get(reverse("team_statistics"), dict(self.params, **extra)).context["roster"]

    def test_first_page_has_fifteen_rows_and_next_link(self):
        roster = self._roster()
        self.assertEqual(len(roster["rows"]), 15)
        self.assertEqual((roster["pages"]["number"], roster["pages"]["total"], roster["pages"]["count"]), (1, 2, 20))
        self.assertIsNone(roster["pages"]["previous"])
        self.assertIn("pagina=2", roster["pages"]["next"])
        self.assertTrue(roster["pages"]["next"].endswith("#sec-plantilla"))
        self.assertIn("orden=name", roster["pages"]["next"])

    def test_second_page_has_the_rest_and_sheet_links_drop_the_page(self):
        roster = self._roster(pagina=2)
        self.assertEqual(len(roster["rows"]), 5)
        self.assertIsNone(roster["pages"]["next"])
        self.assertNotIn("pagina", roster["rows"][0]["url"])

    def test_invalid_or_out_of_range_page_falls_back(self):
        self.assertEqual(self._roster(pagina="x")["pages"]["number"], 1)
        self.assertEqual(self._roster(pagina=99)["pages"]["number"], 2)

    def test_changing_side_or_sort_goes_back_to_the_first_page(self):
        roster = self._roster(pagina=2)
        self.assertNotIn("pagina", roster["sides"][1][2])
        self.assertNotIn("pagina", roster["sort_urls"]["played"])

    def test_no_navigation_when_everything_fits(self):
        Player.objects.filter(club=self.club, name__startswith="Extra").delete()
        roster = self._roster()
        self.assertIsNone(roster["pages"])
        self.assertEqual(len(roster["rows"]), 5)


class RosterSummaryTests(ClubDataMixin, TestCase):
    def test_summary_counts_the_whole_squad_not_the_page(self):
        for i in range(20):
            Player.objects.create(club=self.club, name=f"Extra{i:02d}", last_name="Prueba", joined_season="2020-2021")
        page = self.client.get(reverse("team_statistics"), {"season": "all", "match_type": "todos"})
        self.assertContains(page, 'data-summary="25 jugadores"')
