"""
Normativa SNP en el recomendador de parejas: orden oficial por suma de puntos con sus desempates (15.1),
objetivo según el tipo de enfrentamiento (12.2) y mínimo de enfrentamientos para el Play Off (19.3).
"""
import datetime
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.test import TestCase

from core.competitions import LAPI, SNP
from core.services import create_club
from match import advisor
from match.league import applies_finals_rule, finals_shortfall
from match.models import Game, Match
from players.models import Player
from team.models import Team

User = get_user_model()


def _form(pk, snp):
    """Forma de jugador mínima con ``snp`` puntos SNP."""
    return advisor.PlayerForm(SimpleNamespace(id=pk, snp_score=snp, short_name=f"J{pk}", position="NONE"))


class OfficialOrderTests(TestCase):
    """SNP 15.1: el orden de las parejas sale de la suma de puntos y sus desempates, no de la fuerza estimada."""

    def test_tie_goes_to_the_best_individual_player(self):
        strong_one = advisor.PairForm(_form(1, 10), _form(2, 5))
        balanced = advisor.PairForm(_form(3, 9), _form(4, 6))
        self.assertEqual(strong_one.snp_sum, balanced.snp_sum)
        self.assertGreater(strong_one.order_key, balanced.order_key)

    def test_second_tiebreak_is_the_worse_player(self):
        a = advisor.PairForm(_form(1, 10), _form(2, 5))
        b = advisor.PairForm(_form(3, 10), _form(4, 4))
        c = advisor.PairForm(_form(5, 11), _form(6, 4))  # misma suma que a, mejor jugador
        self.assertGreater(advisor.PairForm(_form(7, 10), _form(8, 6)).order_key, a.order_key)  # mayor suma
        self.assertGreater(c.order_key, a.order_key)
        self.assertEqual(a.snp_sum - b.snp_sum, 1)

    def test_players_without_points_count_as_zero(self):
        pair = advisor.PairForm(_form(1, None), _form(2, 7))
        self.assertEqual(pair.order_key[:3], (7, 7, 0))


class ObjectiveTests(TestCase):
    """SNP 12.2: en liga clasifican los puntos; en Reto y Play Off el empate lo decide la pareja 3."""

    def test_points_first_only_in_regular_snp(self):
        self.assertTrue(advisor.points_first(SNP, "enfrentamiento"))
        self.assertTrue(advisor.points_first(SNP))
        self.assertFalse(advisor.points_first(SNP, "reto"))
        self.assertFalse(advisor.points_first(SNP, "playoff"))
        self.assertFalse(advisor.points_first(LAPI, "liga"))

    def test_decisive_tie_is_won_through_pair_three(self):
        # 6-6 es posible: la pareja 3 la gana el 90 % de las veces frente al 10 %.
        strong3 = [0.5, 0.5, 0.9, 0.5, 0.5]
        weak3 = [0.5, 0.5, 0.1, 0.5, 0.5]
        self.assertGreater(advisor.win_probability(strong3, SNP, decisive=True)[0],
                           advisor.win_probability(strong3, SNP)[0])
        self.assertLess(advisor.win_probability(weak3, SNP, decisive=True)[0],
                        advisor.win_probability(weak3, SNP)[0])

    def test_decisive_types_match_the_model(self):
        self.assertEqual(SNP.decisive_types, Match.NO_DRAW_TYPES)

    def test_recommend_marks_the_objective(self):
        forms = {i: _form(i, 1000 * i) for i in range(1, 11)}
        for match_type, by_points, decisive in (("enfrentamiento", True, False), ("reto", False, True),
                                                ("playoff", False, True)):
            lineup, _alt = advisor.recommend(forms, {}, list(forms), SNP, match_type)
            self.assertEqual((lineup.by_points, lineup.decisive), (by_points, decisive), match_type)

    def test_recommended_order_follows_the_snp_sums(self):
        forms = {i: _form(i, 1000 * i) for i in range(1, 11)}
        lineup, _alt = advisor.recommend(forms, {}, list(forms), SNP, "enfrentamiento")
        sums = [p.snp_sum for p in lineup.pairs]
        self.assertEqual(sums, sorted(sums, reverse=True))


class PlayoffMinimumTests(TestCase):
    """SNP 19.3: para el Play Off hace falta un enfrentamiento previo con el equipo (el Reto cuenta)."""

    def setUp(self):
        self.user = User.objects.create_user("capi", password="pass-12345-x", email="capi@example.com")
        self.club = create_club("Gladiadores", "Sevilla", self.user)
        self.rival = Team.objects.create(club=self.club, name="Rival", location="X", in_group=True)
        self.players = [Player.objects.create(club=self.club, team=self.club.own_team, name=f"J{i}", last_name="L")
                        for i in range(12)]
        self.day = datetime.date(2026, 10, 10)

    def _match(self, match_type, days=0):
        return Match.objects.create(club=self.club, local=self.club.own_team, visiting=self.rival,
                                    start_date=self.day + datetime.timedelta(days=days), match_type=match_type)

    def _play(self, match, indexes):
        """Cierra ``match`` con las parejas de ``indexes`` (de dos en dos)."""
        for n, i in enumerate(range(0, len(indexes), 2), start=1):
            Game.objects.create(match=match, n_game=n, score=2, draft_mode=False, winner="Local",
                                player_1_local=self.players[indexes[i]], player_2_local=self.players[indexes[i + 1]])
        match.draft_mode = False
        match.save()

    def test_rule_applies_to_the_playoff_only(self):
        self.assertTrue(applies_finals_rule(self._match(Match.PLAYOFF)))
        self.assertFalse(applies_finals_rule(self._match(Match.ENFRENTAMIENTO, days=1)))
        self.assertFalse(applies_finals_rule(self._match(Match.RETO, days=2)))

    def test_players_who_never_played_are_short(self):
        self._play(self._match(Match.ENFRENTAMIENTO), list(range(10)))
        playoff = self._match(Match.PLAYOFF, days=30)
        short = finals_shortfall(playoff, self.players)
        self.assertEqual([p for p, _n in short], self.players[10:])

    def test_reto_counts_as_regular_phase(self):
        self._play(self._match(Match.RETO), list(range(10)))
        short = finals_shortfall(self._match(Match.PLAYOFF, days=30), self.players)
        self.assertEqual([p for p, _n in short], self.players[10:])

    def test_friendly_does_not_count(self):
        friendly = self._match(Match.ENFRENTAMIENTO)
        friendly.match_type = "amistoso"
        friendly.save()
        self._play(friendly, list(range(10)))
        short = finals_shortfall(self._match(Match.PLAYOFF, days=30), self.players)
        self.assertEqual(len(short), 12)
