"""
Modelos de Rendimiento: lo que graba el reloj de cada persona.

Son datos de salud. Pertenecen a la cuenta (no al club), solo los ve su dueño y la consola SQL del back-office no puede leer
estas tablas (``backoffice.sql.HIDDEN_TABLES``). El enfrentamiento es un enlace opcional.
"""
from django.conf import settings
from django.db import models
from django.db.models.signals import pre_delete
from django.dispatch import receiver
from django.utils.translation import gettext_lazy as _

from friends.models import FriendMatch
from match.models import Match


class PerformanceSettings(models.Model):
    """Permiso y ajustes de Rendimiento de una cuenta. Sin fila, la cuenta no ha dado permiso."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="performance_settings")
    # Permiso expreso para guardar los datos del reloj, aparte del de Apple. Vacío: no lo ha dado o lo ha retirado.
    consent_at = models.DateTimeField(null=True, blank=True)
    # Pulso máximo de la persona, para las zonas de esfuerzo. Nunca se guarda la edad ni la fecha de nacimiento.
    max_pulse = models.PositiveSmallIntegerField(null=True, blank=True)
    # Apagado: de lo que se envíe se guardan el tiempo y las calorías, sin el pulso.
    save_pulse = models.BooleanField(default=True)
    auto_import = models.BooleanField(default=True)
    # «Borrarlo todo»: los ejercicios terminados antes de este momento no se vuelven a importar solos.
    import_since = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        """Cuenta a la que pertenecen."""
        return f"Rendimiento de {self.user}"


class Recording(models.Model):
    """
    Un ejercicio del reloj (grabado con Zyra o con la app de Apple). ``workout_id`` es su identificador en Salud: repetir el
    envío actualiza la misma fila. Si es de un enfrentamiento, el tipo (amistoso o competitivo) se lee siempre de él; la copia
    (``match_date``, ``match_rival``, ``match_friendly``) se usa solo si el enfrentamiento se borra.
    """
    ZYRA, APPLE = "zyra", "apple"
    SOURCES = [(ZYRA, "Zyra"), (APPLE, "Apple")]
    PENDING, TRAINING, TEAM_MATCH = "pending", "training", "team_match"
    NO_TRAINING_DATA = {"sets": [], "partner": "", "rivals": []}
    KINDS = [(PENDING, _("Pendiente")), (TRAINING, _("Entrenamiento")), (TEAM_MATCH, _("Enfrentamiento"))]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="recordings")
    workout_id = models.UUIDField()
    source = models.CharField(max_length=10, choices=SOURCES)
    kind = models.CharField(max_length=12, choices=KINDS, default=PENDING)
    # Desde cuándo espera a que la persona diga qué es; a los 30 días se borra (``purge_pending_recordings``).
    pending_since = models.DateTimeField(null=True, blank=True)
    match = models.ForeignKey(Match, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    match_date = models.DateField(null=True, blank=True)
    match_rival = models.CharField(max_length=100, blank=True, default="")
    match_friendly = models.BooleanField(null=True, blank=True)

    started_at = models.DateTimeField()
    ended_at = models.DateTimeField()
    paused_seconds = models.PositiveIntegerField(default=0)
    calories_active = models.FloatField(null=True, blank=True)
    calories_total = models.FloatField(null=True, blank=True)
    pulse_avg = models.PositiveSmallIntegerField(null=True, blank=True)
    pulse_max = models.PositiveSmallIntegerField(null=True, blank=True)
    pulse_min = models.PositiveSmallIntegerField(null=True, blank=True)
    # La persona borró su pulso: un reenvío del iPhone no lo devuelve.
    pulse_removed = models.BooleanField(default=False)
    # Calculados de la curva al guardarla, para no leer todas las curvas en la comparativa. ``zones``: segundos en cada zona con
    # el pulso máximo ``zones_max_pulse``; ``thirds``: pulso medio de inicio, mitad y final.
    zones = models.JSONField(null=True, blank=True)
    zones_max_pulse = models.PositiveSmallIntegerField(null=True, blank=True)
    thirds = models.JSONField(null=True, blank=True)

    # Segundo en el que empieza cada set: los marcados en el reloj y los que la persona ajustó después (mandan estos).
    set_marks = models.JSONField(default=list, blank=True)
    set_adjusted = models.JSONField(default=list, blank=True)
    # Con quién y cómo quedó un entrenamiento (opcional). El enlace va solo en este sentido: el partido no sabe si alguien lo grabó.
    friend_match = models.ForeignKey(FriendMatch, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")

    watch_model = models.CharField(max_length=60, blank=True, default="")
    app_version = models.CharField(max_length=32, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "workout_id"], name="unique_recording_workout"),
            models.UniqueConstraint(fields=["user", "match"], condition=models.Q(match__isnull=False),
                                    name="unique_recording_user_match"),
            models.UniqueConstraint(fields=["user", "friend_match"], condition=models.Q(friend_match__isnull=False),
                                    name="unique_recording_user_friend"),
        ]
        indexes = [models.Index(fields=["user", "-started_at"], name="recording_user_start_idx")]

    @property
    def elapsed_seconds(self):
        """Segundos de principio a fin, con las pausas."""
        return int((self.ended_at - self.started_at).total_seconds())

    @property
    def play_seconds(self):
        """Segundos grabados sin las pausas."""
        return max(0, self.elapsed_seconds - self.paused_seconds)

    @property
    def category(self):
        """``pending``, ``training``, ``friendly`` o ``competitive``."""
        if self.kind != self.TEAM_MATCH:
            return self.kind
        friendly = self.match.is_friendly if self.match else self.match_friendly
        return "friendly" if friendly else "competitive"

    @property
    def training_data(self):
        """Resultado y nombres de un entrenamiento, desde su dueño: ``{"sets", "partner", "rivals"}`` (vacíos si no los hay)."""
        return (self.friend_match.seen_by(self.user) if self.friend_match else None) or self.NO_TRAINING_DATA

    def copy_match(self, match):
        """Guarda la copia de la fecha, el rival y el tipo del enfrentamiento."""
        self.match_date, self.match_rival, self.match_friendly = match.start_date, match.rival_label[:100], match.is_friendly

    def clear_match(self):
        """Quita el enfrentamiento y su copia."""
        self.match, self.match_date, self.match_rival, self.match_friendly = None, None, "", None

    def __str__(self):
        """Fecha y tipo, sin datos de salud."""
        return f"{self.started_at:%Y-%m-%d} · {self.kind}"


class PulseCurve(models.Model):
    """Curva del pulso de una grabación: un valor cada ``every_seconds`` desde el inicio (``None`` si no hubo lectura)."""
    recording = models.OneToOneField(Recording, on_delete=models.CASCADE, related_name="curve")
    every_seconds = models.PositiveSmallIntegerField()
    points = models.JSONField()

    def __str__(self):
        """Grabación a la que pertenece."""
        return f"Pulso de {self.recording}"


class DiscardedWorkout(models.Model):
    """Ejercicio que la persona borró o que caducó sin asignar: se recuerda solo su identificador, para no volver a importarlo."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="discarded_workouts")
    workout_id = models.UUIDField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "workout_id"], name="unique_discarded_workout")]

    def __str__(self):
        """Identificador del ejercicio."""
        return str(self.workout_id)


@receiver(pre_delete, sender=Match)
def keep_match_copy(sender, instance, **kwargs):
    """Antes de borrar un enfrentamiento actualiza la copia de sus grabaciones (el enlace pasará a NULL)."""
    Recording.objects.filter(match=instance).update(
        match_date=instance.start_date, match_rival=instance.rival_label[:100], match_friendly=instance.is_friendly)
