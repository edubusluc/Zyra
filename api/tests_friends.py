"""Amigos en la API, las personas: quién ve a quién, seguir, bloquear, denunciar, el enlace, los avisos y el interruptor."""
import datetime
from unittest import mock

from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.core.cache import cache, caches
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from api import push_friends
from api.models import DeviceToken, PushDevice
from api.tokens import issue_token
from core.data_export import export_user_data
from core.models import Club, Membership
from core.services import create_club, delete_account
from friends import switch
from friends.models import Block, Follow, FriendProfile, Notice, Report

User = get_user_model()


class FriendsCase(TestCase):
    """
    Cinco cuentas con perfil y email confirmado: ``eva`` y ``leo`` comparten equipo; ``sol`` sigue a Eva; ``rob`` está bloqueado por
    ella; ``ana`` no conoce a nadie. ``max`` es del equipo y todavía no ha entrado en Amigos.
    """
    NAMES = {"eva": "Eva Sanz", "leo": "Leo Ruiz", "sol": "Sol Vega", "rob": "Rob Gil", "ana": "Ana Mora"}

    def setUp(self):
        """Cuentas, equipo, relaciones y Amigos encendido."""
        cache.clear()
        caches["ratelimit"].clear()
        switch.set_enabled(True)
        self.tokens = {}
        for username, name in self.NAMES.items():
            setattr(self, username, self.account(username, name))
            FriendProfile.objects.create(user=getattr(self, username), public=True)
        self.max = self.account("max", "Max Lara")
        self.club = create_club("Club Norte", "Gijón", self.eva, player_name="Eva", player_last_name="Sanz")
        for user in (self.leo, self.max):
            Membership.objects.create(user=user, club=self.club, role=Membership.MEMBER)
        Follow.objects.create(follower=self.sol, followed=self.eva, accepted=True)
        Block.objects.create(blocker=self.eva, blocked=self.rob)

    def account(self, username, name):
        """Cuenta con nombre, email confirmado y token."""
        first, last = name.split()
        user = User.objects.create_user(username, f"{username}@example.com", "Clave-Segura-123", first_name=first, last_name=last)
        EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
        self.tokens[user.pk] = issue_token(user, "iPhone")[1]
        return user

    def call(self, method, name, user, body=None, args=(), query=""):
        """Petición con el token de ``user``."""
        return getattr(self.client, method)(reverse(name, args=args) + query, body, content_type="application/json",
                                            HTTP_AUTHORIZATION=f"Bearer {self.tokens[user.pk]}")

    def pid(self, user):
        """Identificador público del perfil."""
        return FriendProfile.objects.get(user=user).public_id

    def befriend(self, a, b):
        """Se siguen los dos."""
        for follower, followed in ((a, b), (b, a)):
            Follow.objects.update_or_create(follower=follower, followed=followed, defaults={"accepted": True})

    def private(self, user, **extra):
        """Pasa el perfil a privado (y cambia lo demás)."""
        FriendProfile.objects.filter(user=user).update(public=False, **extra)


class EntryTests(FriendsCase):
    """Entrar en Amigos: interruptor, elegir público o privado y mi perfil."""

    def test_switched_off(self):
        """Apagado nadie entra, y la app lo sabe por ``/me``."""
        switch.set_enabled(False)
        self.assertEqual(self.call("get", "api_friends", self.eva).json()["error"], "friends_off")
        self.assertFalse(self.call("get", "api_me", self.eva).json()["capabilities"]["friends"])
        switch.set_enabled(True)
        self.assertTrue(self.call("get", "api_me", self.eva).json()["capabilities"]["friends"])

    def test_nothing_before_choosing(self):
        """Sin elegir público o privado no hay perfil: ni se le puede seguir ni usa nada más que la portada."""
        self.assertEqual(self.call("get", "api_friends", self.max).json(), {"profile": None, "name": "Max Lara", "requests_count": 0})
        self.assertEqual(self.call("get", "api_friends_people", self.max).json()["error"], "choose_visibility")
        self.assertEqual(self.call("patch", "api_friends_profile", self.max, {"show_matches": True}).status_code, 400)
        self.assertFalse(FriendProfile.objects.filter(user=self.max).exists())
        response = self.call("patch", "api_friends_profile", self.max, {"public": False})
        self.assertEqual(response.status_code, 201)
        self.assertEqual({k: response.json()["profile"][k] for k in ("public", "show_matches", "show_balance")},
                         {"public": False, "show_matches": False, "show_balance": False})
        self.assertEqual(self.call("get", "api_friends", self.max).json()["profile"]["name"], "Max Lara")

    def test_preview(self):
        """«Verlo como otra persona» enseña lo mismo que ve quien no me conoce."""
        seen = self.call("get", "api_friends_profile", self.eva, query="?preview=1").json()
        self.assertTrue(seen["visible"])
        self.assertEqual({**seen["person"], "matches": 0}, self.call("get", "api_friends_person", self.ana, args=[self.pid(self.eva)]).json()["person"])
        self.private(self.eva, show_matches=True)
        seen = self.call("get", "api_friends_profile", self.eva, query="?preview=1").json()
        self.assertEqual((seen["visible"], seen["shows_matches"], seen["matches"]), (False, False, []))

    def test_name_never_shows_an_email(self):
        """Sin nombre en la cuenta ni ficha se enseña el usuario, y nunca lo que sigue a la arroba."""
        odd = User.objects.create_user("lola@correo.es", "lola@correo.es", "Clave-Segura-123")
        FriendProfile.objects.create(user=odd, public=True)
        response = self.call("get", "api_friends_person", self.ana, args=[self.pid(odd)])
        self.assertEqual(response.json()["person"]["name"], "lola")
        self.assertNotIn("correo.es", response.content.decode())

    def test_staff_switch(self):
        """El personal lo enciende y lo apaga desde Servicios; otra cuenta no puede."""
        url = reverse("backoffice:service_friends_toggle")
        self.client.force_login(self.eva)
        self.client.post(url, {"action": "disable"})
        self.assertTrue(switch.is_enabled())
        self.client.force_login(User.objects.create_user("staff", "staff@example.com", "Clave-Segura-123", is_staff=True))
        self.client.post(url, {"action": "disable", "reason": "prueba"})
        self.assertFalse(switch.is_enabled())
        self.assertContains(self.client.get(reverse("backoffice:services")), "Activar Amigos")
        self.client.post(url, {"action": "enable"})
        self.assertTrue(switch.is_enabled())


class VisibilityTests(FriendsCase):
    """Qué ve cada una de las cinco cuentas del perfil de Eva."""

    def seen(self, user, target=None):
        """Estado y ``visible`` del perfil de Eva (o de ``target``) para ``user``."""
        response = self.call("get", "api_friends_person", user, args=[self.pid(target or self.eva)])
        return response.json()["visible"] if response.status_code == 200 else response.status_code

    def test_public_profile(self):
        """Lo ve cualquier cuenta, menos la bloqueada, para la que no existe."""
        self.assertEqual([self.seen(u) for u in (self.eva, self.leo, self.sol, self.rob, self.ana)], [True, True, True, 404, True])

    def test_private_profile(self):
        """Solo la dueña y quien ya la sigue. Un compañero de equipo tampoco si no la sigue."""
        self.private(self.eva, show_matches=True, show_balance=True)
        self.assertEqual([self.seen(u) for u in (self.eva, self.leo, self.sol, self.rob, self.ana)], [True, False, True, 404, False])
        card = self.call("get", "api_friends_person", self.ana, args=[self.pid(self.eva)]).json()
        self.assertEqual((card["balance"], card["shows_matches"]), (None, False))
        for name, args in (("api_friends_person_matches", []), ("api_friends_person_list", ["followers"]), ("api_friends_person_list", ["following"])):
            self.assertEqual(self.call("get", name, self.ana, args=[self.pid(self.eva), *args]).status_code, 404)
            self.assertEqual(self.call("get", name, self.sol, args=[self.pid(self.eva), *args]).status_code, 200)

    def test_losing_permission_is_immediate(self):
        """Quitar a un seguidor o bloquearle le corta el acceso en la siguiente petición."""
        self.private(self.eva)
        self.assertTrue(self.seen(self.sol))
        self.call("delete", "api_friends_follower", self.eva, args=[self.pid(self.sol)])
        self.assertFalse(self.seen(self.sol))
        self.call("post", "api_friends_block", self.eva, args=[self.pid(self.sol)])
        self.assertEqual(self.seen(self.sol), 404)

    def test_block_hides_both_ways(self):
        """Entre bloqueados, ninguna ruta de personas responde, en las dos direcciones; ni siquiera se dice que hay un bloqueo."""
        for me, other in ((self.rob, self.eva), (self.eva, self.rob)):
            for method, name in (("get", "api_friends_person"), ("get", "api_friends_person_matches"), ("post", "api_friends_follow"),
                                 ("delete", "api_friends_follow"), ("delete", "api_friends_follower"), ("post", "api_friends_report"),
                                 ("post", "api_friends_block")):
                response = self.call(method, name, me, {"reason": "other"}, args=[self.pid(other)])
                self.assertEqual((name, response.status_code, response.json()["error"]), (name, 404, "not_found"))
        missing = self.call("get", "api_friends_person", self.rob, args=["PROxxxxxxxxxxxx"])
        self.assertEqual(missing.json(), self.call("get", "api_friends_person", self.rob, args=[self.pid(self.eva)]).json())

    def test_suspended_account(self):
        """Una cuenta suspendida deja de existir para los demás."""
        User.objects.filter(pk=self.eva.pk).update(is_active=False)
        self.assertEqual(self.seen(self.sol), 404)
        self.assertEqual(self.call("get", "api_friends_people", self.sol).json()["people"], [])
        self.assertNotIn("Eva Sanz", [p["name"] for p in self.call("get", "api_friends_people", self.leo, query="?list=team").json()["people"]])

    def test_closed_list_of_fields(self):
        """Una persona son estos campos y ninguno más: ni email, ni usuario, ni nada del reloj."""
        card = self.call("get", "api_friends_person", self.sol, args=[self.pid(self.eva)]).json()
        self.assertEqual(set(card), {"person", "counts", "visible", "shows_matches", "balance", "with_you"})
        self.assertEqual(set(card["person"]), {"id", "me", "name", "photo", "has_profile", "public", "following", "follows_you", "friend", "team", "matches"})

    def test_other_peoples_lists(self):
        """En las listas de otra persona solo salen los perfiles que yo podría abrir; de los demás, cuántos son."""
        Follow.objects.create(follower=self.leo, followed=self.eva, accepted=True)
        Follow.objects.create(follower=self.ana, followed=self.eva, accepted=False)
        self.private(self.sol)
        data = self.call("get", "api_friends_person_list", self.ana, args=[self.pid(self.eva), "followers"]).json()
        self.assertEqual(([p["name"] for p in data["people"]], data["hidden"]), (["Leo Ruiz"], 1))


class SearchTests(FriendsCase):
    """El buscador."""

    def found(self, user, text):
        """Nombres que salen al buscar."""
        return [p["name"] for p in self.call("get", "api_friends_people", user, query=f"?q={text}").json()["people"]]

    def test_only_team_and_friends(self):
        """Salen compañeros y amigos; nunca un seguidor, un desconocido o un bloqueado, aunque se escriba su nombre entero."""
        self.assertEqual(self.found(self.eva, "l"), ["Leo Ruiz", "Max Lara"])
        self.assertEqual([self.found(self.eva, name) for name in ("Sol Vega", "Ana Mora", "Rob Gil")], [[], [], []])
        self.befriend(self.eva, self.sol)
        self.assertEqual(self.found(self.eva, "vega sól"), ["Sol Vega"])
        self.assertEqual(self.found(self.ana, "e"), [])

    def test_blocked_teammate_and_old_teams(self):
        """Un compañero bloqueado no sale, ni el de un equipo que ya no está activo."""
        Block.objects.create(blocker=self.leo, blocked=self.eva)
        self.assertEqual(self.found(self.eva, "leo"), [])
        Club.objects.filter(pk=self.club.pk).update(archived_at=timezone.now())
        self.assertEqual(self.found(self.eva, "max"), [])

    def test_teammate_without_profile(self):
        """Quien no ha entrado en Amigos sale para apuntarle, pero no tiene perfil ni se le puede seguir."""
        row = self.call("get", "api_friends_people", self.eva, query="?q=max").json()["people"][0]
        self.assertEqual((row["has_profile"], row["public"], row["team"]), (False, None, "Club Norte"))
        self.assertEqual(self.call("post", "api_friends_follow", self.eva, args=[row["id"]]).json()["error"], "no_profile")
        self.assertFalse(self.call("get", "api_friends_person", self.eva, args=[row["id"]]).json()["visible"])
        self.assertEqual(self.call("get", "api_friends_person", self.ana, args=[row["id"]]).status_code, 404)

    @override_settings(RATE_LIMITS_ENABLED=True)
    def test_limits(self):
        """Buscar y seguir sin parar se frena."""
        codes = [self.call("get", "api_friends_people", self.eva, query="?q=a").status_code for _n in range(61)]
        self.assertEqual((codes[59], codes[60]), (200, 429))
        codes = [self.call("post", "api_friends_follow", self.sol, args=[self.pid(self.ana)]).status_code for _n in range(41)]
        self.assertEqual((codes[39], codes[40]), (200, 429))


class FollowTests(FriendsCase):
    """Seguir, solicitudes y quitar."""

    def follow(self, user, target):
        """Sigue y devuelve ``following`` o el error."""
        data = self.call("post", "api_friends_follow", user, args=[self.pid(target)]).json()
        return data.get("following") or data["error"]

    def test_public_and_private(self):
        """Un perfil público se sigue al momento; uno privado espera a que lo acepten."""
        self.assertEqual(self.follow(self.ana, self.eva), "yes")
        self.private(self.sol)
        self.assertEqual([self.follow(self.ana, self.sol) for _n in range(2)], ["requested", "requested"])
        waiting = self.call("get", "api_friends_follow_requests", self.sol).json()["people"]
        self.assertEqual([(p["name"], p["common_friends"]) for p in waiting], [("Ana Mora", 0)])
        self.assertFalse(self.call("get", "api_friends_person", self.ana, args=[self.pid(self.sol)]).json()["visible"])
        self.call("post", "api_friends_follow_request", self.sol, {"accept": True}, args=[self.pid(self.ana)])
        self.assertTrue(self.call("get", "api_friends_person", self.ana, args=[self.pid(self.sol)]).json()["visible"])

    def test_reject(self):
        """El rechazo borra la solicitud y nadie más puede responder por ella."""
        self.private(self.sol)
        self.follow(self.ana, self.sol)
        self.assertEqual(self.call("post", "api_friends_follow_request", self.eva, {"accept": True}, args=[self.pid(self.ana)]).status_code, 404)
        self.call("post", "api_friends_follow_request", self.sol, {"accept": False}, args=[self.pid(self.ana)])
        self.assertFalse(Follow.objects.filter(follower=self.ana, followed=self.sol).exists())

    def test_going_public_accepts_who_was_waiting(self):
        """Al pasar a público, quien esperaba ya sigue; al volver a privado, sigue siguiendo."""
        self.private(self.sol)
        self.follow(self.ana, self.sol)
        self.call("patch", "api_friends_profile", self.sol, {"public": True})
        self.assertTrue(Follow.objects.get(follower=self.ana, followed=self.sol).accepted)

    def test_needs_verified_email(self):
        """Sin email confirmado no se sigue a nadie; tampoco a uno mismo."""
        EmailAddress.objects.filter(user=self.ana).update(verified=False)
        self.assertEqual(self.follow(self.ana, self.eva), "email_unverified")
        self.assertEqual(self.follow(self.eva, self.eva), "own_profile")

    def test_friends_follow_each_other(self):
        """Amigos son dos que se siguen; dejar de seguir lo deshace."""
        self.assertEqual(self.follow(self.eva, self.sol), "yes")
        person = self.call("get", "api_friends_person", self.eva, args=[self.pid(self.sol)]).json()["person"]
        self.assertTrue(person["friend"])
        self.call("delete", "api_friends_follow", self.eva, args=[self.pid(self.sol)])
        self.assertEqual(self.call("get", "api_friends_people", self.eva, query="?list=friends").json()["people"], [])

    def test_link(self):
        """El enlace deja seguir al momento aunque el perfil sea privado; el nuevo anula el anterior, caduca y no vale para un bloqueado."""
        self.private(self.eva)
        first = self.call("post", "api_friends_link", self.eva).json()["token"]
        token = self.call("post", "api_friends_link", self.eva).json()["token"]
        self.assertEqual(self.call("get", "api_friends_link_token", self.ana, args=[first]).status_code, 404)
        self.assertEqual(self.call("get", "api_friends_link_token", self.ana, args=[token]).json()["person"]["name"], "Eva Sanz")
        for method in ("get", "post"):
            self.assertEqual(self.call(method, "api_friends_link_token", self.rob, args=[token]).status_code, 404)
        self.assertEqual(self.call("post", "api_friends_link_token", self.ana, args=[token]).json(), {"following": "yes"})
        self.assertTrue(Follow.objects.get(follower=self.ana, followed=self.eva).accepted)
        FriendProfile.objects.filter(user=self.eva).update(link_expires_at=timezone.now())
        self.assertEqual(self.call("post", "api_friends_link_token", self.leo, args=[token]).status_code, 410)


class BlockAndReportTests(FriendsCase):
    """Bloquear, desbloquear y denunciar."""

    def test_block_and_unblock(self):
        """Bloquear corta el seguimiento y borra los avisos entre los dos; desbloquear no lo recupera."""
        self.befriend(self.eva, self.sol)
        Notice.objects.create(user=self.sol, kind=Notice.FOLLOW, actor=self.eva, created_at=timezone.now())
        self.call("post", "api_friends_block", self.sol, args=[self.pid(self.eva)])
        self.assertFalse(Follow.objects.filter(followed__in=[self.eva, self.sol]).exists())
        self.assertFalse(Notice.objects.exists())
        rows = self.call("get", "api_friends_blocked", self.sol).json()["blocked"]
        self.assertEqual([r["name"] for r in rows], ["Eva Sanz"])
        self.assertEqual(self.call("delete", "api_friends_unblock", self.eva, args=[rows[0]["id"]]).status_code, 404)
        self.assertEqual(self.call("delete", "api_friends_unblock", self.sol, args=[rows[0]["id"]]).status_code, 200)
        self.assertEqual(self.call("get", "api_friends_person", self.sol, args=[self.pid(self.eva)]).json()["person"]["following"], "no")

    def test_who_was_blocked_is_not_told(self):
        """La lista de bloqueados y los datos descargados solo dicen a quién bloqueé yo."""
        self.assertEqual(self.call("get", "api_friends_blocked", self.rob).json()["blocked"], [])
        self.assertEqual((export_user_data(self.rob)["friends"]["blocked"], export_user_data(self.eva)["friends"]["blocked"]), ([], ["Rob Gil"]))

    def test_report(self):
        """Se denuncia con un motivo de la lista; repetirlo no crea otra."""
        for _n in range(2):
            self.assertEqual(self.call("post", "api_friends_report", self.ana, {"reason": "name"}, args=[self.pid(self.eva)]).status_code, 201)
        self.assertEqual(Report.objects.get().reported, self.eva)
        self.assertEqual(self.call("post", "api_friends_report", self.ana, {"reason": "porque sí"}, args=[self.pid(self.eva)]).status_code, 400)


class NoticeTests(FriendsCase):
    """La lista de avisos y la notificación del iPhone."""

    def phone(self, user):
        """Un iPhone registrado para recibir notificaciones."""
        PushDevice.objects.create(device_token=DeviceToken.objects.get(user=user), apns_token=f"{user.pk:064x}", language="es")

    def follow_and_send(self, user, target):
        """Sigue y devuelve los textos que habrían salido hacia el iPhone."""
        with mock.patch("api.apns.configured", return_value=True), mock.patch("api.apns.ApnsClient") as client, \
                self.captureOnCommitCallbacks(execute=True):
            self.call("post", "api_friends_follow", user, args=[self.pid(target)])
        return [c.args[1:] for c in client.return_value.__enter__.return_value.send.call_args_list]

    def test_follow(self):
        """«Te sigue» sale en la lista y en el iPhone una sola vez, aunque deje de seguir y vuelva."""
        self.phone(self.eva)
        self.assertEqual(self.follow_and_send(self.ana, self.eva), [("Amigos", "Ana Mora te sigue")])
        self.call("delete", "api_friends_follow", self.ana, args=[self.pid(self.eva)])
        self.assertEqual(self.follow_and_send(self.ana, self.eva), [])
        data = self.call("get", "api_friends_notices", self.eva).json()
        self.assertEqual([(n["kind"], n["text"], n["read"], n["match"]) for n in data["notices"]], [("follow", "Ana Mora te sigue", False, None)])
        self.assertEqual(self.call("get", "api_friends", self.eva).json()["unread"], 1)
        self.call("post", "api_friends_notices", self.eva)
        self.assertEqual(self.call("get", "api_friends", self.eva).json()["unread"], 0)

    def test_withdrawn_request(self):
        """Una solicitud retirada desaparece de los avisos y repetirla no vuelve a sonar."""
        self.phone(self.eva)
        self.private(self.eva)
        self.assertEqual(self.follow_and_send(self.ana, self.eva), [("Amigos", "Ana Mora quiere seguirte")])
        self.call("delete", "api_friends_follow", self.ana, args=[self.pid(self.eva)])
        self.assertEqual(self.call("get", "api_friends_notices", self.eva).json()["notices"], [])
        self.assertEqual(self.follow_and_send(self.ana, self.eva), [])

    def test_text_says_only_who_and_day(self):
        """El texto del iPhone lleva quién y qué día, en el idioma del teléfono."""
        day = datetime.date(2026, 12, 20)
        self.assertEqual(push_friends.message(Notice.MATCH_ADDED, "Pablo Vidal", day, "es"),
                         ("Amigos", "Pablo Vidal ha apuntado un partido contigo · 20 de diciembre"))
        self.assertNotEqual(push_friends.message(Notice.MATCH_ADDED, "Pablo Vidal", day, "en")[1],
                            push_friends.message(Notice.MATCH_ADDED, "Pablo Vidal", day, "es")[1])

    def test_push_failure_changes_nothing(self):
        """Si Apple falla, el seguimiento queda guardado."""
        self.phone(self.eva)
        with mock.patch("api.apns.configured", return_value=True), mock.patch("api.apns.ApnsClient", side_effect=RuntimeError), \
                self.assertLogs("api.push_friends", "ERROR"), self.captureOnCommitCallbacks(execute=True):
            self.call("post", "api_friends_follow", self.ana, args=[self.pid(self.eva)])
        self.assertTrue(Follow.objects.filter(follower=self.ana, followed=self.eva).exists())


class AccountTests(FriendsCase):
    """Descargar y eliminar la cuenta."""

    def test_export_and_delete(self):
        """Los datos descargados llevan Amigos; eliminar la cuenta borra perfil, relaciones, bloqueos, denuncias y avisos."""
        self.call("post", "api_friends_follow", self.sol, args=[self.pid(self.ana)])
        self.call("post", "api_friends_report", self.sol, {"reason": "other"}, args=[self.pid(self.ana)])
        data = export_user_data(self.sol)["friends"]
        self.assertEqual((data["following"], data["counts"], len(data["reports"])), (["Ana Mora", "Eva Sanz"], {"followers": 0, "following": 2}, 1))
        delete_account(self.sol)
        self.assertFalse(Follow.objects.exists() or Report.objects.exists() or Notice.objects.exists())
