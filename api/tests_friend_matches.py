"""Amigos en la API, los partidos: apuntar, aceptar, proponer, quitarse, enlaces, balances y la frontera con el reloj."""
import datetime
import io
import json
import re
import uuid

from allauth.account.models import EmailAddress
from django.urls import reverse
from django.utils import timezone

from api.tests_friends import FriendsCase
from core.data_export import export_user_data
from core.services import delete_account
from friends import switch
from friends.models import Block, FriendMatch, FriendMatchPlayer, FriendProfile, Notice
from performance import switch as performance_switch
from performance.models import PerformanceSettings, Recording


class MatchCase(FriendsCase):
    """Eva apunta partidos con Leo (su equipo), Sol (amiga) y nombres escritos."""

    def setUp(self):
        """Eva y Sol se siguen."""
        super().setUp()
        self.befriend(self.eva, self.sol)
        self.today = timezone.localdate()

    def body(self, partner="leo", rivals=("sol", "Dani Mora"), result=((6, 3), (6, 4)), days=0, **extra):
        """Cuerpo para apuntar: un usuario de las cuentas de prueba va por su id y lo demás, como nombre escrito."""
        def person(value):
            """Un jugador del cuerpo."""
            if value in self.NAMES:
                return {"id": self.pid(getattr(self, value))}
            return {"name": value} if value else None
        return {"date": (self.today - datetime.timedelta(days=days)).isoformat(), "time": "20:00", "place": "Club Los Olivos",
                "result": [list(s) for s in result], "partner": person(partner), "rivals": [person(r) for r in rivals], **extra}

    def note(self, user=None, **kwargs):
        """Apunta un partido (Eva por defecto) y devuelve su ficha."""
        response = self.call("post", "api_friend_matches", user or self.eva, self.body(**kwargs))
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()["match"]

    def show(self, user, match):
        """La ficha del partido para ``user``, o el código de error."""
        response = self.call("get", "api_friend_match", user, args=[match["id"]])
        return response.json()["match"] if response.status_code == 200 else response.status_code

    def answer(self, user, match, **body):
        """Acepta (o propone ``result``) lo que ``user`` ve ahora mismo."""
        return self.call("post", "api_friend_match_answer", user, {"version": self.show(user, match)["version"], **body}, args=[match["id"]])

    def mine(self, user, kind="mine"):
        """Ids de los partidos de la lista de ``user``."""
        return [m["id"] for m in self.call("get", "api_friend_matches", user, query=f"?list={kind}").json()["matches"]]

    def leave(self, user, match):
        """«Yo no jugué» o «Borrar partido»."""
        return self.call("delete", "api_friend_match", user, args=[match["id"]])

    @staticmethod
    def states(card):
        """``{nombre: estado}`` de los cuatro puestos."""
        return {p["name"]: p["state"] for pair in card["pairs"] for p in pair}


class NoteTests(MatchCase):
    """Apuntar un partido."""

    def test_counts_for_the_author_and_waits_for_the_rest(self):
        """A quien lo apunta le cuenta ya; los demás lo tienen por aceptar y no en su lista."""
        match = self.note()
        self.assertEqual(self.states(match), {"Eva Sanz": "author", "Leo Ruiz": "pending", "Sol Vega": "pending", "Dani Mora": None})
        self.assertEqual((match["won"], match["counts"], match["time"], match["place"]), (True, True, "20:00", "Club Los Olivos"))
        self.assertEqual((self.mine(self.eva), self.mine(self.leo), self.mine(self.leo, "requests")), ([match["id"]], [], [match["id"]]))
        self.assertEqual(self.call("get", "api_friends", self.leo).json()["requests"][0]["noted_by"], "Eva Sanz")
        self.assertEqual(self.call("get", "api_friends_notices", self.leo).json()["notices"][0]["text"], "Eva Sanz ha apuntado un partido contigo")

    def test_each_one_sees_their_side(self):
        """La pareja propia sale primero, uno mismo delante, y el resultado desde su lado."""
        seen = self.show(self.sol, self.note())
        self.assertEqual(([p["name"] for pair in seen["pairs"] for p in pair], seen["result"], seen["won"]),
                         (["Sol Vega", "Dani Mora", "Eva Sanz", "Leo Ruiz"], [[3, 6], [4, 6]], False))

    def test_only_who_plays_can_open_it(self):
        """Quien no juega el partido recibe 404 en todo, también si sigue a quien lo apuntó o está bloqueado."""
        match = self.note(rivals=("Ana", "Dani"))
        for user in (self.sol, self.rob, self.ana):
            for method, name, args in (("get", "api_friend_match", []), ("put", "api_friend_match", []), ("delete", "api_friend_match", []),
                                       ("post", "api_friend_match_answer", []), ("post", "api_friend_match_proposal", [2]),
                                       ("post", "api_friend_match_link", [3])):
                body = {**self.body(), "version": 1, "accept": True} if method in ("put", "post") else None
                self.assertEqual(self.call(method, name, user, body, args=[match["id"], *args]).status_code, 404, (user.username, name))

    def test_only_team_and_friends(self):
        """No se puede poner a un desconocido, a quien solo te sigue, a un bloqueado ni a uno mismo; ni a nadie dos veces."""
        def error(user=self.eva, **kwargs):
            """Código de error al apuntar."""
            return self.call("post", "api_friend_matches", user, self.body(**kwargs)).json()["error"]
        self.assertEqual(error(partner="ana"), "cannot_add_player")
        self.assertEqual(error(partner="rob"), "not_found")
        self.assertEqual(error(partner="eva"), "repeated_player")
        self.assertEqual(error(partner="leo", rivals=("leo", "")), "repeated_player")
        self.assertEqual(error(user=self.leo, partner="sol", rivals=("", "")), "cannot_add_player")
        self.assertFalse(FriendMatch.objects.exists())

    def test_teammate_without_profile(self):
        """A un compañero que no ha entrado en Amigos se le puede poner; lo verá al entrar."""
        row = self.call("get", "api_friends_people", self.eva, query="?q=max").json()["people"][0]
        self.call("post", "api_friend_matches", self.eva, {**self.body(), "partner": {"id": row["id"]}})
        self.assertEqual(self.call("get", "api_friends", self.max).json()["requests_count"], 1)
        self.call("patch", "api_friends_profile", self.max, {"public": False})
        self.assertEqual(len(self.mine(self.max, "requests")), 1)

    def test_validation(self):
        """Día de los últimos 30, sets terminados, dos rivales, algo escrito y email confirmado para poner a otros."""
        def status(user=self.eva, **kwargs):
            """Código HTTP y error."""
            data = self.call("post", "api_friend_matches", user, self.body(**kwargs)).json()
            return data.get("error")
        self.assertEqual([status(days=31), status(days=-1)], ["invalid_day", "invalid_day"])
        self.assertEqual(status(result=((6, 5),)), "invalid_field")
        self.assertEqual(status(rivals=("sol",)), "invalid_field")
        self.assertEqual(status(partner="", rivals=("", ""), result=()), "empty_match")
        self.assertEqual(status(time="25:00"), "invalid_field")
        EmailAddress.objects.filter(user=self.eva).update(verified=False)
        self.assertEqual(status(), "email_unverified")
        self.assertIsNone(status(partner="Marta", rivals=("", "")))

    def test_duplicate(self):
        """Otro el mismo día con los mismos avisa, también a quien lo recibió; se guarda si se confirma."""
        match = self.note(rivals=("Dani Mora", "Íñigo"))
        for user, partner in ((self.eva, "leo"), (self.leo, "eva")):
            response = self.call("post", "api_friend_matches", user, self.body(partner=partner, rivals=("iñigo", "DANI mora")))
            self.assertEqual((response.status_code, response.json()["match_id"]), (409, match["id"]))
        self.assertEqual(self.note(rivals=("Dani Mora", "Íñigo"), days=1)["state"], "author")
        self.note(rivals=("Dani Mora", "Íñigo"), confirm=True)
        self.assertEqual(FriendMatch.objects.count(), 3)


class AnswerTests(MatchCase):
    """Aceptar, proponer y corregir."""

    def test_accept(self):
        """Al aceptarlo le cuenta, avisa a quien lo apuntó y repetirlo no cambia nada."""
        match = self.note()
        for _n in range(2):
            self.assertEqual(self.answer(self.leo, match).json()["match"]["state"], "accepted")
        self.assertEqual((self.mine(self.leo), self.mine(self.leo, "requests")), ([match["id"]], []))
        self.assertEqual([n["text"] for n in self.call("get", "api_friends_notices", self.eva).json()["notices"]], ["Leo Ruiz ha aceptado el partido"])

    def test_accepts_only_what_was_seen(self):
        """Si el partido cambió después de abrirlo, no se acepta a ciegas."""
        match = self.note()
        self.call("put", "api_friend_match", self.eva, self.body(result=((0, 6), (0, 6))), args=[match["id"]])
        response = self.call("post", "api_friend_match_answer", self.leo, {"version": match["version"]}, args=[match["id"]])
        self.assertEqual((response.status_code, response.json()["error"]), (409, "match_changed"))

    def test_nobody_answers(self):
        """La petición caduca a los 30 días: deja de verse, y a quien lo apuntó le sigue contando."""
        match = self.note()
        FriendMatchPlayer.objects.filter(state="pending").update(asked_at=timezone.now() - datetime.timedelta(days=30))
        self.assertEqual((self.show(self.leo, match), self.mine(self.leo, "requests")), (404, []))
        self.assertEqual(self.states(self.show(self.eva, match))["Leo Ruiz"], "expired")
        self.assertEqual(self.mine(self.eva), [match["id"]])

    def test_correction_after_accepting(self):
        """Al corregirlo, quien lo aceptó conserva lo anterior hasta que responda; cambiar solo el lugar no molesta a nadie."""
        match = self.note()
        self.answer(self.leo, match)
        self.call("put", "api_friend_match", self.eva, self.body(place="Otro club"), args=[match["id"]])
        self.assertEqual(self.show(self.leo, match)["state"], "accepted")
        self.call("put", "api_friend_match", self.eva, self.body(result=((3, 6), (4, 6))), args=[match["id"]])
        seen = self.show(self.leo, match)
        self.assertEqual((seen["state"], seen["won"], seen["previous"]["result"], seen["counts"]), ("pending", False, [[6, 3], [6, 4]], True))
        self.assertEqual(FriendMatch.objects.get().seen_by(self.leo)["sets"], [[6, 3], [6, 4]])
        self.answer(self.leo, match)
        self.assertEqual(FriendMatch.objects.get().seen_by(self.leo)["sets"], [[3, 6], [4, 6]])

    def test_accepted_players_stay(self):
        """No se puede quitar ni mover a quien ya aceptó; a quien no, sí, y deja de verlo."""
        match = self.note()
        self.answer(self.leo, match)
        response = self.call("put", "api_friend_match", self.eva, self.body(partner="Otra"), args=[match["id"]])
        self.assertEqual(response.json()["error"], "player_accepted")
        self.assertEqual(self.call("put", "api_friend_match", self.eva, self.body(rivals=("Dani Mora", "Otra")), args=[match["id"]]).status_code, 200)
        self.assertEqual((self.show(self.sol, match), Notice.objects.filter(user=self.sol).count()), (404, 0))
        self.assertEqual(self.show(self.leo, match)["state"], "accepted")

    def test_only_the_author_changes_it(self):
        """Otro jugador no puede corregirlo ni resolver una propuesta."""
        match = self.note()
        self.answer(self.leo, match)
        self.assertEqual(self.call("put", "api_friend_match", self.leo, self.body(partner="eva"), args=[match["id"]]).status_code, 403)
        self.answer(self.sol, match, result=[[6, 3], [6, 3]])
        self.assertEqual(self.call("post", "api_friend_match_proposal", self.leo, {"accept": True, "result": [[3, 6], [3, 6]]},
                                   args=[match["id"], 3]).status_code, 404)

    def test_proposal_accepted(self):
        """Mientras se resuelve no le cuenta a quien propone; al aceptarla cambia para todos y los demás responden otra vez."""
        match = self.note()
        for user in (self.leo, self.sol):
            self.answer(user, match)
        self.assertEqual(self.answer(self.sol, match, result=[[4, 6], [4, 6]]).json()["match"]["state"], "disputed")
        self.assertIsNone(FriendMatch.objects.get().seen_by(self.sol))
        self.assertEqual(self.states(self.show(self.leo, match))["Sol Vega"], "pending")
        proposal = self.show(self.eva, match)["proposals"][0]
        self.assertEqual((proposal["name"], proposal["result"]), ("Sol Vega", [[6, 4], [6, 4]]))
        stale = self.call("post", "api_friend_match_proposal", self.eva, {"accept": True, "result": [[6, 0], [6, 0]]}, args=[match["id"], 3])
        self.assertEqual(stale.json()["error"], "match_changed")
        done = self.call("post", "api_friend_match_proposal", self.eva, {"accept": True, "result": proposal["result"]}, args=[match["id"], 3])
        self.assertEqual((done.json()["match"]["result"], self.show(self.sol, match)["state"], self.show(self.leo, match)["state"]),
                         ([[6, 4], [6, 4]], "accepted", "pending"))

    def test_proposal_rejected(self):
        """Si quien lo apuntó mantiene el suyo, vuelve a estar por aceptar."""
        match = self.note()
        self.answer(self.sol, match, result=[[4, 6], [4, 6]])
        self.call("post", "api_friend_match_proposal", self.eva, {"accept": False, "result": [[6, 4], [6, 4]]}, args=[match["id"], 3])
        seen = self.show(self.sol, match)
        self.assertEqual((seen["state"], seen["result"], seen["counts"]), ("pending", [[3, 6], [4, 6]], False))
        self.assertEqual(self.answer(self.sol, match, result=[[3, 6], [4, 6]]).json()["error"], "same_result")


class LeaveTests(MatchCase):
    """«Yo no jugué», borrar, bloquear y eliminar la cuenta."""

    def test_i_did_not_play(self):
        """Se quita al momento, también después de aceptar; su puesto dice «Jugador» y no se le puede volver a poner."""
        match = self.note()
        self.answer(self.leo, match)
        self.assertEqual(self.leave(self.leo, match).status_code, 200)
        self.assertEqual((self.show(self.leo, match), self.mine(self.leo)), (404, []))
        self.assertEqual(self.states(self.show(self.eva, match)), {"Eva Sanz": "author", "Jugador": None, "Sol Vega": "pending", "Dani Mora": None})
        again = self.call("put", "api_friend_match", self.eva, self.body(), args=[match["id"]])
        self.assertEqual(again.json()["error"], "cannot_add_player")
        self.assertEqual(self.call("put", "api_friend_match", self.eva, self.body(partner=""), args=[match["id"]]).status_code, 200)

    def test_author_deletes(self):
        """Lo conserva quien lo aceptó, tal y como lo aceptó; quien no, deja de verlo. Sin nadie más, se borra."""
        match = self.note()
        self.answer(self.leo, match)
        self.call("put", "api_friend_match", self.eva, self.body(result=((3, 6), (4, 6))), args=[match["id"]])
        self.leave(self.eva, match)
        self.assertEqual((self.show(self.eva, match), self.show(self.sol, match)), (404, 404))
        seen = self.show(self.leo, match)
        self.assertEqual((seen["state"], seen["result"], seen["can_propose"], seen["can_leave"], self.states(seen)["Leo Ruiz"]),
                         ("accepted", [[6, 3], [6, 4]], False, True, "accepted"))
        self.assertNotIn("Eva Sanz", json.dumps(seen))
        self.leave(self.leo, match)
        self.assertFalse(FriendMatch.objects.exists())

    def test_delete_account(self):
        """Al eliminar una cuenta el partido sigue para los demás y su puesto dice «Jugador»."""
        match = self.note(user=self.sol, partner="eva", rivals=("", ""))
        self.answer(self.eva, match)
        delete_account(self.sol)
        seen = self.show(self.eva, match)
        self.assertEqual((seen["counts"], seen["noted_by"]), (True, None))
        self.assertNotIn("Sol Vega", json.dumps(seen))

    def test_delete_account_of_a_player(self):
        """Si quien se va es un jugador, a quien lo apuntó le sigue contando; los partidos de uno solo se van con su cuenta."""
        match = self.note()
        self.answer(self.sol, match)
        self.note(user=self.sol, partner="Marta", rivals=("", ""))
        delete_account(self.sol)
        self.assertEqual(FriendMatch.objects.count(), 1)
        self.assertNotIn("Sol Vega", json.dumps(self.show(self.eva, match)))

    def test_block(self):
        """Tras un bloqueo, lo que estaba por aceptar desaparece y en lo compartido no se ven los nombres."""
        waiting, shared = self.note(partner="", rivals=("sol", "")), self.note(days=1)
        self.answer(self.sol, shared)
        self.call("post", "api_friends_block", self.sol, args=[self.pid(self.eva)])
        self.assertEqual((self.show(self.sol, waiting), self.mine(self.sol, "requests")), (404, []))
        for me, other in ((self.sol, "Eva Sanz"), (self.eva, "Sol Vega")):
            seen = self.show(me, shared)
            self.assertNotIn(other, json.dumps({k: v for k, v in seen.items() if k != "noted_by"}))
        self.assertNotIn("Eva Sanz", json.dumps(self.show(self.sol, shared)))


class PlaceLinkTests(MatchCase):
    """El enlace para quien no tiene cuenta."""

    def link(self, match, slot=4):
        """Enlace del puesto."""
        return self.call("post", "api_friend_match_link", self.eva, args=[match["id"], slot]).json()["token"]

    def test_join(self):
        """Quien lo abre ve quién lo apuntó, sin los demás nombres; al aceptar ocupa el puesto y el enlace deja de valer."""
        match = self.note()
        token = self.link(match)
        seen = self.call("get", "api_friend_invite", self.ana, args=[token])
        self.assertEqual((seen.json()["match"]["noted_by"], seen.json()["match"]["result"]), ("Eva Sanz", [[3, 6], [4, 6]]))
        for name in ("Leo Ruiz", "Sol Vega", "Dani Mora"):
            self.assertNotIn(name, seen.content.decode())
        done = self.call("post", "api_friend_invite", self.ana, {"version": seen.json()["match"]["version"]}, args=[token])
        self.assertEqual(done.json()["match"]["state"], "accepted")
        self.assertEqual(self.call("get", "api_friend_invite", self.max_with_profile(), args=[token]).status_code, 404)

    def max_with_profile(self):
        """Max, ya dentro de Amigos."""
        FriendProfile.objects.create(user=self.max, public=True)
        return self.max

    def test_who_cannot_use_it(self):
        """No sirve a un bloqueado, a quien ya está ni caducado; ni existe para un puesto con cuenta."""
        match = self.note()
        token = self.link(match)
        self.assertEqual(self.call("get", "api_friend_invite", self.rob, args=[token]).status_code, 404)
        self.assertEqual(self.call("post", "api_friend_invite", self.leo, {"version": 1}, args=[token]).json()["error"], "already_in_match")
        self.assertEqual(self.call("post", "api_friend_match_link", self.eva, args=[match["id"], 2]).json()["error"], "place_taken")
        FriendMatchPlayer.objects.filter(link_token=token).update(link_expires_at=timezone.now())
        self.assertEqual(self.call("post", "api_friend_invite", self.ana, {"version": 1}, args=[token]).status_code, 410)


class ProfileMatchesTests(MatchCase):
    """Partidos y balance en un perfil."""

    def setUp(self):
        """Eva enseña los suyos y tiene tres partidos con Leo que él ha aceptado; Sol solo aceptó el primero."""
        super().setUp()
        FriendProfile.objects.filter(user=self.eva).update(show_matches=True, show_balance=True)
        for days, result in enumerate((((6, 3), (6, 4)), ((6, 1), (6, 1)), ((3, 6), (2, 6)))):
            match = self.note(days=days, result=result)
            self.answer(self.leo, match)
            if days == 0:
                self.answer(self.sol, match)

    def rows(self, viewer):
        """Los partidos del perfil de Eva para ``viewer``."""
        return self.call("get", "api_friends_person_matches", viewer, args=[self.pid(self.eva)]).json()["matches"]

    def test_names_follow_each_ones_privacy(self):
        """Solo sale el nombre de quien aceptó y tiene un perfil que quien mira puede ver. Un nombre escrito no sale nunca."""
        rows = self.rows(self.ana)
        self.assertEqual([(r["partner"], r["rivals"]) for r in rows],
                         [("Leo Ruiz", ["Sol Vega", "Jugador"])] + [("Leo Ruiz", ["Jugador", "Jugador"])] * 2)
        self.private(self.leo)
        self.private(self.sol)
        self.assertEqual((self.rows(self.ana)[0]["partner"], self.rows(self.ana)[0]["rivals"]), ("Jugador", ["Jugador", "Jugador"]))
        self.assertEqual(self.rows(self.eva)[0]["rivals"], ["Sol Vega", "Jugador"])
        Block.objects.create(blocker=self.leo, blocked=self.sol)
        self.assertEqual(self.rows(self.sol)[0]["partner"], "Jugador")

    def test_closed_list_of_fields(self):
        """Ni hora ni lugar, y el id solo para quien lo juega."""
        self.assertEqual(set(self.rows(self.ana)[0]), {"id", "date", "result", "won", "partner", "rivals"})
        self.assertEqual({r["id"] for r in self.rows(self.ana)}, {None})
        self.assertEqual([bool(r["id"]) for r in self.rows(self.sol)], [True, False, False])

    def test_switches(self):
        """Con los interruptores apagados no hay partidos ni balance, tampoco para un amigo."""
        card = self.call("get", "api_friends_person", self.sol, args=[self.pid(self.eva)]).json()
        self.assertEqual(card["balance"], {"matches": 3, "ready": True, "won": 2, "lost": 1, "form": [True, True, False]})
        FriendProfile.objects.filter(user=self.eva).update(show_matches=False, show_balance=False)
        card = self.call("get", "api_friends_person", self.sol, args=[self.pid(self.eva)]).json()
        self.assertEqual((card["balance"], card["shows_matches"], self.rows(self.sol)), (None, False, []))

    def test_unconfirmed_matches_do_not_show(self):
        """Lo que solo ha escrito uno mismo cuenta en su balance, pero no sale en su perfil."""
        self.note(partner="Marta", rivals=("A", "B"), days=5)
        self.assertEqual(self.call("get", "api_friends", self.eva).json()["balance"]["matches"], 4)
        self.assertEqual((len(self.rows(self.ana)), self.call("get", "api_friends_person", self.ana, args=[self.pid(self.eva)]).json()["balance"]["matches"]),
                         (3, 3))

    def test_with_you(self):
        """Juntos y en contra, con los partidos que aceptaron los dos y un mínimo de tres."""
        with_leo = self.call("get", "api_friends_person", self.eva, args=[self.pid(self.leo)]).json()["with_you"]
        self.assertEqual((with_leo["together"]["won"], with_leo["together"]["lost"], with_leo["against"]["matches"]), (2, 1, 0))
        with_sol = self.call("get", "api_friends_person", self.sol, args=[self.pid(self.eva)]).json()["with_you"]
        self.assertEqual((with_sol["against"]["matches"], with_sol["against"]["ready"], with_sol["against"]["won"]), (1, False, None))


class WatchBoundaryTests(MatchCase):
    """El reloj es de cada uno: nadie más sabe siquiera que se grabó."""

    def setUp(self):
        """Rendimiento encendido y con permiso para Eva y Leo."""
        super().setUp()
        performance_switch.set_enabled(True)
        for user in (self.eva, self.leo):
            PerformanceSettings.objects.create(user=user, consent_at=timezone.now())

    def record(self, user, **extra):
        """``user`` graba un entrenamiento de una hora que acaba ahora."""
        end = timezone.now()
        workout = uuid.uuid4()
        body = {"source": "zyra", "kind": "training", "start": (end - datetime.timedelta(hours=1)).isoformat(), "end": end.isoformat(),
                "calories": {"active": 512, "total": 633}, "device": {"watch": "Watch7,1"},
                "pulse": {"avg": 141, "max": 177, "min": 91, "every_seconds": 60, "curve": [141] * 60}, **extra}
        self.assertEqual(self.call("put", "api_recording", user, body, args=[workout]).status_code, 201)
        return workout

    def patch(self, user, workout, **body):
        """Completa la grabación."""
        return self.call("patch", "api_recording", user, body, args=[workout])

    def everything_about(self, viewer, match):
        """Todas las respuestas de Amigos que puede pedir ``viewer`` sobre Eva y su partido, como texto."""
        eva = self.pid(self.eva)
        routes = [("api_friends", []), ("api_friends_person", [eva]), ("api_friends_person_matches", [eva]), ("api_friend_match", [match["id"]]),
                  ("api_friend_matches", []), ("api_friends_notices", []), ("api_friends_people", [])]
        return [self.call("get", name, viewer, args=args).content.decode() for name, args in routes]

    def test_same_answer_with_and_without_a_recording(self):
        """Grabar, unir y completar no cambia ni una letra de lo que ven los otros jugadores, un seguidor o un desconocido."""
        FriendProfile.objects.filter(user=self.eva).update(show_matches=True, show_balance=True)
        match = self.note()
        self.answer(self.leo, match)
        viewers = (self.leo, self.sol, self.rob, self.ana, self.eva)
        before = [self.everything_about(v, match) for v in viewers]
        workout = self.record(self.eva)
        self.assertEqual(self.patch(self.eva, workout, friend_match=match["id"]).status_code, 200)
        self.assertEqual([self.everything_about(v, match) for v in viewers], before)

    def test_no_watch_word_in_any_answer(self):
        """Ninguna respuesta de Amigos nombra el reloj ni sus datos, ni al propio dueño."""
        match = self.note()
        self.patch(self.eva, self.record(self.eva), friend_match=match["id"])
        text = "".join(t for v in (self.eva, self.leo) for t in self.everything_about(v, match))
        # Los identificadores al azar y las horas con microsegundos pueden traer «512» sin que venga del reloj.
        text = re.sub(r'"[A-Z]{3}[A-Za-z0-9]{12}"|"\d{4}-\d\d-\d\dT[^"]*"', '""', text).lower()
        for word in ("watch", "reloj", "puls", "calor", "record", "graba", "512", "633", "177"):
            self.assertNotIn(word, text)

    def test_link_a_recording(self):
        """Cada uno une la suya a un partido que ha aceptado y la ve desde su lado; a uno ajeno o sin aceptar, no."""
        match = self.note()
        mine, his = self.record(self.eva), self.record(self.leo)
        self.assertEqual(self.patch(self.leo, his, friend_match=match["id"]).json()["error"], "match_not_available")
        self.answer(self.leo, match)
        self.assertEqual(self.patch(self.leo, his, friend_match=match["id"]).json()["recording"]["partner"], "Eva Sanz")
        done = self.patch(self.eva, mine, friend_match=match["id"]).json()["recording"]
        self.assertEqual((done["friend_match"], done["result"], done["rivals"]), (match["id"], [[6, 3], [6, 4]], ["Sol Vega", "Dani Mora"]))
        found = self.call("get", "api_recordings", self.eva, query=f"?friend_match={match['id']}").json()["recordings"]
        self.assertEqual([r["id"] for r in found], [str(mine)])
        self.assertEqual(self.patch(self.eva, self.record(self.eva), friend_match=match["id"]).json()["error"], "match_taken")

    def test_recordings_of_a_day(self):
        """Lo grabado un día, para proponerlo al apuntar."""
        self.record(self.eva)
        for days, expected in ((0, 1), (3, 0)):
            day = (self.today - datetime.timedelta(days=days)).isoformat()
            self.assertEqual(len(self.call("get", "api_recordings", self.eva, query=f"?day={day}").json()["recordings"]), expected)

    def test_shared_match_is_not_changed_from_rendimiento(self):
        """El resultado de un partido con más cuentas solo se cambia en Amigos, con la aceptación de los demás; también desde la web."""
        match = self.note()
        workout = self.record(self.eva)
        self.patch(self.eva, workout, friend_match=match["id"])
        self.assertEqual(self.patch(self.eva, workout, result=[[0, 6], [0, 6]]).json()["error"], "match_shared")
        self.client.force_login(self.eva)
        page = self.client.post(reverse("performance_training") + f"?recording={workout}", {"recording": workout, "own_1": 0, "rival_1": 6})
        self.assertEqual(page.status_code, 200)
        self.assertEqual(FriendMatch.objects.get().sets, [[6, 3], [6, 4]])

    def test_deleting_one_keeps_the_other(self):
        """Borrar la grabación no toca el partido y borrar el partido no toca la grabación."""
        match = self.note()
        workout = self.record(self.eva)
        self.patch(self.eva, workout, friend_match=match["id"])
        self.call("delete", "api_recording", self.eva, args=[workout])
        self.assertEqual(self.mine(self.eva), [match["id"]])
        workout = self.record(self.eva)
        self.patch(self.eva, workout, friend_match=match["id"])
        self.leave(self.eva, match)
        self.assertTrue(Recording.objects.filter(workout_id=workout, friend_match=None).exists())

    def test_leaving_keeps_the_own_recording(self):
        """Quien se quita del partido conserva su grabación, sin nombres, y puede apuntar otro."""
        match = self.note()
        self.answer(self.leo, match)
        workout = self.record(self.leo)
        self.patch(self.leo, workout, friend_match=match["id"])
        self.leave(self.leo, match)
        self.assertEqual(self.call("get", "api_recording", self.leo, args=[workout]).json()["recording"]["result"], [])
        self.assertEqual(self.patch(self.leo, workout, result=[[6, 0]]).status_code, 200)
        self.assertEqual(FriendMatch.objects.get(creator=self.eva).sets, [[6, 3], [6, 4]])

    def test_switched_off_keeps_shared_matches(self):
        """Con Amigos apagado, borrar la grabación se lleva solo el apunte propio, nunca un partido compartido."""
        match = self.note()
        workout, alone = self.record(self.eva), self.record(self.eva)
        self.patch(self.eva, workout, friend_match=match["id"])
        self.patch(self.eva, alone, result=[[6, 2]])
        switch.set_enabled(False)
        self.call("delete", "api_performance", self.eva)
        self.assertEqual([m.public_id for m in FriendMatch.objects.all()], [match["id"]])

    def test_export(self):
        """En «Descargar mis datos» va el partido desde mi lado; los demás no saben que lo grabé."""
        match = self.note()
        self.answer(self.leo, match)
        self.patch(self.eva, self.record(self.eva), friend_match=match["id"])
        data = export_user_data(self.leo)["friends"]["matches"]
        self.assertEqual([(m["counted_result"], m["state"], m["noted_by_me"]) for m in data], [([[6, 3], [6, 4]], "accepted", False)])
        text = io.StringIO()
        json.dump(export_user_data(self.leo), text)
        self.assertNotIn("177", text.getvalue())
