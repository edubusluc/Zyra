"""
Modelo de rendimiento de jugadores y parejas a partir del historial del club.

Es aritmética determinista, sin dependencias ni acceso a la base de datos: recibe el log de partidos de
``data_analyse.pairs.club_game_log`` (solo con partidos anteriores al enfrentamiento que se analiza) y los
jugadores convocados, y devuelve el nivel de cada uno, su fiabilidad y la probabilidad de ganar de cada pareja.

Ideas:
- Cada partido jugado se resume en ``y`` entre 0 y 1: mitad victoria, mitad reparto de juegos, de modo que un
  6-0 6-0 y un 6-7 6-7 no valen lo mismo aunque ambos sean derrotas (``game_y``).
- El nivel de un jugador parte de sus puntos SNP (a priori, relativo a los convocados) y se mueve hacia lo que
  demuestra en los partidos con un peso proporcional a la muestra: ``(n·evidencia + k·a_priori) / (n + k)``.
- La pareja suma sinergia (lo que rinden juntos por encima de lo que dicen sus niveles) y un pequeño efecto de
  sede y de posiciones complementarias, todo encogido hacia cero cuando hay pocos partidos.
Los parámetros de ``Params`` son valores de partida razonados, no calibrados con datos reales: se ajustan
con el backtest (``match.pairing.backtest``).
"""
import math
from dataclasses import dataclass, field, replace

from match import scoring


@dataclass(frozen=True)
class Params:
    """Parámetros del modelo (ver el docstring del módulo)."""
    win_weight: float = 0.5          # peso de la victoria en y; el resto es el reparto de juegos
    prior_k: float = 4.0             # partidos «de confianza» del a priori SNP
    prior_k_few: float = 2.0         # idem con menos de ``few_games`` partidos (art. 26.4: su ranking sale bajo)
    few_games: int = 4
    prior_span: float = 0.10         # y por desviación típica de puntos SNP
    prior_limit: float = 0.10        # el a priori nunca se aleja más de esto de 0,5
    half_life: float = 8.0           # partidos del jugador tras los cuales una observación pesa la mitad
    old_season: float = 0.6          # peso de las temporadas anteriores
    pair_k: float = 6.0              # partidos juntos de confianza de la sinergia
    venue_k: float = 8.0             # idem del efecto de sede
    complementary: float = 0.01      # efecto de derecha + revés (se apaga con ``complementary_games`` juntos)
    complementary_games: int = 6
    beta: float = 1.0                # logit de ganar por cada unidad de diferencia de nivel (6 y 2 salieron demasiado confiados; 1 fue la mejor del primer --grid, dentro del ruido)
    base_k: float = 6.0              # partidos de confianza de la tasa de victorias del club (0,5)
    min_prior_players: int = 3       # con menos jugadores con puntos no hay a priori relativo


PARAMS = Params()


def logit(p):
    """Logit de una probabilidad (acotada para no salirse de los límites)."""
    p = min(max(p, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def sigmoid(x):
    """Probabilidad de un logit."""
    return 1 / (1 + math.exp(-x))


def _games_of(own, rival):
    """Juegos de un set para el reparto: el set normal tal cual; un súper tie-break decisivo cuenta como un juego."""
    if scoring.is_valid_set(own, rival):
        return own, rival
    return (1, 0) if own > rival else (0, 1)


def game_share(sets):
    """Juegos propios entre juegos totales de los sets jugados (0,5 si no hay sets)."""
    own = rival = 0
    for a, b in sets or ():
        x, y = _games_of(a, b)
        own, rival = own + x, rival + y
    return own / (own + rival) if own + rival else 0.5


def game_y(won, sets, params=PARAMS):
    """
    Rendimiento de un partido desde la pareja del club, de 0 a 1: ``win_weight`` por ganar y el resto por el
    reparto de juegos. Una derrota 0-6 0-6 vale 0; una 6-7 6-7, 0,23; una victoria 7-6 7-6, 0,77; un 6-0 6-0, 1.
    """
    return params.win_weight * (1.0 if won else 0.0) + (1 - params.win_weight) * game_share(sets)


def _weights(count, seasons, season, params):
    """Peso de cada observación (de la más antigua a la más reciente): decae con los partidos y con las temporadas viejas."""
    return [
        0.5 ** ((count - 1 - i) / params.half_life) * (1.0 if s == season else params.old_season)
        for i, s in enumerate(seasons)
    ]


@dataclass
class PlayerRating:
    """Nivel de un jugador: a priori SNP, evidencia de sus partidos y la mezcla con su fiabilidad."""
    id: int
    games: int = 0
    n_eff: float = 0.0
    evidence: float = None        # y medio ponderado de sus partidos (None sin partidos)
    prior: float = 0.5
    has_snp: bool = False
    level: float = 0.5
    reliability: float = 0.0
    venue_adj: float = 0.0


@dataclass
class PairRating:
    """Nivel y probabilidad de ganar de una pareja."""
    key: tuple
    games: int
    synergy: float
    venue_adj: float
    complementarity: float
    level: float
    probability: float
    reliability: float


@dataclass
class Model:
    """Ratings de los convocados y probabilidad de ganar de cualquier pareja entre ellos."""
    players: dict
    params: Params
    base_rate: float
    positions: dict
    pair_obs: dict = field(default_factory=dict)
    _cache: dict = field(default_factory=dict)

    def pair(self, a, b):
        """``PairRating`` de la pareja de los jugadores ``a`` y ``b`` (ids), con caché."""
        key = (a, b) if a < b else (b, a)
        if key not in self._cache:
            self._cache[key] = self._rate_pair(key)
        return self._cache[key]

    def _rate_pair(self, key):
        """Calcula el nivel de la pareja: media de niveles + sinergia + sede + complementariedad."""
        p, a, b = self.params, self.players[key[0]], self.players[key[1]]
        mean = (a.level + b.level) / 2
        ys, weights = self.pair_obs.get(key, ([], []))
        n = sum(weights)
        synergy = 0.0
        if n:
            observed = sum(w * y for w, y in zip(weights, ys)) / n
            synergy = n / (n + p.pair_k) * (observed - mean)
        sides = {self.positions.get(key[0]), self.positions.get(key[1])}
        comp = 0
        if sides == {"Derecha", "Revés"}:
            comp = 1
        elif len(sides) == 1 and sides <= {"Derecha", "Revés"}:
            comp = -1
        comp *= p.complementary * max(0.0, 1 - len(ys) / p.complementary_games)
        venue = (a.venue_adj + b.venue_adj) / 2
        level = mean + synergy + venue + comp
        probability = sigmoid(p.beta * (level - 0.5) + logit(self.base_rate))
        return PairRating(key, len(ys), synergy, venue, comp, level, probability,
                          (a.reliability + b.reliability) / 2)


def _prior_levels(players, params):
    """A priori de cada jugador a partir de sus puntos SNP relativos a los demás: ``{id: (y, tiene_puntos)}``."""
    scored = {p.id: p.snp_score for p in players if p.snp_score}
    out = {p.id: (0.5, False) for p in players}
    if len(scored) < params.min_prior_players:
        return out
    mean = sum(scored.values()) / len(scored)
    sd = math.sqrt(sum((v - mean) ** 2 for v in scored.values()) / len(scored))
    if sd == 0:
        return {pid: (0.5, True) if pid in scored else value for pid, value in out.items()}
    for pid, value in scored.items():
        z = (value - mean) / sd
        out[pid] = (0.5 + max(-params.prior_limit, min(params.prior_limit, params.prior_span * z)), True)
    return out


def build_model(log, players, own_local, season, params=PARAMS):
    """
    Modelo para los ``players`` convocados con el historial ``log`` (partidos anteriores, en orden cronológico).

    ``own_local`` es True/False según jueguen en casa o fuera (None en sede neutral: sin efecto de sede) y
    ``season`` la temporada del enfrentamiento (las anteriores pesan ``old_season``). Cada jugador necesita
    ``id``, ``snp_score`` y ``position``.
    """
    players = list(players)
    wanted = {p.id for p in players}
    priors = _prior_levels(players, params)

    player_obs = {pid: [] for pid in wanted}    # (y, temporada, en la sede)
    pair_obs = {}
    wins = total = 0
    for g in log:
        y = game_y(g["won"], g.get("sets"), params)
        same_venue = own_local is not None and not g.get("neutral") and g["local"] == own_local
        wins, total = wins + bool(g["won"]), total + 1
        for pid in g["pair"]:
            if pid in wanted:
                player_obs[pid].append((y, g["season"], same_venue))
        if g["pair"][0] in wanted and g["pair"][1] in wanted:
            entry = pair_obs.setdefault(g["pair"], ([], [], []))
            entry[0].append(y)
            entry[1].append(g["season"])
    base_rate = (wins + 0.5 * params.base_k) / (total + params.base_k)

    ratings = {}
    for p in players:
        obs = player_obs[p.id]
        prior, has_snp = priors[p.id]
        r = PlayerRating(p.id, games=len(obs), prior=prior, has_snp=has_snp, level=prior)
        if obs:
            weights = _weights(len(obs), [o[1] for o in obs], season, params)
            r.n_eff = sum(weights)
            r.evidence = sum(w * o[0] for w, o in zip(weights, obs)) / r.n_eff
            k = params.prior_k_few if len(obs) < params.few_games else params.prior_k
            r.level = (r.n_eff * r.evidence + k * prior) / (r.n_eff + k)
            # La fiabilidad no sube porque el a priori pese menos: se mide siempre contra ``prior_k``
            r.reliability = r.n_eff / (r.n_eff + params.prior_k)
            venue = [o[0] for o in obs if o[2]]
            if venue and own_local is not None:
                overall = sum(o[0] for o in obs) / len(obs)
                r.venue_adj = len(venue) / (len(venue) + params.venue_k) * (sum(venue) / len(venue) - overall)
        ratings[p.id] = r

    weighted = {}
    for key, (ys, seasons) in ((k, (v[0], v[1])) for k, v in pair_obs.items()):
        weighted[key] = (ys, _weights(len(ys), seasons, season, params))
    return Model(ratings, params, base_rate, {p.id: p.position for p in players}, weighted)


def with_params(**changes):
    """Copia de los parámetros por defecto con ``changes`` aplicados (para probar variantes en el backtest)."""
    return replace(PARAMS, **changes)
