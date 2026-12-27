"""
Cálculos de Rendimiento, sin base de datos: zonas de esfuerzo, pulso por tramos, reparto en sets y medias.

La web y la app reciben estas cifras ya hechas, así que siempre coinciden.
"""
from match.scoring import is_valid_super_tiebreak

# Límites de las zonas de esfuerzo, en porcentaje del pulso máximo: suave por debajo del primero y alto por encima del segundo.
ZONE_LIMITS = (70, 85)
# Partidos que hacen falta a cada lado para comparar competitivos y amistosos.
MIN_MATCHES = 3
# Un super tie-break se juega a puntos: seis puntos duran más o menos lo que un juego.
POINTS_PER_GAME = 6
# Tramos en los que se reparte cada partido para dibujar la curva media.
CURVE_BINS = 60


def mean(values):
    """Media de los valores que existen (``None`` si no hay ninguno)."""
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def zones(points, every, max_pulse):
    """Segundos en esfuerzo suave, medio y alto (``None`` sin pulso máximo o sin lecturas)."""
    if not max_pulse or not any(p is not None for p in points):
        return None
    out = {"low": 0, "mid": 0, "high": 0}
    for p in points:
        if p is None:
            continue
        # En enteros: con decimales, un 70 % exacto podría caer en la zona de abajo.
        pct = p * 100
        if pct < ZONE_LIMITS[0] * max_pulse:
            zone = "low"
        elif pct <= ZONE_LIMITS[1] * max_pulse:
            zone = "mid"
        else:
            zone = "high"
        out[zone] += every
    return out


def pulse_between(points, every, start, end):
    """Pulso medio y máximo entre dos segundos: ``(medio, máximo)``, redondeados (``None`` si no hay lecturas)."""
    inside = [p for i, p in enumerate(points) if p is not None and start <= i * every < end]
    return (round(sum(inside) / len(inside)), max(inside)) if inside else (None, None)


def thirds(points, every, seconds):
    """Pulso medio de inicio, mitad y final: tres partes iguales de la duración (``None`` si no hay lecturas)."""
    if not any(p is not None for p in points):
        return None
    edges = [seconds * i / 3 for i in range(3)] + [float("inf")]
    return [pulse_between(points, every, edges[i], edges[i + 1])[0] for i in range(3)]


def _between(known, i):
    """El valor del tramo ``i``: el suyo o, si falta, el que le toca entre los dos conocidos más cercanos (o el único que haya)."""
    if i in known:
        return known[i]
    left, right = max((k for k in known if k < i), default=None), min((k for k in known if k > i), default=None)
    if left is None or right is None:
        return known[right if left is None else left]
    return known[left] + (known[right] - known[left]) * (i - left) / (right - left)


def resample(points, every, seconds, bins=CURVE_BINS):
    """
    La curva en ``bins`` tramos iguales de la duración, para juntar partidos que no duran lo mismo. Un tramo sin lecturas toma el valor
    que le corresponde entre los de al lado. ``None`` si no hay ninguna lectura.
    """
    if not seconds or not any(p is not None for p in points):
        return None
    groups = [[] for _ in range(bins)]
    for i, p in enumerate(points):
        if p is not None:
            groups[min(bins - 1, i * every * bins // seconds)].append(p)
    out = [mean(g) for g in groups]
    known = {i: v for i, v in enumerate(out) if v is not None}
    return [_between(known, i) for i in range(bins)]


def average_curve(curves):
    """Media, tramo a tramo, de varias curvas ya repartidas con ``resample`` (``None`` si no queda ninguna)."""
    curves = [c for c in curves if c]
    return [round(mean(values), 1) for values in zip(*curves)] if curves else None


def set_weight(own, rival):
    """Cuánto pesa un set en el reparto del tiempo: sus juegos (o los puntos de un super tie-break, pasados a juegos)."""
    total = own + rival
    return total / POINTS_PER_GAME if is_valid_super_tiebreak(own, rival) else total


def split_sets(seconds, scores, marks, adjusted, incomplete=False):
    """
    Dónde empieza cada set: ``(origen, segundos)`` con origen ``adjusted``, ``marked``, ``estimated`` o ``None`` si no se sabe.

    Mandan los que ajustó la persona y después los marcados en el reloj, siempre que haya tantos como sets tiene el resultado (o no
    haya resultado). Si no, el tiempo se reparte según los juegos de cada set. Con ``incomplete`` (una lesión: Zyra rellenó juegos
    que no se jugaron) no se sabe qué se jugó del último set, así que no se estima. El reparto incluye las pausas, porque solo se
    conoce su duración total.
    """
    known = len(scores) if scores and not incomplete else None
    for origin, starts in (("adjusted", adjusted), ("marked", marks)):
        if starts and (known is None or len(starts) == known):
            return origin, list(starts)
    weights = [set_weight(own, rival) for own, rival in scores]
    if known is None or not sum(weights):
        return None, []
    starts, done = [], 0
    for weight in weights:
        starts.append(round(seconds * done / sum(weights)))
        done += weight
    return "estimated", starts


def sets_won(scores):
    """True, False o None (empate o sin sets) según quién ganó más sets."""
    own, rival = sum(a > b for a, b in scores), sum(b > a for a, b in scores)
    return None if own == rival else own > rival


def percentages(zone_seconds):
    """Zonas en porcentaje entero que siempre suma 100 (``None`` si no hay zonas)."""
    total = sum(zone_seconds.values()) if zone_seconds else 0
    if not total:
        return None
    exact = {name: value * 100 / total for name, value in zone_seconds.items()}
    out = {name: int(value) for name, value in exact.items()}
    for name in sorted(exact, key=lambda n: out[n] - exact[n])[:100 - sum(out.values())]:
        out[name] += 1
    return out


def calories_per_hour(recording):
    """Calorías activas por hora de juego (``None`` si falta algún dato)."""
    if recording.calories_active is None or not recording.play_seconds:
        return None
    return recording.calories_active * 3600 / recording.play_seconds


def _rounded(value, digits=0):
    """Redondea si hay valor."""
    if value is None:
        return None
    return round(value, digits) if digits else round(value)


def averages(items):
    """
    Medias de una lista de ``(grabación, ganado)``; cada partido pesa lo mismo. A cada media solo entran los partidos que tienen
    ese dato: uno sin pulso cuenta para el tiempo y las calorías. ``None`` si la lista está vacía.
    """
    if not items:
        return None
    recordings = [r for r, _won in items]
    decided = [won for _r, won in items if won is not None]
    efforts = [r.zones for r in recordings if r.zones and sum(r.zones.values())]
    effort = percentages({name: mean([z[name] * 100 / sum(z.values()) for z in efforts]) for name in ("low", "mid", "high")}
                         if efforts else None)
    parts = [r.thirds for r in recordings if r.thirds]
    return {
        "matches": len(items),
        "with_pulse": sum(r.pulse_avg is not None for r in recordings),
        "pulse_avg": _rounded(mean([r.pulse_avg for r in recordings])),
        "pulse_max": _rounded(mean([r.pulse_max for r in recordings])),
        "effort": effort,
        "thirds": [_rounded(mean([p[i] for p in parts])) for i in range(3)] if parts else None,
        "play_seconds": _rounded(mean([r.play_seconds for r in recordings])),
        "calories_active": _rounded(mean([r.calories_active for r in recordings])),
        "calories_total": _rounded(mean([r.calories_total for r in recordings])),
        "calories_per_hour": _rounded(mean([calories_per_hour(r) for r in recordings])),
        "won": sum(decided),
        "decided": len(decided),
    }
