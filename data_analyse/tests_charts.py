"""Datos de los gráficos dibujados en plantilla (data_analyse.comparison, team_card, squad_compare y my_form)."""
import datetime
import re

from django.contrib.auth import get_user_model
from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from core.templatetags.zyra_format import abs_points, season_short
from data_analyse import comparison, my_form, team_card
from data_analyse.attendance import attendance_card, signup_attendance
from data_analyse.pairs import pair_map
from data_analyse.sets import by_set
from data_analyse.templatetags.charts import split_bar
from data_analyse.tests_extra import ClubDataMixin
from data_analyse.views import build_game_log, players_charts
from call.models import Availability, Call
from core.models import Membership
from match.models import Match
from players.models import Player, SnpScoreHistory


def season(name, wins, losses):
    """Fila de temporada como las de las fichas."""
    played = wins + losses
    return {'season': name, 'played': played, 'wins': wins, 'losses': losses, 'pct': 100 * wins / played}


class SeasonChartTests(SimpleTestCase):
    """«Temporada a temporada»: ninguna temporada se oculta y las de pocos partidos se marcan."""

    def test_short_seasons_are_kept_and_marked(self):
        few = comparison.MIN_TREND_GAMES - 1
        chart = comparison.season_chart([season('2024-2025', 6, 2), season('2025-2026', few, 0)])
        self.assertEqual([(c['season'], c['few']) for c in chart], [('2024-2025', False), ('2025-2026', True)])

    def test_no_seasons_no_chart(self):
        self.assertEqual(comparison.season_chart([]), [])

    def test_columns_slide_when_there_are_many_seasons(self):
        seasons = [{**season(f'{year}-{year + 1}', 6, 2), 'matches': 8, 'points': 17} for year in range(2006, 2026)]
        page = render_to_string('includes/season_chart.html', {'season_chart': comparison.season_chart(seasons)})
        self.assertEqual(page.count('data-chart-item'), 20)
        self.assertIn('style="--n: 20"', page)
        self.assertIn('class="z-ch-scroll"', page)


class SetBySetTests(SimpleTestCase):
    """«Set a set»: ganados y perdidos del primer, el segundo y el tercer set."""

    def test_each_set_on_its_own(self):
        games = [{'won': True, 'sets': [(4, 6), (7, 6), (6, 2)]}, {'won': False, 'sets': [(6, 4), (3, 6), (8, 10)]},
                 {'won': True, 'sets': [(6, 0), (3, 3)]}, {'won': True, 'sets': []}]
        rows = by_set(games)
        self.assertEqual([(r['won'], r['lost'], r['pct']) for r in rows], [(2, 1, 67), (1, 1, 50), (1, 1, 50)])
        # El set a medias (3-3) no cuenta y los puntos del super tie-break no son juegos.
        self.assertEqual([(r['games_won'], r['games_lost']) for r in rows], [(16, 10), (10, 12), (6, 2)])

    def test_nothing_without_sets(self):
        self.assertEqual(by_set([{'won': True, 'sets': []}]), [])


class PairMapTests(SimpleTestCase):
    """«Mapa de parejas»: todas las posibles, con las que faltan por probar."""

    def test_balance_and_untried_pairs(self):
        players = [Player(id=i, name=name) for i, name in enumerate('ABCD', start=1)]
        log = [{'pair': (1, 2), 'won': True}, {'pair': (1, 2), 'won': False}, {'pair': (1, 3), 'won': True}, {'pair': (1, 9), 'won': True}]
        result = pair_map(log, players)
        self.assertEqual((result['tried'], result['total'], result['size']), (2, 6, 4))
        first = result['rows'][0]
        self.assertEqual([c['css'] for c in first['cells']], ['', 'is-d', 'is-w', ''])
        self.assertEqual([c['player'].name for c in first['partners']], ['B', 'C'])
        self.assertEqual([p.name for p in first['untried']], ['D'])
        self.assertIsNone(pair_map([], players))


class SeasonLinesTests(SimpleTestCase):
    """Líneas de «Yo»: una por competición, con su detalle y sin tapar los puntos iguales."""

    def test_missing_seasons_and_overlapping_points(self):
        comps = [{'code': 'snp', 'name': 'SNP'}, {'code': 'lapi', 'name': 'LAPI'}]
        chart = comparison.season_lines(['25', '26'], comps, [[40, 98], [None, 100]], [[{'won': 2}, {'won': 5}], [{}, {'won': 3}]])
        first, second = chart['cols']
        self.assertEqual([m['y'] for m in first['marks']], ['60.00', None])
        self.assertEqual(([m['close'] for m in first['marks']], [m['close'] for m in second['marks']]), ([False, False], [True, True]))
        self.assertEqual(second['marks'][1]['won'], 3)
        self.assertEqual([line['points'] for line in chart['lines']], ['25.00,60.00 75.00,2.00', '75.00,0.00'])


class SplitBarTests(SimpleTestCase):
    """La barra común: igual con pocos casos que con muchos."""

    def bar(self, *parts):
        """HTML de la barra."""
        return str(split_bar(*parts))

    def test_same_bar_for_few_and_many_cases(self):
        few, many = self.bar('is-w', 3, 'is-l', 1), self.bar('is-w', 76, 'is-l', 54)
        self.assertEqual((few.count('<b '), many.count('<b ')), (2, 2))
        self.assertIn('style="flex-grow: 76">76</b>', many)

    def test_empty_parts_are_left_out(self):
        self.assertNotIn('is-l', self.bar('is-w', 5, 'is-l', 0))
        self.assertEqual(self.bar('is-w', 0, 'is-l', None), '')

    def test_large_numbers_stay_valid_css(self):
        with override_settings(USE_THOUSAND_SEPARATOR=True):
            self.assertIn('flex-grow: 1234"', self.bar('is-w', 1234))


class BalanceTests(SimpleTestCase):
    """«Balance de partidos por jugador»: eje común y nombre corto en móvil."""

    def test_rows_scale_and_order(self):
        chart = [{'player': 'Ana Gil', 'data': [1, 2, 3, 0]}, {'player': 'Eva Sanz', 'data': [2, 1, 6, 3]},
                 {'player': 'Sin Partidos', 'data': [0, 0, 0, 0]}]
        balance = team_card.balance_rows(chart, [Player(name='ANA', last_name='GIL ROJO')])
        self.assertEqual([(r['name'], r['won'], r['lost'], r['pct']) for r in balance['rows']],
                         [('Eva Sanz', 8, 4, 67), ('Ana Gil', 4, 2, 67), ('Sin Partidos', 0, 0, None)])
        self.assertAlmostEqual(float(balance['lost_side']) + float(balance['won_side']), 100, places=1)
        self.assertEqual([float(r['won_width']) for r in balance['rows']], [100, 50, 0])
        self.assertIsNone(team_card.balance_rows([]))

    def test_initial_name(self):
        for name, last_name, expected in (('JOSE MARIA', 'CANO RAYA', 'J. Cano'), ('Eduardo', 'de la Torre Gil', 'E. Torre'), ('Ana', '', 'Ana')):
            self.assertEqual(team_card.initial_name(Player(name=name, last_name=last_name)).strip(), expected)


class RingTests(SimpleTestCase):
    """Anillo de «Mi forma»: ganados y perdidos con un hueco entre los dos."""

    def test_arcs(self):
        ring = my_form._ring(1, 1)
        self.assertEqual(ring['win'], ring['loss'])
        self.assertLess(ring['win'] + ring['loss'], my_form.RING_LENGTH)
        full = my_form._ring(3, 0)
        self.assertEqual((full['win'], full['loss']), (round(my_form.RING_LENGTH, 1), 0))
        self.assertIsNone(my_form._ring(0, 0))


class FormatTests(SimpleTestCase):
    """Filtros de los gráficos."""

    def test_season_short_and_abs_points(self):
        self.assertEqual(season_short('2025-2026'), '25-26')
        self.assertEqual(abs_points(-29), '29')


class ChartPagesTests(ClubDataMixin, TestCase):
    """Las páginas traen los gráficos dibujados: sin JavaScript se leen igual."""

    def test_team_points_by_round_link_to_the_match(self):
        Match.objects.filter(pk__in=[self.m1.pk, self.m2.pk]).update(result_points='3/9')
        page = self.client.get(reverse('team_statistics'), {'season': '2025-2026'})
        bars = page.context['points_card']['bars']
        self.assertEqual(len(bars), 2)
        self.assertEqual(bars[-1]['match'], self.m2.public_id)
        self.assertContains(page, bars[-1]['rival'])
        self.assertContains(page, 'data-chart-detail', count=len(bars) + len(page.context['set_columns']) + len(page.context['attendance']['rows']))

    def test_attendance_rows_know_their_match(self):
        row = self.client.get(reverse('team_statistics'), {'season': '2025-2026'}).context['attendance']['rows'][-1]
        self.assertEqual((row['match'], row['date']), (self.m2.public_id, self.m2.start_date))

    def test_player_form_goes_from_oldest_to_newest(self):
        page = self.client.get(reverse('player_statistics'), {'player': self.a.public_id})
        games = page.context['form_games']
        self.assertEqual(games, sorted(games, key=lambda g: g['date']))
        # Todos los recuadros miden lo mismo: solo cambia el lado, ganado o perdido.
        self.assertEqual(set(re.findall(r'class="(z-ch-result[^"]*)"', page.content.decode()))
                         - {'z-ch-result is-w', 'z-ch-result is-l'}, set())

    def test_squad_dots_never_name_a_teammate(self):
        page = self.client.get(reverse('player_statistics'), {'player': self.a.public_id})
        for row in page.context['squad_compare']['rows'] if page.context['squad_compare'] else []:
            if not row.get('empty'):
                self.assertTrue(all(0 <= x <= 100 for x in row['spread']['others']))

    def test_team_page_lists_five_players_and_links_to_the_rest(self):
        for i in range(4):
            Player.objects.create(club=self.club, name=f"Extra{i}", last_name="X", joined_season="2020-2021")
        page = self.client.get(reverse('team_statistics'), {'season': '2025-2026'})
        total = page.context['roster']['total']
        self.assertGreater(total, 5)
        self.assertContains(page, '<th scope="row"><a href=', count=5)
        self.assertContains(page, f'Ver los {total} jugadores')
        self.assertContains(page, f"{reverse('player_statistics')}?season=2025-2026&amp;match_type=")
        full = self.client.get(reverse('player_statistics'), {'season': '2025-2026'})
        self.assertContains(full, '<th scope="row"><a href=', count=total)

    def test_low_win_rate_is_not_lime(self):
        rows = [r for r in self.client.get(reverse('player_statistics')).context['roster']['rows'] if r['pct'] is not None]
        page = self.client.get(reverse('player_statistics'))
        self.assertContains(page, '<b class="is-low">', count=sum(r['pct'] < 50 for r in rows))

    def test_player_calls_bar_uses_the_real_lineups(self):
        page = self.client.get(reverse('player_statistics'), {'player': self.e.public_id})
        self.assertContains(page, "Se apunta y no juega")
        self.assertContains(page, '<b class="is-w2" style="flex-grow: 2">2</b>')


class MyCallsTests(ClubDataMixin, TestCase):
    """«Convocatorias» de «Yo»: jugadas, apuntadas sin jugar y perdidas, según las alineaciones."""

    def test_signed_without_playing(self):
        for player, expected in ((self.c, (2, 0)), (self.e, (0, 2))):
            log = build_game_log(player, None)
            for season_name in (None, '2025-2026'):
                calls = players_charts([player], [log], season_name, None)['comp_calls'][0]
                self.assertEqual((calls['lineup']['aligned'], calls['lineup']['benched']), expected)
                self.assertEqual(calls['calls']['signed'], sum(expected))


class AnswersTests(ClubDataMixin, TestCase):
    """Convocatorias: quién juega, quién se apunta sin jugar y qué respondió quien no está en la lista."""

    def setUp(self):
        super().setUp()
        self.f, self.g = (Player.objects.create(club=self.club, name=n, last_name="X", joined_season="2020-2021") for n in ("Fabio", "Gael"))
        Call.objects.get(match=self.m1).players.set([self.a, self.b, self.c, self.d])
        # E dijo que sí y se quedó fuera; F dijo que no; G no respondió. A está apuntado aunque respondió «No».
        for player, answer in ((self.e, "yes"), (self.f, "no"), (self.a, "no")):
            Availability.objects.create(match=self.m1, player=player, answer=answer)

    def member(self):
        """Cliente de un jugador del club, sin permisos de gestión."""
        user = get_user_model().objects.create_user("jugador", password="pass-12345")
        Membership.objects.create(user=user, club=self.club, role=Membership.MEMBER)
        self.client.force_login(user)
        return user

    def test_every_column_adds_up_to_the_squad(self):
        rows = attendance_card(self.club, "2025-2026", names=True)['rows']
        keys = ('played', 'benched', 'yes', 'maybe', 'no', 'none')
        self.assertEqual([[r[k] for k in keys] for r in rows], [[4, 0, 1, 0, 1, 1], [4, 1, 0, 0, 0, 2]])
        self.assertTrue(all(sum(r[k] for k in keys) == r['eligible'] for r in rows))
        self.assertEqual(rows[0]['left_out'], [self.e.short_name])
        total = attendance_card(self.club)['rows'][0]
        self.assertEqual([total[k] for k in keys], [8, 1, 1, 0, 1, 3])

    def test_api_attendance_does_not_change(self):
        for row in signup_attendance(self.club, "2025-2026")['rows']:
            self.assertEqual(set(row), {'season', 'label', 'day', 'date', 'rival', 'match', 'signed', 'eligible', 'pct', 'ratio'})

    def test_only_managers_see_the_names(self):
        url, params = reverse('team_statistics'), {'season': '2025-2026'}
        self.assertContains(self.client.get(url, params), "Dijeron «Sí» y no están en la convocatoria")
        self.member()
        self.assertNotContains(self.client.get(url, params), "Dijeron «Sí» y no están en la convocatoria")

    def test_answers_of_a_player_are_for_them_and_the_managers(self):
        url, params = reverse('player_statistics'), {'player': self.e.public_id, 'season': 'all'}
        rate = self.client.get(url, params).context['signup_rate']
        self.assertEqual(rate['answers'], {'yes': 1, 'maybe': 0, 'no': 0, 'none': 0})
        self.assertEqual(sum(rate['answers'].values()), rate['missed'])
        user = self.member()
        page = self.client.get(url, params)
        self.assertNotIn('answers', page.context['signup_rate'])
        self.assertNotContains(page, "Dijo «Sí»")
        self.assertContains(page, "No se apunta")
        Player.objects.filter(pk=self.e.pk).update(user=user)
        self.assertContains(self.client.get(url, params), "Dijo «Sí»")

    def test_answers_stop_counting_when_the_player_leaves(self):
        Player.objects.filter(pk=self.f.pk).update(left_on=self.m1.start_date, in_team=False)
        self.f.refresh_from_db()
        rate = self.client.get(reverse('player_statistics'), {'player': self.f.public_id, 'season': 'all'}).context['signup_rate']
        self.assertEqual((rate['missed'], rate['answers']), (1, {'yes': 0, 'maybe': 0, 'no': 1, 'none': 0}))

    def test_pair_map_is_only_for_managers(self):
        url = reverse('pair_statistics')
        page = self.client.get(url, {'season': 'all'})
        self.assertEqual((page.context['pair_map']['tried'], page.context['pair_map']['total']), (2, 21))
        self.assertContains(page, "js/pair-map.js")
        self.member()
        page = self.client.get(url, {'season': 'all'})
        self.assertNotIn('pair_map', page.context)
        self.assertNotContains(page, "Mapa de parejas")


class SnpCurveTests(ClubDataMixin, TestCase):
    """«Puntos SNP»: cada actualización con el puesto y los partidos jugados desde la anterior."""

    def score(self, player, season_name, *points):
        """Guarda actualizaciones ``(año, mes, día, puntos)`` de ``player`` en una temporada."""
        for year, month, day, score in points:
            SnpScoreHistory.objects.create(player=player, season=season_name, date=datetime.date(year, month, day), score=score)

    def curve(self, season_name):
        """Página de la ficha de A en esa temporada."""
        return self.client.get(reverse('player_statistics'), {'player': self.a.public_id, 'season': season_name})

    def test_one_season(self):
        self.score(self.a, '2025-2026', (2025, 9, 30, 40), (2025, 10, 14, 60), (2025, 11, 4, 50))
        self.score(self.b, '2025-2026', (2025, 9, 30, 45), (2025, 10, 14, 30), (2025, 11, 4, 70))
        page = self.curve('2025-2026')
        curve = page.context['snp_curve']
        rows = curve['modes'][0]['rows']
        self.assertEqual([(r['change'], r['rank'], len(r['games'])) for r in rows], [(None, 2, 0), (20, 1, 1), (-10, 2, 1)])
        self.assertEqual([r['y'] for r in rows], ['100.00', '0.00', '50.00'])
        # En el puesto, el 1.º va arriba.
        self.assertEqual([r['y'] for r in curve['modes'][1]['rows']], ['100.00', '0.00', '100.00'])
        self.assertIsNone(curve['seasons'])
        self.assertContains(page, "Puesto en el equipo")
        self.assertNotContains(page, "▼ -")

    def test_all_seasons_are_one_curve_with_a_summary_each(self):
        self.score(self.a, '2024-2025', (2025, 5, 1, 30), (2025, 6, 1, 35))
        self.score(self.a, '2025-2026', (2025, 10, 1, 50), (2025, 11, 1, 45))
        curve = self.curve('all').context['snp_curve']
        self.assertEqual((curve['size'], curve['change'], curve['first_season']), (4, 15, '2024-2025'))
        self.assertEqual([(s['season'], s['score'], s['change'], s['top']) for s in curve['seasons']],
                         [('2025-2026', 45, 10, 50), ('2024-2025', 35, 5, 35)])
        self.assertEqual([r['new_season'] for r in curve['modes'][0]['rows']], [False, False, True, False])

    def test_a_late_start_does_not_pile_up_old_matches(self):
        self.score(self.a, '2025-2026', (2026, 1, 10, 40), (2026, 1, 17, 41))
        self.assertEqual([len(r['games']) for r in self.curve('2025-2026').context['snp_curve']['modes'][0]['rows']], [0, 0])

    def test_one_update_is_not_a_curve(self):
        self.score(self.a, '2025-2026', (2025, 10, 14, 60))
        self.assertIsNone(self.curve('2025-2026').context['snp_curve'])


class TeamRingTests(ClubDataMixin, TestCase):
    """«Por número de partido» de Equipo: el anillo reparte los ganados."""

    def test_ring_shares_the_wins(self):
        page = self.client.get(reverse('team_statistics'), {'season': '2025-2026'})
        share = page.context['game_share']
        self.assertEqual((share['total'], [s['played'] for s in share['segments']]), (3, [2, 0, 1, 0, 0]))
        self.assertContains(page, "El anillo reparte los partidos ganados")
        self.assertContains(page, "Set a set")
        self.assertNotContains(page, "Set decisivo")

    def test_ring_in_english(self):
        self.client.cookies['django_language'] = 'en'
        self.assertContains(self.client.get(reverse('team_statistics'), {'season': '2025-2026'}), '<b>3</b><small>won</small>')
