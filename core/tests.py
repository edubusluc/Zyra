from core.testing import TeamClient
import datetime
import io
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from core.middleware import SESSION_KEY

from call.models import Call
from core.models import Club, Membership
from core.services import create_club
from match.models import Match, Game
from players.models import Player
from team.models import Team

User = get_user_model()


class ClubIsolationTests(TestCase):
    """Cada club solo ve y gestiona sus propios datos."""
    client_class = TeamClient

    def setUp(self):
        self.user_a = User.objects.create_user("admin_a", password="pass-a-12345")
        self.user_b = User.objects.create_user("admin_b", password="pass-b-12345")
        self.club_a = create_club("Club A", "Sevilla", self.user_a)
        self.club_b = create_club("Club B", "Madrid", self.user_b)

        self.player_a = Player.objects.create(club=self.club_a, name="Ana", last_name="Alpha")
        self.player_b = Player.objects.create(club=self.club_b, name="Bea", last_name="Beta")

        self.rival_a = Team.objects.create(club=self.club_a, name="Rival", location="X", in_group=True)
        self.rival_b = Team.objects.create(club=self.club_b, name="Rival", location="Y", in_group=True)

        self.match_a = Match.objects.create(
            club=self.club_a, local=self.club_a.own_team, visiting=self.rival_a,
            start_date=datetime.date(2025, 10, 1),
        )
        self.match_b = Match.objects.create(
            club=self.club_b, local=self.club_b.own_team, visiting=self.rival_b,
            start_date=datetime.date(2025, 10, 1),
        )

        self.client.login(username="admin_a", password="pass-a-12345")

    def test_create_club_sets_own_team_and_admin(self):
        self.assertEqual(self.club_a.own_team.name, "Club A")
        self.assertTrue(Membership.objects.get(user=self.user_a, club=self.club_a).is_admin)
        self.assertEqual(self.player_a.team, self.club_a.own_team)

    def test_lists_only_show_own_club_data(self):
        players = self.client.get(reverse("list_players")).context["players"]
        self.assertEqual([p.id for p in players], [self.player_a.id])

        teams = self.client.get(reverse("list_teams")).context["teams"]
        self.assertTrue(all(t.club_id == self.club_a.id for t in teams))

        matches = self.client.get(reverse("list_match"), {"season": "all"}).context["matches"]
        self.assertEqual([m.id for m in matches], [self.match_a.id])

    def test_foreign_objects_return_404(self):
        urls = [
            reverse("show_player", args=[self.player_b.public_id]),
            reverse("edit_player", args=[self.player_b.public_id]),
            reverse("edit_team", args=[self.rival_b.public_id]),
            reverse("call_for_match", args=[self.match_b.public_id]),
            reverse("create_call", args=[self.match_b.public_id]),
            reverse("delete_match", args=[self.match_b.public_id]),
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 404)

        response = self.client.get(reverse("player_statistics"), {"player": self.player_b.public_id})
        self.assertEqual(response.status_code, 404)

    def test_foreign_match_urls_return_404(self):
        """Ninguna URL de partido, convocatoria o resultado de otro club es accesible cambiando el id."""
        call_b = Call.objects.create(match=self.match_b)
        game_b = Game.objects.create(match=self.match_b, n_game=1)
        urls = [
            reverse("call_for_match", args=[self.match_b.public_id]),
            reverse("create_call", args=[self.match_b.public_id]),
            reverse("existing_call", args=[self.match_b.public_id]),
            reverse("close_call", args=[self.match_b.public_id]),
            reverse("delete_call", args=[self.match_b.public_id]),
            reverse("create_game", args=[self.match_b.public_id]),
            reverse("edit_games_match", args=[self.match_b.public_id]),
            reverse("close_match", args=[self.match_b.public_id]),
            reverse("delete_match", args=[self.match_b.public_id]),
            reverse("call_report", args=[self.match_b.public_id]),
            reverse("edit_call", args=[call_b.public_id]),
            reverse("closed_call", args=[call_b.public_id]),
            reverse("create_penalty", args=[call_b.public_id]),
            reverse("create_result", args=[game_b.public_id]),
            reverse("edit_result", args=[game_b.public_id]),
        ]
        # Estas solo aceptan POST: un GET da 405 sea de quien sea el partido (no desvela nada).
        post_only = {reverse("delete_call", args=[self.match_b.public_id]),
                     reverse("close_match", args=[self.match_b.public_id])}
        for url in urls:
            for method in ("get", "post"):
                with self.subTest(url=url, method=method):
                    expected = 405 if method == "get" and url in post_only else 404
                    self.assertEqual(getattr(self.client, method)(url).status_code, expected)

        # Nada del otro club ha cambiado
        self.assertTrue(Match.objects.filter(pk=self.match_b.pk, draft_mode=True).exists())
        self.assertTrue(Call.objects.filter(pk=call_b.pk).exists())

    def test_member_of_both_clubs_opens_matches_in_their_space(self):
        """Con los dos clubes, abrir un partido del otro cambia a ese club; la gestión sigue el rol de cada uno."""
        Membership.objects.create(user=self.user_a, club=self.club_b, role=Membership.MEMBER)
        self.assertEqual(self.client.get(reverse("call_for_match", args=[self.match_b.public_id])).status_code, 200)
        self.assertEqual(self.client.session[SESSION_KEY], self.club_b.id)
        # En el club B es miembro: no gestiona aunque sea capitán en A.
        self.assertEqual(self.client.get(reverse("create_call", args=[self.match_b.public_id])).status_code, 403)
        # Las vistas de gestión siguen al club del enfrentamiento: con B activo, el de A se gestiona y A pasa a ser el activo.
        self.assertEqual(self.client.get(reverse("create_call", args=[self.match_a.public_id])).status_code, 200)
        self.assertEqual(self.client.session[SESSION_KEY], self.club_a.id)

    def test_player_statistics_only_link_own_club_matches(self):
        """La tabla de partidos del jugador no incluye enfrentamientos de otro club."""
        self.match_a.draft_mode = False
        self.match_a.save()
        Game.objects.create(match=self.match_a, n_game=1, score=3, winner="Local", draft_mode=False,
                            player_1_local=self.player_a, player_2_local=self.player_a)
        # Dato corrupto: el jugador de A aparece en un partido de B
        Game.objects.create(match=self.match_b, n_game=1, score=3, winner="Local", draft_mode=False,
                            player_1_local=self.player_a, player_2_local=self.player_b)

        response = self.client.get(reverse("player_statistics"), {"player": self.player_a.public_id, "season": "2025-2026"})
        self.assertEqual([g["match_id"] for g in response.context["games"]], [self.match_a.id])
        self.assertNotContains(response, reverse("call_for_match", args=[self.match_b.public_id]))

    def test_player_statistics_only_lists_own_players(self):
        Match.objects.filter(pk=self.match_a.pk).update(draft_mode=False)  # con alguno cerrado hay selector
        response = self.client.get(reverse("player_statistics"))
        self.assertEqual(list(response.context["players"]), [self.player_a])

    def test_team_statistics_use_own_team(self):
        Match.objects.filter(pk=self.match_a.pk).update(draft_mode=False)
        response = self.client.get(reverse("team_statistics"))
        self.assertEqual(response.context["team"], self.club_a.own_team)
        self.assertEqual(response.context["total_matches"], 1)

    def test_created_objects_belong_to_active_club(self):
        self.client.post(reverse("create_player"), {
            "name": "Nuevo", "last_name": "Jugador", "position": "NONE", "skillfull_hand": "NONE",
        })
        player = Player.objects.get(name="Nuevo")
        self.assertEqual(player.club, self.club_a)
        self.assertEqual(player.team, self.club_a.own_team)

        self.client.post(reverse("create_team"), {"name": "Otro equipo", "location": "Z", "gender": "M", "country": "ES", "division": "500"})
        self.assertEqual(Team.objects.get(name="Otro equipo").club, self.club_a)

    def test_identical_team_is_rejected(self):
        self.rival_a.gender, self.rival_a.country = "M", "ES"
        self.rival_a.save()
        data = {"name": "rival", "location": "Z", "gender": "M", "country": "ES", "division": "500", "confirm_similar": "1"}
        response = self.client.post(reverse("create_team"), data)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Team.objects.filter(club=self.club_a, name__iexact="rival").count(), 1)

    def test_cannot_create_match_with_foreign_teams(self):
        response = self.client.post(reverse("create_match"), {
            "local": self.club_a.own_team.id, "visiting": self.rival_b.id, "start_date": "2025-11-01",
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Match.objects.filter(visiting=self.rival_b, club=self.club_a).exists())

    def test_match_requires_own_team(self):
        other = Team.objects.create(club=self.club_a, name="Otro", location="Z", in_group=True)
        self.client.post(reverse("create_match"), {
            "local": other.id, "visiting": self.rival_a.id, "start_date": "2025-11-01",
        })
        self.assertEqual(Match.objects.filter(club=self.club_a).count(), 1)

        self.client.post(reverse("create_match"), {
            "local": self.rival_a.id, "visiting": self.club_a.own_team.id, "start_date": "2025-11-01",
        })
        self.assertEqual(Match.objects.filter(club=self.club_a).count(), 2)

    def test_call_ignores_foreign_players(self):
        own = [self.player_a] + [Player.objects.create(club=self.club_a, name=f"P{i}", last_name="X") for i in range(9)]
        self.client.post(reverse("create_call", args=[self.match_a.public_id]), {
            "players": [p.id for p in own] + [self.player_b.id],
        })
        call = Call.objects.get(match=self.match_a)
        self.assertEqual(set(call.players.all()), set(own))

    def test_create_games_uses_own_side(self):
        players = [Player.objects.create(club=self.club_a, name=f"P{i}", last_name="X") for i in range(10)]
        call = Call.objects.create(match=self.match_a, draft_mode=False)
        call.players.set(players)

        ordered = [{"player1Id": players[i].id, "player2Id": players[i + 1].id} for i in range(0, 10, 2)]
        import json
        self.client.post(reverse("create_game", args=[self.match_a.public_id]), {"ordered_games": json.dumps(ordered)})
        games = Game.objects.filter(match=self.match_a)
        self.assertEqual(games.count(), 5)
        self.assertTrue(all(g.player_1_local and g.player_1_visiting is None for g in games))


class RolesAndClubSwitchTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("owner", password="pass-12345-x")
        self.viewer = User.objects.create_user("viewer", password="pass-12345-x")
        self.club = create_club("Club A", "Sevilla", self.owner)
        Membership.objects.create(user=self.viewer, club=self.club, role=Membership.MEMBER)

    def test_member_can_read_but_not_write(self):
        self.client.login(username="viewer", password="pass-12345-x")
        self.assertEqual(self.client.get(reverse("list_players")).status_code, 200)

        response = self.client.post(reverse("create_player"), {"name": "X", "last_name": "Y"})
        self.assertEqual(response.status_code, 403)
        self.assertTemplateUsed(response, "403.html")
        self.assertFalse(Player.objects.exists())
        self.assertEqual(self.client.get(reverse("club_members")).status_code, 403)

    def test_anonymous_is_redirected_to_login(self):
        response = self.client.get(reverse("list_players"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)
        self.assertEqual(self.client.get(reverse("home")).status_code, 200)

    def test_user_without_club(self):
        User.objects.create_user("lonely", password="pass-12345-x")
        self.client.login(username="lonely", password="pass-12345-x")
        self.assertRedirects(self.client.get(reverse("list_players")), reverse("no_club"))

    def test_switch_club(self):
        other = create_club("Club B", "Madrid", self.owner)
        Player.objects.create(club=other, name="Bea", last_name="Beta")
        self.client.login(username="owner", password="pass-12345-x")

        self.assertEqual(len(self.client.get(reverse("list_players")).context["players"]), 0)
        self.client.post(reverse("switch_club"), {"club_id": other.id})
        self.assertEqual(len(self.client.get(reverse("list_players")).context["players"]), 1)

    def test_cannot_switch_to_club_without_membership(self):
        stranger = User.objects.create_user("stranger", password="pass-12345-x")
        other = create_club("Club B", "Madrid", stranger)
        self.client.login(username="viewer", password="pass-12345-x")
        self.assertEqual(self.client.post(reverse("switch_club"), {"club_id": other.id}).status_code, 404)

    def test_last_admin_is_protected(self):
        self.client.login(username="owner", password="pass-12345-x")
        owner_membership = Membership.objects.get(user=self.owner, club=self.club)
        self.client.post(reverse("remove_member", args=[owner_membership.public_id]))
        self.assertTrue(Membership.objects.filter(pk=owner_membership.pk).exists())

    def test_register_club_creates_user_club_and_membership(self):
        response = self.client.post(reverse("register_club"), {
            "name": "Nuevo Club", "location": "Cádiz", "gender": "F", "country": "MX", "division": "1000",
            "username": "fundador", "email": "f@example.com",
            "password1": "Clave-Segura-123", "password2": "Clave-Segura-123",
            "player-name": "Ana", "player-last_name": "Ruiz",
        })
        self.assertRedirects(response, reverse("home"), fetch_redirect_response=False)
        club = Club.objects.get(name="Nuevo Club")
        self.assertTrue(Membership.objects.get(user__username="fundador", club=club).is_admin)
        self.assertEqual(club.own_team.name, "Nuevo Club")
        self.assertEqual((club.own_team.gender, club.own_team.country), ("F", "MX"))
        info = User.objects.get(username="fundador").signup_info
        self.assertEqual((info.method, info.platform), ("password", "web"))


    @override_settings(FIELD_ENCRYPTION_KEY="", SNP_IMPORT_INLINE=True)
    def test_register_club_with_snp_brings_the_team_and_asks_who_you_are(self):
        from unittest import mock
        from players.models import SnpAccount, SnpTeamImport
        team = [{"name": "ANA RUIZ PEREZ 500", "score": 40.0}, {"name": "LUIS GOMEZ SOTO", "score": 12.5}]
        with mock.patch("players.snp_import.scrape_scores", return_value=team):
            response = self.client.post(reverse("register_club"), {
                "name": "Club SNP", "location": "Cádiz", "gender": "M", "country": "ES", "division": "500",
                "username": "fundadora", "email": "s@example.com",
                "password1": "Clave-Segura-123", "password2": "Clave-Segura-123",
                "snp-mode": "snp", "snp-username": "capi", "snp-password": "secreto",
            })
        club = Club.objects.get(name="Club SNP")
        team_import = SnpTeamImport.objects.get(club=club)
        self.assertRedirects(response, reverse("complete_team_welcome", args=[team_import.public_id]),
                             fetch_redirect_response=False)
        self.assertEqual(SnpAccount.objects.get(club=club).username, "capi")
        self.assertEqual(team_import.status, SnpTeamImport.DONE)
        # Sin jugador del capitán: lo elige entre los traídos de SNP.
        self.assertEqual(sorted(Player.objects.filter(club=club).values_list("snp_score", flat=True)), [12.5, 40.0])
        self.assertFalse(Player.objects.filter(club=club, user__isnull=False).exists())
        page = self.client.get(response.url, follow=True)
        self.assertContains(page, "¿Quién eres en el equipo?")
        self.assertContains(page, "su posición ha quedado vacía")

        ana = Player.objects.get(club=club, name="Ana")
        self.client.post(reverse("link_player", args=[ana.public_id]))
        user = User.objects.get(username="fundadora")
        self.assertEqual(ana.__class__.objects.get(pk=ana.pk).user, user)
        self.assertEqual((user.first_name, user.last_name), ("Ana", "Ruiz Perez"))

    @override_settings(FIELD_ENCRYPTION_KEY="", SNP_IMPORT_INLINE=True)
    def test_register_club_with_snp_needs_credentials_and_shows_errors_on_failure(self):
        from unittest import mock
        from players.scraper import SnpScrapeError
        data = {
            "name": "Club SNP", "location": "Cádiz", "gender": "M", "country": "ES", "division": "500",
            "username": "fundadora", "email": "s@example.com",
            "password1": "Clave-Segura-123", "password2": "Clave-Segura-123",
            "snp-mode": "snp", "snp-username": "", "snp-password": "",
        }
        response = self.client.post(reverse("register_club"), data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Escribe tu usuario de SNP.")
        self.assertFalse(Club.objects.filter(name="Club SNP").exists())

        data.update({"snp-username": "capi", "snp-password": "mala"})
        error = SnpScrapeError("SNP no ha aceptado el usuario o la contraseña.", kind=SnpScrapeError.ACCOUNT)
        with mock.patch("players.snp_import.scrape_scores", side_effect=error):
            response = self.client.post(reverse("register_club"), data, follow=True)
        self.assertContains(response, "El usuario o la contraseña de SNP no son correctos")
        self.assertContains(response, "Corregir y reintentar")


class HomeTests(TestCase):
    """Portada: logo, próximo partido con ubicación y jugador/pareja en racha."""
    client_class = TeamClient

    def setUp(self):
        self.user = User.objects.create_user("admin", password="pass-12345")
        self.club = create_club("Club A", "Sevilla", self.user)
        self.own = self.club.own_team
        self.rival = Team.objects.create(club=self.club, name="Rival", location="Calle Real 1, Sevilla", in_group=True)
        self.today = datetime.date.today()
        self.client.login(username="admin", password="pass-12345")

    def test_anonymous_gets_landing(self):
        self.client.logout()
        self.assertTemplateUsed(self.client.get(reverse("home")), "landing.html")

    def test_landing_is_one_page_with_two_calls_to_action(self):
        """La portada es de una sola página: solo idioma y «Descargar» arriba, «Crear cuenta» e «Iniciar sesión»
        en el inicio y al final, sin la cápsula de navegación ni el botón de volver arriba."""
        self.client.logout()
        html = self.client.get(reverse("home")).content.decode()
        self.assertIn("z-landing-page", html)
        self.assertIn('class="z-l-top"', html)
        self.assertNotIn('class="z-header"', html)
        self.assertEqual(html.count(f'href="{reverse("register")}">Crear cuenta'), 2)
        self.assertEqual(html.count(f'href="{reverse("login")}">Iniciar sesión'), 2)
        for section in ("inicio", "convoca", "alinea", "analiza", "compite", "app", "dudas", "cuenta"):
            self.assertIn(f'id="{section}"', html)
            self.assertIn(f'href="#{section}"', html)
        # «Crear cuenta» cierra la portada: detrás solo queda el pie.
        self.assertLess(html.index('id="dudas"'), html.index('id="cuenta"'))
        self.assertNotIn("<section", html[html.index('id="cuenta"'):])
        self.assertNotIn("Volver arriba", html)
        english = self.client.get(reverse("home") + "?lang=en").content.decode()
        self.assertIn("Create account", english)
        self.assertIn(">Line up<", english)

    def test_login_is_split_panel_with_minimal_header_and_sample_names(self):
        """El inicio de sesión lleva solo idioma y «Descargar» arriba, y su vista previa y la portada usan nombres de muestra."""
        self.client.logout()
        html = self.client.get(reverse("login")).content.decode()
        self.assertIn("z-login-page", html)
        self.assertIn('class="z-l-top"', html)
        self.assertNotIn('class="z-header"', html)
        self.assertIn(f'class="z-l-back" href="{reverse("home")}"', html)
        self.assertIn("Zyra Club A", html)
        self.assertNotIn("Montaño", html)
        self.assertNotIn("Montaño", self.client.get(reverse("home")).content.decode())

    def test_landing_hides_secondary_texts_over_the_buttons_on_mobile(self):
        """Hasta 860 px los puntos, las etiquetas y «Desliza» se ocultan: si no, tapan «Crear cuenta» e «Iniciar sesión»."""
        css = Path(settings.BASE_DIR, "static", "landing.css").read_text(encoding="utf-8")
        mobile = css.split("@media (max-width: 860px) {", 1)[1]
        self.assertIn(".z-l-dots, .z-l-tag, .z-l-scroll { display: none; }", mobile)

    def test_landing_links_to_app_store(self):
        """La portada pública enlaza con la ficha de la app en la App Store, también en inglés."""
        self.client.logout()
        html = self.client.get(reverse("home")).content.decode()
        self.assertIn('href="https://apps.apple.com/es/app/zyra-p%C3%A1del-en-equipo/id6847764135"', html)
        self.assertIn("badge-es.svg", html)
        english = self.client.get(reverse("home") + "?lang=en").content.decode()
        self.assertIn("badge-en.svg", english)

    def test_match_copies_local_location(self):
        match = Match.objects.create(club=self.club, local=self.rival, visiting=self.own, start_date=self.today)
        self.assertEqual(match.location, "Calle Real 1, Sevilla")
        self.assertEqual(match.maps_url,
                         "https://www.google.com/maps/search/?api=1&query=Calle%20Real%201%2C%20Sevilla")

        # Es una copia: cambiar la sede del equipo no toca los partidos ya creados
        self.rival.location = "Otra sede"
        self.rival.save()
        match.refresh_from_db()
        self.assertEqual(match.location, "Calle Real 1, Sevilla")

    def test_create_match_view_copies_location(self):
        self.client.post(reverse("create_match"), {
            "local": self.rival.id, "visiting": self.own.id, "start_date": self.today.isoformat(),
        })
        self.assertEqual(Match.objects.get().location, "Calle Real 1, Sevilla")

    def test_fill_match_locations_command(self):
        match = Match.objects.create(club=self.club, local=self.rival, visiting=self.own, start_date=self.today)
        Match.objects.filter(pk=match.pk).update(location="")
        call_command("fill_match_locations", stdout=io.StringIO())
        match.refresh_from_db()
        self.assertEqual(match.location, "Calle Real 1, Sevilla")

    def test_next_match_is_first_from_today(self):
        Match.objects.create(club=self.club, local=self.own, visiting=self.rival,
                             start_date=self.today - datetime.timedelta(days=1))
        later = Match.objects.create(club=self.club, local=self.own, visiting=self.rival,
                                     start_date=self.today + datetime.timedelta(days=10))
        soon = Match.objects.create(club=self.club, local=self.rival, visiting=self.own,
                                    start_date=self.today + datetime.timedelta(days=3))
        other = create_club("Club B", "Madrid", User.objects.create_user("b", password="x"))
        Match.objects.create(club=other, local=other.own_team, visiting=other.own_team, start_date=self.today)

        response = self.client.get(reverse("home"))
        self.assertEqual(response.context["next_match"], soon)
        self.assertEqual(response.context["days_left"], 3)
        self.assertContains(response, soon.maps_url.replace("&", "&amp;"))
        self.assertNotEqual(response.context["next_match"], later)
        # El enfrentamiento es el bloque protagonista: indicador de días y los dos equipos.
        self.assertContains(response, 'class="z-next-match-days"')
        self.assertContains(response, "En 3 días")
        self.assertContains(response, "z-next-match-teams")

    def test_next_match_long_team_name_goes_to_two_lines(self):
        """Un nombre largo se parte en dos líneas y el tamaño común (--fit) sale de la línea más larga."""
        self.rival.name = "Sonridental Avanzza Padel"
        self.rival.save()
        self.own.name = "Los Gladiadores"
        self.own.save()
        Match.objects.create(club=self.club, local=self.rival, visiting=self.own,
                             start_date=self.today + datetime.timedelta(days=2))
        html = self.client.get(reverse("home")).content.decode()
        self.assertIn('style="--fit: 15"', html)
        self.assertIn('title="Sonridental Avanzza Padel">Sonridental<br>Avanzza Padel</span>', html)
        self.assertIn('title="Los Gladiadores">Los Gladiadores</span>', html)

    def test_home_deck_shows_next_matches_in_order(self):
        # Carrusel: el más cercano delante, el siguiente por detrás y un punto por tarjeta; solo la
        # semana natural (lunes a domingo) del más cercano.
        # Se parte del próximo lunes para que la prueba no dependa del día en que se ejecuta.
        monday = self.today + datetime.timedelta(days=7 - self.today.weekday())
        offsets = [(monday - self.today).days + k for k in (6, 0, 2)]
        for days in offsets + [(monday - self.today).days + 7, (monday - self.today).days + 14]:
            Match.objects.create(club=self.club, local=self.own, visiting=self.rival,
                                 start_date=self.today + datetime.timedelta(days=days))
        response = self.client.get(reverse("home"))
        upcoming = response.context["upcoming"]
        self.assertEqual([u["days_left"] for u in upcoming], sorted(offsets))
        self.assertEqual(response.context["next_match"], upcoming[0]["match"])
        html = response.content.decode()
        self.assertEqual(html.count("data-next-slide"), 3)
        self.assertEqual(html.count("data-next-dot"), 3)
        self.assertContains(response, "js/next-match-deck.js")
        self.assertIn("z-next-slide is-front", html)
        self.assertIn("z-next-slide is-next", html)

    def test_home_deck_empty_week_shows_next_week_with_matches(self):
        # Sin partidos esta semana, el carrusel enseña la siguiente semana con partidos.
        monday = self.today + datetime.timedelta(days=7 - self.today.weekday())
        for days in (15, 17, 22):
            Match.objects.create(club=self.club, local=self.own, visiting=self.rival,
                                 start_date=monday + datetime.timedelta(days=days))
        response = self.client.get(reverse("home"))
        dates = [u["match"].start_date for u in response.context["upcoming"]]
        self.assertEqual(dates, [monday + datetime.timedelta(days=15), monday + datetime.timedelta(days=17)])
        self.assertEqual(response.context["next_match"].start_date, dates[0])

    def test_home_pending_overdue_and_next_two_weeks_only(self):
        # «Pendiente»: lo vencido y lo de los próximos 14 días, de 3 en 3; lo más lejano queda fuera.
        Match.objects.create(club=self.club, local=self.own, visiting=self.rival,
                             start_date=self.today - datetime.timedelta(days=30))
        for days in (1, 5, 10, 14, 15, 60):
            Match.objects.create(club=self.club, local=self.own, visiting=self.rival,
                                 start_date=self.today + datetime.timedelta(days=days))
        response = self.client.get(reverse("home"))
        pages = response.context["pending_pages"]
        self.assertEqual([len(p["rows"]) for p in pages], [3, 2])
        self.assertTrue(pages[0]["rows"][0]["overdue"])
        self.assertEqual(response.context["pending_total"], 5)
        self.assertEqual(response.context["pending_far"], 2)
        self.assertContains(response, "data-pending-dot", count=2)
        self.assertContains(response, "js/pending-pages.js")
        self.assertContains(response, "Ver el calendario completo")

    def test_home_pending_far_matches_hidden_but_overdue_kept(self):
        Match.objects.create(club=self.club, local=self.own, visiting=self.rival,
                             start_date=self.today + datetime.timedelta(days=90))
        response = self.client.get(reverse("home"))
        self.assertEqual(response.context["pending_pages"], [])
        self.assertContains(response, "Nada urgente en los próximos 14 días")

    def test_home_pending_single_page_has_no_selector(self):
        Match.objects.create(club=self.club, local=self.own, visiting=self.rival,
                             start_date=self.today + datetime.timedelta(days=1))
        response = self.client.get(reverse("home"))
        self.assertEqual(len(response.context["pending_pages"]), 1)
        self.assertNotContains(response, "data-pending-dot")

    def test_home_pending_row_goes_straight_to_next_step_for_managers(self):
        """«Convocar» del Inicio abre el formulario de convocatoria (no la ficha); un miembro sigue yendo a la ficha."""
        match = Match.objects.create(club=self.club, local=self.own, visiting=self.rival,
                                     start_date=self.today + datetime.timedelta(days=2))
        response = self.client.get(reverse("home"))
        self.assertContains(response, 'href="%s" class="z-pending-row' % reverse("create_call", args=[match.public_id]))
        member = User.objects.create_user("miembro", password="pass-12345")
        Membership.objects.create(user=member, club=self.club, role=Membership.MEMBER)
        self.client.login(username="miembro", password="pass-12345")
        response = self.client.get(reverse("home"))
        self.assertNotContains(response, reverse("create_call", args=[match.public_id]))

    def test_home_pending_goes_before_setup_notices(self):
        """UC-13: «Pendiente» va antes que los avisos de configuración (gestor, Primeros pasos)."""
        Match.objects.create(club=self.club, local=self.own, visiting=self.rival,
                             start_date=self.today + datetime.timedelta(days=2))
        html = self.client.get(reverse("home")).content.decode()
        self.assertIn("z-home-pending", html)
        for later in ("z-onboarding", "Añade un gestor"):
            if later in html:
                self.assertLess(html.index("z-home-pending"), html.index(later), later)

    def test_player_pending_uses_same_card_next_to_deck(self):
        """El jugador ve «Pendiente» con el mismo componente que el capitán, junto a la tarjeta del enfrentamiento."""
        member = User.objects.create_user("jugador", password="pass-12345")
        Membership.objects.create(user=member, club=self.club, role=Membership.MEMBER)
        Match.objects.create(club=self.club, local=self.own, visiting=self.rival,
                             start_date=self.today + datetime.timedelta(days=2))
        self.client.login(username="jugador", password="pass-12345")
        response = self.client.get(reverse("home"))
        self.assertContains(response, 'class="z-card z-home-pending"')
        self.assertContains(response, "z-home-grid--both")
        self.assertContains(response, "Enlaza tu cuenta con tu ficha de jugador")
        self.assertNotContains(response, "Tus pendientes")

    def test_home_deck_single_match_has_no_dots(self):
        Match.objects.create(club=self.club, local=self.own, visiting=self.rival,
                             start_date=self.today + datetime.timedelta(days=4))
        response = self.client.get(reverse("home"))
        self.assertContains(response, "z-next-deck")
        self.assertNotContains(response, "data-next-dot")

    def test_empty_home(self):
        response = self.client.get(reverse("home"))
        self.assertIsNone(response.context["next_match"])
        # Mientras queden «Primeros pasos» los bloques vacíos se ocultan; al cerrarlos vuelven con una acción.
        self.assertNotContains(response, "Programa el próximo enfrentamiento para preparar la convocatoria.")
        self.client.post(reverse("dismiss_onboarding"))
        response = self.client.get(reverse("home"))
        self.assertContains(response, "Programa el próximo enfrentamiento para preparar la convocatoria.")

    def test_pages_load_hide_on_scroll_navigation(self):
        # Cabecera y barra inferior se esconden al bajar (static/js/nav.js)
        self.assertContains(self.client.get(reverse("home")), "js/nav.js")
        self.client.logout()
        self.assertContains(self.client.get(reverse("home")), "js/nav.js")


class AdoptRepoMigrationsTests(TestCase):
    """Bases de datos creadas cuando cada entorno generaba sus propias migraciones."""

    def _run(self, *args):
        out = io.StringIO()
        call_command("adopt_repo_migrations", *args, stdout=out)
        return out.getvalue()

    def _project_history(self):
        from django.db import connection
        from django.db.migrations.recorder import MigrationRecorder
        from core.management.commands.adopt_repo_migrations import PROJECT_APPS
        return {k for k in MigrationRecorder(connection).applied_migrations() if k[0] in PROJECT_APPS}

    def test_nothing_to_do_when_history_matches_the_repo(self):
        self.assertIn("Nada que hacer", self._run())

    def test_replaces_local_history_with_repo_initials(self):
        from django.db import connection
        from django.db.migrations.recorder import MigrationRecorder
        recorder = MigrationRecorder(connection)
        recorder.migration_qs.filter(app__in=["core", "match", "backoffice"]).delete()
        for key in [("core", "0001_initial"), ("core", "0007_invitation"), ("match", "0004_match_location")]:
            recorder.record_applied(*key)

        output = self._run("--dry-run")
        self.assertIn("core.0007_invitation", output)
        self.assertIn(("core", "0007_invitation"), self._project_history())

        output = self._run()
        self.assertIn("Historial adaptado", output)
        history = self._project_history()
        self.assertNotIn(("core", "0007_invitation"), history)
        self.assertNotIn(("match", "0004_match_location"), history)
        self.assertIn(("match", "0001_initial"), history)
        self.assertIn(("backoffice", "0001_initial"), history)
        # Las posteriores las aplica migrate.
        self.assertNotIn(("backoffice", "0002_scheduledjob_heartbeat"), history)



class CopySqliteToDbTests(SimpleTestCase):
    """
    copy_sqlite_to_db de un SQLite a otro (en producción el destino es PostgreSQL). Se
    ejecuta en procesos aparte, cada uno con su DATABASE_URL, como se usa de verdad.
    """
    SOURCE_DATA = (
        "import datetime\n"
        "from django.contrib.auth import get_user_model\n"
        "from call.models import Call\n"
        "from core.models import Club, Membership\n"
        "from match.models import Match\n"
        "from players.models import Player\n"
        "from team.models import Team\n"
        "user = get_user_model().objects.create_user('capitan', 'c@example.com', 'pass-12345')\n"
        "club = Club.objects.create(name='Club Origen')\n"
        "Membership.objects.create(user=user, club=club, role='admin')\n"
        "own = Team.objects.create(club=club, name='Club Origen', is_own=True, location='Sevilla')\n"
        "rival = Team.objects.create(club=club, name='Rival', location='Sevilla')\n"
        "players = [Player.objects.create(club=club, team=own, name=f'J{i}', last_name='X') for i in range(4)]\n"
        "match = Match.objects.create(club=club, local=own, visiting=rival, start_date=datetime.date(2026, 10, 1))\n"
        "Call.objects.create(match=match).players.set(players)\n"
    )
    TARGET_CHECK = (
        "from django.contrib.auth import get_user_model\n"
        "from call.models import Call\n"
        "from players.models import Player\n"
        "club_players = Player.objects.filter(club__name='Club Origen')\n"
        "new = Player.objects.create(club=club_players[0].club, name='Nuevo', last_name='Y')\n"
        "print(club_players.count() - 1, Call.objects.get().players.count(),\n"
        "      get_user_model().objects.get(username='capitan').check_password('pass-12345'))\n"
    )

    def _manage(self, url, *args, check=True):
        import os
        import subprocess
        import sys
        from django.conf import settings
        env = {**os.environ, "DJANGO_DEBUG": "True", "DATABASE_URL": url}
        return subprocess.run([sys.executable, "manage.py", *args], cwd=settings.BASE_DIR, env=env,
                              capture_output=True, text=True, check=check)

    def setUp(self):
        import tempfile
        from pathlib import Path
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.source = Path(folder.name) / "origen.sqlite3"
        self.target_url = f"sqlite:///{Path(folder.name) / 'destino.sqlite3'}"
        self._manage(f"sqlite:///{self.source}", "migrate", "-v0")
        self._manage(f"sqlite:///{self.source}", "shell", "-c", self.SOURCE_DATA)
        self._manage(self.target_url, "migrate", "-v0")

    def test_copies_everything_and_counts_match(self):
        result = self._manage(self.target_url, "copy_sqlite_to_db", str(self.source), "--any-target")
        self.assertIn("todas las tablas coinciden", result.stdout)
        # Jugadores y convocados copiados, contraseña intacta y los ids nuevos no chocan.
        check = self._manage(self.target_url, "shell", "-c", self.TARGET_CHECK)
        self.assertEqual(check.stdout.split()[-3:], ["4", "4", "True"])  # Django 5.2 antepone «N objects imported automatically»

        again = self._manage(self.target_url, "copy_sqlite_to_db", str(self.source), "--any-target", check=False)
        self.assertNotEqual(again.returncode, 0)
        self.assertIn("ya tiene datos", again.stderr)

    def test_needs_postgresql_unless_forced(self):
        result = self._manage(self.target_url, "copy_sqlite_to_db", str(self.source), check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no es PostgreSQL", result.stderr)


class TeamNamesFitTests(SimpleTestCase):
    """Reparto de los nombres de la tarjeta «Próximo enfrentamiento» (``team_names_fit``)."""

    def test_short_names_stay_on_one_line(self):
        from core.templatetags.zyra_format import team_names_fit
        fit = team_names_fit("Atlético Isleno", "Los Gladiadores")
        self.assertEqual(fit, {"local": ["Atlético Isleno"], "visiting": ["Los Gladiadores"], "width": 15})

    def test_long_name_splits_at_most_balanced_word_break(self):
        from core.templatetags.zyra_format import split_team_name
        self.assertEqual(split_team_name("Sonridental Avanzza Padel"), ["Sonridental", "Avanzza Padel"])
        self.assertEqual(split_team_name("Club Deportivo Pádel Indoor Alcalá de Guadaíra"),
                         ["Club Deportivo Pádel", "Indoor Alcalá de Guadaíra"])
        # Una sola palabra no se puede partir; los espacios sobrantes no cuentan.
        self.assertEqual(split_team_name("Supercalifragilisticoespialidoso"), ["Supercalifragilisticoespialidoso"])
        self.assertEqual(split_team_name("  Los   Gladiadores "), ["Los Gladiadores"])
        self.assertEqual(split_team_name(None), [""])

    def test_width_is_longest_line_of_both(self):
        from core.templatetags.zyra_format import team_names_fit
        self.assertEqual(team_names_fit("Sonridental Avanzza Padel", "Los Gladiadores")["width"], 15)
        self.assertEqual(team_names_fit("", "")["width"], 1)
