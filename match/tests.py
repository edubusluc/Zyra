from core.testing import TeamClient
import datetime

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from call.models import Call
from core.services import create_club
from match.models import Game, Match, Result
from players.models import Player
from team.models import Team

User = get_user_model()


class CloseMatchTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("admin", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", self.user)
        rival = Team.objects.create(club=self.club, name="Rival", location="X", in_group=True)
        self.players = [Player.objects.create(club=self.club, name=f"P{i}", last_name="X") for i in range(10)]
        self.match = Match.objects.create(club=self.club, local=self.club.own_team, visiting=rival,
                                          start_date=datetime.date(2025, 10, 1))
        call = Call.objects.create(match=self.match, draft_mode=False)
        call.players.set(self.players)
        for n in range(1, 6):
            game = Game.objects.create(
                match=self.match, n_game=n, score=3 if n < 3 else 2, winner="Local",
                player_1_local=self.players[2 * n - 2], player_2_local=self.players[2 * n - 1],
            )
            Result.objects.create(game=game, set1_local="6", set1_visiting="2", set2_local="6",
                                  set2_visiting="3", set3_local="0", set3_visiting="0")
        self.client.login(username="admin", password="pass-12345")

    def test_closing_match_confirms_match_and_games(self):
        self.client.post(reverse("close_match", args=[self.match.public_id]))
        self.match.refresh_from_db()
        self.assertFalse(self.match.draft_mode)
        self.assertEqual(self.match.result_points, "12/0")
        self.assertFalse(self.match.games.filter(draft_mode=True).exists())


class DrawResultTests(TestCase):
    def test_draw_uses_the_field_choice(self):
        """Un 6-6 se guarda como «EMPATE», el valor de las opciones, y se muestra como «Empate»."""
        from match.views import determine_match_result
        self.assertEqual(determine_match_result(6, 6), "EMPATE")
        self.assertIn("EMPATE", dict(Match.POSSIBLE_RESULT))
        match = Match(result=determine_match_result(6, 6))
        self.assertEqual(match.get_result_display(), "Empate")


class MatchesAndCallsTests(TestCase):
    client_class = TeamClient

    def setUp(self):
        from core.models import Membership
        from penalty.models import Penalty
        from players.models import current_season
        self.Penalty = Penalty
        self.user = User.objects.create_user("admin", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", self.user)
        self.viewer = User.objects.create_user("viewer", password="pass-12345")
        Membership.objects.create(user=self.viewer, club=self.club, role=Membership.MEMBER)
        self.rival = Team.objects.create(club=self.club, name="Rival", location="X", in_group=True)
        start = int(current_season()[:4])
        self.current = Match.objects.create(club=self.club, local=self.club.own_team, visiting=self.rival,
                                            start_date=datetime.date(start, 10, 1))
        self.old = Match.objects.create(club=self.club, local=self.club.own_team, visiting=self.rival,
                                        start_date=datetime.date(start - 2, 10, 1))
        self.zoe = Player.objects.create(club=self.club, name="Zoe", last_name="Z")
        self.ana = Player.objects.create(club=self.club, name="Ana", last_name="A")
        self.gone = Player.objects.create(club=self.club, name="Bea", last_name="B", in_team=False)
        self.client.login(username="admin", password="pass-12345")

    def test_match_list_defaults_to_current_season(self):
        response = self.client.get(reverse("list_match"))
        self.assertEqual([m.id for m in response.context["matches"]], [self.current.id])
        response = self.client.get(reverse("list_match"), {"season": "all"})
        self.assertEqual(len(response.context["matches"]), 2)

    def test_match_list_orders_same_day_by_time(self):
        """Mismo día: las 12:30 antes que las 18:00 y los sin hora al final; en jugados, la hora más tardía primero."""
        day = datetime.date.today() + datetime.timedelta(days=3)
        mk = lambda **kw: Match.objects.create(club=self.club, local=self.club.own_team, visiting=self.rival, **kw)
        evening = mk(start_date=day, start_time=datetime.time(18, 0))
        no_time = mk(start_date=day)
        noon = mk(start_date=day, start_time=datetime.time(12, 30))
        response = self.client.get(reverse("list_match"), {"season": "all"})
        ids = [m.id for m in response.context["matches"]]
        self.assertEqual([i for i in ids if i in (noon.id, evening.id, no_time.id)], [noon.id, evening.id, no_time.id])
        past = datetime.date.today() - datetime.timedelta(days=5)
        kw = dict(draft_mode=False, start_date=past)
        morning = mk(start_time=datetime.time(10, 0), **kw)
        late = mk(start_time=datetime.time(20, 0), **kw)
        ids = [m.id for m in self.client.get(reverse("list_match"), {"season": "all"}).context["matches"]]
        self.assertLess(ids.index(late.id), ids.index(morning.id))

    def test_match_list_hides_far_future_unless_full_calendar(self):
        """Con el calendario cargado entero, el listado enseña vencidos y las próximas 2 semanas; el resto, con ?ver=todo."""
        today = datetime.date.today()
        near = Match.objects.create(club=self.club, local=self.club.own_team, visiting=self.rival,
                                    start_date=today + datetime.timedelta(days=10))
        far = Match.objects.create(club=self.club, local=self.club.own_team, visiting=self.rival,
                                   start_date=today + datetime.timedelta(days=80))
        response = self.client.get(reverse("list_match"), {"season": "all"})
        ids = [m.id for m in response.context["matches"]]
        self.assertIn(near.id, ids)
        self.assertNotIn(far.id, ids)
        self.assertEqual(response.context["hidden_far"], 1)
        self.assertEqual([m["n"] for m in response.context["far_months"]], [1])
        self.assertContains(response, "1 más programado")
        self.assertContains(response, "Ver el calendario completo")
        full = self.client.get(reverse("list_match"), {"season": "all", "ver": "todo"})
        self.assertIn(far.id, [m.id for m in full.context["matches"]])
        self.assertContains(full, "Ver solo las próximas semanas")
        # Al buscar por rival se ve todo
        found = self.client.get(reverse("list_match"), {"rival": "Rival"})
        self.assertIn(far.id, [m.id for m in found.context["matches"]])

    def test_match_list_season_selector_and_draws(self):
        """Chips con la temporada actual activa, «Todas» con ?season=all, la temporada de cada
        partido a la vista y los empates en el resumen."""
        self.old.draft_mode = False
        self.old.result = "EMPATE"
        self.old.save()
        response = self.client.get(reverse("list_match"))
        chips = response.context["season_chips"]
        self.assertTrue(chips[0]["active"])
        self.assertEqual(chips[0]["label"], self.current.season)
        self.assertTrue(response.context["season_all"]["url"].endswith("?season=all"))
        self.assertContains(response, f"Temporada {self.current.season}")

        response = self.client.get(reverse("list_match"), {"season": "all", "page": "1"})
        self.assertTrue(response.context["season_all"]["active"])
        self.assertEqual(response.context["summary"]["drawn"], 1)
        self.assertNotIn("page=", response.context["season_chips"][0]["url"])
        self.assertContains(response, 'class="z-fixture z-fixture--closed is-draw"')

        # Una temporada que no existe se ignora y manda la última elegida en la sesión («Todas»)
        response = self.client.get(reverse("list_match"), {"season": "1999-2000"})
        self.assertEqual(response.context["selected_season"], "all")
        self.client.get(reverse("list_match"), {"season": self.current.season})
        response = self.client.get(reverse("list_match"), {"season": "1999-2000"})
        self.assertEqual(response.context["selected_season"], self.current.season)

    def test_match_list_cards_show_points_state_and_call(self):
        """Cada tarjeta lleva los puntos de cada lado, el estado en palabras y, si está
        pendiente, cuántos convocados tiene."""
        from match.views import split_points
        self.assertEqual(split_points("5/7"), ("5", "7"))
        self.assertEqual(split_points("7-5"), ("7", "5"))
        self.assertEqual(split_points("NONE"), (None, None))

        self.old.draft_mode = False
        self.old.result = "Victoria Local"
        self.old.result_points = "9/3"
        self.old.save()
        self.current.start_date = datetime.date.today() + datetime.timedelta(days=3)
        self.current.save()
        Call.objects.create(match=self.current).players.set([self.zoe, self.ana])
        response = self.client.get(reverse("list_match"), {"season": "all"})
        cards = {m.id: m for m in response.context["matches"]}
        self.assertEqual((cards[self.old.id].local_points, cards[self.old.id].visiting_points), ("9", "3"))
        self.assertEqual(cards[self.current.id].called, 2)
        self.assertTrue(cards[self.current.id].upcoming)
        self.assertContains(response, "Victoria")
        self.assertContains(response, "Convocatoria abierta")
        self.assertContains(response, "2 apuntados")
        self.assertContains(response, "Ver enfrentamiento")

    def test_match_list_search_for_older_seasons(self):
        """Con más de tres temporadas aparece el buscador; la antigua elegida sale como chip activo."""
        start = int(self.current.season[:4])
        for years_ago in (1, 3, 4):
            Match.objects.create(club=self.club, local=self.club.own_team, visiting=self.rival,
                                 start_date=datetime.date(start - years_ago, 10, 1))
        oldest = f"{start - 4}-{start - 3}"
        response = self.client.get(reverse("list_match"))
        self.assertIn(oldest, response.context["season_search"])
        self.assertEqual(len(response.context["season_chips"]), 3)
        self.assertContains(response, f'<option value="{response.context["all_seasons"]}">Todas</option>')
        response = self.client.get(reverse("list_match"), {"season": oldest})
        self.assertEqual([c["label"] for c in response.context["season_chips"] if c["active"]], [oldest])
        self.assertEqual(len(response.context["matches"]), 1)

    def test_match_list_search_and_rival_filter(self):
        """Buscar por nombre o elegir rival busca en todas las temporadas si no se indica una."""
        other = Team.objects.create(club=self.club, name="Pádel Tomares", location="Tomares", in_group=True)
        tomares = Match.objects.create(club=self.club, local=other, visiting=self.club.own_team,
                                       start_date=self.old.start_date)
        friendly = Match.objects.create(club=self.club, local=self.club.own_team, start_date=self.current.start_date,
                                        match_type=Match.AMISTOSO, rival_name="Amigos FC")
        response = self.client.get(reverse("list_match"))
        self.assertEqual(response.context["rivals"], ["Amigos FC", "Pádel Tomares", "Rival"])

        response = self.client.get(reverse("list_match"), {"rival": "Rival"})
        self.assertEqual({m.id for m in response.context["matches"]}, {self.current.id, self.old.id})
        self.assertTrue(response.context["season_all"]["active"])
        self.assertIn("rival=Rival", response.context["page_extra"])

        response = self.client.get(reverse("list_match"), {"q": "tomar"})
        self.assertEqual([m.id for m in response.context["matches"]], [tomares.id])
        response = self.client.get(reverse("list_match"), {"q": "amigos"})
        self.assertEqual([m.id for m in response.context["matches"]], [friendly.id])
        # Con temporada elegida, el filtro se queda en ella.
        response = self.client.get(reverse("list_match"), {"rival": "Rival", "season": self.current.season})
        self.assertEqual([m.id for m in response.context["matches"]], [self.current.id])
        response = self.client.get(reverse("list_match"), {"q": "nadie"})
        self.assertContains(response, "Ningún enfrentamiento coincide con la búsqueda.")
        # Un rival que no existe se ignora.
        response = self.client.get(reverse("list_match"), {"rival": "Otro club"})
        self.assertEqual(response.context["rival"], "")

    def test_match_list_type_filter(self):
        """El tipo (competitivos / amistosos / uno concreto) se combina con temporada y rival y se conserva al paginar."""
        friendly = Match.objects.create(club=self.club, local=self.club.own_team, start_date=self.current.start_date,
                                        match_type=Match.AMISTOSO, rival_name="Amigos FC")
        reto = Match.objects.create(club=self.club, local=self.club.own_team, visiting=self.rival,
                                    start_date=self.current.start_date, match_type=Match.RETO)
        ids = lambda **params: {m.id for m in self.client.get(
            reverse("list_match"), {"season": self.current.season, **params}).context["matches"]}
        self.assertEqual(ids(), {self.current.id, friendly.id, reto.id})
        self.assertEqual(ids(match_type="amistoso"), {friendly.id})
        self.assertEqual(ids(match_type="competitivo"), {self.current.id, reto.id})
        self.assertEqual(ids(match_type="reto"), {reto.id})
        self.assertEqual(ids(match_type="competitivo", season="all", rival="Rival"), {self.current.id, self.old.id, reto.id})
        self.assertEqual(ids(match_type="amistoso", rival="Rival"), set())
        self.assertEqual(ids(match_type="inventado"), {self.current.id, friendly.id, reto.id})
        response = self.client.get(reverse("list_match"), {"match_type": "amistoso"})
        self.assertIn("match_type=amistoso", response.context["page_extra"])
        self.assertTrue(response.context["filtering"])
        self.assertContains(response, 'aria-current="page">Amistosos')

    def test_call_roster_shows_pairs_and_substitutes(self):
        """La ficha lista a los convocados con su pareja (P1, P2...) y marca como suplentes a los demás."""
        from core.models import UserPreference
        UserPreference.objects.update_or_create(user=self.user, defaults={"match_stage_view": False})
        players = [Player.objects.create(club=self.club, name=f"P{i}", last_name="X") for i in range(3)]
        call = Call.objects.create(match=self.current, draft_mode=False)
        call.players.set(players)
        Game.objects.create(match=self.current, n_game=1, player_1_local=players[0], player_2_local=players[1])
        response = self.client.get(reverse("call_for_match", args=[self.current.public_id]))
        roster = {p.name: p for p in response.context["convocados"]}
        self.assertEqual(roster["P0"].pair_n, 1)
        self.assertEqual(roster["P0"].partner, players[1])
        self.assertIsNone(roster["P2"].pair_n)
        self.assertContains(response, "Suplente")
        self.assertContains(response, "Fases del enfrentamiento")

    def test_call_players_are_alphabetical_and_current(self):
        response = self.client.get(reverse("create_call", args=[self.current.public_id]))
        self.assertEqual([p.name for p in response.context["players"]], ["Ana", "Zoe"])

    def test_penalties_only_for_current_players(self):
        call = Call.objects.create(match=self.current, draft_mode=False)
        call.players.set([self.ana])
        response = self.client.get(reverse("view_call_log", args=[call.public_id]))
        self.assertEqual([p.name for p in response.context["players"]], ["Ana", "Zoe"])

        # Zoe no está convocada pero sí en el equipo: se la puede sancionar; Bea ya no está.
        self.client.post(reverse("create_penalty", args=[call.public_id]), {"players": [self.zoe.id, self.gone.id], "kind": "late"})
        self.assertEqual(list(self.Penalty.objects.values_list("player__name", flat=True)), ["Zoe"])

    def test_warnings_view_is_admin_only(self):
        call = Call.objects.create(match=self.current, draft_mode=False)
        self.Penalty.objects.create(player=self.ana, call=call, reason="Advertencia")
        response = self.client.get(reverse("warnings_statistics"))
        self.assertEqual(response.context["total"], 1)
        # Una temporada desconocida se ignora y se muestra la actual
        self.assertEqual(self.client.get(reverse("warnings_statistics"), {"season": "1999-2000"}).context["total"], 1)

        self.client.login(username="viewer", password="pass-12345")
        self.assertEqual(self.client.get(reverse("warnings_statistics")).status_code, 403)

    def test_manage_roster_updates_many_players_at_once(self):
        self.client.post(reverse("manage_roster"), {
            "team": self.club.public_id, "join": [self.gone.id], "leave": [self.zoe.id]})
        states = dict(Player.objects.values_list("name", "in_team"))
        self.assertEqual(states, {"Ana": True, "Bea": True, "Zoe": False})

        self.client.login(username="viewer", password="pass-12345")
        self.client.post(reverse("manage_roster"), {"team": self.club.public_id, "leave": [self.ana.id, self.gone.id]})
        self.assertEqual(Player.objects.filter(in_team=True).count(), 2)


import io
import json

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction

from match import scoring


class PadelScoringTests(TestCase):
    def ok(self, s1, s2, s3=(None, None)):
        return scoring.validate_padel_result(s1, s2, s3)[1]

    def bad(self, s1, s2, s3=(None, None)):
        with self.assertRaises(ValidationError):
            scoring.validate_padel_result(s1, s2, s3)

    def test_valid_results(self):
        self.assertEqual(self.ok((6, 3), (6, 4)), "local")
        self.assertEqual(self.ok((7, 6), (7, 5)), "local")
        self.assertEqual(self.ok((3, 6), (6, 7)), "visiting")
        self.assertEqual(self.ok((6, 3), (4, 6), (6, 2)), "local")
        self.assertEqual(self.ok((6, 3), (4, 6), (8, 10)), "visiting")   # super tie-break
        self.assertEqual(self.ok((6, 3), (4, 6), (12, 10)), "local")
        self.assertEqual(self.ok((6, 3), (6, 4), (0, 0)), "local")        # 0-0 = no jugado

    def test_invalid_results(self):
        self.bad((6, 5), (6, 4))          # 6-5 no existe
        self.bad((7, 3), (6, 4))          # 7 solo con 5 o 6
        self.bad((6, 6), (6, 4))
        self.bad((None, None), (6, 4))    # falta el set 1
        self.bad((6, 3), (6, 4), (6, 2))  # set 3 sin necesidad
        self.bad((6, 3), (4, 6))          # falta el set 3
        self.bad((6, 3), (4, 6), (10, 9)) # super tie-break sin 2 de diferencia
        self.bad((6, 3), (4, 6), (13, 10))
        self.bad((6, 3), (4, 6), (8, 7))


class RetiredScoringTests(TestCase):
    def winner(self, s1, s2=(None, None), s3=(None, None)):
        return scoring.validate_retired_result(s1, s2, s3)[1]

    def bad(self, s1, s2=(None, None), s3=(None, None)):
        with self.assertRaises(ValidationError):
            scoring.validate_retired_result(s1, s2, s3)

    def test_incomplete_result_gives_winner(self):
        self.assertEqual(self.winner((7, 5), (3, 0)), "local")
        self.assertEqual(self.winner((7, 5), (2, 3)), "local")          # gana el set completo
        self.assertEqual(self.winner((3, 1)), "local")                   # lesión en el primer set
        self.assertEqual(self.winner((6, 3), (3, 6), (1, 2)), "visiting")  # sets 1-1 y gana el tercero a medias
        sets, _ = scoring.validate_retired_result((7, 5), (3, 0), (0, 0))
        self.assertEqual(sets, [(7, 5), (3, 0), (None, None)])

    def test_filled_count_marks_the_sets_that_were_not_played(self):
        entered = ((6, 4), (3, 2), (None, None))
        completed, _ = scoring.complete_retired_result(*entered, injured="local")  # 6-4 / 3-6 / 0-6
        self.assertEqual(scoring.filled_count(entered, completed), 2)
        done, _ = scoring.complete_retired_result((6, 3), (2, 1), (None, None), injured="visiting")  # 6-3 / 6-1
        self.assertEqual(scoring.filled_count(((6, 3), (2, 1), (None, None)), done), 1)
        self.assertEqual(scoring.filled_count(((6, 3), (6, 4), (None, None)), ((6, 3), (6, 4), (None, None))), 0)

    def test_invalid_retired_results(self):
        self.bad((None, None), (None, None))      # nada jugado
        self.bad((3, 1), (6, 2))                  # set 1 a medias con otro set después
        self.bad((None, None), (3, 1))            # falta el set 1
        self.bad((6, 3), (6, 4), (1, 0))          # set 3 con el partido decidido
        self.bad((3, 3))                          # empatado, no se sabe quién iba ganando


class LineupTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("admin", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", self.user)
        rival = Team.objects.create(club=self.club, name="Rival", location="X", in_group=True)
        self.players = [Player.objects.create(club=self.club, name=f"P{i}", last_name="X", snp_score=i) for i in range(10)]
        self.match = Match.objects.create(club=self.club, local=rival, visiting=self.club.own_team,
                                          start_date=datetime.date(2025, 10, 1))
        self.call = Call.objects.create(match=self.match, draft_mode=False)
        self.call.players.set(self.players)
        self.client.login(username="admin", password="pass-12345")

    def lineup(self, n=5, games=None):
        data = [{"player1Id": self.players[2 * i].id, "player2Id": self.players[2 * i + 1].id} for i in range(n)]
        for item, g in zip(data, games or []):
            item["gameId"] = g.id
        return json.dumps(data)

    def test_incomplete_lineup_saves_nothing(self):
        self.client.post(reverse("create_game", args=[self.match.public_id]), {"ordered_games": self.lineup(3)})
        self.assertEqual(self.match.games.count(), 0)

    def test_creating_twice_does_not_duplicate(self):
        url = reverse("create_game", args=[self.match.public_id])
        self.client.post(url, {"ordered_games": self.lineup()})
        response = self.client.post(url, {"ordered_games": self.lineup()})
        self.assertRedirects(response, reverse("edit_games_match", args=[self.match.public_id]), fetch_redirect_response=False)
        self.assertEqual(sorted(self.match.games.values_list("n_game", flat=True)), [1, 2, 3, 4, 5])
        # El club juega como visitante: las parejas van en ese lado y el orden fija los puntos
        g1 = self.match.games.get(n_game=1)
        self.assertIsNone(g1.player_1_local)
        self.assertEqual([g.score for g in self.match.games.order_by("n_game")], [3, 3, 2, 2, 2])

    def test_repeated_player_is_rejected(self):
        data = json.loads(self.lineup())
        data[1]["player1Id"] = data[0]["player1Id"]
        self.client.post(reverse("create_game", args=[self.match.public_id]), {"ordered_games": json.dumps(data)})
        self.assertEqual(self.match.games.count(), 0)

    def test_edit_reorders_without_breaking_uniqueness(self):
        self.client.post(reverse("create_game", args=[self.match.public_id]), {"ordered_games": self.lineup()})
        games = list(self.match.games.order_by("n_game"))
        data = json.loads(self.lineup(games=games))
        data.reverse()  # el último pasa a ser el partido 1
        self.client.post(reverse("edit_games_match", args=[self.match.public_id]), {"ordered_games": json.dumps(data)})
        games[4].refresh_from_db()
        self.assertEqual((games[4].n_game, games[4].score), (1, 3))
        self.assertEqual(self.match.games.count(), 5)

    def test_database_rejects_duplicate_game_numbers(self):
        Game.objects.create(match=self.match, n_game=1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Game.objects.create(match=self.match, n_game=1)

    def test_result_views_validate_and_block_second_result(self):
        self.client.post(reverse("create_game", args=[self.match.public_id]), {"ordered_games": self.lineup()})
        game = self.match.games.get(n_game=1)
        url = reverse("create_result", args=[game.public_id])
        bad = {"set1_local": "6", "set1_visiting": "5", "set2_local": "6", "set2_visiting": "4"}
        self.assertIn("errors", self.client.post(url, bad).context)
        good = {"set1_local": "3", "set1_visiting": "6", "set2_local": "6", "set2_visiting": "4",
                "set3_local": "8", "set3_visiting": "10"}
        self.client.post(url, good)
        game.refresh_from_db()
        self.assertEqual(game.winner, "Visitante")
        self.assertRedirects(self.client.get(url), reverse("edit_result", args=[game.public_id]), fetch_redirect_response=False)
        self.assertEqual(Result.objects.filter(game=game).count(), 1)


    def test_retired_flag_saves_incomplete_result(self):
        from core.models import UserPreference
        UserPreference.objects.update_or_create(user=self.user, defaults={"match_stage_view": False})
        self.client.post(reverse("create_game", args=[self.match.public_id]), {"ordered_games": self.lineup()})
        game = self.match.games.get(n_game=1)
        url = reverse("create_result", args=[game.public_id])
        data = {"set1_local": "7", "set1_visiting": "5", "set2_local": "3", "set2_visiting": "0"}
        self.assertIn("errors", self.client.post(url, data).context)   # sin el check no vale
        self.assertIn("errors", self.client.post(url, {**data, "retired": "on"}).context)  # falta la pareja lesionada
        # Normativa SNP 15.10: se completan los juegos para la pareja sana.
        self.client.post(url, {**data, "retired": "on", "injured_side": "visiting"})
        game.refresh_from_db()
        self.assertEqual(game.winner, "Local")
        result = Result.objects.get(game=game)
        self.assertTrue(result.retired)
        self.assertEqual(result.sets()[:2], [(7, 5), (6, 0)])
        self.assertEqual(result.filled_sets, 1)  # el 3-0 a medias se completó a 6-0: ese set no se jugó
        self.assertContains(self.client.get(reverse("call_for_match", args=[self.match.public_id])), "Lesión")


class FixDuplicateGamesCommandTests(TestCase):
    def test_dry_run_without_duplicates_changes_nothing(self):
        # Con la restricción ya migrada no se pueden crear duplicados; el caso con duplicados
        # reales se ha probado sobre una base de datos con el esquema anterior.
        user = User.objects.create_user("a", password="x")
        club = create_club("Club A", "Sevilla", user)
        rival = Team.objects.create(club=club, name="Rival", location="X", in_group=True)
        m = Match.objects.create(club=club, local=club.own_team, visiting=rival, start_date=datetime.date(2025, 10, 1))
        g = Game.objects.create(match=m, n_game=1)
        out = io.StringIO()
        call_command("fix_duplicate_games", "--dry-run", stdout=out)
        self.assertIn("0 partidos", out.getvalue())
        self.assertTrue(Game.objects.filter(pk=g.pk).exists())


class CreateMatchTests(TestCase):
    client_class = TeamClient

    def setUp(self):
        self.user = User.objects.create_user("admin", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", self.user)
        self.rival = Team.objects.create(club=self.club, name="Rival", location="X", in_group=True)
        self.client.force_login(self.user)
        self.url = reverse("create_match")

    def test_form_uses_custom_date_picker(self):
        response = self.client.get(self.url)
        self.assertContains(response, "data-datepicker")
        self.assertContains(response, "js/date-picker.js")

    def test_creates_match_with_iso_date(self):
        response = self.client.post(self.url, {"local": self.club.own_team.id, "visiting": self.rival.id,
                                               "start_date": "2026-11-15"})
        match = Match.objects.get(club=self.club, start_date=datetime.date(2026, 11, 15))
        self.assertRedirects(response, reverse("call_for_match", args=[match.public_id]))

    def test_report_scope_defaults_to_profile_preference_and_can_be_chosen(self):
        page = self.client.get(self.url)
        self.assertContains(page, "Edita tus preferencias")
        self.assertContains(page, reverse("my_profile"))
        self.assertEqual(page.context["form"].initial["report_scope"], "todos")
        self.client.post(reverse("my_profile"), {"report_scope": "competitivos"})
        page = self.client.get(self.url)
        self.assertEqual(page.context["form"].initial["report_scope"], "competitivos")
        data = {"local": self.club.own_team.id, "visiting": self.rival.id, "start_date": "2026-11-15"}
        self.client.post(self.url, data)  # sin enviar el campo: la preferencia
        self.assertEqual(Match.objects.get().report_scope, "competitivos")
        self.client.post(self.url, {**data, "start_date": "2026-11-16", "report_scope": "todos"})
        self.assertEqual(Match.objects.get(start_date=datetime.date(2026, 11, 16)).report_scope, "todos")

    def test_invalid_report_scope_is_rejected(self):
        response = self.client.post(self.url, {"local": self.club.own_team.id, "visiting": self.rival.id,
                                               "start_date": "2026-11-15", "report_scope": "nada"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Match.objects.exists())

    def test_missing_date_shows_error_instead_of_crashing(self):
        response = self.client.post(self.url, {"local": self.club.own_team.id, "visiting": self.rival.id})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Fecha no válida")
        self.assertFalse(Match.objects.exists())


class CreateMatchOwnTeamTests(TestCase):
    """El equipo del capitán (equipo propio del club) tiene que jugar como local o visitante."""
    client_class = TeamClient

    def setUp(self):
        self.user = User.objects.create_user("admin", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", self.user)
        self.own = self.club.own_team
        self.rival = Team.objects.create(club=self.club, name="Rival", location="X", in_group=True)
        self.other = Team.objects.create(club=self.club, name="Otro", location="Y", in_group=True)
        self.client.force_login(self.user)
        self.url = reverse("create_match")

    def post(self, local, visiting):
        return self.client.post(self.url, {"local": local.id, "visiting": visiting.id, "start_date": "2026-11-15"})

    def test_match_between_two_rivals_is_rejected(self):
        response = self.post(self.rival, self.other)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "tiene que jugar el enfrentamiento")
        self.assertFalse(Match.objects.exists())

    def test_own_team_as_visiting_is_allowed(self):
        response = self.post(self.rival, self.own)
        match = Match.objects.get()
        self.assertRedirects(response, reverse("call_for_match", args=[match.public_id]),
                             fetch_redirect_response=False)
        self.assertEqual((match.local, match.visiting, match.club), (self.rival, self.own, self.club))

    def test_same_team_twice_is_rejected(self):
        self.post(self.own, self.own)
        self.assertFalse(Match.objects.exists())

    def test_own_team_is_selectable_even_if_not_in_group(self):
        Team.objects.filter(pk=self.own.pk).update(in_group=False)
        self.post(self.own, self.rival)
        self.assertTrue(Match.objects.filter(local=self.own).exists())

    def test_rival_choices_only_include_group_teams(self):
        outside = Team.objects.create(club=self.club, name="Fuera SL", location="X", in_group=False)
        Match.objects.create(club=self.club, local=self.own, visiting=outside, start_date=datetime.date(2026, 1, 1))
        response = self.client.get(self.url)
        rivals = set(response.context["form"].fields["rival"].queryset)
        self.assertIn(self.rival, rivals)
        self.assertNotIn(outside, rivals)
        self.assertNotIn(self.own, rivals)

    def test_form_preselects_own_team_as_local(self):
        response = self.client.get(self.url)
        self.assertEqual(response.context["form"].initial["local"], self.own.pk)

    def test_team_from_another_club_is_rejected(self):
        other_user = User.objects.create_user("b", password="pass-12345")
        foreign = Team.objects.create(club=create_club("Club B", "Madrid", other_user), name="Ajeno", location="Z",
                                      in_group=True)
        response = self.post(self.own, foreign)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Match.objects.exists())

class CreateMatchTypeTests(TestCase):
    client_class = TeamClient

    def setUp(self):
        self.user = User.objects.create_user("admin", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", self.user)
        self.rival = Team.objects.create(club=self.club, name="Rival", location="X", in_group=True)
        self.client.force_login(self.user)
        self.data = {"local": self.club.own_team.id, "visiting": self.rival.id, "start_date": "2026-11-15"}

    def test_form_offers_match_types(self):
        response = self.client.get(reverse("create_match"))
        for label in ("Enfrentamiento", "Reto", "Play Off"):
            self.assertContains(response, label)

    def test_creates_match_with_type(self):
        self.client.post(reverse("create_match"), {**self.data, "match_type": Match.PLAYOFF})
        self.assertEqual(Match.objects.get(club=self.club).match_type, Match.PLAYOFF)

    def test_invalid_type_is_rejected(self):
        response = self.client.post(reverse("create_match"), {**self.data, "match_type": "amistoso"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Match.objects.exists())


class CreateFriendlyMatchTests(TestCase):
    """Modo Amistoso / Competitivo: un amistoso no tiene tipo (enfrentamiento, reto, play off)."""
    client_class = TeamClient

    def setUp(self):
        self.user = User.objects.create_user("admin", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", self.user)
        self.rival = Team.objects.create(club=self.club, name="Rival", location="X", in_group=True)
        self.client.force_login(self.user)
        self.url = reverse("create_match")
        self.data = {"local": self.club.own_team.id, "visiting": self.rival.id, "start_date": "2026-11-15"}

    def test_competitive_is_the_default_mode(self):
        response = self.client.get(self.url)
        self.assertEqual(response.context["form"]["mode"].value(), "competitivo")
        self.assertContains(response, "Amistoso")
        self.client.post(self.url, {**self.data, "match_type": Match.RETO})
        self.assertEqual(Match.objects.get().match_type, Match.RETO)

    def test_friendly_match_ignores_type(self):
        response = self.client.post(self.url, {**self.data, "mode": "amistoso", "match_type": Match.PLAYOFF})
        match = Match.objects.get()
        self.assertRedirects(response, reverse("call_for_match", args=[match.public_id]),
                             fetch_redirect_response=False)
        self.assertEqual(match.match_type, Match.AMISTOSO)
        self.assertTrue(match.is_friendly)

    def test_friendly_still_requires_own_team(self):
        other = Team.objects.create(club=self.club, name="Otro", location="Y", in_group=True)
        response = self.client.post(self.url, {**self.data, "local": other.id, "mode": "amistoso"})
        self.assertContains(response, "tiene que jugar el enfrentamiento")
        self.assertFalse(Match.objects.exists())

    def test_type_select_does_not_offer_friendly(self):
        form = self.client.get(self.url).context["form"]
        self.assertNotIn(Match.AMISTOSO, dict(form.fields["match_type"].choices))

    def test_team_cards_show_selected_team_and_photos(self):
        response = self.client.get(self.url)
        self.assertContains(response, "data-rival-open", count=1)
        self.assertContains(response, 'data-photo=""')
        self.assertEqual(response.context["form"].local_team, self.club.own_team)
        self.assertIsNone(response.context["form"].visiting_team)
        self.assertContains(response, "js/match-form.js")


class FriendlyManualRivalTests(TestCase):
    """Amistoso: el rival se escribe por su nombre; se une a un equipo existente o se crea uno fuera del grupo."""
    client_class = TeamClient

    def setUp(self):
        self.user = User.objects.create_user("admin", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", self.user)
        self.own = self.club.own_team
        self.client.force_login(self.user)
        self.url = reverse("create_match")
        self.data = {"mode": "amistoso", "own_side": "local", "rival_name": "  Pádel   Norte ",
                     "start_date": "2026-11-15"}

    def test_home_friendly_does_not_ask_for_a_location(self):
        teams = Team.objects.count()
        response = self.client.post(self.url, self.data)
        match = Match.objects.get()
        self.assertRedirects(response, reverse("call_for_match", args=[match.public_id]),
                             fetch_redirect_response=False)
        self.assertEqual(Team.objects.count(), teams + 1)
        rival = match.visiting
        self.assertEqual((match.local, match.rival_name), (self.own, ""))
        self.assertEqual((rival.name, rival.in_group, rival.is_own, rival.location), ("Pádel Norte", False, False, ""))
        self.assertEqual((rival.gender, rival.country, rival.division),
                         (self.own.gender, self.own.country, self.own.division))
        self.assertEqual((match.match_type, match.neutral_venue, match.location),
                         (Match.AMISTOSO, False, self.own.location))
        self.assertEqual(match.rival_label, "Pádel Norte")

    def test_away_friendly_asks_for_the_location(self):
        response = self.client.post(self.url, {**self.data, "own_side": "visiting"})
        self.assertContains(response, "Escribe la localización del equipo rival")
        self.assertFalse(Match.objects.exists())
        self.client.post(self.url, {**self.data, "own_side": "visiting", "location": " Dos Hermanas "})
        match = Match.objects.get()
        self.assertEqual((match.local.name, match.local.location, match.visiting), ("Pádel Norte", "Dos Hermanas", self.own))
        self.assertEqual(match.location, "Dos Hermanas")

    def test_existing_team_warns_and_can_be_linked(self):
        for in_group in (True, False):
            with self.subTest(in_group=in_group):
                Team.objects.filter(name="padel norte").delete()
                old = Team.objects.create(club=self.club, name="padel norte", location="X", in_group=in_group,
                                          division=self.own.division)
                teams = Team.objects.count()
                response = self.client.post(self.url, self.data)
                self.assertContains(response, "Ya existe un equipo con un nombre igual o parecido")
                self.assertContains(response, 'name="rival_link"')
                self.assertNotContains(response, 'value="new"')  # igual nombre: solo se puede unir
                self.assertFalse(Match.objects.exists())
                self.client.post(self.url, {**self.data, "rival_link": str(old.pk)})
                self.assertEqual(Team.objects.count(), teams)
                match = Match.objects.get()
                self.assertEqual(match.visiting, old)
                match.delete()

    def test_same_name_cannot_be_created_again(self):
        Team.objects.create(club=self.club, name="padel norte", location="X", in_group=True, division=self.own.division)
        response = self.client.post(self.url, {**self.data, "rival_link": "new"})
        self.assertContains(response, "Ya existe un equipo con un nombre igual o parecido")
        self.assertFalse(Match.objects.exists())

    def test_similar_name_warns_and_a_new_team_can_still_be_created(self):
        Team.objects.create(club=self.club, name="CD Pádel Norte", location="X", in_group=False, division=self.own.division)
        teams = Team.objects.count()
        response = self.client.post(self.url, self.data)
        self.assertContains(response, "Ya existe un equipo con un nombre igual o parecido")
        self.assertContains(response, 'value="new"')
        self.assertEqual(Team.objects.count(), teams)
        self.client.post(self.url, {**self.data, "rival_link": "new"})
        self.assertEqual(Match.objects.get().visiting.name, "Pádel Norte")
        self.assertEqual(Team.objects.count(), teams + 1)

    def test_rival_name_is_required(self):
        response = self.client.post(self.url, {**self.data, "rival_name": "  "})
        self.assertContains(response, "Escribe el nombre del equipo rival")
        self.assertFalse(Match.objects.exists())

    def test_no_team_is_created_when_the_form_is_invalid(self):
        teams = Team.objects.count()
        self.client.post(self.url, {**self.data, "start_date": ""})
        self.assertEqual(Team.objects.count(), teams)

    def test_rival_cannot_be_named_like_own_team(self):
        response = self.client.post(self.url, {**self.data, "rival_name": self.own.name.lower()})
        self.assertContains(response, "no puede llamarse igual que tu equipo")
        self.assertFalse(Match.objects.exists())

    def test_form_suggests_existing_teams_but_ungrouped_rivals_are_not_pickable(self):
        self.client.post(self.url, self.data)
        rival = Match.objects.get().visiting
        response = self.client.get(self.url)
        self.assertContains(response, '<option value="Pádel Norte">')
        self.assertNotIn(rival, response.context["form"].fields["rival"].queryset)

    def test_competitive_match_ignores_typed_rival(self):
        rival = Team.objects.create(club=self.club, name="Rival", location="X", in_group=True)
        response = self.client.post(self.url, {"start_date": "2026-11-15", "mode": "competitivo",
                                               "local": self.own.id, "rival_name": "Pádel Norte"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Match.objects.exists())
        self.client.post(self.url, {**self.data, "mode": "competitivo", "local": self.own.id,
                                    "visiting": rival.id})
        match = Match.objects.get()
        self.assertEqual((match.visiting, match.rival_name), (rival, ""))

    def test_friendly_against_group_team_still_works(self):
        rival = Team.objects.create(club=self.club, name="Rival", location="X", in_group=True)
        self.client.post(self.url, {"mode": "amistoso", "start_date": "2026-11-15", "local": self.own.id,
                                    "visiting": rival.id})
        match = Match.objects.get()
        self.assertEqual((match.visiting, match.rival_name, match.match_type), (rival, "", Match.AMISTOSO))

    def test_legacy_name_only_friendly_still_shows(self):
        match = Match.objects.create(club=self.club, local=self.own, rival_name="Pádel Norte",
                                     match_type=Match.AMISTOSO, start_date=datetime.date(2026, 11, 15))
        call = Call.objects.create(match=match)
        for url in (reverse("list_match"), reverse("call_for_match", args=[match.public_id]), reverse("home")):
            with self.subTest(url=url):
                self.assertContains(self.client.get(url), "Pádel Norte")
        self.assertEqual(str(call), f"{self.own.name} vs Pádel Norte")


class PlayOffNeutralVenueTests(TestCase):
    """Play Off de la SNP: sede neutral, sin local ni visitante, con el rival escrito por su nombre."""
    client_class = TeamClient

    def setUp(self):
        self.user = User.objects.create_user("admin", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", self.user)
        self.own = self.club.own_team
        self.client.force_login(self.user)
        self.url = reverse("create_match")
        self.data = {"mode": "competitivo", "match_type": "playoff", "own_side": "visiting",
                     "rival_name": "Pádel Norte", "location": "Club Sede, Madrid", "start_date": "2026-11-15"}

    def test_playoff_is_neutral_whatever_side_is_sent(self):
        self.client.post(self.url, self.data)
        match = Match.objects.get()
        self.assertTrue(match.neutral_venue)
        self.assertEqual(match.match_type, Match.PLAYOFF)
        self.assertEqual((match.local, match.visiting.name, match.visiting.in_group), (self.own, "Pádel Norte", False))
        self.assertEqual((match.location, match.visiting.location), ("Club Sede, Madrid", ""))
        self.assertIsNone(match.venue_side)

    def test_playoff_always_asks_for_the_location(self):
        response = self.client.post(self.url, {**self.data, "location": " "})
        self.assertContains(response, "Escribe la localización de la sede")
        self.assertFalse(Match.objects.exists())
        self.assertEqual(Team.objects.filter(name="Pádel Norte").count(), 0)

    def test_playoff_warns_when_the_rival_exists_and_links_it(self):
        old = Team.objects.create(club=self.club, name="Pádel Norte", location="X", in_group=False,
                                  division=self.own.division)
        response = self.client.post(self.url, self.data)
        self.assertContains(response, "Ya existe un equipo con un nombre igual o parecido")
        self.assertFalse(Match.objects.exists())
        self.client.post(self.url, {**self.data, "rival_link": str(old.pk)})
        match = Match.objects.get()
        self.assertEqual((match.visiting, match.neutral_venue), (old, True))
        self.assertEqual(Team.objects.filter(name="Pádel Norte").count(), 1)

    def test_playoff_against_group_team_still_works(self):
        rival = Team.objects.create(club=self.club, name="Rival", location="X", in_group=True)
        self.client.post(self.url, {"mode": "competitivo", "match_type": "playoff", "rival": rival.id,
                                    "location": "Sede", "start_date": "2026-11-15"})
        match = Match.objects.get()
        self.assertTrue(match.neutral_venue)
        self.assertEqual((match.local, match.visiting), (self.own, rival))

    def test_other_types_keep_their_side(self):
        rival = Team.objects.create(club=self.club, name="Rival", location="X", in_group=True)
        self.client.post(self.url, {"mode": "competitivo", "match_type": "reto", "own_side": "visiting",
                                    "rival": rival.id, "start_date": "2026-11-15"})
        match = Match.objects.get()
        self.assertFalse(match.neutral_venue)
        self.assertEqual((match.local, match.visiting), (rival, self.own))

    def test_pages_do_not_show_local_or_visitante(self):
        self.client.post(self.url, self.data)
        match = Match.objects.get()
        html = self.client.get(reverse("call_for_match", args=[match.public_id])).content.decode()
        self.assertIn("Pádel Norte", html)
        self.assertNotIn("<small>Local", html)
        self.assertNotIn("<small>Visitante", html)

    def test_form_shows_neutral_layout_for_playoff(self):
        response = self.client.get(self.url)
        self.assertContains(response, 'data-neutral-types="playoff"')


class EditMatchDateTests(TestCase):
    """Cambio de fecha de un partido ya creado."""

    def setUp(self):
        self.user = User.objects.create_user("admin", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", self.user)
        self.rival = Team.objects.create(club=self.club, name="Rival", location="X", in_group=True)
        self.match = Match.objects.create(club=self.club, local=self.club.own_team, visiting=self.rival,
                                          start_date=datetime.date(2026, 3, 1))
        self.client.force_login(self.user)
        self.url = reverse("edit_match_date", args=[self.match.public_id])

    def test_changes_date_and_recalculates_season(self):
        self.assertEqual(self.match.season, "2025-2026")
        response = self.client.post(self.url, {"start_date": "2026-11-15"})
        self.assertRedirects(response, reverse("call_for_match", args=[self.match.public_id]))
        self.match.refresh_from_db()
        self.assertEqual(self.match.start_date, datetime.date(2026, 11, 15))
        self.assertEqual(self.match.season, "2026-2027")

    def test_form_shows_time_field_with_current_value(self):
        Match.objects.filter(pk=self.match.pk).update(start_time=datetime.time(20, 30))
        self.assertContains(self.client.get(self.url), 'name="start_time"')
        self.assertContains(self.client.get(self.url), 'value="20:30"')

    def test_changes_time_keeping_date(self):
        self.client.post(self.url, {"start_date": "2026-03-01", "start_time": "19:15"})
        self.match.refresh_from_db()
        self.assertEqual(self.match.start_time, datetime.time(19, 15))
        self.assertEqual(self.match.start_date, datetime.date(2026, 3, 1))

    def test_time_can_be_cleared(self):
        Match.objects.filter(pk=self.match.pk).update(start_time=datetime.time(20, 30))
        self.client.post(self.url, {"start_date": "2026-03-01", "start_time": ""})
        self.match.refresh_from_db()
        self.assertIsNone(self.match.start_time)

    def test_changes_location_only_in_match(self):
        self.client.post(self.url, {"start_date": "2026-03-01", "location": "  Pista   Nueva "})
        self.match.refresh_from_db()
        self.assertEqual(self.match.location, "Pista Nueva")
        self.club.own_team.refresh_from_db()
        self.rival.refresh_from_db()
        self.assertEqual(self.club.own_team.location, "Sevilla")
        self.assertEqual(self.rival.location, "X")

    def test_changing_location_does_not_touch_other_matches(self):
        other = Match.objects.create(club=self.club, local=self.club.own_team, visiting=self.rival,
                                     start_date=datetime.date(2026, 4, 1))
        self.client.post(self.url, {"start_date": "2026-03-01", "location": "Pista Nueva"})
        other.refresh_from_db()
        self.assertEqual(other.location, "Sevilla")

    def test_missing_location_keeps_current(self):
        Match.objects.filter(pk=self.match.pk).update(location="Pista Vieja")
        self.client.post(self.url, {"start_date": "2026-03-02"})
        self.match.refresh_from_db()
        self.assertEqual(self.match.location, "Pista Vieja")

    def test_form_shows_location_field(self):
        self.assertContains(self.client.get(self.url), 'name="location"')

    def test_neutral_match_requires_location(self):
        Match.objects.filter(pk=self.match.pk).update(neutral_venue=True, location="Sede")
        response = self.client.post(self.url, {"start_date": "2026-03-01", "location": ""})
        self.assertContains(response, "Escribe la localización de la sede.")
        self.match.refresh_from_db()
        self.assertEqual(self.match.location, "Sede")

    def test_invalid_time_shows_error(self):
        response = self.client.post(self.url, {"start_date": "2026-03-01", "start_time": "25:99"})
        self.assertContains(response, "Hora no válida")
        self.match.refresh_from_db()
        self.assertIsNone(self.match.start_time)

    def test_invalid_date_shows_error(self):
        response = self.client.post(self.url, {"start_date": "15/11/2026"})
        self.assertContains(response, "Fecha no válida")
        self.match.refresh_from_db()
        self.assertEqual(self.match.start_date, datetime.date(2026, 3, 1))

    def test_closed_match_cannot_change_date(self):
        Match.objects.filter(pk=self.match.pk).update(draft_mode=False)
        self.client.post(self.url, {"start_date": "2026-11-15"})
        self.match.refresh_from_db()
        self.assertEqual(self.match.start_date, datetime.date(2026, 3, 1))

    def test_other_club_cannot_change_date(self):
        other = User.objects.create_user("other", password="pass-12345")
        create_club("Club B", "Madrid", other)
        self.client.force_login(other)
        self.client.post(self.url, {"start_date": "2026-11-15"})
        self.match.refresh_from_db()
        self.assertEqual(self.match.start_date, datetime.date(2026, 3, 1))

    def test_link_shown_only_while_open(self):
        page = self.client.get(reverse("call_for_match", args=[self.match.public_id]))
        self.assertContains(page, self.url)
        Match.objects.filter(pk=self.match.pk).update(draft_mode=False)
        page = self.client.get(reverse("call_for_match", args=[self.match.public_id]))
        self.assertNotContains(page, self.url)


class PendingCloseLabelTests(TestCase):
    """Etiqueta de la tarjeta: «Pdt. cerrar acta» con todos los resultados puestos, «Sin resultado» si falta alguno."""

    def setUp(self):
        self.user = User.objects.create_user("admin", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", self.user)
        rival = Team.objects.create(club=self.club, name="Rival", location="X", in_group=True)
        self.match = Match.objects.create(club=self.club, local=self.club.own_team, visiting=rival,
                                          start_date=datetime.date(2020, 1, 10))
        self.client.force_login(self.user)

    def _games(self, with_results):
        for n in range(1, 6):
            game = Game.objects.create(match=self.match, n_game=n)
            if n <= with_results:
                Result.objects.create(game=game, set1_local="6", set1_visiting="2", set2_local="6", set2_visiting="3")

    def test_all_results_shows_pending_close(self):
        self._games(5)
        page = self.client.get(reverse("list_match"), {"season": "all"})
        self.assertContains(page, "Acta por cerrar")
        self.assertNotContains(page, "Faltan")

    def test_missing_results_says_how_many(self):
        self._games(4)
        page = self.client.get(reverse("list_match"), {"season": "all"})
        self.assertContains(page, "Falta 1 resultado")
        self.assertNotContains(page, "Acta por cerrar")

    def test_no_games_says_next_step(self):
        page = self.client.get(reverse("list_match"), {"season": "all"})
        self.assertContains(page, "Por convocar")
