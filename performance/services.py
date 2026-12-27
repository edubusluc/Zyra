"""Escrituras de Rendimiento: guardar una grabación, decir qué es, retirar el permiso y borrar."""
import datetime

from django.db import IntegrityError, transaction
from django.utils import timezone

from friends import switch as friends_switch
from friends.models import FriendMatch
from friends.services import is_private, same_written, save_match

from . import calc
from .matches import linkable_match
from .models import DiscardedWorkout, PerformanceSettings, PulseCurve, Recording

# Días que espera una grabación sin asignar antes de borrarse.
PENDING_DAYS = 30

# Motivos por los que una grabación enviada con enfrentamiento se queda pendiente.
NOT_AVAILABLE, TAKEN = "not_available", "taken"


class ConsentRequired(Exception):
    """La cuenta no ha dado permiso para guardar datos del reloj."""


class Discarded(Exception):
    """La persona borró ese ejercicio en Zyra: no se vuelve a importar solo."""


class MatchUnavailable(Exception):
    """El enfrentamiento no existe o la persona no está convocada."""


class SharedMatch(Exception):
    """El partido del entrenamiento lo comparten más cuentas: se cambia en Amigos."""


class MatchTaken(Exception):
    """Ya hay otra grabación de la persona en ese enfrentamiento o partido (``recording``)."""

    def __init__(self, recording):
        """Guarda la grabación que lo ocupa."""
        super().__init__(str(recording.workout_id))
        self.recording = recording


def settings_for(user):
    """Ajustes de la cuenta (sin guardar, con los valores por defecto, si aún no tiene)."""
    return PerformanceSettings.objects.filter(user=user).first() or PerformanceSettings(user=user)


def _curve_of(recording):
    """Curva guardada de la grabación, o None."""
    return PulseCurve.objects.filter(recording=recording).first()


def summarize(recording, curve, max_pulse):
    """Rellena en la grabación las zonas y los tramos que salen de su curva (sin guardarla)."""
    recording.zones = calc.zones(curve.points, curve.every_seconds, max_pulse) if curve else None
    recording.zones_max_pulse = max_pulse if recording.zones else None
    recording.thirds = calc.thirds(curve.points, curve.every_seconds, recording.elapsed_seconds) if curve else None


def _make_pending(recording):
    """Deja la grabación sin asignar y empieza a contar su plazo."""
    recording.clear_match()
    recording.kind, recording.pending_since = Recording.PENDING, timezone.now()


def make_training(recording):
    """La grabación es un entrenamiento (sin guardarla)."""
    recording.clear_match()
    recording.kind, recording.pending_since = Recording.TRAINING, None


def link_match(recording, public_id, replace=False):
    """
    Une la grabación al enfrentamiento (sin guardarla). Lanza ``MatchUnavailable`` o ``MatchTaken``; con ``replace``, la que lo
    ocupaba pasa a pendiente.
    """
    match = linkable_match(recording.user, public_id)
    if match is None:
        raise MatchUnavailable
    other = Recording.objects.filter(user=recording.user, match=match).exclude(pk=recording.pk).first()
    if other:
        if not replace:
            raise MatchTaken(other)
        _make_pending(other)
        other.save()
    recording.match = match
    recording.copy_match(match)
    recording.kind, recording.pending_since = Recording.TEAM_MATCH, None
    # Lo que se escribió como entrenamiento deja de valer: el resultado es el del enfrentamiento.
    if recording.friend_match:
        _delete_match(recording.friend_match, recording.user)
        recording.friend_match = None


class SameMatch(Exception):
    """Lo que se escribe parece un partido que la persona ya tiene en Amigos (``match``)."""

    def __init__(self, match):
        """Guarda el partido."""
        super().__init__(match.public_id)
        self.match = match


def complete_training(recording, confirm=False, **changes):
    """
    Cambia ``sets``, ``partner`` o ``rivals`` de un entrenamiento (lo que no llega se queda igual). Se guardan en su partido, no en la
    grabación, que solo apunta a él (sin guardarla). Lanza ``SharedMatch`` si en el partido hay más cuentas y, con Amigos encendido,
    ``SameMatch`` si ya tiene allí otro que parece el mismo, salvo con ``confirm``.
    """
    match = recording.friend_match
    if match and match.seen_by(recording.user) is None:
        match = None  # se quitó de ese partido: lo que escriba ahora es uno nuevo
    if match and not is_private(match, recording.user):
        raise SharedMatch
    day = match.played_on if match else timezone.localtime(recording.started_at).date()
    written = {**recording.training_data, **changes}
    changed = match is None or any(written[name] != recording.training_data[name] for name in ("partner", "rivals"))
    if changed and not confirm and friends_switch.is_enabled() and any(written.values()):
        same = same_written(recording.user, day, **written, exclude=match.pk if match else None)
        if same:
            raise SameMatch(same)
    recording.friend_match = save_match(recording.user, day, match=match, **written)


def link_same(recording, public_id):
    """La grabación es de ese partido de Amigos, que ya existía: se une a él y desaparece el que solo era un apunte propio."""
    old = recording.friend_match
    link_friend_match(recording, public_id)
    recording.save()
    if old and old != recording.friend_match and is_private(old, recording.user):
        old.delete()


def link_friend_match(recording, public_id, replace=False):
    """
    Une un entrenamiento al partido de Amigos ``public_id``, que la persona ha tenido que aceptar (sin guardar la grabación); con None
    lo separa. Lanza ``MatchUnavailable`` o ``MatchTaken``; con ``replace``, la otra grabación se queda sin partido. El partido no se
    entera: nadie más sabe que se grabó.
    """
    match = FriendMatch.objects.filter(public_id=public_id).first() if public_id else None
    if public_id and (match is None or match.seen_by(recording.user) is None):
        raise MatchUnavailable
    other = Recording.objects.filter(user=recording.user, friend_match=match).exclude(pk=recording.pk).first() if match else None
    if other:
        if not replace:
            raise MatchTaken(other)
        Recording.objects.filter(pk=other.pk).update(friend_match=None)
    recording.friend_match = match


def _delete_match(match, user):
    """
    Borra el partido de una grabación si solo existía como apunte de ella. Con Amigos encendido se conserva: la persona lo tiene en su
    lista y lo borra allí. Uno compartido no se borra nunca desde aquí.
    """
    if not friends_switch.is_enabled() and is_private(match, user):
        match.delete()


def store(user, workout_id, data, restore=False):
    """
    Guarda una grabación enviada por el iPhone: ``(grabación, creada, problema)``. Repetir el envío actualiza los datos del reloj y
    respeta lo que la persona ya decidió (qué es, los sets ajustados, el pulso borrado). Si el enfrentamiento no se le puede unir,
    no se pierde: queda pendiente y ``problema`` dice por qué (``not_available`` o ``taken``).
    """
    try:
        return _store(user, workout_id, data, restore)
    except IntegrityError:
        # Dos envíos a la vez del mismo ejercicio o enfrentamiento: el segundo intento ya ve lo que guardó el otro.
        return _store(user, workout_id, data, restore)


def _check_discarded(user, workout_id, data, prefs, restore):
    """Lanza ``Discarded`` si la persona ya borró esa grabación; con ``restore`` la recupera."""
    discarded = DiscardedWorkout.objects.filter(user=user, workout_id=workout_id)
    if not restore and (discarded.exists() or (prefs.import_since and data["ended_at"] <= prefs.import_since)):
        raise Discarded
    discarded.delete()


@transaction.atomic
def _store(user, workout_id, data, restore):
    """Un intento de ``store``, en una transacción."""
    prefs = settings_for(user)
    if prefs.consent_at is None:
        raise ConsentRequired
    recording = Recording.objects.select_for_update().filter(user=user, workout_id=workout_id).first()
    created = recording is None
    if created:
        _check_discarded(user, workout_id, data, prefs, restore)
        recording = Recording(user=user, workout_id=workout_id, pending_since=timezone.now())
    for name in ("source", "started_at", "ended_at", "paused_seconds", "calories_active", "calories_total", "set_marks",
                 "watch_model", "app_version"):
        setattr(recording, name, data[name])
    problem = _classify(recording, data) if recording.kind == Recording.PENDING else None
    pulse = None if recording.pulse_removed or not prefs.save_pulse else data["pulse"]
    if pulse:
        recording.pulse_avg, recording.pulse_max, recording.pulse_min = pulse["avg"], pulse["max"], pulse["min"]
        curve = PulseCurve(every_seconds=pulse["every_seconds"], points=pulse["curve"])
    else:
        curve = None if created else _curve_of(recording)
    summarize(recording, curve, prefs.max_pulse)
    recording.save()
    if pulse:
        PulseCurve.objects.update_or_create(
            recording=recording, defaults={"every_seconds": curve.every_seconds, "points": curve.points})
    return recording, created, problem


def _classify(recording, data):
    """Aplica el tipo que envía el reloj a una grabación pendiente; devuelve el problema con el enfrentamiento, si lo hay."""
    if data["kind"] == Recording.TRAINING:
        make_training(recording)
    elif data["kind"] == Recording.TEAM_MATCH:
        try:
            link_match(recording, data["match"])
        except MatchUnavailable:
            return NOT_AVAILABLE
        except MatchTaken:
            return TAKEN
    return None


@transaction.atomic
def delete_recordings(found):
    """
    Borra las grabaciones de la consulta y devuelve cuántas. Su partido se conserva si Amigos está encendido; si no, se borra con ellas
    (``_delete_match``).
    """
    rows = list(found.select_related("user", "friend_match"))
    Recording.objects.filter(pk__in=[r.pk for r in rows]).delete()
    for r in rows:
        if r.friend_match:
            _delete_match(r.friend_match, r.user)
    return len(rows)


@transaction.atomic
def discard(recording):
    """Borra una grabación y recuerda su identificador para que el iPhone no la vuelva a enviar."""
    DiscardedWorkout.objects.get_or_create(user=recording.user, workout_id=recording.workout_id)
    delete_recordings(Recording.objects.filter(pk=recording.pk))


@transaction.atomic
def delete_all(user):
    """
    Borra todas las grabaciones de la cuenta y su pulso máximo. No quedan identificadores: basta la fecha, para que los ejercicios
    anteriores no se importen otra vez. El permiso no cambia.
    """
    count = delete_recordings(Recording.objects.filter(user=user))
    DiscardedWorkout.objects.filter(user=user).delete()
    PerformanceSettings.objects.update_or_create(user=user, defaults={"import_since": timezone.now(), "max_pulse": None})
    return count


@transaction.atomic
def delete_pulse(user):
    """Borra el pulso de todas las grabaciones y conserva el resto; un reenvío del iPhone no lo devuelve."""
    PulseCurve.objects.filter(recording__user=user).delete()
    return Recording.objects.filter(user=user).update(
        pulse_avg=None, pulse_max=None, pulse_min=None, zones=None, zones_max_pulse=None, thirds=None, pulse_removed=True)


@transaction.atomic
def update_settings(user, consent=None, max_pulse=..., auto_import=None, save_pulse=None):
    """
    Cambia los ajustes recibidos. Al cambiar el pulso máximo se recalculan las zonas de todas las grabaciones, para que la
    comparativa use la misma escala. Retirar el permiso o dejar de guardar el pulso no borra nada: eso se pide aparte.
    """
    prefs, _created = PerformanceSettings.objects.select_for_update().get_or_create(user=user)
    if consent is not None:
        prefs.consent_at = (prefs.consent_at or timezone.now()) if consent else None
    if save_pulse is not None:
        prefs.save_pulse = save_pulse
    if auto_import is not None:
        prefs.auto_import = auto_import
    if max_pulse is not ... and max_pulse != prefs.max_pulse:
        prefs.max_pulse = max_pulse
        curves = PulseCurve.objects.filter(recording__user=user).select_related("recording")
        changed = []
        for curve in curves.iterator(chunk_size=100):
            summarize(curve.recording, curve, max_pulse)
            changed.append(curve.recording)
        Recording.objects.bulk_update(changed, ["zones", "zones_max_pulse", "thirds"], batch_size=100)
    prefs.save()
    return prefs


def purge_pending(days=PENDING_DAYS):
    """Borra las grabaciones que llevan más de ``days`` días sin asignar; devuelve cuántas."""
    limit = timezone.now() - datetime.timedelta(days=days)
    count = 0
    for recording in Recording.objects.filter(kind=Recording.PENDING, pending_since__lt=limit).select_related("user"):
        discard(recording)
        count += 1
    return count


def export(user):
    """Lo que Rendimiento guarda de la cuenta, para «Descargar mis datos»."""
    prefs = settings_for(user)
    return {
        "settings": {"consent_at": prefs.consent_at.isoformat() if prefs.consent_at else None, "max_pulse": prefs.max_pulse,
                     "save_pulse": prefs.save_pulse, "auto_import": prefs.auto_import},
        "recordings": [_export_recording(r) for r in Recording.objects.filter(user=user)
                       .select_related("user", "curve", "friend_match", "match__club", "match__local", "match__visiting")
                       .prefetch_related("friend_match__players").order_by("started_at")],
        "discarded_workouts": [str(i) for i in DiscardedWorkout.objects.filter(user=user).values_list("workout_id", flat=True)],
    }


def _export_recording(r):
    """Una grabación completa, con su curva de pulso."""
    curve = getattr(r, "curve", None)
    return {
        "id": str(r.workout_id), "source": r.source, "type": r.category,
        "match": {"date": r.match_date.isoformat(), "rival": r.match_rival} if r.match_date else None,
        "started_at": r.started_at.isoformat(), "ended_at": r.ended_at.isoformat(), "paused_seconds": r.paused_seconds,
        "calories_active": r.calories_active, "calories_total": r.calories_total,
        "pulse": {"avg": r.pulse_avg, "max": r.pulse_max, "min": r.pulse_min,
                  "every_seconds": curve.every_seconds if curve else None, "curve": curve.points if curve else None},
        "zones": r.zones, "zones_max_pulse": r.zones_max_pulse, "set_marks": r.set_marks, "set_adjusted": r.set_adjusted,
        "training": r.training_data,
        "watch_model": r.watch_model, "app_version": r.app_version,
    }
