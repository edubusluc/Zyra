"""
Rendimiento dentro de Amigos: qué grabaciones propias se pueden unir a un partido con amigos y unirlas al apuntarlo o aceptarlo.

Amigos no conoce esta app: avisa con ``friends.signals.match_answered`` y pinta «Tu reloj» con las etiquetas de ``performance_watch``.
Aquí solo se miran grabaciones de la propia cuenta, y al partido no se copia nada de ellas.
"""
import datetime
from uuid import UUID

from django.db import transaction
from django.dispatch import receiver
from django.utils import timezone

from friends.signals import match_answered, match_replaced

from . import queries, services, switch
from .models import Recording


def linkable(user, day=None):
    """Grabaciones de la cuenta que aún no son de ningún partido: las del día ``day`` o, sin día, las de los últimos 30."""
    found = queries.recordings(user).filter(kind__in=(Recording.PENDING, Recording.TRAINING), friend_match=None)
    if day:
        return found.filter(started_at__date=day)
    return found.filter(started_at__gte=timezone.now() - datetime.timedelta(days=services.PENDING_DAYS))


def link(user, workout_id, match):
    """Une al partido la grabación ``workout_id`` si es de la cuenta, está libre y es de ese día. Devuelve si lo ha hecho."""
    try:
        recording = linkable(user, match.played_on).filter(workout_id=UUID(workout_id)).first()
    except ValueError:
        return False
    if recording is None:
        return False
    try:
        with transaction.atomic():
            services.make_training(recording)
            services.link_friend_match(recording, match.public_id)
            recording.save()
    except (services.MatchTaken, services.MatchUnavailable):
        return False
    return True


@receiver(match_answered)
def link_answered(sender, user, match, data, **kwargs):
    """Al apuntar o aceptar un partido en la web, le une la grabación elegida en el formulario (``recording``), si la hay."""
    if data.get("recording") and switch.is_enabled():
        link(user, data["recording"], match)


@receiver(match_replaced)
def move_recording(sender, user, old, new, **kwargs):
    """Si la persona dice que dos partidos son el mismo, su grabación pasa al que se queda (aunque Rendimiento esté apagado)."""
    if not Recording.objects.filter(user=user, friend_match=new).exists():
        Recording.objects.filter(user=user, friend_match=old).update(friend_match=new)
