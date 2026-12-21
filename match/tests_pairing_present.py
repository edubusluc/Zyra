"""Textos y filas del análisis de parejas para el informe, la pantalla y la API (``match.pairing.present``)."""
from types import SimpleNamespace

from django.test import SimpleTestCase
from django.utils import translation

from core.competitions import SNP
from match.pairing import engine, present
from match.tests_pairing_engine import _game, _inputs


def _called(n=10):
    return [SimpleNamespace(id=i, short_name=f"Jugador {i}") for i in range(1, n + 1)]


class PresentTests(SimpleTestCase):
    """Lo que se muestra sale del análisis guardado y no contiene porcentajes por pareja."""

    def setUp(self):
        self.log = [_game((a, b), a < 6) for a, b in ((1, 2), (3, 4), (5, 6), (7, 8), (9, 10)) * 2]
        self.data = engine.analyse(_inputs(n=12, log=self.log))
        self.called = _called(12)

    def test_rows_follow_the_official_order_and_have_no_percentages(self):
        items = present.lineups(self.data, self.called, SNP)
        self.assertGreaterEqual(len(items), 1)
        for item in items:
            sums = [row["snp_sum"] for row in item["rows"]]
            self.assertEqual(sums, sorted(sums, reverse=True))
            self.assertNotIn("%", item["explanation"])
            self.assertTrue(all(1 <= row["dots"] <= present.RELIABILITY_STEPS for row in item["rows"]))
            self.assertEqual({r["n"] for r in item["rows"]}, set(range(1, SNP.games + 1)))

    def test_alternatives_say_how_much_they_lose(self):
        for item in present.lineups(self.data, self.called, SNP)[1:]:
            self.assertRegex(item["explanation"], r"(puntos esperados|expected points)")

    def test_empty_when_there_is_no_analysis(self):
        self.assertEqual(present.lineups(None, self.called, SNP), [])
        self.assertEqual(present.summary(None, SNP), {})
        short = engine.analyse(_inputs(n=6))
        self.assertEqual(present.lineups(short, _called(6), SNP), [])

    def test_summary_reports_data_quality_and_warnings(self):
        summary = present.summary(self.data, SNP)
        self.assertEqual(summary["total"], SNP.total_points)
        self.assertIn(str(len(self.log)), summary["quality"])
        data = dict(self.data, warnings=["no_snp", "snp_stale"], equivalent=True, robustness=0.5)
        summary = present.summary(data, SNP)
        self.assertEqual(len(summary["warnings"]), 2)
        self.assertTrue(summary["equivalent_text"])
        self.assertIn("alternativas", summary["robust"])

    def test_texts_follow_the_active_language(self):
        with translation.override("en"):
            summary = present.summary(self.data, SNP)
            self.assertTrue(summary["quality"].startswith("Data:"))
            self.assertEqual(present.strategy_title(engine.STRATEGY_BEST), "Recommended")
