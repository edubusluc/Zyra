"""Avisos de Amigos: se guardan para la lista de Zyra y salen como notificación del iPhone. Nunca por correo."""
import datetime

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone
from django.utils.translation import gettext as _

from .models import Block, Follow, Notice

KEEP_DAYS = 90
# Un mismo aviso repetido (un partido corregido varias veces) no hace sonar el teléfono más de una vez en este tiempo.
QUIET = datetime.timedelta(hours=1)
ONCE = (Notice.FOLLOW, Notice.FOLLOW_REQUEST, Notice.FOLLOW_ACCEPTED)
# Los que solo salen en la lista: no piden nada.
SILENT = (Notice.MATCH_ACCEPTED, Notice.MATCH_LEFT, Notice.FOLLOW_ACCEPTED)


def sentence(kind, name):
    """Qué ha pasado, en el idioma activo."""
    texts = {
        Notice.FOLLOW: _("%(name)s te sigue"),
        Notice.FOLLOW_REQUEST: _("%(name)s quiere seguirte"),
        Notice.FOLLOW_ACCEPTED: _("Ya sigues a %(name)s"),
        Notice.MATCH_ADDED: _("%(name)s ha apuntado un partido contigo"),
        Notice.MATCH_CHANGED: _("%(name)s ha corregido un partido vuestro"),
        Notice.MATCH_ACCEPTED: _("%(name)s ha aceptado el partido"),
        Notice.MATCH_LEFT: _("%(name)s dice que no jugó el partido"),
        Notice.PROPOSED: _("%(name)s propone otro resultado"),
        Notice.PROPOSAL_ACCEPTED: _("%(name)s ha aceptado tu resultado"),
        Notice.PROPOSAL_REJECTED: _("%(name)s mantiene el resultado que apuntó"),
    }
    return texts[kind] % {"name": name}


def notify(user, kind, actor, match=None):
    """
    Deja el aviso en la lista de ``user`` y, si procede, lo manda a su iPhone al confirmarse la transacción. No hace nada si hay un
    bloqueo entre los dos. Un «te sigue» sale una sola vez aunque se repita.
    """
    if not user.is_active or Block.objects.filter(Q(blocker=user, blocked=actor) | Q(blocker=actor, blocked=user)).exists():
        return
    now = timezone.now()
    notice = Notice.objects.filter(user=user, kind=kind, actor=actor, match=match).first()
    if notice and kind in ONCE:
        return
    sounds = kind not in SILENT and (notice is None or notice.created_at <= now - QUIET)
    if notice:
        notice.created_at, notice.read = now, False
        notice.save()
    else:
        Notice.objects.create(user=user, kind=kind, actor=actor, match=match, created_at=now)
        Notice.objects.filter(user=user, created_at__lt=now - datetime.timedelta(days=KEEP_DAYS)).delete()
    if sounds:
        from api import push_friends  # import tardío: api importa las vistas de Amigos

        transaction.on_commit(lambda: push_friends.send(user, kind, actor, match.played_on if match else None))


def visible(user, blocked):
    """
    Avisos de la cuenta, el más reciente primero, sin los de cuentas bloqueadas o suspendidas ni las solicitudes que se retiraron o
    rechazaron.
    """
    waiting = Follow.objects.filter(follower=OuterRef("actor"), followed=OuterRef("user"), accepted=False)
    return Notice.objects.filter(user=user, actor__is_active=True).exclude(actor__in=blocked) \
        .exclude(Q(kind=Notice.FOLLOW_REQUEST) & ~Exists(waiting)).select_related("match")
