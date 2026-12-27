"""
El partido compartido: uno lo apunta y cada jugador con cuenta lo acepta.

A quien lo apunta le cuenta desde el principio y a los demás, cuando lo aceptan. Quien lo recibe puede proponer otro resultado o decir
«Yo no jugué»; solo quien lo apuntó lo cambia. Cada escritura bloquea el partido y comprueba el permiso de nuevo.
"""
import datetime
import secrets

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.db.models.signals import pre_delete
from django.dispatch import receiver
from django.utils import timezone
from django.utils.translation import gettext as _

from api.errors import ApiError
from core.email_verification import is_verified

from . import notices
from .duplicates import from_data, from_match, look_the_same, written
from .models import CREATOR_SLOT, OTHER_SLOTS, PARTNER_SLOT, RIVAL_SLOTS, Block, FriendMatch, FriendMatchPlayer, Notice, Report
from .people import Circle, blocked_ids, follow_counts, listing, match_names, names, not_found, profile_of
from .signals import match_replaced

# Días hacia atrás en los que se puede apuntar un partido y días que espera una petición.
PAST_DAYS = 30
REQUEST_DAYS = 30
LINK_DAYS = 7
ACCEPTED, PENDING, DISPUTED = FriendMatchPlayer.ACCEPTED, FriendMatchPlayer.PENDING, FriendMatchPlayer.DISPUTED


# ---------- Lo que se escribe solo para uno (Rendimiento) ----------

def is_private(match, user):
    """True si el partido es solo de ``user``: lo apuntó y los demás son nombres escritos, sin nadie que lo haya recibido o se haya quitado."""
    return match.creator_id == user.pk and all(p.slot == CREATOR_SLOT or p.name and not p.user_id for p in match.players.all())


@transaction.atomic
def save_match(creator, played_on, sets, partner, rivals, match=None):
    """
    Guarda un partido solo con nombres escritos y lo devuelve; con ``match`` cambia ese (que ha de ser ``is_private``). ``sets`` son
    pares [propios, rivales]. Sin resultado ni nombres no hay partido que guardar: devuelve None y borra el que hubiera.
    """
    if not (sets or partner or rivals):
        if match:
            match.delete()
        return None
    match = match or FriendMatch(creator=creator)
    if match.pk and (match.played_on, match.sets) != (played_on, sets):
        match.version += 1
    match.played_on, match.sets = played_on, sets
    match.save()
    _count_for_creator(match)
    written = {slot: name for slot, name in zip((PARTNER_SLOT, *RIVAL_SLOTS), (partner, *rivals)) if name}
    FriendMatchPlayer.objects.filter(match=match).exclude(slot__in=(CREATOR_SLOT, *written)).delete()
    for slot, name in written.items():
        FriendMatchPlayer.objects.update_or_create(match=match, slot=slot, defaults={"name": name})
    return match


def names_played_with(user):
    """Nombres que ``user`` escribió en sus partidos, del más reciente al más antiguo y con su pareja primero (pueden repetirse)."""
    players = FriendMatchPlayer.objects.filter(match__creator=user).exclude(name="") \
        .order_by("-match__played_on", "-match_id", "slot")
    return list(players.values_list("name", flat=True))


def _count_for_creator(match):
    """El puesto de quien lo apunta: aceptado y contando el partido como está."""
    mine = FriendMatchPlayer.objects.filter(match=match, slot=CREATOR_SLOT).first() \
        or FriendMatchPlayer(match=match, slot=CREATOR_SLOT, user_id=match.creator_id)
    mine.count(match)
    mine.save()


# ---------- Leer ----------

def is_open(player, now=None):
    """True si la petición de ese puesto sigue esperando respuesta (caduca a los ``REQUEST_DAYS`` días)."""
    return player.state == PENDING and player.asked_at > (now or timezone.now()) - datetime.timedelta(days=REQUEST_DAYS)


def _is_waiting():
    """Filtro de las peticiones abiertas, igual que ``is_open``."""
    return Q(state=PENDING, asked_at__gt=timezone.now() - datetime.timedelta(days=REQUEST_DAYS))


def _places(circle):
    """
    Puestos de la cuenta en partidos que puede ver. No entran los que caducaron sin aceptar ni lo que apuntó alguien con quien hay un
    bloqueo, salvo que ya le cuenten.
    """
    return FriendMatchPlayer.objects.filter(user=circle.user).filter(
        Q(counted_on__isnull=False) | (_is_waiting() | Q(state=DISPUTED)) & ~Q(match__creator__in=circle.blocked))


def seen(user, matches):
    """``{id: FriendMatch.seen_by}`` de varios partidos, leyendo los nombres y los bloqueos una sola vez."""
    others = {p.user_id for m in matches for p in m.players.all() if p.user_id} - {user.pk}
    known, hidden = (names(others), blocked_ids(user)) if others else ({}, set())
    return {m.pk: m.seen_by(user, known, hidden) for m in matches}


def requests_for(circle):
    """Partidos que esperan que la cuenta los acepte (también los corregidos), el más reciente primero."""
    return FriendMatch.objects.filter(pk__in=_places(circle).filter(_is_waiting()).exclude(match__creator__in=circle.blocked).values("match")) \
        .prefetch_related("players").order_by("-played_on", "-pk")


def matches_of(circle):
    """Partidos de la cuenta, sin los que todavía tiene por aceptar por primera vez, el más reciente primero."""
    return FriendMatch.objects.filter(pk__in=_places(circle).filter(Q(counted_on__isnull=False) | Q(state=DISPUTED)).values("match")) \
        .prefetch_related("players").order_by("-played_on", "-pk")


def match_for(circle, match_id, lock=False):
    """``(partido, puesto)`` si la cuenta lo juega; en cualquier otro caso, 404. Con ``lock`` lo reserva para cambiarlo."""
    found = FriendMatch.objects.filter(public_id=match_id)
    match = (found.select_for_update() if lock else found).first()
    mine = _places(circle).filter(match=match).first() if match else None
    if mine is None:
        raise not_found()
    return match, match.slot_of(circle.user)


# ---------- Apuntar y cambiar ----------

def _same(player, value):
    """True si el puesto ya tiene a esa cuenta o ese nombre."""
    if isinstance(value, str):
        return player is None and not value or player is not None and player.user_id is None and player.name == value
    return player is not None and player.user_id == value.pk


def _check_players(circle, players, match):
    """Comprueba que las cuentas nuevas se pueden poner: una vez cada una, compañeras o amigas y que no dijeran «Yo no jugué»."""
    accounts = [p for p in players.values() if not isinstance(p, str)]
    if len({p.pk for p in accounts} | {circle.user.pk}) != len(accounts) + 1:
        raise ApiError("repeated_player", _("Cada persona solo puede ocupar un puesto."), 400)
    already = {p.user_id for p in match.players.all()} if match.pk else set()
    refused = set(match.refused.values_list("pk", flat=True)) if match.pk else set()
    for person in accounts:
        if person.pk in refused or person.pk not in already and not circle.can_tag(person.pk):
            raise ApiError("cannot_add_player", _("Solo puedes poner a compañeros de equipo y amigos. A los demás, escribe su nombre."), 409)
    if accounts and not is_verified(circle.user):
        raise ApiError("email_unverified", _("Confirma tu email para apuntar partidos con otras personas."), 403)


def find_same(circle, seen, among, exclude=None):
    """El partido de ``among`` que parece el mismo que ``seen`` (``duplicates``) para la cuenta, o None. El más antiguo primero."""
    day = datetime.timedelta(days=1)
    found = list(among.filter(played_on__range=(seen["day"] - day, seen["day"] + day)).exclude(pk=exclude).order_by("pk"))
    known = names({p.user_id for m in found for p in m.players.all() if p.user_id}) if found else {}
    return next((m for m in found if look_the_same(seen, from_match(m, m.slot_of(circle.user).slot, known))), None)


def _mine(circle):
    """Todos los partidos de la cuenta, también los que tiene por aceptar."""
    return FriendMatch.objects.filter(pk__in=_places(circle).values("match")).prefetch_related("players")


def same_written(user, played_on, sets, partner, rivals, exclude=None):
    """El partido de Amigos que parece el mismo que un entrenamiento escrito en Rendimiento, o None."""
    circle = Circle(user)
    return find_same(circle, written(played_on, sets, partner, rivals), _mine(circle), exclude)


def same_as(circle, match, slot):
    """Un partido que la cuenta ya tiene y que parece el mismo que este, donde ocupa (o va a ocupar) el puesto ``slot``. Si no, None."""
    known = names({p.user_id for p in match.players.all() if p.user_id})
    return find_same(circle, from_match(match, slot, known), matches_of(circle), match.pk)


def _duplicate_error(other):
    """409 ``duplicate_match`` con el partido que ya hay."""
    return ApiError("duplicate_match", _("Ya tienes un partido que parece el mismo."), 409, extra={"match_id": other.public_id})


def _lock_people(user_ids):
    """
    Pone en fila a quien escriba un partido con alguna de esas cuentas: si dos lo apuntan a la vez, el segundo ya ve el del primero.
    Siempre antes de reservar un partido y en el mismo orden, para no quedarse esperando el uno al otro.
    """
    list(get_user_model().objects.select_for_update(no_key=True).filter(pk__in=user_ids).order_by("pk").values_list("pk", flat=True))


def _settle(circle, match, slot, confirm, same):
    """
    Antes de aceptar ``match``: si la cuenta ya tiene otro que parece el mismo, 409 hasta que lo diga. Con ``confirm`` son dos. Con
    ``same`` es el mismo y se queda uno: este, si el otro lo apuntó ella (se le quita y avisa a Rendimiento con ``match_replaced``); el
    otro, si se lo había aceptado ya a alguien. Devuelve el que se queda.
    """
    other = None if confirm else same_as(circle, match, slot)
    if other is None:
        return match
    if not same:
        raise _duplicate_error(other)
    own_name = names([circle.user.pk])[circle.user.pk]
    if other.creator_id != circle.user.pk:
        if match.slot_of(circle.user):
            _leave(match, circle.user, own_name)
        return other
    match_replaced.send(sender=None, user=circle.user, old=other, new=match)
    _leave(other, circle.user, own_name)
    return match


def _own_match(circle, match_id):
    """El partido que apuntó la cuenta, reservado para cambiarlo; 403 si lo apuntó otra persona."""
    match, _mine = match_for(circle, match_id, lock=True)
    if match.creator_id != circle.user.pk:
        raise ApiError("not_yours", _("Solo puede cambiarlo quien lo apuntó. Puedes proponer otro resultado."), 403)
    return match


def _check_day(day):
    """400 si el día no es de los últimos ``PAST_DAYS``."""
    today = timezone.localdate()
    if not today - datetime.timedelta(days=PAST_DAYS) <= day <= today:
        raise ApiError("invalid_day", _("El partido tiene que ser de los últimos %(days)s días.") % {"days": PAST_DAYS}, 400)


def _check_duplicate(circle, match, data, new_day):
    """409 ``duplicate_match`` si ya hay otro que parece el mismo. Solo se mira si cambia el día o algún puesto."""
    current = {p.slot: p for p in match.players.all()} if match.pk else {}
    if not new_day and all(_same(current.get(slot), value) for slot, value in data["players"].items()):
        return
    known = names([p.pk for p in data["players"].values() if not isinstance(p, str)])
    other = find_same(circle, from_data(data, known), _mine(circle), match.pk)
    if other:
        raise _duplicate_error(other)


@transaction.atomic
def note(circle, data, match_id=None, confirm=False):
    """
    Apunta un partido o cambia el que apuntó la cuenta. ``data``: ``played_on``, ``start_time``, ``place``, ``sets`` y ``players``
    (``{puesto: cuenta o nombre}``). Los que ya lo aceptaron no se pueden cambiar de puesto ni quitar. Con otro que parece el
    mismo lanza 409 ``duplicate_match``, salvo con ``confirm``.
    """
    _lock_people({circle.user.pk, *(p.pk for p in data["players"].values() if not isinstance(p, str))})
    match = _own_match(circle, match_id) if match_id else FriendMatch(creator=circle.user)
    players = {slot: data["players"].get(slot, "") for slot in OTHER_SLOTS}
    if not data["sets"] and not any(players.values()):
        raise ApiError("empty_match", _("Escribe el resultado o con quién jugaste."), 400)
    new_day = match.pk is None or match.played_on != data["played_on"]
    if new_day:
        _check_day(data["played_on"])
    _check_players(circle, players, match)
    result_changed = match.pk is not None and (new_day or match.sets != data["sets"])
    for name in ("played_on", "start_time", "place", "sets"):
        setattr(match, name, data[name])
    if not confirm:
        _check_duplicate(circle, match, {**data, "players": players}, new_day)
    match.save()
    _count_for_creator(match)
    seats_changed = _seat(match, players)
    if match_id and (result_changed or seats_changed):
        match.version += 1
        match.save(update_fields=["version"])
    if result_changed:
        _ask_again(match)
    return match


def _seat(match, players):
    """Pone a cada uno en su puesto y pide a las cuentas nuevas que lo acepten. Devuelve True si algo cambió."""
    current = {p.slot: p for p in FriendMatchPlayer.objects.filter(match=match)}
    changes = {slot: value for slot, value in players.items() if not _same(current.get(slot), value)}
    # Un puesto vacío porque alguien se quitó no es un cambio.
    changes = {s: v for s, v in changes.items() if v or not (current[s].user_id is None and not current[s].name)}
    if any(current[s].counted_on for s in changes if s in current):
        raise ApiError("player_accepted", _("Quien ya aceptó el partido no se puede cambiar."), 409)
    for slot in changes:
        if slot in current:
            _forget_notices(match, current[slot].user_id)
            current[slot].delete()
    for slot, value in changes.items():
        if isinstance(value, str):
            if value:
                FriendMatchPlayer.objects.create(match=match, slot=slot, name=value)
        else:
            FriendMatchPlayer.objects.create(match=match, slot=slot, user=value, state=PENDING, asked_at=timezone.now())
            notices.notify(value, Notice.MATCH_ADDED, match.creator, match)
    return bool(changes)


def _forget_notices(match, user_id):
    """Quita los avisos de ese partido a quien deja de estar en él."""
    Notice.objects.filter(match=match, user=user_id).delete()


def _ask_again(match, proposer=None):
    """
    Tras cambiar el día o el resultado, los demás tienen que aceptarlo otra vez. A quien ya le contaba justo eso, o lo había propuesto,
    le queda aceptado; los otros conservan lo anterior mientras responden. ``proposer`` no recibe el aviso: ya recibe el suyo.
    """
    for player in FriendMatchPlayer.objects.filter(match=match, user__isnull=False).exclude(slot=CREATOR_SLOT).select_related("user"):
        if player.state == DISPUTED and player.proposed_sets == match.sets \
                or player.counted_on == match.played_on and player.counted_sets == match.sets:
            player.count(match)
            player.save()
            continue
        player.state, player.asked_at, player.proposed_sets = PENDING, timezone.now(), []
        player.save()
        if player.user_id != proposer:
            notices.notify(player.user, Notice.MATCH_CHANGED, match.creator, match)


# ---------- Responder ----------

def _check_version(match, version):
    """409 si el partido cambió después de que la persona lo viera."""
    if version != match.version:
        raise ApiError("match_changed", _("El partido ha cambiado. Míralo otra vez antes de responder."), 409)


@transaction.atomic
def accept(circle, match_id, version, confirm=False, same=False):
    """
    La cuenta acepta el partido que vio (``version``) y desde ahora le cuenta. ``confirm`` y ``same``, si ya tenía otro que parece el
    mismo (``_settle``). Devuelve el partido que se queda.
    """
    _lock_people([circle.user.pk])
    match, mine = match_for(circle, match_id, lock=True)
    if mine.state == ACCEPTED:
        return match
    _check_version(match, version)
    if not is_open(mine) or match.creator_id is None or match.creator_id in circle.blocked:
        raise ApiError("cannot_accept", _("Este partido ya no se puede aceptar."), 409)
    kept = match if mine.counted_on else _settle(circle, match, mine.slot, confirm, same)
    if kept != match:
        return kept
    mine.count(match)
    mine.save()
    _forget_notices(match, circle.user.pk)
    notices.notify(match.creator, Notice.MATCH_ACCEPTED, circle.user, match)
    return match


@transaction.atomic
def propose(circle, match_id, version, sets, confirm=False, same=False):
    """
    La cuenta propone otro resultado (``sets`` desde su lado). Mientras se resuelve, el partido no le cuenta. ``confirm``, ``same`` y lo
    que devuelve, como en ``accept``.
    """
    _lock_people([circle.user.pk])
    match, mine = match_for(circle, match_id, lock=True)
    _check_version(match, version)
    if match.creator_id in {None, circle.user.pk, *circle.blocked} or mine.state == PENDING and not is_open(mine):
        raise ApiError("cannot_propose", _("No se puede proponer otro resultado en este partido."), 409)
    proposed = mine.from_side(sets)
    if not proposed or proposed == match.sets:
        raise ApiError("same_result", _("Ese ya es el resultado del partido."), 409)
    kept = match if mine.counted_on or mine.state == DISPUTED else _settle(circle, match, mine.slot, confirm, same)
    if kept != match:
        return kept
    mine.state, mine.proposed_sets, mine.counted_on, mine.counted_sets = DISPUTED, proposed, None, []
    mine.save()
    notices.notify(match.creator, Notice.PROPOSED, circle.user, match)
    return match


@transaction.atomic
def answer_proposal(circle, match_id, slot, sets, accept_it):
    """
    Quien apuntó el partido acepta el resultado que propone el puesto ``slot`` o deja el suyo. ``sets`` es la propuesta que vio: si la
    cambiaron entre medias, 409.
    """
    match, _mine = match_for(circle, match_id, lock=True)
    player = FriendMatchPlayer.objects.filter(match=match, slot=slot, state=DISPUTED, user__isnull=False).select_related("user").first()
    if match.creator_id != circle.user.pk or player is None:
        raise not_found()
    if player.proposed_sets != sets:
        raise ApiError("match_changed", _("El partido ha cambiado. Míralo otra vez antes de responder."), 409)
    if accept_it:
        match.sets, match.version = player.proposed_sets, match.version + 1
        match.save()
        _count_for_creator(match)
        _ask_again(match, proposer=player.user_id)
        notices.notify(player.user, Notice.PROPOSAL_ACCEPTED, circle.user, match)
    else:
        player.state, player.asked_at, player.proposed_sets = PENDING, timezone.now(), []
        player.save()
        notices.notify(player.user, Notice.PROPOSAL_REJECTED, circle.user, match)
    return match


# ---------- Quitarse y borrar ----------

def _vacate(player, name=""):
    """Deja el puesto sin nadie: sale como «Jugador» o, si se queda en otro partido porque era el mismo, con su nombre escrito."""
    _forget_notices(player.match_id, player.user_id)
    FriendMatchPlayer.objects.filter(pk=player.pk).update(
        user=None, name=name[:100], state="", asked_at=None, counted_on=None, counted_sets=[], proposed_sets=[], link_token=None, link_expires_at=None)


def _leave(match, user, name=""):
    """
    Quita a ``user`` del partido. Si lo apuntó, se borra para él y para quien no lo ha aceptado, y los que lo aceptaron lo conservan
    como lo aceptaron. Sin nadie a quien le cuente, el partido se borra.
    """
    if match.creator_id == user.pk:
        FriendMatch.objects.filter(pk=match.pk).update(creator=None)
        match.creator = None
        for player in match.players.all():
            if player.user_id and (player.user_id == user.pk or player.counted_on is None):
                _vacate(player, name if player.user_id == user.pk else "")
        FriendMatchPlayer.objects.filter(match=match).update(link_token=None, link_expires_at=None)
        FriendMatchPlayer.objects.filter(match=match, state=PENDING).update(state=ACCEPTED, asked_at=None)
        Notice.objects.filter(match=match).delete()
    else:
        _vacate(match.slot_of(user), name)
    if not FriendMatchPlayer.objects.filter(match=match, counted_on__isnull=False).exists():
        match.delete()


@transaction.atomic
def leave(circle, match_id):
    """«Yo no jugué» de un jugador, o «Borrar partido» de quien lo apuntó. Al que se quita no se le puede volver a poner."""
    match, _mine = match_for(circle, match_id, lock=True)
    creator = match.creator
    if creator is None or creator.pk != circle.user.pk:
        match.refused.add(circle.user)
        if creator:
            notices.notify(creator, Notice.MATCH_LEFT, circle.user, match)
    _leave(match, circle.user)


@receiver(pre_delete, sender=settings.AUTH_USER_MODEL)
def leave_every_match(sender, instance, **kwargs):
    """Al eliminar una cuenta, sus partidos siguen para quienes los aceptaron y su puesto dice «Jugador»."""
    for match in FriendMatch.objects.filter(Q(creator=instance) | Q(players__user=instance)).distinct().prefetch_related("players"):
        _leave(match, instance)


# ---------- Enlace para quien no tiene cuenta ----------

@transaction.atomic
def new_link(circle, match_id, slot):
    """Enlace de un solo uso para que alguien ocupe el puesto ``slot``, que no tiene cuenta. El anterior deja de valer."""
    match, _mine = match_for(circle, match_id, lock=True)
    if match.creator_id != circle.user.pk:
        raise not_found()
    player = FriendMatchPlayer.objects.filter(match=match, slot=slot).first() or FriendMatchPlayer(match=match, slot=slot)
    if player.user_id or slot == CREATOR_SLOT:
        raise ApiError("place_taken", _("Ese puesto ya lo ocupa alguien con cuenta."), 409)
    player.link_token, player.link_expires_at = secrets.token_urlsafe(24), timezone.now() + datetime.timedelta(days=LINK_DAYS)
    player.save()
    return player


def by_link(circle, token, lock=False):
    """
    ``(partido, puesto)`` que ofrece un enlace. 404 si no existe, ya se usó, hay un bloqueo o la persona dijo que no jugó; 410 si caducó;
    409 si ya está en el partido.
    """
    place = FriendMatchPlayer.objects.filter(link_token=token, user__isnull=True).first()
    found = FriendMatch.objects.filter(pk=place.match_id) if place else FriendMatch.objects.none()
    match = (found.select_for_update() if lock else found).first()
    place = FriendMatchPlayer.objects.filter(link_token=token, user__isnull=True).first()
    if match is None or place is None or match.creator_id is None or match.creator_id in circle.blocked \
            or match.refused.filter(pk=circle.user.pk).exists():
        raise not_found()
    if place.link_expires_at <= timezone.now():
        raise ApiError("link_expired", _("Este enlace ha caducado. Pide uno nuevo."), 410)
    if match.slot_of(circle.user):
        raise ApiError("already_in_match", _("Ya estás en este partido."), 409, extra={"match_id": match.public_id})
    return match, place


@transaction.atomic
def join(circle, token, version, confirm=False, same=False):
    """La cuenta ocupa el puesto del enlace y acepta el partido que vio. El enlace deja de valer. ``confirm`` y ``same``, como en ``accept``."""
    _lock_people([circle.user.pk])
    match, place = by_link(circle, token, lock=True)
    _check_version(match, version)
    kept = _settle(circle, match, place.slot, confirm, same)
    if kept != match:
        return kept
    place.user, place.name, place.link_token, place.link_expires_at = circle.user, "", None, None
    place.count(match)
    try:
        with transaction.atomic():
            place.save()
    except IntegrityError as error:
        raise ApiError("already_in_match", _("Ya estás en este partido."), 409, extra={"match_id": match.public_id}) from error
    notices.notify(match.creator, Notice.MATCH_ACCEPTED, circle.user, match)
    return match


# ---------- Descargar mis datos ----------

def export(user):
    """Lo que Amigos guarda de la cuenta: su perfil, a quién sigue y quién le sigue, bloqueos, denuncias hechas y sus partidos."""
    profile, circle = profile_of(user), Circle(user)
    lists = {}
    for kind in ("following", "followers"):
        ids = listing(circle, kind)
        known = names(ids)
        lists[kind] = [known[pk] for pk in ids]
    out, found = [], list(matches_of(circle))
    known = names({p.user_id for m in found for p in m.players.all() if p.user_id})
    for match in found:
        place = match.slot_of(user)
        out.append({"date": (place.counted_on or match.played_on).isoformat(),
                    "time": match.start_time.strftime("%H:%M") if match.start_time else None, "place": match.place, "state": place.state,
                    "noted_by_me": match.creator_id == user.pk, "counted_result": place.from_side(place.counted_sets),
                    "players": list(match_names(match, user, known, circle.blocked).values())})
    # Solo los bloqueos que hizo: que otra persona le haya bloqueado no se le dice.
    blocked = names(list(Block.objects.filter(blocker=user).values_list("blocked_id", flat=True)))
    mine = None
    if profile:
        mine = {"public": profile.public, "show_matches": profile.show_matches, "show_balance": profile.show_balance,
                "photo": profile.photo.url if profile.photo else None, "created_at": profile.created_at.isoformat()}
    return {
        "profile": mine,
        "counts": follow_counts(user), **lists, "blocked": sorted(blocked.values()),
        "reports": [{"reason": r.reason, "created_at": r.created_at.isoformat()} for r in Report.objects.filter(reporter=user)],
        "matches": out,
    }
