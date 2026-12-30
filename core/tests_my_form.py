"""Pruebas de «Mi forma»: cálculo, quién la ve en el Inicio y el botón Ocultar / Mostrar."""
import datetime

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from call.models import Call
from core.models import UserPreference
from core.services import create_club
from data_analyse import my_form
from match.models import Game, Match
from players.models import Player, SnpScoreHistory, current_season
from team.models import Team

User = get_user_model()
PASSWORD = "pass-12345-x"


class MyFormBase(TestCase):
    """Club con un capitán sin jugador y un jugador (``me``) enlazado a su cuenta."""

    def setUp(self):
        self.captain = User.objects.create_user("captain", password=PASSWORD, email="captain@example.com")
        self.club = create_club("Club A", "Sevilla", self.captain)
        self.user = User.objects.create_user("jugador", password=PASSWORD, email="jugador@example.com")
        from core.models import Membership
        Membership.objects.create(user=self.user, club=self.club, role=Membership.MEMBER)
        self.me = Player.objects.create(club=self.club, name="Ana", last_name="Alpha", user=self.user, snp_score=436)
        self.mate = Player.objects.create(club=self.club, name="Bea", last_name="Beta")
        self.rival = Team.objects.create(club=self.club, name="Rival", location="X", in_group=True)
        self.day = datetime.date.today()

    def play(self, won, match_type=Match.ENFRENTAMIENTO, called=True, days_ago=1, season=None):
        """Un enfrentamiento cerrado con un partido de ``me`` y ``mate``."""
        match = Match.objects.create(
            club=self.club, local=self.club.own_team, visiting=self.rival, draft_mode=False, match_type=match_type,
            start_date=self.day - datetime.timedelta(days=days_ago), season=season or current_season(),
            result="Victoria Local" if won else "Victoria Visitante")
        Game.objects.create(match=match, n_game=1, score=3, winner="Local" if won else "Visitante", draft_mode=False,
                            player_1_local=self.me, player_2_local=self.mate)
        if called:
            Call.objects.create(match=match, draft_mode=False).players.add(self.me)
        return match


class SameBalanceAsStatisticsTests(MyFormBase):
    """EST-006: con los filtros por defecto, el balance de Inicio es el de Estadísticas › Jugador."""

    def test_default_statistics_match_my_form(self):
        self.play(True, days_ago=2)
        self.play(False, days_ago=1)
        self.play(True, match_type=Match.AMISTOSO, days_ago=3)  # los amistosos no cuentan en ninguno
        self.play(True, days_ago=400, season="2020-2021")  # ni otras temporadas (el defecto es la actual)
        form = my_form.my_form(self.club, self.me)
        self.client.login(username="jugador", password=PASSWORD)
        stats = self.client.get(reverse("player_statistics"), {"player": self.me.public_id}).context["s"]
        self.assertEqual((form["wins"], form["losses"]), (stats["wins"], stats["losses"]))
        self.assertEqual((form["wins"], form["losses"]), (1, 1))


class CalculationTests(MyFormBase):
    def test_empty_without_games(self):
        data = my_form.my_form(self.club, self.me)
        self.assertTrue(data["empty"])
        self.assertEqual(data["last"], [])

    def test_last_five_run_and_season_balance(self):
        for days, won in enumerate([True, True, True, True, True, False, True], start=1):  # del más reciente al más antiguo
            self.play(won, days_ago=days)
        data = my_form.my_form(self.club, self.me)
        self.assertEqual(len(data["last"]), 5)
        self.assertEqual(data["run"], ("V", 5))
        self.assertEqual((data["wins"], data["losses"], data["win_pct"]), (6, 1, 86))
        self.assertEqual((data["called"], data["played"]), (7, 7))

    def test_losing_run(self):
        self.play(True, days_ago=3)
        self.play(False, days_ago=2)
        self.play(False, days_ago=1)
        self.assertEqual(my_form.my_form(self.club, self.me)["run"], ("D", 2))

    def test_friendlies_do_not_count(self):
        self.play(True, match_type=Match.AMISTOSO)
        data = my_form.my_form(self.club, self.me)
        self.assertTrue(data["empty"])
        self.assertEqual(data["called"], 0)

    def test_called_but_not_played(self):
        match = self.play(True)
        Game.objects.filter(match=match).update(player_1_local=self.mate, player_2_local=None, player_1_visiting=None)
        self.play(True, days_ago=2)
        data = my_form.my_form(self.club, self.me)
        self.assertEqual((data["called"], data["played"]), (2, 1))

    def test_not_signed_up_does_not_count(self):
        self.play(True, called=False)
        self.play(True, days_ago=2)
        data = my_form.my_form(self.club, self.me)
        self.assertEqual((data["called"], data["played"], data["played_pct"]), (1, 1, 100))

    def test_calls_count_every_closed_call_of_the_season(self):
        """Todas las convocatorias cerradas, con su estado: jugada, apuntado sin jugar y sin apuntarse."""
        self.play(True)
        bench = self.play(True, days_ago=2)
        Game.objects.filter(match=bench).update(player_1_local=self.mate, player_2_local=None)
        out = self.play(True, called=False, days_ago=3)
        Game.objects.filter(match=out).update(player_1_local=self.mate, player_2_local=None)
        Call.objects.create(match=out, draft_mode=False)
        still_open = self.play(True, days_ago=4)
        Match.objects.filter(pk=still_open.pk).update(draft_mode=True)
        self.play(True, match_type=Match.AMISTOSO, days_ago=5)
        calls = my_form.my_form(self.club, self.me)["calls"]
        self.assertEqual([calls[k] for k in ("total", "played", "bench", "out")], [3, 1, 1, 1])
        self.assertEqual(sum(len(m["states"]) for m in calls["months"]), 3)
        self.assertEqual(calls["by_competition"], [])

    def test_calls_only_while_in_the_team(self):
        self.play(True, days_ago=1)
        self.play(True, days_ago=5)
        self.me.left_on = self.day - datetime.timedelta(days=3)
        self.assertEqual(my_form.my_form(self.club, self.me)["calls"]["total"], 1)
        self.me.left_on, self.me.joined_season = None, "2090-2091"
        self.assertEqual(my_form.my_form(self.club, self.me)["calls"]["total"], 0)

    def test_calls_by_month_keeps_the_months_without_calls(self):
        day = datetime.date
        calls = my_form._calls_by_month([(day(2026, 12, 3), "out"), (day(2026, 12, 9), "played"), (day(2027, 2, 1), "bench")])
        self.assertEqual([(m["date"], m["states"]) for m in calls["months"]],
                         [(day(2026, 12, 1), ["played", "out"]), (day(2027, 1, 1), []), (day(2027, 2, 1), ["bench"])])
        self.assertEqual((calls["total"], calls["month_max"]), (3, 2))
        self.assertEqual(my_form._calls_by_month([])["months"], [])

    def test_ring_arc_and_played_percentage(self):
        self.play(True, days_ago=2)
        self.play(False)
        data = my_form.my_form(self.club, self.me)
        self.assertEqual(data["win_arc"], round(my_form.RING_LENGTH / 2, 1))
        self.assertEqual(data["played_pct"], 100)

    def test_everything_is_this_season_only(self):
        self.play(True, days_ago=400, season="2020-2021")
        self.play(False)
        data = my_form.my_form(self.club, self.me)
        self.assertEqual(data["last"], [False])
        self.assertEqual(data["run"], ("D", 1))
        self.assertEqual((data["wins"], data["losses"]), (0, 1))

    def test_player_card_form_is_this_season_oldest_first(self):
        from django.urls import reverse
        self.play(True, days_ago=400, season="2020-2021")
        self.play(True, days_ago=3)
        self.play(False, days_ago=1)
        self.client.login(username="captain", password=PASSWORD)
        response = self.client.get(reverse("player_statistics"), {"player": self.me.public_id})
        self.assertEqual(response.context["s"]["form"], [True, False])

    def test_snp_delta_and_line(self):
        for days, score in ((20, 412), (10, 420), (1, 436)):
            SnpScoreHistory.objects.create(player=self.me, date=self.day - datetime.timedelta(days=days), score=score)
        snp = my_form.my_form(self.club, self.me)["snp"]
        # Última actualización (436) menos la anterior (420), no menos la primera de los 30 días.
        self.assertEqual(snp["delta"], 16)
        chart = snp["chart"]
        # Escalonada: salida, (horizontal + salto) por cada cambio y tramo final hasta hoy.
        self.assertEqual(len(chart["line"].split()), 1 + 2 * 2 + 1)
        self.assertEqual((chart["high"], chart["low"]), (436, 412))
        # Sin actualización anterior a los 30 días, el eje empieza en la primera que hay.
        self.assertEqual((chart["start"], chart["end"]), (self.day - datetime.timedelta(days=20), self.day))
        self.assertEqual(chart["dot"]["x"], 100)
        self.assertEqual([p["score"] for p in chart["points"]], [412, 420, 436])

    def test_snp_chart_carries_the_value_from_before_the_window(self):
        SnpScoreHistory.objects.create(player=self.me, date=self.day - datetime.timedelta(days=45), score=400)
        SnpScoreHistory.objects.create(player=self.me, date=self.day - datetime.timedelta(days=3), score=430)
        snp = my_form.my_form(self.club, self.me)["snp"]
        chart = snp["chart"]
        self.assertEqual(chart["start"], self.day - datetime.timedelta(days=30))
        self.assertEqual(snp["delta"], 30)
        # El valor de partida (400) abre la línea y solo la actualización de dentro del periodo es un punto.
        self.assertTrue(chart["line"].startswith("0.0,"))
        self.assertEqual([p["score"] for p in chart["points"]], [430])
        self.assertEqual((chart["high"], chart["low"]), (430, 400))

    def test_snp_chart_with_no_change_is_a_flat_line(self):
        SnpScoreHistory.objects.create(player=self.me, date=self.day - datetime.timedelta(days=60), score=436)
        chart = my_form.my_form(self.club, self.me)["snp"]["chart"]
        ys = {pt.split(",")[1] for pt in chart["line"].split()}
        self.assertEqual(ys, {"40.0"})
        self.assertEqual(chart["points"], [])

    def test_snp_chart_needs_more_than_one_day_of_history(self):
        SnpScoreHistory.objects.create(player=self.me, date=self.day, score=436)
        snp = my_form.my_form(self.club, self.me)["snp"]
        self.assertIsNone(snp["chart"])
        self.assertIsNone(snp["delta"])

    def test_snp_without_history_has_no_delta_and_without_score_is_none(self):
        snp = my_form.my_form(self.club, self.me)["snp"]
        self.assertIsNone(snp["delta"])
        self.assertIsNone(snp["chart"])
        Player.objects.filter(pk=self.me.pk).update(snp_score=None)
        self.me.refresh_from_db()
        self.assertIsNone(my_form.my_form(self.club, self.me)["snp"])


class HomeTests(MyFormBase):
    def test_linked_player_sees_the_card(self):
        self.play(True)
        self.client.login(username="jugador", password=PASSWORD)
        page = self.client.get(reverse("home"))
        self.assertContains(page, "Mi forma")
        self.assertContains(page, "Ocultar")
        self.assertContains(page, reverse("player_statistics") + "?en=snp&amp;player=" + self.me.public_id)
        self.assertNotContains(page, "Ver mi ficha")

    def test_empty_state_message(self):
        self.client.login(username="jugador", password=PASSWORD)
        self.assertContains(self.client.get(reverse("home")), "Todavía no has jugado ningún partido competitivo")

    def test_unlinked_account_does_not_see_it(self):
        self.client.login(username="captain", password=PASSWORD)
        page = self.client.get(reverse("home"))
        self.assertNotContains(page, "Mi forma")
        self.assertNotContains(page, "Mostrar mi forma")

    def test_hide_and_show_again(self):
        self.play(True)
        self.client.login(username="jugador", password=PASSWORD)
        self.client.post(reverse("toggle_my_form"), {"hide": "1"})
        self.assertTrue(UserPreference.my_form_is_hidden(self.user))
        page = self.client.get(reverse("home"))
        self.assertNotContains(page, 'id="my-form-title"')
        self.assertContains(page, "Mostrar mi forma")
        self.client.post(reverse("toggle_my_form"), {"hide": "0"})
        self.assertFalse(UserPreference.my_form_is_hidden(self.user))
        self.assertContains(self.client.get(reverse("home")), 'id="my-form-title"')

    def test_hiding_only_affects_the_user(self):
        self.client.login(username="jugador", password=PASSWORD)
        self.client.post(reverse("toggle_my_form"), {"hide": "1"})
        self.assertFalse(UserPreference.my_form_is_hidden(self.captain))

    def test_css_numbers_use_a_dot_even_in_spanish(self):
        """El anillo y la gráfica pintan números en CSS/SVG: con coma decimal no valdrían."""
        self.play(True, days_ago=2)
        self.play(True, days_ago=3)
        self.play(False)
        for days, score in ((20, 412), (1, 436)):
            SnpScoreHistory.objects.create(player=self.me, date=self.day - datetime.timedelta(days=days), score=score)
        self.client.login(username="jugador", password=PASSWORD)
        page = self.client.get(reverse("home"), headers={"accept-language": "es"}).content.decode()
        self.assertIn('stroke-dasharray="105.9 163.4"', page)
        self.assertRegex(page, r'left: \d+\.\d%')

    def test_toggle_needs_post_and_login(self):
        self.client.login(username="jugador", password=PASSWORD)
        self.assertEqual(self.client.get(reverse("toggle_my_form")).status_code, 405)
        self.client.logout()
        self.assertEqual(self.client.post(reverse("toggle_my_form"), {"hide": "1"}).status_code, 302)


class SeveralCompetitionsTests(MyFormBase):
    """Jugador en SNP y en LAPI: «Mi forma» suma las dos y no cambia con el espacio activo."""

    def setUp(self):
        super().setUp()
        from core.models import Membership
        other = User.objects.create_user("capi_lapi", password=PASSWORD, email="lapi@example.com")
        self.lapi = create_club("Club LAPI", "Sevilla", other, competition="lapi")
        Membership.objects.create(user=self.user, club=self.lapi, role=Membership.MEMBER)
        self.me_lapi = Player.objects.create(club=self.lapi, name="Ana", last_name="Alpha", user=self.user)
        self.mate_lapi = Player.objects.create(club=self.lapi, name="Cris", last_name="Gamma")
        self.rival_lapi = Team.objects.create(club=self.lapi, name="Rival L", location="X", in_group=True)

    def play_lapi(self, won, days_ago=1):
        """Un enfrentamiento LAPI cerrado con un partido de ``me_lapi``, convocado."""
        match = Match.objects.create(
            club=self.lapi, local=self.lapi.own_team, visiting=self.rival_lapi, draft_mode=False,
            start_date=self.day - datetime.timedelta(days=days_ago), season=current_season(),
            result="Victoria Local" if won else "Victoria Visitante")
        Game.objects.create(match=match, n_game=1, score=1, winner="Local" if won else "Visitante", draft_mode=False,
                            player_1_local=self.me_lapi, player_2_local=self.mate_lapi)
        Call.objects.create(match=match, draft_mode=False).players.add(self.me_lapi)

    def test_sums_both_competitions(self):
        self.play(True, days_ago=3)
        self.play_lapi(False, days_ago=2)
        self.play_lapi(True, days_ago=1)
        data = my_form.my_form(self.club, self.me, others=[self.me_lapi])
        self.assertEqual((data["wins"], data["losses"]), (2, 1))
        self.assertEqual([g["code"] for g in data["last_games"]], ["snp", "lapi", "lapi"])
        self.assertEqual((data["called"], data["played"]), (3, 3))
        rows = {r["code"]: (r["wins"], r["losses"], r["called"]) for r in data["by_competition"]}
        self.assertEqual(rows, {"snp": (1, 0, 1), "lapi": (1, 1, 2)})
        self.assertEqual([(c["code"], c["played"], c["total"]) for c in data["calls"]["by_competition"]], [("snp", 1, 1), ("lapi", 2, 2)])
        self.assertEqual(data["snp"]["score"], 436)  # puntos SNP del jugador de la SNP

    def test_home_card_does_not_follow_active_space(self):
        self.play(True, days_ago=2)
        self.play_lapi(True, days_ago=1)
        self.client.login(username="jugador", password=PASSWORD)
        from core.middleware import SESSION_KEY
        for club in (self.club, self.lapi):
            session = self.client.session
            session[SESSION_KEY] = club.id
            session.save()
            page = self.client.get(reverse("home"))
            self.assertEqual((page.context["my_form"]["wins"], page.context["my_form"]["called"]), (2, 2))
            self.assertEqual(page.context["form_player"], self.me)
            self.assertContains(page, "z-dot z-dot--lapi")
            self.assertContains(page, 'class="is-played"', count=2)  # un bloque por convocatoria
