"""
Presentación del análisis de parejas (``match.pairing.engine``) en el informe, la pantalla de parejas y la API.

El análisis guardado solo contiene datos (ids, números, avisos como códigos). Los textos se componen aquí al
leerlo, en el idioma de quien lo mira, así que cambiar una frase no obliga a recalcular nada. No se muestran
porcentajes de victoria por pareja: el análisis solo afirma lo que el historial permite sostener (el orden oficial
por suma SNP, los puntos esperados, el nivel de cada pareja y cuánto se fía el modelo de ese nivel).
"""
from django.utils.translation import gettext as _

from . import engine

RELIABILITY_STEPS = 4       # puntos con los que se dibuja la fiabilidad (1 a 4)
ROBUST_OK = 0.8             # a partir de aquí la recomendación se considera estable
LEVEL_SCALE = 100           # el nivel interno (0-1) se enseña de 0 a 100


def strategy_title(strategy):
    """Nombre corto del perfil de una alineación."""
    return {
        engine.STRATEGY_BEST: _("Recomendada"),
        engine.STRATEGY_BALANCE: _("Más equilibrada"),
        engine.STRATEGY_REINFORCE: _("Con los partidos de 3 puntos reforzados"),
        engine.STRATEGY_CHEMISTRY: _("Con las parejas más rodadas"),
    }.get(strategy, "")


def reliability_dots(reliability):
    """Fiabilidad (0-1) en 1..``RELIABILITY_STEPS`` puntos llenos."""
    return max(1, min(RELIABILITY_STEPS, round(reliability * RELIABILITY_STEPS)))


def _points(value):
    """Puntos con un decimal sin ceros sobrantes ('5,2', '5')."""
    return f"{value:.1f}".rstrip("0").rstrip(".").replace(".", ",") if value % 1 else f"{int(value)}"


def _explain(lineup, analysis, comp, names):
    """Dos a cuatro frases (lista) que justifican ``lineup`` con los datos del análisis (sin porcentajes por pareja)."""
    sentences = []
    pairs = lineup["pairs"]
    if lineup["key"] == "A":
        if analysis["objective"] == "points":
            gain = analysis["gain_vs_baseline"]
            sentences.append(_("Es el reparto con más puntos esperados: %(exp)s de %(total)s%(gain)s.") % {
                "exp": _points(lineup["expected"]), "total": comp.total_points,
                "gain": (_(" (%(g)s más que un reparto medio)") % {"g": _points(gain)}) if gain and gain > 0 else ""})
        else:
            sentences.append(_("Es el reparto con más opciones de ganar la eliminatoria, con %(exp)s puntos esperados "
                               "de %(total)s.") % {"exp": _points(lineup["expected"]), "total": comp.total_points})
    else:
        detail = {
            engine.STRATEGY_BALANCE: _("Alternativa que cambia %(n)s parejas para repartir el nivel de forma más pareja "
                                       "entre los partidos."),
            engine.STRATEGY_REINFORCE: _("Alternativa que cambia %(n)s parejas para reforzar los dos partidos de 3 puntos, "
                                         "que valen la mitad de la eliminatoria."),
            engine.STRATEGY_CHEMISTRY: _("Alternativa que cambia %(n)s parejas para apostar por parejas que ya han jugado "
                                         "juntas."),
        }.get(lineup["strategy"], _("Alternativa que cambia %(n)s parejas."))
        sentences.append(detail % {"n": lineup["changed_pairs"]})
        loss = -lineup["delta_expected"]
        if loss <= engine.EQUIVALENT_TOLERANCE * comp.total_points:
            sentences.append(_("Da prácticamente los mismos puntos esperados que la A."))
        else:
            sentences.append(_("Da %(d)s puntos esperados menos que la A.") % {"d": _points(round(loss, 1))})
    if comp.has_snp and comp.ordered_pairs and len(pairs) > 1 and lineup["key"] == "A":
        first, second = pairs[0], pairs[1]
        sentences.append(_("%(pair1)s y %(pair2)s tienen la mayor suma de puntos SNP (%(s1)s y %(s2)s), así que "
                           "disputan los dos partidos de 3 puntos.") % {
            "pair1": names(first), "pair2": names(second), "s1": _points(first["snp_sum"]), "s2": _points(second["snp_sum"])})
    together = max(pairs, key=lambda p: p["games_together"])
    if lineup["key"] == "A" or lineup["strategy"] == engine.STRATEGY_CHEMISTRY:
        if together["games_together"]:
            sentences.append(_("%(pair)s es la pareja más rodada (%(n)s partidos juntos).") % {
                "pair": names(together), "n": together["games_together"]})
        elif lineup["key"] == "A":
            sentences.append(_("Ninguna pareja tiene partidos juntos, así que el reparto se apoya en el nivel de cada "
                               "jugador."))
    return sentences


def lineups(analysis, called, comp):
    """
    Alineaciones del análisis listas para mostrar: lista de diccionarios ``key``, ``title``, ``strategy``,
    ``expected``, ``delta_expected``, ``rows`` (``n``, ``value``, ``players`` con los dos ``Player``, ``label``,
    ``snp_sum``, ``level``, ``reliability``, ``dots``, ``games_together``), ``bench`` (``Player``) y ``explanation``.
    Vacía si el análisis no existe o no hay convocados suficientes.
    """
    if not analysis or analysis.get("status") != "ok":
        return []
    by_id = {p.id: p for p in called}

    def names(pair):
        """'Jugador A / Jugador B' de una pareja del análisis."""
        return " / ".join(by_id[i].short_name for i in pair["ids"])

    out = []
    for lineup in analysis["lineups"]:
        rows = []
        for pair in lineup["pairs"]:
            a, b = (by_id[i] for i in pair["ids"])
            rows.append({
                "n": pair["slot"], "value": pair["value"], "players": (a, b), "label": f"{a.short_name} / {b.short_name}",
                "snp_sum": pair["snp_sum"], "level": round(pair["level"] * LEVEL_SCALE),
                "reliability": pair["reliability"], "dots": reliability_dots(pair["reliability"]),
                "games_together": pair["games_together"],
            })
        reasons = _explain(lineup, analysis, comp, names)
        out.append({
            "key": lineup["key"], "strategy": lineup["strategy"],
            "title": _("Alineación %(letter)s · %(title)s") % {"letter": lineup["key"], "title": strategy_title(lineup["strategy"])},
            "expected": lineup["expected"], "delta_expected": lineup["delta_expected"], "win": lineup["win"],
            "rows": rows, "bench": [by_id[i] for i in lineup["bench"] if i in by_id],
            "changed_pairs": lineup["changed_pairs"],
            "equivalent": -lineup["delta_expected"] <= engine.EQUIVALENT_TOLERANCE * comp.total_points,
            "reasons": reasons, "explanation": " ".join(reasons),
        })
    return out


def warning_text(code):
    """Frase de un aviso del análisis (códigos de ``engine.analyse``); vacía si el código no se conoce."""
    return {
        "no_snp": _("Ningún convocado tiene puntos SNP: el orden de los partidos no se puede comprobar."),
        "some_snp_missing": _("A algún convocado le faltan los puntos SNP: cuentan como cero al ordenar las parejas."),
        "snp_stale": _("Los puntos SNP de los convocados se actualizaron hace más de %(days)s días.")
        % {"days": engine.SNP_STALE_DAYS},
        "pool_trimmed": _("Con tantos convocados solo se han valorado los %(n)s de mayor nivel.") % {"n": engine.MAX_POOL},
        "order_sensitive": _("Dos parejas vecinas tienen una suma SNP casi igual: un pequeño cambio de puntos cambiaría "
                             "el orden de los partidos."),
    }.get(code, "")


def summary(analysis, comp):
    """
    Resumen del análisis para el informe: ``gain`` (puntos esperados sobre un reparto medio), ``total``,
    ``equivalent``, ``equivalent_text``, ``mode_text``, ``quality`` (frase sobre los datos), ``robust`` (frase o
    None) y ``warnings`` (frases). Vacío si no hay análisis.
    """
    if not analysis or analysis.get("status") != "ok":
        return {}
    players = analysis["players"]
    solid = sum(1 for p in players if not p["small_sample"])
    letters = _("A y B")
    robustness = analysis["robustness"]
    return {
        "gain": analysis["gain_vs_baseline"], "total": comp.total_points, "mode": analysis["mode"], "considered": analysis["considered"],
        "robust_pct": None if analysis["robustness"] is None else round(analysis["robustness"] * 100),
        "levels": {p["id"]: round(p["level"] * LEVEL_SCALE) for p in players},
        "level_range": (min(round(p["level"] * LEVEL_SCALE) for p in players) - 5,
                        max(round(p["level"] * LEVEL_SCALE) for p in players) + 5), "equivalent": analysis["equivalent"],
        "equivalent_text": (_("Las alineaciones %(letters)s dan prácticamente los mismos puntos esperados: elegir entre "
                              "ellas es cuestión de preferencias, no de rendimiento.") % {"letters": letters})
        if analysis["equivalent"] else "",
        "mode_text": {
            engine.MODE_INITIAL: _("Todavía no hay partidos del club con estos jugadores: la propuesta se apoya en los "
                                   "puntos SNP y mejorará con los resultados."),
            engine.MODE_BUILDING: _("Hay pocos partidos de varios convocados: la propuesta es orientativa."),
            engine.MODE_COMPLETE: _("Hay historial suficiente de la mayoría de los convocados."),
        }[analysis["mode"]],
        "quality": _("Datos: %(games)s partidos previos del club · %(solid)s de %(total)s convocados con %(min)s partidos o "
                     "más.") % {"games": analysis["club_games"], "solid": solid, "total": len(players),
                                "min": engine.SMALL_SAMPLE},
        "robust": None if robustness is None else (
            _("La recomendación se mantiene en el %(pct)s %% de las simulaciones con niveles algo distintos.")
            % {"pct": round(robustness * 100)} if robustness >= ROBUST_OK else
            _("La recomendación cambia con facilidad si varían un poco los niveles estimados: hay alternativas muy "
              "parecidas.")),
        "warnings": [t for t in (warning_text(c) for c in analysis["warnings"]) if t],
    }
