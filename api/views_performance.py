"""
Vistas de Rendimiento (``/api/v1/me/watch/…``, ``/me/recordings…`` y ``/me/performance…``): los datos del reloj de la cuenta.

Todo es de quien pregunta: nunca se recibe el id de otra persona. Las reglas están en la app ``performance``; aquí se valida lo que
llega y se da forma a lo que sale. Con el interruptor del back-office apagado solo se puede borrar.
"""
import datetime
import math
import uuid

from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.translation import gettext as _

from friends import results as match_results
from performance import calc, matches as performance_matches, queries, services, switch
from performance.models import PulseCurve, Recording

from .errors import ApiError
from .fields import choice_field, invalid, text_field
from .responses import json_ok
from .teams import active_memberships
from .views_base import ApiView
from .views_home import _kind_label

PAGE_SIZE = 20
MAX_HOURS = 12
MAX_MARKS = 10
PULSE_RANGE = (25, 250)
EVERY_RANGE = (5, 60)
CLOCK_SLACK = datetime.timedelta(minutes=5)
ALL = "all"


# ---------- Lectura del cuerpo ----------

def _integer(value, name, low, high, optional=False):
    """Entero entre ``low`` y ``high`` (un booleano no vale); None solo si es opcional."""
    if value is None and optional:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise invalid(name)
    return value


def _calories(body, name):
    """Calorías (número entre 0 y 20.000) o None."""
    value = body.get(name)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 20_000:
        raise invalid(f"calories.{name}")
    return value


def _moment(body, name):
    """Fecha y hora ISO 8601 con zona horaria."""
    value = body.get(name)
    try:
        parsed = parse_datetime(value) if isinstance(value, str) else None
    except ValueError:
        parsed = None
    if parsed is None or timezone.is_naive(parsed):
        raise invalid(name)
    return parsed


def _section(body, name):
    """Objeto opcional dentro del cuerpo ({} si falta)."""
    value = body.get(name)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise invalid(name)
    return value


def _starts(value, name, seconds):
    """Segundos en los que empieza cada set: enteros crecientes desde 0 y dentro de la duración ([] si no hay)."""
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_MARKS:
        raise invalid(name)
    for item in value:
        _integer(item, name, 0, seconds)
    if value and (value[0] != 0 or any(b <= a for a, b in zip(value, value[1:]))):
        raise invalid(name)
    return value


def _pulse(body, seconds):
    """Pulso del envío (medio, máximo, mínimo y curva) o None si el ejercicio no lo trae."""
    pulse = _section(body, "pulse")
    if not pulse:
        return None
    low, high = PULSE_RANGE
    out = {name: _integer(pulse.get(name), f"pulse.{name}", low, high) for name in ("avg", "max", "min")}
    if not out["min"] <= out["avg"] <= out["max"]:
        raise invalid("pulse.avg")
    every = _integer(pulse.get("every_seconds"), "pulse.every_seconds", *EVERY_RANGE)
    curve = pulse.get("curve")
    if not isinstance(curve, list) or len(curve) > seconds // every + 2:
        raise invalid("pulse.curve")
    for point in curve:
        _integer(point, "pulse.curve", low, high, optional=True)
    return {**out, "every_seconds": every, "curve": curve}


def _recording_data(body):
    """Valida el cuerpo de ``PUT /me/recordings/<id>`` y lo devuelve con los nombres del modelo."""
    start, end = _moment(body, "start"), _moment(body, "end")
    if not datetime.timedelta(0) < end - start <= datetime.timedelta(hours=MAX_HOURS) or end > timezone.now() + CLOCK_SLACK:
        raise invalid("end")
    seconds = int((end - start).total_seconds())
    calories, device = _section(body, "calories"), _section(body, "device")
    kind = choice_field(body, "kind", dict(Recording.KINDS), Recording.PENDING)
    return {
        "source": choice_field(body, "source", dict(Recording.SOURCES), None),
        "kind": kind,
        "match": text_field(body, "match", required=kind == Recording.TEAM_MATCH, max_length=40),
        "started_at": start,
        "ended_at": end,
        "paused_seconds": _integer(body.get("paused_seconds", 0), "paused_seconds", 0, seconds),
        "calories_active": _calories(calories, "active"),
        "calories_total": _calories(calories, "total"),
        "pulse": _pulse(body, seconds),
        "set_marks": _starts(body.get("set_marks"), "set_marks", seconds),
        "watch_model": text_field(device, "watch", required=False, max_length=60),
        "app_version": text_field(device, "app", required=False, max_length=32),
    }


def _training_sets(value):
    """Resultado de un entrenamiento: hasta tres sets terminados ``[propios, rivales]`` ([] para quitarlo)."""
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(pair, list) and len(pair) == 2 for pair in value):
        raise invalid("result")
    for pair in value:
        for games in pair:
            _integer(games, "result", 0, 99)
    try:
        return match_results.clean_sets(value)
    except ValidationError as error:
        raise ApiError("invalid_field", error.messages[0], 400) from error


def _training_rivals(value):
    """Los rivales de un entrenamiento: una lista de uno o dos nombres ([] o null para quitarlos)."""
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > 2 or not all(isinstance(n, str) and len(n.strip()) <= 100 for n in value):
        raise invalid("rivals")
    return [n.strip() for n in value if n.strip()]


# ---------- Forma de las respuestas ----------

def _match_ref(recording):
    """El enfrentamiento de la grabación; ``id`` es None si ya no existe y solo queda la copia."""
    match = recording.match
    if match:
        return {"id": str(match.public_id), "date": match.start_date.isoformat(), "rival": match.rival_label,
                "team": match.club.name, "kind_label": _kind_label(match)}
    if recording.match_date is None:
        return None
    return {"id": None, "date": recording.match_date.isoformat(), "rival": recording.match_rival, "team": None, "kind_label": None}


def _row(recording, result):
    """Una grabación en la lista: qué es, cuándo, resultado y cifras; sin la curva."""
    return {
        "id": str(recording.workout_id),
        "type": recording.category,
        "source": recording.source,
        "start": timezone.localtime(recording.started_at).isoformat(),
        "end": timezone.localtime(recording.ended_at).isoformat(),
        "play_seconds": recording.play_seconds,
        "paused_seconds": recording.paused_seconds,
        "calories": {"active": _whole(recording.calories_active), "total": _whole(recording.calories_total),
                     "per_hour": _whole(calc.calories_per_hour(recording))},
        "pulse": ({"avg": recording.pulse_avg, "max": recording.pulse_max, "min": recording.pulse_min}
                  if recording.pulse_avg is not None else None),
        "effort": calc.percentages(recording.zones),
        "match": _match_ref(recording),
        "result": [list(s) for s in result["sets"]],
        "won": result["won"],
        "partner": result["partner"] or None,
        "game": result["game"],
        "rivals": result["rivals"],
        # Solo lo ve el dueño de la grabación; el partido no dice en ningún sitio que se grabó.
        "friend_match": recording.friend_match.public_id if recording.friend_match and recording.kind == Recording.TRAINING else None,
    }


def _whole(value):
    """Número entero, o None."""
    return None if value is None else round(value)


def _suggested(match):
    """Un enfrentamiento que se propone para una grabación pendiente."""
    return {"id": str(match.public_id), "date": match.start_date.isoformat(),
            "time": match.start_time.strftime("%H:%M") if match.start_time else None,
            "rival": match.rival_label, "team": match.club.name, "kind_label": _kind_label(match), "friendly": match.is_friendly}


def _rows(user, recordings):
    """Filas de varias grabaciones, con las propuestas de las pendientes, en pocas consultas."""
    results = performance_matches.results(user, recordings)
    proposed = performance_matches.suggestions(user, [r for r in recordings if r.kind == Recording.PENDING])
    rows = []
    for r in recordings:
        row = _row(r, results[r.id])
        if r.kind == Recording.PENDING:
            row["suggested_matches"] = [_suggested(m) for m in proposed.get(r.id, [])]
            row["expires"] = (r.pending_since + datetime.timedelta(days=services.PENDING_DAYS)).isoformat()
        rows.append(row)
    return rows


def _detail(recording):
    """Una grabación completa: la fila de la lista más curva, zonas, tramos, sets y la media de los demás partidos de su lado."""
    user = recording.user
    row = _rows(user, [recording])[0]
    result = performance_matches.results(user, [recording])[recording.id]
    curve = PulseCurve.objects.filter(recording=recording).first()
    origin, sets = queries.sets_of(recording, result, curve)
    if row["pulse"] and curve:
        row["pulse"].update(every_seconds=curve.every_seconds, curve=curve.points)
    return {**row, "effort_seconds": recording.zones, "max_pulse": recording.zones_max_pulse, "phases": recording.thirds,
            "sets": sets, "sets_origin": origin, "average": queries.average_of_side(user, recording)}


# ---------- Consultas ----------

def _own(request, workout_id):
    """La grabación de la cuenta con ese id; 404 si no existe o es de otra persona."""
    recording = queries.recordings(request.user).filter(workout_id=workout_id).first()
    if recording is None:
        raise ApiError("not_found", _("No encontrado."), 404)
    return recording


def _season_filter(request, recordings):
    """``(grabaciones de la temporada pedida, temporada, temporadas con datos)``; sin ``season``, todas."""
    seasons = queries.seasons(recordings)
    season = request.GET.get("season") or ALL
    if season != ALL and season not in seasons:
        raise invalid("season")
    return [r for r in recordings if season in (ALL, queries.season_of(r))], season, seasons


def _settings(prefs):
    """Ajustes de Rendimiento como los ve la app."""
    return {"consent": prefs.consent_at is not None, "consent_at": prefs.consent_at.isoformat() if prefs.consent_at else None,
            "save_pulse": prefs.save_pulse, "max_pulse": prefs.max_pulse, "auto_import": prefs.auto_import,
            "zone_limits": list(calc.ZONE_LIMITS),
            "import_since": prefs.import_since.isoformat() if prefs.import_since else None}


# ---------- Vistas ----------

class PerformanceView(ApiView):
    """Base de Rendimiento: 403 ``performance_off`` si está apagado, salvo para borrar, que se puede siempre."""

    def check_access(self, request):
        """Token y límites de siempre y, después, el interruptor."""
        super().check_access(request)
        if request.method != "DELETE" and not switch.is_enabled():
            raise ApiError("performance_off", _("Rendimiento todavía no está disponible."), 403)


class WatchMatchesView(PerformanceView):
    """``GET /api/v1/me/watch/matches``: los próximos enfrentamientos que el iPhone pasa al reloj."""
    etag = True

    def get(self, request):
        """
        ``matches``: solo en los que está convocado, con la convocatoria cerrada y sin ser suplente, de sus equipos activos; el más
        cercano primero (10 como mucho). ``recorded`` dice si ya tiene una grabación.
        """
        active, _suspended = active_memberships(request.user)
        found = performance_matches.watch_matches(request.user, [m.club for m in active])
        recorded = set(Recording.objects.filter(user=request.user, match__in=[m for m, _p in found]).values_list("match_id", flat=True))
        rows = []
        for match, partner in found:
            start = performance_matches.starts_at(match)
            rows.append({**_suggested(match), "start": start.isoformat() if start else None, "location": match.location or None,
                         "partner": partner or None, "recorded": match.id in recorded})
        return json_ok({"matches": rows})


class RecordingsView(PerformanceView):
    """``GET /api/v1/me/recordings``: las grabaciones de la cuenta, de 20 en 20."""

    def get(self, request):
        """
        Filtros: ``type`` (``competitive``, ``friendly``, ``training`` o ``pending``), ``season`` (``2026-2027`` o ``all``), ``day``
        (``2026-12-17``: lo grabado ese día, para proponerlo al apuntar un partido), ``friend_match`` (la de ese partido) y ``page``. Responde ``recordings``, ``pending`` (cuántas esperan), ``season``, ``seasons``, ``page`` y ``pages``.
        """
        kind = request.GET.get("type", "")
        if kind and kind not in queries.TYPES:
            raise invalid("type")
        everything = list(queries.recordings(request.user))
        found, season, seasons = _season_filter(request, everything)
        day, friend_match = request.GET.get("day", ""), request.GET.get("friend_match", "")
        if day:
            found = [r for r in found if timezone.localtime(r.started_at).date().isoformat() == day]
        if friend_match:
            found = [r for r in found if r.friend_match and r.friend_match.public_id == friend_match]
        page = Paginator([r for r in found if not kind or r.category == kind], PAGE_SIZE).get_page(request.GET.get("page"))
        return json_ok({"recordings": _rows(request.user, list(page)), "season": season, "seasons": seasons, "type": kind,
                        "pending": sum(r.kind == Recording.PENDING for r in everything),
                        "page": page.number, "pages": page.paginator.num_pages})


class RecordingView(PerformanceView):
    """``/api/v1/me/recordings/<id>``: enviar, ver, completar y borrar una grabación. El id es el del ejercicio en Salud."""

    def put(self, request, workout_id):
        """
        Guarda el ejercicio (201 la primera vez y 200 al repetirlo). ``match_problem`` avisa de que se quedó pendiente porque el
        enfrentamiento no se le puede unir (``not_available``) o ya tiene otra grabación (``taken``). 403 ``consent_required`` sin
        permiso y 410 ``recording_discarded`` si la persona la borró (``restore: true`` la recupera).
        """
        body = self.json_body(request)
        data = _recording_data(body)
        try:
            recording, created, problem = services.store(request.user, uuid.UUID(workout_id), data, restore=body.get("restore") is True)
        except services.ConsentRequired as error:
            raise ApiError("consent_required", _("Antes tienes que permitir que Zyra guarde los datos de tu reloj."), 403) from error
        except services.Discarded as error:
            raise ApiError("recording_discarded", _("Borraste este ejercicio en Zyra."), 410) from error
        return json_ok({"recording": _detail(_own(request, recording.workout_id)), "match_problem": problem},
                       status=201 if created else 200)

    def get(self, request, workout_id):
        """La grabación con su curva, zonas, tramos, sets y la media de los demás partidos de su lado."""
        return json_ok({"recording": _detail(_own(request, workout_id))})

    def patch(self, request, workout_id):
        """
        Dice qué es la grabación (``kind`` y, si es de equipo, ``match``) y la completa: en un entrenamiento ``result``, ``partner`` y
        ``rivals``, o ``friend_match`` (el id de un partido de Amigos que ha aceptado; null lo separa); en cualquiera, ``set_starts``
        (null vuelve a los marcados o estimados). 409 ``match_not_available`` o ``match_taken`` (con ``recording_id``); ``replace:
        true`` deja la otra pendiente. 409 ``match_shared`` si el partido tiene más cuentas: se cambia en Amigos.
        409 ``duplicate_match`` (con ``match_id``) si lo escrito parece un partido que ya tiene allí: se une con ``friend_match`` y ``same: true`` o se
        repite con ``confirm: true`` si son dos.
        """
        body = self.json_body(request)
        try:
            with transaction.atomic():
                recording = _own(request, workout_id)
                self._classify(recording, body)
                self._complete(recording, body)
                recording.save()
        except services.MatchUnavailable as error:
            raise ApiError("match_not_available", _("No estás convocado en ese enfrentamiento o ya no existe."), 409) from error
        except services.MatchTaken as error:
            raise ApiError("match_taken", _("Ya hay otra grabación de ese enfrentamiento."), 409,
                           extra={"recording_id": str(error.recording.workout_id)}) from error
        except services.SharedMatch as error:
            raise ApiError("match_shared", _("Este partido lo compartes con otras personas. Cámbialo en Amigos."), 409) from error
        except services.SameMatch as error:
            raise ApiError("duplicate_match", _("Ya tienes un partido que parece el mismo."), 409,
                           extra={"match_id": error.match.public_id}) from error
        except IntegrityError as error:
            raise ApiError("match_taken", _("Ya hay otra grabación de ese enfrentamiento."), 409) from error
        return json_ok({"recording": _detail(_own(request, workout_id))})

    def delete(self, request, workout_id):
        """Borra la grabación («No es de pádel» o borrar) y recuerda su id para no volver a importarla."""
        services.discard(_own(request, workout_id))
        return json_ok({"deleted": True})

    @staticmethod
    def _classify(recording, body):
        """Aplica ``kind`` y ``match`` si vienen en el cuerpo."""
        if "kind" not in body:
            if "match" in body:
                raise invalid("kind")
            return
        kind = choice_field(body, "kind", (Recording.TRAINING, Recording.TEAM_MATCH), None)
        if kind == Recording.TRAINING:
            services.make_training(recording)
        else:
            services.link_match(recording, text_field(body, "match", max_length=40), replace=body.get("replace") is True)

    @staticmethod
    def _complete(recording, body):
        """Aplica los datos opcionales; resultado, compañero y rivales solo se escriben en un entrenamiento."""
        for name in ("result", "partner", "rivals", "friend_match"):
            if name in body and recording.kind != Recording.TRAINING:
                raise invalid(name)
        if body.get("friend_match") and body.get("same") is True:
            services.link_same(recording, text_field(body, "friend_match", max_length=40))
        elif "friend_match" in body:
            services.link_friend_match(recording, text_field(body, "friend_match", required=False, max_length=40),
                                       replace=body.get("replace") is True)
        changes = {}
        if "result" in body:
            changes["sets"] = _training_sets(body["result"])
        if "partner" in body:
            changes["partner"] = text_field(body, "partner", required=False, max_length=100).strip()
        if "rivals" in body:
            changes["rivals"] = _training_rivals(body["rivals"])
        if changes:
            services.complete_training(recording, confirm=body.get("confirm") is True, **changes)
        if "set_starts" in body:
            recording.set_adjusted = _starts(body["set_starts"], "set_starts", recording.elapsed_seconds)


class ComparisonView(PerformanceView):
    """``/api/v1/me/performance``: el menú de inicio de Rendimiento (``GET``) y borrarlo todo (``DELETE``)."""
    etag = True

    def get(self, request):
        """
        ``competitive`` y ``friendly`` (amistosos y entrenamientos): medias de cada lado; ``ready`` si los dos llegan a
        ``min_matches``; ``all``: media de todo; ``last``: el último partido, con ``average`` (la media de los demás de su lado);
        ``pending``: cuántas grabaciones esperan. Filtro ``season`` (``all`` por defecto).
        """
        user = request.user
        everything = list(queries.recordings(user))
        found, season, seasons = _season_filter(request, everything)
        items = queries.with_results(user, found)
        sides = queries.by_side(items)
        last = None
        if items:
            recording = items[0][0]
            others = [i for i in sides[queries.side_of(recording)] if i[0].id != recording.id]
            last = {**_rows(user, [recording])[0], "average": calc.averages(others)}
        prefs = services.settings_for(user)
        return json_ok({
            "season": season, "seasons": seasons, "min_matches": calc.MIN_MATCHES,
            "ready": all(len(side) >= calc.MIN_MATCHES for side in sides.values()),
            "competitive": calc.averages(sides["competitive"]), "friendly": calc.averages(sides["friendly"]),
            "all": calc.averages(items), "last": last,
            "pending": sum(r.kind == Recording.PENDING for r in everything),
            "settings": _settings(prefs),
        })

    def delete(self, request):
        """Borra todas las grabaciones y el pulso máximo. Lo anterior a este momento no se vuelve a importar solo."""
        return json_ok({"deleted": services.delete_all(request.user)})


class PulseView(PerformanceView):
    """``DELETE /api/v1/me/performance/pulse``: borra solo el pulso de todas las grabaciones."""

    def delete(self, request):
        """Conserva tiempo, calorías y resultado. Un reenvío del iPhone no devuelve el pulso borrado."""
        return json_ok({"updated": services.delete_pulse(request.user)})


class PerformanceSettingsView(PerformanceView):
    """``/api/v1/me/performance/settings``: permiso, pulso máximo e importación automática."""

    def get(self, request):
        """Ajustes actuales (``consent`` es falso hasta que la persona lo da)."""
        return json_ok({"settings": _settings(services.settings_for(request.user))})

    def patch(self, request):
        """
        Cuerpo con cualquiera de ``consent``, ``save_pulse``, ``auto_import`` (booleanos) y ``max_pulse`` (120 a 230 o null). Retirar el permiso deja
        de aceptar envíos y no borra lo guardado.
        """
        body = self.json_body(request)
        values = {}
        for name in ("consent", "save_pulse", "auto_import"):
            if name in body:
                if not isinstance(body[name], bool):
                    raise invalid(name)
                values[name] = body[name]
        if "max_pulse" in body:
            values["max_pulse"] = _integer(body["max_pulse"], "max_pulse", *queries.MAX_PULSE_RANGE, optional=True)
        return json_ok({"settings": _settings(services.update_settings(request.user, **values))})
