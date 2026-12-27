"""Tests de la web de Rendimiento: acceso, menú, comparativa, lista, identificar, entrenamientos, opciones y datos de prueba."""
import datetime
import uuid

from django.core.management import CommandError, call_command
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from api.tests_performance import PerformanceCase
from backoffice.impersonation import SESSION_KEY

from friends.models import FriendMatch
from players.models import Player

from . import calc, services, switch
from .models import DiscardedWorkout, PerformanceSettings, PulseCurve, Recording


class WebCase(PerformanceCase):
    """La jugadora ha entrado en la web."""

    def setUp(self):
        """Además del club de la API, la sesión iniciada."""
        super().setUp()
        self.client.force_login(self.user)

    def record(self, user=None, days_ago=1, pulse=140, **values):
        """
        Una grabación de una hora guardada tal cual, con pulso constante si se da. ``sets``, ``partner`` y ``rivals`` son los datos de
        un entrenamiento.
        """
        training = {name: values.pop(name) for name in ("sets", "partner", "rivals") if name in values}
        start = timezone.now() - datetime.timedelta(days=days_ago, hours=1)
        recording = Recording.objects.create(**{
            "user": user or self.user, "workout_id": uuid.uuid4(), "source": Recording.ZYRA, "kind": Recording.TRAINING,
            "started_at": start, "ended_at": start + datetime.timedelta(hours=1), "calories_active": 500,
            "calories_total": 600, "pulse_avg": pulse, "pulse_max": pulse and pulse + 20, "thirds": pulse and [pulse - 5, pulse, pulse + 5],
            "zones": pulse and {"low": 900, "mid": 1800, "high": 900}, "zones_max_pulse": pulse and 190, **values})
        if pulse:
            PulseCurve.objects.create(recording=recording, every_seconds=10, points=[pulse] * 360)
        if training:
            services.complete_training(recording, **training)
            recording.save()
        return recording

    def team_match(self, days_ago, friendly=False, **values):
        """Una grabación de un enfrentamiento del equipo."""
        return self.record(days_ago=days_ago, kind=Recording.TEAM_MATCH, match=self.match(days=-days_ago, friendly=friendly), **values)

    def ready(self):
        """Tres competitivos y tres del lado de los amistosos: lo mínimo para comparar."""
        for n in range(1, 4):
            self.team_match(n, pulse=150)
            self.record(days_ago=n + 10, pulse=130)

    def page(self, name, *args, query=""):
        """Abre una página, que debe responder 200, y la devuelve."""
        response = self.client.get(reverse(name, args=args) + query)
        self.assertEqual(response.status_code, 200)
        return response


class AccessTests(WebCase):
    """Quién entra y quién no."""
    PAGES = ("performance", "performance_comparison", "performance_recordings", "performance_training", "performance_options")

    def test_switched_off(self):
        """Apagado no existe: 404 en todas las páginas y sin pestaña en Estadísticas."""
        self.assertContains(self.client.get(reverse("player_statistics"), follow=True), reverse("performance"))
        switch.set_enabled(False)
        for name in self.PAGES:
            self.assertEqual(self.client.get(reverse(name)).status_code, 404, name)
        self.assertNotContains(self.client.get(reverse("player_statistics"), follow=True), reverse("performance"))

    def test_needs_login(self):
        """Sin sesión lleva a entrar."""
        self.client.logout()
        for name in self.PAGES:
            self.assertRedirects(self.client.get(reverse(name)), f"{reverse('login')}?next={reverse(name)}", fetch_redirect_response=False)

    def test_other_peoples_recordings(self):
        """La grabación de otra persona no se ve, ni se identifica, ni se borra."""
        other = self.record(user=self.loner)
        for name in ("performance_recording", "performance_identify"):
            self.assertEqual(self.client.get(reverse(name, args=[other.workout_id])).status_code, 404)
        self.assertEqual(self.client.post(reverse("performance_delete", args=[other.workout_id])).status_code, 404)
        self.assertEqual(self.client.get(f"{reverse('performance_training')}?grabacion={other.workout_id}").status_code, 404)
        self.assertEqual(self.client.get(f"{reverse('performance_training')}?grabacion=nada").status_code, 404)
        self.assertTrue(Recording.objects.filter(pk=other.pk).exists())
        context = self.page("performance_recordings", query=f"?c={other.workout_id}").context
        self.assertEqual((context["rows"], context["chosen_ids"]), ([], []))

    def test_staff_viewing_as_the_user(self):
        """«Entrar como» no enseña los datos de salud ni su pestaña."""
        self.client.force_login(type(self.user).objects.create_superuser("jefa", "jefa@example.com", "Clave-Segura-123"))
        session = self.client.session
        session[SESSION_KEY] = {"user_id": self.user.pk, "username": "eva", "started": timezone.now().isoformat(), "reason": "duda"}
        session.save()
        self.assertNotContains(self.client.get(reverse("player_statistics"), follow=True), reverse("performance"))
        response = self.client.get(reverse("performance"))
        self.assertEqual(response.status_code, 403)
        self.assertTemplateNotUsed(response, "performance_empty.html")

    def test_never_cached(self):
        """Las respuestas no se guardan en cachés."""
        self.assertEqual(self.page("performance")["Cache-Control"], "no-store, private")

    def test_account_without_team(self):
        """Una cuenta sin equipo entra desde la pantalla de espera y ve sus entrenamientos."""
        self.client.force_login(self.loner)
        self.assertContains(self.client.get(reverse("no_club")), reverse("performance"))
        self.record(user=self.loner, partner="Marta")
        self.assertContains(self.page("performance"), "Con Marta")


class MenuTests(WebCase):
    """El menú de inicio."""

    def test_without_recordings(self):
        """Sin nada grabado explica cómo empezar."""
        self.assertTemplateUsed(self.page("performance"), "performance_empty.html")

    def test_only_pending(self):
        """Con todo por identificar avisa y no compara."""
        self.record(kind=Recording.PENDING)
        menu = self.page("performance").context["menu"]
        self.assertEqual((menu["pending"], menu["versus"], menu["last"]), (1, None, None))

    def test_last_match_against_the_average_until_there_are_enough(self):
        """Con menos de tres de cada lado, el último frente a la media de los demás."""
        self.record(days_ago=1, pulse=150)
        self.record(days_ago=2, pulse=130)
        menu = self.page("performance").context["menu"]
        self.assertFalse(menu["ready"])
        self.assertEqual((menu["versus"]["own_name"], menu["versus"]["views"][0]["diff"]), ("Último partido", "+20"))

    def test_one_recording(self):
        """Con uno solo no hay media ni diferencias."""
        self.record()
        response = self.page("performance")
        self.assertFalse(response.context["menu"]["last"]["has_average"])
        self.assertEqual(response.context["menu"]["versus"]["other_name"], "")

    def test_competitive_against_friendly(self):
        """Con tres de cada lado compara competitivos con amistosos y entrenamientos."""
        self.ready()
        menu = self.page("performance").context["menu"]
        self.assertTrue(menu["ready"])
        view = menu["versus"]["views"][0]
        self.assertEqual((view["own"], view["other"], view["diff"]), ("150", "130", "+20"))
        self.assertEqual([(t["type"], t["count"]) for t in menu["types"]], [("competitive", 3), ("training", 3)])

    def test_without_pulse(self):
        """Sin pulso se ven el tiempo y las calorías."""
        self.record(pulse=None)
        versus = self.page("performance").context["menu"]["versus"]
        self.assertEqual(versus["views"], [])
        self.assertEqual(versus["foot"][0]["own"], "1 h 00")


class ComparisonTests(WebCase):
    """La comparativa completa."""

    def test_not_enough(self):
        """Dice cuántos faltan."""
        self.record()
        response = self.page("performance_comparison")
        self.assertFalse(response.context["data"]["ready"])
        self.assertContains(response, "Hacen falta 3 de cada lado")

    def test_figures(self):
        """Diferencias, curvas y puntos salen de los mismos partidos."""
        self.ready()
        data = self.page("performance_comparison").context["data"]
        self.assertEqual(data["findings"][0]["value"], "+20")
        self.assertEqual(data["table"][0]["diff"], "+20")
        self.assertEqual(len(data["charts"]["dots"]), 6)
        self.assertEqual(data["charts"]["means"], {"competitive": 150, "friendly": 130})

    def test_period(self):
        """«3 meses» deja fuera lo anterior; un periodo desconocido es todo."""
        self.ready()
        self.record(days_ago=200)
        counts = {p: self.page("performance_comparison", query=f"?periodo={p}").context["data"]["counts"]["friendly"]
                  for p in ("3m", "all", "nada")}
        self.assertEqual(counts, {"3m": 3, "all": 4, "nada": 4})


class RecordingsTests(WebCase):
    """La lista, la ficha y el borrado."""

    def test_filter_and_pending(self):
        """Cada tipo con su filtro."""
        match, pending = self.team_match(1), self.record(kind=Recording.PENDING)
        self.record()
        rows = {k: [r["id"] for r in self.page("performance_recordings", query=f"?tipo={k}").context["rows"]]
                for k in ("competitive", "pending", "nada")}
        self.assertEqual((rows["competitive"], rows["pending"], len(rows["nada"])), ([match.workout_id], [pending.workout_id], 3))

    def test_compare_two(self):
        """Por defecto el último de cada lado; si se piden dos, esos; con uno no hay comparación."""
        match, first, second = self.team_match(1), self.record(days_ago=2), self.record(days_ago=3)
        pair = self.page("performance_recordings").context["pair"]
        self.assertEqual((pair["first"]["id"], pair["second"]["id"]), (match.workout_id, first.workout_id))
        pair = self.page("performance_recordings", query=f"?c={first.workout_id}&c={second.workout_id}").context["pair"]
        self.assertEqual((pair["first"]["id"], pair["second"]["id"]), (first.workout_id, second.workout_id))
        self.assertIsNone(self.page("performance_recordings", query=f"?c={first.workout_id}").context["pair"])

    def test_list_queries_do_not_grow(self):
        """La lista hace las mismas consultas con dos partidos que con seis."""
        self.page("performance_recordings")  # la primera visita llena la sesión y las cachés
        totals = []
        for start in (1, 5):
            for n in range(start, start * 2 + 1):
                self.team_match(n)
            with CaptureQueriesContext(connection) as queries:
                self.page("performance_recordings")
            totals.append(len(queries))
        self.assertEqual(*totals)

    def test_detail_of_a_team_match(self):
        """La ficha trae el resultado, los sets estimados y la media de los demás."""
        match = self.match(days=-1)
        self.play(match, (6, 4), (6, 2))
        recording = self.record(kind=Recording.TEAM_MATCH, match=match)
        self.team_match(5, pulse=150)
        response = self.page("performance_recording", recording.workout_id)
        data = response.context["data"]
        self.assertEqual((data["score"], data["outcome"], data["estimated"], len(data["set_rows"])), ("2-0", "won", True, 2))
        self.assertEqual((data["figures"][2]["value"], data["figures"][2]["average"]), ("140", "150"))
        self.assertContains(response, "Ante Rival")

    def test_detail_without_pulse(self):
        """Sin pulso no se pinta la curva."""
        self.assertFalse(self.page("performance_recording", self.record(pulse=None).workout_id).context["data"]["has_curve"])

    def test_delete(self):
        """Borrar pide POST y evita que se vuelva a importar."""
        recording = self.record()
        url = reverse("performance_delete", args=[recording.workout_id])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertRedirects(self.client.post(url), reverse("performance_recordings"))
        self.assertFalse(Recording.objects.filter(pk=recording.pk).exists())
        self.assertTrue(DiscardedWorkout.objects.filter(user=self.user, workout_id=recording.workout_id).exists())


class IdentifyTests(WebCase):
    """«¿De qué partido es?»"""

    def setUp(self):
        """Una grabación de hoy por identificar y su dirección."""
        super().setUp()
        self.pending = self.record(days_ago=0, kind=Recording.PENDING)
        self.day = timezone.localtime(self.pending.started_at).date()
        self.url = reverse("performance_identify", args=[self.pending.workout_id])

    def today(self, **values):
        """Un enfrentamiento del día de la grabación."""
        return self.match(days=(self.day - timezone.localdate()).days, **values)

    def test_pending_goes_to_identify(self):
        """La ficha de una pendiente lleva a identificarla."""
        self.assertRedirects(self.client.get(reverse("performance_recording", args=[self.pending.workout_id])), self.url)

    def test_team_match(self):
        """Se elige el enfrentamiento del día y queda guardado."""
        match = self.today()
        self.assertEqual(self.client.get(self.url).context["options"], [match])
        self.client.post(self.url, {"match": match.public_id})
        self.pending.refresh_from_db()
        self.assertEqual((self.pending.kind, self.pending.match), (Recording.TEAM_MATCH, match))

    def test_not_called(self):
        """Un enfrentamiento en el que no estaba convocada ni sale ni se puede enviar."""
        match = self.today(called=False)
        self.assertEqual(self.client.get(self.url).context["options"], [])
        self.assertRedirects(self.client.post(self.url, {"match": match.public_id}), self.url)
        self.pending.refresh_from_db()
        self.assertEqual(self.pending.kind, Recording.PENDING)

    def test_already_taken(self):
        """Un enfrentamiento con grabación no admite otra."""
        match = self.today()
        self.record(kind=Recording.TEAM_MATCH, match=match)
        self.client.post(self.url, {"match": match.public_id})
        self.pending.refresh_from_db()
        self.assertEqual(self.pending.kind, Recording.PENDING)

    def test_training_goes_on_to_its_form(self):
        """«Entrenamiento» sigue en su formulario, que es donde se guarda."""
        response = self.client.post(self.url, {"match": "training"})
        self.assertRedirects(response, f"{reverse('performance_training')}?grabacion={self.pending.workout_id}")
        self.pending.refresh_from_db()
        self.assertEqual(self.pending.kind, Recording.PENDING)


class TrainingTests(WebCase):
    """Guardar un entrenamiento."""

    def save(self, recording, **data):
        """Envía el formulario."""
        return self.client.post(reverse("performance_training"), {"grabacion": recording.workout_id, **data})

    def test_save_and_edit(self):
        """Se guarda desde una pendiente y después se puede cambiar."""
        recording = self.record(kind=Recording.PENDING)
        self.assertRedirects(self.save(recording, own_1="6", rival_1="3", own_2="4", rival_2="6", partner="Marta", rival_a="Leo", rival_b="Dani"),
                             reverse("performance_recording", args=[recording.workout_id]))
        recording.refresh_from_db()
        self.assertEqual((recording.kind, recording.training_data),
                         (Recording.TRAINING, {"sets": [[6, 3], [4, 6]], "partner": "Marta", "rivals": ["Leo", "Dani"]}))
        response = self.page("performance_training", query=f"?grabacion={recording.workout_id}")
        self.assertTrue(response.context["editing"])
        self.assertContains(response, 'value="Marta"')
        self.save(recording)
        recording.refresh_from_db()
        self.assertIsNone(recording.friend_match)
        self.assertFalse(FriendMatch.objects.exists())

    def test_suggested_names(self):
        """Se sugieren los nombres de sus entrenamientos, el último primero, y su plantilla; ni repetidos, ni ella, ni otros equipos."""
        Player.objects.create(club=self.club, name="Ex", last_name="Jugadora", in_team=False)
        self.record(days_ago=9, partner="luz mora", rivals=["Leo", "Eva Sanz"])
        self.record(days_ago=3, partner="Marta", rivals=["Dani", "leo"])
        self.record(kind=Recording.PENDING)
        self.assertEqual(self.page("performance_training").context["names"], ["Marta", "Dani", "leo", "Luz Mora", "Ana Ruiz"])

    def test_set_errors(self):
        """Un set a medias, con letras, imposible o de más se avisa y no se guarda."""
        recording = self.record(kind=Recording.PENDING)
        cases = (({"own_1": "6"}, "Set 1: falta el resultado."), ({"own_1": "a", "rival_1": "3"}, "con números"),
                 ({"own_1": "-1", "rival_1": "3"}, "con números"), ({"own_1": "6", "rival_1": "5"}, "Set 1: 6-5 no es un resultado válido"),
                 ({"own_2": "6", "rival_2": "3"}, "Set 1: falta el resultado."),
                 ({"own_1": "6", "rival_1": "1", "own_2": "6", "rival_2": "1", "own_3": "6", "rival_3": "1"}, "Set 3: no se juega"))
        for data, text in cases:
            self.assertContains(self.save(recording, **data), text)
        recording.refresh_from_db()
        self.assertEqual(recording.kind, Recording.PENDING)

    def test_figures_against_the_average(self):
        """La ficha de la derecha compara lo que grabó el reloj con la media de los demás amistosos y entrenamientos."""
        pending = self.record(kind=Recording.PENDING, pulse=150)
        self.assertFalse(self.page("performance_training").context["has_average"])
        self.record(days_ago=4, pulse=130)
        context = self.page("performance_training").context
        self.assertEqual(context["figures"][str(pending.workout_id)][2]["diff"], "+20")
        self.assertTrue(context["has_average"])

    def test_nothing_chosen_or_pending(self):
        """Sin grabación no se guarda nada, y sin pendientes se explica."""
        self.assertContains(self.page("performance_training"), "No hay nada por identificar")
        self.record(kind=Recording.PENDING)
        self.assertContains(self.client.post(reverse("performance_training"), {}), "Elige lo que grabó tu reloj.")


class OptionsTests(WebCase):
    """Permisos, pulso máximo y borrado."""

    def prefs(self):
        """Los ajustes guardados."""
        return PerformanceSettings.objects.get(user=self.user)

    def test_toggles(self):
        """Cada interruptor se guarda solo; uno desconocido se rechaza."""
        url = reverse("performance_save_option")
        response = self.client.post(url, {"option": "save_pulse"}, headers={"X-Requested-With": "XMLHttpRequest"})
        self.assertEqual(response.json(), {"message": "Guardado"})
        self.assertFalse(self.prefs().save_pulse)
        self.assertRedirects(self.client.post(url, {"option": "save_pulse", "on": "1"}), reverse("performance_options"))
        self.assertTrue(self.prefs().save_pulse)
        self.client.post(url, {"option": "consent"})
        self.assertIsNone(self.prefs().consent_at)
        self.assertEqual(self.client.post(url, {"option": "user"}).status_code, 400)

    def test_max_pulse(self):
        """Cambiarlo recalcula el esfuerzo; fuera de rango no se guarda."""
        recording = self.record(pulse=140)
        url = reverse("performance_max_pulse")
        self.client.post(url, {"max_pulse": "150"})
        recording.refresh_from_db()
        self.assertEqual((self.prefs().max_pulse, recording.zones), (150, {"low": 0, "mid": 0, "high": 3600}))
        self.client.post(url, {"max_pulse": "300"})
        self.assertEqual(self.prefs().max_pulse, 150)
        self.client.post(url, {"max_pulse": ""})
        self.assertIsNone(self.prefs().max_pulse)

    def test_clear(self):
        """Solo el pulso conserva los partidos; todo no deja nada; otra cosa se rechaza."""
        self.record()
        url = reverse("performance_clear")
        self.assertEqual(self.client.post(url, {"what": "x"}).status_code, 400)
        self.client.post(url, {"what": "pulse"})
        self.assertEqual(list(Recording.objects.values_list("pulse_avg", "calories_active")), [(None, 500)])
        self.assertFalse(PulseCurve.objects.exists())
        self.assertRedirects(self.client.post(url, {"what": "all"}), reverse("performance"))
        self.assertFalse(Recording.objects.exists())


class DemoCommandTests(WebCase):
    """Datos inventados para probar en local."""

    def test_refuses_in_production(self):
        """Sin DEBUG no hace nada."""
        with self.assertRaises(CommandError):
            call_command("demo_performance", "eva")
        self.assertFalse(Recording.objects.exists())

    @override_settings(DEBUG=True)
    def test_creates_and_removes_only_its_own(self):
        """Crea bastante para comparar y, al borrar, respeta las grabaciones de verdad."""
        real = self.record(days_ago=300)
        call_command("demo_performance", "eva", verbosity=0)
        found = Recording.objects.filter(user=self.user)
        self.assertGreater(found.count(), 12)
        self.assertTrue(self.page("performance").context["menu"]["ready"])
        call_command("demo_performance", "eva", "--borrar", verbosity=0)
        self.assertEqual(list(found.all()), [real])


class CurveTests(WebCase):
    """Curvas repartidas en tramos iguales."""

    def test_resample(self):
        """Un hueco se rellena con lo de al lado y sin lecturas no hay curva."""
        self.assertEqual(calc.resample([100, None, 140], 10, 30, bins=3)[::2], [100, 140])
        self.assertIsNone(calc.resample([None, None], 10, 20))

    def test_average(self):
        """Media punto a punto de las que hay."""
        self.assertEqual(calc.average_curve([[100, 120], None, [140, 160]]), [120, 140])
        self.assertIsNone(calc.average_curve([None]))
