"""
Las personas en Amigos: quién ve a quién, seguir, bloquear, denunciar y el enlace para que alguien de fuera te siga.

Regla de este módulo: a quien no se puede ver se le trata como si no existiera (404), y todo se calcula al preguntar, así que perder el
permiso corta el acceso en ese momento.
"""
import datetime
import secrets

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext as _

from api.errors import ApiError
from core.email_verification import is_verified
from core.models import Membership
from players.models import Player, proper_name
from players.snp import normalize

from . import notices
from .models import Block, Follow, FriendProfile, Notice, Report

LINK_HOURS = 24
LINK_LIFE = datetime.timedelta(hours=LINK_HOURS)


def not_found():
    """404 igual para lo que no existe y para lo que no se puede ver."""
    return ApiError("not_found", _("No encontrado."), 404)


# ---------- Nombres ----------

def names(user_ids):
    """
    ``{id de cuenta: nombre}``: el de la cuenta; si no tiene, el de su ficha de jugador; y si tampoco, el nombre de usuario sin lo
    que siga a una arroba (nunca se enseña un email).
    """
    out, missing = {}, {}
    for user in get_user_model().objects.filter(pk__in=user_ids).only("first_name", "last_name", "username"):
        out[user.pk] = proper_name(user.get_full_name())
        if not out[user.pk]:
            missing[user.pk] = user.username.split("@")[0]
    if missing:
        for player in Player.objects.filter(user__in=missing).order_by("-in_team", "pk"):
            if not out[player.user_id]:
                out[player.user_id] = player.full_name
        for pk, username in missing.items():
            out[pk] = out[pk] or username
    return out


def match_names(match, viewer, known=None, hidden=None):
    """
    Los nombres del partido para quien lo juega: ``{puesto: nombre}``; «Jugador» si se quitó o si uno ha bloqueado al otro. Para
    varios partidos se pasan ya leídos ``known`` (``names``) y ``hidden`` (``blocked_ids``); sin ellos, el nombre propio no se busca.
    """
    players = list(match.players.all())
    others = {p.user_id for p in players if p.user_id} - {viewer.pk}
    if known is None:
        known = names(others) if others else {}
    if hidden is None:
        hidden = blocked_ids(viewer) if others else set()
    return {p.slot: (None if p.user_id in hidden else known.get(p.user_id) or p.name) or _("Jugador") for p in players}


# ---------- Quién es cada uno para quien pregunta ----------

def blocked_ids(user):
    """Cuentas con las que hay un bloqueo, en cualquiera de las dos direcciones."""
    pairs = Block.objects.filter(Q(blocker=user) | Q(blocked=user)).values_list("blocker_id", "blocked_id")
    return {other for pair in pairs for other in pair if other != user.pk}


def teammates(user):
    """``{id de cuenta: nombre del equipo}`` de quienes comparten con ``user`` un equipo activo (ni suspendido ni archivado)."""
    active = {"club__suspended_at__isnull": True, "club__archived_at__isnull": True}
    clubs = Membership.objects.filter(user=user, **active).values("club_id")
    rows = Membership.objects.filter(club__in=clubs, user__is_active=True).exclude(user=user).order_by("-club__name")
    return dict(rows.values_list("user_id", "club__name"))


class Circle:
    """Lo que hace falta saber de ``user`` para decidir qué ve de los demás. Se carga en cada petición y no se guarda."""

    def __init__(self, user):
        """Lee sus bloqueos, a quién sigue, quién le sigue y sus compañeros de equipo."""
        self.user = user
        self.blocked = blocked_ids(user)
        follows = Follow.objects.filter(Q(follower=user) | Q(followed=user), follower__is_active=True, followed__is_active=True).values_list("follower_id", "followed_id", "accepted")
        self.following = {b for a, b, ok in follows if a == user.pk and ok}
        self.requested = {b for a, b, ok in follows if a == user.pk and not ok}
        self.followers = {a for a, b, ok in follows if b == user.pk and ok}
        self.team = {pk: club for pk, club in teammates(user).items() if pk not in self.blocked}

    @property
    def friends(self):
        """Amigos: se siguen los dos."""
        return self.following & self.followers

    def can_see(self, profile):
        """True si puede ver lo que enseña ese perfil: es el suyo, es público o le sigue; nunca si hay un bloqueo."""
        if profile is None or profile.user_id in self.blocked or not profile.user.is_active:
            return False
        return profile.user_id == self.user.pk or profile.public or profile.user_id in self.following

    def can_tag(self, user_id):
        """True si puede ponerle en un partido: compañero de equipo o amigo, sin bloqueo."""
        return user_id not in self.blocked and (user_id in self.team or user_id in self.friends)


class Stranger:
    """Cualquier cuenta que no conoce a nadie: sirve para «Verlo como otra persona»."""
    blocked = following = requested = followers = friends = frozenset()
    team = {}
    user = None

    def can_see(self, profile):
        """Solo lo público."""
        return profile is not None and profile.public and profile.user.is_active


def profile_of(user):
    """Perfil de la cuenta, o None si todavía no ha entrado en Amigos."""
    return FriendProfile.objects.select_related("user").filter(user=user).first()


def find(circle, person_id):
    """
    La cuenta con ese identificador: el de su perfil o, si es un compañero que aún no ha entrado en Amigos, el de su membresía en un
    equipo común. 404 si no existe, está suspendida o hay un bloqueo.
    """
    user = None
    if person_id.startswith(FriendProfile.PUBLIC_ID_PREFIX):
        profile = FriendProfile.objects.select_related("user").filter(public_id=person_id).first()
        user = profile.user if profile else None
    elif person_id.startswith(Membership.PUBLIC_ID_PREFIX):
        membership = Membership.objects.select_related("user").filter(public_id=person_id, user__in=circle.team).first()
        user = membership.user if membership and _shared(circle, membership) else None
    if user is None or not user.is_active or user.pk in circle.blocked:
        raise not_found()
    return user


def _shared(circle, membership):
    """True si la membresía es de un equipo en el que también está quien pregunta."""
    return Membership.objects.filter(user=circle.user, club=membership.club_id).exists()


def search(circle, text):
    """Cuentas de su equipo o amigas cuyo nombre contiene todas las palabras de ``text``, por orden alfabético. Nadie más sale."""
    known = names(set(circle.team) | circle.friends)
    words = normalize(text).split()
    found = [pk for pk, name in known.items() if all(word in normalize(name) for word in words)]
    return sorted(found, key=lambda pk: (normalize(known[pk]), pk))


def listing(circle, kind):
    """Ids de una lista propia (``following``, ``followers``, ``friends`` o ``team``), por orden alfabético."""
    ids = {"following": circle.following, "followers": circle.followers, "friends": circle.friends, "team": set(circle.team)}[kind]
    known = names(ids - circle.blocked)
    return sorted(known, key=lambda pk: (normalize(known[pk]), pk))


def listing_of(circle, profile, kind):
    """
    Seguidores o seguidos de otra persona cuyo perfil puede ver: ``(ids, cuántos no puede ver)``. Solo salen los perfiles que quien
    pregunta podría abrir por su cuenta; de los demás se dice cuántos son.
    """
    if not circle.can_see(profile):
        raise not_found()
    if kind == "followers":
        ids = Follow.objects.filter(followed=profile.user, accepted=True).values("follower_id")
    else:
        ids = Follow.objects.filter(follower=profile.user, accepted=True).values("followed_id")
    profiles = list(FriendProfile.objects.select_related("user").filter(user__in=ids))
    seen = {p.user_id for p in profiles if circle.can_see(p)}
    known = names(seen)
    return sorted(known, key=lambda pk: (normalize(known[pk]), pk)), len(profiles) - len(seen)


def follow_counts(user):
    """``{"followers", "following"}`` de una cuenta, sin las solicitudes."""
    return {"followers": Follow.objects.filter(followed=user, accepted=True, follower__is_active=True).count(),
            "following": Follow.objects.filter(follower=user, accepted=True, followed__is_active=True).count()}


def common_friends(circle, user_ids):
    """``{id: amigos en común}`` con cada cuenta de ``user_ids``."""
    mine = circle.friends
    pairs = set(Follow.objects.filter(accepted=True).filter(
        Q(follower__in=user_ids, followed__in=mine) | Q(follower__in=mine, followed__in=user_ids)).values_list("follower_id", "followed_id"))
    return {pk: sum((pk, friend) in pairs and (friend, pk) in pairs for friend in mine) for pk in user_ids}


# ---------- Mi perfil ----------

@transaction.atomic
def save_profile(user, public=None, show_matches=None, show_balance=None):
    """
    Crea el perfil (``public`` es obligatorio: lo elige la persona) o cambia lo recibido. Al pasar a público, las solicitudes que
    esperaban quedan aceptadas, porque ya no hace falta permiso.
    """
    profile = FriendProfile.objects.select_for_update().filter(user=user).first()
    if profile is None:
        if public is None:
            raise ApiError("choose_visibility", _("Elige si tu perfil es público o privado."), 400)
        profile, _created = FriendProfile.objects.get_or_create(user=user, defaults={"public": public})
    for name, value in (("public", public), ("show_matches", show_matches), ("show_balance", show_balance)):
        if value is not None:
            setattr(profile, name, value)
    profile.save()
    if profile.public:
        for waiting in Follow.objects.filter(followed=user, accepted=False).select_related("follower"):
            _accept(waiting)
    return profile


# ---------- Seguir ----------

def _accept(row):
    """Acepta una solicitud y avisa a quien la hizo."""
    row.accepted = True
    row.save(update_fields=["accepted"])
    Notice.objects.filter(user=row.followed_id, kind=Notice.FOLLOW_REQUEST, actor=row.follower_id).update(kind=Notice.FOLLOW)
    notices.notify(row.follower, Notice.FOLLOW_ACCEPTED, row.followed)


@transaction.atomic
def follow(user, target, by_link=False):
    """
    ``user`` sigue a ``target``: al momento si el perfil es público o abrió su enlace, y como solicitud si es privado. Pide el email
    verificado. Repetirlo no cambia nada.
    """
    if target.pk == user.pk:
        raise ApiError("own_profile", _("Es tu propio perfil."), 409)
    profile = profile_of(target)
    if profile is None:
        raise ApiError("no_profile", _("Esa persona todavía no ha entrado en Amigos."), 409)
    if not is_verified(user):
        raise ApiError("email_unverified", _("Confirma tu email para seguir a otras personas."), 403)
    direct = profile.public or by_link
    row, created = Follow.objects.get_or_create(follower=user, followed=target, defaults={"accepted": direct})
    if created:
        notices.notify(target, Notice.FOLLOW if direct else Notice.FOLLOW_REQUEST, user)
    elif direct and not row.accepted:
        _accept(row)
    return row


def unfollow(user, target):
    """
    Deja de seguir a ``target`` o retira la solicitud. El aviso no se borra (``notices.visible`` lo esconde), para que pedirlo y
    retirarlo una y otra vez no haga sonar su teléfono.
    """
    Follow.objects.filter(follower=user, followed=target).delete()


def remove_follower(user, target):
    """``target`` deja de seguir a ``user``. No se le avisa."""
    unfollow(target, user)


def requests_for(circle):
    """Solicitudes de seguimiento que espera la cuenta, la más antigua primero."""
    return Follow.objects.filter(followed=circle.user, accepted=False, follower__is_active=True).exclude(follower__in=circle.blocked) \
        .order_by("created_at", "pk")


@transaction.atomic
def answer_request(circle, follower, accept):
    """Acepta o rechaza la solicitud de ``follower``. El rechazo no se le dice."""
    row = Follow.objects.select_for_update().filter(follower=follower, followed=circle.user, accepted=False).first()
    if row is None:
        raise not_found()
    if accept:
        _accept(row)
    else:
        unfollow(follower, circle.user)


# ---------- Enlace o QR ----------

def new_link(profile):
    """Crea el enlace para que alguien le siga; el anterior deja de valer."""
    profile.link_token, profile.link_expires_at = secrets.token_urlsafe(24), timezone.now() + LINK_LIFE
    profile.save(update_fields=["link_token", "link_expires_at"])
    return profile


def by_link(circle, token):
    """El perfil de quien compartió el enlace; 404 si no existe o hay un bloqueo y 410 si caducó."""
    profile = FriendProfile.objects.select_related("user").filter(link_token=token).first()
    if profile is None or profile.user_id in circle.blocked or not profile.user.is_active:
        raise not_found()
    if profile.link_expires_at <= timezone.now():
        raise ApiError("link_expired", _("Este enlace ha caducado. Pide uno nuevo."), 410)
    return profile


# ---------- Bloquear y denunciar ----------

@transaction.atomic
def block(user, target):
    """Bloquea a ``target``: dejan de seguirse, desaparecen sus avisos y no vuelven a verse. No se le avisa."""
    if target.pk == user.pk:
        raise ApiError("own_profile", _("Es tu propio perfil."), 409)
    Block.objects.get_or_create(blocker=user, blocked=target)
    Follow.objects.filter(Q(follower=user, followed=target) | Q(follower=target, followed=user)).delete()
    Notice.objects.filter(Q(user=user, actor=target) | Q(user=target, actor=user)).delete()


def report(user, target, reason):
    """Denuncia a ``target``. Repetir el mismo motivo sin resolver no crea otra."""
    if target.pk == user.pk:
        raise ApiError("own_profile", _("Es tu propio perfil."), 409)
    Report.objects.get_or_create(reporter=user, reported=target, reason=reason, resolved_at=None)
