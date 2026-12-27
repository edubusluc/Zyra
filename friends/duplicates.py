"""
Cuándo dos partidos apuntados parecen el mismo. Solo sirve para preguntar: nada se junta sin que la persona lo diga.

Los dos se comparan desde el lado de la misma persona, porque cada uno los apunta a su manera: uno pone la cuenta y otro escribe «Dani»,
deja un puesto vacío o se equivoca de día.
"""
from itertools import chain

from players.snp import normalize

from .models import OTHER_SLOTS, PAIRS

# Entre dos partidos seguidos pasa al menos esto; por debajo, es la misma hora recordada de otra manera.
MINUTES_APART = 60
# Con menos letras, un nombre corto (o una inicial) valdría para cualquiera.
SHORT_NAME = 3


def _view(match_day, start_time, sets, partner, rivals):
    """Un partido visto por una persona. Cada jugador es ``(cuenta o None, nombre sin tildes ni mayúsculas)``."""
    return {"day": match_day, "time": start_time, "sets": [list(pair) for pair in sets], "partner": partner, "rivals": rivals}


def from_match(match, slot, known):
    """El partido visto desde el puesto ``slot``. ``known``: ``{cuenta: nombre}`` de sus jugadores."""
    own, other = PAIRS if slot in PAIRS[0] else PAIRS[::-1]
    people = {p.slot: (p.user_id, normalize(known.get(p.user_id) or p.name)) for p in match.players.all() if p.user_id or p.name}
    sets = match.sets if slot in PAIRS[0] else [pair[::-1] for pair in match.sets]
    return _view(match.played_on, match.start_time, sets, [people[s] for s in own if s != slot and s in people],
                 [people[s] for s in other if s in people])


def from_data(data, known):
    """Lo que se va a apuntar (``services.note``), visto por quien lo apunta."""
    def person(value):
        """Una cuenta o un nombre escrito."""
        return (None, normalize(value)) if isinstance(value, str) else (value.pk, normalize(known.get(value.pk, "")))

    partner, *rivals = [[person(data["players"][slot])] if data["players"].get(slot) else [] for slot in OTHER_SLOTS]
    return _view(data["played_on"], data["start_time"], data["sets"], partner, [*chain.from_iterable(rivals)])


def _is_same_person(one, two):
    """La misma cuenta o, si alguno está escrito, nombres que encajan: «Dani» con «Daniel Mora», pero no «Dani Mora» con «Dani Gil»."""
    if one[0] and two[0]:
        return one[0] == two[0]
    pairs = list(zip(one[1].split(), two[1].split()))
    return bool(pairs) and min(map(len, pairs[0])) >= SHORT_NAME and all(a.startswith(b) or b.startswith(a) for a, b in pairs)


def _shared(one, two, places):
    """Cuántas personas coinciden en un lado de la pista con ``places`` puestos; None si entre las dos listas no caben."""
    left, found = list(two), 0
    for person in one:
        match = next((other for other in left if _is_same_person(person, other)), None)
        if match:
            left.remove(match)
            found += 1
    return found if len(one) + len(left) <= places else None


def _accounts(people):
    """Solo quienes tienen cuenta."""
    return [person for person in people if person[0]]


def look_the_same(one, two):
    """
    True si hay que preguntar si son el mismo partido: el mismo día, a la misma hora si los dos la dicen, y alguien en común en el mismo
    lado de la pista o el mismo resultado. Si los nombres no encajan, hacen falta dos sets iguales; si el día no coincide, las dos cosas.
    """
    if one["time"] and two["time"]:
        minutes = [t.hour * 60 + t.minute for t in (one["time"], two["time"])]
        if abs(minutes[0] - minutes[1]) >= MINUTES_APART:
            return False
    same_sets = bool(one["sets"]) and one["sets"] == two["sets"]
    sure = same_sets and len(one["sets"]) > 1
    partner, rivals = _shared(one["partner"], two["partner"], 1), _shared(one["rivals"], two["rivals"], 2)
    fits = partner is not None and rivals is not None
    if abs((one["day"] - two["day"]).days) == 1:
        return sure and fits and partner + rivals > 0
    if one["day"] != two["day"]:
        return False
    if fits:
        return same_sets or partner + rivals > 0
    return sure and None not in (_shared(_accounts(one["partner"]), _accounts(two["partner"]), 1),
                                 _shared(_accounts(one["rivals"]), _accounts(two["rivals"]), 2))


def written(played_on, sets, partner, rivals):
    """Un entrenamiento escrito en Rendimiento, solo con nombres."""
    names = [[(None, normalize(name))] if name else [] for name in (partner, *rivals)]
    return _view(played_on, None, sets, names[0], [*chain.from_iterable(names[1:])])
