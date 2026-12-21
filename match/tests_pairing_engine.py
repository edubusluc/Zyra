"""Motor de formación de parejas (``match.pairing.engine``) y su análisis guardado (``match.pairing.store``)."""
import datetime
import io
import time

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from call.models import Call, PairingAnalysis
from core.competitions import LAPI, SNP
from core.services import create_club
from core.testing import TeamClient
from match.models import Game, Match
from match.pairing import engine, store
from players.models import Player
from team.models import Team

User = get_user_model()
SEASON = "2026-2027"


def _inputs(n=10, comp=SNP, match_type="enfrentamiento", log=(), snp=True, **extra):
    players = tuple(engine.Player(i, f"J{i}", 1000.0 * i if snp else None, "NONE") for i in range(1, n + 1))
    return engine.Inputs(comp=comp, match_type=match_type, own_local=True, season=SEASON, players=players,
                         log=tuple(log), seed=7, **extra)


def _game(pair, won, season=SEASON):
    return {"pair": tuple(sorted(pair)), "won": won, "sets": [(6, 3), (6, 4)] if won else [(3, 6), (4, 6)],
            "season": season, "local": True, "neutral": False}


class AnalyseTests(SimpleTestCase):
    """El análisis cumple la normativa y es reproducible."""

    def test_order_follows_snp_sums_and_values_come_from_the_rules(self):
        data = engine.analyse(_inputs())
        lineup = data["lineups"][0]
        self.assertEqual([p["value"] for p in lineup["pairs"]], [3, 3, 2, 2, 2])
        sums = [p["snp_sum"] for p in lineup["pairs"]]
        self.assertEqual(sums, sorted(sums, reverse=True))
        self.assertEqual(data["objective"], "points")
        self.assertEqual(data["considered"], 945)

    def test_every_lineup_uses_ten_distinct_called_players(self):
        data = engine.analyse(_inputs(12, log=[_game((1, 2), True)] * 5 + [_game((3, 4), False)] * 5))
        self.assertGreaterEqual(len(data["lineups"]), 1)
        for lineup in data["lineups"]:
            used = [i for p in lineup["pairs"] for i in p["ids"]]
            self.assertEqual(len(used), 10)
            self.assertEqual(len(set(used)), 10)
            self.assertTrue(set(used) <= set(range(1, 13)))
            self.assertEqual(sorted(used + lineup["bench"]), list(range(1, 13)))

    def test_same_input_same_output_and_hash(self):
        log = [_game((1, 2), True)] * 4 + [_game((5, 6), False)] * 4
        self.assertEqual(engine.analyse(_inputs(11, log=log)), engine.analyse(_inputs(11, log=log)))
        self.assertEqual(engine.inputs_hash(_inputs(11, log=log)), engine.inputs_hash(_inputs(11, log=log)))
        self.assertNotEqual(engine.inputs_hash(_inputs(11, log=log)), engine.inputs_hash(_inputs(11)))

    def test_alternatives_change_pairs_and_stay_close(self):
        data = engine.analyse(_inputs(12, log=[_game((i, i + 1), i % 2 == 0) for i in range(1, 11)] * 3))
        best = data["lineups"][0]
        for alt in data["lineups"][1:]:
            self.assertGreaterEqual(alt["changed_pairs"], engine.MIN_CHANGED_PAIRS)
            self.assertGreaterEqual(alt["delta_expected"], -engine.ALTERNATIVE_TOLERANCE * SNP.total_points - 0.01)
            self.assertNotEqual(alt["strategy"], best["strategy"])

    def test_objective_follows_the_match_type(self):
        self.assertEqual(engine.analyse(_inputs(match_type="reto"))["objective"], "win")
        self.assertTrue(engine.analyse(_inputs(match_type="playoff"))["decisive"])
        self.assertFalse(engine.analyse(_inputs())["decisive"])

    def test_gain_over_an_average_split_and_equivalent_options(self):
        data = engine.analyse(_inputs(10, log=[_game((i, i + 1), i % 3 != 0) for i in range(1, 10)] * 3))
        self.assertGreaterEqual(data["gain_vs_baseline"], 0)
        self.assertAlmostEqual(data["gain_vs_baseline"], data["lineups"][0]["expected"] - data["baseline_expected"], places=1)
        self.assertIsInstance(data["equivalent"], bool)
        self.assertFalse(engine.analyse(_inputs(8))["equivalent"])

    def test_not_enough_players(self):
        data = engine.analyse(_inputs(8))
        self.assertEqual((data["status"], data["lineups"]), ("insufficient", []))

    def test_mode_depends_on_the_data(self):
        self.assertEqual(engine.analyse(_inputs())["mode"], "initial")
        few = [_game((1, 2), True)] * 2
        self.assertEqual(engine.analyse(_inputs(log=few))["mode"], "building")
        lots = [_game((i, i + 1), True) for i in range(1, 10)] * 3
        self.assertEqual(engine.analyse(_inputs(log=lots))["mode"], "complete")

    def test_warnings(self):
        self.assertIn("no_snp", engine.analyse(_inputs(snp=False))["warnings"])
        self.assertIn("pool_trimmed", engine.analyse(_inputs(13))["warnings"])
        old = _inputs(snp_updated=datetime.date(2026, 1, 1), today=datetime.date(2026, 2, 1))
        self.assertIn("snp_stale", engine.analyse(old)["warnings"])

    def test_lapi_has_no_order_and_wins_first(self):
        data = engine.analyse(_inputs(6, comp=LAPI, match_type="liga", snp=False))
        self.assertEqual(data["objective"], "win")
        self.assertEqual(data["considered"], 15)
        self.assertEqual(len(data["lineups"][0]["pairs"]), 3)
        self.assertNotIn("no_snp", data["warnings"])

    def test_small_samples_are_marked(self):
        data = engine.analyse(_inputs(log=[_game((1, 2), True)] * 5))
        small = {p["id"]: p["small_sample"] for p in data["players"]}
        self.assertFalse(small[1])
        self.assertTrue(small[5])

    def test_twelve_players_run_fast_enough(self):
        start = time.monotonic()
        engine.analyse(_inputs(12))
        self.assertLess(time.monotonic() - start, 10)


class StoredAnalysisTests(TestCase):
    """El análisis se guarda al cerrar la convocatoria y se rehace o se borra con ella."""
    client_class = TeamClient

    def setUp(self):
        self.user = User.objects.create_user("capi", password="pass-12345-x", email="capi@example.com")
        self.club = create_club("Gladiadores", "Sevilla", self.user)
        self.rival = Team.objects.create(club=self.club, name="Rival", location="X", in_group=True)
        self.players = [Player.objects.create(club=self.club, team=self.club.own_team, name=f"J{i}", last_name="L",
                                              snp_score=1000.0 * (i + 1)) for i in range(11)]
        self.match = Match.objects.create(club=self.club, local=self.club.own_team, visiting=self.rival,
                                          start_date=datetime.date.today() + datetime.timedelta(days=5))
        self.call = Call.objects.create(match=self.match)
        self.call.players.set(self.players[:10])
        self.client.login(username="capi", password="pass-12345-x")

    def test_closing_saves_the_analysis(self):
        self.client.post(reverse("close_call", args=[self.match.public_id]))
        row = PairingAnalysis.objects.get(call=self.call)
        self.assertEqual(row.engine_version, engine.ENGINE_VERSION)
        self.assertEqual(row.rules_version, "snp-2026-27")
        self.assertEqual(row.payload["status"], "ok")
        self.assertEqual(len(row.inputs_hash), 64)

    def test_changing_the_call_recomputes_and_reopening_deletes(self):
        self.client.post(reverse("close_call", args=[self.match.public_id]))
        before = PairingAnalysis.objects.get(call=self.call).inputs_hash
        ids = [str(p.id) for p in self.players[1:11]]
        self.client.post(reverse("edit_call", args=[self.call.public_id]), {"players": ids})
        self.assertNotEqual(PairingAnalysis.objects.get(call=self.call).inputs_hash, before)
        self.client.post(reverse("reopen_call", args=[self.match.public_id]))
        self.assertFalse(PairingAnalysis.objects.filter(call=self.call).exists())

    def test_get_computes_when_missing_and_ignores_open_calls(self):
        self.assertIsNone(store.get(self.call))
        self.call.draft_mode = False
        self.call.save()
        self.assertFalse(PairingAnalysis.objects.exists())
        self.assertEqual(store.get(self.call)["status"], "ok")
        self.assertTrue(PairingAnalysis.objects.filter(call=self.call).exists())

    def test_engine_failure_never_blocks_closing(self):
        from unittest import mock
        with mock.patch("match.pairing.store.engine.analyse", side_effect=RuntimeError("boom")):
            with self.assertLogs("match.pairing.store", level="ERROR"):
                self.client.post(reverse("close_call", args=[self.match.public_id]))
        self.call.refresh_from_db()
        self.assertFalse(self.call.draft_mode)
        self.assertFalse(PairingAnalysis.objects.exists())

    def test_history_only_before_the_match(self):
        old = Match.objects.create(club=self.club, local=self.club.own_team, visiting=self.rival,
                                   start_date=self.match.start_date - datetime.timedelta(days=30),
                                   match_type=Match.ENFRENTAMIENTO, draft_mode=False)
        Game.objects.create(match=old, n_game=1, score=3, draft_mode=False, winner="Local",
                            player_1_local=self.players[0], player_2_local=self.players[1])
        later = Match.objects.create(club=self.club, local=self.club.own_team, visiting=self.rival,
                                     start_date=self.match.start_date + datetime.timedelta(days=30),
                                     match_type=Match.ENFRENTAMIENTO, draft_mode=False)
        Game.objects.create(match=later, n_game=1, score=3, draft_mode=False, winner="Local",
                            player_1_local=self.players[2], player_2_local=self.players[3])
        self.assertEqual(len(store.build_inputs(self.call).log), 1)

    def test_command_shows_the_analysis(self):
        out = io.StringIO()
        call_command("show_pairing_analysis", self.match.public_id, stdout=out)
        self.assertIn("Alineación A", out.getvalue())
        self.assertFalse(PairingAnalysis.objects.exists())
