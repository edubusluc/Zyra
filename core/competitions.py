"""
Reglas de cada competición: una ficha por competición con todo lo que cambia de una a otra
(número de partidos, puntos de cada partido, convocados mínimos, partido de desempate).

El resto del código no debe dar por hecho ningún número («5 partidos», «3-3-2-2-2»,
«10 convocados»): lo pide a la ficha con ``competition_for``, que la lee del club
(``Club.competition``). Cada club es un «espacio» de una competición; añadir una competición
nueva es añadir su ficha aquí.
"""
from dataclasses import dataclass

from django.utils.translation import gettext_lazy as _


@dataclass(frozen=True)
class Competition:
    """Ficha de reglas de una competición.

    ``game_points`` son los puntos de cada partido en orden de juego (su longitud es el número
    de partidos del enfrentamiento). ``tiebreak_game`` es el partido que decide un empate a
    puntos en los tipos de enfrentamiento sin empate (Reto y Play Off en la SNP); None si la
    competición no puede empatar a puntos. ``divisions`` son las divisiones de sus equipos
    (códigos de ``Team.DIVISIONS``) y ``has_snp`` si sus jugadores tienen puntos SNP (cuenta
    SNP, sincronización, «Completar equipo»).

    ``match_types`` son sus tipos de enfrentamiento competitivo (código de ``Match.match_type``,
    nombre, nombre en plural para los filtros de Estadísticas); el primero es el de por defecto.
    ``league_type`` es el tipo de liga regular, el único con jornada y puntos de liga
    (``league_points``: ganar sin ceder partidos, ganar, perder); None si la competición no tiene.
    ``final_types`` son las fases finales, en las que solo juega quien ha jugado al menos
    ``finals_min_regular`` enfrentamientos de liga esa temporada (reglamento LAPI 8.2).
    ``regular_types`` son los tipos que cuentan como fase regular para esa regla cuando no hay ``league_type``
    (SNP, art. 19.3: Enfrentamiento y Reto; el Reto computa como fase regular). ``decisive_types`` son los tipos
    sin empate en los que decide el partido ``tiebreak_game`` (SNP 12.2: Reto y Play Off); en el resto de tipos la
    clasificación suma puntos y el empate a puntos existe.
    ``ordered_pairs`` dice si el orden de los partidos significa algo (SNP: las parejas se
    alinean por puntos y cada partido vale distinto); en la LAPI las parejas se cruzan por
    sorteo y Estadísticas no muestra el balance por número de partido ni el de 3 y 2 puntos.

    ``neutral_types`` son los tipos que siempre se juegan en una sede fijada por la organización (SNP: Play Off;
    LAPI: Playoffs y Fase final, que son dos tipos distintos):
    no tienen equipo local ni visitante y no cuentan en las estadísticas de Local y visitante.

    ``rules_version`` identifica la edición de la normativa con la que se decide (se guarda en cada análisis de parejas).

    ``max_roster`` es el máximo de jugadores de la plantilla (LAPI 15): al copiar jugadores se avisa
    si se pasa, sin impedirlo. ``no_show`` permite marcar un enfrentamiento como «No presentado» (el que no se presenta
    pierde todos los partidos; no cuenta para jugadores, parejas ni asistencia) y
    ``injury_completes`` hace que un partido acabado por lesión lo gane siempre la pareja sana,
    con sus juegos completados hasta ganar el set y los que falten 6-0 (3-2 queda 3-6, 0-6). Las
    dos competiciones tienen ambas cosas (SNP 12-0, LAPI 3-0). ``pair_no_show`` deja marcar que
    una pareja no se presentó a un partido (normativa SNP 20.2, ``match.pair_no_show``).

    ``countries`` son los países donde se juega (códigos de ``Team.COUNTRIES``): el alta de un equipo
    solo ofrece la competición en esos países; vacío = en todos. ``color`` (hex) es el de su escudo y
    sus etiquetas en el selector de competición; ``full_name`` es su nombre completo. ``divisions`` vacío = la competición no tiene
    divisiones y el alta no las pide.
    """
    code: str
    name: str
    game_points: tuple
    min_call_players: int
    tiebreak_game: int | None
    divisions: tuple = ()
    has_snp: bool = False
    match_types: tuple = ()
    league_type: str | None = None
    league_points: tuple = ()
    final_types: tuple = ()
    finals_min_regular: int = 0
    regular_types: tuple = ()
    decisive_types: tuple = ()
    ordered_pairs: bool = True
    no_show: bool = False
    max_roster: int | None = None
    injury_completes: bool = False
    pair_no_show: bool = False
    countries: tuple = ()
    full_name: str = ""
    color: str = "#B4F100"
    neutral_types: tuple = ()
    rules_version: str = ""

    @property
    def games(self):
        """Partidos por enfrentamiento."""
        return len(self.game_points)

    @property
    def players_per_lineup(self):
        """Jugadores que juegan un enfrentamiento: dos por partido."""
        return 2 * self.games

    @property
    def total_points(self):
        """Puntos en juego en un enfrentamiento."""
        return sum(self.game_points)

    @property
    def regular_match_types(self):
        """Tipos de enfrentamiento que cuentan como fase regular para la regla de las fases finales."""
        return (self.league_type,) if self.league_type else self.regular_types

    def is_decisive(self, match_type):
        """True si un enfrentamiento de este tipo no puede acabar en empate: lo decide el partido ``tiebreak_game``."""
        return match_type in self.decisive_types

    @property
    def has_draws(self):
        """Si un enfrentamiento puede acabar en empate (puntos totales pares: SNP sí, LAPI con tres partidos de 1 punto no)."""
        return self.total_points % 2 == 0

    def plays_in(self, country):
        """True si la competición se juega en ``country`` (código de país; sin países, en todos)."""
        return not self.countries or country in self.countries

    @property
    def default_type(self):
        """Tipo de enfrentamiento por defecto al crear uno."""
        return self.match_types[0][0]

    def type_label(self, code):
        """Nombre del tipo de enfrentamiento ``code`` en esta competición (None si no es suyo)."""
        return next((label for value, label, _plural in self.match_types if value == code), None)

    def league_points_for(self, own, rival):
        """Puntos de liga de un enfrentamiento de liga que acaba ``own``-``rival`` (partidos ganados)."""
        sweep, win, loss = self.league_points
        if own > rival:
            return sweep if rival == 0 else win
        return loss

    def points_for(self, n_game):
        """Puntos que vale el partido número ``n_game`` (empezando en 1)."""
        return self.game_points[n_game - 1]


SNP = Competition(
    code="snp",
    name=_("SNP"),
    game_points=(3, 3, 2, 2, 2),
    min_call_players=10,
    tiebreak_game=3,
    divisions=("future", "500", "1000", "grand_slam"),
    has_snp=True,
    match_types=(
        ("enfrentamiento", _("Enfrentamiento"), _("Enfrentamientos")),
        ("reto", _("Reto"), _("Retos")),
        ("playoff", _("Play Off"), _("Play offs")),
    ),
    # Normativa SNP: el equipo que no se presenta pierde 12-0 (20.3) y un partido acabado por
    # lesión se completa para la pareja rival (15.10).
    no_show=True,
    injury_completes=True,
    pair_no_show=True,
    # Normativa SNP 19.3: para el Playoff Zonal hay que haber jugado al menos 1 enfrentamiento con el
    # equipo (el Reto cuenta como fase regular); 12.2: Reto y Play Off se desempatan por la pareja 3.
    final_types=("playoff",),
    finals_min_regular=1,
    regular_types=("enfrentamiento", "reto"),
    decisive_types=("reto", "playoff"),
    countries=("ES", "MX", "IT", "PT", "SE"),
    neutral_types=("playoff",),
    full_name=_("Series Nacionales de Pádel"),
    color="#DBA400",
    rules_version="snp-2026-27",
)

# Liga LAPI: 3 partidos de 1 punto (al mejor de 3, sin empate posible). En liga, ganar 3-0 da 4
# puntos, ganar 2-1 da 3 y perder 1; en Playoffs y Fase final (Máster, Supercopa) solo juega quien
# ha jugado al menos 2 enfrentamientos de liga con el equipo (reglamento 2026-2027, 8.2).
# Quien no se presenta pierde 3-0 (sus sanciones no se muestran); si una pareja se lesiona, gana la
# otra con los juegos completados. Las parejas se cruzan por sorteo: el orden de los partidos no dice nada.
LAPI = Competition(
    code="lapi",
    name=_("LAPI"),
    game_points=(1, 1, 1),
    min_call_players=6,
    tiebreak_game=None,
    divisions=("lapi_1", "lapi_2", "lapi_3", "lapi_4", "lapi_5"),
    match_types=(
        ("liga", _("Liga"), _("Liga")),
        ("playoff", _("Playoffs"), _("Playoffs")),
        ("fase_final", _("Fase final"), _("Fase final")),
    ),
    league_type="liga",
    league_points=(4, 3, 1),
    final_types=("playoff", "fase_final"),
    finals_min_regular=2,
    ordered_pairs=False,
    neutral_types=("playoff", "fase_final"),
    no_show=True,
    max_roster=15,
    injury_completes=True,
    countries=("ES",),
    full_name=_("Liga Amateur de Pádel Internacional"),
    color="#61E2C9",
    rules_version="lapi-2026-27",
)

COMPETITIONS = {SNP.code: SNP, LAPI.code: LAPI}
CHOICES = [(c.code, c.name) for c in COMPETITIONS.values()]
DEFAULT = SNP


def get_competition(code):
    """Ficha de la competición con código ``code``; la de por defecto si no existe."""
    return COMPETITIONS.get(code, DEFAULT)


def competition_for(obj=None):
    """Ficha de la competición de un club, de un enfrentamiento o de cualquier objeto con ``club``.

    Sin objeto, la de por defecto (SNP). Si el club del objeto no está ya cargado se lee solo su
    competición (una consulta): los listados de muchos enfrentamientos deben pedir la ficha al
    club (``request.club``) una vez y no a cada enfrentamiento.
    """
    if obj is None:
        return DEFAULT
    code = getattr(obj, "competition", None)
    if code is None and hasattr(obj, "club_id"):
        club = obj._state.fields_cache.get("club")
        if club is not None:
            code = club.competition
        elif obj.club_id is not None:
            from core.models import Club
            code = Club.objects.filter(pk=obj.club_id).values_list("competition", flat=True).first()
    return get_competition(code)
