"""Tests del aviso push de alineación (``api.lineup_push``): a quién se avisa, con qué texto y cuándo no se envía."""
import datetime
from unittest import mock

from django.test import override_settings
from django.utils import timezone

from api import apns, lineup_push, tokens
from api.models import PushDevice
from api.tests_push_reminders import APNS_SETTINGS, ReminderBase
from match import lineup
from match.models import Match
from players.models import Player


@override_settings(**APNS_SETTINGS)
class LineupPushTests(ReminderBase):
    """Cinco parejas del club para un enfrentamiento de dentro de una semana; los jugadores 0 a 3 tienen iPhone."""

    def setUp(self):
        """Convoca a once jugadores y sustituye el hilo de envío por una lista con lo que se mandaría."""
        super().setUp()
        self.match.start_date = timezone.localdate() + datetime.timedelta(days=7)
        self.match.start_time = datetime.time(18, 0)
        self.match.save()
        extra = [Player.objects.create(club=self.club, name=f"J{n}", last_name="X", in_team=True) for n in range(9)]
        self.players = [self.player, self.mate, *extra]
        self.call.players.add(*self.players)
        for n, player in enumerate(self.players[1:4], start=1):
            user = self.captain.__class__.objects.create_user(f"u{n}", f"u{n}@example.com", "Clave-Segura-123")
            player.user = user
            player.save(update_fields=["user"])
            device, _created = tokens.issue_token(user, "iPhone")
            PushDevice.objects.create(device_token=device, apns_token=f"{n:02d}" * 32, language="es")
        self.sent = []
        patcher = mock.patch.object(lineup_push, "_in_background", self.sent.extend)
        patcher.start()
        self.addCleanup(patcher.stop)

    def save(self, order, create=False):
        """Guarda las parejas ``order`` (índices de ``players``, de dos en dos) y devuelve ``{token: (título, cuerpo)}``."""
        self.sent.clear()
        games = list(self.match.games.order_by("n_game"))
        rows = [(None if create else games[n], self.players[order[2 * n]], self.players[order[2 * n + 1]])
                for n in range(5)]
        with self.captureOnCommitCallbacks(execute=True):
            (lineup.create_games if create else lineup.update_games)(self.match, rows)
        return {device.apns_token[:2]: (title, body) for device, title, body, _match in self.sent}

    def first(self):
        """Alineación inicial: jugadores 0-9 en orden; el 10 queda de suplente."""
        return self.save(range(10), create=True)

    def test_first_lineup_tells_each_linked_player(self):
        """Al alinear se avisa a cada jugador con iPhone de su pareja, rival, día, hora y sede."""
        sent = self.first()
        self.assertEqual(set(sent), {"ab", "01", "02", "03"})
        title, body = sent["ab"]
        self.assertEqual(title, "Estás alineado")
        self.assertIn("Liga SNP: juegas en la pareja 1 con Pau", body)
        self.assertIn("VS Club Sur, el ", body)
        self.assertIn("a las 18:00 en Pistas Norte.", body)

    def test_saving_without_changes_sends_nothing(self):
        """Guardar la misma alineación no avisa a nadie."""
        self.first()
        self.assertEqual(self.save(range(10)), {})

    def test_only_the_modified_pair_is_told(self):
        """Cambiar de compañero avisa solo a esa pareja; las demás no reciben nada."""
        self.first()
        sent = self.save([0, 10, 2, 3, 4, 5, 6, 7, 8, 9])
        self.assertEqual(set(sent), {"ab", "01"})
        self.assertEqual(sent["ab"][0], "Cambio en tu alineación")
        self.assertIn("tu pareja se ha modificado. Ahora juegas en la pareja 1", sent["ab"][1])
        self.assertIn("pasas a suplente VS Club Sur", sent["01"][1])

    def test_new_number_with_the_same_partner(self):
        """Si solo cambia el orden, el texto dice que ha cambiado el número."""
        self.first()
        sent = self.save([2, 3, 0, 1, 4, 5, 6, 7, 8, 9])
        self.assertIn("tu pareja ha cambiado de número. Ahora juegas en la pareja 2", sent["ab"][1])
        self.assertIn("tu pareja ha cambiado de número. Ahora juegas en la pareja 1", sent["02"][1])

    def test_removed_from_the_call(self):
        """Quien ya no está convocado no «pasa a suplente»: deja de estar alineado."""
        self.first()
        self.call.players.remove(self.mate)
        sent = self.save([0, 10, 2, 3, 4, 5, 6, 7, 8, 9])
        self.assertIn("ya no estás alineado VS Club Sur", sent["01"][1])

    def test_english_device(self):
        """El aviso sale en el idioma del iPhone."""
        PushDevice.objects.filter(apns_token="ab" * 32).update(language="en")
        title, body = self.first()["ab"]
        self.assertEqual(title, "You are in the lineup")
        self.assertIn("SNP league: you play in pair 1 with Pau", body)

    def test_match_type_is_named_only_when_it_says_something(self):
        """Un amistoso se nombra; un enfrentamiento corriente no lleva tipo (la SNP no tiene jornadas)."""
        self.match.match_type = Match.AMISTOSO
        self.match.save()
        self.assertIn("Liga SNP, amistoso: juegas", self.first()["ab"][1])

    def test_past_match_and_missing_key_send_nothing(self):
        """Corregir un enfrentamiento pasado, o no tener clave de APNs, no envía nada."""
        self.match.start_date = timezone.localdate() - datetime.timedelta(days=1)
        self.match.save()
        self.assertEqual(self.first(), {})
        self.match.start_date = timezone.localdate() + datetime.timedelta(days=7)
        self.match.save()
        with override_settings(APNS_KEY_ID=""):
            self.assertEqual(self.save([0, 10, 2, 3, 4, 5, 6, 7, 8, 9]), {})

    def test_delivery_uses_apns(self):
        """El envío pasa por ``ApnsClient`` con un aviso por enfrentamiento y caducidad en el inicio."""
        self.first()
        messages = list(self.sent)
        with mock.patch.object(apns.ApnsClient, "send") as send:
            lineup_push.deliver(messages)
        self.assertEqual(send.call_count, 4)
        self.assertEqual(send.call_args.kwargs["collapse_id"], f"lineup-{self.match.public_id}")
        self.assertIsNotNone(send.call_args.kwargs["expires_at"])


class LapiLineupPushTests(ReminderBase):
    """En LAPI el texto habla de partido y no de pareja."""
    competition = "lapi"

    def test_wording_says_game(self):
        """Alineado y cambio de compañero con las palabras de LAPI."""
        self.match.match_type, self.match.round_number = self.club.rules.league_type, 4
        aligned = lineup_push.message(self.match, lineup_push.ALIGNED, 1, "Marcos", "es")[1]
        self.assertIn("Liga LAPI, jornada 4:", aligned)
        self.assertIn("juegas el partido 1 con Marcos", aligned)
        changed = lineup_push.message(self.match, lineup_push.NEW_PARTNER, 1, "Luis", "es")[1]
        self.assertIn("tu partido se ha modificado. Ahora juegas el partido 1 con Luis", changed)
