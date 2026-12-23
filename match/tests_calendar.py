"""Pruebas del calendario mensual de Enfrentamientos y de las imágenes de compartir por WhatsApp."""
import datetime

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Membership
from core.services import create_club
from match import month_view
from match.tests_ux import UxBase
from match.models import Match
from team.models import Team

User = get_user_model()


class MonthViewUnitTests(TestCase):
    """Cálculo de meses y semanas."""

    def test_parse_month_falls_back_to_today(self):
        today = datetime.date(2026, 10, 25)
        self.assertEqual(month_view.parse_month("2026-03", today), datetime.date(2026, 3, 1))
        for bad in ("", None, "2026-13", "2026-00", "abc", "2026-3", "0001-01"):
            self.assertEqual(month_view.parse_month(bad, today), datetime.date(2026, 10, 1))

    def test_shift_month_crosses_years(self):
        self.assertEqual(month_view.shift_month(datetime.date(2026, 1, 1), -1), datetime.date(2025, 12, 1))
        self.assertEqual(month_view.shift_month(datetime.date(2026, 12, 1), 1), datetime.date(2027, 1, 1))

    def test_weeks_start_on_monday_and_cover_the_month(self):
        weeks = month_view.month_weeks(datetime.date(2026, 11, 1))
        self.assertEqual(weeks[0][0].weekday(), 0)
        self.assertTrue(all(len(w) == 7 for w in weeks))
        self.assertIn(datetime.date(2026, 11, 30), [d for w in weeks for d in w])


class CalendarViewTests(UxBase):
    """Vista del calendario: contenido, permisos y que no envíe nada."""

    def test_current_month_lists_matches_with_links(self):
        today = timezone.localdate()
        match = self.match(today.replace(day=15))
        page = self.client.get(reverse("calendar_match"))
        self.assertContains(page, reverse("call_for_match", args=[match.public_id]))
        self.assertContains(page, "Rival")

    def test_month_param_shows_that_month_only(self):
        self.match(datetime.date(2026, 11, 14))
        self.match(datetime.date(2026, 12, 5))
        nov = self.client.get(reverse("calendar_match"), {"month": "2026-11"})
        self.assertContains(nov, "14")
        self.assertEqual(len(nov.context["agenda"]), 1)
        self.assertEqual(nov.context["month_prev"], "2026-10")
        self.assertEqual(nov.context["month_next"], "2026-12")
        self.assertEqual(self.client.get(reverse("calendar_match"), {"month": "basura"}).status_code, 200)

    def test_event_states(self):
        today = timezone.localdate()
        self.match(today)  # próximo: acta abierta y fecha de hoy en adelante
        Match.objects.create(club=self.club, local=self.own, rival_name="Amigos", start_date=today, match_type=Match.AMISTOSO)
        html = self.client.get(reverse("calendar_match")).content.decode()
        self.assertIn("z-cal-event is-upcoming", html)
        self.assertIn("is-friendly", html)
        past = self.match(today - datetime.timedelta(days=40))
        self.assertIn("z-cal-event is-open", self.client.get(
            reverse("calendar_match"), {"month": past.start_date.strftime("%Y-%m")}).content.decode())

    def test_played_match_shows_score(self):
        match = Match.objects.create(club=self.club, local=self.own, visiting=self.rival, start_date=datetime.date(2026, 5, 9),
                                     draft_mode=False, result="Victoria Local", result_points="8/4")
        page = self.client.get(reverse("calendar_match"), {"month": "2026-05"})
        self.assertContains(page, "8-4")
        self.assertContains(page, reverse("call_for_match", args=[match.public_id]))

    def test_other_clubs_matches_are_not_shown(self):
        other = User.objects.create_user("otro", password="pass-12345")
        club_b = create_club("Club B", "Madrid", other)
        rival_b = Team.objects.create(club=club_b, name="Ajeno B", location="X", in_group=True)
        Match.objects.create(club=club_b, local=club_b.own_team, visiting=rival_b, start_date=datetime.date(2026, 5, 9))
        self.assertNotContains(self.client.get(reverse("calendar_match"), {"month": "2026-05"}), "Ajeno B")

    def test_members_can_see_it_and_anonymous_cannot(self):
        member = User.objects.create_user("miembro", password="pass-12345")
        Membership.objects.create(user=member, club=self.club, role=Membership.MEMBER)
        self.client.login(username="miembro", password="pass-12345")
        self.assertEqual(self.client.get(reverse("calendar_match")).status_code, 200)
        self.client.logout()
        self.assertNotEqual(self.client.get(reverse("calendar_match")).status_code, 200)

    def test_post_is_not_allowed_and_nothing_is_sent(self):
        self.assertEqual(self.client.post(reverse("calendar_match")).status_code, 405)
        self.client.get(reverse("calendar_match"))
        self.assertEqual(len(mail.outbox), 0)

    def test_tabs_link_list_and_calendar(self):
        self.assertContains(self.client.get(reverse("list_match")), reverse("calendar_match"))
        self.assertContains(self.client.get(reverse("calendar_match")), reverse("list_match"))

    def test_same_header_and_bar_as_the_list(self):
        """UI-04: la portada y la barra salen de las mismas plantillas, así que nada se mueve al cambiar de vista."""
        for name in ("list_match", "calendar_match"):
            page = self.client.get(reverse(name))
            for template in ("includes/match_head.html", "includes/filter_bar.html", "includes/match_filters_panel.html"):
                self.assertTemplateUsed(page, template)

    def test_switching_view_keeps_the_filters(self):
        query = "season=all&match_type=amistoso&estado=jugados"
        page = self.client.get(reverse("list_match") + f"?{query}&page=1")
        self.assertEqual(page.context["view_urls"]["calendar"], f"{reverse('calendar_match')}?{query}")
        page = self.client.get(reverse("calendar_match") + f"?{query}")
        self.assertEqual(page.context["view_urls"]["list"], f"{reverse('list_match')}?{query}")

    def test_filters_by_type_status_and_rival(self):
        def match(day, **extra):
            return Match.objects.create(club=self.club, local=self.own, start_date=datetime.date(2026, 5, day), **extra)
        league = match(9, visiting=self.rival, draft_mode=False, result="Victoria Local", result_points="8/4")
        friendly = match(16, rival_name="Amigos", match_type=Match.AMISTOSO)

        def shown(**params):
            page = self.client.get(reverse("calendar_match"), {"month": "2026-05", **params})
            self.assertEqual(page.context["filter_total"], len([m for day in page.context["agenda"] for m in day["matches"]]))
            return page, [m for day in page.context["agenda"] for m in day["matches"]]
        page, matches = shown()
        self.assertEqual((matches, page.context["filters_count"]), ([league, friendly], 0))
        self.assertEqual(shown(match_type=Match.AMISTOSO)[1], [friendly])
        self.assertEqual(shown(estado="jugados")[1], [league])
        page, matches = shown(rival="Amigos", estado="proximos")
        self.assertEqual((matches, page.context["filters_count"]), ([friendly], 2))
        self.assertEqual(page.context["filter_scope"][-2:], ["Próximos", "Amigos"])
        self.assertIn("rival=Amigos", page.context["month_next_url"])
        self.assertEqual(page.context["clear_url"], reverse("calendar_match") + "?month=2026-05")
        # El calendario no ordena ni filtra por temporada: su panel no lo ofrece.
        self.assertNotContains(page, "Ordenar por")
        self.assertNotContains(page, "Buscar temporada")


class ClosedMatchBase(UxBase):
    """Enfrentamiento cerrado listo para compartir su resultado."""

    def closed_match(self):
        match = self.match()
        self.closed_call(match)
        games = self.lineup(match)
        self.client.post(reverse("enter_results", args=[match.public_id]), self.results_post(games))
        self.client.post(reverse("close_match", args=[match.public_id]))
        return match


class ResultImageTests(ClosedMatchBase):
    """Imagen vertical del resultado (botón «Compartir resultado»)."""

    def test_closed_match_returns_jpeg_1080x1350(self):
        from io import BytesIO
        from PIL import Image
        match = self.closed_match()
        page = self.client.get(reverse("call_for_match", args=[match.public_id]))
        self.assertContains(page, reverse("result_image", args=[match.public_id]))
        response = self.client.get(reverse("result_image", args=[match.public_id]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/jpeg")
        self.assertEqual(Image.open(BytesIO(response.content)).size, (1080, 1350))

    def test_rows_show_full_names_pair_first_and_only_result_colored(self):
        from unittest import mock
        from match import result_image
        match = self.closed_match()
        games = list(match.games.order_by("n_game"))
        calls = []
        real = result_image._text

        def spy(draw, xy, text, font, fill, anchor="la", spacing=0):
            calls.append((xy, text, fill))
            return real(draw, xy, text, font, fill, anchor, spacing)

        with mock.patch.object(result_image, "_text", spy):
            result_image.build_result_jpeg(match, games, "V")
        game = games[0]
        prefix = "local" if match.own_is_local else "visiting"
        names = [game.player_name(f"player_1_{prefix}"), game.player_name(f"player_2_{prefix}")]
        self.assertEqual(result_image._own_pair(game, match.own_is_local), names)
        self.assertTrue(all(" " in name for name in names))  # «Nombre Apellido», no «N. Apellido»
        own_won = (game.winner == "Local") == match.own_is_local if isinstance(game.winner, str) else None
        by_text = {text: (xy, fill) for xy, text, fill in calls}
        sets = result_image._sets(game)
        for text in (*names, sets):
            self.assertIn(text, by_text)
        pair_x, sets_x = by_text[names[0]][0][0], by_text[sets][0][0]
        self.assertLess(pair_x, sets_x)  # primero la pareja, después el resultado
        # Los nombres van siempre en el color normal; solo el resultado indica si la pareja ganó (lima) o perdió (rojo).
        self.assertEqual(by_text[names[0]][1], result_image.TEXT)
        self.assertEqual(by_text[names[1]][1], result_image.TEXT)
        if own_won:
            self.assertEqual(by_text[sets][1], result_image.LIME)
        else:
            self.assertNotEqual(by_text[sets][1], result_image.LIME)

    def spy_texts(self, match, games, outcome):
        """Textos que pinta ``build_result_jpeg``: lista de ``(texto, color)``."""
        from unittest import mock
        from match import result_image
        calls = []
        real = result_image._text

        def spy(draw, xy, text, font, fill, anchor="la", spacing=0):
            calls.append((text, fill))
            return real(draw, xy, text, font, fill, anchor, spacing)

        with mock.patch.object(result_image, "_text", spy):
            result_image.build_result_jpeg(match, games, outcome)
        return calls

    def test_whole_match_no_show_names_the_team_instead_of_an_empty_row(self):
        """R-06: sin partidos (acta cerrada por «No presentado») el panel dice quién no se presentó."""
        match = self.closed_match()
        match.games.all().delete()
        match.no_show = Match.NO_SHOW_RIVAL
        match.save()
        texts = [text for text, _color in self.spy_texts(match, [], "V")]
        self.assertIn("NO PRESENTADO", texts)
        self.assertIn(match.no_show_team, texts)
        self.assertNotIn("—", texts)

    def test_heavy_defeat_shows_a_points_pill_on_every_decided_row(self):
        """R-08: en un 0-12 por parejas no presentadas todas las filas muestran su cifra, no solo la que lleva los 12."""
        from match import result_image
        match = self.closed_match()
        games = list(match.games.order_by("n_game"))
        loser = result_image.outcomes.WINNER_VISITING if match.own_is_local else result_image.outcomes.WINNER_LOCAL
        for i, game in enumerate(games):
            game.winner = loser
            game.score = 12 if i == len(games) - 1 else 0
            game.no_show = "own" if i >= len(games) - 2 else ""
        texts = [text for text, _color in self.spy_texts(match, games, "D")]
        self.assertEqual(texts.count("0"), len(games))

    def test_open_match_has_no_image(self):
        match = self.match()
        self.assertEqual(self.client.get(reverse("result_image", args=[match.public_id])).status_code, 404)

    def test_other_club_cannot_see_it(self):
        match = self.closed_match()
        other = User.objects.create_user("otro", email="otro@example.com", password="pass-12345")
        create_club("Club B", "Madrid", other)
        self.client.logout()
        self.client.login(username="otro", password="pass-12345")
        self.assertEqual(self.client.get(reverse("result_image", args=[match.public_id])).status_code, 404)


class LineupImageTests(UxBase):
    """Botón de compartir de la tarjeta «Parejas» y su imagen de la alineación."""

    def aligned_match(self):
        match = self.match()
        self.closed_call(match)
        self.lineup(match)
        return match

    def test_button_shows_only_with_pairs(self):
        match = self.match()
        self.closed_call(match)
        url = reverse("lineup_image", args=[match.public_id])
        self.assertNotContains(self.client.get(reverse("call_for_match", args=[match.public_id])), url)
        self.lineup(match)
        page = self.client.get(reverse("call_for_match", args=[match.public_id]))
        self.assertContains(page, url)
        self.assertNotContains(page, "wa.me/?text")

    def test_returns_jpeg_1080x1350(self):
        from io import BytesIO
        from PIL import Image
        match = self.aligned_match()
        response = self.client.get(reverse("lineup_image", args=[match.public_id]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/jpeg")
        self.assertEqual(Image.open(BytesIO(response.content)).size, (1080, 1350))

    def test_without_pairs_has_no_image(self):
        match = self.match()
        self.closed_call(match)
        self.assertEqual(self.client.get(reverse("lineup_image", args=[match.public_id])).status_code, 404)

    def test_other_club_cannot_see_it(self):
        match = self.aligned_match()
        other = User.objects.create_user("otro", email="otro@example.com", password="pass-12345")
        create_club("Club B", "Madrid", other)
        self.client.logout()
        self.client.login(username="otro", password="pass-12345")
        self.assertEqual(self.client.get(reverse("lineup_image", args=[match.public_id])).status_code, 404)

    def test_snp_pairs_sum_the_points_of_both_players(self):
        from match.lineup_image import lineup_pairs
        match = self.aligned_match()
        games = list(match.games.order_by("n_game"))
        for player in self.players:
            player.snp_score = 1000
            player.save()
        match.refresh_from_db()
        totals = [total for _, _, total in lineup_pairs(match, games)]
        self.assertEqual(totals, [2000] * len(totals))
        first = games[0].player_1_local or games[0].player_1_visiting
        type(first).objects.filter(pk=first.pk).update(snp_score=None)
        games = list(match.games.order_by("n_game").select_related("player_1_local", "player_2_local", "player_1_visiting", "player_2_visiting"))
        self.assertIsNone(lineup_pairs(match, games)[0][2])

    def test_team_photo_is_used_without_ring(self):
        import tempfile
        from io import BytesIO
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings
        from PIL import Image
        match = self.aligned_match()
        buffer = BytesIO()
        Image.new("RGBA", (200, 200), (255, 0, 0, 255)).save(buffer, "PNG")
        with tempfile.TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            team = match.local if match.local.is_own else match.visiting
            team.photo.save("escudo.png", SimpleUploadedFile("escudo.png", buffer.getvalue()))
            response = self.client.get(reverse("lineup_image", args=[match.public_id]))
            image = Image.open(BytesIO(response.content)).convert("RGB")
            x = 188 if match.own_is_local else 892
            self.assertGreater(image.getpixel((x, 386))[0], 200)  # el centro del escudo es la foto roja
            self.assertLess(image.getpixel((x - 80, 386))[0], 120)  # y fuera de ella no hay anillo ni círculo
