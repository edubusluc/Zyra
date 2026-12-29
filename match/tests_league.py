"""
Enfrentamientos LAPI (espacios, fases 1b y 1c): tipos propios (Liga, Playoffs, Fase final), jornada,
puntos de liga (4, 3 o 1), la regla de las fases finales (mínimo de enfrentamientos de liga),
«No presentado», lesión completada para la pareja sana y las estadísticas que no aplican.
"""
import datetime
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.services import create_club
from core.testing import TeamClient
from match.forms import MatchForm
from match.league import finals_shortfall, season_league_points
from call.models import Call
from data_analyse.attendance import signup_attendance
from match.models import Game, Match, Result
from players.models import Player
from team.models import Team

User = get_user_model()
PASSWORD = "pass-12345-x"


class LapiNeutralVenueTests(TestCase):
    """LAPI: Playoffs y Fase final son tipos distintos y los dos se juegan en sede neutral; la Liga no."""
    client_class = TeamClient

    def setUp(self):
        self.user = User.objects.create_user("capi", password=PASSWORD, email="capi@example.com")
        self.club = create_club("Gladiadores LAPI", "Sevilla", self.user, competition="lapi")
        self.own = self.club.own_team
        self.client.login(username="capi", password=PASSWORD)
        self.url = reverse("create_match")

    def _data(self, match_type, **extra):
        return {"mode": "competitivo", "match_type": match_type, "own_side": "visiting",
                "rival_name": "Pádel Norte", "location": "Club Sede, Madrid", "start_date": "2026-11-15", **extra}

    def test_playoffs_and_final_phase_are_neutral(self):
        for match_type in ("playoff", "fase_final"):
            Match.objects.all().delete()
            Team.objects.filter(name="Pádel Norte").delete()
            self.client.post(self.url, self._data(match_type))
            match = Match.objects.get()
            self.assertEqual(match.match_type, match_type)
            self.assertTrue(match.neutral_venue)
            self.assertIsNone(match.venue_side)
            self.assertEqual((match.local, match.visiting.name, match.visiting.in_group), (self.own, "Pádel Norte", False))
            self.assertEqual(match.location, "Club Sede, Madrid")

    def test_final_phase_asks_for_location(self):
        response = self.client.post(self.url, self._data("fase_final", location=" "))
        self.assertContains(response, "Escribe la localización de la sede")
        self.assertFalse(Match.objects.exists())

    def test_final_phase_warns_when_the_rival_exists(self):
        old = Team.objects.create(club=self.club, name="Pádel Norte", location="X", in_group=False,
                                  division=self.own.division)
        response = self.client.post(self.url, self._data("fase_final"))
        self.assertContains(response, "Ya existe un equipo con un nombre igual o parecido")
        self.assertFalse(Match.objects.exists())
        self.client.post(self.url, self._data("fase_final", rival_link=str(old.pk)))
        match = Match.objects.get()
        self.assertEqual((match.visiting, match.neutral_venue), (old, True))

    def test_regular_league_keeps_its_side(self):
        rival = Team.objects.create(club=self.club, name="Rival", location="X", in_group=True)
        self.client.post(self.url, {"mode": "competitivo", "match_type": "liga", "own_side": "visiting",
                                    "rival": rival.id, "start_date": "2026-11-15"})
        match = Match.objects.get()
        self.assertFalse(match.neutral_venue)
        self.assertEqual((match.local, match.visiting), (rival, self.own))


class LapiMatchTests(TestCase):
    """Capitán de un equipo LAPI con una plantilla de 7."""

    def setUp(self):
        self.user = User.objects.create_user("capi", password=PASSWORD, email="capi@example.com")
        self.club = create_club("Gladiadores LAPI", "Sevilla", self.user, competition="lapi")
        self.rival = Team.objects.create(club=self.club, name="Padel Norte", location="X", in_group=True)
        self.players = [Player.objects.create(club=self.club, team=self.club.own_team, name=f"J{i}", last_name="L")
                        for i in range(7)]
        self.client.login(username="capi", password=PASSWORD)
        self.day = datetime.date(2026, 10, 10)

    def _match(self, match_type=Match.LIGA, days=0, **extra):
        return Match.objects.create(club=self.club, local=self.club.own_team, visiting=self.rival,
                                    start_date=self.day + datetime.timedelta(days=days), match_type=match_type, **extra)

    def _close(self, match, own, rival, pairs=None):
        """Cierra ``match`` con ``own``-``rival`` partidos y las parejas ``pairs`` (por defecto 0-1, 2-3, 4-5)."""
        pairs = pairs or [(0, 1), (2, 3), (4, 5)]
        for n, (a, b) in enumerate(pairs, start=1):
            Game.objects.create(match=match, n_game=n, score=1, draft_mode=False,
                                winner="Local" if n <= own else "Visitante",
                                player_1_local=self.players[a], player_2_local=self.players[b])
        match.result_points = f"{own}/{rival}"
        match.result = "Victoria Local" if own > rival else "Victoria Visitante"
        match.draft_mode = False
        match.save()
        return match

    def test_player_finals_eligibility_uses_only_the_current_season(self):
        """Con «Todas» las temporadas la etiqueta «Elegible» no suma jornadas de años anteriores (EST-04)."""
        self.day = datetime.date(2020, 10, 10)  # temporada antigua: tiene jornadas jugadas de sobra
        for days in (0, 7):
            self._close(self._match(days=days), 2, 1)
        player = self.players[0]
        response = self.client.get(reverse("player_statistics"), {"player": player.public_id})
        self.assertEqual(response.context["league"]["played"], 2)  # el dato de «todas» sigue siendo el total
        self.assertEqual(response.context["finals_eligibility"]["played"], 0)
        self.assertFalse(response.context["finals_eligibility"]["eligible"])
        self.assertContains(response, "Todavía no es elegible")

    def test_form_offers_lapi_types_and_round(self):
        form = MatchForm(club=self.club)
        self.assertEqual([v for v, _l in form.fields['match_type'].choices], ["liga", "playoff", "fase_final"])
        self.assertEqual(form.initial['match_type'], "liga")
        self.assertIn('round_number', form.fields)
        self.assertNotIn('round_number', MatchForm(club=create_club("SNP", "Sevilla", self.user)).fields)
        page = self.client.get(reverse("create_match") + "?en=lapi")
        self.assertContains(page, "Playoffs")
        self.assertContains(page, "data-round-row")
        self.assertNotContains(page, ">Reto<")

    def test_round_only_kept_in_league(self):
        data = {"mode": "competitivo", "match_type": "playoff", "round_number": "4", "rival": self.rival.pk,
                "own_side": "local", "start_date": "2026-11-01", "location": "X"}
        form = MatchForm(data, club=self.club)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.cleaned_data["round_number"])
        form = MatchForm({**data, "match_type": "liga"}, club=self.club)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["round_number"], 4)

    def test_league_points(self):
        self.assertEqual(self._close(self._match(), 3, 0).league_points, 4)
        self.assertEqual(self._close(self._match(days=7), 2, 1).league_points, 3)
        self.assertEqual(self._close(self._match(days=14), 1, 2).league_points, 1)
        self.assertIsNone(self._close(self._match(Match.PLAYOFF, days=21), 3, 0).league_points)
        self.assertIsNone(self._match(days=28).league_points)  # acta abierta
        league = season_league_points(self.club, "2026-2027")
        self.assertEqual((league["total"], league["played"]), (8, 3))
        page = self.client.get(reverse("team_statistics") + "?season=2026-2027")
        self.assertContains(page, "Puntos de liga")

    def test_type_label_and_round_in_list(self):
        self._match(Match.PLAYOFF)
        self._match(days=3, round_number=5)
        page = self.client.get(reverse("list_match") + "?season=all")
        self.assertContains(page, "Playoffs")
        self.assertContains(page, "Jornada 5")
        self.assertNotContains(page, "Play Off<")

    def test_finals_rule_needs_two_league_matches(self):
        # J0..J5 juegan dos jornadas; J6, ninguna.
        self._close(self._match(), 2, 1)
        self._close(self._match(days=7), 2, 1)
        final = self._match(Match.PLAYOFF, days=14)
        short = finals_shortfall(final, self.players)
        self.assertEqual([(p, n) for p, n in short], [(self.players[6], 0)])
        self.assertEqual(finals_shortfall(self._match(days=21), self.players), [])  # liga: sin regla
        url = reverse("create_call", args=[final.public_id])
        page = self.client.get(url)
        self.assertContains(page, "z-finals-rule")
        ids = [str(p.id) for p in self.players]
        page = self.client.post(url, {"players": ids})
        self.assertContains(page, "Convocarlos igualmente")
        self.assertFalse(Call.objects.filter(match=final).exists())
        self.client.post(url, {"players": ids, "force_finals": "1"})
        self.assertTrue(Call.objects.filter(match=final).exists())

    def test_team_page_finals_card_only_for_the_current_season(self):
        """La elegibilidad es de la temporada en curso: lleva su temporada y no sale al mirar una pasada."""
        season = self._close(self._match(), 2, 1).season
        url = reverse("team_statistics")
        with patch("data_analyse.views.current_season", return_value=season):
            page = self.client.get(url, {"season": "all"})
            self.assertEqual(page.context["finals"]["season"], season)
            self.assertContains(page, f"Liga · {season}")
            self.assertContains(page, "z-ch-finals")
        with patch("data_analyse.views.current_season", return_value="2030-2031"):
            page = self.client.get(url, {"season": season})
            self.assertIsNone(page.context["finals"])
            self.assertNotContains(page, "z-ch-finals")

    def test_league_card_is_a_strip_without_pending_players(self):
        """Con toda la plantilla elegible no hay lista: la tarjeta queda en una franja con la barra entera."""
        season = self._close(self._match(), 2, 1).season
        self._close(self._match(days=7), 2, 1)
        self.players[6].in_team = False
        self.players[6].save()
        with patch("data_analyse.views.current_season", return_value=season):
            page = self.client.get(reverse("team_statistics"))
        self.assertEqual(page.context["finals"]["missing"], [])
        self.assertContains(page, "st-card--slim")
        self.assertNotContains(page, "z-ch-pending")
        self.assertNotContains(page, "sin elegibilidad todavía")

    def test_league_block_summarises_the_last_round_and_who_is_missing(self):
        """«Liga» junta la última jornada, las jornadas jugadas y quién no llega a las fases finales, con lo que le falta."""
        match = self._close(self._match(round_number=4), 2, 1)
        with patch("data_analyse.views.current_season", return_value=match.season):
            page = self.client.get(reverse("team_statistics"))
        league = page.context["league"]
        self.assertEqual((league["played"], league["last"]["label"], league["last"]["points"]), (1, "J4", 3))
        self.assertEqual(league["last"]["rival"], "Padel Norte")
        self.assertContains(page, "puntos última jornada")
        missing = page.context["finals"]["missing"]
        self.assertEqual({m["name"] for m in missing[:6]}, {p.short_name for p in self.players[:6]})
        self.assertTrue(all(m["left"] == 1 for m in missing[:6]))
        self.assertEqual(missing[-1], {"name": self.players[6].short_name, "played": 0, "left": 2})
        self.assertContains(page, "le falta 1 jornada")
        # Las marcas dicen cuántas de las jornadas exigidas lleva cada uno y, con más de seis pendientes, sale el botón.
        self.assertContains(page, '<span class="z-ch-pips" aria-hidden="true"><i class="is-on"></i><i class=""></i></span>')
        self.assertContains(page, f"Ver los {len(missing)}")
        self.assertNotContains(page, "st-card--slim")
        # Sin no presentados ni lesiones no sale la tarjeta de ceros.
        self.assertFalse(page.context["walkovers"]["any"])
        self.assertNotContains(page, "No presentados y lesiones")

    def test_existing_lapi_matches_become_league(self):
        from importlib import import_module
        from django.apps import apps
        match = self._match(Match.ENFRENTAMIENTO)
        import_module("match.migrations.0015_match_lapi_types_round").lapi_types(apps, None)
        match.refresh_from_db()
        self.assertEqual(match.match_type, Match.LIGA)

    def test_no_show_rival_closes_with_full_win(self):
        match = self._match()
        call = Call.objects.create(match=match, draft_mode=False)
        call.players.set(self.players)
        Game.objects.create(match=match, n_game=1, score=1, player_1_local=self.players[0], player_2_local=self.players[1])
        self.client.post(reverse("mark_no_show", args=[match.public_id]), {"side": "rival"})
        match.refresh_from_db()
        self.assertEqual((match.no_show, match.draft_mode, match.result_points), ("rival", False, "3/0"))
        self.assertEqual(match.league_points, 4)
        self.assertFalse(match.games.exists())  # no cuenta para jugadores ni parejas
        self.assertIsNone(signup_attendance(self.club, match.season)["average"])  # ni para la asistencia
        page = self.client.get(reverse("call_for_match", args=[match.public_id]))
        self.assertContains(page, "No presentado: Padel Norte")
        self.assertContains(page, "Quitar no presentado")
        self.assertNotContains(page, "Reabrir acta")
        self.client.post(reverse("undo_no_show", args=[match.public_id]))
        match.refresh_from_db()
        self.assertEqual((match.no_show, match.draft_mode, match.result_points), ("", True, "NONE"))

    def test_undoing_no_show_restores_pairs_and_results(self):
        """Marcar «No presentado» borra parejas y resultados de las cifras, pero quitarlo los devuelve (FUN-06)."""
        from match.models import Result
        match = self._match()
        game = Game.objects.create(match=match, n_game=1, score=2, winner="Local", player_1_local=self.players[0],
                                   player_2_local=self.players[1], removed_player_names={"player_1_visiting": "Eva Ruiz"})
        Result.objects.create(game=game, result="Local", set1_local=6, set1_visiting=2, set2_local=6, set2_visiting=3)
        self.client.post(reverse("mark_no_show", args=[match.public_id]), {"side": "rival"})
        self.assertFalse(match.games.exists())
        self.assertFalse(Result.objects.filter(game__match=match).exists())
        self.client.post(reverse("undo_no_show", args=[match.public_id]))
        match.refresh_from_db()
        self.assertEqual(match.no_show_backup, [])
        restored = match.games.get()
        self.assertEqual((restored.n_game, restored.score, restored.winner), (1, 2, "Local"))
        self.assertEqual((restored.player_1_local, restored.player_2_local), (self.players[0], self.players[1]))
        self.assertEqual(restored.removed_player_names, {"player_1_visiting": "Eva Ruiz"})
        result = restored.results.get()
        self.assertEqual(result.sets()[:2], [(6, 2), (6, 3)])

    def test_undoing_no_show_keeps_the_name_of_a_player_deleted_meanwhile(self):
        match = self._match()
        Game.objects.create(match=match, n_game=1, score=1, player_1_local=self.players[0], player_2_local=self.players[1])
        self.client.post(reverse("mark_no_show", args=[match.public_id]), {"side": "rival"})
        name = str(self.players[1])
        self.players[1].delete()
        self.client.post(reverse("undo_no_show", args=[match.public_id]))
        restored = match.games.get()
        self.assertIsNone(restored.player_2_local)
        self.assertEqual(restored.removed_player_names, {"player_2_local": name})

    def test_no_show_own_gives_zero_league_points(self):
        match = self._match(days=3)
        self.assertContains(self.client.get(reverse("call_for_match", args=[match.public_id])), "No nos presentamos")
        self.client.post(reverse("mark_no_show", args=[match.public_id]), {"side": "own"})
        match.refresh_from_db()
        self.assertEqual((match.result_points, match.result, match.league_points), ("0/3", "Victoria Visitante", 0))
        self.assertEqual(season_league_points(self.club, match.season)["total"], 0)

    def test_snp_no_show_loses_twelve_nil(self):
        other = User.objects.create_user("snp", password=PASSWORD, email="snp@example.com")
        snp = create_club("SNP", "Sevilla", other)
        rival = Team.objects.create(club=snp, name="Rival", location="X", in_group=True)
        match = Match.objects.create(club=snp, local=snp.own_team, visiting=rival, start_date=self.day)
        self.client.login(username="snp", password=PASSWORD)
        self.assertContains(self.client.get(reverse("call_for_match", args=[match.public_id])), "No nos presentamos")
        self.client.post(reverse("mark_no_show", args=[match.public_id]), {"side": "own"})
        match.refresh_from_db()
        self.assertEqual((match.no_show, match.result_points, match.draft_mode), ("own", "0/12", False))
        # En un amistoso no se puede.
        friendly = Match.objects.create(club=snp, local=snp.own_team, visiting=rival, start_date=self.day,
                                        match_type=Match.AMISTOSO)
        self.client.post(reverse("mark_no_show", args=[friendly.public_id]), {"side": "rival"})
        friendly.refresh_from_db()
        self.assertEqual(friendly.no_show, "")

    def test_injury_completes_games_for_healthy_pair(self):
        match = self._match()
        game = Game.objects.create(match=match, n_game=1, score=1, player_1_local=self.players[0], player_2_local=self.players[1])
        result = Result(game=game, set1_local=6, set1_visiting=4, set2_local=3, set2_visiting=2, retired=True, injured_side="local")
        result.result = result.determine_winner()
        result.save()
        self.assertEqual(result.sets(), [(6, 4), (3, 6), (0, 6)])
        self.assertEqual(result.result, "Victoria Visitante")
        page = self.client.get(reverse("edit_result", args=[game.public_id]))
        self.assertContains(page, "Se lesionó")
        self.assertContains(page, 'name="retired" value="on"')
        self.assertContains(page, 'name="injured_side" value="local"')
        self.assertNotContains(page, "No se presentó")  # la ausencia de una pareja es solo de la SNP

    def test_lapi_statistics_hide_order_based_charts(self):
        self._close(self._match(), 2, 1)
        page = self.client.get(reverse("team_statistics") + "?season=2026-2027")
        self.assertContains(page, "Partidos y sets")
        self.assertNotContains(page, "Por número de partido")
        self.assertNotContains(page, "Balance de partidos por jugador")
        page = self.client.get(reverse("player_statistics") + f"?player={self.players[0].public_id}&season=2026-2027")
        self.assertContains(page, "Todavía no hay resultados set a set.")
        self.assertNotContains(page, "Por número de partido")

    def test_lapi_pair_page_shows_games_together_without_points_or_empty_type(self):
        """EST-033: en LAPI el kicker cuenta partidos juntos, sin columna Puntos y con el tipo y la jornada rellenos."""
        for day in range(5):
            self._close(self._match(round_number=day + 1, days=day), 2, 1)
        a, b = self.players[0], self.players[1]
        page = self.client.get(reverse("pair_statistics"), {"p1": a.public_id, "p2": b.public_id, "season": "all"})
        self.assertContains(page, "5 partidos juntos")
        self.assertNotContains(page, "st-card-note")
        self.assertNotContains(page, "Pareja sorteada")
        self.assertNotContains(page, "<th scope=\"col\">Puntos</th>")
        self.assertContains(page, "J5")
        self.assertFalse(page.context["compact"])

    def test_pair_sheet_is_compact_with_a_single_game(self):
        """Con un solo partido juntos la ficha es el resumen y el partido; con 2 ya salen las secciones."""
        self._close(self._match(round_number=1), 2, 1)
        params = {"p1": self.players[0].public_id, "p2": self.players[1].public_id, "season": "all"}
        page = self.client.get(reverse("pair_statistics"), params)
        self.assertTrue(page.context["compact"])
        self.assertNotContains(page, "Forma reciente")
        self._close(self._match(round_number=2, days=1), 2, 1)
        page = self.client.get(reverse("pair_statistics"), params)
        self.assertFalse(page.context["compact"])
        self.assertContains(page, "Forma reciente")

    def test_injury_from_all_results_screen(self):
        from core.models import UserPreference
        UserPreference.objects.update_or_create(user=self.user, defaults={"match_stage_view": False})
        match = self._match()
        Call.objects.create(match=match, draft_mode=False).players.set(self.players)
        games = [Game.objects.create(match=match, n_game=n, score=1, player_1_local=self.players[2 * n - 2],
                                     player_2_local=self.players[2 * n - 1]) for n in (1, 2, 3)]
        url = reverse("enter_results", args=[match.public_id])
        page = self.client.get(url)
        self.assertContains(page, 'name="g1_injured_side"')
        self.assertNotContains(page, "{#")
        self.client.post(url, {"g1_set1_local": "1", "g1_set1_visiting": "6", "g1_set2_local": "2",
                               "g1_set2_visiting": "3", "g1_retired": "on", "g1_injured_side": "visiting",
                               "action": "save"})
        result = Result.objects.get(game=games[0])
        self.assertEqual(result.sets(), [(1, 6), (6, 3), (6, 0)])
        self.assertEqual((result.retired, result.injured_side, result.result), (True, "visiting", "Victoria Local"))
        page = self.client.get(reverse("call_for_match", args=[match.public_id]))
        self.assertContains(page, "Lesión · Padel Norte")
