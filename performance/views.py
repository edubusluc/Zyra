"""
Web de Rendimiento (``/rendimiento/``): menú con la comparativa, partidos grabados, ficha de cada uno, entrenamientos y opciones.

Todo es de la cuenta que ha entrado, tenga equipo o no: ninguna vista recibe a otra persona. Con el interruptor del back-office
apagado responden 404. Las reglas están en ``services`` y ``matches``; las cifras, en ``panels``.
"""
from functools import wraps
from uuid import UUID

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404, HttpResponseBadRequest, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core.spaces import user_clubs

from friends import switch as friends_switch
from friends.models import FriendMatch
from friends.services import is_private

from . import matches, panels, queries, services, switch, watch
from .forms import MaxPulseForm, TrainingForm
from .models import Recording

PAGE_SIZE = 20
PERIODS = ("3m", "season", "all")
# Interruptores de Opciones: nombre en el formulario y argumento de ``services.update_settings``.
TOGGLES = ("consent", "save_pulse", "auto_import")


def performance_view(view):
    """Vista de Rendimiento: con sesión iniciada y 404 si está apagado. Los datos de salud nunca se guardan en cachés."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        """Comprueba el interruptor y marca la respuesta como privada."""
        if not switch.is_enabled():
            raise Http404
        response = view(request, *args, **kwargs)
        response["Cache-Control"] = "no-store, private"
        return response
    return login_required(wrapper)


def _own(request, workout_id):
    """La grabación de la cuenta con ese id; 404 si no existe o es de otra persona."""
    recording = queries.recordings(request.user).filter(workout_id=workout_id).first()
    if recording is None:
        raise Http404
    return recording


@performance_view
@require_GET
def menu(request):
    """Menú de inicio: la media de competitivos y amistosos, el último partido, todos los partidos y las opciones."""
    found = list(queries.recordings(request.user))
    if not found:
        return render(request, "performance_empty.html")
    prefs = services.settings_for(request.user)
    return render(request, "performance.html", {"menu": panels.menu(request.user, found), "connected": prefs.consent_at is not None})


@performance_view
@require_GET
def comparison(request):
    """Competitivos frente a amistosos y entrenamientos en un periodo (``periodo``: ``3m``, ``season`` o ``all``)."""
    period = request.GET.get("periodo")
    period = period if period in PERIODS else "all"
    found = panels.in_period(list(queries.recordings(request.user)), period)
    names = {"3m": _("3 meses"), "season": _("Temporada"), "all": _("Todo")}
    prefs = services.settings_for(request.user)
    return render(request, "performance_comparison.html", {
        "data": panels.comparison(request.user, found), "period": period, "periods": [(p, names[p]) for p in PERIODS],
        "zones_tip": panels.zones_tip(prefs.max_pulse) if prefs.max_pulse else ""})


def _chosen(ids, known):
    """Los dos partidos que se comparan: los pedidos o, si faltan, el último competitivo y el último amistoso."""
    found = {str(r.workout_id): r for r in known}
    picked = [found[i] for i in dict.fromkeys(ids) if i in found][:2]
    if not ids:
        latest = {}
        for r in known:
            latest.setdefault(queries.side_of(r), r)
        picked = [latest[side] for side in queries.SIDES if side in latest]
        if len(picked) < 2:
            picked = known[:2]
    return picked


@performance_view
@require_GET
def recordings(request):
    """
    Todos los partidos, de 20 en 20, con filtro de tipo (``tipo``) y dos elegidos para compararlos (``c``, repetido). Los que están
    por identificar tienen su propio filtro.
    """
    kind = request.GET.get("tipo", "")
    kind = kind if kind in queries.TYPES else ""
    everything = list(queries.recordings(request.user))
    known = [r for r in everything if r.kind != Recording.PENDING]
    pending = len(everything) - len(known)
    shown = [r for r in everything if r.category == kind] if kind else everything
    page = Paginator(shown, PAGE_SIZE).get_page(request.GET.get("page"))
    rows = panels.cards(request.user, list(page))
    chosen = _chosen(request.GET.getlist("c"), known) if kind != Recording.PENDING else []
    entries = panels.cards(request.user, chosen)
    counts = {category: sum(r.category == category for r in known) for category in queries.TYPES}
    names = [("", _("Todo")), ("competitive", _("Competitivos")), ("friendly", _("Amistosos")), (Recording.TRAINING, _("Entrenamientos"))]
    chips = [(code, name) for code, name in names if not code or counts[code] or code == kind]
    picks = "".join(f"&c={r.workout_id}" for r in chosen) if request.GET.getlist("c") else ""
    on_page = {r.workout_id for r in page}
    return render(request, "performance_recordings.html", {
        "rows": rows, "page": page, "kind": kind, "chips": chips, "pending": pending, "can_compare": len(known) > 1,
        "chosen_ids": [r.workout_id for r in chosen], "off_page": [r.workout_id for r in chosen if r.workout_id not in on_page],
        "pair": panels.pair(entries) if len(entries) == 2 else None, "extra": f"&tipo={kind}{picks}"})


def _shared(recording):
    """True si su partido lo comparten más cuentas y se puede abrir en Amigos: entonces se cambia allí."""
    match = recording.friend_match
    return bool(match and friends_switch.is_enabled() and match.seen_by(recording.user) and not is_private(match, recording.user))


@performance_view
@require_GET
def recording_detail(request, workout_id):
    """La ficha de un partido grabado; si está por identificar, lleva a decir cuál es."""
    recording = _own(request, workout_id)
    if recording.kind == Recording.PENDING:
        return redirect("performance_identify", workout_id)
    return render(request, "performance_recording.html", {
        "data": panels.detail(request.user, recording), "shared": _shared(recording),
        "zones_tip": panels.zones_tip(recording.zones_max_pulse) if recording.zones_max_pulse else ""})


@performance_view
@require_http_methods(["GET", "POST"])
def identify(request, workout_id):
    """
    «¿De qué partido es?»: un enfrentamiento de ese día en el que estaba convocado o un entrenamiento. Sirve también para corregir uno
    ya identificado. Si es un entrenamiento sigue en su formulario, que es donde se guarda.
    """
    recording = _own(request, workout_id)
    options = matches.suggestions(request.user, [recording])[recording.id]
    if recording.match and recording.match not in options:
        options.insert(0, recording.match)
    if request.method == "POST":
        choice = request.POST.get("match", "")
        if choice == Recording.TRAINING:
            return redirect(f"{reverse('performance_training')}?grabacion={recording.workout_id}")
        try:
            with transaction.atomic():
                services.link_match(recording, choice)
                recording.save()
        except services.MatchUnavailable:
            messages.error(request, _("Elige un partido de la lista."))
        except services.MatchTaken:
            messages.error(request, _("Ya hay otra grabación de ese enfrentamiento."))
        else:
            messages.success(request, _("Partido guardado."))
            return redirect("performance_recording", recording.workout_id)
        return redirect("performance_identify", workout_id)
    return render(request, "performance_identify.html", {"entry": panels.cards(request.user, [recording])[0], "options": options})


def _save_training(form, recording):
    """
    Guarda como entrenamiento la grabación elegida. Devuelve si lo ha hecho; si no, el motivo queda en el formulario y, si parece un
    partido que ya tiene en Amigos, también ese partido (``same``). Con ``same`` en lo enviado une la grabación a él.
    """
    if recording is None:
        form.add_error(None, _("Elige lo que grabó tu reloj."))
        return False
    if not form.is_valid():
        return False
    try:
        with transaction.atomic():
            services.make_training(recording)
            if form.data.get("same"):
                services.link_same(recording, form.data["same"])
            else:
                written = {name: form.cleaned_data[name] for name in ("sets", "partner", "rivals")}
                services.complete_training(recording, confirm=bool(form.data.get("confirm")), **written)
                recording.save()
    except (services.MatchUnavailable, services.MatchTaken):
        form.add_error(None, _("Tu reloj no se puede unir a ese partido."))
        return False
    except services.SameMatch as error:
        form.add_error(None, _("Ya tienes un partido que parece el mismo."))
        form.same = error.match
        form.can_link = error.match.seen_by(recording.user) is not None \
            and not queries.recordings(recording.user).filter(friend_match=error.match).exists()
        return False
    except services.SharedMatch:
        form.add_error(None, _("Este partido lo compartes con otras personas. Cámbialo en Amigos."))
        return False
    return True


@performance_view
@require_http_methods(["GET", "POST"])
def training(request):
    """
    Guardar un entrenamiento: qué grabación es, el resultado y con quién jugó. Con ``grabacion`` se edita esa; sin ella se elige entre
    las que están por identificar.
    """
    asked = request.POST.get("grabacion") or request.GET.get("grabacion")
    pending = list(queries.recordings(request.user).filter(kind=Recording.PENDING))
    current = _by_id(request, asked) if asked else None
    editing = current is not None and current.kind != Recording.PENDING
    if request.method == "GET" and current and _shared(current):
        return redirect("friends_match", current.friend_match.public_id)
    choices = [current] if editing else pending
    if request.method == "POST":
        form = TrainingForm(request.POST)
        if _save_training(form, current):
            messages.success(request, _("Entrenamiento guardado."))
            return redirect("performance_recording", current.workout_id)
    else:
        saved = current.training_data if current else {"sets": [], "partner": "", "rivals": []}
        form = TrainingForm(sets=saved["sets"],
                            initial=dict(zip(("partner", "rival_a", "rival_b"), [saved["partner"], *saved["rivals"]])))
    figures = panels.training_figures(request.user, choices)
    return render(request, "performance_training.html", {
        "form": form, "choices": choices, "current": current or (choices[0] if choices else None), "editing": editing,
        "names": queries.known_names(request.user, user_clubs(request)),
        "figures": figures, "figure_labels": [f["label"] for f in next(iter(figures.values()), [])],
        "has_average": any(f["diff"] for rows in figures.values() for f in rows)})


@performance_view
@require_POST
def friend_match(request, match_id):
    """Desde un partido de Amigos: le une una grabación mía de ese día (``recording``) o, si ya tiene una, la separa. Nadie más se entera."""
    match = FriendMatch.objects.filter(public_id=match_id).first()
    if match is None or not friends_switch.is_enabled() or match.seen_by(request.user) is None:
        raise Http404
    current = queries.recordings(request.user).filter(friend_match=match).first()
    if current:
        services.link_friend_match(current, None)
        current.save()
        messages.success(request, _("Tu reloj ya no está unido a este partido."))
    elif watch.link(request.user, request.POST.get("recording", ""), match):
        messages.success(request, _("Tu reloj queda unido a este partido."))
    else:
        messages.error(request, _("Elige lo que grabó tu reloj."))
    return redirect("friends_match", match_id)


def _by_id(request, value):
    """La grabación de la cuenta con el id que llega escrito en la dirección o en el formulario (404 si no vale)."""
    try:
        return _own(request, UUID(value))
    except ValueError as error:
        raise Http404 from error


@performance_view
@require_POST
def delete_recording(request, workout_id):
    """Borra una grabación («No es de pádel» o borrar). No se vuelve a importar."""
    services.discard(_own(request, workout_id))
    messages.success(request, _("Partido borrado de Zyra."))
    return redirect("performance_recordings")


@performance_view
@require_GET
def options(request):
    """Opciones: qué se guarda, pulso máximo y borrar los datos."""
    prefs = services.settings_for(request.user)
    last = Recording.objects.filter(user=request.user).order_by("-created_at").first()
    return render(request, "performance_options.html", {
        "prefs": prefs, "last": last, "low": queries.MAX_PULSE_RANGE[0], "high": queries.MAX_PULSE_RANGE[1],
        "zones_tip": panels.zones_tip(prefs.max_pulse) if prefs.max_pulse
        else _("Con él se calcula tu esfuerzo en cada partido: suave, medio y alto.")})


@performance_view
@require_POST
def save_option(request):
    """Guarda un interruptor (``option``) según venga marcado ``on``. A una petición de fetch le responde ``{message}``."""
    name = request.POST.get("option")
    if name not in TOGGLES:
        return HttpResponseBadRequest()
    services.update_settings(request.user, **{name: bool(request.POST.get("on"))})
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return JsonResponse({"message": _("Guardado")})
    messages.success(request, _("Guardado"))
    return redirect("performance_options")


@performance_view
@require_POST
def save_max_pulse(request):
    """Cambia el pulso máximo (vacío lo quita) y recalcula el esfuerzo de todos los partidos."""
    form = MaxPulseForm(request.POST)
    if form.is_valid():
        services.update_settings(request.user, max_pulse=form.cleaned_data["max_pulse"])
        messages.success(request, _("Pulso máximo guardado."))
    else:
        low, high = queries.MAX_PULSE_RANGE
        messages.error(request, _("El pulso máximo va de %(low)s a %(high)s.") % {"low": low, "high": high})
    return redirect("performance_options")


@performance_view
@require_POST
def clear(request):
    """Borra solo el pulso (``what=pulse``) o todas las grabaciones (``what=all``) de la cuenta."""
    what = request.POST.get("what")
    if what == "pulse":
        services.delete_pulse(request.user)
        messages.success(request, _("Pulso borrado. Se conservan el tiempo, las calorías y los resultados."))
        return redirect("performance_options")
    if what == "all":
        services.delete_all(request.user)
        messages.success(request, _("Datos de Rendimiento borrados."))
        return redirect("performance")
    return HttpResponseBadRequest()
