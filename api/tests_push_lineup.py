"""Tests del aviso push de la alineación (``api.push_lineup``, disparado desde ``match.lineup``)."""
import json
from unittest import mock

import httpx
from django.test import override_settings

from api import apns, push_lineup
from api.tests_push_reminders import APNS_SETTINGS, FakeApple, ReminderBase
from match import lineup
from match.models import Game
from players.models import Player


@override_settings(**APNS_SETTINGS)
class LineupPushTests(ReminderBase):
    """Qué se avisa al crear las parejas y al cambiarlas, y a quién."""

    def setUp(self):
        """Además del jugador con cuenta y su compañero, otro compañero para poder cambiarlo."""
        super().setUp()
        self.call.players.add(self.mate)
        self.other = Player.objects.create(club=self.club, name="Ana", last_name="Soto", in_team=True)
        self.call.players.add(self.other)
        self.apple = FakeApple()
        real = apns.ApnsClient
        patcher = mock.patch.object(apns, "ApnsClient", lambda: real(transport=httpx.MockTransport(self.apple)))
        patcher.start()
        self.addCleanup(patcher.stop)

    def save(self, pairs, update=False):
        """Guarda la alineación (crea o actualiza) y ejecuta los avisos de ``on_commit``."""
        with self.captureOnCommitCallbacks(execute=True):
            if update:
                games = {g.n_game: g for g in Game.objects.filter(match=self.match)}
                lineup.update_games(self.match, [(games[n], a, b) for n, (a, b) in enumerate(pairs, start=1)])
            else:
                lineup.create_games(self.match, [(None, a, b) for a, b in pairs])

    def alerts(self):
        """Título y cuerpo de cada aviso enviado."""
        return [(a["title"], a["body"]) for a in (json.loads(r.content)["aps"]["alert"] for r in self.apple.requests)]

    def test_new_lineup_notifies_the_player(self):
        """Al crear las parejas, el jugador con cuenta recibe «Ya estás alineado» con pareja, compañero y datos del partido."""
        self.save([(self.player, self.mate)])
        self.assertEqual(self.alerts(), [(
            "Ya estás alineado",
            "Partido SNP: juegas la Pareja 1 con Pau Ruiz. Lunes 14 de diciembre a las 14:00 en Pistas Norte VS Club Sur")])

    def test_lapi_speaks_of_match(self):
        """En LAPI se habla de partido y no de pareja."""
        self.club.competition = "lapi"
        self.club.save()
        self.save([(self.player, self.mate)])
        self.assertIn("Partido LAPI: juegas el Partido 1 con Pau Ruiz.", self.alerts()[0][1])

    def test_change_partner_notifies_only_the_affected(self):
        """Cambiar de compañero avisa al jugador con «Tu alineación ha cambiado»; guardar igual no envía nada."""
        self.save([(self.player, self.mate)])
        self.apple.requests.clear()
        self.save([(self.player, self.mate)], update=True)
        self.assertEqual(self.alerts(), [])
        self.save([(self.player, self.other)], update=True)
        self.assertEqual(self.alerts(), [(
            "Tu alineación ha cambiado",
            "Partido SNP: ahora juegas la Pareja 1 con Ana Soto. Lunes 14 de diciembre a las 14:00 en Pistas Norte VS Club Sur")])

    def test_moved_to_bench(self):
        """Quien sale de la alineación recibe que pasa a suplente."""
        self.save([(self.player, self.mate)])
        self.apple.requests.clear()
        self.save([(self.mate, self.other)], update=True)
        self.assertEqual(self.alerts(), [(
            "Tu alineación ha cambiado",
            "Partido SNP: ya no juegas, pasas a suplente. Lunes 14 de diciembre a las 14:00 en Pistas Norte VS Club Sur")])

    def test_english(self):
        """El texto sale en el idioma registrado del iPhone."""
        self.device.language = "en"
        self.device.save()
        self.save([(self.player, self.mate)])
        title, body = self.alerts()[0]
        self.assertEqual(title, "You're lined up")
        self.assertTrue(body.startswith("SNP match: you play Pair 1 with Pau Ruiz. Monday, December 14 at 14:00 at Pistas Norte"))

    @override_settings(APNS_KEY_PATH="", APNS_KEY_BASE64="")
    def test_not_configured_does_nothing(self):
        """Sin los ajustes de APNs, guardar las parejas funciona y no se envía nada."""
        self.save([(self.player, self.mate)])
        self.assertEqual(self.apple.requests, [])

    def test_failure_does_not_break_saving(self):
        """Un error al avisar no impide guardar las parejas."""
        with mock.patch.object(push_lineup, "lineup_snapshot", side_effect=RuntimeError("boom")):
            with self.assertLogs("api.push_lineup", level="ERROR"):
                self.save([(self.player, self.mate)])
        self.assertTrue(Game.objects.filter(match=self.match, n_game=1).exists())
