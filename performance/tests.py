"""Tests de los cálculos de Rendimiento (``performance.calc``), sin base de datos."""
from types import SimpleNamespace

from django.test import SimpleTestCase

from . import calc


def recording(**values):
    """Una grabación mínima para las medias."""
    base = {"pulse_avg": None, "pulse_max": None, "zones": None, "thirds": None, "play_seconds": 3600,
            "calories_active": None, "calories_total": None}
    return SimpleNamespace(**{**base, **values})


class ZonesTests(SimpleTestCase):
    """Zonas de esfuerzo y tramos del pulso."""

    def test_limits(self):
        """Con máximo 200: 139 es suave, 140 y 170 son medio y 171 es alto; los huecos no cuentan."""
        self.assertEqual(calc.zones([139, 140, 170, 171, None], 10, 200), {"low": 10, "mid": 20, "high": 10})

    def test_without_max_or_readings(self):
        """Sin pulso máximo o sin lecturas no hay zonas."""
        self.assertIsNone(calc.zones([120], 10, None))
        self.assertIsNone(calc.zones([None, None], 10, 190))

    def test_thirds(self):
        """Inicio, mitad y final; un tramo sin lecturas queda vacío, no a cero."""
        self.assertEqual(calc.thirds([100, 110, None, None, 150, 170], 10, 60), [105, None, 160])

    def test_last_reading_counts(self):
        """La lectura que cae justo al terminar entra en el tramo final."""
        self.assertEqual(calc.thirds([100, 120, 140, 180], 10, 30), [100, 120, 160])

    def test_percentages_add_up(self):
        """Los porcentajes redondeados suman siempre 100."""
        self.assertEqual(calc.percentages({"low": 10, "mid": 10, "high": 10}), {"low": 34, "mid": 33, "high": 33})
        self.assertIsNone(calc.percentages({"low": 0, "mid": 0, "high": 0}))


class SetsTests(SimpleTestCase):
    """Dónde empieza cada set."""
    SCORES = [(6, 4), (3, 6), (7, 5)]

    def test_estimated_example_of_the_contract(self):
        """6-4, 3-6 y 7-5 en 93 minutos: 30, 27 y 36 minutos."""
        self.assertEqual(calc.split_sets(93 * 60, self.SCORES, [], []), ("estimated", [0, 30 * 60, 57 * 60]))

    def test_marks_win_and_adjusted_wins_over_marks(self):
        """Marcados antes que estimados y ajustados antes que marcados."""
        self.assertEqual(calc.split_sets(5000, self.SCORES, [0, 10, 20], []), ("marked", [0, 10, 20]))
        self.assertEqual(calc.split_sets(5000, self.SCORES, [0, 10, 20], [0, 30, 40]), ("adjusted", [0, 30, 40]))

    def test_marks_left_halfway(self):
        """Si se marcaron menos sets de los que hubo, se estiman."""
        self.assertEqual(calc.split_sets(3100, self.SCORES, [0, 10], [])[0], "estimated")

    def test_without_result(self):
        """Sin resultado valen las marcas; sin marcas no se sabe."""
        self.assertEqual(calc.split_sets(3000, [], [0, 900], []), ("marked", [0, 900]))
        self.assertEqual(calc.split_sets(3000, [], [], []), (None, []))

    def test_injury_is_not_estimated(self):
        """Con un marcador completado por lesión no se inventa el reparto."""
        self.assertEqual(calc.split_sets(3000, [(6, 4), (6, 2)], [], [], incomplete=True), (None, []))

    def test_super_tiebreak_weighs_as_games(self):
        """Un super tie-break 10-8 pesa como 3 juegos, no como 18."""
        self.assertEqual(calc.split_sets(2300, [(6, 4), (4, 6), (10, 8)], [], []), ("estimated", [0, 1000, 2000]))


class AveragesTests(SimpleTestCase):
    """Medias de un lado de la comparativa."""

    def test_each_match_weighs_the_same(self):
        """La media es por partido y uno sin pulso solo cuenta en lo que tiene."""
        data = calc.averages([
            (recording(pulse_avg=140, pulse_max=180, zones={"low": 0, "mid": 0, "high": 60}, thirds=[130, None, 150],
                       calories_active=600), True),
            (recording(pulse_avg=120, pulse_max=160, zones={"low": 6000, "mid": 0, "high": 0}, thirds=[110, 120, 130],
                       play_seconds=7200, calories_active=600), False),
            (recording(play_seconds=1800), None),
        ])
        self.assertEqual((data["matches"], data["with_pulse"], data["pulse_avg"], data["pulse_max"]), (3, 2, 130, 170))
        self.assertEqual(data["effort"], {"low": 50, "mid": 0, "high": 50})
        self.assertEqual(data["thirds"], [120, 120, 140])
        self.assertEqual((data["play_seconds"], data["calories_active"], data["calories_per_hour"]), (4200, 600, 450))
        self.assertEqual((data["won"], data["decided"]), (1, 2))

    def test_empty(self):
        """Sin partidos no hay media."""
        self.assertIsNone(calc.averages([]))
