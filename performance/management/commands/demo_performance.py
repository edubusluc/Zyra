"""Comando ``demo_performance``: partidos de reloj inventados para ver Rendimiento en una copia local, sin tener reloj."""
import datetime
import math
import random
import uuid

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from friends.models import FriendMatch
from friends.services import is_private
from match.models import Match
from performance import calc, matches, services, switch
from performance.models import PerformanceSettings, PulseCurve, Recording

# Marca de lo inventado, para poder borrarlo sin tocar lo de verdad.
DEMO = "demo"
EVERY = 10
MAX_PULSE = 188
COMPETITIVE, FRIENDLY = 9, 3
RIVALS = ("Club Ribera", "Atlético Sierra", "Pádel Centro", "Real Sur", "Pádel Norte", "La Nave")
TRAININGS = (([[6, 3], [6, 4]], "Marta Gil", ["Leo Ruiz", "Dani Mora"]), ([[4, 6], [6, 3], [3, 6]], "Pablo Vidal", []), ([], "Marta Gil", []))


def curve(rng, minutes, base):
    """Pulso inventado: calienta diez minutos y después sube y baja con los puntos y los descansos."""
    points, phase = [], rng.random() * 6
    for i in range(minutes * 60 // EVERY):
        minute = i * EVERY / 60
        warm = 1 - math.exp(-minute / 5)
        wave = 12 * math.sin(minute / 3.1 + phase) + 8 * math.sin(minute / 1.3 + 2 * phase)
        rest = -16 if minute % 31 > 29 else 0
        points.append(round(92 + (base - 92) * warm + warm * (wave + rest) + rng.uniform(-4, 4)))
    return points


class Command(BaseCommand):
    """Crea (o borra con ``--borrar``) grabaciones inventadas de una cuenta. Solo con DEBUG: nunca en producción."""
    help = "Inventa partidos de reloj para una cuenta y enciende Rendimiento. Solo en local (DEBUG)."

    def add_arguments(self, parser):
        """Usuario y ``--borrar``."""
        parser.add_argument("usuario", help="nombre de usuario de la cuenta")
        parser.add_argument("--borrar", action="store_true", help="quita los partidos inventados")

    @transaction.atomic
    def handle(self, *args, usuario, borrar, **options):
        """Borra los inventados que hubiera y, si no se pidió solo eso, crea otros."""
        if not settings.DEBUG:
            raise CommandError("Solo se puede usar en local, con DEBUG activado.")
        user = get_user_model().objects.filter(username=usuario).first()
        if user is None:
            raise CommandError(f"No existe el usuario «{usuario}».")
        made_up = Recording.objects.filter(user=user, app_version=DEMO)
        # Con Amigos encendido los partidos se conservan al borrar su grabación: los inventados se quitan aparte para que no se repitan.
        trainings = [r.friend_match for r in made_up.select_related("friend_match") if r.friend_match and is_private(r.friend_match, user)]
        count = services.delete_recordings(made_up)
        FriendMatch.objects.filter(pk__in=[m.pk for m in trainings]).delete()
        if borrar:
            self.stdout.write(f"Partidos inventados borrados: {count}.")
            return
        switch.set_enabled(True)
        prefs, _created = PerformanceSettings.objects.get_or_create(user=user)
        prefs.consent_at, prefs.max_pulse = prefs.consent_at or timezone.now(), prefs.max_pulse or MAX_PULSE
        prefs.save()
        rng = random.Random(usuario)
        made = self._team_matches(user, prefs, rng) + self._trainings(user, prefs, rng)
        self.stdout.write(f"Rendimiento encendido y {made} partidos inventados para «{usuario}». Ábrelo en /rendimiento/.")

    def _team_matches(self, user, prefs, rng):
        """
        Los últimos enfrentamientos en los que estuvo convocado; si no llegan, otros sin enlazar (salen sin resultado). Uno se queda
        por identificar.
        """
        own = set(matches.sheets_of(user).values_list("pk", flat=True))
        taken = Recording.objects.filter(user=user, match__isnull=False).values("match_id")
        played = list(Match.objects.filter(match__players__in=own, start_date__lt=timezone.localdate()).exclude(pk__in=taken)
                      .select_related("club", "local", "visiting").order_by("-start_date").distinct())
        called = matches.called_matches(played, own)
        played = [m for m in played if m.id in called]
        made = 0
        for friendly, wanted in ((False, COMPETITIVE), (True, FRIENDLY)):
            real = [m for m in played if m.is_friendly == friendly][:wanted]
            for n in range(wanted):
                match = real[n] if n < len(real) else None
                day = match.start_date if match else timezone.localdate() - datetime.timedelta(days=3 + n * 9 + 4 * friendly)
                recording = self._record(user, prefs, rng, day, rng.randint(76, 98), rng.uniform(143, 152) - 18 * friendly)
                recording.kind = Recording.TEAM_MATCH
                if match:
                    recording.match = match
                    recording.copy_match(match)
                else:
                    recording.match_date, recording.match_rival, recording.match_friendly = day, RIVALS[n % len(RIVALS)], friendly
                self._save(recording, matches.results(user, [recording])[None]["sets"], rng)
                made += 1
        return made

    def _trainings(self, user, prefs, rng):
        """Tres entrenamientos y dos grabaciones por identificar."""
        today = timezone.localdate()
        for n, (sets, partner, rivals) in enumerate(TRAININGS):
            recording = self._record(user, prefs, rng, today - datetime.timedelta(days=5 + 11 * n), rng.randint(58, 82), rng.uniform(121, 130))
            recording.kind = Recording.TRAINING
            services.complete_training(recording, sets=sets, partner=partner, rivals=rivals)
            self._save(recording, sets, rng)
        for days in (1, 2):
            recording = self._record(user, prefs, rng, today - datetime.timedelta(days=days), rng.randint(58, 82), rng.uniform(121, 134))
            recording.source, recording.pending_since = Recording.APPLE, timezone.now()
            self._save(recording, [], rng)
        return len(TRAININGS) + 2

    @staticmethod
    def _record(user, prefs, rng, day, minutes, base):
        """Una grabación sin guardar, con su curva en ``demo_curve``."""
        start = timezone.make_aware(datetime.datetime.combine(day, datetime.time(rng.choice((10, 11, 19, 20)), rng.randrange(0, 60))))
        if start > timezone.now() - datetime.timedelta(minutes=minutes):
            start = timezone.now() - datetime.timedelta(minutes=minutes)
        points = curve(rng, minutes, base)
        active = round(minutes * (base - 60) * rng.uniform(.075, .083))
        recording = Recording(
            user=user, workout_id=uuid.uuid4(), source=Recording.ZYRA, started_at=start, ended_at=start + datetime.timedelta(minutes=minutes),
            paused_seconds=rng.choice((0, 0, 120)), calories_active=active, calories_total=active + round(minutes * 1.4),
            pulse_avg=round(sum(points) / len(points)), pulse_max=max(points), pulse_min=min(points), app_version=DEMO, watch_model=DEMO)
        recording.demo_curve = PulseCurve(every_seconds=EVERY, points=points)
        services.summarize(recording, recording.demo_curve, prefs.max_pulse)
        return recording

    @staticmethod
    def _save(recording, sets, rng):
        """Guarda la grabación y su curva; la mitad de las que tienen resultado llevan los sets marcados en el reloj."""
        if sets and rng.random() < .5:
            _origin, recording.set_marks = calc.split_sets(recording.elapsed_seconds, sets, [], [])
        recording.save()
        recording.demo_curve.recording = recording
        recording.demo_curve.save()
