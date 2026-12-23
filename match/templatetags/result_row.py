"""Etiqueta de plantilla de la fila de un partido en los formularios de resultados."""
from django import template

register = template.Library()


def short_name(name):
    """Nombre con la inicial del primer nombre: «Carlos Vega Molina» → «C. Vega Molina» (para el móvil)."""
    first, _sep, rest = name.partition(" ")
    return f"{first[0]}. {rest}" if rest else name


@register.inclusion_tag("includes/result_row.html", takes_context=True)
def result_row(context, game, values, errors=(), prefix="", has_result=False, has_saved_result=False):
    """
    Fila de marcador de ``game``: los dos equipos con sus casillas, el ganador y sus incidencias.

    La usan «Poner resultados» (``prefix`` ``gN_`` y pareja no presentada) y el resultado de un solo
    partido (sin prefijo). Los campos que envía son los de siempre: ``setN_local``/``setN_visiting``,
    ``retired``, ``injured_side`` y ``no_show``. La lógica en vivo está en static/js/result-form.js.
    """
    match, rules = game.match, game.match.club.rules
    sides = []
    for key, team, name, label in (("local", match.local, match.local_name, game.local_pair_label),
                                   ("visiting", match.visiting, match.visiting_name, game.visiting_pair_label)):
        own = bool(team and team.is_own)
        sides.append({
            "key": key, "team": team, "name": name, "own": own, "pair": label, "no_show": "own" if own else "rival",
            "players": [{"full": p, "short": short_name(p)} for p in label.split(" / ")] if label else [],
            "sets": [{"n": n, "name": f"{prefix}set{n}_{key}", "value": values.get(f"set{n}_{key}", "")} for n in (1, 2, 3)],
        })
    return {
        "request": context.get("request"), "game": game, "match": match, "rules": rules, "sides": sides, "values": values,
        "errors": errors, "prefix": prefix, "has_result": has_result, "has_saved_result": has_saved_result,
        "own_side": next((i for i, side in enumerate(sides) if side["own"]), ""), "with_no_show": bool(prefix) and rules.pair_no_show,
    }
