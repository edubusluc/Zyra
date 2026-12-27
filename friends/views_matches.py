"""
Web de Amigos (``/amigos/partidos/``), la parte de los partidos: apuntar, cambiar, aceptar, proponer otro resultado, «Yo no jugué» y el
enlace para quien no tiene cuenta. Las reglas están en ``services``; un partido que no se juega responde 404.
"""
import json

from django.contrib import messages
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.translation import gettext as _, ngettext
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from api.errors import ApiError

from . import cards, limits, people, services
from .forms import MatchForm, ResultForm
from .models import OTHER_SLOTS, FriendMatchPlayer
from .signals import match_answered
from .templatetags.friends_format import first_name, joined
from .views import page_of, shared_link
from .web import friends_view, go_back

# En un puesto que no se toca al cambiar un partido no se manda a la persona, sino esto.
KEEP = "keep"


def _card(circle, match_id):
    """El partido como lo ve la cuenta, que lo juega; 404 si no."""
    match, _mine = services.match_for(circle, match_id)
    return match, cards.match_cards(circle, [match])[0]


def _same_card(circle, other):
    """La ficha del partido que parece el mismo (el partido o su id) para ``friends_same.html``, o None si no hay."""
    if isinstance(other, str):
        other, _mine = services.match_for(circle, other)
    if other is None:
        return None
    card = cards.match_cards(circle, [other])[0]
    return {**card, "rows": [card]}


def _choice(request):
    """Lo que ha dicho la persona si ya tenía un partido que parece el mismo: son dos (``confirm``) o es ese (``same``)."""
    return {"confirm": bool(request.POST.get("confirm")), "same": bool(request.POST.get("same"))}


def _said_accepted(request, match, asked_id=None):
    """El aviso tras aceptar, según se haya quedado con ese partido o con el que ya tenía."""
    kept = asked_id in (None, match.public_id)
    messages.success(request, _("Partido aceptado.") if kept else _("Te quedas con el que ya tenías."))


def _version(request):
    """La versión del partido que la persona ha visto; si no llega bien, una que nunca vale."""
    value = request.POST.get("version", "")
    return int(value) if value.isascii() and value.isdigit() and len(value) < 9 else -1


@friends_view
@require_GET
def match_list(request):
    """Mis partidos o, con ``lista=por-aceptar``, los que esperan mi respuesta. De 20 en 20."""
    waiting = request.GET.get("lista") == "por-aceptar"
    found = {True: services.requests_for(request.circle), False: services.matches_of(request.circle)}
    page = page_of(request, found[waiting])
    return render(request, "friends_matches.html", {
        "page": page, "rows": cards.match_cards(request.circle, list(page)), "waiting": waiting, "waiting_count": found[True].count()})


# ---------- Apuntar y cambiar ----------

def _players(circle, data, match):
    """``{puesto: cuenta o nombre}`` del formulario. ``KEEP`` deja a quien ya estaba en ese puesto de ``match``."""
    current = {p.slot: p.user for p in match.players.select_related("user")} if match else {}
    players = {}
    for slot in OTHER_SLOTS:
        chosen = data["people"].get(slot)
        if chosen == KEEP and current.get(slot):
            players[slot] = current[slot]
        elif chosen:
            players[slot] = people.find(circle, chosen)
        else:
            players[slot] = data[f"name_{slot}"].strip()
    return players


def _save(request, form, match=None):
    """
    Guarda el formulario y devuelve el partido, o None con el error puesto en el formulario, para no perder lo escrito. ``same`` queda en
    el formulario si ya hay otro que parece el mismo.
    """
    if not form.is_valid():
        return None
    data = form.cleaned_data
    try:
        limits.check(request, "note")
        return services.note(request.circle, {**{name: data[name] for name in ("played_on", "start_time", "place", "sets")},
                                              "players": _players(request.circle, data, match)},
                             match_id=match.public_id if match else None, confirm=bool(request.POST.get("confirm")))
    except ApiError as error:
        if error.status == 404:
            error = ApiError("cannot_add_player", _("Una de las personas ya no está disponible. Quítala o elige a otra."), 409)
        form.add_error("played_on" if error.code == "invalid_day" else None, error.detail)
        form.same = error.extra.get("match_id")
        return None


def _seat_choices(circle, form, match_card=None):
    """
    Lo que necesita ``js/friends-match.js`` para elegir a los jugadores: ``people`` (mi equipo y mis amigos), ``names`` (los que ya escribí
    otras veces) y ``seats`` (quién ocupa ahora cada puesto).
    """
    ids = sorted(set(circle.team) | circle.friends)
    rows = [row for row in cards.persons(circle, ids) if row["id"]]
    known = {row["id"]: row for row in rows}
    placed = {seat["slot"]: seat for pair in match_card["pairs"] for seat in pair} if match_card else {}
    seats = {}
    for seat in form.seats:
        occupant = placed.get(seat["slot"]) if seat["person"] == KEEP else known.get(seat["person"])
        if occupant:
            seats[seat["slot"]] = {"id": seat["person"], "name": occupant["name"], "photo": occupant["photo"],
                                   "locked": seat["slot"] in form.locked}
    taken = {row["name"] for row in rows}
    return {
        "people": [{"id": row["id"], "name": row["name"], "photo": row["photo"], "team": None if row["friend"] else row["team"],
                    "friend": row["friend"]} for row in sorted(rows, key=lambda row: (-row["matches"], row["name"]))],
        "names": [name for name in dict.fromkeys(services.names_played_with(circle.user)) if name not in taken], "seats": seats,
        "me": cards.persons(circle, [circle.user.pk])[0]}


def _form_page(request, form, match_card=None):
    """La página del formulario, para apuntar o cambiar."""
    return render(request, "friends_note.html", {
        "form": form, "same": _same_card(request.circle, getattr(form, "same", None)), "card": match_card, "choices": _seat_choices(request.circle, form, match_card),
        "back": reverse("friends_match", args=[match_card["id"]]) if match_card else reverse("friends")})


@friends_view
@require_http_methods(["GET", "POST"])
def note(request):
    """Apunta un partido. ``con`` deja ya puesta a una persona como pareja y ``dia`` elige el día."""
    if request.method == "POST":
        form = MatchForm(request.POST)
        match = _save(request, form)
        if match is None:
            return _form_page(request, form)
        match_answered.send(sender=None, user=request.user, match=match, data=request.POST)
        messages.success(request, _said(match))
        return redirect("friends_match", match.public_id)
    try:
        day = parse_date(request.GET.get("dia", ""))
    except ValueError:
        day = None
    form = MatchForm(initial={"played_on": day or timezone.localdate()}, people={OTHER_SLOTS[0]: request.GET.get("con", "")[:40]})
    return _form_page(request, form)


def _said(match):
    """Lo que se dice al apuntarlo: a quién le toca aceptarlo."""
    waiting = [p.user_id for p in match.players.all() if p.user_id and p.state == FriendMatchPlayer.PENDING]
    if not waiting:
        return _("Partido apuntado.")
    known = people.names(waiting)
    return ngettext("Partido apuntado. Falta que lo acepte %(names)s.", "Partido apuntado. Falta que lo acepten %(names)s.",
                    len(waiting)) % {"names": joined(first_name(known[pk]) for pk in waiting)}


@friends_view
@require_http_methods(["GET", "POST"])
def edit(request, match_id):
    """
    Cambia un partido que he apuntado. Si cambian el día o el resultado, los demás tienen que aceptarlo otra vez; quien ya lo aceptó no
    se puede cambiar de puesto.
    """
    match, card = _card(request.circle, match_id)
    if not card["can_edit"]:
        return redirect("friends_propose", match_id)
    players = {p.slot: p for p in match.players.all() if p.slot in OTHER_SLOTS}
    if request.method == "POST":
        form = MatchForm(request.POST)
    else:
        form = MatchForm(sets=match.sets, people={slot: KEEP for slot, p in players.items() if p.user_id},
                         initial={"played_on": match.played_on, "start_time": match.start_time, "place": match.place,
                                  **{f"name_{slot}": p.name for slot, p in players.items()}})
    form.locked = {slot for slot, p in players.items() if p.counted_on}
    if request.method == "POST" and _save(request, form, match):
        messages.success(request, _("Partido guardado."))
        return redirect("friends_match", match_id)
    return _form_page(request, form, card)


# ---------- Ver y responder ----------

@friends_view
@require_GET
def match_page(request, match_id):
    """
    El partido desde mi lado. Si espera mi respuesta, con los botones para aceptarlo, cambiar el resultado o decir «Yo no jugué»; si lo
    he apuntado yo, con lo que ha contestado cada uno. Lo de mi reloj lo pinta ``performance`` solo para mí.
    """
    match, card = _card(request.circle, match_id)
    waiting = card["can_accept"] and not card["counts"]
    same = services.same_as(request.circle, match, match.slot_of(request.user).slot) if waiting else None
    author = match.creator if match.creator_id not in (None, request.user.pk) and match.creator_id not in request.circle.blocked else None
    return render(request, "friends_match.html", {
        "card": card, "same": _same_card(request.circle, same), "author": cards.persons(request.circle, [author.pk])[0] if author else None,
        "with_you": cards.with_you(request.circle, author) if author else None})


@friends_view
@require_http_methods(["GET", "POST"])
def propose(request, match_id):
    """Propongo otro resultado a quien lo apuntó; mientras lo resuelve, el partido no me cuenta."""
    _match, card = _card(request.circle, match_id)
    if not card["can_propose"]:
        return redirect("friends_match", match_id)
    form, same = ResultForm(request.POST or None, sets=card["proposed"] or card["result"]), None
    if request.method == "POST" and form.is_valid():
        try:
            limits.check(request, "answer")
            kept = services.propose(request.circle, match_id, _version(request), form.cleaned_data["sets"], **_choice(request))
        except ApiError as error:
            form.add_error(None, error.detail)
            same = error.extra.get("match_id")
        else:
            if kept.public_id != match_id:
                _said_accepted(request, kept, match_id)
                return redirect("friends_match", kept.public_id)
            messages.success(request, _("Resultado enviado a %(name)s.") % {"name": first_name(card["noted_by"])})
            return redirect("friends_match", match_id)
    return render(request, "friends_propose.html", {"form": form, "card": card, "same": _same_card(request.circle, same)})


def _accept(request, match_id):
    """Aceptar el partido que he visto. Si ya tengo uno que parece el mismo, lo pregunta la página del partido."""
    try:
        match = services.accept(request.circle, match_id, _version(request), **_choice(request))
    except ApiError as error:
        if error.code == "duplicate_match":
            return redirect("friends_match", match_id)
        raise
    match_answered.send(sender=None, user=request.user, match=match, data=request.POST)
    _said_accepted(request, match, match_id)
    return redirect("friends_match", match.public_id) if match.public_id != match_id else None


def _leave(request, match_id):
    """«Yo no jugué» o borrar el que he apuntado."""
    services.leave(request.circle, match_id)
    messages.success(request, _("Partido quitado de tu lista."))
    return redirect("friends")


def _resolve(request, match_id):
    """Aceptar el resultado que propone un jugador (``slot``) o dejar el mío (``keep``)."""
    try:
        slot, sets = int(request.POST.get("slot", "")), json.loads(request.POST.get("result", ""))
    except ValueError:
        return HttpResponseBadRequest()
    services.answer_proposal(request.circle, match_id, slot, sets, not request.POST.get("keep"))
    return None


ANSWERS = {"accept": _accept, "leave": _leave, "resolve": _resolve}


@friends_view
@require_POST
def answer(request, match_id):
    """Lo que puedo hacer con un partido (``action``): aceptarlo, quitarme de él o resolver otro resultado."""
    action = ANSWERS.get(request.POST.get("action"))
    if action is None:
        return HttpResponseBadRequest()
    limits.check(request, "answer")
    return action(request, match_id) or go_back(request, "friends_match", match_id)


# ---------- Enlace para quien no tiene cuenta ----------

@friends_view
@require_http_methods(["GET", "POST"])
def invite_player(request, match_id, slot):
    """El enlace de un puesto sin cuenta, de un solo uso y 7 días. Solo lo ve y lo crea quien apuntó el partido."""
    if request.method == "POST":
        limits.check(request, "link")
        services.new_link(request.circle, match_id, slot)
        return redirect("friends_invite_player", match_id, slot)
    match, card = _card(request.circle, match_id)
    seat = next((s for pair in card["pairs"] for s in pair if s["slot"] == slot and s["can_invite"]), None)
    if seat is None:
        raise Http404
    place = match.players.filter(slot=slot).first()
    valid = place and place.link_token and place.link_expires_at > timezone.now()
    return render(request, "friends_invite.html", {
        "link": shared_link(request, "friends_join", place.link_token) if valid else None, "expires": place.link_expires_at if place else None,
        "seat": seat, "card": card})


@friends_view
@require_http_methods(["GET", "POST"])
def join(request, token):
    """El partido que ofrece un enlace: quién lo apuntó, el día y el resultado, sin los nombres de los demás. Con POST ocupo el puesto."""
    limits.check(request, "link")
    if request.method == "POST":
        try:
            match = services.join(request.circle, token, _version(request), **_choice(request))
        except ApiError as error:
            if error.code == "duplicate_match":
                return redirect("friends_join", token)
            raise
        match_answered.send(sender=None, user=request.user, match=match, data=request.POST)
        _said_accepted(request, match)
        return redirect("friends_match", match.public_id)
    try:
        match, place = services.by_link(request.circle, token)
    except ApiError as error:
        if error.code == "already_in_match":
            return redirect("friends_match", error.extra["match_id"])
        raise
    return render(request, "friends_join.html", {
        "card": cards.invite_card(match, place), "same": _same_card(request.circle, services.same_as(request.circle, match, place.slot))})
