"""
Web de Amigos (``/amigos/``), la parte de las personas: portada, listas, perfiles, solicitudes, avisos, enlace y privacidad. Los
partidos están en ``views_matches``.

Las reglas viven en ``people`` y ``services``, los mismos que usa la app; lo que se pinta sale de ``cards``, con su lista cerrada de
campos. Ningún dato del reloj pasa por aquí.
"""
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404, HttpResponseBadRequest, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core import seo

from . import cards, limits, notices, people, services
from .forms import PhotoForm
from .models import Block, Notice, Report
from .qr import qr_path
from .web import friends_view, go_back, safe_next

PAGE_SIZE = 20
# Cuántos se ven en cada bloque de la portada.
HOME_ROWS = 5
HOME_REQUESTS = 2
# Palabra de la dirección y lista de ``people.listing``.
LISTS = {"siguiendo": "following", "seguidores": "followers", "amigos": "friends", "equipo": "team"}
TABS = ("siguiendo", "seguidores", "amigos")
OPTIONS = ("public", "show_matches", "show_balance")


def page_of(request, items):
    """La página pedida (``page``), de 20 en 20."""
    return Paginator(items, PAGE_SIZE).get_page(request.GET.get("page"))


def list_name(kind):
    """Nombre de una lista de personas."""
    return {"siguiendo": _("Siguiendo"), "seguidores": _("Seguidores"), "amigos": _("Amigos"), "equipo": _("De tu equipo")}[kind]


# ---------- Entrar y portada ----------

@friends_view(needs_profile=False)
@require_http_methods(["GET", "POST"])
def start(request):
    """La primera vez: elegir si el perfil es público o privado. Después sigue a donde iba (``next``)."""
    target = safe_next(request.POST.get("next") or request.GET.get("next") or "")
    if request.profile is None and request.method == "POST" and request.POST.get("public") in ("0", "1"):
        request.profile = people.save_profile(request.user, public=request.POST["public"] == "1")
    if request.profile is not None:
        return redirect(target or "friends")
    return render(request, "friends_start.html", {"next": target, "waiting": services.requests_for(request.circle).count()})


@friends_view
@require_GET
def home(request):
    """
    Portada: los partidos por aceptar, los últimos, mis listas (``lista``) y compañeros de equipo a los que aún no sigo. Con ``q`` busca
    entre mi equipo y mis amigos, y en nadie más.
    """
    circle, text = request.circle, request.GET.get("q", "").strip()[:100]
    if text:
        limits.check(request, "search")
    tab = request.GET.get("lista")
    tab = tab if tab in TABS else TABS[0]
    found = people.search(circle, text) if text else people.listing(circle, LISTS[tab])
    waiting, matches = services.requests_for(circle), services.matches_of(circle)
    team = [pk for pk in people.listing(circle, "team") if pk not in circle.following | circle.requested]
    return render(request, "friends.html", {
        "q": text, "tab": tab, "tabs": [(kind, list_name(kind), len(people.listing(circle, LISTS[kind]))) for kind in TABS],
        "found": cards.persons(circle, found[:HOME_ROWS]), "found_count": len(found), "waiting_count": waiting.count(),
        "waiting": cards.match_cards(circle, waiting[:HOME_REQUESTS]), "matches": cards.match_cards(circle, matches[:HOME_ROWS]),
        "matches_count": matches.count(), "team": cards.persons(circle, team[:HOME_ROWS]), "team_count": len(team),
        "follow_requests": people.requests_for(circle).count()})


@friends_view
@require_GET
def people_list(request, kind):
    """Una de mis listas entera, de 20 en 20."""
    if kind not in LISTS:
        raise Http404
    page = page_of(request, people.listing(request.circle, LISTS[kind]))
    return render(request, "friends_people.html", {
        "title": list_name(kind), "page": page, "rows": cards.persons(request.circle, list(page)), "back": reverse("friends"),
        "back_name": _("Amigos")})


# ---------- Perfil de una persona ----------

@friends_view
@require_GET
def person(request, person_id):
    """
    El perfil de una persona, con lo que ella enseña y yo puedo ver, y el balance de los partidos que hemos aceptado los dos. Si está
    bloqueada o no existe, 404.
    """
    limits.check(request, "profile")
    user = people.find(request.circle, person_id)
    if user == request.user:
        return redirect("friends_me")
    card = cards.profile_card(request.circle, user)
    page = page_of(request, cards.shown_matches(request.circle, user)) if card["shows_matches"] else None
    return render(request, "friends_person.html", {
        "card": card, "person": card["person"], "page": page, "rows": cards.shown_rows(request.circle, list(page)) if page else [],
        "can_tag": request.circle.can_tag(user.pk), "reasons": Report.REASONS})


@friends_view
@require_GET
def person_people(request, person_id, kind):
    """Los seguidores o los seguidos de una persona: solo salen los perfiles que yo podría abrir y se dice cuántos más hay."""
    if kind not in ("seguidores", "siguiendo"):
        raise Http404
    limits.check(request, "profile")
    user = people.find(request.circle, person_id)
    ids, hidden = people.listing_of(request.circle, people.profile_of(user), LISTS[kind])
    page, name = page_of(request, ids), people.names([user.pk])[user.pk]
    return render(request, "friends_people.html", {
        "title": list_name(kind), "page": page, "rows": cards.persons(request.circle, list(page)), "hidden": hidden,
        "back": reverse("friends_person", args=[person_id]), "back_name": name})


def _follow(request, user):
    """Seguir o pedirlo."""
    limits.check(request, "follow")
    people.follow(request.user, user)


def _unfollow(request, user):
    """Dejar de seguir o retirar la solicitud."""
    people.unfollow(request.user, user)


def _remove(request, user):
    """Quitar a un seguidor."""
    people.remove_follower(request.user, user)
    messages.success(request, _("Ya no te sigue."))


def _block(request, user):
    """Bloquear; su perfil deja de existir para mí, así que se vuelve a la portada."""
    people.block(request.user, user)
    messages.success(request, _("Cuenta bloqueada. Puedes desbloquearla en tu perfil."))
    return redirect("friends")


def _report(request, user):
    """Denunciar con uno de los motivos."""
    reason = request.POST.get("reason")
    if reason not in dict(Report.REASONS):
        messages.error(request, _("Elige un motivo."))
        return
    limits.check(request, "report")
    people.report(request.user, user, reason)
    messages.success(request, _("Denuncia enviada. La revisará el equipo de Zyra."))


ACTIONS = {"follow": _follow, "unfollow": _unfollow, "remove": _remove, "block": _block, "report": _report}


@friends_view
@require_POST
def person_action(request, person_id):
    """Lo que puedo hacer con una persona (``action``): seguir, dejar de seguir, quitarla de mis seguidores, bloquear o denunciar."""
    action = ACTIONS.get(request.POST.get("action"))
    if action is None:
        return HttpResponseBadRequest()
    return action(request, people.find(request.circle, person_id)) or go_back(request, "friends_person", person_id)


# ---------- Solicitudes y avisos ----------

@friends_view
@require_GET
def requests_list(request):
    """Quién quiere seguirme, con los amigos en común."""
    page = page_of(request, list(people.requests_for(request.circle).values_list("follower_id", flat=True)))
    ids = list(page)
    common = people.common_friends(request.circle, ids)
    rows = [{**row, "common": common[pk]} for pk, row in zip(ids, cards.persons(request.circle, ids))]
    return render(request, "friends_requests.html", {"page": page, "rows": rows})


@friends_view
@require_POST
def answer_request(request, person_id):
    """Acepta (``accept=1``) o rechaza una solicitud. El rechazo no se le dice a quien la hizo."""
    people.answer_request(request.circle, people.find(request.circle, person_id), request.POST.get("accept") == "1")
    return go_back(request, "friends_requests")


@friends_view
@require_GET
def notice_list(request):
    """Los avisos, el más reciente primero. Al abrirlos quedan leídos (esta vez aún se ve cuáles eran nuevos)."""
    page = page_of(request, notices.visible(request.user, request.circle.blocked))
    rows = cards.notice_rows(request.circle, list(page))
    Notice.objects.filter(user=request.user, read=False).update(read=True)
    return render(request, "friends_notices.html", {"page": page, "rows": rows})


# ---------- Mi perfil ----------

@friends_view
@require_GET
def my_profile(request):
    """Mi perfil: foto, quién lo ve, qué enseña y las cuentas que he bloqueado."""
    blocks = list(Block.objects.filter(blocker=request.user).order_by("-created_at"))
    known = people.names([b.blocked_id for b in blocks])
    return render(request, "friends_me.html", {
        "me": cards.me(request.circle, request.profile), "balance": cards.my_balance(request.user),
        "waiting": people.requests_for(request.circle).count(),
        "blocks": [{"id": b.public_id, "name": known[b.blocked_id]} for b in blocks]})


@friends_view
@require_POST
def save_option(request):
    """
    Guarda una opción del perfil (``option``: ``public``, ``show_matches`` o ``show_balance``) según venga marcado ``on``. A una petición
    de fetch le responde ``{message}``.
    """
    name = request.POST.get("option")
    if name not in OPTIONS:
        return HttpResponseBadRequest()
    people.save_profile(request.user, **{name: bool(request.POST.get("on"))})
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return JsonResponse({"message": _("Guardado")})
    messages.success(request, _("Guardado"))
    return redirect("friends_me")


@friends_view
@require_POST
def save_photo(request):
    """Cambia la foto del perfil o, con ``remove``, la quita."""
    if request.POST.get("remove"):
        request.profile.photo = None
        request.profile.save(update_fields=["photo"])
        messages.success(request, _("Foto quitada."))
        return redirect("friends_me")
    limits.check(request, "photo")
    form = PhotoForm(request.POST, request.FILES, instance=request.profile)
    form.uploader = request.user
    if not request.FILES.get("photo"):
        messages.error(request, _("Elige una foto."))
    elif form.is_valid():
        with transaction.atomic():
            form.save()
        messages.success(request, _("Foto guardada."))
    else:
        messages.error(request, form.errors["photo"][0])
    return redirect("friends_me")


@friends_view
@require_GET
def preview(request):
    """«Verlo como otra persona»: mi perfil para alguien con cuenta que no me conoce."""
    stranger = people.Stranger()
    card = cards.profile_card(stranger, request.user)
    page = page_of(request, cards.shown_matches(stranger, request.user)) if card["shows_matches"] else None
    return render(request, "friends_person.html", {
        "card": card, "person": card["person"], "page": page, "rows": cards.shown_rows(stranger, list(page)) if page else [],
        "previewing": True})


@friends_view
@require_POST
def unblock(request, block_id):
    """Desbloquea una cuenta. No se recupera el seguimiento."""
    if not Block.objects.filter(blocker=request.user, public_id=block_id).delete()[0]:
        raise Http404
    messages.success(request, _("Cuenta desbloqueada."))
    return redirect("friends_me")


# ---------- Enlace o QR ----------

def shared_link(request, name, token):
    """``{"url", "qr"}`` de un enlace para compartir, con el dominio oficial de Zyra."""
    url = seo.site_base(request) + reverse(name, args=[token])
    return {"url": url, "qr": qr_path(url)}


@friends_view
@require_http_methods(["GET", "POST"])
def invite(request):
    """El enlace (y su QR) para que alguien me siga. Con POST se crea uno nuevo, que vale 24 horas, y el anterior deja de valer."""
    if request.method == "POST":
        limits.check(request, "link")
        people.new_link(request.profile)
        return redirect("friends_invite")
    profile = request.profile
    valid = profile.link_token and profile.link_expires_at > timezone.now()
    return render(request, "friends_invite.html", {
        "link": shared_link(request, "friends_link", profile.link_token) if valid else None, "expires": profile.link_expires_at})


@friends_view
@require_http_methods(["GET", "POST"])
def open_link(request, token):
    """El enlace de otra persona: quién es y el botón de seguirla, que vale también si su perfil es privado."""
    limits.check(request, "link")
    profile = people.by_link(request.circle, token)
    if profile.user_id == request.user.pk:
        return redirect("friends_me")
    if request.method == "POST":
        people.follow(request.user, profile.user, by_link=True)
        return redirect("friends_person", profile.public_id)
    return render(request, "friends_link.html", {"person": cards.link_card(request.circle, profile)})
