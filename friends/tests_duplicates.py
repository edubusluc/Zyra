"""Un mismo partido apuntado, aceptado o grabado por varias personas: se pregunta, se queda uno y no cuenta dos veces."""
import datetime
import threading
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import SimpleTestCase, TransactionTestCase, skipUnlessDBFeature
from django.utils import timezone

from api.errors import ApiError
from api.tests_friend_matches import MatchCase
from friends import cards, people, services
from friends.duplicates import from_data, look_the_same
from friends.models import FriendMatch, FriendMatchPlayer
from friends.tests_web import WebCase
from performance import switch as performance_switch
from performance.models import PerformanceSettings, Recording

SETS = [[6, 3], [6, 4]]


class LookTests(SimpleTestCase):
    """La comparación, sin base de datos."""

    @staticmethod
    def seen(partner="", rivals=("", ""), sets=SETS, time=None, day=20):
        """Un partido visto por una persona; un número es una cuenta."""
        known = {1: "Leo Ruiz", 2: "Sol Vega"}
        players = [SimpleNamespace(pk=p) if isinstance(p, int) else p for p in (partner, *rivals)]
        return from_data({"played_on": datetime.date(2026, 12, day), "start_time": time, "sets": sets,
                          "players": dict(zip((2, 3, 4), players))}, known)

    def test_ask(self):
        """Nombres escritos de otra manera, puestos vacíos o el día de al lado: hay que preguntar."""
        base = self.seen(1, (2, "Dani Mora"))
        for other in (self.seen(1, ("Dani", 2)), self.seen("leo", ("Daniel Mora", "Sol")), self.seen(1, sets=[]), self.seen(),
                      self.seen(1, (2, "Dani Mora"), sets=[[6, 2], [6, 4]]), self.seen(1, ("Pepe", "Juan")), self.seen(1, (2, ""), day=21)):
            self.assertTrue(look_the_same(base, other), other)
            self.assertTrue(look_the_same(other, base), other)

    def test_do_not_ask(self):
        """Otras parejas, otros rivales, otra hora u otro día son otros partidos."""
        base = self.seen(1, (2, "Dani Mora"), time=datetime.time(18))
        for other in (self.seen(2, (1, "Dani Mora")), self.seen(1, ("Pepe", "Juan"), sets=[[6, 0]]), self.seen(3, (4, 5)),
                      self.seen(1, (2, "Dani Mora"), time=datetime.time(19, 30)), self.seen(1, (2, "Dani Gil"), sets=[]),
                      self.seen(1, (2, "Dani Mora"), sets=[[6, 2], [6, 4]], day=21), self.seen(1, (2, "Dani Mora"), day=22)):
            self.assertFalse(look_the_same(base, other), other)
            self.assertFalse(look_the_same(other, base), other)


class AnswerTests(MatchCase):
    """Lo mismo por la API."""

    def setUp(self):
        """Leo y Eva apuntan el mismo partido, cada uno a su manera, antes de ver el del otro."""
        super().setUp()
        self.hers = self.note(rivals=("sol", "Dani Mora"))
        self.his = self.note(user=self.leo, partner="eva", rivals=("Sol", "Dani"), confirm=True)

    def matches(self, user):
        """Cuántos partidos entran en su balance."""
        return cards.my_balance(user)["matches"]

    def test_second_is_warned(self):
        """A quien lo apunta después se le avisa aunque escriba los nombres de otra forma."""
        response = self.call("post", "api_friend_matches", self.sol, self.body(partner="Dani", rivals=("eva", "Leo"), result=((3, 6), (4, 6))))
        self.assertEqual((response.status_code, response.json()["match_id"]), (409, self.hers["id"]))

    def test_same_keeps_one(self):
        """Al decir que es el mismo se queda el que se acepta, y ya no hay nada que responder."""
        response = self.answer(self.leo, self.hers)
        self.assertEqual((response.status_code, response.json()["error"], response.json()["match_id"]), (409, "duplicate_match", self.his["id"]))
        self.assertEqual(self.matches(self.leo), 1)
        self.assertEqual(self.answer(self.leo, self.hers, same=True).json()["match"]["id"], self.hers["id"])
        self.assertEqual([self.mine(self.leo), self.mine(self.eva), self.mine(self.eva, "requests")], [[self.hers["id"]], [self.hers["id"]], []])
        self.assertEqual((self.matches(self.leo), self.matches(self.eva), FriendMatch.objects.count()), (1, 1, 1))

    def test_two_matches(self):
        """Si son dos, cuentan los dos."""
        self.assertEqual(self.answer(self.leo, self.hers, confirm=True).status_code, 200)
        self.assertEqual(self.matches(self.leo), 2)

    def test_keeps_the_one_already_accepted(self):
        """Sol, que ya aceptó el de Eva, recibe otro igual de Leo: se queda con el primero y el de Leo sigue con su nombre."""
        self.answer(self.sol, self.hers)
        self.befriend(self.leo, self.sol)
        FriendMatch.objects.filter(public_id=self.his["id"]).delete()
        second = self.note(user=self.leo, partner="Eva", rivals=("sol", ""), confirm=True)
        self.assertEqual(self.answer(self.sol, second, same=True).json()["match"]["id"], self.hers["id"])
        self.assertEqual((self.matches(self.sol), self.mine(self.sol, "requests")), (1, []))
        self.assertIn("Sol Vega", self.states(self.show(self.leo, second)))

    def test_propose_with_mine(self):
        """Si el resultado no coincide, propone el suyo sobre el que se queda; al resolverse cuenta una vez."""
        other = {"result": [[6, 3], [4, 6], [6, 2]]}
        self.assertEqual(self.answer(self.leo, self.hers, **other).json()["error"], "duplicate_match")
        self.assertEqual(self.answer(self.leo, self.hers, **other, same=True).json()["match"]["state"], "disputed")
        self.call("post", "api_friend_match_proposal", self.eva, {"accept": True, "result": self.show(self.eva, self.hers)["proposals"][0]["result"]},
                  args=[self.hers["id"], 2])
        self.assertEqual((self.matches(self.leo), self.matches(self.eva)), (1, 1))

    def test_link(self):
        """También al entrar con el enlace de un puesto."""
        token = self.call("post", "api_friend_match_link", self.leo, args=[self.his["id"], 3]).json()["token"]
        self.answer(self.sol, self.hers)
        body = {"version": self.show(self.leo, self.his)["version"]}
        self.assertEqual(self.call("post", "api_friend_invite", self.sol, body, args=[token]).json()["error"], "duplicate_match")
        done = self.call("post", "api_friend_invite", self.sol, {**body, "same": True}, args=[token])
        self.assertEqual((done.json()["match"]["id"], self.matches(self.sol)), (self.hers["id"], 1))


class WatchTests(WebCase):
    """Dos personas con reloj: un partido, dos grabaciones y nadie ve la del otro."""

    def setUp(self):
        """Rendimiento encendido y una grabación de cada uno."""
        super().setUp()
        performance_switch.set_enabled(True)
        for user in (self.eva, self.leo):
            PerformanceSettings.objects.create(user=user, consent_at=timezone.now())
        self.hers, self.his = self.recording(self.eva), self.recording(self.leo, calories_active=733)

    def linked(self, recording):
        """El partido de la grabación."""
        recording.refresh_from_db()
        return recording.friend_match

    def train(self, user, recording, **extra):
        """``user`` guarda lo que grabó como entrenamiento, con nombres escritos."""
        return self.send(user, "performance_training", grabacion=recording.workout_id, own_1=6, rival_1=3, own_2=6, rival_2=4, **extra)

    def test_both_recorded(self):
        """Cada uno une la suya al mismo partido y en la ficha solo ve la propia."""
        self.send(self.eva, "friends_note", **self.form(recording=self.hers.workout_id))
        match = FriendMatch.objects.get()
        self.send(self.leo, "friends_answer", match.public_id, action="accept", version=match.version, recording=self.his.workout_id)
        self.assertEqual((self.linked(self.hers), self.linked(self.his)), (match, match))
        for user, own, other in ((self.eva, "487", "733"), (self.leo, "733", "487")):
            page = self.go(user, "friends_match", match.public_id)
            self.assertContains(page, own)
            self.assertNotContains(page, other)

    def test_both_saved_a_training(self):
        """Leo ya lo tenía como entrenamiento: al aceptar el de Eva se le pregunta, queda uno y su reloj pasa a ese."""
        self.train(self.leo, self.his, partner="Eva")
        own = self.linked(self.his)
        self.send(self.eva, "friends_note", **self.form(recording=self.hers.workout_id))
        match = FriendMatch.objects.exclude(pk=own.pk).get()
        page = self.send(self.leo, "friends_answer", match.public_id, action="accept", version=match.version)
        self.assertContains(page, "¿Es el mismo partido?")
        page = self.send(self.leo, "friends_answer", match.public_id, action="accept", version=match.version, same="1")
        self.assertContains(page, "Partido aceptado.")
        self.assertContains(page, "733")
        self.assertEqual((self.linked(self.his), FriendMatch.objects.count(), cards.my_balance(self.leo)["matches"]), (match, 1, 1))

    def test_training_after_accepting(self):
        """Al revés: primero acepta el partido y luego guarda lo que grabó. Se ofrece unirlo en lugar de apuntar otro."""
        self.send(self.eva, "friends_note", **self.form())
        match = FriendMatch.objects.get()
        self.assertNotContains(self.train(self.leo, self.his, partner="Eva"), "Es el mismo: unirlo")  # aún no lo ha aceptado
        self.send(self.leo, "friends_answer", match.public_id, action="accept", version=match.version)
        self.assertContains(self.train(self.leo, self.his, partner="Eva"), "Es el mismo: unirlo")
        self.assertIsNone(self.linked(self.his))
        self.train(self.leo, self.his, partner="Eva", same=match.public_id)
        self.assertEqual((self.linked(self.his), FriendMatch.objects.count()), (match, 1))
        self.assertEqual(Recording.objects.get(pk=self.his.pk).kind, Recording.TRAINING)

    def test_training_is_another_match(self):
        """Si son dos, se guarda aparte."""
        self.send(self.eva, "friends_note", **self.form())
        self.train(self.eva, self.hers, partner="Leo", confirm="1")
        self.assertEqual(FriendMatch.objects.count(), 2)

    def test_question_on_every_way_in(self):
        """La página del partido pregunta antes de aceptar; proponer y el enlace, también."""
        self.send(self.leo, "friends_note", **self.form(person_2=self.pid(self.eva), person_3="", name_3="Sol", confirm="1"))
        self.send(self.eva, "friends_note", **self.form(confirm="1"))
        match, own = FriendMatch.objects.get(creator=self.eva), FriendMatch.objects.get(creator=self.leo)
        self.assertContains(self.go(self.leo, "friends_match", match.public_id), "¿Es el mismo partido?")
        data = {"version": match.version, "own_1": 6, "rival_1": 0, "own_2": 6, "rival_2": 0}
        self.assertContains(self.send(self.leo, "friends_propose", match.public_id, **data), "¿Es el mismo partido?")
        self.send(self.leo, "friends_propose", match.public_id, **data, same="1")
        self.assertFalse(FriendMatch.objects.filter(pk=own.pk).exists())
        self.assertEqual(match.players.get(slot=2).state, FriendMatchPlayer.DISPUTED)


class RaceTests(TransactionTestCase):
    """Dos personas lo apuntan en el mismo instante. Solo tiene sentido con una base de datos que reserve filas."""

    @skipUnlessDBFeature("has_select_for_update")
    def test_same_moment(self):
        """Se guarda uno; el otro recibe el aviso."""
        users = [get_user_model().objects.create_user(name, f"{name}@example.com", "x", first_name=name.title()) for name in ("eva", "leo")]
        for user in users:
            user.emailaddress_set.create(email=user.email, verified=True, primary=True)
            people.save_profile(user, public=True)
        people.follow(*users)
        people.follow(*reversed(users))
        start, seen = threading.Barrier(2), []

        def note(author, partner):
            """Lo apunta en su propia conexión."""
            start.wait()
            try:
                services.note(people.Circle(author), {"played_on": timezone.localdate(), "start_time": None, "place": "", "sets": SETS,
                                                      "players": {2: partner}})
                seen.append("saved")
            except ApiError as error:
                seen.append(error.code)
            finally:
                connection.close()

        threads = [threading.Thread(target=note, args=pair) for pair in (users, users[::-1])]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual((sorted(seen), FriendMatch.objects.count()), (["duplicate_match", "saved"], 1))
