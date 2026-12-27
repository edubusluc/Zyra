"""
Vistas de Amigos (``/api/v1/friends/…``), la parte de las personas: perfil, buscador, seguir, bloquear, denunciar, enlace y avisos. Los
partidos están en ``views_friend_matches``.

Las reglas viven en ``friends``; aquí se valida lo que llega y se devuelve lo que preparan ``friends.cards``. A quien no se puede ver se
le trata como si no existiera (404).
"""
from django.core.paginator import Paginator
from django.utils.translation import gettext as _

from core import ratelimit
from friends import cards, notices, people, services, switch
from friends.models import Block, Notice, Report

from .errors import ApiError
from .fields import choice_field, invalid, text_field
from .responses import json_ok
from .views_base import ApiView

PAGE_SIZE = 20
HOUR = 60 * 60
# Por cuenta. El buscador se teclea letra a letra; lo demás frena a quien quiera molestar o recorrer perfiles.
SEARCH_LIMIT, SEARCH_WINDOW = 60, 60
PROFILE_LIMIT = 200
FOLLOW_LIMIT = 40
LINK_LIMIT = 30
REPORT_LIMIT = 10


def limit(request, scope, times, window=HOUR):
    """429 si la cuenta pasa de ``times`` en ``window`` segundos."""
    if ratelimit.too_many_user(request, f"friends-{scope}", times, window):
        raise ApiError("rate_limited", _("Demasiadas peticiones. Espera un momento."), 429, {"Retry-After": str(window)})


def flag(body, name, required=False):
    """Booleano del cuerpo; None si falta y es opcional."""
    value = body.get(name)
    if value is None and not required:
        return None
    if not isinstance(value, bool):
        raise invalid(name)
    return value


def page_of(request, items):
    """``(elementos de la página pedida, {"page", "pages", "total"})``, de 20 en 20."""
    page = Paginator(items, PAGE_SIZE).get_page(request.GET.get("page"))
    return list(page), {"page": page.number, "pages": page.paginator.num_pages, "total": page.paginator.count}


class FriendsView(ApiView):
    """
    Base de Amigos: 403 ``friends_off`` si está apagado y 409 ``choose_visibility`` si la persona aún no ha elegido si su perfil es
    público o privado (salvo en las vistas con ``needs_profile`` falso). Deja sus relaciones en ``request.circle``.
    """
    needs_profile = True

    def check_access(self, request):
        """Token y límites de siempre y, después, el interruptor y el perfil."""
        super().check_access(request)
        if not switch.is_enabled():
            raise ApiError("friends_off", _("Amigos todavía no está disponible."), 403)
        request.profile = people.profile_of(request.user)
        if self.needs_profile and request.profile is None:
            raise ApiError("choose_visibility", _("Elige si tu perfil es público o privado."), 409)
        request.circle = people.Circle(request.user)


class FriendsHomeView(FriendsView):
    """``GET /api/v1/friends``: la portada de Amigos."""
    needs_profile = False

    def get(self, request):
        """
        ``profile`` (null: hay que elegir público o privado antes de seguir), ``requests`` (partidos por aceptar), ``balance``,
        ``follow_requests`` y ``unread`` (cuántos avisos sin leer). Sin perfil, los partidos por aceptar solo se cuentan.
        """
        circle, waiting = request.circle, services.requests_for(request.circle)
        if request.profile is None:
            return json_ok({"profile": None, "name": people.names([request.user.pk])[request.user.pk], "requests_count": waiting.count()})
        return json_ok({
            "profile": cards.me(circle, request.profile), "requests_count": waiting.count(), "requests": cards.match_cards(circle, waiting[:5]),
            "balance": cards.my_balance(request.user), "min_matches": cards.MIN_MATCHES,
            "follow_requests": people.requests_for(circle).count(),
            "unread": notices.visible(request.user, circle.blocked).filter(read=False).count()})


class MyProfileView(FriendsView):
    """``/api/v1/friends/profile``: el perfil propio."""
    needs_profile = False

    def get(self, request):
        """Mi perfil; con ``preview=1``, como lo ve otra cuenta que no me conoce."""
        if request.profile is None:
            raise ApiError("choose_visibility", _("Elige si tu perfil es público o privado."), 409)
        if request.GET.get("preview"):
            stranger = people.Stranger()
            found = cards.shown_matches(stranger, request.user) if stranger.can_see(request.profile) else []
            return json_ok({**cards.profile_card(stranger, request.user), "matches": cards.shown_rows(stranger, found[:PAGE_SIZE])})
        return json_ok({"profile": cards.me(request.circle, request.profile)})

    def patch(self, request):
        """
        Entra en Amigos (la primera vez, con ``public`` obligatorio) o cambia ``public``, ``show_matches`` y ``show_balance``. Al pasar a
        público se aceptan las solicitudes pendientes.
        """
        body = self.json_body(request)
        profile = people.save_profile(request.user, **{name: flag(body, name) for name in ("public", "show_matches", "show_balance")})
        return json_ok({"profile": cards.me(request.circle, profile)}, status=200 if request.profile else 201)


class PeopleView(FriendsView):
    """``GET /api/v1/friends/people``: el buscador y mis listas."""

    def get(self, request):
        """
        Con ``q`` busca entre mis compañeros de equipo y mis amigos, y en nadie más. Sin él, ``list``: ``following`` (por defecto),
        ``followers``, ``friends`` o ``team``. De 20 en 20 (``page``).
        """
        limit(request, "search", SEARCH_LIMIT, SEARCH_WINDOW)
        text = request.GET.get("q", "").strip()[:100]
        kind = choice_field(request.GET, "list", ("following", "followers", "friends", "team"), "following")
        ids = people.search(request.circle, text) if text else people.listing(request.circle, kind)
        rows, page = page_of(request, ids)
        return json_ok({"people": cards.persons(request.circle, rows), **page})


class PersonView(FriendsView):
    """``GET /api/v1/friends/people/<id>``: el perfil de una persona."""

    def get(self, request, person_id):
        """
        ``person``, ``counts``, ``visible``, ``balance`` y ``shows_matches`` (si los enseña y puedo verlos) y ``with_you``: el balance
        de los partidos que hemos aceptado los dos.
        """
        limit(request, "profile", PROFILE_LIMIT)
        return json_ok(cards.profile_card(request.circle, people.find(request.circle, person_id)))


class PersonMatchesView(FriendsView):
    """``GET /api/v1/friends/people/<id>/matches``: los partidos que enseña en su perfil."""

    def get(self, request, person_id):
        """De 20 en 20. Los nombres que no puedo ver salen como «Jugador». 404 si no puedo ver el perfil."""
        limit(request, "profile", PROFILE_LIMIT)
        found = cards.shown_matches(request.circle, people.find(request.circle, person_id))
        rows, page = page_of(request, found)
        return json_ok({"matches": cards.shown_rows(request.circle, rows), **page})


class PersonListView(FriendsView):
    """``GET /api/v1/friends/people/<id>/<followers|following>``: sus seguidores o a quién sigue."""

    def get(self, request, person_id, kind):
        """Solo salen los perfiles que puedo ver; ``hidden`` dice cuántos más hay. 404 si no puedo ver el suyo."""
        limit(request, "profile", PROFILE_LIMIT)
        profile = people.profile_of(people.find(request.circle, person_id))
        ids, hidden = people.listing_of(request.circle, profile, kind)
        rows, page = page_of(request, ids)
        return json_ok({"people": cards.persons(request.circle, rows), "hidden": hidden, **page})


class FollowView(FriendsView):
    """``/api/v1/friends/people/<id>/follow``: seguir y dejar de seguir."""

    def post(self, request, person_id):
        """``following``: ``yes`` si el perfil es público y ``requested`` si es privado. 403 ``email_unverified`` sin email confirmado."""
        target = people.find(request.circle, person_id)
        limit(request, "follow", FOLLOW_LIMIT)
        row = people.follow(request.user, target)
        return json_ok({"following": "yes" if row.accepted else "requested"})

    def delete(self, request, person_id):
        """Deja de seguirle o retira la solicitud."""
        people.unfollow(request.user, people.find(request.circle, person_id))
        return json_ok({"following": "no"})


class FollowerView(FriendsView):
    """``DELETE /api/v1/friends/people/<id>/follower``: quitar a un seguidor."""

    def delete(self, request, person_id):
        """Deja de seguirme, sin aviso."""
        people.remove_follower(request.user, people.find(request.circle, person_id))
        return json_ok({"follows_you": False})


class BlockView(FriendsView):
    """``POST /api/v1/friends/people/<id>/block``: bloquear."""

    def post(self, request, person_id):
        """Dejamos de seguirnos y de vernos en las dos direcciones, sin aviso."""
        people.block(request.user, people.find(request.circle, person_id))
        return json_ok({"blocked": True})


class BlockedView(FriendsView):
    """``GET /api/v1/friends/blocked`` y ``DELETE /api/v1/friends/blocked/<id>``: las cuentas que he bloqueado."""

    def get(self, request, block_id=None):
        """``blocked``: ``id`` (del bloqueo, para quitarlo) y ``name``."""
        rows = list(Block.objects.filter(blocker=request.user).order_by("-created_at"))
        known = people.names([r.blocked_id for r in rows])
        return json_ok({"blocked": [{"id": r.public_id, "name": known[r.blocked_id]} for r in rows]})

    def delete(self, request, block_id=None):
        """Desbloquea. No se recupera el seguimiento."""
        if not Block.objects.filter(blocker=request.user, public_id=block_id or "").delete()[0]:
            raise people.not_found()
        return json_ok({"blocked": False})


class ReportView(FriendsView):
    """``POST /api/v1/friends/people/<id>/report``: denunciar."""

    def post(self, request, person_id):
        """Cuerpo ``{"reason"}`` (``identity``, ``name``, ``fake_matches``, ``harassment`` u ``other``). Lo revisa el personal de Zyra."""
        target = people.find(request.circle, person_id)
        reason = choice_field(self.json_body(request), "reason", dict(Report.REASONS), None)
        limit(request, "report", REPORT_LIMIT)
        people.report(request.user, target, reason)
        return json_ok({"reported": True}, status=201)


class FollowRequestsView(FriendsView):
    """``GET /api/v1/friends/follow-requests``: quién quiere seguirme."""

    def get(self, request):
        """De 20 en 20; cada persona con ``common_friends`` (cuántos amigos en común)."""
        ids = list(people.requests_for(request.circle).values_list("follower_id", flat=True))
        rows, page = page_of(request, ids)
        common = people.common_friends(request.circle, rows)
        return json_ok({"people": [{**person, "common_friends": common[pk]}
                                   for pk, person in zip(rows, cards.persons(request.circle, rows))], **page})


class FollowRequestView(FriendsView):
    """``POST /api/v1/friends/follow-requests/<id>``: responder a una solicitud."""

    def post(self, request, person_id):
        """Cuerpo ``{"accept"}``. El rechazo no se le dice a quien la hizo."""
        accept = flag(self.json_body(request), "accept", required=True)
        people.answer_request(request.circle, people.find(request.circle, person_id), accept)
        return json_ok({"accepted": accept})


class LinkView(FriendsView):
    """``POST /api/v1/friends/link``: el enlace (o QR) para que alguien me siga."""

    def post(self, request):
        """Crea uno nuevo, que vale 24 horas; el anterior deja de valer."""
        limit(request, "link", LINK_LIMIT)
        profile = people.new_link(request.profile)
        return json_ok({"token": profile.link_token, "expires": profile.link_expires_at.isoformat()}, status=201)


class LinkTokenView(FriendsView):
    """``/api/v1/friends/link/<token>``: abrir el enlace de otra persona."""

    def get(self, request, token):
        """De quién es, aunque su perfil sea privado. 404 si no vale y 410 ``link_expired`` si caducó."""
        limit(request, "link", LINK_LIMIT)
        return json_ok({"person": cards.link_card(request.circle, people.by_link(request.circle, token))})

    def post(self, request, token):
        """Le sigo al momento, también si su perfil es privado."""
        limit(request, "link", LINK_LIMIT)
        people.follow(request.user, people.by_link(request.circle, token).user, by_link=True)
        return json_ok({"following": "yes"})


class NoticesView(FriendsView):
    """``/api/v1/friends/notices``: los avisos."""

    def get(self, request):
        """De 20 en 20, el más reciente primero: ``kind``, ``person``, ``text``, ``match`` (``id`` y ``date``, o null), ``at`` y ``read``."""
        rows, page = page_of(request, notices.visible(request.user, request.circle.blocked))
        return json_ok({"notices": cards.notice_rows(request.circle, rows), **page})

    def post(self, request):
        """Los marca todos como leídos."""
        return json_ok({"read": Notice.objects.filter(user=request.user, read=False).update(read=True)})
