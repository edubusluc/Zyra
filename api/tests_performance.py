"""Tests de Rendimiento en la API: permiso, envío, enfrentamientos del reloj, comparativa, privacidad y borrado."""
import datetime
import io
import uuid

from django.contrib.auth import get_user_model
from django.core.cache import cache, caches
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from api.tokens import issue_token
from backoffice import sql
from call.models import Call
from core.data_export import export_user_data
from core.models import Membership
from core.services import create_club, delete_account, delete_club
from friends.models import FriendMatch, FriendMatchPlayer
from match import outcomes
from match.models import Game, Match, Result
from performance import switch
from performance.models import DiscardedWorkout, PerformanceSettings, PulseCurve, Recording
from players.models import Player

User = get_user_model()


class PerformanceCase(TestCase):
    """Un club con una jugadora con cuenta, un amistoso o competitivo a petición y Rendimiento encendido."""

    def setUp(self):
        """Club, capitán, jugadora (con ficha y permiso dado) y una cuenta sin equipo."""
        cache.clear()
        caches["ratelimit"].clear()
        switch.set_enabled(True)
        self.captain = User.objects.create_user("capi", "capi@example.com", "Clave-Segura-123")
        self.club = create_club("Club Norte", "Gijón", self.captain, player_name="Ana", player_last_name="Ruiz")
        self.user = User.objects.create_user("eva", "eva@example.com", "Clave-Segura-123")
        Membership.objects.create(user=self.user, club=self.club, role=Membership.MEMBER)
        self.player = Player.objects.create(club=self.club, name="Eva", last_name="Sanz", user=self.user)
        self.partner = Player.objects.create(club=self.club, name="Luz", last_name="Mora")
        self.loner = User.objects.create_user("sola", "sola@example.com", "Clave-Segura-123")
        self.tokens = {u.pk: issue_token(u, "iPhone")[1] for u in (self.captain, self.user, self.loner)}
        for user in (self.user, self.loner):
            PerformanceSettings.objects.create(user=user, consent_at=timezone.now())

    def call(self, method, name, body=None, user=None, args=(), query=""):
        """Petición con el token de ``user`` (la jugadora por defecto)."""
        token = self.tokens[(user or self.user).pk]
        return getattr(self.client, method)(reverse(name, args=args) + query, body, content_type="application/json",
                                            HTTP_AUTHORIZATION=f"Bearer {token}")

    def match(self, days=0, friendly=False, time=None, closed=True, called=True):
        """Enfrentamiento a ``days`` días de hoy con su convocatoria."""
        match = Match.objects.create(
            club=self.club, local=self.club.own_team, rival_name="Rival", start_date=timezone.localdate() + datetime.timedelta(days=days),
            start_time=time, match_type=Match.AMISTOSO if friendly else Match.ENFRENTAMIENTO)
        call = Call.objects.create(match=match, draft_mode=not closed)
        if called:
            call.players.add(self.player, self.partner)
        return match

    def play(self, match, *sets):
        """La jugadora juega el partido 1 de ``match`` con ese resultado."""
        game = Game.objects.create(match=match, n_game=1, score=3, player_1_local=self.player, player_2_local=self.partner)
        values = [v for pair in sets for v in pair] + [None] * (6 - 2 * len(sets))
        result = Result(game=game, **dict(zip(("set1_local", "set1_visiting", "set2_local", "set2_visiting", "set3_local",
                                               "set3_visiting"), values)))
        result.result = result.determine_winner()
        result.save()
        Game.objects.filter(pk=game.pk).update(winner=outcomes.winner_of(result.result))
        return game

    def body(self, days_ago=0, minutes=60, pulse=140, **extra):
        """Cuerpo de un envío de ``minutes`` minutos con pulso constante."""
        end = timezone.now() - datetime.timedelta(days=days_ago)
        data = {"source": "zyra", "kind": "training", "start": (end - datetime.timedelta(minutes=minutes)).isoformat(),
                "end": end.isoformat(), "paused_seconds": 0, "calories": {"active": 500, "total": 620},
                "device": {"watch": "Watch7,1", "app": "2.0"}}
        if isinstance(pulse, dict):
            data["pulse"] = pulse
        elif pulse:
            data["pulse"] = {"avg": pulse, "max": pulse + 20, "min": pulse - 40, "every_seconds": 10, "curve": [pulse] * (minutes * 6)}
        return {**data, **extra}

    def send(self, workout=None, user=None, **body):
        """Envía una grabación y devuelve la respuesta."""
        return self.call("put", "api_recording", self.body(**body), user=user, args=[workout or uuid.uuid4()])


class SwitchAndConsentTests(PerformanceCase):
    """El interruptor y el permiso van antes que nada."""

    def test_off_by_default(self):
        """Sin fila en el interruptor está apagado: 403 en todo salvo borrar, y ``/me`` lo dice."""
        switch.ServiceSwitch.objects.all().delete()
        for name in ("api_watch_matches", "api_recordings", "api_performance", "api_performance_settings"):
            response = self.call("get", name)
            self.assertEqual((response.status_code, response.json()["error"]), (403, "performance_off"), name)
        self.assertEqual(self.send().status_code, 403)
        self.assertEqual(self.call("delete", "api_performance").status_code, 200)
        self.assertFalse(self.call("get", "api_me").json()["capabilities"]["performance"])
        switch.set_enabled(True)
        self.assertTrue(self.call("get", "api_me").json()["capabilities"]["performance"])

    def test_requires_token(self):
        """Sin token: 401."""
        self.assertEqual(self.client.get(reverse("api_performance")).status_code, 401)

    def test_consent_is_required_and_can_be_withdrawn(self):
        """Sin permiso no se guarda nada; retirarlo no borra lo guardado."""
        self.assertEqual(self.send().status_code, 201)
        settings = self.call("patch", "api_performance_settings", {"consent": False}).json()["settings"]
        self.assertFalse(settings["consent"])
        response = self.send()
        self.assertEqual((response.status_code, response.json()["error"]), (403, "consent_required"))
        self.assertEqual(Recording.objects.count(), 1)

    def test_pulse_can_be_left_out(self):
        """Con «Pulso» apagado los envíos siguientes se guardan sin él; los anteriores no cambian."""
        self.send()
        self.assertFalse(self.call("patch", "api_performance_settings", {"save_pulse": False}).json()["settings"]["save_pulse"])
        self.assertEqual(self.send(days_ago=1).status_code, 201)
        self.assertEqual(list(Recording.objects.order_by("started_at").values_list("pulse_avg", flat=True)), [None, 140])
        self.assertEqual(PulseCurve.objects.count(), 1)

    def test_settings_validation(self):
        """Un pulso máximo imposible o un permiso que no es booleano: 400."""
        for body in ({"max_pulse": 300}, {"max_pulse": True}, {"consent": "sí"}, {"save_pulse": 1}):
            self.assertEqual(self.call("patch", "api_performance_settings", body).status_code, 400, body)


class SendTests(PerformanceCase):
    """Envío de grabaciones."""

    def test_training_without_team(self):
        """Una cuenta sin equipo guarda su entrenamiento y lo completa."""
        workout = uuid.uuid4()
        self.assertEqual(self.send(workout, user=self.loner).status_code, 201)
        response = self.call("patch", "api_recording", {"result": [[6, 4], [3, 6], [7, 5]], "partner": "Leo", "rivals": ["Ana", "Mar"]},
                             user=self.loner, args=[workout])
        data = response.json()["recording"]
        self.assertEqual((data["type"], data["won"], data["partner"], data["rivals"]), ("training", True, "Leo", ["Ana", "Mar"]))
        self.assertEqual((data["sets_origin"], len(data["sets"]), data["sets"][0]["score"], data["sets"][0]["pulse_avg"]),
                         ("estimated", 3, [6, 4], 140))
        self.assertEqual(data["calories"], {"active": 500, "total": 620, "per_hour": 500})

    def test_training_result_follows_the_rules(self):
        """Hasta tres sets terminados y dos rivales; un 1-1 vale porque se acaba la hora de pista."""
        workout = uuid.uuid4()
        self.send(workout)
        for body in ({"result": [[6, 5]]}, {"result": [[10, 8]]}, {"result": [[6, 1], [6, 1], [6, 1]]}, {"result": [[6, 4]] * 4},
                     {"result": [[6]]}, {"rivals": "Ana y Mar"}, {"rivals": ["Ana", "Mar", "Eva"]}):
            self.assertEqual(self.call("patch", "api_recording", body, args=[workout]).status_code, 400, body)
        for sets in ([[6, 4]], [[6, 4], [4, 6]], [[6, 4], [4, 6], [10, 8]], []):
            self.assertEqual(self.call("patch", "api_recording", {"result": sets}, args=[workout]).status_code, 200, sets)

    def test_resend_does_not_duplicate_nor_undo(self):
        """Repetir el envío actualiza los datos del reloj y conserva lo que la persona decidió."""
        workout = uuid.uuid4()
        self.send(workout, kind="pending")
        self.call("patch", "api_recording", {"kind": "training", "result": [[6, 0]], "set_starts": [0]}, args=[workout])
        response = self.send(workout, kind="pending", calories={"active": 700})
        self.assertEqual(response.status_code, 200)
        data = response.json()["recording"]
        self.assertEqual((data["type"], data["result"], data["sets_origin"], data["calories"]["active"]),
                         ("training", [[6, 0]], "adjusted", 700))
        self.assertEqual((Recording.objects.count(), PulseCurve.objects.count()), (1, 1))

    def test_resend_without_pulse_keeps_it(self):
        """Un reenvío que llega sin pulso no borra el guardado."""
        workout = uuid.uuid4()
        self.send(workout)
        self.assertEqual(self.send(workout, pulse=None).json()["recording"]["pulse"]["avg"], 140)

    def test_without_pulse(self):
        """Sin permiso de pulso en Salud se guarda el resto."""
        data = self.send(pulse=None).json()["recording"]
        self.assertEqual((data["pulse"], data["effort"], data["phases"], data["play_seconds"]), (None, None, None, 3600))

    def test_same_workout_in_two_accounts(self):
        """El identificador es único por cuenta, y cada una ve solo lo suyo."""
        workout = uuid.uuid4()
        self.send(workout)
        self.assertEqual(self.call("get", "api_recording", user=self.loner, args=[workout]).status_code, 404)
        self.assertEqual(self.send(workout, user=self.loner).status_code, 201)

    def test_invalid_bodies(self):
        """Datos imposibles: 400 con el campo, y nada guardado."""
        now = timezone.now()
        good = self.body()["pulse"]
        cases = {
            "start": {"start": "2026-12-01T10:00:00"},
            "end": {"end": (now + datetime.timedelta(hours=2)).isoformat()},
            "source": {"source": "garmin"},
            "paused_seconds": {"paused_seconds": 99999},
            "calories.active": {"calories": {"active": -1}},
            "pulse.avg": {"pulse": {**good, "avg": 200}},
            "pulse.max": {"pulse": {**good, "max": 400}},
            "pulse.every_seconds": {"pulse": {**good, "every_seconds": 1}},
            "pulse.curve": {"pulse": {**good, "curve": [140] * 5000}},
            "set_marks": {"set_marks": [0, 900, 800]},
            "match": {"kind": "team_match"},
        }
        for field, extra in cases.items():
            response = self.send(**extra)
            self.assertEqual((response.status_code, response.json()["error"]), (400, "invalid_field"), field)
            self.assertIn(field, response.json()["detail"])
        self.assertEqual(Recording.objects.count(), 0)

    def test_deleted_is_not_imported_again(self):
        """«No es de pádel»: 410 al reenviarla, salvo que la persona la recupere."""
        workout = uuid.uuid4()
        self.send(workout)
        self.assertEqual(self.call("delete", "api_recording", args=[workout]).status_code, 200)
        response = self.send(workout)
        self.assertEqual((response.status_code, response.json()["error"]), (410, "recording_discarded"))
        self.assertEqual(self.send(workout, restore=True).status_code, 201)
        self.assertFalse(DiscardedWorkout.objects.exists())


class MatchTests(PerformanceCase):
    """Enfrentamientos en el reloj y su unión con la grabación."""

    def watch(self, user=None):
        """Ids de los enfrentamientos que llegan al reloj."""
        return [m["id"] for m in self.call("get", "api_watch_matches", user=user).json()["matches"]]

    def test_only_called_with_closed_call(self):
        """Llegan los que tienen la convocatoria cerrada y a la persona convocada, el más cercano primero."""
        later, soon = self.match(days=5), self.match(days=1, friendly=True, time=datetime.time(10, 30))
        self.match(days=2, closed=False)
        self.match(days=3, called=False)
        self.match(days=-1)
        self.assertEqual(self.watch(), [str(soon.public_id), str(later.public_id)])
        row = self.call("get", "api_watch_matches").json()["matches"][0]
        self.assertEqual((row["friendly"], row["time"], row["rival"], row["recorded"]), (True, "10:30", "Rival", False))
        self.assertEqual(self.watch(self.loner), [])

    def test_substitute_gets_it_only_when_paired(self):
        """Un suplente no lo recibe; al entrar en una pareja, sí."""
        match = self.match(days=1)
        game = Game.objects.create(match=match, n_game=1, score=3, player_1_local=self.partner)
        self.assertEqual(self.watch(), [])
        response = self.send(kind="team_match", match=str(match.public_id))
        self.assertEqual((response.status_code, response.json()["match_problem"]), (201, "not_available"))
        self.assertEqual(response.json()["recording"]["type"], "pending")
        game.player_2_local = self.player
        game.save()
        self.assertEqual(self.watch(), [str(match.public_id)])
        self.assertEqual(self.call("get", "api_watch_matches").json()["matches"][0]["partner"], "Luz Mora")

    def test_team_match_uses_its_result_and_type(self):
        """El tipo y el resultado salen del enfrentamiento: si se corrigen, la grabación cambia sola."""
        match = self.match()
        workout = uuid.uuid4()
        data = self.send(workout, minutes=93, kind="team_match", match=str(match.public_id)).json()["recording"]
        self.assertEqual((data["type"], data["sets_origin"], data["won"]), ("competitive", None, None))
        self.play(match, (6, 4), (3, 6), (7, 5))
        Match.objects.filter(pk=match.pk).update(match_type=Match.AMISTOSO)
        data = self.call("get", "api_recording", args=[workout]).json()["recording"]
        self.assertEqual((data["type"], data["won"], data["partner"], data["game"]), ("friendly", True, "Luz Mora", 1))
        self.assertEqual([s["start"] for s in data["sets"]], [0, 1800, 3420])

    def test_result_from_the_visiting_side(self):
        """Jugando como visitante, el resultado se ve desde la persona."""
        match = self.match()
        game = self.play(match, (6, 4), (6, 4))
        Game.objects.filter(pk=game.pk).update(player_1_local=None, player_2_local=None, player_1_visiting=self.player,
                                               player_2_visiting=self.partner)
        data = self.send(kind="team_match", match=str(match.public_id)).json()["recording"]
        self.assertEqual((data["result"], data["won"]), ([[4, 6], [4, 6]], False))

    def test_one_recording_per_match(self):
        """La segunda grabación queda pendiente y la persona decide cuál se queda."""
        match = self.match()
        first, second = uuid.uuid4(), uuid.uuid4()
        self.send(first, kind="team_match", match=str(match.public_id))
        self.assertEqual(self.send(second, kind="team_match", match=str(match.public_id)).json()["match_problem"], "taken")
        body = {"kind": "team_match", "match": str(match.public_id)}
        response = self.call("patch", "api_recording", body, args=[second])
        self.assertEqual((response.status_code, response.json()["error"], response.json()["recording_id"]),
                         (409, "match_taken", str(first)))
        self.assertEqual(self.call("patch", "api_recording", {**body, "replace": True}, args=[second]).status_code, 200)
        self.assertEqual(Recording.objects.get(workout_id=first).kind, Recording.PENDING)
        self.assertEqual(Recording.objects.get(workout_id=second).match, match)

    def test_foreign_match(self):
        """No se puede unir a un enfrentamiento en el que no está convocada, y el error no revela si existe."""
        match = self.match(called=False)
        workout = uuid.uuid4()
        self.send(workout)
        for match_id in (str(match.public_id), "MATxxxxxxxxxxxx"):
            response = self.call("patch", "api_recording", {"kind": "team_match", "match": match_id}, args=[workout])
            self.assertEqual((response.status_code, response.json()["error"]), (409, "match_not_available"))

    def test_pending_suggests_the_match_of_the_day(self):
        """Lo grabado con la app de Apple propone los enfrentamientos de ese día y espera respuesta."""
        match = self.match()
        self.match(days=-3)
        data = self.send(source="apple", kind="pending").json()["recording"]
        end = timezone.localtime(timezone.now() - datetime.timedelta(minutes=60)).date()
        expected = [str(match.public_id)] if end == timezone.localdate() else []
        self.assertEqual([m["id"] for m in data["suggested_matches"]], expected)
        self.assertEqual(self.call("get", "api_recordings").json()["pending"], 1)

    def test_training_data_is_refused_in_a_team_match(self):
        """El resultado de un enfrentamiento se pone en Zyra, no aquí."""
        match, workout = self.match(), uuid.uuid4()
        self.send(workout, kind="team_match", match=str(match.public_id))
        self.assertEqual(self.call("patch", "api_recording", {"result": [[6, 0]]}, args=[workout]).status_code, 400)

    def test_survives_the_club(self):
        """Al borrar el club, la grabación sigue en la cuenta con la copia al día del rival, la fecha y el tipo."""
        match, workout = self.match(), uuid.uuid4()
        self.send(workout, kind="team_match", match=str(match.public_id))
        Match.objects.filter(pk=match.pk).update(match_type=Match.AMISTOSO, rival_name="Rival nuevo")
        delete_club(self.club)
        data = self.call("get", "api_recording", args=[workout]).json()["recording"]
        self.assertEqual((data["type"], data["match"]["id"], data["match"]["rival"]), ("friendly", None, "Rival nuevo"))


class ComparisonTests(PerformanceCase):
    """Menú de inicio: competitivos frente a amistosos y entrenamientos."""

    def test_sides_and_minimum(self):
        """Hacen falta 3 de cada lado; los entrenamientos cuentan con los amistosos y las pendientes, con ninguno."""
        for days in (1, 2, 3):
            match = self.match(days=-days)
            self.send(days_ago=days, pulse=160, kind="team_match", match=str(match.public_id))
        friendly = self.match(days=-4, friendly=True)
        self.send(days_ago=4, pulse=120, kind="team_match", match=str(friendly.public_id))
        self.send(days_ago=5, pulse=130)
        self.send(days_ago=6, pulse=200, kind="pending")
        data = self.call("get", "api_performance").json()
        self.assertFalse(data["ready"])
        self.assertEqual((data["competitive"]["matches"], data["friendly"]["matches"], data["pending"]), (3, 2, 1))
        self.send(days_ago=7, pulse=110)
        data = self.call("get", "api_performance").json()
        self.assertTrue(data["ready"])
        self.assertEqual((data["competitive"]["pulse_avg"], data["friendly"]["pulse_avg"], data["all"]["matches"]), (160, 120, 6))
        self.assertEqual((data["last"]["type"], data["last"]["average"]["matches"]), ("competitive", 2))

    def test_empty(self):
        """Sin grabaciones no hay medias ni último partido."""
        data = self.call("get", "api_performance", user=self.loner).json()
        self.assertEqual((data["competitive"], data["friendly"], data["all"], data["last"], data["ready"]), (None, None, None, None, False))

    def test_max_pulse_recalculates_zones(self):
        """Al poner o cambiar el pulso máximo, las zonas de lo ya guardado se rehacen."""
        workout = uuid.uuid4()
        self.send(workout, pulse=140)
        for max_pulse, effort in ((190, {"low": 0, "mid": 100, "high": 0}), (160, {"low": 0, "mid": 0, "high": 100}), (None, None)):
            self.call("patch", "api_performance_settings", {"max_pulse": max_pulse})
            self.assertEqual(self.call("get", "api_recording", args=[workout]).json()["recording"]["effort"], effort)

    def test_list_filters(self):
        """La lista filtra por tipo y temporada."""
        self.send()
        self.send(days_ago=800)
        self.assertEqual(len(self.call("get", "api_recordings").json()["recordings"]), 2)
        season = self.call("get", "api_recordings").json()["seasons"][0]
        self.assertEqual(len(self.call("get", "api_recordings", query=f"?season={season}").json()["recordings"]), 1)
        self.assertEqual(self.call("get", "api_recordings", query="?type=competitive").json()["recordings"], [])
        for query in ("?type=otro", "?season=1999-2000"):
            self.assertEqual(self.call("get", "api_recordings", query=query).status_code, 400)

    def test_list_queries_do_not_grow(self):
        """El número de consultas de la lista no depende de cuántas grabaciones haya."""
        def queries():
            """Consultas de una petición de la lista."""
            from django.db import connection
            from django.test.utils import CaptureQueriesContext
            with CaptureQueriesContext(connection) as captured:
                self.call("get", "api_recordings")
            return len(captured)

        def add(days):
            """Un enfrentamiento jugado y grabado, un entrenamiento con jugadores y otra grabación pendiente."""
            workout = uuid.uuid4()
            self.send(workout, days_ago=days)
            self.call("patch", "api_recording", {"result": [[6, 4]], "partner": "Leo", "rivals": ["Ana", "Mar"]}, args=[workout])
            match = self.match(days=-days)
            self.play(match, (6, 4), (6, 4))
            self.send(days_ago=days, kind="team_match", match=str(match.public_id))
            self.send(days_ago=days, kind="pending")
        add(1)
        queries()
        before = queries()
        for days in (2, 3, 4):
            add(days)
        self.assertEqual(queries(), before)


class TrainingMatchTests(PerformanceCase):
    """El resultado y los nombres de un entrenamiento viven en su partido, aparte de los datos del reloj."""

    def setUp(self):
        """Un entrenamiento completo de la jugadora."""
        super().setUp()
        self.workout = uuid.uuid4()
        self.send(self.workout)
        self.call("patch", "api_recording", {"result": [[6, 4]], "partner": "Leo", "rivals": ["Ana", "Mar"]}, args=[self.workout])

    def test_patch_changes_only_what_it_brings(self):
        """Cambiar un dato conserva los demás y el mismo partido."""
        match = FriendMatch.objects.get()
        data = self.call("patch", "api_recording", {"partner": "Eva"}, args=[self.workout]).json()["recording"]
        self.assertEqual((data["result"], data["partner"], data["rivals"]), ([[6, 4]], "Eva", ["Ana", "Mar"]))
        self.assertEqual(FriendMatch.objects.get().pk, match.pk)
        self.call("patch", "api_recording", {"result": None, "partner": "", "rivals": None}, args=[self.workout])
        self.assertFalse(FriendMatch.objects.exists())

    def test_no_watch_data_in_the_match(self):
        """El partido guarda el día, no la hora grabada, ni nada que diga que hay una grabación."""
        match = FriendMatch.objects.get()
        self.assertEqual(match.played_on, timezone.localtime(Recording.objects.get().started_at).date())
        before = [list(model.objects.values()) for model in (FriendMatch, FriendMatchPlayer)]
        Recording.objects.all().delete()
        self.assertEqual([list(model.objects.values()) for model in (FriendMatch, FriendMatchPlayer)], before)

    def test_becomes_a_team_match(self):
        """Al unir la grabación a un enfrentamiento, lo escrito como entrenamiento se borra."""
        self.call("patch", "api_recording", {"kind": "team_match", "match": str(self.match().public_id)}, args=[self.workout])
        self.assertEqual((Recording.objects.get().kind, FriendMatch.objects.count()), ("team_match", 0))

    def test_deleted_with_the_recording(self):
        """Borrar la grabación, o todas, borra también su resultado y sus nombres; los de otra cuenta se quedan."""
        other = uuid.uuid4()
        self.send(other, user=self.loner)
        self.call("patch", "api_recording", {"partner": "Luz"}, user=self.loner, args=[other])
        self.call("delete", "api_recording", args=[self.workout])
        self.assertEqual(FriendMatch.objects.get().creator, self.loner)
        self.call("delete", "api_performance", user=self.loner)
        self.assertEqual((FriendMatch.objects.count(), FriendMatchPlayer.objects.count()), (0, 0))


class PrivacyTests(PerformanceCase):
    """Borrado, descarga y back-office."""

    def test_delete_pulse_only(self):
        """Se borra el pulso, queda lo demás y un reenvío no lo devuelve."""
        workout = uuid.uuid4()
        self.send(workout)
        self.send(user=self.loner)
        self.assertEqual(self.call("delete", "api_performance_pulse").json(), {"updated": 1})
        data = self.send(workout).json()["recording"]
        self.assertEqual((data["pulse"], data["phases"], data["calories"]["active"]), (None, None, 500))
        self.assertEqual(PulseCurve.objects.count(), 1)  # la de la otra cuenta

    def test_delete_all(self):
        """Se borra todo lo de la cuenta, no se reimporta lo anterior y sí lo nuevo."""
        workout = uuid.uuid4()
        self.send(workout, days_ago=1)
        self.send(user=self.loner)
        self.call("patch", "api_performance_settings", {"max_pulse": 190})
        self.assertEqual(self.call("delete", "api_performance").json(), {"deleted": 1})
        self.assertEqual(Recording.objects.filter(user=self.loner).count(), 1)
        self.assertIsNone(PerformanceSettings.objects.get(user=self.user).max_pulse)
        self.assertEqual(self.send(workout, days_ago=1).status_code, 410)
        self.assertEqual(self.send().status_code, 201)

    def test_account_deletion_and_export(self):
        """«Descargar mis datos» incluye la curva y borrar la cuenta lo borra todo."""
        workout = uuid.uuid4()
        self.send(workout)
        self.call("patch", "api_recording", {"result": [[6, 4]], "partner": "Leo"}, args=[workout])
        data = export_user_data(self.user)["performance"]
        self.assertEqual(data["recordings"][0]["training"], {"sets": [[6, 4]], "partner": "Leo", "rivals": []})
        self.assertEqual((data["recordings"][0]["id"], len(data["recordings"][0]["pulse"]["curve"])), (str(workout), 360))
        delete_account(self.user)
        self.assertEqual((Recording.objects.count(), PulseCurve.objects.count(), FriendMatch.objects.count()), (0, 0, 0))

    def test_sql_console_cannot_read_it(self):
        """La consola SQL del personal no puede leer ninguna tabla de Rendimiento, ni enseñarla en el esquema."""
        from django.apps import apps
        shown = {t["name"] for t in sql.schema()}
        for model in apps.get_app_config("performance").get_models():
            table = model._meta.db_table
            self.assertNotIn(table, shown)
            with self.assertRaises(sql.QueryError):
                sql.run(f"SELECT * FROM {table}")

    def test_pending_expire(self):
        """Una grabación sin asignar se borra a los 30 días y no vuelve; las demás se quedan."""
        workout = uuid.uuid4()
        self.send(workout, kind="pending")
        self.send(kind="training")
        call_command("purge_pending_recordings", stdout=io.StringIO())
        self.assertEqual(Recording.objects.count(), 2)
        Recording.objects.update(pending_since=timezone.now() - datetime.timedelta(days=31))
        Recording.objects.filter(kind="training").update(pending_since=None)
        call_command("purge_pending_recordings", stdout=io.StringIO())
        self.assertEqual(Recording.objects.get().kind, "training")
        self.assertEqual(self.send(workout).status_code, 410)

    def test_staff_switch(self):
        """El personal lo apaga y lo enciende desde Servicios; otra cuenta no puede."""
        url = reverse("backoffice:service_performance_toggle")
        self.client.force_login(self.user)
        self.client.post(url, {"action": "disable"})
        self.assertTrue(switch.is_enabled())
        self.client.force_login(User.objects.create_user("staff", "staff@example.com", "Clave-Segura-123", is_staff=True))
        self.client.post(url, {"action": "disable", "reason": "prueba"})
        self.assertFalse(switch.is_enabled())
        self.assertContains(self.client.get(reverse("backoffice:services")), "Activar Rendimiento")
        self.client.post(url, {"action": "enable"})
        self.assertTrue(switch.is_enabled())
