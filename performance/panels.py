"""
Lo que pinta la web de Rendimiento: junta grabaciones, medias y curvas y las deja listas para las plantillas y los gráficos.

No calcula reglas propias: las medias, las zonas y los sets salen de ``calc`` y de ``queries``, igual que en la app.
"""
import datetime

from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy, pgettext

from players.models import current_season

from . import calc, matches, queries
from .models import PulseCurve, Recording
from .templatetags.performance_format import day_short, duration, figure, percent, signed

ZONES = ("low", "mid", "high")
FORM_LENGTH = 5
# Dibujo del pulso y del esfuerzo del menú, en un lienzo de 600 x 400 (lo repite en relieve js/performance-stage.js).
FLOOR, HEIGHT, LEFT, WIDTH = 318, 230, 40, 520
BAR_SCALE = 3
BAR_CENTERS = (135, 300, 465)
# Puntos como mucho en el gráfico de un partido.
CHART_POINTS = 240
# Cifras que se repiten en el menú, la comparativa y la ficha.
PLAY_TIME = gettext_lazy("Tiempo de juego")
PULSE_AVG = gettext_lazy("Pulso medio")
PULSE_MAX = gettext_lazy("Pulso máximo")
HIGH_EFFORT = gettext_lazy("Esfuerzo alto")


def zone_name(zone):
    """Nombre de una zona de esfuerzo."""
    return {"low": _("Suave"), "mid": _("Medio"), "high": _("Alto")}[zone]


def type_name(category):
    """Nombre de un tipo de grabación."""
    return {"competitive": _("Competitivo"), "friendly": _("Amistoso"), Recording.TRAINING: _("Entrenamiento"),
            Recording.PENDING: _("Por identificar")}[category]


def phase_names():
    """Los tres tramos de un partido."""
    return [pgettext("tramo del partido", "Inicio"), _("Mitad"), _("Final")]


def zones_tip(max_pulse):
    """Explicación de las zonas con el pulso máximo de la persona."""
    low, high = (round(max_pulse * limit / 100) for limit in calc.ZONE_LIMITS)
    return _("Suave: menos de %(low)s pulsaciones. Medio: de %(low)s a %(high)s. Alto: más de %(high)s. "
             "Se calcula con tu pulso máximo, %(max)s.") % {"low": low, "high": high, "max": max_pulse}


# ---------- Una grabación ----------

def name_of(recording, partner=""):
    """Nombre en una lista: el rival o, en un entrenamiento, con quién jugó o contra quién."""
    if recording.kind == Recording.TEAM_MATCH:
        return recording.match.rival_label if recording.match else recording.match_rival
    if recording.kind == Recording.TRAINING:
        if partner:
            return _("Con %(name)s") % {"name": partner}
        if recording.training_rivals:
            return _("Ante %(name)s") % {"name": " / ".join(recording.training_rivals)}
        return _("Entrenamiento")
    return _("Partido grabado")


def title_of(recording, partner=""):
    """Título de su ficha: «Ante Club Ribera» o el nombre del entrenamiento."""
    name = name_of(recording, partner)
    return _("Ante %(name)s") % {"name": name} if recording.kind == Recording.TEAM_MATCH else name


def outcome(won):
    """``won``, ``lost`` o vacío, para el color."""
    return {True: "won", False: "lost"}.get(won, "")


def card(recording, result):
    """Una grabación lista para pintar: nombre, tipo, marcador y cifras."""
    sets = result["sets"]
    effort = calc.percentages(recording.zones)
    return {
        "recording": recording, "id": recording.workout_id, "name": name_of(recording, result["partner"]),
        "title": title_of(recording, result["partner"]), "partner": result["partner"], "rivals": " / ".join(recording.training_rivals),
        "type": recording.category, "type_name": type_name(recording.category), "side": queries.side_of(recording),
        "sets": sets, "won": result["won"], "outcome": outcome(result["won"]),
        "score": f"{sum(a > b for a, b in sets)}-{sum(b > a for a, b in sets)}" if sets else "",
        "sets_text": " ".join(f"{a}-{b}" for a, b in sets),
        "high": effort["high"] if effort else None,
    }


def cards(user, found):
    """``card`` de varias grabaciones, en pocas consultas."""
    results = matches.results(user, found)
    return [card(r, results[r.id]) for r in found]


def _difference(own, other):
    """Resta de dos cifras, o None si falta alguna."""
    return None if own is None or other is None else own - other


def _minutes(seconds):
    """Minutos enteros, o None."""
    return None if seconds is None else round(seconds / 60)


def _effort(average, zone="high"):
    """Porcentaje de una zona en una media, o None."""
    return average["effort"][zone] if average and average["effort"] else None


def against_average(entry, average):
    """Cifras del último partido con su diferencia frente a la media de su lado (sin diferencia si es el primero)."""
    r, average = entry["recording"], average or {}
    return [
        {"label": PLAY_TIME, "value": duration(r.play_seconds),
         "diff": signed(_difference(_minutes(r.play_seconds), _minutes(average.get("play_seconds"))), " min")},
        {"label": _("Calorías"), "value": figure(r.calories_active),
         "diff": signed(_difference(r.calories_active, average.get("calories_active")))},
        {"label": PULSE_AVG, "value": figure(r.pulse_avg), "diff": signed(_difference(r.pulse_avg, average.get("pulse_avg")))},
        {"label": HIGH_EFFORT, "value": percent(entry["high"]),
         "diff": signed(_difference(entry["high"], _effort(average) if average else None))},
    ]


def training_figures(user, choices):
    """``{id: cifras}`` de las grabaciones que se pueden guardar como entrenamiento, frente a la media de los demás amistosos."""
    skip = {r.id for r in choices}
    items = queries.by_side(queries.with_results(user, list(queries.recordings(user))))["friendly"]
    average = calc.averages([i for i in items if i[0].id not in skip])
    return {str(entry["id"]): [{**f, "label": str(f["label"])} for f in against_average(entry, average)] for entry in cards(user, choices)}


def side_text(side):
    """Con qué media se compara un partido."""
    return _("Frente a tu media en competitivos") if side == "competitive" else _("Frente a tu media en amistosos")


# ---------- Curvas ----------

def curves_of(found):
    """``{id: curva repartida en tramos}`` de las grabaciones que tienen pulso."""
    seconds = {r.id: r.elapsed_seconds for r in found}
    rows = PulseCurve.objects.filter(recording__in=list(seconds)).values_list("recording_id", "every_seconds", "points")
    return {pk: calc.resample(points, every, seconds[pk]) for pk, every, points in rows}


def average_curve(items, curves):
    """Curva media de ``[(grabación, ganado)]``."""
    return calc.average_curve([curves.get(r.id) for r, _won in items])


def chart_points(curve, seconds):
    """La curva de un partido como ``[[minuto, pulso]]``, con ``None`` donde no hubo lectura y un máximo de puntos."""
    if curve is None:
        return []
    points = curve.points
    step = max(1, -(-len(points) // CHART_POINTS))
    out = []
    for i in range(0, len(points), step):
        value = calc.mean(points[i:i + step])
        out.append([round(min(seconds, i * curve.every_seconds) / 60, 2), None if value is None else round(value)])
    return out


# ---------- Menú ----------

def _svg(points):
    """Puntos de un polígono apoyado en el suelo del dibujo."""
    shape = [(points[0][0], FLOOR), *points, (points[-1][0], FLOOR)]
    return " ".join(f"{x},{y}" for x, y in shape)


def pulse_figure(lines):
    """Relieve del pulso: ``lines`` son ``[(curva, principal)]``; detrás va la más alta para que se vean las dos."""
    lines = sorted((line for line in lines if line[0]), key=lambda line: -calc.mean(line[0]))
    if not lines:
        return None
    values = [v for curve, _main in lines for v in curve]
    low = min(values) - 25
    scale = HEIGHT / max(1, max(values) - low)
    ridges = []
    for curve, main in lines:
        step = WIDTH / (len(curve) - 1)
        points = [[round(LEFT + i * step, 1), round(FLOOR - (v - low) * scale, 1)] for i, v in enumerate(curve)]
        ridges.append({"points": points, "main": main, "svg": _svg(points)})
    return ridges


def effort_figure(own, other):
    """Barras del esfuerzo: por zona, la altura de cada lado."""
    if not own or not other:
        return None
    scale = min(BAR_SCALE, 240 / max(*own.values(), *other.values()))
    return [{"x": x, "own": round(FLOOR - own[z] * scale, 1), "other": round(FLOOR - other[z] * scale, 1),
             "own_height": round(own[z] * scale, 1), "other_height": round(other[z] * scale, 1)}
            for x, z in zip(BAR_CENTERS, ZONES)]


def versus(own, other, own_curve, other_curve, own_name, other_name):
    """
    Panel de la izquierda del menú: dos medias frente a frente (competitivo y amistoso, o el último partido y la media). ``other``
    puede faltar si solo hay un partido.
    """
    get = (other or {}).get
    own_effort, other_effort = own["effort"], get("effort")
    ridges = pulse_figure([(own_curve, True), (other_curve, False)])
    bars = effort_figure(own_effort, other_effort)
    thirds, other_thirds = own["thirds"] or [None] * 3, get("thirds") or [None] * 3
    data = {"own_name": own_name, "other_name": other_name if other else "", "views": [], "ridges": ridges, "bars": bars,
            "drawing": {"floor": FLOOR, "ridges": [{"points": r["points"], "main": r["main"]} for r in ridges or []],
                        "bars": [[b["x"], b["own"], b["other"]] for b in bars or []]}}
    if ridges:
        data["views"].append({
            "key": "pulse", "name": _("Pulso"), "own": figure(own["pulse_avg"]), "other": figure(get("pulse_avg")) if other else "",
            "diff": signed(_difference(own["pulse_avg"], get("pulse_avg"))), "unit": _("pulso medio"),
            "parts": [{"label": label, "own": figure(a), "other": figure(b) if other else ""}
                      for label, a, b in zip(phase_names(), thirds, other_thirds)]})
    if bars:
        data["views"].append({
            "key": "effort", "name": _("Esfuerzo"), "own": percent(own_effort["high"]), "other": percent(other_effort["high"]),
            "diff": signed(own_effort["high"] - other_effort["high"], " " + _("puntos")), "unit": _("en esfuerzo alto"),
            "parts": [{"label": zone_name(z), "own": percent(own_effort[z]), "other": percent(other_effort[z])} for z in ZONES]})
    data["foot"] = [
        {"label": PLAY_TIME, "own": duration(own["play_seconds"]), "other": duration(get("play_seconds")) if other else ""},
        {"label": _("Calorías por hora"), "own": figure(own["calories_per_hour"]),
         "other": figure(get("calories_per_hour")) if other else ""},
        {"label": PULSE_MAX, "own": figure(own["pulse_max"]), "other": figure(get("pulse_max")) if other else ""}]
    return data


def is_ready(sides):
    """True si los dos lados llegan al mínimo de partidos para compararse."""
    return all(len(side) >= calc.MIN_MATCHES for side in sides.values())


def menu(user, found):
    """Todo lo del menú de inicio a partir de las grabaciones de la cuenta (alguna hay)."""
    items = queries.with_results(user, found)
    data = {"pending": sum(r.kind == Recording.PENDING for r in found), "ready": False, "versus": None, "last": None, "types": []}
    if not items:
        return data
    sides, curves = queries.by_side(items), curves_of([r for r, _won in items])
    data["ready"] = is_ready(sides)
    if data["ready"]:
        own, other = sides["competitive"], sides["friendly"]
        names = (_("Competitivo"), _("Amistoso"))
    else:
        own, other = items[:1], items[1:]
        names = (_("Último partido"), _("Tu media"))
    data["versus"] = versus(calc.averages(own), calc.averages(other), average_curve(own, curves), average_curve(other, curves), *names)
    last = cards(user, [items[0][0]])[0]
    average = calc.averages([i for i in sides[last["side"]] if i[0].id != last["recording"].id])
    data["last"] = {**last, "figures": against_average(last, average), "has_average": average is not None,
                    "average_text": side_text(last["side"])}
    for category in ("competitive", *queries.FRIENDLY_SIDE):
        won = [w for r, w in items if r.category == category]
        if won:
            data["types"].append({"type": category, "count": len(won), "form": [outcome(w) for w in won[:FORM_LENGTH]]})
    return data


# ---------- Comparativa ----------

def period_start(period):
    """Desde qué día cuenta el periodo elegido (None en «Todo»)."""
    if period == "3m":
        return timezone.localdate() - datetime.timedelta(days=91)
    return None


def in_period(found, period):
    """Grabaciones del periodo: últimos tres meses, temporada actual o todas."""
    if period == "season":
        season = current_season()
        return [r for r in found if queries.season_of(r) == season]
    start = period_start(period)
    return found if start is None else [r for r in found if timezone.localtime(r.started_at).date() >= start]


def _findings(own, other):
    """Las tres cosas que más cambian entre competitivos y amistosos."""
    out = []
    pulse = _difference(own["pulse_avg"], other["pulse_avg"])
    if pulse is not None:
        out.append({"value": signed(pulse), "text": _("de pulso medio cuando el partido es competitivo")})
    if own["effort"] and other["effort"]:
        out.append({"value": percent(own["effort"]["high"]),
                    "text": _("del tiempo en esfuerzo alto, frente a un %(pct)s en amistosos") % {"pct": percent(other["effort"]["high"])}})
    if own["thirds"] and other["thirds"]:
        changes = [(name, _difference(a, b)) for name, a, b in zip(phase_names(), own["thirds"], other["thirds"])]
        changes = [c for c in changes if c[1] is not None]
        if changes:
            name, diff = max(changes, key=lambda c: abs(c[1]))
            out.append({"value": name, "text": _("es donde más cambia: %(diff)s de pulso") % {"diff": signed(diff)}})
    return out


def _table(own, other):
    """Filas de «Tu media en cifras»."""
    def row(label, name, show=figure, unit="", convert=lambda v: v):
        """Una fila con las dos medias y su diferencia."""
        return {"label": label, "own": show(own[name]), "other": show(other[name]),
                "diff": signed(_difference(convert(own[name]), convert(other[name])), unit)}

    def won(side):
        """«6 de 9», o un guion si ninguno tiene resultado."""
        return _("%(won)s de %(total)s") % {"won": side["won"], "total": side["decided"]} if side["decided"] else figure(None)

    return [
        row(PULSE_AVG, "pulse_avg"), row(PULSE_MAX, "pulse_max"),
        row(PLAY_TIME, "play_seconds", duration, " min", _minutes),
        row(_("Calorías por partido"), "calories_active"), row(_("Calorías por hora"), "calories_per_hour"),
        {"label": _("Ganados"), "own": won(own), "other": won(other), "diff": ""},
    ]


def effort_rows(effort, seconds=None):
    """Zonas de esfuerzo para la barra: nombre, porcentaje y, si se dan, su duración."""
    if not effort:
        return []
    return [{"zone": z, "name": zone_name(z), "pct": effort[z], "time": duration(seconds[z]) if seconds else ""} for z in ZONES]


def comparison(user, found):
    """La comparativa completa de un periodo; ``ready`` es falso si a algún lado le faltan partidos."""
    items = queries.with_results(user, found)
    sides = queries.by_side(items)
    data = {"ready": is_ready(sides), "counts": {side: len(rows) for side, rows in sides.items()}, "min": calc.MIN_MATCHES}
    if not data["ready"]:
        return data
    own, other = calc.averages(sides["competitive"]), calc.averages(sides["friendly"])
    curves = curves_of([r for r, _won in items])
    names = {entry["recording"].id: entry["name"] for entry in cards(user, [r for r, _won in items])}
    dots = [{"side": queries.side_of(r), "pulse": r.pulse_avg, "outcome": outcome(won), "name": f"{names[r.id]}, {day_short(r.started_at)}"}
            for r, won in items if r.pulse_avg is not None]
    lines = {side: average_curve(rows, curves) for side, rows in sides.items()}
    data.update(findings=_findings(own, other), table=_table(own, other),
                effort=[{"side": "competitive", "name": _("Competitivo"), "zones": effort_rows(own["effort"])},
                        {"side": "friendly", "name": _("Amistoso"), "zones": effort_rows(other["effort"])}]
                if own["effort"] and other["effort"] else [],
                has_lines=all(lines.values()), has_dots=bool(dots),
                charts={"lines": lines, "phases": phase_names(), "dots": dots,
                        "means": {"competitive": own["pulse_avg"], "friendly": other["pulse_avg"]}})
    return data


# ---------- Ficha y comparación de dos partidos ----------

ORIGINS = {
    "marked": lambda: _("Sets marcados en el reloj"),
    "adjusted": lambda: _("Sets ajustados por ti"),
    "estimated": lambda: _("Sets estimados por los juegos"),
}


def _segments(recording, sets):
    """Tramos que se señalan sobre la curva: los sets o, si no se saben, inicio, mitad y final."""
    if sets:
        return [{"label": _("Set %(n)s") % {"n": n}, "end": round(s["end"] / 60, 2), "pulse": s["pulse_avg"]}
                for n, s in enumerate(sets, 1)]
    third = recording.elapsed_seconds / 180
    return [{"label": label, "end": round(third * (i + 1), 2), "pulse": pulse}
            for i, (label, pulse) in enumerate(zip(phase_names(), recording.thirds or [None] * 3))]


def detail(user, recording):
    """La ficha de un partido: cabecera, cifras frente a la media de su lado, curva, sets y esfuerzo."""
    result = matches.results(user, [recording])[recording.id]
    entry = card(recording, result)
    curve = PulseCurve.objects.filter(recording=recording).first()
    origin, sets = queries.sets_of(recording, result, curve)
    average = queries.average_of_side(user, recording)

    def row(label, value, name, show):
        """Una cifra y la de la media."""
        return {"label": label, "value": show(value), "average": show(average[name]) if average else ""}

    figures = [row(PLAY_TIME, recording.play_seconds, "play_seconds", duration),
               row(_("Calorías activas"), recording.calories_active, "calories_active", figure),
               row(PULSE_AVG, recording.pulse_avg, "pulse_avg", figure),
               row(PULSE_MAX, recording.pulse_max, "pulse_max", figure),
               {"label": HIGH_EFFORT, "value": percent(entry["high"]), "average": percent(_effort(average)) if average else ""}]
    points = chart_points(curve, recording.elapsed_seconds)
    has_curve = any(p is not None for _minute, p in points)
    # Solo el tiempo de verdad: en una estimación el reparto en minutos sería inventado, así que se marca con su origen.
    rows = [{"n": n, "score": "{}-{}".format(*s["score"]) if s["score"] else "", "time": duration(s["end"] - s["start"]),
             "pulse_avg": figure(s["pulse_avg"]), "pulse_max": figure(s["pulse_max"])} for n, s in enumerate(sets, 1)]
    return {
        **entry, "figures": figures, "has_average": average is not None,
        "average_text": _("Media de tus demás partidos competitivos") if entry["side"] == "competitive"
        else _("Media de tus demás amistosos y entrenamientos"),
        "source": _("Grabado con Zyra") if recording.source == Recording.ZYRA else _("Grabado con Entrenamiento"),
        "origin": ORIGINS[origin]() if origin else "", "estimated": origin == "estimated", "set_rows": rows,
        "effort": effort_rows(calc.percentages(recording.zones), recording.zones),
        "has_curve": has_curve,
        "chart": {"points": points, "segments": _segments(recording, sets), "minutes": round(recording.elapsed_seconds / 60, 2),
                  "max": recording.pulse_max},
    }


def pair(entries):
    """Dos partidos de la lista, uno junto a otro: cifras y curvas."""
    first, second = entries
    curves = {c.recording_id: c for c in PulseCurve.objects.filter(recording__in=[e["recording"].id for e in entries])}
    zones = [e["recording"].zones for e in entries]

    def row(label, show, pick):
        """Una cifra de cada partido."""
        return {"label": label, "own": show(pick(first["recording"])), "other": show(pick(second["recording"]))}

    rows = [row(PLAY_TIME, duration, lambda r: r.play_seconds), row(_("Calorías"), figure, lambda r: r.calories_active),
            row(PULSE_AVG, figure, lambda r: r.pulse_avg), row(PULSE_MAX, figure, lambda r: r.pulse_max)]
    if any(zones):
        rows.append(row(HIGH_EFFORT, duration, lambda r: r.zones["high"] if r.zones else None))
    lines = [{"name": e["name"], "points": chart_points(curves.get(e["recording"].id), e["recording"].elapsed_seconds)} for e in entries]
    return {"first": first, "second": second, "rows": rows, "has_curves": any(line["points"] for line in lines), "chart": {"lines": lines}}
