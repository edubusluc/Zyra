"""
Vistas de Amigos (``/api/v1/friends/matches…``), la parte de los partidos: apuntar, aceptar, proponer otro resultado, «Yo no jugué» y el
enlace para quien no tiene cuenta. Las reglas están en ``friends.services``; un partido que no se juega responde 404.
"""
import datetime

from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _

from friends import cards, limits, people, results, services
from friends.models import OTHER_SLOTS

from .errors import ApiError
from .fields import choice_field, invalid, text_field
from .responses import json_ok
from .views_friends import FriendsView, flag, page_of


# ---------- Lectura del cuerpo ----------

def sets_field(body, name, required=False):
    """Hasta tres sets terminados ``[propios, rivales]``; [] si falta y es opcional."""
    value = body.get(name)
    if value is None and not required:
        return []
    if not isinstance(value, list) or not all(isinstance(pair, list) and len(pair) == 2 for pair in value):
        raise invalid(name)
    if any(isinstance(games, bool) or not isinstance(games, int) or not 0 <= games <= 99 for pair in value for games in pair):
        raise invalid(name)
    try:
        return results.clean_sets(value)
    except ValidationError as error:
        raise ApiError("invalid_field", error.messages[0], 400) from error


def _day(body):
    """Día del partido (``2026-12-17``)."""
    try:
        return datetime.date.fromisoformat(text_field(body, "date", max_length=10))
    except ValueError as error:
        raise invalid("date") from error


def _time(body):
    """Hora (``20:00``) o None. La escribe la persona: la app no debe copiarla de la grabación."""
    value = text_field(body, "time", required=False, max_length=5, pattern=r"(\d\d:\d\d)?")
    try:
        return datetime.time.fromisoformat(value) if value else None
    except ValueError as error:
        raise invalid("time") from error


def _player(circle, value, name):
    """Un jugador: ``{"id"}`` de una persona, ``{"name"}`` escrito o null."""
    if value is None:
        return ""
    if not isinstance(value, dict) or ("id" in value) == ("name" in value):
        raise invalid(name)
    if "id" in value:
        return people.find(circle, text_field(value, "id", max_length=40))
    return text_field(value, "name", max_length=100).strip()


def _match_data(circle, body):
    """El partido que llega, con los nombres de ``services.note``."""
    rivals = body.get("rivals")
    if not isinstance(rivals, list) or len(rivals) != 2:
        raise invalid("rivals")
    places = zip(OTHER_SLOTS, (("partner", body.get("partner")), ("rivals", rivals[0]), ("rivals", rivals[1])))
    return {"played_on": _day(body), "start_time": _time(body), "place": text_field(body, "place", required=False, max_length=100).strip(),
            "sets": sets_field(body, "result"), "players": {slot: _player(circle, value, name) for slot, (name, value) in places}}


def _version(body):
    """La versión del partido que la persona ha visto."""
    value = body.get("version")
    if isinstance(value, bool) or not isinstance(value, int):
        raise invalid("version")
    return value


def _choice(body):
    """Si ya tenía un partido que parece el mismo: ``confirm`` (son dos) o ``same`` (es ese)."""
    return {name: body.get(name) is True for name in ("confirm", "same")}


def _shown(circle, match_id, status=200):
    """El partido tal y como queda para quien pregunta."""
    match, _mine = services.match_for(circle, match_id)
    return json_ok({"match": cards.match_cards(circle, [match])[0]}, status=status)


# ---------- Vistas ----------

class FriendMatchesView(FriendsView):
    """``/api/v1/friends/matches``: mis partidos y apuntar uno."""

    def get(self, request):
        """``list``: ``mine`` (por defecto; los que me cuentan) o ``requests`` (por aceptar). De 20 en 20."""
        kind = choice_field(request.GET, "list", ("mine", "requests"), "mine")
        found = services.matches_of(request.circle) if kind == "mine" else services.requests_for(request.circle)
        rows, page = page_of(request, found)
        return json_ok({"matches": cards.match_cards(request.circle, rows), **page})

    def post(self, request):
        """
        Apunta un partido: ``date``, ``time``, ``place``, ``result``, ``partner`` y ``rivals`` (siempre dos). Cada jugador es
        ``{"id"}``, ``{"name"}`` o null. 409 ``duplicate_match`` (con ``match_id``) si ya hay uno que parece el mismo: se repite con
        ``"confirm": true``.
        """
        limits.check(request, "note")
        body = self.json_body(request)
        match = services.note(request.circle, _match_data(request.circle, body), confirm=body.get("confirm") is True)
        return _shown(request.circle, match.public_id, status=201)


class FriendMatchView(FriendsView):
    """``/api/v1/friends/matches/<id>``: ver, cambiar y borrar un partido o quitarme de él."""

    def get(self, request, match_id):
        """El partido desde mi lado. 404 si no lo juego."""
        return _shown(request.circle, match_id)

    def put(self, request, match_id):
        """
        Lo cambia quien lo apuntó, con el mismo cuerpo que al apuntarlo. Si cambian el día o el resultado, los demás tienen que aceptarlo
        otra vez. 409 ``player_accepted`` si se quita a quien ya aceptó.
        """
        limits.check(request, "note")
        body = self.json_body(request)
        services.note(request.circle, _match_data(request.circle, body), match_id=match_id, confirm=body.get("confirm") is True)
        return _shown(request.circle, match_id)

    def delete(self, request, match_id):
        """«Borrar partido» de quien lo apuntó (los que lo aceptaron lo conservan) o «Yo no jugué» de los demás."""
        services.leave(request.circle, match_id)
        return json_ok({"deleted": True})


class FriendMatchAnswerView(FriendsView):
    """``POST /api/v1/friends/matches/<id>/answer``: aceptar un partido o proponer otro resultado."""

    def post(self, request, match_id):
        """
        Cuerpo ``{"version"}`` y, para proponer, ``result`` desde mi lado. 409 ``match_changed`` si el partido cambió después de verlo
        y ``duplicate_match`` (con ``match_id``) si ya tenía otro que parece el mismo: se repite con ``"confirm": true`` si son dos o con
        ``"same": true`` si es ese. Devuelve el partido que se queda.
        """
        limits.check(request, "answer")
        body = self.json_body(request)
        version = _version(body)
        if "result" in body:
            kept = services.propose(request.circle, match_id, version, sets_field(body, "result", required=True), **_choice(body))
        else:
            kept = services.accept(request.circle, match_id, version, **_choice(body))
        return _shown(request.circle, kept.public_id)


class FriendProposalView(FriendsView):
    """``POST /api/v1/friends/matches/<id>/players/<puesto>/proposal``: resolver el resultado que propone un jugador."""

    def post(self, request, match_id, slot):
        """Quien apuntó el partido: ``{"accept", "result"}``, con el ``result`` de ``proposals`` que vio."""
        limits.check(request, "answer")
        body = self.json_body(request)
        services.answer_proposal(request.circle, match_id, int(slot), sets_field(body, "result", required=True), flag(body, "accept", required=True))
        return _shown(request.circle, match_id)


class FriendPlaceLinkView(FriendsView):
    """``POST /api/v1/friends/matches/<id>/players/<puesto>/link``: enlace para quien no tiene cuenta."""

    def post(self, request, match_id, slot):
        """Vale una vez y 7 días; el anterior deja de valer. Solo quien apuntó el partido."""
        limits.check(request, "link")
        place = services.new_link(request.circle, match_id, int(slot))
        return json_ok({"token": place.link_token, "expires": place.link_expires_at.isoformat()}, status=201)


class FriendInviteView(FriendsView):
    """``/api/v1/friends/invites/<token>``: el partido que ofrece un enlace."""

    def get(self, request, token):
        """Quién lo apuntó, el día y el resultado, sin los nombres de los demás. 404 si no vale y 410 ``link_expired``."""
        limits.check(request, "link")
        return json_ok({"match": cards.invite_card(*services.by_link(request.circle, token))})

    def post(self, request, token):
        """Ocupa el puesto y acepta el partido: ``{"version"}``. 409 ``duplicate_match``, como al aceptar."""
        limits.check(request, "link")
        body = self.json_body(request)
        match = services.join(request.circle, token, _version(body), **_choice(body))
        return _shown(request.circle, match.public_id)
