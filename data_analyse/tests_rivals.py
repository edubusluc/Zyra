"""Tests del cara a cara por rival: balance, ficha, «Previa» y aislamiento entre clubes."""
import datetime
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.services import create_club
from data_analyse import rivals
from match.models import Game, Match
from players.models import Player
from team.models import Team

User = get_user_model()


class RivalsBase(TestCase):
    """Club con tres enfrentamientos contra «Norte» (G, G, P), uno contra «Sur» y un amistoso escrito a mano."""

    def setUp(self):
        self.user = User.objects.create_user("cap", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", self.user)
        self.own = self.club.own_team
        self.norte = Team.objects.create(club=self.club, name="Norte", location="X", in_group=True, division="1000")
        self.sur = Team.objects.create(club=self.club, name="Sur", location="X", in_group=True, division="1000")
        mk = lambda n: Player.objects.create(club=self.club, name=n, last_name=f"{n}son", joined_season="2020-2021")  # noqa: E731
        self.a, self.b = mk("A"), mk("B")
        self.client.login(username="cap", password="pass-12345")

    def match(self, rival, day, own_points, rival_points, own_local=True, games=(), **extra):
        """Enfrentamiento cerrado; ``games`` son (n, pareja_gana)."""
        result = "Victoria Local" if (own_points > rival_points) == own_local else "Victoria Visitante"
        if own_points == rival_points:
            result = "EMPATE"
        local, visiting = (self.own, rival) if own_local else (rival, self.own)
        points = f"{own_points}/{rival_points}" if own_local else f"{rival_points}/{own_points}"
        m = Match.objects.create(club=self.club, local=local, visiting=visiting, start_date=day, draft_mode=False,
                                 result=result, result_points=points, **extra)
        side = "local" if own_local else "visiting"
        for n, won in games:
            winner = ("Local" if own_local else "Visitante") if won else ("Visitante" if own_local else "Local")
            Game.objects.create(match=m, n_game=n, score=3, winner=winner, draft_mode=False,
                                **{f"player_1_{side}": self.a, f"player_2_{side}": self.b})
        return m

    def seed(self):
        self.m1 = self.match(self.norte, datetime.date(2025, 10, 4), 8, 4, games=[(1, True), (2, True)])
        self.m2 = self.match(self.norte, datetime.date(2025, 11, 8), 7, 5, own_local=False, games=[(1, True)])
        self.m3 = self.match(self.norte, datetime.date(2026, 1, 10), 2, 10, games=[(1, False)])
        self.match(self.sur, datetime.date(2026, 2, 7), 6, 6)
        self.friendly = Match.objects.create(
            club=self.club, local=self.own, visiting=None, rival_name="Amigos de Pedro", start_date=datetime.date(2026, 3, 1),
            draft_mode=False, result="Victoria Local", result_points="7/3", match_type=Match.AMISTOSO)


class RivalsTests(RivalsBase):
    """Lógica de data_analyse.rivals."""

    def test_summary_balance_and_sort(self):
        self.seed()
        rows = {r["label"]: r for r in rivals.rival_summary(self.club)}
        norte = rows["Norte"]
        self.assertEqual((norte["played"], norte["won"], norte["drawn"], norte["lost"]), (3, 2, 0, 1))
        self.assertEqual((norte["points_for"], norte["points_against"]), (17, 19))
        self.assertEqual(norte["last"]["outcome"], "D")
        self.assertEqual(norte["streak"], "VVD")
        self.assertEqual(rows["Sur"]["drawn"], 1)
        self.assertTrue(rows["Amigos de Pedro"]["friendly_only"])
        by_balance = [r["label"] for r in rivals.rival_summary(self.club, sort=rivals.SORT_BALANCE)]
        self.assertEqual(by_balance[0], "Norte")  # mismo balance neto que el amistoso, más enfrentamientos
        by_last = [r["label"] for r in rivals.rival_summary(self.club, sort=rivals.SORT_LAST)]
        self.assertEqual(by_last[0], "Amigos de Pedro")

    def test_summary_has_form_and_no_league_points_in_snp(self):
        self.seed()
        row = next(r for r in rivals.rival_summary(self.club) if r['label'] == 'Norte')
        self.assertEqual(row['form'], list(row['streak']))
        self.assertEqual(row['league_points'], 0)  # SNP no tiene puntos de liga

    def test_filters_by_season_and_type(self):
        self.seed()
        labels = lambda **kw: {r["label"] for r in rivals.rival_summary(self.club, **kw)}  # noqa: E731
        self.assertEqual(labels(season="2025-2026"), {"Norte", "Sur", "Amigos de Pedro"})
        self.assertNotIn("Amigos de Pedro", labels(match_type="competitivo"))
        self.assertEqual(labels(match_type="amistoso"), {"Amigos de Pedro"})

    def test_hand_written_names_group_ignoring_case(self):
        for day, name in ((1, "Los Linces"), (8, "los linces ")):
            Match.objects.create(club=self.club, local=self.own, rival_name=name, start_date=datetime.date(2025, 10, day),
                                 draft_mode=False, result="Victoria Local", result_points="7/5", match_type=Match.AMISTOSO)
        rows = rivals.rival_summary(self.club)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["played"], 2)

    def test_open_matches_do_not_count(self):
        Match.objects.create(club=self.club, local=self.own, visiting=self.norte, start_date=datetime.date(2025, 10, 1))
        self.assertEqual(rivals.rival_summary(self.club), [])

    def test_same_name_in_two_divisions_is_two_rivals(self):
        norte500 = Team.objects.create(club=self.club, name="Norte", location="X", in_group=True, division="500")
        self.match(self.norte, datetime.date(2025, 10, 4), 8, 4)
        self.match(norte500, datetime.date(2025, 10, 11), 8, 4)
        self.assertEqual(len(rivals.rival_summary(self.club)), 2)

    def test_detail_best_pairs_and_history(self):
        self.seed()
        players = list(Player.objects.filter(club=self.club))
        detail = rivals.rival_detail(self.club, players, team=self.norte)
        self.assertEqual(detail["played"], 3)
        self.assertEqual([e["date"] for e in detail["history"]][0], datetime.date(2026, 1, 10))
        self.assertEqual(len(detail["best_pairs"]), 1)
        self.assertEqual((detail["best_pairs"][0]["wins"], detail["best_pairs"][0]["played"]), (3, 4))
        self.assertIsNone(rivals.rival_detail(self.club, players, name="Nadie"))

    def test_summary_has_pct_and_sorts_best_or_worst_first(self):
        """EST-035: el % de victorias va en cada fila y se ordena de mejor a peor y al revés."""
        self.seed()
        self.match(self.sur, datetime.date(2026, 3, 7), 9, 3, games=[(1, False), (2, False)])
        by = lambda sort: [(r["label"], r["pct"]) for r in rivals.rival_summary(self.club, match_type="competitivo", sort=sort)]  # noqa: E731
        self.assertEqual(by(rivals.SORT_PCT), [("Norte", 67), ("Sur", 50)])
        self.assertEqual(by(rivals.SORT_WORST), [("Sur", 50), ("Norte", 67)])

    def test_detail_pairs_against_best_and_worst(self):
        """EST-036: parejas contra el rival, mejores y peores, con su % y mínimo de partidos."""
        self.seed()
        players = list(Player.objects.filter(club=self.club))
        detail = rivals.rival_detail(self.club, players, team=self.norte)
        self.assertEqual(detail["pct"], 67)
        self.assertEqual([(r["pct"], r["played"]) for r in detail["pairs_best"]], [(75, 4)])
        self.assertEqual(detail["pairs_worst"], [])  # una sola pareja: ya está en las mejores
        # Con una pareja que pierde contra él, sale en «peores» y no en «mejores».
        c = Player.objects.create(club=self.club, name="C", last_name="Cson", joined_season="2020-2021")
        for day in (1, 2):
            m = Match.objects.create(club=self.club, local=self.own, visiting=self.norte, start_date=datetime.date(2026, 2, day),
                                     draft_mode=False, result="Victoria Visitante", result_points="2/10")
            Game.objects.create(match=m, n_game=1, score=3, winner="Visitante", draft_mode=False,
                                player_1_local=self.a, player_2_local=c)
        detail = rivals.rival_detail(self.club, players + [c], team=self.norte)
        self.assertEqual([(r["p1"].name, r["p2"].name) for r in detail["pairs_best"]], [("A", "B")])
        self.assertEqual([(r["p1"].name, r["p2"].name, r["pct"]) for r in detail["pairs_worst"]], [("A", "C", 0)])

    def test_preview_only_with_history(self):
        self.seed()
        nxt = Match.objects.create(club=self.club, local=self.own, visiting=self.norte, start_date=datetime.date(2026, 5, 1))
        preview = rivals.rival_preview(nxt)
        self.assertEqual((preview["won"], preview["lost"]), (2, 1))
        self.assertEqual(preview["last"]["outcome"], "D")
        self.assertEqual(len(preview["recent"]), 3)  # tres cerrados contra el rival
        self.assertEqual(preview["recent"][0]["match"].pk, preview["last"]["match"].pk)
        self.assertIsNotNone(preview["best_pair"])
        new_rival = Team.objects.create(club=self.club, name="Nuevo", location="X", in_group=True)
        fresh = Match.objects.create(club=self.club, local=self.own, visiting=new_rival, start_date=datetime.date(2026, 5, 8))
        self.assertIsNone(rivals.rival_preview(fresh))

    def test_preview_ignores_later_matches(self):
        self.seed()
        early = Match.objects.create(club=self.club, local=self.own, visiting=self.norte, start_date=datetime.date(2025, 9, 1))
        self.assertIsNone(rivals.rival_preview(early))


class RivalViewsTests(RivalsBase):
    """Vistas: pestaña, ficha, «Previa» en las pantallas del enfrentamiento y aislamiento."""

    def test_list_view_and_tab(self):
        self.seed()
        response = self.client.get(reverse("rival_statistics"))
        self.assertContains(response, "Norte")
        self.assertContains(response, "Amistoso")
        self.assertContains(response, reverse("rival_statistics"))  # pestaña en el menú de estadísticas
        self.assertEqual(self.client.get(reverse("rival_statistics"), {"sort": "balance"}).status_code, 200)
        self.assertEqual(self.client.get(reverse("rival_statistics"), {"sort": "x"}).status_code, 200)

    def test_list_defaults_to_competitive_and_has_type_filter(self):
        """EST-034: Rivales usa el mismo tipo por defecto que el resto (Competitivos) y lleva el filtro de tipo."""
        self.seed()  # cierres de 2025-2026 y anteriores a la temporada actual
        response = self.client.get(reverse("rival_statistics"), {"season": "all"})
        self.assertContains(response, "Norte")
        self.assertContains(response, "Sur")
        self.assertContains(response, 'data-filters-open="stats-filters"')  # el filtro de tipo está en el panel «Filtrar»
        self.assertEqual(response.context["selected_match_type"], "competitivo")
        self.assertNotContains(response, "Amigos de Pedro")
        todos = self.client.get(reverse("rival_statistics"), {"season": "all", "match_type": "todos"})
        self.assertContains(todos, "Amigos de Pedro")
        self.assertContains(self.client.get(reverse("rival_statistics"), {"season": "all", "match_type": "amistoso"}),
                            "Amigos de Pedro")

    def test_list_shows_pct_and_explicit_points_headers(self):
        self.seed()
        response = self.client.get(reverse("rival_statistics"), {"season": "all"})
        self.assertContains(response, "% victorias")
        self.assertContains(response, "Puntos a favor-en contra")
        self.assertNotContains(response, "Pts liga")
        for sort in ("pct", "worst"):
            self.assertEqual(self.client.get(reverse("rival_statistics"), {"season": "all", "sort": sort}).status_code, 200)
        self.assertContains(response, "Peor primero")

    def test_detail_page_summary_line_and_renamed_blocks(self):
        self.seed()
        response = self.client.get(reverse("rival_detail"), {"team": self.norte.public_id, "season": "all"})
        self.assertContains(response, "st-rival-line")
        self.assertContains(response, "Últimos enfrentamientos")
        self.assertContains(response, "Parejas contra ellos")
        self.assertNotContains(response, "Racha contra ellos")
        self.assertNotContains(response, "Mejores parejas contra ellos")

    def test_list_search_by_name(self):
        self.seed()
        response = self.client.get(reverse("rival_statistics"), {"q": "nor"})
        self.assertContains(response, "Norte")
        self.assertNotContains(response, "Amigos de Pedro")
        self.assertContains(self.client.get(reverse("rival_statistics"), {"q": "zzz"}), "Ningún rival coincide")

    def test_list_is_paginated(self):
        for i in range(17):
            rival = Team.objects.create(club=self.club, name=f"Equipo {i:02d}", location="X", in_group=True)
            self.match(rival, datetime.date(2025, 10, 1) + datetime.timedelta(days=i), 8, 4)
        first = self.client.get(reverse("rival_statistics"))
        self.assertContains(first, "Equipo 00")
        self.assertNotContains(first, "Equipo 16")
        self.assertContains(self.client.get(reverse("rival_statistics"), {"page": 2}), "Equipo 16")

    def test_detail_defaults_to_all_seasons_with_type_filter_and_type_column(self):
        self.seed()
        response = self.client.get(reverse("rival_detail"), {"team": self.norte.public_id})
        self.assertContains(response, 'data-filters-open="stats-filters"')  # el filtro de tipo está en el panel «Filtrar»
        self.assertContains(response, "2025-2026")
        self.assertContains(response, "Enfrentamiento")
        named = self.client.get(reverse("rival_detail"), {"name": "Amigos de Pedro"})
        self.assertContains(named, "Amistoso")

    def test_detail_history_is_paginated(self):
        for i in range(12):
            self.match(self.sur, datetime.date(2025, 10, 1) + datetime.timedelta(days=i), 8, 4)
        url = reverse("rival_detail")
        self.assertEqual(len(self.client.get(url, {"team": self.sur.public_id}).context["history"]), 10)
        self.assertEqual(len(self.client.get(url, {"team": self.sur.public_id, "page": 2}).context["history"]), 2)

    def test_zero_state(self):
        self.assertContains(self.client.get(reverse("rival_statistics")), "Cierra tu primer enfrentamiento")

    def test_detail_view(self):
        self.seed()
        response = self.client.get(reverse("rival_detail"), {"team": self.norte.public_id})
        self.assertContains(response, "Norte")
        self.assertContains(response, reverse("call_for_match", args=[self.m1.public_id]))
        named = self.client.get(reverse("rival_detail"), {"name": "Amigos de Pedro"})
        self.assertContains(named, "Amigos de Pedro")

    def test_detail_requires_rival_and_club(self):
        self.seed()
        self.assertEqual(self.client.get(reverse("rival_detail")).status_code, 404)
        other = User.objects.create_user("otro", password="pass-12345")
        club_b = create_club("Club B", "Madrid", other)
        foreign = Team.objects.create(club=club_b, name="Ajeno", location="X", in_group=True)
        self.assertEqual(self.client.get(reverse("rival_detail"), {"team": foreign.public_id}).status_code, 404)

    def test_clubs_are_isolated(self):
        self.seed()
        other = User.objects.create_user("otro", password="pass-12345")
        create_club("Club B", "Madrid", other)
        self.client.login(username="otro", password="pass-12345")
        self.assertNotContains(self.client.get(reverse("rival_statistics")), "Norte")

    def test_preview_block_on_match_page_only(self):
        self.seed()
        nxt = Match.objects.create(club=self.club, local=self.own, visiting=self.norte, start_date=datetime.date(2026, 5, 1))
        self.assertContains(self.client.get(reverse("call_for_match", args=[nxt.public_id])), "Previa")
        # En crear convocatoria ya no se repite: el balance contra el rival está en la ficha.
        self.assertNotContains(self.client.get(reverse("create_call", args=[nxt.public_id])), "Previa")
        fresh = Match.objects.create(club=self.club, local=self.own, visiting=Team.objects.create(
            club=self.club, name="Nuevo", location="X", in_group=True), start_date=datetime.date(2026, 5, 8))
        self.assertNotContains(self.client.get(reverse("call_for_match", args=[fresh.public_id])), "z-preview")

    def test_preview_links_to_the_last_match(self):
        """UX-032 de la fase 6: el «último» de la Previa lleva a ese enfrentamiento."""
        self.seed()
        nxt = Match.objects.create(club=self.club, local=self.own, visiting=self.norte, start_date=datetime.date(2026, 5, 1))
        last = rivals.rival_preview(nxt)["last"]["match"]
        html = self.client.get(reverse("call_for_match", args=[nxt.public_id])).content.decode()
        list_html = html.split('class="z-h2h-last"')[1]
        self.assertIn('<a href="%s"' % reverse("call_for_match", args=[last.public_id]), list_html.split("</li>")[0])

    def test_query_count_does_not_grow_with_rivals(self):
        from django.core.cache import cache
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        self.seed()
        # El apunte de actividad del back-office se limita por caché (compartida entre pruebas): si la marca de
        # otra prueba caduca a mitad de esta, la consulta extra no tiene que ver con los rivales.
        cache.clear()

        def queries():
            # Tampoco cuenta el volcado de métricas, que toca cada pocos segundos o al cambiar de minuto.
            with mock.patch("backoffice.middleware._buffer"), mock.patch("backoffice.middleware.route_buffer"), \
                    CaptureQueriesContext(connection) as ctx:
                self.client.get(reverse("rival_statistics"))
            return len(ctx)
        queries()  # la primera petición calienta cachés
        before = queries()
        for i in range(5):
            rival = Team.objects.create(club=self.club, name=f"Extra {i}", location="X", in_group=True)
            self.match(rival, datetime.date(2026, 4, 1 + i), 8, 4)
        self.assertEqual(queries(), before)


class NeutralVenueStatsTests(RivalsBase):
    """Un Play Off en sede neutral cuenta en el balance, pero no en Local ni en Visitante."""

    def test_neutral_match_is_left_out_of_venue_stats_only(self):
        from data_analyse import pairs, roster_table, team_card
        self.match(self.norte, datetime.date(2025, 10, 4), 8, 4, games=[(1, True)])
        self.match(self.sur, datetime.date(2025, 11, 8), 9, 3, games=[(1, True), (2, True)], match_type=Match.PLAYOFF,
                   neutral_venue=True)
        venue = team_card.venue_matches(self.club)
        self.assertEqual((venue["local"]["total"], venue["visiting"]["total"]), (1, 0))
        # El balance contra el rival sí cuenta el Play Off.
        self.assertEqual({r["label"]: r["played"] for r in rivals.rival_summary(self.club)}, {"Norte": 1, "Sur": 1})
        log = pairs.club_game_log(self.club)
        self.assertEqual([g["neutral"] for g in log], [False, True, True])
        summary = pairs.pair_summary(log, self.a.id, self.b.id)
        self.assertEqual((summary["played"], summary["local_played"], summary["visiting_played"]), (3, 1, 0))
        rows = roster_table.roster_rows([self.a], log, {}, side=roster_table.SIDE_LOCAL)
        self.assertEqual(rows[0]["played"], 1)
        self.assertEqual(roster_table.roster_rows([self.a], log, {})[0]["played"], 3)
