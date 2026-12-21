"""
Espacios por competición (fase 1a): cada club guarda su competición, una cuenta tiene como mucho
un espacio por competición, se crea otro espacio desde el menú y el de LAPI juega con su ficha.
"""
from core.testing import TeamClient
import datetime
import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from call.models import Call
from core.competitions import LAPI, SNP, competition_for
from core.models import Club, Invitation, Membership
from core.services import club_of, create_club, free_competitions
from match.models import Match
from match.phase import phases_for
from players.models import Player
from team.forms import Teamform
from team.models import Team

User = get_user_model()
PASSWORD = "pass-12345-x"
LAPI_CLUB = {"competition": "lapi", "name": "Gladiadores LAPI", "location": "Sevilla", "gender": "M",
             "country": "ES", "division": "lapi_2", "player-name": "Ana", "player-last_name": "Ruiz",
             "snp-mode": "snp"}


class CompetitionOfClubTests(TestCase):
    """La ficha sale de la competición del club, también para sus enfrentamientos."""

    def setUp(self):
        self.user = User.objects.create_user("capi", password=PASSWORD)
        self.snp = create_club("Club SNP", "Sevilla", self.user)
        self.lapi = create_club("Club LAPI", "Sevilla", self.user, competition="lapi")

    def test_rules_follow_the_club(self):
        self.assertIs(competition_for(self.snp), SNP)
        self.assertIs(competition_for(self.lapi), LAPI)
        self.assertIs(self.lapi.rules, LAPI)
        match = Match.objects.create(club=self.lapi, local=self.lapi.own_team, visiting=self.lapi.own_team,
                                     start_date=datetime.date(2026, 11, 1))
        self.assertIs(competition_for(Match.objects.get(pk=match.pk)), LAPI)
        self.assertEqual(phases_for([match])[match.id].total_games, 3)
        self.assertEqual(phases_for([match])[match.id].min_call, 6)

    def test_existing_clubs_are_snp(self):
        self.assertEqual(Club.objects.get(pk=self.snp.pk).competition, "snp")


class LapiMatchCycleTests(TestCase):
    """Un enfrentamiento LAPI de principio a fin: 6 convocados, 3 parejas de 1 punto y acta 2-1."""

    def setUp(self):
        self.user = User.objects.create_user("capi", password=PASSWORD)
        self.club = create_club("Club LAPI", "Sevilla", self.user, competition="lapi")
        self.rival = Team.objects.create(club=self.club, name="Rival", location="X", in_group=True)
        self.players = [Player.objects.create(club=self.club, name=f"Jug{i:02d}", last_name="X") for i in range(7)]
        self.match = Match.objects.create(club=self.club, local=self.club.own_team, visiting=self.rival,
                                          start_date=datetime.date(2026, 10, 20))
        self.client.login(username="capi", password=PASSWORD)

    def test_full_cycle(self):
        pid = self.match.public_id
        self.client.post(reverse("create_call", args=[pid]), {"players": [p.id for p in self.players[:5]]})
        call = Call.objects.get(match=self.match)
        self.client.post(reverse("close_call", args=[pid]))
        call.refresh_from_db()
        self.assertTrue(call.draft_mode)
        call.players.set(self.players[:6])
        self.client.post(reverse("close_call", args=[pid]))
        self.assertFalse(Call.objects.get(match=self.match).draft_mode)

        page = self.client.get(reverse("create_game", args=[pid]))
        self.assertEqual(page.content.decode().count("data-slot "), 3)
        pairs = [{"player1Id": self.players[i].id, "player2Id": self.players[i + 1].id} for i in (0, 2, 4)]
        self.client.post(reverse("create_game", args=[pid]), {"ordered_games": json.dumps(pairs)})
        games = list(self.match.games.order_by("n_game"))
        self.assertEqual([g.score for g in games], [1, 1, 1])

        results = {}
        for g, (a, b) in zip(games, [(6, 2), (6, 3), (2, 6)]):
            results.update({f"g{g.n_game}_set1_local": str(a), f"g{g.n_game}_set1_visiting": str(b),
                            f"g{g.n_game}_set2_local": str(a), f"g{g.n_game}_set2_visiting": str(b)})
        self.client.post(reverse("enter_results", args=[pid]), {**results, "action": "close"})
        self.match.refresh_from_db()
        self.assertFalse(self.match.draft_mode)
        self.assertEqual(self.match.result_points, "2/1")


class OneSpacePerCompetitionTests(TestCase):
    """Un espacio por competición: se puede estar en SNP y en LAPI, pero no en dos SNP."""

    def setUp(self):
        self.captain = User.objects.create_user("capi", password=PASSWORD, email="capi@example.com")
        self.club = create_club("Gladiadores", "Sevilla", self.captain, gender="M", country="ES", division="500")
        self.client.login(username="capi", password=PASSWORD)

    def test_create_lapi_space_from_the_menu(self):
        home = self.client.get(reverse("home"))
        self.assertContains(home, "Añadir equipo")
        page = self.client.get(reverse("register_club") + "?competicion=lapi")
        # El título es genérico: la competición se elige en el selector (con LAPI ya marcada).
        self.assertContains(page, "<h1>Añadir equipo</h1>")
        self.assertContains(page, 'id="id_competition_lapi"')
        # La SNP, que ya tiene, sale desactivada y dice con qué equipo.
        self.assertContains(page, "Ya perteneces al equipo «Gladiadores» (Capitán) en esta competición.")
        self.assertContains(page, 'value="Gladiadores"')
        self.assertNotContains(page, 'value="snp" name="competition"')

        response = self.client.post(reverse("register_club"), LAPI_CLUB)
        space = Club.objects.get(name="Gladiadores LAPI")
        self.assertRedirects(response, reverse("home"), fetch_redirect_response=False)
        self.assertEqual(space.competition, "lapi")
        self.assertEqual(space.own_team.division, "lapi_2")
        # Sin cuenta SNP: el jugador del capitán se crea con el nombre escrito.
        self.assertTrue(Player.objects.filter(club=space, user=self.captain, name="Ana").exists())
        self.assertEqual(self.client.session["club_id"], space.id)
        self.assertEqual(club_of(self.captain, "snp"), self.club)
        self.assertEqual(club_of(self.captain, "lapi"), space)
        self.assertEqual(free_competitions(self.captain), [])

        # Con un equipo en cada competición ya no se ofrece crear otro: el menú dice que ya los tiene.
        home = self.client.get(reverse("home"))
        self.assertNotContains(home, "Añadir equipo")
        self.assertContains(home, "Ya tienes equipo en SNP y LAPI")
        self.assertRedirects(self.client.get(reverse("register_club")), reverse("home"), fetch_redirect_response=False)

    def test_division_must_belong_to_the_competition(self):
        response = self.client.post(reverse("register_club"), {**LAPI_CLUB, "division": "500"})
        self.assertContains(response, "Elige una división de LAPI")
        self.assertFalse(Club.objects.filter(name="Gladiadores LAPI").exists())

    def test_menu_lists_teams_without_switching(self):
        space = create_club("Gladiadores LAPI", "Sevilla", self.captain, competition="lapi")
        home = self.client.get(reverse("home"))
        # «Tus equipos» solo informa: cada equipo con su competición y su papel, sin formularios para cambiar.
        self.assertContains(home, "Tus equipos")
        self.assertContains(home, "dropdown-item-text z-team-item", count=2)
        self.assertContains(home, "z-comp-badge--lapi")
        self.assertNotContains(home, "Cambiar de espacio")
        self.assertNotContains(home, reverse("switch_club"))
        # La URL de cambio sigue funcionando (la usa el back-office).
        self.client.post(reverse("switch_club"), {"club_id": space.id})
        self.assertEqual(self.client.get(reverse("home")).context["current_club"], space)

    def test_invitation_to_another_competition_is_accepted(self):
        other = User.objects.create_user("otro", password=PASSWORD, email="otro@example.com")
        lapi = create_club("Otro LAPI", "Huelva", other, competition="lapi")
        invitation = Invitation.objects.create(club=lapi, created_by=other, reusable=True)
        page = self.client.get(reverse("invitation", args=[invitation.token]))
        self.assertContains(page, "Unirme como")
        self.assertContains(page, "z-comp-badge--lapi")
        self.client.post(reverse("invitation", args=[invitation.token]))
        self.assertTrue(Membership.objects.filter(user=self.captain, club=lapi).exists())

    def test_invitation_to_the_same_competition_is_refused(self):
        other = User.objects.create_user("otro", password=PASSWORD, email="otro@example.com")
        snp = create_club("Otro SNP", "Huelva", other)
        invitation = Invitation.objects.create(club=snp, created_by=other, reusable=True)
        page = self.client.get(reverse("invitation", args=[invitation.token]))
        self.assertContains(page, "solo se puede tener un equipo por competición")
        self.client.post(reverse("invitation", args=[invitation.token]))
        self.assertFalse(Membership.objects.filter(user=self.captain, club=snp).exists())


class LapiSpaceWithoutSnpTests(TestCase):
    """En un espacio LAPI no se ofrece nada de SNP y las divisiones son las de LAPI."""

    def setUp(self):
        self.captain = User.objects.create_user("capi", password=PASSWORD, email="capi@example.com")
        self.club = create_club("Club LAPI", "Sevilla", self.captain, competition="lapi", division="lapi_1")
        self.client.login(username="capi", password=PASSWORD)

    def test_home_and_club_have_no_snp(self):
        home = self.client.get(reverse("home"))
        self.assertNotContains(home, "Sincroniza tu equipo con SNP")
        self.assertNotContains(home, "Conectar SNP")
        self.assertContains(home, "Añade a tus jugadores")
        self.assertNotContains(self.client.get(reverse("club_home")), reverse("snp_account"))

    def test_team_divisions_are_lapi_ones(self):
        choices = [code for code, _label in Teamform(club=self.club).fields["division"].choices if code]
        self.assertEqual(choices, list(LAPI.divisions))
        snp_club = create_club("Club SNP", "Sevilla", User.objects.create_user("x", password=PASSWORD))
        choices = [code for code, _label in Teamform(club=snp_club).fields["division"].choices if code]
        self.assertEqual(choices, list(SNP.divisions))


class LapiLineupTests(TestCase):
    """En LAPI la alineación sugerida, la pantalla de parejas y el informe no usan puntos SNP ni orden."""

    def setUp(self):
        self.user = User.objects.create_user("capi", password=PASSWORD, email="capi@example.com")
        self.club = create_club("Club LAPI", "Sevilla", self.user, competition="lapi")
        self.rival = Team.objects.create(club=self.club, name="Rival", location="X", in_group=True)
        self.players = [Player.objects.create(club=self.club, name=f"Jug{i:02d}", last_name="X") for i in range(7)]
        self.match = Match.objects.create(club=self.club, local=self.club.own_team, visiting=self.rival,
                                          start_date=datetime.date(2026, 10, 20))
        self.call = Call.objects.create(match=self.match, draft_mode=False)
        self.call.players.set(self.players[:6])
        self.client.login(username="capi", password=PASSWORD)

    def test_win_probability_uses_lapi_points(self):
        from match import advisor
        self.assertAlmostEqual(advisor.win_probability([1, 1, 0], LAPI)[0], 1.0)
        self.assertAlmostEqual(advisor.win_probability([1, 0, 0], LAPI)[0], 0.0)
        self.assertEqual(advisor.win_probability([1, 1, 0], LAPI)[1], 2)

    def test_suggested_lineup_with_six_players(self):
        data = self.client.get(reverse("suggested_lineup", args=[self.match.public_id])).json()
        self.assertEqual(len(data["lineups"][0]["pairs"]), 3)
        self.assertNotIn("SNP", data["lineups"][0]["explanation"])
        self.assertIn("puntos esperados de 3", data["lineups"][0]["explanation"])

    def test_lineup_screen_has_no_points_nor_order(self):
        page = self.client.get(reverse("create_game", args=[self.match.public_id]))
        self.assertNotContains(page, "Orden de juego")
        self.assertNotContains(page, "data-lineup-ordered")
        self.assertNotContains(page, " pts")
        self.assertContains(page, "z-lineup--unordered")

    def test_not_enough_players_message_uses_competition_minimum(self):
        self.call.players.set(self.players[:4])
        self.call.draft_mode = False
        self.call.save()
        from match.report import build_report
        self.assertFalse(build_report(self.call)["enough_players"])

    def test_report_pdf_has_lapi_format(self):
        from reportlab.platypus import Paragraph
        from match.report import build_report
        from match.report_pdf import Layout, _register_fonts, _story
        _register_fonts()
        report = build_report(self.call)
        self.assertEqual(len(report["lineups"][0]["rows"]), 3)
        from reportlab.platypus import Table

        def paragraphs(flowables):
            """Los párrafos de la historia, también los de dentro de tablas y columnas."""
            for f in flowables:
                if isinstance(f, Paragraph):
                    yield f
                elif isinstance(f, Table):
                    for row in f._cellvalues:
                        for cell in row:
                            yield from paragraphs(cell if isinstance(cell, list) else [cell])

        text = " ".join(f.getPlainText() for f in paragraphs(_story(report, Layout())))
        self.assertNotIn("FORMATO SNP", text)
        self.assertIn("FORMATO LAPI", text)
        self.assertNotIn("al menos 10", text)
        from match.report_pdf import render_report
        self.assertTrue(render_report(report).startswith(b"%PDF"))


class LinkedPlayerNewSpaceTests(TestCase):
    """Al crear otro espacio, si la cuenta ya tiene jugador no se vuelve a pedir el nombre."""

    def setUp(self):
        self.captain = User.objects.create_user("capi", password=PASSWORD, email="capi@example.com")
        self.club = create_club("Gladiadores", "Sevilla", self.captain, player_name="Eduardo", player_last_name="Bus")
        self.client.login(username="capi", password=PASSWORD)

    def test_name_is_taken_from_the_linked_player(self):
        page = self.client.get(reverse("register_club") + "?competicion=lapi")
        self.assertContains(page, "Tu cuenta ya tiene el jugador")
        self.assertNotContains(page, 'name="player-name"')
        data = {k: v for k, v in LAPI_CLUB.items() if not k.startswith("player-")}
        self.client.post(reverse("register_club"), data)
        space = Club.objects.get(name="Gladiadores LAPI")
        player = Player.objects.get(club=space, user=self.captain)
        self.assertEqual((player.name, player.last_name), ("Eduardo", "Bus"))


class EmptyRosterWarningTests(TestCase):
    """Dar de baja al último jugador del equipo se permite, pero avisa."""
    client_class = TeamClient

    def setUp(self):
        self.captain = User.objects.create_user("capi", password=PASSWORD, email="capi@example.com")
        self.club = create_club("Gladiadores", "Sevilla", self.captain)
        Player.objects.filter(club=self.club).update(in_team=False)
        self.player = Player.objects.create(club=self.club, name="Solo", last_name="X", in_team=True)
        self.client.login(username="capi", password=PASSWORD)

    def test_warning_when_roster_becomes_empty(self):
        page = self.client.get(reverse("manage_roster"))
        self.assertContains(page, "Te quedarás sin jugadores en la plantilla.")
        response = self.client.post(reverse("manage_roster"), {"team": self.club.public_id, "leave": [self.player.pk]}, follow=True)
        self.player.refresh_from_db()
        self.assertFalse(self.player.in_team)
        self.assertContains(response, "Te has quedado sin jugadores en la plantilla.")
