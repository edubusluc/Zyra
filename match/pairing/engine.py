"""
Motor de formación de parejas: dado el historial del club y los convocados de un enfrentamiento, busca la alineación
que más puntos esperados da (o la que más probabilidad tiene de ganar en Reto y Play Off), valora alternativas con
otro perfil y devuelve un resultado serializable con los datos con los que decidió.

Capas:
- Restricciones obligatorias (``match.advisor.PairForm.order_key``): las parejas se ordenan por la suma de puntos SNP
  con los desempates de la normativa (art. 15.1); el orden es una consecuencia de quién juega con quién, nunca una
  decisión. Quién puede ser convocado (art. 19.3) ya lo comprueba la convocatoria.
- Modelo de rendimiento (``match.pairing.rating``): nivel de cada jugador y pareja con su fiabilidad.
- Objetivo según el tipo de enfrentamiento (``match.advisor.points_first``, art. 12.2) y búsqueda exhaustiva sobre todas
  las parejas posibles de los convocados (hasta ``MAX_POOL``; con más se toman los de mayor nivel).

La función principal, ``analyse``, es pura: no accede a la base de datos. ``match.pairing.store`` carga los datos y guarda el resultado.
Misma entrada, mismo resultado (los desempates y la simulación de robustez son deterministas).
"""
import hashlib
import json
import math
import random
from dataclasses import dataclass
from itertools import combinations

from match import advisor

from .rating import PARAMS, build_model, logit, sigmoid

ENGINE_VERSION = 1
MAX_POOL = 12                 # con más convocados se consideran los 12 de mayor nivel
SMALL_SAMPLE = 3              # partidos por debajo de los cuales la muestra de un jugador es pequeña
COMPLETE_SHARE = 0.6          # modo «completo»: al menos este % de los convocados con SMALL_SAMPLE partidos o más
ALTERNATIVE_TOLERANCE = 0.03  # una alternativa no puede dar más de este % de los puntos en juego menos que la mejor
MIN_CHANGED_PAIRS = 2         # una alternativa cambia al menos dos parejas
SNP_STALE_DAYS = 7            # los puntos SNP más viejos que esto se avisan
ORDER_MARGIN = 0.02           # suma SNP entre parejas vecinas más cercana que esto: el orden es sensible a los puntos
SIMULATIONS = 200
LEVEL_NOISE = 0.25            # desviación del nivel de un jugador sin fiabilidad en la simulación de robustez
EQUIVALENT_TOLERANCE = 0.02   # alineaciones a menos de este % de los puntos en juego de la mejor se consideran equivalentes

STRATEGY_BEST, STRATEGY_BALANCE, STRATEGY_REINFORCE, STRATEGY_CHEMISTRY = "best", "balance", "reinforce", "chemistry"
MODE_INITIAL, MODE_BUILDING, MODE_COMPLETE = "initial", "building", "complete"


@dataclass(frozen=True)
class Player:
    """Jugador convocado."""
    id: int
    name: str
    snp_score: float
    position: str


@dataclass(frozen=True)
class Inputs:
    """Todo lo que necesita el análisis (sin acceso a la base de datos)."""
    comp: object                 # ficha de la competición
    match_type: str
    own_local: object            # True/False o None en sede neutral
    season: str
    players: tuple              # Player
    log: tuple                   # partidos anteriores de ``club_game_log``
    snp_updated: object = None   # fecha de la última actualización de puntos SNP de los convocados (date o None)
    today: object = None         # fecha de hoy, para avisar de puntos viejos
    seed: int = 0                # semilla de la simulación (por convocatoria)


def inputs_hash(inputs):
    """Huella de los datos de entrada: dos análisis con la misma huella dan lo mismo."""
    data = {
        "comp": inputs.comp.code, "rules": inputs.comp.rules_version, "type": inputs.match_type,
        "local": inputs.own_local, "season": inputs.season, "engine": ENGINE_VERSION,
        "players": [(p.id, p.snp_score, p.position) for p in inputs.players],
        "log": [(g["pair"], g["won"], g["season"], g.get("sets"), g["local"], g.get("neutral")) for g in inputs.log],
    }
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


def _spread(values):
    """Desviación típica (0 con menos de dos valores)."""
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    return math.sqrt(sum((v - mean) ** 2 for v in values) / len(values))


def _mode(model, players):
    """Modo según los datos: inicial (nadie con partidos), en construcción o completo."""
    with_history = sum(model.players[p.id].games >= SMALL_SAMPLE for p in players)
    if not any(model.players[p.id].games for p in players):
        return MODE_INITIAL
    return MODE_COMPLETE if with_history >= COMPLETE_SHARE * len(players) else MODE_BUILDING


def _pair_info(model, comp, a, b, snp):
    """Datos de una pareja posible: clave de orden oficial, probabilidad, nivel y su ``PairRating``."""
    rating = model.pair(a, b)
    points = sorted((snp[a], snp[b]))
    order = (round(points[0] + points[1], 1), points[1], points[0], rating.level) if comp.has_snp else (rating.level,)
    return order, rating


def _candidates(model, inputs, pool):
    """
    Todas las alineaciones posibles con los jugadores de ``pool``: lista de diccionarios con las parejas en orden de
    juego, y los números con los que se comparan. Determinista.
    """
    comp, size = inputs.comp, inputs.comp.players_per_lineup
    decisive = comp.is_decisive(inputs.match_type)
    by_points = advisor.points_first(comp, inputs.match_type)
    snp = {p.id: p.snp_score or 0 for p in inputs.players}
    info = {}
    for a, b in combinations(sorted(pool), 2):
        info[(a, b)] = info[(b, a)] = _pair_info(model, comp, a, b, snp)
    out = []
    for group in combinations(sorted(pool), size):
        for template in advisor._templates(size):
            items = sorted((info[(group[i], group[j])] for i, j in template), key=lambda x: x[0], reverse=True)
            ratings = [x[1] for x in items]
            win, expected = advisor.win_probability([r.probability for r in ratings], comp, decisive)
            out.append({
                "pairs": tuple(r.key for r in ratings), "ratings": ratings, "win": win, "expected": expected,
                "rank": (expected, win) if by_points else (win, expected),
                "spread": _spread([r.level for r in ratings]),
                "top": sum(r.level for r in ratings[:2]),
                "together": sum(min(r.games, 6) for r in ratings) + sum(1 for r in ratings if r.synergy > 0),
                "stable": tuple(sorted(r.key for r in ratings)),
            })
    return out


def _best(candidates, key):
    """El mejor de ``candidates`` por ``key`` (mayor) y, a igualdad, el de claves de jugador más pequeñas."""
    return max(candidates, key=lambda c: (key(c), tuple(-x for pair in c["stable"] for x in pair)))


def _alternatives(best, candidates, comp):
    """
    Hasta dos alternativas con otro perfil que cambian al menos ``MIN_CHANGED_PAIRS`` parejas y no pierden más de
    ``ALTERNATIVE_TOLERANCE`` de los puntos en juego: más equilibrada, con las dos primeras parejas reforzadas y
    con las parejas más rodadas.
    """
    keys = set(best["pairs"])
    floor = best["expected"] - ALTERNATIVE_TOLERANCE * comp.total_points
    near = [c for c in candidates
            if c is not best and len(set(c["pairs"]) - keys) >= MIN_CHANGED_PAIRS and c["expected"] >= floor]
    chosen = []
    strategies = [(STRATEGY_BALANCE, lambda c: -c["spread"])]
    if comp.ordered_pairs:
        strategies.append((STRATEGY_REINFORCE, lambda c: c["top"]))
    strategies.append((STRATEGY_CHEMISTRY, lambda c: c["together"]))
    for strategy, metric in strategies:
        pool = [c for c in near if all(c["stable"] != o["stable"] for _s, o in chosen)]
        if not pool or len(chosen) == 2:
            continue
        pick = _best(pool, lambda c: (metric(c), c["rank"]))
        # Solo vale si el perfil es de verdad distinto al de la mejor
        if metric(pick) > metric(best) or strategy == STRATEGY_CHEMISTRY and metric(pick) >= metric(best):
            chosen.append((strategy, pick))
    return chosen


def _robustness(model, inputs, lineups):
    """
    Porcentaje de simulaciones (con el nivel de cada jugador variando según su fiabilidad) en las que la primera
    alineación da tantos puntos esperados como cualquier otra de ``lineups``; None si no hay con qué compararla.
    """
    if len(lineups) < 2:
        return None
    comp, params = inputs.comp, model.params
    decisive = comp.is_decisive(inputs.match_type)
    rng = random.Random(inputs.seed)
    noise = {pid: LEVEL_NOISE * (1 - r.reliability) for pid, r in model.players.items()}
    wins = 0
    for _ in range(SIMULATIONS):
        delta = {pid: rng.gauss(0, sd) for pid, sd in noise.items()}
        scores = []
        for lineup in lineups:
            probs = []
            for rating in lineup["ratings"]:
                a, b = rating.key
                level = rating.level + (delta[a] + delta[b]) / 2
                probs.append(sigmoid(params.beta * (level - 0.5) + logit(model.base_rate)))
            win, expected = advisor.win_probability(probs, comp, decisive)
            scores.append((expected, win) if advisor.points_first(comp, inputs.match_type) else (win, expected))
        wins += scores[0] >= max(scores)
    return round(wins / SIMULATIONS, 2)


def _render(candidate, strategy, key, best, model, called_ids, snp):
    """Una alineación como diccionario serializable."""
    comp_values = candidate["comp_values"]
    pairs = []
    for slot, rating in enumerate(candidate["ratings"], start=1):
        a, b = rating.key
        pairs.append({
            "ids": [a, b], "slot": slot, "value": comp_values[slot - 1],
            "snp_sum": round(snp[a] + snp[b], 1), "level": round(rating.level, 4),
            "reliability": round(rating.reliability, 2), "games_together": rating.games,
            "synergy": round(rating.synergy, 4),
        })
    playing = {pid for pair in candidate["pairs"] for pid in pair}
    return {
        "key": key, "strategy": strategy, "pairs": pairs,
        "expected": round(candidate["expected"], 2), "win": round(candidate["win"], 3),
        "delta_expected": round(candidate["expected"] - best["expected"], 2),
        "spread": round(candidate["spread"], 4),
        "bench": [pid for pid in called_ids if pid not in playing],
        "changed_pairs": len(set(candidate["pairs"]) - set(best["pairs"])),
    }


def analyse(inputs):
    """
    Analiza una convocatoria y devuelve un diccionario serializable (ver el docstring del módulo): estado,
    modo, objetivo, jugadores con su nivel, alineaciones (la mejor «A» y hasta dos alternativas), avisos y
    cuántas combinaciones se han valorado. Con menos convocados de los que hacen falta devuelve estado ``insufficient``.
    """
    comp = inputs.comp
    players = list(inputs.players)
    ids = [p.id for p in players]
    model = build_model(inputs.log, [_Adapter(p) for p in players], inputs.own_local, inputs.season, PARAMS)
    snp = {p.id: p.snp_score or 0 for p in players}
    result = {
        "engine_version": ENGINE_VERSION, "rules_version": comp.rules_version, "status": "ok",
        "competition": comp.code, "match_type": inputs.match_type,
        "objective": "points" if advisor.points_first(comp, inputs.match_type) else "win",
        "decisive": comp.is_decisive(inputs.match_type),
        "mode": _mode(model, players), "club_games": len(inputs.log),
        "snp_updated": inputs.snp_updated.isoformat() if inputs.snp_updated else None,
        "players": [{
            "id": p.id, "name": p.name, "snp": p.snp_score, "games": model.players[p.id].games,
            "level": round(model.players[p.id].level, 4), "reliability": round(model.players[p.id].reliability, 2),
            "has_snp": model.players[p.id].has_snp, "small_sample": model.players[p.id].games < SMALL_SAMPLE,
        } for p in players],
        "warnings": [], "lineups": [], "considered": 0, "robustness": None,
        "baseline_expected": None, "gain_vs_baseline": None, "equivalent": False,
    }
    if len(players) < comp.players_per_lineup:
        result["status"] = "insufficient"
        return result

    warnings = result["warnings"]
    if comp.has_snp:
        if not any(p.snp_score for p in players):
            warnings.append("no_snp")
        elif any(not p.snp_score for p in players):
            warnings.append("some_snp_missing")
        if inputs.snp_updated and inputs.today and (inputs.today - inputs.snp_updated).days > SNP_STALE_DAYS:
            warnings.append("snp_stale")
    pool = ids
    if len(players) > MAX_POOL:
        pool = [p.id for p in sorted(players, key=lambda p: (-model.players[p.id].level, -(p.snp_score or 0), p.id))[:MAX_POOL]]
        warnings.append("pool_trimmed")

    candidates = _candidates(model, inputs, pool)
    for c in candidates:
        c["comp_values"] = comp.game_points
    best = _best(candidates, lambda c: c["rank"])
    alternatives = _alternatives(best, candidates, comp)
    result["considered"] = len(candidates)
    # Referencia absoluta: los puntos esperados de un reparto cualquiera (media de todas las combinaciones)
    baseline = sum(c["expected"] for c in candidates) / len(candidates)
    result["baseline_expected"] = round(baseline, 2)
    result["gain_vs_baseline"] = round(best["expected"] - baseline, 2)

    chosen = [best] + [c for _s, c in alternatives]
    result["robustness"] = _robustness(model, inputs, chosen)
    result["equivalent"] = bool(alternatives) and all(
        best["expected"] - c["expected"] <= EQUIVALENT_TOLERANCE * comp.total_points for _s, c in alternatives)
    result["lineups"] = [_render(best, STRATEGY_BEST, "A", best, model, ids, snp)] + [
        _render(c, strategy, key, best, model, ids, snp) for key, (strategy, c) in zip("BC", alternatives)]

    if comp.ordered_pairs and comp.has_snp:
        sums = [p["snp_sum"] for p in result["lineups"][0]["pairs"]]
        boundary = comp.game_points.index(min(comp.game_points)) if len(set(comp.game_points)) > 1 else None
        if boundary and sums[boundary - 1] and (sums[boundary - 1] - sums[boundary]) / sums[boundary - 1] < ORDER_MARGIN:
            warnings.append("order_sensitive")
    return result


class _Adapter:
    """Presenta un ``Player`` del motor con los atributos que pide ``rating.build_model``."""

    def __init__(self, player):
        """Copia id, puntos SNP y posición de ``player``."""
        self.id, self.snp_score, self.position = player.id, player.snp_score, player.position
