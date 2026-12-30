"""Datos de los gráficos dibujados en plantilla (data_analyse.comparison, team_card, squad_compare y my_form)."""
import re

from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from core.templatetags.zyra_format import abs_points, season_short
from data_analyse import comparison, my_form, team_card
from data_analyse.templatetags.charts import split_bar
from data_analyse.tests_extra import ClubDataMixin
from data_analyse.views import build_game_log, players_charts
from match.models import Match
from players.models import Player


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


class ScoreChartTests(SimpleTestCase):
    """«Puntos SNP por temporada»: cada cifra con su cambio."""

    def test_changes_and_heights(self):
        chart = comparison.score_chart(['24-25', '25-26', '26-27'], [100, 300, 200])
        self.assertEqual([(c['change'], c['y']) for c in chart['cols']], [(None, '100.00'), (200, '0.00'), (-100, '50.00')])
        self.assertEqual(chart['line'], '16.67,100.00 50.00,0.00 83.33,50.00')

    def test_flat_score_and_single_season(self):
        self.assertEqual({c['y'] for c in comparison.score_chart(['a', 'b'], [5, 5])['cols']}, {'50.00'})
        self.assertIsNone(comparison.score_chart(['a'], [5]))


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

    def test_score_change_has_its_arrow(self):
        html = render_to_string('includes/score_chart.html', {'snp_chart': comparison.score_chart(['2024-2025', '2025-2026'], [300, 100])})
        self.assertIn('▼', html)
        self.assertNotIn('-200', html)


class ChartPagesTests(ClubDataMixin, TestCase):
    """Las páginas traen los gráficos dibujados: sin JavaScript se leen igual."""

    def test_team_points_by_round_link_to_the_match(self):
        Match.objects.filter(pk__in=[self.m1.pk, self.m2.pk]).update(result_points='3/9')
        page = self.client.get(reverse('team_statistics'), {'season': '2025-2026'})
        bars = page.context['points_card']['bars']
        self.assertEqual(len(bars), 2)
        self.assertEqual(bars[-1]['match'], self.m2.public_id)
        self.assertContains(page, bars[-1]['rival'])
        self.assertContains(page, 'data-chart-detail', count=len(bars) + len(page.context['attendance']['rows']))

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
