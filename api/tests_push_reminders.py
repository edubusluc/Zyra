"""Tests del aviso push «2 horas antes» (``api.apns``, ``api.push_reminders`` y el comando ``send_match_reminders``)."""
import base64
import datetime
import json
import tempfile
from io import StringIO
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from api import apns, push_reminders, tokens
from api.models import MatchPushNotice, PushDevice
from call.models import Call
from core.models import Membership
from core.services import create_club
from match.models import Game, Match
from players.models import Player
from team.models import Team

User = get_user_model()
MADRID = ZoneInfo("Europe/Madrid")
APNS_TOKEN = "ab" * 32


def _key_file():
    """Clave ES256 de pruebas guardada en un fichero temporal (como la .p8 de Apple)."""
    pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    handle = tempfile.NamedTemporaryFile(suffix=".p8", delete=False)
    handle.write(pem)
    handle.close()
    return handle.name


KEY_PATH = _key_file()
APNS_SETTINGS = dict(APNS_KEY_PATH=KEY_PATH, APNS_KEY_ID="KEYID12345", APNS_TEAM_ID="TEAMID1234", APNS_TOPIC="com.example.zyra")


class FakeApple:
    """Transporte que hace de APNs: guarda las peticiones y responde con el código indicado."""

    def __init__(self, status=200, reason=""):
        self.status, self.reason, self.requests = status, reason, []

    def __call__(self, request):
        self.requests.append(request)
        return httpx.Response(self.status, json={"reason": self.reason} if self.reason else None)


class ReminderBase(TestCase):
    """Un club con un jugador convocado (convocatoria cerrada), su iPhone registrado y un enfrentamiento a las 18:00."""
    competition = "snp"

    def setUp(self):
        """Hoy a las 12:00 (Madrid) simulado; el enfrentamiento es hoy a las 14:00, así que el aviso toca a las 12:00."""
        self.captain = User.objects.create_user("capi", "capi@example.com", "Clave-Segura-123")
        self.club = create_club("Club Norte", "Gijón", self.captain, competition=self.competition)
        self.user = User.objects.create_user("jug", "jug@example.com", "Clave-Segura-123")
        Membership.objects.create(user=self.user, club=self.club, role=Membership.MEMBER)
        self.player = Player.objects.create(club=self.club, name="Luis", last_name="Gil", user=self.user, in_team=True)
        self.mate = Player.objects.create(club=self.club, name="Pau", last_name="Ruiz", in_team=True)
        self.rival = Team.objects.create(club=self.club, name="Club Sur", location="X", in_group=True)
        self.now = datetime.datetime(2026, 12, 14, 12, 0, tzinfo=MADRID)
        self.match = Match.objects.create(club=self.club, local=self.club.own_team, visiting=self.rival,
                                          start_date=self.now.date(), start_time=datetime.time(14, 0), location="Pistas Norte")
        self.call = Call.objects.create(match=self.match, draft_mode=False)
        self.call.players.add(self.player)
        device, _ = tokens.issue_token(self.user, "iPhone")
        self.device = PushDevice.objects.create(device_token=device, apns_token=APNS_TOKEN,
                                                environment=PushDevice.SANDBOX, language="es")

    def send(self, apple=None, now=None):
        """Una pasada del proceso con Apple simulado; devuelve (informe, simulador)."""
        apple = apple or FakeApple()
        with apns.ApnsClient(transport=httpx.MockTransport(apple)) as client:
            return push_reminders.send_due(client, now or self.now), apple


@override_settings(**APNS_SETTINGS)
class SendTests(ReminderBase):
    """Cuándo se avisa, a quién y qué se manda."""

    def test_sends_one_alert_with_the_agreed_text(self):
        """Convocado con pareja: un aviso a su iPhone, al entorno sandbox, con título y cuerpo de SNP."""
        Game.objects.create(match=self.match, n_game=2, score=3, player_1_local=self.player, player_2_local=self.mate)
        report, apple = self.send()
        self.assertEqual(report.sent, 1)
        request = apple.requests[0]
        self.assertEqual(request.url.host, "api.sandbox.push.apple.com")
        self.assertEqual(request.url.path, f"/3/device/{APNS_TOKEN}")
        self.assertEqual(request.headers["apns-topic"], "com.example.zyra")
        self.assertEqual(request.headers["apns-push-type"], "alert")
        self.assertTrue(request.headers["authorization"].startswith("bearer "))
        alert = json.loads(request.content)["aps"]["alert"]
        self.assertEqual(alert["title"], "¿Estás preparado?")
        self.assertEqual(alert["body"], "Partido SNP: juegas a las 14:00 en Pistas Norte VS Club Sur · Pareja 2")
        self.assertEqual(int(request.headers["apns-expiration"]), int(self.match_start().timestamp()))

    def match_start(self):
        """Inicio del enfrentamiento."""
        return datetime.datetime.combine(self.match.start_date, self.match.start_time, tzinfo=MADRID)

    def test_without_games_it_has_no_pair_number(self):
        """Con la convocatoria cerrada y sin parejas todavía se avisa igual, sin número."""
        report, apple = self.send()
        self.assertEqual(report.sent, 1)
        self.assertEqual(json.loads(apple.requests[0].content)["aps"]["alert"]["body"],
                         "Partido SNP: juegas a las 14:00 en Pistas Norte VS Club Sur")

    def test_sent_once_per_start_time(self):
        """Una segunda pasada no repite; si cambia la hora se avisa de nuevo a la nueva."""
        self.send()
        report, _ = self.send(now=self.now + datetime.timedelta(minutes=5))
        self.assertEqual(report.sent, 0)
        self.assertEqual(MatchPushNotice.objects.count(), 1)
        self.match.start_time = datetime.time(16, 0)
        self.match.save()
        report, _ = self.send(now=self.now + datetime.timedelta(hours=2))
        self.assertEqual(report.sent, 1)
        self.assertEqual(MatchPushNotice.objects.count(), 2)

    def test_window(self):
        """Antes de las 2 h no hay aviso; hasta 30 minutos después aún sale (por si falló una pasada); luego ya no."""
        for minutes, expected in ((-1, 0), (0, 1), (29, 1)):
            MatchPushNotice.objects.all().delete()
            report, _ = self.send(now=self.now + datetime.timedelta(minutes=minutes))
            self.assertEqual(report.sent, expected, minutes)
        MatchPushNotice.objects.all().delete()
        report, _ = self.send(now=self.now + datetime.timedelta(minutes=30))
        self.assertEqual(report.sent, 0)

    def test_who_does_not_get_it(self):
        """Convocatoria abierta, suplente (hay parejas y no está en ninguna), sin convocar, partido cerrado o sin hora."""
        self.call.draft_mode = True
        self.call.save()
        self.assertEqual(self.send()[0].sent, 0)
        self.call.draft_mode = False
        self.call.save()
        Game.objects.create(match=self.match, n_game=1, score=3, player_1_local=self.mate, player_2_local=self.mate)
        self.assertEqual(self.send()[0].sent, 0)  # suplente
        Game.objects.all().delete()
        self.call.players.clear()
        self.assertEqual(self.send()[0].sent, 0)  # no convocado
        self.call.players.add(self.player)
        self.match.draft_mode = False
        self.match.save()
        self.assertEqual(self.send()[0].sent, 0)  # acta cerrada
        self.match.draft_mode = True
        self.match.start_time = None
        self.match.save()
        self.assertEqual(self.send()[0].sent, 0)  # sin hora

    def test_english_device(self):
        """El aviso va en el idioma del dispositivo."""
        self.device.language = "en"
        self.device.save()
        Game.objects.create(match=self.match, n_game=1, score=3, player_1_local=self.player, player_2_local=self.mate)
        _, apple = self.send()
        alert = json.loads(apple.requests[0].content)["aps"]["alert"]
        self.assertEqual(alert["title"], "Are you ready?")
        self.assertEqual(alert["body"], "SNP match: you play at 14:00 at Pistas Norte VS Club Sur · Pair 1")

    def test_dead_token_is_removed(self):
        """Si Apple dice que el token ya no existe se borra el registro, y no se da el aviso por enviado."""
        report, _ = self.send(FakeApple(410, "Unregistered"))
        self.assertEqual(report.invalid, 1)
        self.assertFalse(PushDevice.objects.exists())
        self.assertFalse(MatchPushNotice.objects.exists())

    def test_temporary_failure_is_retried(self):
        """Un fallo pasajero deja el aviso sin registrar: la siguiente pasada lo reintenta dentro de la ventana."""
        report, _ = self.send(FakeApple(503, "ServiceUnavailable"))
        self.assertEqual((report.sent, report.retry), (0, 1))
        self.assertFalse(MatchPushNotice.objects.exists())
        report, _ = self.send(now=self.now + datetime.timedelta(minutes=5))
        self.assertEqual(report.sent, 1)

    def test_rejected_key_raises(self):
        """Una clave rechazada por Apple no es cosa del dispositivo: se avisa con un error."""
        with self.assertRaises(apns.ApnsError):
            self.send(FakeApple(403, "InvalidProviderToken"))

    def test_lapi_uses_game_number(self):
        """En LAPI el número es el del partido, no el de la pareja."""
        match = self.match
        match.club.competition = "lapi"
        title, body = push_reminders.message(match, self.match_start(), 2, "es")
        self.assertEqual(body, "Partido LAPI: juegas a las 14:00 en Pistas Norte VS Club Sur · Partido 2")


@override_settings(**APNS_SETTINGS)
class CommandTests(ReminderBase):
    """El comando que lanza el programador."""

    def run_command(self):
        """Ejecuta una pasada y devuelve su salida."""
        out = StringIO()
        call_command("send_match_reminders", stdout=out)
        return out.getvalue()

    def test_idle_when_nothing_is_due(self):
        """Sin enfrentamientos en ventana dice lo que el programador no guarda en el log."""
        Match.objects.update(start_date=datetime.date(2030, 1, 1))
        self.assertEqual(self.run_command().strip(), "Sin avisos que enviar.")

    @override_settings(APNS_KEY_PATH="")
    def test_not_configured(self):
        """Sin la clave de APNs no hace nada ni falla."""
        self.assertIn("sin configurar", self.run_command())

    def test_key_can_come_as_base64(self):
        """La clave puede ir en base64 en el .env (Docker) en lugar de en un fichero."""
        encoded = base64.b64encode(Path(KEY_PATH).read_bytes()).decode()
        with override_settings(APNS_KEY_PATH="", APNS_KEY_BASE64=encoded):
            self.assertTrue(apns.configured())
            report, _ = self.send()
        self.assertEqual(report.sent, 1)

    def test_bad_base64_key_fails(self):
        """Un base64 roto se avisa con un error claro, no con un fallo oscuro de firma."""
        with override_settings(APNS_KEY_PATH="", APNS_KEY_BASE64="no es base64!"), self.assertRaises(apns.ApnsError):
            self.send()

    def test_unreadable_key_fails(self):
        """Con la clave ilegible la pasada falla para que se note."""
        with override_settings(APNS_KEY_PATH="/no/existe.p8"), self.assertRaises(CommandError), _freeze(self.now):
            self.run_command()


class _freeze:
    """Fija la hora de ``push_reminders`` para que el enfrentamiento esté en ventana."""

    def __init__(self, now):
        self.now = now

    def __enter__(self):
        from django.utils import timezone
        from unittest import mock
        self.patch = mock.patch.object(timezone, "now", return_value=self.now)
        self.patch.start()

    def __exit__(self, *exc):
        self.patch.stop()


class LanguageTests(TestCase):
    """El registro guarda el idioma de la app."""

    def test_register_stores_language(self):
        """``Accept-Language: en`` queda en el registro; sin él, español."""
        user = User.objects.create_user("ana", "ana@example.com", "pass-12345-x")
        _, raw = tokens.issue_token(user, "iPhone")
        response = self.client.post("/api/v1/devices", json.dumps({"apns_token": APNS_TOKEN}),
                                    content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {raw}",
                                    HTTP_ACCEPT_LANGUAGE="en-GB,en;q=0.9")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(PushDevice.objects.get().language, "en")
