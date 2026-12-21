"""
Validación del modelo de rendimiento contra el historial real de un club.

Para cada enfrentamiento cerrado reconstruye lo que se sabía el día de antes (solo partidos anteriores y los puntos SNP
de entonces) y compara la probabilidad que daba cada modelo a las parejas que de verdad jugaron con lo que ocurrió:
- ``nuevo``: ``match.pairing.rating``;
- ``actual``: la fuerza de pareja de ``match.advisor`` (el recomendador de hoy);
- ``snp``: solo los puntos SNP de los jugadores, sin historial;
- ``club``: la tasa de victorias previa del club para todas las parejas;
- ``medio``: siempre 0,5.
Mide log-loss y Brier (menos es mejor) en total y en los partidos con muestra pequeña (algún jugador con menos
de ``SMALL_SAMPLE`` partidos previos).
"""
import math
from bisect import bisect_left
from dataclasses import dataclass
from types import SimpleNamespace

from data_analyse.pairs import COMPETITIVE, club_game_log
from match import advisor
from players.models import Player, SnpScoreHistory

from .rating import PARAMS, build_model, sigmoid

SMALL_SAMPLE = 3
MODELS = ("nuevo", "actual", "snp", "club", "medio")
EPS = 1e-4


@dataclass
class Metrics:
    """Acumulador de log-loss y Brier."""
    n: int = 0
    logloss: float = 0.0
    brier: float = 0.0

    def add(self, p, won):
        """Suma una predicción ``p`` de victoria y su resultado."""
        p = min(max(p, EPS), 1 - EPS)
        self.n += 1
        self.logloss -= math.log(p) if won else math.log(1 - p)
        self.brier += (p - (1.0 if won else 0.0)) ** 2

    def merge(self, other):
        """Suma otro acumulador."""
        self.n += other.n
        self.logloss += other.logloss
        self.brier += other.brier

    @property
    def mean_logloss(self):
        """Log-loss medio (None sin partidos)."""
        return self.logloss / self.n if self.n else None

    @property
    def mean_brier(self):
        """Brier medio (None sin partidos)."""
        return self.brier / self.n if self.n else None


def new_results():
    """Resultados vacíos: ``{grupo: {modelo: Metrics}}`` con los grupos «todos» y «muestra pequeña»."""
    return {group: {m: Metrics() for m in MODELS} for group in ("todos", "pequeña")}


def merge_results(total, part):
    """Suma ``part`` en ``total`` (los dos con la forma de ``new_results``)."""
    for group, models in part.items():
        for name, metrics in models.items():
            total[group][name].merge(metrics)


def _snp_at(history, date):
    """Último valor de ``history`` (lista cronológica de (fecha, puntos)) en la fecha ``date`` o antes; None si no hay."""
    value = None
    for day, score in history:
        if day > date:
            break
        value = score
    return value


def evaluate_club(club, params=PARAMS, min_history=15, match_type=COMPETITIVE):
    """
    Evalúa el modelo en los enfrentamientos cerrados del club con al menos ``min_history`` partidos previos.
    Devuelve ``(resultados, enfrentamientos)``: la forma de ``new_results`` y cuántos enfrentamientos se han evaluado.
    """
    log = club_game_log(club, match_type=match_type)
    dates = [g["date"] for g in log]
    players = {p.id: p for p in Player.objects.filter(club=club)}
    snp_history = {}
    for row in SnpScoreHistory.objects.filter(player__club=club).order_by("date"):
        snp_history.setdefault(row.player_id, []).append((row.date, row.score))

    by_match = {}
    for g in log:
        by_match.setdefault(g["match_id"], []).append(g)

    results, evaluated = new_results(), 0
    for games in by_match.values():
        day = games[0]["date"]
        history = log[:bisect_left(dates, day)]
        if len(history) < min_history:
            continue
        ids = {pid for g in games for pid in g["pair"] if pid in players}
        stand_ins = [SimpleNamespace(
            id=pid, snp_score=_snp_at(snp_history.get(pid, ()), day), position=players[pid].position,
            short_name=players[pid].short_name) for pid in sorted(ids)]
        own_local = None if games[0].get("neutral") else games[0]["local"]
        season = games[0]["season"]
        model = build_model(history, stand_ins, own_local, season, params)
        snp_only = build_model([], stand_ins, own_local, season, params)
        forms, pairs = advisor.build_forms(history, stand_ins, own_local)
        club_rate = model.base_rate
        evaluated += 1
        for g in games:
            a, b = g["pair"]
            if a not in model.players or b not in model.players:
                continue
            predictions = {
                "nuevo": model.pair(a, b).probability,
                "actual": advisor.get_pair(pairs, forms, a, b).strength,
                "snp": sigmoid(params.beta * (snp_only.pair(a, b).level - 0.5)),
                "club": club_rate,
                "medio": 0.5,
            }
            small = min(model.players[a].games, model.players[b].games) < SMALL_SAMPLE
            for group in ("todos", "pequeña") if small else ("todos",):
                for name, p in predictions.items():
                    results[group][name].add(p, g["won"])
    return results, evaluated


def format_results(results):
    """Tabla de texto con los resultados de ``evaluate_club``/``merge_results`` (log-loss y Brier medios)."""
    lines = []
    for group, models in results.items():
        n = models["nuevo"].n
        lines.append(f"{group}: {n} partidos")
        if not n:
            continue
        for name in MODELS:
            m = models[name]
            lines.append(f"  {name:<7} log-loss {m.mean_logloss:.4f}   Brier {m.mean_brier:.4f}")
    return "\n".join(lines)


# Variantes de ``--grid``: los valores por defecto y un parámetro cada vez, para ver cuál mueve más el resultado.
GRID = (
    ("por defecto", {}),
    ("beta 0,5", {"beta": 0.5}),
    ("beta 1", {"beta": 1.0}),
    ("beta 2", {"beta": 2.0}),
    ("beta 3", {"beta": 3.0}),
    ("prior_k 8", {"prior_k": 8.0, "prior_k_few": 4.0}),
    ("prior_k 12", {"prior_k": 12.0, "prior_k_few": 6.0}),
    ("pair_k 12", {"pair_k": 12.0}),
    ("win_weight 0,3", {"win_weight": 0.3}),
    ("win_weight 0,7", {"win_weight": 0.7}),
    ("half_life 15", {"half_life": 15.0}),
    ("beta 1 + prior_k 8", {"beta": 1.0, "prior_k": 8.0, "prior_k_few": 4.0}),
    ("beta 2 + prior_k 8", {"beta": 2.0, "prior_k": 8.0, "prior_k_few": 4.0}),
)


def evaluate_grid(clubs, min_history=15, match_type=COMPETITIVE, grid=GRID):
    """
    Evalúa cada variante de ``grid`` sobre ``clubs``: ``[(nombre, resultados)]`` en el mismo orden. Los resultados
    de las demás líneas (actual, snp con su beta, club, medio) se recalculan en cada variante, así que
    ``snp`` cambia con la beta y ``actual``, ``club`` y ``medio`` quedan fijos.
    """
    from .rating import with_params
    out = []
    for name, changes in grid:
        total = new_results()
        for club in clubs:
            results, _evaluated = evaluate_club(club, with_params(**changes), min_history, match_type)
            merge_results(total, results)
        out.append((name, total))
    return out


def format_grid(grid_results):
    """Tabla de texto de ``evaluate_grid``: log-loss del modelo nuevo y de solo SNP por variante, todos y muestra pequeña."""
    first = grid_results[0][1]
    lines = [f"Referencias (no dependen de los parámetros): actual {first['todos']['actual'].mean_logloss:.4f}, "
             f"club {first['todos']['club'].mean_logloss:.4f}, medio {first['todos']['medio'].mean_logloss:.4f} (log-loss, todos)",
             f"{'variante':<22} {'nuevo':>8} {'snp':>8} {'nuevo (pequeña)':>16}"]
    for name, results in sorted(grid_results, key=lambda item: item[1]["todos"]["nuevo"].mean_logloss):
        todos, small = results["todos"], results["pequeña"]
        small_ll = small["nuevo"].mean_logloss
        lines.append(f"{name:<22} {todos['nuevo'].mean_logloss:>8.4f} {todos['snp'].mean_logloss:>8.4f} "
                     f"{(f'{small_ll:.4f}' if small_ll is not None else '—'):>16}")
    return "\n".join(lines)
