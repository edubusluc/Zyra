"""Modelo de rendimiento de parejas (``match.pairing.rating``) y su backtest (``match.pairing.backtest``)."""
import datetime
import io
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from core.services import create_club
from match.models import Game, Match
from match.pairing import rating
from match.pairing.backtest import evaluate_club, format_results
from players.models import Player
from team.models import Team

User = get_user_model()
SEASON = "2026-2027"


def _player(pk, snp=None, position="NONE"):
    return SimpleNamespace(id=pk, snp_score=snp, position=position)


def _game(pair, won, sets=((6, 3), (6, 4)), season=SEASON, local=True):
    return {"pair": tuple(sorted(pair)), "won": won, "sets": list(sets), "season": season, "local": local, "neutral": False}


class GameYTests(SimpleTestCase):
    """Un partido se resume en 0-1 mirando también cuánto se ganó o se perdió."""

    def test_margin_separates_equal_results(self):
        heavy = rating.game_y(False, [(0, 6), (0, 6)])
        close = rating.game_y(False, [(6, 7), (6, 7)])
        self.assertEqual(heavy, 0.0)
        self.assertAlmostEqual(close, 0.5 * 12 / 26, places=6)
        self.assertGreater(close, heavy)
        self.assertEqual(rating.game_y(True, [(6, 0), (6, 0)]), 1.0)
        self.assertAlmostEqual(rating.game_y(True, [(7, 6), (7, 6)]), 0.5 + 0.5 * 14 / 26, places=6)

    def test_a_close_defeat_is_still_worse_than_a_close_win(self):
        self.assertLess(rating.game_y(False, [(6, 7), (6, 7)]), rating.game_y(True, [(7, 6), (7, 6)]))

    def test_super_tiebreak_counts_as_one_game(self):
        self.assertAlmostEqual(rating.game_share([(6, 4), (3, 6), (10, 8)]), 10 / 20, places=6)

    def test_without_sets_only_the_result_counts(self):
        self.assertEqual(rating.game_y(True, []), 0.75)
        self.assertEqual(rating.game_y(False, None), 0.25)


class PlayerLevelTests(SimpleTestCase):
    """El nivel parte de los puntos SNP y se mueve hacia lo demostrado según la muestra."""

    def setUp(self):
        self.players = [_player(1, 10000), _player(2, 8000), _player(3, 6000), _player(4, None)]

    def test_prior_follows_snp_and_missing_is_neutral(self):
        model = rating.build_model([], self.players, True, SEASON)
        levels = [model.players[i].level for i in (1, 2, 3)]
        self.assertEqual(levels, sorted(levels, reverse=True))
        self.assertEqual(model.players[4].level, 0.5)
        self.assertFalse(model.players[4].has_snp)
        self.assertEqual(model.players[1].reliability, 0.0)

    def test_few_players_with_points_give_no_prior(self):
        model = rating.build_model([], [_player(1, 9000), _player(2, 7000), _player(3, None)], True, SEASON)
        self.assertEqual([model.players[i].level for i in (1, 2, 3)], [0.5, 0.5, 0.5])

    def test_evidence_outweighs_prior_with_more_games(self):
        few = [_game((3, 9), True)] * 2
        many = [_game((3, 9), True)] * 20
        player = _player(3, 6000)
        rest = [_player(1, 10000), _player(2, 8000), _player(9)]
        low = rating.build_model(few, rest + [player], True, SEASON).players[3]
        high = rating.build_model(many, rest + [player], True, SEASON).players[3]
        self.assertGreater(high.level, low.level)
        self.assertGreater(high.reliability, low.reliability)
        self.assertGreater(low.level, low.prior)

    def test_reliability_is_not_boosted_by_a_lighter_prior(self):
        model = rating.build_model([_game((1, 9), True)] * 3, [_player(1, 9000), _player(9, 5000), _player(8, 7000)],
                                   True, SEASON)
        self.assertLess(model.players[1].reliability, 0.5)

    def test_recent_games_weigh_more(self):
        old_wins = [_game((1, 9), True, sets=((6, 0), (6, 0)))] * 6 + [_game((1, 9), False, sets=((0, 6), (0, 6)))] * 6
        recent_wins = list(reversed(old_wins))
        a = rating.build_model(old_wins, [_player(1), _player(9)], True, SEASON).players[1]
        b = rating.build_model(recent_wins, [_player(1), _player(9)], True, SEASON).players[1]
        self.assertGreater(b.level, a.level)

    def test_previous_seasons_weigh_less(self):
        same = rating.build_model([_game((1, 9), False)] * 5, [_player(1), _player(9)], True, SEASON).players[1]
        old = rating.build_model([_game((1, 9), False, season="2024-2025")] * 5, [_player(1), _player(9)], True, SEASON).players[1]
        self.assertLess(old.n_eff, same.n_eff)
        self.assertLess(old.reliability, same.reliability)


class PairTests(SimpleTestCase):
    """La pareja suma sinergia, sede y complementariedad, todas encogidas con pocos datos."""

    def test_synergy_only_exists_after_playing_together(self):
        players = [_player(1), _player(2), _player(3)]
        log = [_game((1, 2), True, sets=((6, 0), (6, 0)))] * 6 + [_game((1, 3), False, sets=((3, 6), (3, 6)))] * 6
        model = rating.build_model(log, players, True, SEASON)
        self.assertEqual(model.pair(2, 3).synergy, 0.0)
        self.assertEqual(model.pair(2, 3).games, 0)
        self.assertEqual(model.pair(1, 2), model.pair(2, 1))
        self.assertGreater(model.pair(1, 2).probability, model.pair(1, 3).probability)

    def test_complementarity_fades_with_games_together(self):
        players = [_player(1, position="Derecha"), _player(2, position="Revés"), _player(3, position="Derecha")]
        model = rating.build_model([], players, True, SEASON)
        self.assertGreater(model.pair(1, 2).complementarity, 0)
        self.assertLess(model.pair(1, 3).complementarity, 0)
        played = rating.build_model([_game((1, 2), True)] * 6, players, True, SEASON)
        self.assertEqual(played.pair(1, 2).complementarity, 0.0)

    def test_probability_rises_with_level_and_base_rate_is_shrunk(self):
        players = [_player(1, 12000), _player(2, 11000), _player(3, 5000), _player(4, 4000)]
        model = rating.build_model([], players, True, SEASON)
        self.assertGreater(model.pair(1, 2).probability, model.pair(3, 4).probability)
        self.assertEqual(model.base_rate, 0.5)
        winning = rating.build_model([_game((1, 2), True)] * 30, players, True, SEASON)
        self.assertGreater(winning.base_rate, 0.5)
        self.assertLess(winning.base_rate, 1.0)

    def test_neutral_venue_has_no_venue_effect(self):
        players = [_player(1), _player(2)]
        log = [_game((1, 2), True, local=True)] * 5 + [_game((1, 2), False, local=False)] * 5
        self.assertEqual(rating.build_model(log, players, None, SEASON).players[1].venue_adj, 0.0)
        self.assertNotEqual(rating.build_model(log, players, True, SEASON).players[1].venue_adj, 0.0)

    def test_same_input_gives_the_same_output(self):
        players = [_player(i, 1000 * i) for i in range(1, 7)]
        log = [_game((1, 2), True), _game((3, 4), False), _game((5, 6), True)] * 4
        first = rating.build_model(log, players, True, SEASON)
        second = rating.build_model(log, players, True, SEASON)
        self.assertEqual(first.pair(1, 2), second.pair(1, 2))
        self.assertEqual(first.players, second.players)


class BacktestTests(TestCase):
    """El backtest solo lee: evalúa los enfrentamientos con historial suficiente."""

    def setUp(self):
        self.user = User.objects.create_user("capi", password="pass-12345-x", email="capi@example.com")
        self.club = create_club("Gladiadores", "Sevilla", self.user)
        self.rival = Team.objects.create(club=self.club, name="Rival", location="X", in_group=True)
        self.players = [Player.objects.create(club=self.club, team=self.club.own_team, name=f"J{i}", last_name="L",
                                              snp_score=1000.0 * (i + 1)) for i in range(6)]
        day = datetime.date(2026, 10, 1)
        for week in range(8):
            match = Match.objects.create(club=self.club, local=self.club.own_team, visiting=self.rival,
                                         start_date=day + datetime.timedelta(days=7 * week),
                                         match_type=Match.ENFRENTAMIENTO, draft_mode=False)
            for n, (a, b) in enumerate(((0, 1), (2, 3), (4, 5)), start=1):
                Game.objects.create(match=match, n_game=n, score=2, draft_mode=False,
                                    winner="Local" if (week + n) % 2 else "Visitante",
                                    player_1_local=self.players[a], player_2_local=self.players[b])

    def test_evaluates_matches_with_enough_history(self):
        results, evaluated = evaluate_club(self.club, min_history=6)
        self.assertGreater(evaluated, 0)
        self.assertEqual(results["todos"]["nuevo"].n, results["todos"]["actual"].n)
        for name, metrics in results["todos"].items():
            self.assertGreater(metrics.mean_logloss, 0, name)
        self.assertAlmostEqual(results["todos"]["medio"].mean_logloss, 0.6931, places=3)
        self.assertIn("log-loss", format_results(results))

    def test_not_enough_history_evaluates_nothing(self):
        _results, evaluated = evaluate_club(self.club, min_history=500)
        self.assertEqual(evaluated, 0)

    def test_command_reads_only(self):
        before = Game.objects.count()
        out = io.StringIO()
        call_command("evaluate_pairing", "--min-history", "6", stdout=out)
        self.assertIn("enfrentamientos evaluados", out.getvalue())
        self.assertEqual(Game.objects.count(), before)

    def test_grid_ranks_the_variants(self):
        out = io.StringIO()
        call_command("evaluate_pairing", "--min-history", "6", "--grid", stdout=out)
        text = out.getvalue()
        self.assertIn("por defecto", text)
        self.assertIn("beta 1", text)
