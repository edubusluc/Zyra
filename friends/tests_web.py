"""Web de Amigos: quién entra, qué ve cada cuenta, apuntar y responder partidos, «Tu reloj», la foto, los enlaces y las denuncias."""
import datetime
import io
import json
import re
import uuid

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from api.tests_friend_matches import MatchCase
from backoffice.models import AuditLog
from core.models import PhotoCheck
from friends import switch
from friends.models import Block, Follow, FriendMatch, FriendMatchPlayer, FriendProfile, Notice, Report
from performance import switch as performance_switch
from performance.models import PulseCurve, Recording

User = get_user_model()
# Cifras del reloj de Eva que no salen en ningún otro sitio.
SECRETS = ("487", "151", "183")


class WebCase(MatchCase):
    """Las cinco cuentas de la API, en la web."""

    def go(self, user, name, *args, query="", status=200):
        """``user`` abre una página y la recibe con ese estado."""
        self.client.force_login(user)
        response = self.client.get(reverse(name, args=args) + query)
        self.assertEqual(response.status_code, status, name)
        return response

    def send(self, user, name, *args, **data):
        """``user`` envía un formulario; devuelve la página a la que llega."""
        self.client.force_login(user)
        return self.client.post(reverse(name, args=args), data, follow=True)

    def form(self, **extra):
        """Formulario de «Apuntar partido»: Eva con Leo contra Sol y un nombre escrito."""
        return {"played_on": self.today.isoformat(), "start_time": "20:00", "place": "Club Los Olivos", "own_1": 6, "rival_1": 3,
                "own_2": 6, "rival_2": 4, "person_2": self.pid(self.leo), "person_3": self.pid(self.sol), "name_4": "Dani Mora", **extra}

    def recording(self, user, days=0, **extra):
        """Una grabación del reloj de ``user`` sin asignar, con las cifras de ``SECRETS``."""
        start = timezone.make_aware(datetime.datetime.combine(self.today - datetime.timedelta(days=days), datetime.time(0, 5)))
        found = Recording.objects.create(**{
            "user": user, "workout_id": uuid.uuid4(), "source": Recording.APPLE, "kind": Recording.PENDING, "started_at": start,
            "ended_at": start + datetime.timedelta(hours=1), "calories_active": 487, "calories_total": 600, "pulse_avg": 151, "pulse_max": 183,
            "pending_since": timezone.now(), **extra})
        PulseCurve.objects.create(recording=found, every_seconds=60, points=[151] * 60)
        return found


class AccessTests(WebCase):
    """Quién puede entrar."""

    def test_switched_off_does_not_exist(self):
        """Apagado, ni rutas ni menú."""
        match = self.note()
        switch.set_enabled(False)
        for name, args in (("friends", []), ("friends_me", []), ("friends_person", [self.pid(self.leo)]), ("friends_match", [match["id"]]),
                           ("friends_note", [])):
            self.go(self.eva, name, *args, status=404)
        self.assertNotContains(self.go(self.eva, "my_profile"), reverse("friends"))

    def test_needs_a_session(self):
        """Sin sesión, al acceso; y ninguna respuesta se guarda en cachés."""
        self.client.logout()
        self.assertRedirects(self.client.get(reverse("friends")), f"{reverse('login')}?next={reverse('friends')}")
        self.assertEqual(self.go(self.eva, "friends")["Cache-Control"], "no-store, private")

    def test_first_time_asks_who_can_see_you(self):
        """Quien no ha entrado elige público o privado y sigue a donde iba; solo dentro de Amigos."""
        note = reverse("friends_note")
        self.client.force_login(self.max)
        self.assertRedirects(self.client.get(note), f"{reverse('friends_start')}?next={note.replace('/', '%2F')}")
        self.assertFalse(FriendProfile.objects.filter(user=self.max).exists())
        self.assertRedirects(self.client.post(reverse("friends_start"), {"public": "0", "next": note}), note)
        self.assertFalse(FriendProfile.objects.get(user=self.max).public)
        for target in ("https://malo.example/amigos/", "//malo.example", "/core/profile/"):
            self.assertRedirects(self.client.post(reverse("friends_start"), {"public": "1", "next": target}), reverse("friends"))
        self.assertFalse(FriendProfile.objects.get(user=self.max).public)  # ya elegido, no se cambia por aquí

    def test_menu_and_bell(self):
        """La pestaña sale con y sin equipo; la campana, al haber entrado, con los avisos sin leer."""
        self.note()
        page = self.go(self.leo, "friends")
        self.assertContains(page, 'class="z-icon-btn z-bell"')
        self.assertContains(page, "Avisos: 1 sin leer")
        self.go(self.leo, "friends_notices")
        self.assertNotContains(self.go(self.leo, "friends"), "sin leer")
        self.assertNotContains(self.go(self.max, "my_profile"), "z-bell")
        self.assertContains(self.go(self.ana, "no_club"), "Ir a Amigos")

    def test_staff_cannot_look_as_someone_else(self):
        """Con «Entrar como» no se abre Amigos ni se ve su menú."""
        staff = User.objects.create_superuser("staff", "staff@example.com", "Clave-Segura-123")
        self.client.force_login(staff)
        self.client.post(reverse("backoffice:impersonate_start", args=[self.eva.pk]), {"reason": "Soporte"})
        self.assertEqual(self.client.get(reverse("friends")).status_code, 403)
        self.assertNotContains(self.client.get(reverse("home")), reverse("friends"))


class PeopleTests(WebCase):
    """Buscador, perfiles y lo que se puede hacer con una persona."""

    def test_search_only_team_and_friends(self):
        """El buscador encuentra al equipo y a los amigos; de los demás no dice ni que existen."""
        page = self.go(self.eva, "friends", query="?q=leo")
        self.assertContains(page, "Leo Ruiz")
        for text in ("ana", "rob", "Mora", "ana@example.com"):
            page = self.go(self.eva, "friends", query=f"?q={text}")
            self.assertContains(page, "Nadie con ese nombre")
            self.assertNotContains(page, "Ana Mora")
            self.assertNotContains(page, "Rob Gil")

    def test_private_profile(self):
        """De un perfil privado se ve el nombre y poco más; aceptado, lo que enseña."""
        self.private(self.eva, show_matches=True, show_balance=True)
        for days in range(3):
            self.answer(self.leo, self.note(days=days * 2))
        page = self.go(self.ana, "friends_person", self.pid(self.eva))
        self.assertContains(page, "Sus partidos son privados")
        self.assertNotContains(page, "Leo Ruiz")
        self.assertNotContains(page, "Balance en amistosos")
        self.go(self.ana, "friends_person_people", self.pid(self.eva), "seguidores", status=404)
        self.send(self.ana, "friends_person_action", self.pid(self.eva), action="follow")
        self.assertContains(self.go(self.eva, "friends_requests"), "Ana Mora")
        self.send(self.eva, "friends_request_answer", self.pid(self.ana), accept="1")
        page = self.go(self.ana, "friends_person", self.pid(self.eva))
        self.assertContains(page, "Con Leo Ruiz")
        self.assertContains(page, "3-0")
        self.assertNotContains(page, "Los Olivos")  # ni el lugar ni la hora

    def test_blocked_is_a_404(self):
        """Quien está bloqueado no encuentra el perfil, en las dos direcciones, y desbloquear no devuelve el seguimiento."""
        self.go(self.rob, "friends_person", self.pid(self.eva), status=404)
        self.go(self.eva, "friends_person", self.pid(self.rob), status=404)
        self.send(self.eva, "friends_person_action", self.pid(self.sol), action="block")
        self.assertFalse(Follow.objects.filter(follower=self.sol).exists())
        block = Block.objects.get(blocked=self.sol)
        self.client.force_login(self.sol)
        self.assertEqual(self.client.post(reverse("friends_unblock", args=[block.public_id])).status_code, 404)
        self.send(self.eva, "friends_unblock", block.public_id)
        self.assertFalse(Block.objects.filter(blocked=self.sol).exists())

    def test_report(self):
        """Se denuncia con un motivo de la lista; con otro no se guarda."""
        self.send(self.eva, "friends_person_action", self.pid(self.leo), action="report", reason="inventado")
        self.assertFalse(Report.objects.exists())
        page = self.send(self.eva, "friends_person_action", self.pid(self.leo), action="report", reason=Report.NAME)
        self.assertContains(page, "Denuncia enviada")
        self.assertEqual(Report.objects.get().reported, self.leo)
        self.assertNotContains(self.go(self.leo, "friends_notices"), "denuncia")

    def test_unknown_action(self):
        """Una acción que no existe es un 400."""
        self.client.force_login(self.eva)
        self.assertEqual(self.client.post(reverse("friends_person_action", args=[self.pid(self.leo)]), {"action": "x"}).status_code, 400)

    def test_own_preview_is_a_stranger_view(self):
        """«Verlo como otra persona» no lleva botones ni lo que solo ven mis amigos."""
        self.private(self.eva, show_matches=True)
        self.answer(self.leo, self.note())
        page = self.go(self.eva, "friends_preview")
        self.assertContains(page, "Sus partidos son privados")
        self.assertNotContains(page, "Leo Ruiz")
        self.assertNotContains(page, "Denunciar")

    def test_my_own_row_in_other_lists(self):
        """Entre los seguidores de otra persona también salgo yo, sin botón de seguirme."""
        Follow.objects.get_or_create(follower=self.ana, followed=self.eva, defaults={"accepted": True})
        page = self.go(self.ana, "friends_person_people", self.pid(self.eva), "seguidores")
        rows = page.context["rows"]
        self.assertEqual([row["matches"] for row in rows if row["me"]], [0])
        self.assertContains(page, 'name="action"', count=len(rows) - 1)

    def test_link(self):
        """El enlace deja seguir a un perfil privado; al crear otro, el primero deja de valer."""
        self.private(self.eva)
        self.send(self.eva, "friends_invite")
        token = FriendProfile.objects.get(user=self.eva).link_token
        self.assertContains(self.go(self.eva, "friends_invite"), reverse("friends_link", args=[token]))
        self.assertContains(self.go(self.ana, "friends_link", token), "Te invita a seguirle")
        self.send(self.ana, "friends_link", token)
        self.assertTrue(Follow.objects.get(follower=self.ana, followed=self.eva).accepted)
        self.send(self.eva, "friends_invite")
        self.go(self.leo, "friends_link", token, status=404)
        self.go(self.rob, "friends_link", FriendProfile.objects.get(user=self.eva).link_token, status=404)


class ProfileTests(WebCase):
    """Mi perfil: qué enseño y mi foto."""

    @staticmethod
    def picture():
        """Una imagen pequeña."""
        out = io.BytesIO()
        Image.new("RGB", (60, 60), "#B8F400").save(out, "PNG")
        return SimpleUploadedFile("yo.png", out.getvalue(), "image/png")

    def test_options(self):
        """Cada interruptor guarda lo suyo y no hay más opciones."""
        self.send(self.eva, "friends_save_option", option="show_matches", on="1")
        self.assertTrue(FriendProfile.objects.get(user=self.eva).show_matches)
        self.send(self.eva, "friends_save_option", option="show_matches")
        self.assertFalse(FriendProfile.objects.get(user=self.eva).show_matches)
        self.assertEqual(self.client.post(reverse("friends_save_option"), {"option": "user"}).status_code, 400)

    def test_photo(self):
        """La foto pasa por la misma revisión que las demás, sale en mi perfil, el personal la ve y al quitarla se borra."""
        self.assertContains(self.send(self.eva, "friends_photo", photo=self.picture()), "Foto guardada.")
        profile = FriendProfile.objects.get(user=self.eva)
        self.addCleanup(lambda: profile.photo.storage.delete(profile.photo.name))
        self.assertTrue(profile.photo.name.startswith("profiles/") and profile.photo.name.endswith(".webp"))
        check = PhotoCheck.objects.get(friendprofile=profile)
        self.assertEqual((check.owner, check.in_use), (self.eva, True))
        self.assertContains(self.go(self.leo, "friends_person", self.pid(self.eva)), profile.photo.url)
        self.assertEqual(self.call("get", "api_friends_person", self.leo, args=[self.pid(self.eva)]).json()["person"]["photo"][-20:],
                         profile.photo.url[-20:])
        staff = User.objects.create_superuser("staff", "staff@example.com", "Clave-Segura-123")
        self.client.force_login(staff)
        self.assertContains(self.client.get(reverse("backoffice:photo_list")), "Foto de Eva Sanz en Amigos")
        with self.captureOnCommitCallbacks(execute=True):
            self.send(self.eva, "friends_photo", remove="1")
        self.assertFalse(FriendProfile.objects.get(user=self.eva).photo)
        self.assertFalse(profile.photo.storage.exists(profile.photo.name))

    def test_wrong_file(self):
        """Lo que no es una imagen no se guarda."""
        self.send(self.eva, "friends_photo", photo=SimpleUploadedFile("yo.png", b"nada", "image/png"))
        self.assertFalse(FriendProfile.objects.get(user=self.eva).photo)


class NoteTests(WebCase):
    """Apuntar, cambiar, aceptar y proponer."""

    def test_note_and_accept(self):
        """Se apunta con cada uno en su puesto; quien lo acepta lo ve desde su lado y a quien no juega no le existe."""
        page = self.send(self.eva, "friends_note", **self.form())
        self.assertContains(page, "Partido apuntado. Falta que lo acepten Leo y Sol.")
        match = FriendMatch.objects.get()
        self.assertEqual([(p.slot, p.user or p.name) for p in match.players.all()],
                         [(1, self.eva), (2, self.leo), (3, self.sol), (4, "Dani Mora")])
        self.assertContains(self.go(self.sol, "friends"), "Lo ha apuntado Eva Sanz")
        page = self.send(self.sol, "friends_answer", match.public_id, action="accept", version=match.version)
        self.assertContains(page, "Partido aceptado.")
        self.assertEqual(match.players.get(user=self.sol).from_side(match.sets), [[3, 6], [4, 6]])
        for outsider in (self.ana, self.rob, self.max):
            FriendProfile.objects.get_or_create(user=outsider, defaults={"public": True})
            for name in ("friends_match", "friends_edit", "friends_propose"):
                self.go(outsider, name, match.public_id, status=404)
            self.client.force_login(outsider)
            for action in ("accept", "leave"):
                self.assertEqual(self.client.post(reverse("friends_answer", args=[match.public_id]), {"action": action, "version": 1}).status_code, 404)

    def test_old_version_is_not_accepted(self):
        """Si lo cambiaron mientras lo miraba, no se acepta lo que no ha visto."""
        self.send(self.eva, "friends_note", **self.form())
        match = FriendMatch.objects.get()
        self.send(self.eva, "friends_edit", match.public_id, **self.form(own_1=3, rival_1=6, person_2="keep", person_3="keep"))
        self.send(self.leo, "friends_answer", match.public_id, action="accept", version=1)
        self.assertEqual(match.players.get(user=self.leo).state, FriendMatchPlayer.PENDING)

    def test_only_team_and_friends_can_be_added(self):
        """Ana y Rob no se pueden poner aunque se sepa su identificador; se dice lo mismo que si no existieran y no se pierde lo escrito."""
        texts = set()
        for person in (self.pid(self.ana), self.pid(self.rob), "PROnoexiste1234"):
            page = self.send(self.eva, "friends_note", **self.form(person_2=person, place="Pista 7"))
            self.assertContains(page, 'value="Pista 7"')
            texts.add(re.search(r'errorlist nonfield"[^>]*><li>(.*?)</li>', page.content.decode()).group(1))
        self.assertFalse(FriendMatch.objects.exists())
        self.assertNotIn("Ana", " ".join(texts))
        self.assertNotIn("Rob", " ".join(texts))

    def test_choices_are_only_mine(self):
        """Los datos del buscador de jugadores solo llevan al equipo y a los amigos."""
        page = self.go(self.eva, "friends_note", query=f"?con={self.pid(self.leo)}&dia=2026-13-40")
        choices = json.loads(re.search(r'<script id="friend-choices" type="application/json">(.*?)</script>', page.content.decode()).group(1))
        self.assertEqual({p["name"] for p in choices["people"]}, {"Leo Ruiz", "Max Lara", "Sol Vega"})
        self.assertEqual(choices["seats"]["2"]["name"], "Leo Ruiz")
        self.assertEqual(set(choices["people"][0]), {"id", "name", "photo", "team", "friend"})

    def test_same_match_asks_first(self):
        """Repetirlo avisa y deja verlo o guardarlo de todos modos."""
        self.send(self.eva, "friends_note", **self.form())
        page = self.send(self.eva, "friends_note", **self.form())
        self.assertContains(page, "Son dos partidos: guardarlo")
        self.assertEqual(FriendMatch.objects.count(), 1)
        self.send(self.eva, "friends_note", **self.form(confirm="1"))
        self.assertEqual(FriendMatch.objects.count(), 2)

    def test_wrong_result(self):
        """Un set imposible no se guarda aunque llegue sin JavaScript."""
        page = self.send(self.eva, "friends_note", **self.form(rival_1=5))
        self.assertEqual(page.status_code, 200)
        self.assertFalse(FriendMatch.objects.exists())

    def test_propose_and_resolve(self):
        """Leo propone otro resultado, solo Eva lo resuelve y Sol no se entera."""
        self.send(self.eva, "friends_note", **self.form())
        match = FriendMatch.objects.get()
        self.send(self.leo, "friends_propose", match.public_id, version=match.version, own_1=6, rival_1=3, own_2=4, rival_2=6, own_3=6, rival_3=1)
        self.assertContains(self.go(self.eva, "friends_match", match.public_id), "Leo propone")
        self.assertNotContains(self.go(self.sol, "friends_match", match.public_id), "propone")
        data = {"action": "resolve", "slot": 2, "result": "[[6, 3], [4, 6], [6, 1]]"}
        self.send(self.leo, "friends_answer", match.public_id, **data)
        self.assertEqual(FriendMatch.objects.get().sets, [[6, 3], [6, 4]])
        self.send(self.eva, "friends_answer", match.public_id, **data)
        self.assertEqual(FriendMatch.objects.get().sets, [[6, 3], [4, 6], [6, 1]])
        self.assertEqual(self.client.post(reverse("friends_answer", args=[match.public_id]), {"action": "resolve", "slot": "x"}).status_code, 400)

    def test_leave(self):
        """«Yo no jugué» me quita del partido y deja de existir para mí."""
        self.send(self.eva, "friends_note", **self.form())
        match = FriendMatch.objects.get()
        self.assertRedirects(self.send(self.leo, "friends_answer", match.public_id, action="leave"), reverse("friends"))
        self.go(self.leo, "friends_match", match.public_id, status=404)
        self.assertNotContains(self.go(self.eva, "friends_match", match.public_id), "Leo Ruiz")

    def test_place_link(self):
        """El enlace de un puesto: solo lo ve quien apuntó el partido, no dice quién más jugó y vale una vez."""
        self.send(self.eva, "friends_note", **self.form())
        match = FriendMatch.objects.get()
        self.go(self.leo, "friends_invite_player", match.public_id, 4, status=404)
        self.go(self.eva, "friends_invite_player", match.public_id, 2, status=404)
        self.send(self.eva, "friends_invite_player", match.public_id, 4)
        token = match.players.get(slot=4).link_token
        page = self.go(self.ana, "friends_join", token)
        self.assertContains(page, "Eva Sanz lo ha apuntado")
        for name in ("Leo Ruiz", "Sol Vega", "Dani Mora"):
            self.assertNotContains(page, name)
        self.send(self.ana, "friends_join", token, version=match.version)
        self.assertEqual(match.players.get(slot=4).user, self.ana)
        self.go(self.max, "friends_join", token, status=302)  # sin perfil, primero elige; el enlace ya no sirve
        FriendProfile.objects.create(user=self.max, public=True)
        self.go(self.max, "friends_join", token, status=404)


class WatchTests(WebCase):
    """«Tu reloj» en un partido: solo para su dueño, en cualquier página de Amigos."""

    def setUp(self):
        """Rendimiento encendido y una grabación de hoy de Eva."""
        super().setUp()
        performance_switch.set_enabled(True)
        self.mine = self.recording(self.eva)
        FriendProfile.objects.all().update(show_matches=True, show_balance=True)

    def assert_no_watch(self, user, match):
        """En ninguna página que ``user`` pueda abrir hay rastro del reloj de Eva."""
        pages = [("friends", []), ("friends_matches", []), ("friends_match", [match]), ("friends_person", [self.pid(self.eva)]),
                 ("friends_notices", []), ("friends_note", []), ("friends_propose", [match]), ("friends_me", [])]
        self.client.force_login(user)
        for name, args in pages:
            page = self.client.get(reverse(name, args=args))
            if page.status_code != 200:
                continue
            main = page.content.decode().split('id="contenido"')[1]
            for word in ("Tu reloj", str(self.mine.workout_id), "performance-recording", *(f">{n}<" for n in SECRETS), "487 calor", "151 de pulso"):
                self.assertNotIn(word, main, f"{user} · {name}")

    def test_note_with_my_recording(self):
        """La grabación elegida se une al apuntar; la ve Eva y nadie más, ni con ella ni sin ella."""
        self.assertContains(self.go(self.eva, "friends_note"), str(self.mine.workout_id))
        self.send(self.eva, "friends_note", **self.form(recording=self.mine.workout_id))
        match = FriendMatch.objects.get()
        self.mine.refresh_from_db()
        self.assertEqual((self.mine.friend_match, self.mine.kind), (match, Recording.TRAINING))
        page = self.go(self.eva, "friends_match", match.public_id)
        self.assertContains(page, "Ver en Rendimiento")
        self.assertContains(page, "<b>151</b>")
        for other in (self.leo, self.sol, self.ana, self.rob):
            self.assert_no_watch(other, match.public_id)

    def test_nobody_can_use_the_recording_of_another(self):
        """Leo no puede unir la grabación de Eva a un partido, ni al aceptarlo ni después."""
        self.send(self.eva, "friends_note", **self.form())
        match = FriendMatch.objects.get()
        self.send(self.leo, "friends_answer", match.public_id, action="accept", version=match.version, recording=self.mine.workout_id)
        self.send(self.leo, "performance_friend_match", match.public_id, recording=self.mine.workout_id)
        self.mine.refresh_from_db()
        self.assertIsNone(self.mine.friend_match)
        self.assertContains(self.go(self.eva, "friends_match", match.public_id), "Unir a este partido")
        self.assert_no_watch(self.leo, match.public_id)

    def test_accept_with_my_recording(self):
        """Al aceptar se une la mía; una de otro día, un identificador mal escrito o una ya usada se ignoran."""
        own, old = self.recording(self.leo), self.recording(self.leo, days=2)
        for n, chosen in enumerate((old.workout_id, "nada", own.workout_id)):
            self.send(self.eva, "friends_note", **self.form(confirm="1", place=f"Pista {n}"))
            match = FriendMatch.objects.get(place=f"Pista {n}")
            page = self.send(self.leo, "friends_answer", match.public_id, action="accept", version=match.version, recording=chosen, confirm="1")
            self.assertContains(page, "Partido aceptado.")
        self.assertEqual(list(Recording.objects.exclude(friend_match=None).values_list("workout_id", "friend_match")), [(own.workout_id, match.pk)])
        self.send(self.eva, "friends_note", **self.form(confirm="1", place="Pista 9"))
        other = FriendMatch.objects.get(place="Pista 9")
        self.send(self.leo, "friends_answer", other.public_id, action="accept", version=other.version, recording=own.workout_id, confirm="1")
        own.refresh_from_db()
        self.assertEqual(own.friend_match, match)

    def test_link_and_separate_later(self):
        """Después de apuntarlo se puede unir y separar; quien no juega el partido recibe un 404."""
        self.send(self.eva, "friends_note", **self.form())
        match = FriendMatch.objects.get()
        self.send(self.eva, "performance_friend_match", match.public_id, recording=self.mine.workout_id)
        self.mine.refresh_from_db()
        self.assertEqual(self.mine.friend_match, match)
        self.assertRedirects(self.go(self.eva, "performance_training", query=f"?grabacion={self.mine.workout_id}", status=302),
                             reverse("friends_match", args=[match.public_id]))
        self.assertContains(self.go(self.eva, "performance_recording", self.mine.workout_id), "Ver en Amigos")
        self.send(self.eva, "performance_friend_match", match.public_id)
        self.mine.refresh_from_db()
        self.assertIsNone(self.mine.friend_match)
        self.client.force_login(self.ana)
        self.assertEqual(self.client.post(reverse("performance_friend_match", args=[match.public_id])).status_code, 404)

    def test_performance_switched_off(self):
        """Con Rendimiento apagado los partidos funcionan igual y no se une nada."""
        performance_switch.set_enabled(False)
        self.assertNotContains(self.go(self.eva, "friends_note"), str(self.mine.workout_id))
        self.send(self.eva, "friends_note", **self.form(recording=self.mine.workout_id))
        self.mine.refresh_from_db()
        self.assertIsNone(self.mine.friend_match)
        self.assertNotContains(self.go(self.eva, "friends_match", FriendMatch.objects.get().public_id), "Tu reloj")


class ReportPanelTests(WebCase):
    """Las denuncias en el back-office."""

    def test_panel(self):
        """Solo para el personal: cuántas personas la denuncian, darla por revisada y dejarlo en la auditoría."""
        for reporter in (self.eva, self.sol):
            Report.objects.create(reporter=reporter, reported=self.leo, reason=Report.HARASSMENT)
        url = reverse("backoffice:friend_report_list")
        self.client.force_login(self.eva)
        self.assertNotEqual(self.client.get(url).status_code, 200)
        report = Report.objects.first()
        self.client.post(reverse("backoffice:friend_report_resolve", args=[report.public_id]))
        self.assertEqual(Report.objects.filter(resolved_at=None).count(), 2)
        self.client.force_login(User.objects.create_superuser("staff", "staff@example.com", "Clave-Segura-123"))
        page = self.client.get(url)
        self.assertContains(page, "Leo Ruiz")
        self.assertContains(page, '<span class="z-badge z-badge--danger">2</span>')
        self.assertContains(self.client.get(reverse("backoffice:dashboard")), "2 denuncias por revisar")
        self.client.post(reverse("backoffice:friend_report_resolve", args=[report.public_id]), {"next": "https://malo.example/"})
        self.assertEqual(Report.objects.filter(resolved_at=None).count(), 1)
        self.assertEqual(AuditLog.objects.get(action="friend_report.resolve").object_label, "leo")
        self.assertContains(self.client.get(url + "?status=resolved"), "Revisada el")


class DemoCommandTests(WebCase):
    """El comando para probar en local."""

    def test_only_local(self):
        """Fuera de DEBUG no hace nada."""
        with self.assertRaises(CommandError):
            call_command("demo_friends", "eva")

    @override_settings(DEBUG=True)
    def test_creates_and_removes(self):
        """Crea cuentas con partidos y al borrarlas no queda nada suyo ni se toca lo de los demás."""
        real = self.note()
        before = (User.objects.count(), Notice.objects.count())
        call_command("demo_friends", "eva", stdout=io.StringIO())
        self.assertEqual(User.objects.filter(email__endswith="@demo.invalid").count(), 6)
        self.assertContains(self.go(self.eva, "friends"), "Lo ha apuntado Pablo Vidal")
        call_command("demo_friends", "eva", stdout=io.StringIO())
        call_command("demo_friends", "eva", "--borrar", stdout=io.StringIO())
        self.assertEqual(list(FriendMatch.objects.values_list("public_id", flat=True)), [real["id"]])
        self.assertEqual((User.objects.count(), Notice.objects.count()), before)
