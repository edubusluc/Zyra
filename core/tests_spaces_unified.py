"""
Vistas unidas de varios espacios (opción A): Enfrentamientos, Calendario e Inicio juntan los
espacios con el filtro «Todas · SNP · LAPI»; abrir un enfrentamiento de otro espacio cambia a él y
las acciones siguen el rol de cada espacio.
"""
from core.testing import TeamClient
import datetime

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.middleware import SESSION_KEY
from core.models import Membership
from core.services import create_club
from match.models import Match
from team.models import Team

User = get_user_model()
PASSWORD = "pass-12345-x"


class UnifiedSpacesTests(TestCase):
    """Capitán en SNP y jugador en LAPI."""

    def setUp(self):
        self.user = User.objects.create_user("edu", password=PASSWORD, email="edu@example.com")
        self.snp = create_club("Gladiadores", "Sevilla", self.user, division="500")
        other = User.objects.create_user("capi", password=PASSWORD, email="capi@example.com")
        self.lapi = create_club("Gladiadores LAPI", "Sevilla", other, competition="lapi")
        Membership.objects.create(user=self.user, club=self.lapi, role=Membership.MEMBER)
        today = datetime.date.today()
        self.snp_match = Match.objects.create(
            club=self.snp, local=self.snp.own_team, start_date=today + datetime.timedelta(days=3),
            visiting=Team.objects.create(club=self.snp, name="Iconico", location="X", in_group=True))
        self.lapi_match = Match.objects.create(
            club=self.lapi, local=self.lapi.own_team, start_date=today + datetime.timedelta(days=2),
            visiting=Team.objects.create(club=self.lapi, name="Padel Norte", location="X", in_group=True))
        self.client.login(username="edu", password=PASSWORD)
        session = self.client.session
        session[SESSION_KEY] = self.snp.id
        session.save()

    def test_list_joins_spaces_and_filters(self):
        page = self.client.get(reverse("list_match") + "?season=all")
        self.assertContains(page, "Iconico")
        self.assertContains(page, "Padel Norte")
        self.assertContains(page, "z-comp-badge--lapi\">LAPI")
        self.assertContains(page, "Eres jugador aquí", count=1)
        # Solo puede borrar el de SNP, y el botón de crear dice dónde.
        self.assertNotContains(page, reverse("delete_match", args=[self.snp_match.public_id]))  # eliminar solo desde la ficha (H-36)
        self.assertNotContains(page, reverse("delete_match", args=[self.lapi_match.public_id]))
        self.assertContains(page, "Nuevo enfrentamiento SNP")
        lapi_only = self.client.get(reverse("list_match") + "?season=all&espacio=lapi")
        self.assertNotContains(lapi_only, "Iconico")
        # El botón de crear no depende del filtro: dice siempre dónde se crea (SNP, el que gestiona).
        self.assertContains(lapi_only, "Nuevo enfrentamiento SNP")
        # Se recuerda la elección.
        self.assertNotContains(self.client.get(reverse("list_match") + "?season=all"), "Iconico")

    def test_new_session_starts_in_the_managed_team_not_the_first_by_name(self):
        """UC-05: sin espacio activo en la sesión se usa el que gestiona (SNP antes que LAPI), no el primero por nombre."""
        session = self.client.session
        del session[SESSION_KEY]
        session.save()
        # «Gladiadores LAPI» va después de «Gladiadores» por nombre: el cambio se ve si el nombre manda al revés.
        Membership.objects.filter(user=self.user, club=self.lapi).update(role=Membership.MANAGER)
        self.lapi.name = "A primero"
        self.lapi.save()
        page = self.client.get(reverse("list_players"))
        self.assertEqual(page.wsgi_request.club, self.snp)
        # Si solo gestiona uno, ese manda aunque el otro vaya antes por nombre.
        Membership.objects.filter(user=self.user, club=self.lapi).update(role=Membership.MEMBER)
        session = self.client.session
        session.pop(SESSION_KEY, None)
        session.save()
        page = self.client.get(reverse("list_players"))
        self.assertEqual(page.wsgi_request.club, self.snp)

    def test_title_names_no_team_when_all_teams_are_joined(self):
        """UC-05: con el filtro «Todas» el título de la pestaña no nombra un equipo; con una competición, sí."""
        joined = self.client.get(reverse("list_match") + "?espacio=todas")
        self.assertContains(joined, "<title>Enfrentamientos · Zyra</title>", html=False)
        one = self.client.get(reverse("list_match") + "?espacio=snp")
        self.assertContains(one, "<title>Enfrentamientos · Gladiadores · Zyra</title>", html=False)
        # Con el filtro de otra competición, el título nombra ese equipo aunque el activo sea otro.
        lapi = self.client.get(reverse("list_match") + "?espacio=lapi")
        self.assertContains(lapi, "<title>Enfrentamientos · Gladiadores LAPI · Zyra</title>", html=False)

    def test_single_space_has_no_filter(self):
        Membership.objects.filter(user=self.user, club=self.lapi).delete()
        page = self.client.get(reverse("list_match") + "?season=all")
        self.assertNotContains(page, "z-space-filter")
        self.assertNotContains(page, "z-space-filter")
        self.assertNotContains(page, "Nuevo enfrentamiento SNP")
        self.assertContains(page, "Nuevo enfrentamiento")

    def test_opening_a_match_of_another_space_switches(self):
        page = self.client.get(reverse("call_for_match", args=[self.lapi_match.public_id]), follow=True)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(self.client.session[SESSION_KEY], self.lapi.id)
        # Sin aviso: la página ya dice de qué competición es.
        self.assertNotContains(page, "Ahora estás en el espacio")
        # En LAPI es jugador: no puede gestionar aunque sea capitán en SNP.
        self.assertEqual(self.client.get(reverse("create_call", args=[self.lapi_match.public_id])).status_code, 403)

    def test_management_views_follow_the_object_and_check_its_role(self):
        # Las páginas de gestión siguen al equipo del enfrentamiento (sin 404) y aplican el rol de ese
        # equipo: aquí es jugador, así que «Sin permiso» dice de qué equipo es.
        response = self.client.get(reverse("create_call", args=[self.lapi_match.public_id]))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.client.session[SESSION_KEY], self.lapi.id)
        self.assertContains(response, "Gladiadores LAPI (LAPI), donde eres jugador", status_code=403)

    def test_management_views_work_after_switching_in_another_tab(self):
        # Capitán en los dos: con SNP activo (otra pestaña), las páginas de un enfrentamiento LAPI funcionan.
        Membership.objects.filter(user=self.user, club=self.lapi).update(role=Membership.MANAGER)
        for name in ("create_call", "enter_results", "edit_match_date"):
            session = self.client.session
            session[SESSION_KEY] = self.snp.id
            session.save()
            response = self.client.get(reverse(name, args=[self.lapi_match.public_id]))
            self.assertNotEqual(response.status_code, 404, name)
            self.assertEqual(self.client.session[SESSION_KEY], self.lapi.id, name)
        player = self.lapi.own_team.team_players.create(club=self.lapi, name="Ana", last_name="L")
        session = self.client.session
        session[SESSION_KEY] = self.snp.id
        session.save()
        self.assertEqual(self.client.get(reverse("show_player", args=[player.public_id]), follow=True).status_code, 200)

    def test_create_match_asks_the_team_when_managing_several(self):
        Membership.objects.filter(user=self.user, club=self.lapi).update(role=Membership.MANAGER)
        page = self.client.get(reverse("create_match"))
        self.assertTemplateUsed(page, "create_match_choose.html")
        self.assertContains(page, reverse("create_match") + "?en=lapi")
        self.assertContains(page, reverse("create_match") + "?en=snp")
        form = self.client.get(reverse("create_match") + "?en=lapi")
        self.assertTemplateUsed(form, "create_match.html")
        self.assertContains(form, f'<a href="{reverse("create_match")}" class="z-fp-team"')  # la pastilla entera
        self.assertContains(form, 'action="/match/create_match?en=lapi"')

    def test_create_match_goes_to_the_only_managed_team(self):
        # Gestiona solo SNP: aunque el activo sea LAPI (donde juega), no pregunta y crea en SNP.
        session = self.client.session
        session[SESSION_KEY] = self.lapi.id
        session.save()
        page = self.client.get(reverse("create_match"))
        self.assertTemplateUsed(page, "create_match.html")
        self.assertEqual(self.client.session[SESSION_KEY], self.snp.id)
        self.assertNotContains(page, "Cambiar de equipo")

    def test_warnings_only_for_managed_teams(self):
        # Capitán en SNP, jugador en LAPI: Advertencias abre SNP y no ofrece LAPI, aunque se pida.
        session = self.client.session
        session[SESSION_KEY] = self.lapi.id
        session.save()
        page = self.client.get(reverse("warnings_statistics") + "?en=lapi")
        self.assertEqual(page.status_code, 200)
        self.assertEqual(self.client.session[SESSION_KEY], self.snp.id)
        self.assertNotContains(page, "z-space-chip--lapi")

    def test_profile_lists_every_team_sheet(self):
        self.snp.own_team.team_players.create(club=self.snp, name="Edu", last_name="B", user=self.user)
        session = self.client.session
        session[SESSION_KEY] = self.lapi.id
        session.save()
        page = self.client.get(reverse("my_profile"))
        self.assertContains(page, "Mis fichas")
        self.assertContains(page, "Tu cuenta está enlazada a este jugador de Gladiadores")
        self.assertContains(page, "Tu cuenta no está enlazada a ningún jugador de Gladiadores LAPI")
        self.assertContains(page, reverse("my_player") + "?en=lapi")

    def test_follow_space_checks_the_role_of_that_space(self):
        self.assertEqual(self.client.get(reverse("create_match") + "?en=lapi").status_code, 403)
        session = self.client.session
        session[SESSION_KEY] = self.lapi.id
        session.save()
        self.assertEqual(self.client.get(reverse("create_match") + "?en=snp").status_code, 200)
        self.assertEqual(self.client.session[SESSION_KEY], self.snp.id)

    def test_calendar_joins_spaces(self):
        page = self.client.get(reverse("calendar_match") + "?month=" + self.lapi_match.start_date.strftime("%Y-%m"))
        self.assertContains(page, "z-cal-comp--lapi")
        self.assertContains(page, "Todos mis equipos</p>")
        self.assertContains(page, "espacio=lapi")

    def test_home_pending_only_where_managing(self):
        page = self.client.get(reverse("home"))
        pending = [row["match"] for row in page.context["pending"]]
        self.assertEqual(pending, [self.snp_match])
        self.assertEqual(page.context["next_match"], self.lapi_match)

    def test_captain_in_both_chooses_competition(self):
        Membership.objects.filter(user=self.user, club=self.lapi).update(role=Membership.MANAGER)
        page = self.client.get(reverse("list_match") + "?season=all&espacio=todas")
        self.assertContains(page, "¿En qué competición?")
        self.assertContains(page, reverse("create_match") + "?en=lapi")

    def test_captain_and_player_sees_only_managed_space_in_roster(self):
        session = self.client.session
        session[SESSION_KEY] = self.lapi.id
        session.save()
        page = self.client.get(reverse("list_players"))
        self.assertEqual(page.context["current_club"], self.snp)
        self.assertNotContains(page, "z-team-sw")
        self.assertEqual(self.client.get(reverse("club_home")).context["current_club"], self.snp)

    def test_clear_filters_forgets_the_remembered_team_and_season(self):
        for name in ("list_match", "calendar_match"):
            page = self.client.get(reverse(name) + "?espacio=lapi&season=all")
            self.assertEqual(page.context["space_selected"], "lapi")
            page = self.client.get(page.context["clear_url"])
            self.assertEqual((page.context["space_selected"], page.context["filters_count"]), ("todas", 0))

    def test_captain_in_both_chooses_competition_in_the_roster_panel(self):
        """UI-23: en Plantilla la competición es una opción del panel de filtros, que conserva lo ya elegido."""
        Membership.objects.filter(user=self.user, club=self.lapi).update(role=Membership.MANAGER)
        page = self.client.get(reverse("list_players") + "?en=snp&hand=R")
        self.assertNotContains(page, "z-team-sw")
        self.assertEqual([(o["label"], o["url"], o["active"]) for o in page.context["space_options"]],
                         [(f"{self.snp.name} · SNP", "/players/list_players?en=snp&hand=R", True),
                          (f"{self.lapi.name} · LAPI", "/players/list_players?en=lapi&hand=R", False)])
        self.assertContains(page, "<summary><span>Competición</span></summary>")
        page = self.client.get(reverse("list_players") + "?en=lapi")
        self.assertEqual(page.context["current_club"], self.lapi)

    def test_team_switcher_only_in_the_team_section(self):
        """El selector va bajo el título en Equipo, Miembros y Equipos rivales; el resto elige el equipo en su filtro."""
        Membership.objects.filter(user=self.user, club=self.lapi).update(role=Membership.MANAGER)
        self._close(self.snp_match)
        for name in ("club_home", "club_members", "list_teams"):
            html = self.client.get(reverse(name)).content.decode()
            self.assertEqual(html.count('class="z-team-sw"'), 1, name)
            switch = html[html.index("</h1>"):]
            switch = switch[switch.index('class="z-team-sw"'):]
            switch = switch[:switch.index("</nav>")]
            self.assertEqual(switch.count('aria-current="true"'), 1, name)
            self.assertIn(self.snp.name, switch)
            self.assertIn(self.lapi.name, switch)
        for name in ("list_players", "list_match", "calendar_match", "team_statistics"):
            self.assertNotContains(self.client.get(reverse(name)), "z-team-sw")

    def test_player_in_both_chooses_team_in_club(self):
        Membership.objects.filter(user=self.user, club=self.snp).update(role=Membership.MEMBER)
        page = self.client.get(reverse("club_home"))
        self.assertContains(page, "z-team-sw")
        self.assertNotContains(page, "Nuevo enfrentamiento")
        lapi = self.client.get(reverse("club_home") + "?en=lapi")
        self.assertEqual(lapi.context["own_team"], self.lapi.own_team)

    def test_captain_in_both_has_switcher_in_rivals(self):
        Membership.objects.filter(user=self.user, club=self.lapi).update(role=Membership.MANAGER)
        self.assertContains(self.client.get(reverse("list_teams")), "z-team-sw")

    def test_home_banner_shows_every_team_whatever_the_active_one(self):
        for club in (self.snp, self.lapi):
            session = self.client.session
            session[SESSION_KEY] = club.id
            session.save()
            page = self.client.get(reverse("home"))
            self.assertEqual([t["club"] for t in page.context["home_teams"]], [self.snp, self.lapi])
            self.assertContains(page, "z-home-strip")
            self.assertContains(page, "z-home-team--lapi")
            self.assertContains(page, "Categoría 500")
        self.assertContains(page, "Sin división")  # equipo LAPI sin división

    def test_home_team_pills_link_to_club_page_of_their_competition(self):
        page = self.client.get(reverse("home"))
        stats = reverse("club_home")
        for code in ("snp", "lapi"):
            self.assertContains(page, f'href="{stats}?en={code}"')
        html = page.content.decode()
        self.assertEqual(html.count('class="stretched-link"'), 2)  # un solo enlace por píldora
        lapi = self.client.get(f"{stats}?en=lapi")
        self.assertEqual(lapi.status_code, 200)
        self.assertEqual(lapi.wsgi_request.club.id, self.lapi.id)

    def test_roster_leaves_the_menu_only_for_player_in_every_team(self):
        url = reverse("list_players")
        self.assertContains(self.client.get(reverse("home")), url)  # capitán en SNP: la ve
        Membership.objects.filter(user=self.user, club=self.snp).update(role=Membership.MEMBER)
        self.assertNotContains(self.client.get(reverse("home")), f'href="{url}"')

    def test_menu_shows_user_name_and_roles(self):
        self.user.first_name = "Edu"
        self.user.save()
        page = self.client.get(reverse("home"))
        self.assertContains(page, '<span class="z-club-name">Edu</span>', html=False)
        self.assertContains(page, "Capitán")
        self.assertContains(page, "<small class=\"text-muted\">Jugador</small>", html=False)

    def _close(self, match, won=True):
        match.draft_mode = False
        match.result = "Victoria Local" if won else "Victoria Visitante"
        match.result_points = "2/1"
        match.save()

    def _me(self):
        """Jugadores de la cuenta en SNP y LAPI, cada uno con un partido ganado en su enfrentamiento."""
        from call.models import Call
        from match.models import Game
        from players.models import Player
        players = []
        for club, match in ((self.snp, self.snp_match), (self.lapi, self.lapi_match)):
            me = Player.objects.create(club=club, user=self.user, name="Edu", last_name="B")
            mate = Player.objects.create(club=club, name="Mate", last_name=club.competition)
            Game.objects.create(match=match, n_game=1, score=1, winner="Local", draft_mode=False,
                                player_1_local=me, player_2_local=mate)
            Call.objects.create(match=match, draft_mode=False).players.add(me)
            self._close(match)
            players.append(me)
        return players

    def test_my_statistics_needs_players_in_several_spaces(self):
        # Con dos equipos y sin jugador enlazado explica cómo enlazarlo (la pestaña se ve); con uno solo: a su ficha.
        page = self.client.get(reverse("my_statistics"))
        self.assertTemplateUsed(page, "stats_mine_link.html")
        self.assertContains(page, "Mis estadísticas")
        from players.models import Player
        me = Player.objects.create(club=self.lapi, user=self.user, name="Edu", last_name="B")
        self.assertRedirects(self.client.get(reverse("my_statistics")),
                             f"{reverse('player_statistics')}?en=lapi&player={me.public_id}",
                             fetch_redirect_response=False)

    def test_my_statistics_all_counts_matches_without_mixing(self):
        self._me()
        home = self.client.get(reverse("home"))
        self.assertContains(home, f'href="{reverse("my_statistics")}"')
        page = self.client.get(reverse("my_statistics") + "?season=all")
        self.assertTemplateUsed(page, "stats_mine.html")
        self.assertEqual(page.context["me"]["played"], 2)
        rows = {r["club"]: (r["played"], r["wins"]) for r in page.context["rows"]}
        self.assertEqual(rows, {self.snp: (1, 1), self.lapi: (1, 1)})
        # El % de victorias sale global y por competición, con su base; «te apuntaste» es una cifra aparte.
        self.assertEqual(page.context["me"]["pct"], 100)
        self.assertContains(page, "100%")
        self.assertContains(page, "100% de victorias en 1 partido jugado")
        self.assertContains(page, "z-space-rows-calls")
        self.assertNotContains(page, "te apuntaste a")
        self.assertEqual([c["code"] for c in page.context["mine_chips"]], ["todas", "snp", "lapi"])
        chart = page.context["spaces_chart"]
        self.assertEqual([c["code"] for c in chart["comps"]], ["snp", "lapi"])
        season = self.snp_match.season
        self.assertEqual(chart["years"]["labels"], [season])
        self.assertEqual(chart["years"]["pct"], [[100], [100]])
        self.assertEqual(chart["years"]["played"], [[1], [1]])
        self.assertEqual(chart["years"]["won"], [[1], [1]])
        self.assertContains(page, "% de victorias por temporada")
        self.assertEqual(len(chart["attendance"]["series"]), 2)
        # El tooltip del gráfico enseña apuntadas/totales de cada temporada: cada serie lleva sus cifras.
        att = chart["attendance"]
        self.assertEqual([len(att[k]) for k in ("series", "signed", "total")], [2, 2, 2])
        self.assertEqual([c["code"] for c in page.context["set_rows"][0]["comps"]], ["snp", "lapi"])
        self.assertContains(page, "js/charts.js")
        # Diseño aprobado: tres situaciones de sets, ganados/perdidos por competición y fila de competición.
        # Las mismas situaciones que en Equipo y Jugador; las que no tienen casos en ninguna competición no salen.
        self.assertEqual([r["key"] for r in page.context["set_rows"]], ["sets", "first_set", "comeback", "tiebreak", "third", "bagels"])
        self.assertEqual([(t["pct_local"], t["pct_visiting"]) for t in chart["totals"]], [(100, None), (100, None)])
        # Cada situación lleva su descripción (no un «i») y Roscos a favor se calcula sobre los sets jugados.
        self.assertEqual(page.context["set_rows"][5]["hint"], "Sets ganados por 6-0.")
        self.assertEqual([c["r"]["pct"] for c in page.context["set_rows"][5]["comps"]], [None, None])
        self.assertContains(page, "z-ch-court")
        self.assertContains(page, 'id="stats-filters"')
        # Con una temporada elegida no hay victorias por temporada, pero sí las convocatorias de esa temporada.
        chosen = self.client.get(reverse("my_statistics") + f"?season={season}")
        self.assertNotContains(chosen, "% de victorias por temporada")
        # Con una temporada no hay líneas: la barra de convocatorias de cada competición.
        self.assertNotContains(chosen, "z-ch-plot")
        self.assertContains(chosen, "z-ch-calls")
        self.assertEqual(chosen.context["spaces_chart"]["attendance"]["labels"], [season])

    def test_my_statistics_of_one_competition_opens_own_sheet(self):
        me_snp, me_lapi = self._me()
        page = self.client.get(reverse("my_statistics") + "?espacio=lapi&season=all")
        self.assertRedirects(page, f"{reverse('player_statistics')}?season=all&en=lapi&player={me_lapi.public_id}",
                             fetch_redirect_response=False)
        sheet = self.client.get(page.url)
        self.assertEqual(sheet.context["current_club"], self.lapi)
        self.assertEqual([c["active"] for c in sheet.context["mine_chips"]], [False, False, True])
        # La ficha de otro jugador no lleva los chips de «Mis estadísticas».
        mate = self.lapi.players.exclude(pk=me_lapi.pk).get()
        self.assertNotIn("mine_chips", self.client.get(
            reverse("player_statistics") + f"?player={mate.public_id}").context)

    def test_player_in_every_team_sees_stats_without_player_sheet(self):
        me_snp, me_lapi = self._me()
        Membership.objects.filter(user=self.user, club=self.snp).update(role=Membership.MEMBER)
        listing = self.client.get(reverse("player_statistics") + "?en=lapi")
        self.assertContains(listing, 'name="player"')  # el apartado Jugador con su selector
        mate = self.lapi.players.exclude(pk=me_lapi.pk).get()
        sheet = self.client.get(reverse("player_statistics") + f"?en=lapi&player={mate.public_id}")
        self.assertNotContains(sheet, reverse("show_player", args=[mate.public_id]))  # sin la pestaña «Resumen»
        self.assertRedirects(self.client.get(reverse("show_player", args=[mate.public_id])),
                             f"{reverse('player_statistics')}?player={mate.public_id}", fetch_redirect_response=False)

    def test_team_statistics_never_mixes_competitions(self):
        self._close(self.snp_match)
        self._close(self.lapi_match)
        page = self.client.get(reverse("team_statistics") + "?en=snp&season=all")
        self.assertTemplateUsed(page, "team_statistics.html")
        self.assertEqual(page.context["current_club"], self.snp)
        self.assertEqual([i["code"] for i in page.wsgi_request.space_switcher], ["snp", "lapi"])

    def test_statistics_of_one_competition_switches_space(self):
        self._close(self.lapi_match)
        page = self.client.get(reverse("team_statistics") + "?en=lapi&season=all")
        self.assertEqual(page.context["current_club"], self.lapi)
        self.assertNotContains(page, "sec-snp")

    def test_every_statistics_tab_opens_the_competition_chosen_in_team(self):
        """EST-007: elegir LAPI en Equipo hace que Jugador, Parejas y Rivales abran LAPI, sin otra clave de sesión."""
        self.client.get(reverse("team_statistics") + "?en=lapi")
        for name in ("team_statistics", "player_statistics", "pair_statistics", "rival_statistics"):
            page = self.client.get(reverse(name))
            self.assertEqual(page.context["current_club"], self.lapi, name)
        self.assertNotIn("stats_team_space", self.client.session)

    def test_tabs_are_yo_team_players_pairs_rivals(self):
        """EST-050/012: cinco pestañas; «Yo» abre mi ficha (también marcada cuando la veo desde Jugadores)."""
        self._close(self.snp_match)
        me_snp, _me_lapi = self._me()
        page = self.client.get(reverse("player_statistics") + f"?en=snp&player={me_snp.public_id}")
        html = page.content.decode()
        self.assertIn(">Yo<", html.replace("</i> ", "").replace("\n", "").replace("  ", ""))
        self.assertNotIn("Advertencias</a>\n</nav>", html)
        self.assertTrue(page.context["hero"]["is_me"])
        other = self.snp.players.exclude(pk=me_snp.pk).first()
        if other:
            self.assertFalse(self.client.get(reverse("player_statistics") + f"?en=snp&player={other.public_id}").context["hero"]["is_me"])

    def test_competition_selector_shows_which_competition_is_open(self):
        """El título lleva el equipo con su insignia y el selector SNP | LAPI marca la competición abierta."""
        self._close(self.lapi_match)
        page = self.client.get(reverse("team_statistics") + "?en=lapi")
        html = page.content.decode()
        # El título lleva el equipo con su insignia y el panel «Filtrar» marca la competición abierta.
        eyebrow = html[html.index('class="z-eyebrow"'):html.index("</h1>")]
        self.assertIn("z-comp-badge--lapi", eyebrow)
        self.assertIn(self.lapi.name, eyebrow)
        # El selector junto al título marca la competición abierta.
        switch = html[html.index('class="st-comps"'):]
        switch = switch[:switch.index("</nav>")]
        self.assertRegex(switch, r'href="[^"]*" aria-current="page">LAPI')

    def test_player_statistics_has_competition_chips(self):
        self._close(self.snp_match)
        page = self.client.get(reverse("player_statistics"))
        self.assertContains(page, 'id="stats-filters"')
        # Jugador, Parejas y Rivales no mezclan competiciones: sin «Todas».
        for name in ("player_statistics", "pair_statistics", "rival_statistics"):
            self.assertNotContains(self.client.get(reverse(name)), "espacio=todas")


class OtherCompetitionsReportTests(TestCase):
    """Casilla «Incluir datos de otras competiciones»: solo con jugadores enlazados con ficha en otro espacio."""

    def setUp(self):
        from call.models import Call
        from players.models import Player
        self.user = User.objects.create_user("edu", password=PASSWORD, email="edu@example.com")
        self.snp = create_club("Gladiadores", "Sevilla", self.user)
        self.lapi = create_club("Gladiadores LAPI", "Sevilla", self.user, competition="lapi")
        self.me_snp = Player.objects.create(club=self.snp, user=self.user, name="Edu", last_name="B")
        self.client.login(username="edu", password=PASSWORD)
        self.match = Match.objects.create(
            club=self.snp, local=self.snp.own_team, start_date=datetime.date.today(), report_other_competitions=True,
            visiting=Team.objects.create(club=self.snp, name="Iconico", location="X", in_group=True))
        self.call = Call.objects.create(match=self.match)
        self.call.players.set([self.me_snp])

    def test_checkbox_only_with_sheets_in_other_space(self):
        from match.forms import MatchForm
        from players.models import Player
        self.assertFalse(MatchForm(club=self.snp, user=self.user).other_competitions_available)
        Player.objects.create(club=self.lapi, user=self.user, name="Edu", last_name="B")
        self.assertTrue(MatchForm(club=self.snp, user=self.user).other_competitions_available)

    def test_report_lists_other_competitions(self):
        from players.models import Player
        from match.report import build_report
        from match.report_pdf import render_report
        Player.objects.create(club=self.lapi, user=self.user, name="Edu", last_name="B")
        report = build_report(self.call)
        self.assertEqual([(r["player"], r["club"]) for r in report["other_competitions"]], [(self.me_snp, self.lapi)])
        self.assertTrue(render_report(report).startswith(b"%PDF"))
        self.match.report_other_competitions = False
        self.match.save()
        self.assertEqual(build_report(self.call)["other_competitions"], [])


class CreationInSpaceTests(TestCase):
    """Capitán de SNP y de LAPI: cada alta pregunta o dice en qué equipo se hace (UX-002) y el listado se agrupa (UX-015)."""

    def setUp(self):
        self.user = User.objects.create_user("edu", password=PASSWORD, email="edu@example.com")
        self.snp = create_club("Gladiadores", "Sevilla", self.user, division="500")
        self.lapi = create_club("Gladiadores LAPI", "Sevilla", self.user, competition="lapi")
        self.client.login(username="edu", password=PASSWORD)

    def test_creating_a_rival_or_player_asks_for_the_team(self):
        for name, text in (("create_team", "¿En qué equipo quieres crear el rival?"),
                           ("create_player", "¿En qué equipo quieres crear el jugador?")):
            page = self.client.get(reverse(name))
            self.assertContains(page, text)
            self.assertContains(page, f'href="{reverse(name)}?en=snp"')
            self.assertContains(page, f'href="{reverse(name)}?en=lapi"')

    def test_form_says_which_team_it_is_for_and_creates_there(self):
        url = reverse("create_team") + "?en=snp"
        page = self.client.get(url)
        self.assertContains(page, "Se creará en")
        self.assertContains(page, "Gladiadores")
        data = {"name": "Rival Norte", "location": "Sevilla", "gender": "M", "country": "ES", "division": "500"}
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertTrue(Team.objects.filter(club=self.snp, name="Rival Norte").exists())
        self.assertFalse(Team.objects.filter(club=self.lapi, name="Rival Norte").exists())

    def test_members_page_says_who_is_invited_to(self):
        page = self.client.get(reverse("club_members") + "?en=lapi")
        self.assertContains(page, "Invitas a")
        self.assertContains(page, f'action="{reverse("create_invitation")}?en=lapi"')

    def test_single_team_users_see_no_chooser(self):
        solo = User.objects.create_user("solo", password=PASSWORD, email="solo@example.com")
        create_club("Solo", "Sevilla", solo, division="500")
        self.client.login(username="solo", password=PASSWORD)
        page = self.client.get(reverse("create_team"))
        self.assertNotContains(page, "¿En qué equipo quieres crear el rival?")
        self.assertNotContains(page, "Se creará en")

    def test_match_list_groups_action_upcoming_and_played(self):
        today = datetime.date.today()
        rival = Team.objects.create(club=self.snp, name="Iconico", location="X", in_group=True)

        def make(days, draft):
            return Match.objects.create(club=self.snp, local=self.snp.own_team, visiting=rival, draft_mode=draft,
                                        start_date=today + datetime.timedelta(days=days))
        played, overdue, soon, later = make(-20, False), make(-5, True), make(2, True), make(9, True)
        page = self.client.get(reverse("list_match") + "?season=all&espacio=snp")
        order = [m.id for m in page.context["matches"]]
        self.assertEqual(order, [overdue.id, soon.id, later.id, played.id])
        self.assertEqual([m.group for m in page.context["matches"]], ["action", "upcoming", "upcoming", "played"])
        for heading in ("vencido sin cerrar", "Próximos", "Jugados"):
            self.assertContains(page, heading)

    def test_players_do_not_see_the_action_group(self):
        """Quien solo es jugador en un equipo ve sus enfrentamientos pasados sin cerrar en «Jugados»."""
        today = datetime.date.today()
        boss = User.objects.create_user("jefe", password=PASSWORD, email="jefe@example.com")
        other = create_club("Otro club", "Cádiz", boss, competition="lapi", division="")
        Membership.objects.create(user=self.user, club=other, role=Membership.MEMBER)
        rival = Team.objects.create(club=other, name="Rival LAPI", location="X", in_group=True)
        theirs = Match.objects.create(club=other, local=other.own_team, visiting=rival,
                                      start_date=today - datetime.timedelta(days=4))
        mine = Match.objects.create(club=self.snp, local=self.snp.own_team, visiting=Team.objects.create(club=self.snp, name='Iconico 2', location='X', in_group=True),
                                    start_date=today - datetime.timedelta(days=6))
        page = self.client.get(reverse("list_match") + "?season=all")
        groups = {m.id: m.group for m in page.context["matches"]}
        self.assertEqual(groups[mine.id], "action")      # capitán: sí
        self.assertEqual(groups[theirs.id], "played")    # jugador: no
        order = [m.group for m in page.context["matches"]]
        self.assertEqual(order, sorted(order, key=("action", "upcoming", "played").index))


class UniqueSelectorsTests(TestCase):
    """Los selectores comunes no se duplican: un solo include para la competición y todos los <select> con el desplegable propio."""

    def _templates(self):
        import pathlib
        return [p for p in pathlib.Path(__file__).resolve().parent.parent.rglob("templates/**/*.html")]

    def test_filters_use_the_single_row_of_dropdowns(self):
        for path in self._templates():
            self.assertNotIn("st-comp-chip", path.read_text(encoding="utf-8"), path)
            self.assertNotIn("st-type-chips", path.read_text(encoding="utf-8"), path)

    def test_no_template_opts_out_of_custom_select(self):
        for path in self._templates():
            self.assertNotIn("data-native", path.read_text(encoding="utf-8"), path)


class StatsEmptySpaceTests(TestCase):
    """Estadísticas de un equipo sin enfrentamientos cerrados cuando el otro sí los tiene."""

    def setUp(self):
        UnifiedSpacesTests.setUp(self)
        Match.objects.filter(pk=self.snp_match.pk).update(draft_mode=False)

    def test_empty_space_offers_the_other_one_without_switching(self):
        page = self.client.get(reverse("team_statistics") + "?en=lapi")
        self.assertTemplateUsed(page, "stats_empty.html")
        self.assertContains(page, "aún no tiene enfrentamientos cerrados")
        self.assertContains(page, "st-comps")
        self.assertContains(page, "?en=snp")
        self.assertEqual(self.client.session[SESSION_KEY], self.lapi.id)

    def test_space_with_matches_is_never_replaced(self):
        page = self.client.get(reverse("team_statistics") + "?en=snp")
        self.assertTemplateNotUsed(page, "stats_empty.html")
        self.assertEqual(self.client.session[SESSION_KEY], self.snp.id)

    def test_nobody_with_matches_keeps_the_plain_empty_card(self):
        Match.objects.filter(pk=self.snp_match.pk).update(draft_mode=True)
        page = self.client.get(reverse("team_statistics") + "?en=lapi")
        self.assertContains(page, "Cierra tu primer enfrentamiento y verás esto")
        self.assertNotContains(page, "aún no tiene")


class CaptainAndPlayerClubTabTests(UnifiedSpacesTests):
    """Pestaña Equipo del capitán en un club y jugador en otro: ve y puede dejar los dos."""
    client_class = TeamClient

    def test_club_tab_offers_both_clubs(self):
        page = self.client.get(reverse("club_home"))
        self.assertContains(page, "z-team-sw")
        self.assertContains(page, "Gladiadores LAPI")
        self.assertEqual(self.client.session[SESSION_KEY], self.snp.id)

    def test_club_tab_of_player_club_is_reachable(self):
        page = self.client.get(reverse("club_home") + "?en=lapi")
        self.assertEqual(self.client.session[SESSION_KEY], self.lapi.id)
        self.assertContains(page, "Abandonar Gladiadores LAPI")
        self.assertNotContains(page, "Miembros e invitaciones")

    def test_rivals_of_player_club_are_not_redirected_to_managed_club(self):
        page = self.client.get(reverse("list_teams") + "?en=lapi")
        self.assertEqual(self.client.session[SESSION_KEY], self.lapi.id)
        self.assertContains(page, "Padel Norte")

    def test_can_leave_club_where_is_player(self):
        self.client.get(reverse("club_home") + "?en=lapi")
        self.client.post(reverse("leave_club"))
        self.assertFalse(Membership.objects.filter(user=self.user, club=self.lapi).exists())
        self.assertTrue(Membership.objects.filter(user=self.user, club=self.snp).exists())


class DualRoleMatchListGroupsTests(UnifiedSpacesTests):
    """Capitán en SNP y jugador en LAPI: lo que gestiona queda pendiente hasta cerrar el acta; lo de jugador es «Próximos»."""

    def test_open_managed_matches_stay_pending_until_closed(self):
        today = datetime.date.today()
        closed = Match.objects.create(club=self.snp, local=self.snp.own_team, visiting=self.snp_match.visiting,
                                      draft_mode=False, start_date=today - datetime.timedelta(days=9))
        page = self.client.get(reverse("list_match") + "?season=all")
        groups = {m.id: m.group for m in page.context["matches"]}
        self.assertEqual(groups[self.snp_match.id], "action")    # gestiona, fecha futura
        self.assertEqual(groups[self.lapi_match.id], "upcoming")  # solo juega
        self.assertEqual(groups[closed.id], "played")
        # Lo que gestiona y sigue abierto va a la franja de pendientes (no a una sección); lo de jugador, destacado o en la lista.
        self.assertEqual([m.id for m in page.context["pending"]], [self.snp_match.id])
        self.assertContains(page, "1 enfrentamiento por preparar")
