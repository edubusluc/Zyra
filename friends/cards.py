"""
Lo que sale de Amigos hacia la app y la web, en un solo sitio y con una lista cerrada de campos.

Nada de aquí sabe si alguien grabó un partido: la respuesta es la misma con y sin reloj (``api/tests_friends.py`` lo comprueba).
"""
import datetime

from django.utils import timezone
from django.utils.translation import gettext as _

from core.models import Membership

from . import notices, people, services
from .models import PAIRS, FriendMatchPlayer, FriendProfile
from .results import sets_won

# Partidos con ganador que hacen falta para dar un balance.
MIN_MATCHES = 3
FORM = 5


# ---------- Personas ----------

def person_ids(circle, user_ids):
    """
    ``{id de cuenta: identificador público}``: el de su perfil o, si es un compañero que no ha entrado en Amigos, el de su membresía en
    un equipo común. Quien no tiene ninguno de los dos no sale.
    """
    out = dict(FriendProfile.objects.filter(user__in=user_ids).values_list("user_id", "public_id"))
    rest = [pk for pk in user_ids if pk not in out and pk in circle.team]
    if rest:
        clubs = Membership.objects.filter(user=circle.user).values("club_id")
        rows = Membership.objects.filter(club__in=clubs, user__in=rest, club__suspended_at__isnull=True, club__archived_at__isnull=True)
        out.update(rows.values_list("user_id", "public_id"))
    return out


def photos(user_ids):
    """``{id de cuenta: dirección de la foto de su perfil}`` de quienes han puesto una."""
    rows = FriendProfile.objects.filter(user__in=user_ids).exclude(photo="").exclude(photo__isnull=True)
    return {profile.user_id: profile.photo.url for profile in rows}


def persons(circle, user_ids):
    """
    Filas de personas en el orden recibido: quién es, si se le puede seguir y qué relación hay. ``me``: soy yo, que también salgo en
    las listas de los demás. ``matches``: partidos aceptados por los dos.
    """
    user_ids = list(user_ids)
    ids, known = person_ids(circle, user_ids), people.names(user_ids)
    public = dict(FriendProfile.objects.filter(user__in=user_ids).values_list("user_id", "public"))
    me = circle.user.pk if circle.user else None
    together, pictures = _matches_with(circle, user_ids), photos(user_ids)
    return [{
        "id": ids.get(pk),
        "me": pk == me,
        "name": known[pk],
        "photo": pictures.get(pk),
        "has_profile": pk in public,
        "public": public.get(pk),
        "following": "yes" if pk in circle.following else "requested" if pk in circle.requested else "no",
        "follows_you": pk in circle.followers,
        "friend": pk in circle.friends,
        "team": circle.team.get(pk),
        "matches": together.get(pk, 0) if pk != me else 0,
    } for pk in user_ids]


def _matches_with(circle, user_ids):
    """``{id: partidos}`` que cuentan para la cuenta y para cada una de las otras."""
    if circle.user is None:
        return {}
    mine = FriendMatchPlayer.objects.filter(user=circle.user, counted_on__isnull=False).values("match_id")
    found = {}
    for pk in FriendMatchPlayer.objects.filter(match__in=mine, user__in=user_ids, counted_on__isnull=False).values_list("user_id", flat=True):
        found[pk] = found.get(pk, 0) + 1
    return found


def link_card(circle, profile):
    """Lo que ve quien abre el enlace para seguir a alguien: nombre, foto y si ya le sigue; aunque el perfil sea privado."""
    return persons(circle, [profile.user_id])[0]


# ---------- Balances ----------

def balance(results):
    """
    Balance de una lista de resultados, del más reciente al más antiguo: ``matches`` (con ganador), ``won``, ``lost`` y ``form`` (los
    últimos cinco). Con menos de ``MIN_MATCHES`` solo dice cuántos hay.
    """
    decided = [r for r in results if r is not None]
    ready = len(decided) >= MIN_MATCHES
    return {"matches": len(decided), "ready": ready, "won": sum(decided) if ready else None,
            "lost": len(decided) - sum(decided) if ready else None, "form": decided[:FORM] if ready else []}


def _counted(user):
    """Puestos de la cuenta en partidos que le cuentan, el más reciente primero, con todos los jugadores."""
    return list(FriendMatchPlayer.objects.filter(user=user, counted_on__isnull=False).select_related("match")
                .prefetch_related("match__players").order_by("-counted_on", "-match_id"))


def _shown(user):
    """
    Los que puede enseñar en su perfil: los que aceptó además otra cuenta. Un partido que solo ha escrito uno mismo no sale, ni en la
    lista ni en el balance.
    """
    return [p for p in _counted(user) if any(o.user_id and o.user_id != p.user_id and o.counted_on for o in p.match.players.all())]


def _won(player):
    """True, False o None según le fue a ese jugador con el resultado que aceptó."""
    return sets_won(player.from_side(player.counted_sets))


def my_balance(user):
    """Balance propio: todos los partidos que le cuentan."""
    return balance([_won(p) for p in _counted(user)])


def with_you(circle, user):
    """Balance de la cuenta con ``user``, de pareja (``together``) y en contra (``against``): los partidos que aceptaron los dos."""
    together, against = [], []
    for mine in _counted(circle.user):
        other = next((p for p in mine.match.players.all() if p.user_id == user.pk and p.counted_on), None)
        if other:
            same_pair = any(mine.slot in pair and other.slot in pair for pair in PAIRS)
            (together if same_pair else against).append(_won(mine))
    return {"together": balance(together), "against": balance(against)}


# ---------- Perfil ----------

def profile_card(circle, user):
    """
    Perfil de ``user`` para quien pregunta. Sin permiso (``visible`` falso) solo dice quién es y cuántos seguidores tiene. ``balance``
    es None y ``shows_matches`` falso si no los enseña.
    """
    profile = people.profile_of(user)
    visible = circle.can_see(profile)
    known = circle.user is not None and circle.user.pk != user.pk
    return {
        "person": persons(circle, [user.pk])[0],
        "counts": people.follow_counts(user),
        "visible": visible,
        "shows_matches": bool(visible and profile.show_matches),
        "balance": balance([_won(p) for p in _shown(user)]) if visible and profile.show_balance else None,
        "with_you": with_you(circle, user) if known else None,
    }


def me(circle, profile):
    """El perfil propio, con lo que ha elegido enseñar."""
    return {"id": profile.public_id, "name": people.names([circle.user.pk])[circle.user.pk],
            "photo": profile.photo.url if profile.photo else None, "public": profile.public, "show_matches": profile.show_matches,
            "show_balance": profile.show_balance, "counts": people.follow_counts(circle.user)}


def shown_matches(circle, user):
    """Partidos de un perfil que enseña los suyos: ``[puesto de su dueño]``. 404 si no se puede ver y lista vacía si no los enseña."""
    profile = people.profile_of(user)
    if not circle.can_see(profile):
        raise people.not_found()
    return _shown(user) if profile.show_matches else []


def shown_rows(circle, places):
    """
    Filas de los partidos de un perfil, desde el lado de su dueño: día, resultado y nombres. Solo sale el nombre de quien aceptó el
    partido y tiene un perfil que quien mira puede ver; los demás, «Jugador». ``id`` solo si quien mira también lo juega.
    """
    accounts = {p.user_id for place in places for p in place.match.players.all() if p.user_id and p.counted_on}
    seen = {p.user_id for p in FriendProfile.objects.select_related("user").filter(user__in=accounts) if circle.can_see(p)}
    known = people.names(seen)
    viewer = circle.user.pk if circle.user else None
    rows = []
    for place in places:
        players = {p.slot: p for p in place.match.players.all()}
        shown = {slot: known.get(p.user_id) if p.counted_on else None for slot, p in players.items()}
        own, other = PAIRS if place.slot in PAIRS[0] else PAIRS[::-1]
        partner = next(slot for slot in own if slot != place.slot)
        plays = viewer is not None and any(p.user_id == viewer and p.counted_on for p in players.values())
        rows.append({"id": place.match.public_id if plays else None, "date": place.counted_on.isoformat(),
                     "result": place.from_side(place.counted_sets), "won": _won(place), "partner": shown.get(partner) or _("Jugador"),
                     "rivals": [shown.get(slot) or _("Jugador") for slot in other]})
    return rows


# ---------- Partidos ----------

def _seat_state(player, match, viewer, now):
    """En qué está quien ocupa un puesto. Que alguien propone otro resultado solo lo saben él y quien apuntó el partido."""
    if player.user_id == match.creator_id:
        return "author"
    if player.state == FriendMatchPlayer.PENDING and not services.is_open(player, now):
        return "expired"
    if player.state == FriendMatchPlayer.DISPUTED and viewer.pk not in (match.creator_id, player.user_id):
        return FriendMatchPlayer.PENDING
    return player.state


def _seat(player, slot, names, faces, match, viewer, now):
    """Un puesto del partido para quien lo juega. ``faces``: identificador y foto de cada cuenta."""
    account = player.user_id if player else None
    known, pictures = faces
    return {"slot": slot, "id": known.get(account), "name": names.get(slot) or _("Jugador"), "photo": pictures.get(account),
            "me": account == viewer.pk, "state": _seat_state(player, match, viewer, now) if account else None,
            "can_invite": match.creator_id == viewer.pk and not (player and player.user_id)}


def match_cards(circle, found):
    """Partidos como los ve quien los juega, con su pareja primero y el resultado desde su lado."""
    found = list(found)
    viewer, now = circle.user, timezone.now()
    accounts = {p.user_id for m in found for p in m.players.all() if p.user_id}
    seen = accounts - circle.blocked
    faces, known = (person_ids(circle, seen), photos(seen)), people.names(accounts)
    return [_match_card(circle, match, faces, people.match_names(match, viewer, known, circle.blocked), now) for match in found]


def _own_state(mine, author, settled):
    """En qué está el partido para la cuenta."""
    if author:
        return "author"
    return FriendMatchPlayer.ACCEPTED if settled else mine.state


def _match_card(circle, match, faces, names, now):
    """Un partido para la cuenta, que lo juega."""
    viewer = circle.user
    mine = match.slot_of(viewer)
    places = {p.slot: p for p in match.players.all()}
    author = match.creator_id == viewer.pk
    open_ = services.is_open(mine, now) and match.creator_id is not None and match.creator_id not in circle.blocked
    # Sin quien lo apuntó, o con la petición caducada, para esta persona el partido es el que aceptó.
    settled = mine.counted_on is not None and not open_
    day, sets = (mine.counted_on, mine.counted_sets) if settled else (match.played_on, match.sets)
    own, other = PAIRS if mine.slot in PAIRS[0] else PAIRS[::-1]
    own = sorted(own, key=lambda slot: slot != mine.slot)
    can_answer = match.creator_id is not None and match.creator_id not in circle.blocked and not author
    return {
        "id": match.public_id, "version": match.version, "date": day.isoformat(),
        "time": match.start_time.strftime("%H:%M") if match.start_time else None, "place": match.place or None,
        "result": mine.from_side(sets), "won": sets_won(mine.from_side(sets)),
        "pairs": [[_seat(places.get(slot), slot, names, faces, match, viewer, now) for slot in pair] for pair in (own, other)],
        "noted_by": names.get(1) if match.creator_id else None, "noted_at": timezone.localtime(match.created_at).isoformat(),
        "state": _own_state(mine, author, settled), "counts": mine.counted_on is not None,
        "previous": ({"date": mine.counted_on.isoformat(), "result": mine.from_side(mine.counted_sets)}
                     if open_ and mine.counted_on is not None else None),
        "expires": (mine.asked_at + datetime.timedelta(days=services.REQUEST_DAYS)).isoformat() if open_ else None,
        "proposed": mine.from_side(mine.proposed_sets) if mine.state == FriendMatchPlayer.DISPUTED else None,
        "proposals": [{"slot": p.slot, "name": names[p.slot], "result": p.proposed_sets}
                      for p in places.values() if author and p.state == FriendMatchPlayer.DISPUTED],
        "can_accept": open_, "can_propose": can_answer and (open_ or mine.state != FriendMatchPlayer.PENDING),
        "can_leave": not author, "can_edit": author, "can_delete": author,
    }


def invite_card(match, place):
    """Lo que ve quien abre el enlace de un puesto: quién lo apuntó, el día, el resultado desde su lado y dónde jugaría. Sin más nombres."""
    names = people.names([match.creator_id])
    own, other = PAIRS if place.slot in PAIRS[0] else PAIRS[::-1]
    own = sorted(own, key=lambda slot: slot != place.slot)

    def seat(slot):
        """Un puesto: solo se dice quién lo apuntó y cuál es el tuyo."""
        return {"slot": slot, "me": slot == place.slot, "name": names[match.creator_id] if slot == 1 else _("Jugador")}

    return {"version": match.version, "date": match.played_on.isoformat(),
            "time": match.start_time.strftime("%H:%M") if match.start_time else None, "place": match.place or None,
            "result": place.from_side(match.sets), "noted_by": names[match.creator_id],
            "pairs": [[seat(slot) for slot in pair] for pair in (own, other)]}


# ---------- Avisos ----------

def notice_rows(circle, found):
    """Avisos con quién, qué ha hecho y, si es de un partido, su id y su día."""
    found = list(found)
    actors = list({n.actor_id for n in found})
    rows = dict(zip(actors, persons(circle, actors)))
    return [{"id": n.pk, "kind": n.kind, "person": rows[n.actor_id], "text": notices.sentence(n.kind, rows[n.actor_id]["name"]),
             "match": {"id": n.match.public_id, "date": n.match.played_on.isoformat()} if n.match_id else None,
             "at": timezone.localtime(n.created_at).isoformat(), "read": n.read} for n in found]
