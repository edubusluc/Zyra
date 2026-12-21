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
