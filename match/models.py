"""Modelos de los partidos del club.

- Match: un enfrentamiento entre dos equipos (uno de ellos, el propio del club).
- Game: cada uno de los 5 partidos por parejas de un enfrentamiento.
- Result: el resultado por sets de un Game.

En los Game solo se guardan los jugadores del propio club, en el lado (local o
visitante) en el que juega su equipo.
"""
from django.conf import settings
from django.db import models
from django.db.models.signals import pre_delete
from django.dispatch import receiver
from players.models import Player, SEASON_START_MONTH, proper_name
from django.core.exceptions import ValidationError
from django.utils.translation import gettext, gettext_lazy as _
from . import outcomes, scoring
import secrets
from urllib.parse import quote

def new_availability_token():
    """Token impredecible (256 bits) para el enlace de disponibilidad de un enfrentamiento."""
    return secrets.token_urlsafe(32)


# Create your models here.

from core.public_id import PublicIdModel
from core.models import Club, REPORT_SCOPES, REPORT_SCOPE_ALL, REPORT_SCOPE_COMPETITIVE
from team.models import Team

class Match(PublicIdModel):
    """Enfrentamiento entre dos equipos del club (uno de ellos, el propio).

    La temporada y la ubicación se rellenan solas al guardar. ``result`` y
    ``result_points`` se fijan al cerrar el acta; ``draft_mode`` es True mientras
    sigue abierta.
    """
    PUBLIC_ID_PREFIX = "MAT"
    club = models.ForeignKey(Club, on_delete=models.CASCADE, related_name='matches')
    local = models.ForeignKey(Team, on_delete=models.PROTECT, related_name='local_matches', null=True, blank=True)
    visiting = models.ForeignKey(Team, on_delete=models.PROTECT, related_name='visiting_matches', null=True, blank=True)
    
    
    POSSIBLE_RESULT = [
        (outcomes.LOCAL_WIN, _("Victoria Local")),
        (outcomes.VISITING_WIN, _("Victoria Visitante")),
        (outcomes.DRAW, _("Empate")),
        (outcomes.NONE, _("Ninguno")),
    ]
    
    ENFRENTAMIENTO = "enfrentamiento"
    RETO = "reto"
    PLAYOFF = "playoff"
    AMISTOSO = "amistoso"
    LIGA = "liga"
    FASE_FINAL = "fase_final"
    # Tipos de un partido competitivo de todas las competiciones (los de cada una, con su nombre,
    # en ``core.competitions``); un amistoso no tiene tipo propio y se guarda como AMISTOSO.
    COMPETITIVE_TYPES = [
        (ENFRENTAMIENTO, _("Enfrentamiento")),
        (RETO, _("Reto")),
        (PLAYOFF, _("Play Off")),
        (LIGA, _("Liga")),
        (FASE_FINAL, _("Fase final")),
    ]
    MATCH_TYPES = COMPETITIVE_TYPES + [(AMISTOSO, _("Amistoso"))]
    # Tipos de eliminatoria sin empate: si quedan empatados a puntos, decide el partido de
    # desempate de la competición (``core.competitions``; el 3 en la SNP).
    NO_DRAW_TYPES = (RETO, PLAYOFF)

    start_date = models.DateField()
    # Hora de inicio (opcional): se muestra junto a la fecha y en el informe.
    start_time = models.TimeField(_("Hora"), null=True, blank=True)
    match_type = models.CharField(_("Tipo de partido"), max_length=15, choices=MATCH_TYPES, default=ENFRENTAMIENTO)
    # Jornada de la liga regular (solo en las competiciones con liga, como la LAPI); opcional.
    round_number = models.PositiveSmallIntegerField(_("Jornada"), null=True, blank=True)
    result = models.CharField(max_length=20, choices=POSSIBLE_RESULT, blank = True, default=outcomes.NONE)
    result_points = models.CharField(max_length=20, blank = True, default=outcomes.NONE)
    draft_mode = models.BooleanField(default=True)
    # Qué partidos cuentan en las estadísticas del informe PDF (se elige al crear el partido).
    report_scope = models.CharField(_("Datos del informe"), max_length=15, choices=REPORT_SCOPES,
                                    default=REPORT_SCOPE_ALL)
    # El informe PDF añade, de los convocados con cuenta enlazada, sus partidos de esta temporada en
    # sus otros espacios (otras competiciones). Se elige al crear el partido.
    report_other_competitions = models.BooleanField(_("Incluir datos de otras competiciones"), default=False)
    season = models.CharField(max_length=9, blank = True, default="NONE")
    # Copia de la ubicación del equipo local al crear el partido. Es una copia, no un enlace: al editar
    # el lugar del equipo solo se actualizan los partidos con el acta abierta que aún tenían el lugar
    # anterior (``match.locations.propagate_team_location``); los cerrados no cambian.
    location = models.CharField(max_length=100, blank=True, default="")
    # Rival de un amistoso que no es un equipo del grupo: solo se guarda su nombre en el
    # propio partido (no se crea ningún equipo) y ese lado (local o visiting) queda vacío.
    rival_name = models.CharField(_("Rival"), max_length=100, blank=True, default="")
    # Partido en una sede fijada por la organización (Play Off de la SNP): no hay equipo local ni visitante
    # a efectos de estadísticas. El equipo propio ocupa el lado local solo para guardar el resultado.
    neutral_venue = models.BooleanField(default=False)
    # «No presentado» (competiciones con ``Competition.no_show``: SNP y LAPI): qué equipo no se
    # presentó. El acta se cierra sin partidos; el que no se presenta pierde todos los puntos.
    NO_SHOW_OWN = "own"
    NO_SHOW_RIVAL = "rival"
    NO_SHOW_CHOICES = [(NO_SHOW_OWN, _("No se presentó el equipo propio")), (NO_SHOW_RIVAL, _("No se presentó el rival"))]
    no_show = models.CharField(_("No presentado"), max_length=5, choices=NO_SHOW_CHOICES, blank=True, default="")
    # Última vez que un capitán reabrió el acta ya cerrada para corregirla (y quién).
    reopened_at = models.DateTimeField(null=True, blank=True)
    reopened_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
    )
    # True si el acta estuvo cerrada alguna vez y se reabrió (reabrir el acta o quitar «No presentado»): desde
    # entonces solo el capitán puede eliminar el enfrentamiento. Aparte de ``reopened_at``, que además decide
    # si se reenvía el correo del resultado (quitar «No presentado» no lo marca porque ese cierre no avisó).
    was_closed = models.BooleanField(default=False)
    # Parejas y resultados que había al marcar «No presentado» (``match.no_show_backup``), para que quitarlo los
    # devuelva. Vacío si no se marcó o ya se restauró.
    no_show_backup = models.JSONField(default=list, blank=True)
    # Token impredecible del enlace de disponibilidad (``call.availability``); el capitán lo regenera.
    availability_token = models.CharField(max_length=64, unique=True, null=True, blank=True, editable=False)

    class Meta:
        indexes = [
            models.Index(fields=["club", "season", "start_date"], name="match_club_season_idx"),
        ]

    def save(self, *args, **kwargs):
        """Rellena la temporada a partir de la fecha y copia la ubicación del equipo local.

        La temporada va del 1 de agosto al 31 de julio (p. ej. '2024-2025'). Solo se asignan si
        están vacías, así que no cambian en guardados posteriores.
        """
        # Asignar la temporada según la fecha de inicio
        if not self.season or self.season == "NONE":
            if self.start_date:
                if self.start_date.month >= SEASON_START_MONTH:  # Agosto o después
                    self.season = f"{self.start_date.year}-{self.start_date.year + 1}"
                else:  # Antes de agosto (enero a julio)
                    self.season = f"{self.start_date.year - 1}-{self.start_date.year}"

        # Valor canónico aunque llegue escrito de otra forma (match/outcomes.py).
        self.result = outcomes.normalize(self.result)

        if not self.location and self.local_id and not self.neutral_venue:
            self.location = self.local.location

        if not self.availability_token:
            self.availability_token = new_availability_token()

        # Llama al método de guardado del padre
        super().save(*args, **kwargs)
    
    @property
    def maps_url(self):
        """Enlace de Google Maps a la ubicación del partido; '' si no tiene."""
        if not self.location:
            return ""
        return "https://www.google.com/maps/search/?api=1&query=" + quote(self.location)

    @property
    def is_neutral(self):
        """True si se juega en una sede neutral (no cuenta como local ni visitante)."""
        return self.neutral_venue

    @property
    def is_friendly(self):
        """True si es un partido amistoso."""
        return self.match_type == self.AMISTOSO

    @property
    def type_label(self):
        """Nombre del tipo de enfrentamiento en su competición («Playoffs» en LAPI, «Play Off» en SNP)."""
        if self.is_friendly:
            return _("Amistoso")
        return self.club.rules.type_label(self.match_type) or self.get_match_type_display()

    @property
    def is_league(self):
        """True si es un enfrentamiento de la liga regular de su competición (con jornada y puntos de liga)."""
        return bool(self.match_type) and self.match_type == self.club.rules.league_type

    @property
    def league_points(self):
        """Puntos de liga del equipo propio en un enfrentamiento de liga cerrado (LAPI: 4, 3 o 1; 0 si no se
        presentó); None si no aplica."""
        if self.draft_mode or not self.is_league:
            return None
        if self.no_show == self.NO_SHOW_OWN:
            return 0  # sin las sanciones del reglamento: Zyra nunca las muestra
        parts = (self.result_points or "").replace("-", "/").split("/")
        if len(parts) != 2 or not all(p.strip().isdigit() for p in parts):
            return None
        local, visiting = (int(p) for p in parts)
        own, rival = (local, visiting) if self.own_is_local else (visiting, local)
        return self.club.rules.league_points_for(own, rival)

    @property
    def no_show_team(self):
        """Nombre del equipo que no se presentó; '' si el enfrentamiento se jugó."""
        if self.no_show == self.NO_SHOW_OWN:
            return self.local_name if self.own_is_local else self.visiting_name
        if self.no_show == self.NO_SHOW_RIVAL:
            return self.rival_label
        return ""

    @property
    def no_draw(self):
        """True si el tipo de partido (Reto o Play Off) no admite empate a puntos."""
        return self.match_type in self.NO_DRAW_TYPES

    @property
    def report_competitive_only(self):
        """True si el informe solo usa partidos competitivos (los amistosos quedan fuera)."""
        return self.report_scope == REPORT_SCOPE_COMPETITIVE

    @property
    def own_is_local(self):
        """True si el equipo propio del club juega como local."""
        return bool(self.local and self.local.is_own)

    @property
    def own_is_visiting(self):
        """True si el equipo propio del club juega como visitante."""
        return bool(self.visiting and self.visiting.is_own)

    @property
    def venue_side(self):
        """'local', 'visiting' o None en sede neutral: el lado que cuenta en las estadísticas de Local y visitante."""
        if self.neutral_venue:
            return None
        return "local" if self.own_is_local else "visiting"

    def _side_name(self, team):
        """Nombre del equipo de un lado; si ese lado está vacío, el rival escrito a mano."""
        return team.name if team else self.rival_name

    @property
    def local_name(self):
        """Nombre del equipo local (o del rival escrito a mano si juega como local)."""
        return self._side_name(self.local)

    @property
    def visiting_name(self):
        """Nombre del equipo visitante (o del rival escrito a mano si juega como visitante)."""
        return self._side_name(self.visiting)

    @property
    def rival_label(self):
        """Nombre del rival del equipo propio, sea del grupo o escrito a mano."""
        return self.visiting_name if self.own_is_local else self.local_name

    def __str__(self):
        """'Local - Visitante'."""
        return f'{self.local_name} - {self.visiting_name}'



class Game(PublicIdModel):
    """Partido por parejas dentro de un enfrentamiento (del 1 al 5).

    Solo se rellenan los jugadores del lado del equipo propio. ``score`` son los
    puntos en juego (3 en los partidos 1 y 2, 2 en el resto) y ``winner`` es
    'Local' o 'Visitante'.
    """
    PUBLIC_ID_PREFIX = "GAM"
    NUMBER_GAME = [
        ("1", "1"),
        ("2", "2"),
        ("3", "3"),
        ("4", "4"),
        ("5", "5"),
    ]

    WINNER = [
        (outcomes.WINNER_LOCAL, "Local"),
        (outcomes.WINNER_VISITING, "Visitante"),
    ]

    SCORE = [
        ("3","3"),
        ("2","2"),
    ]

    match = models.ForeignKey(Match, on_delete=models.CASCADE, related_name='games')
    n_game = models.IntegerField(choices= NUMBER_GAME, null = True)
    # SET_NULL: al eliminar un jugador el partido y su resultado se conservan; su nombre
    # queda guardado en removed_player_names para seguir mostrando la pareja.
    player_1_local = models.ForeignKey(Player, on_delete=models.SET_NULL, related_name='player_1_local', null=True)
    player_2_local = models.ForeignKey(Player, on_delete=models.SET_NULL, related_name='player_2_local', null=True)
    player_1_visiting = models.ForeignKey(Player, on_delete=models.SET_NULL, related_name='player_1_visiting', null=True)
    player_2_visiting = models.ForeignKey(Player, on_delete=models.SET_NULL, related_name='player_2_visiting', null=True)
    # {"player_1_local": "Ana López", ...}: jugadores eliminados que jugaron este partido.
    removed_player_names = models.JSONField(default=dict, blank=True)
    score = models.IntegerField(choices= NUMBER_GAME, null = True)
    winner = models.CharField(max_length=10, null=True)
    draft_mode = models.BooleanField(default=True)
    # «Pareja no presentada» (normativa SNP 20.2, ``Competition.pair_no_show``): qué pareja no se
    # presentó a este partido. No lleva resultado ni jugadores; al cerrar el acta
    # ``match.pair_no_show.apply`` reparte los puntos del enfrentamiento.
    NO_SHOW_OWN, NO_SHOW_RIVAL, NO_SHOW_BOTH = "own", "rival", "both"
    NO_SHOW_CHOICES = [(NO_SHOW_OWN, _("No se presentó nuestra pareja")),
                       (NO_SHOW_RIVAL, _("No se presentó la pareja rival")),
                       (NO_SHOW_BOTH, _("No se presentó ninguna de las dos"))]
    no_show = models.CharField(_("Pareja no presentada"), max_length=5, choices=NO_SHOW_CHOICES, blank=True, default="")

    class Meta:
        constraints = [
            # Cada enfrentamiento tiene como mucho un partido 1, un partido 2... (evita duplicados)
            models.UniqueConstraint(fields=["match", "n_game"], name="unique_game_number_per_match"),
            models.CheckConstraint(check=models.Q(n_game__gte=1, n_game__lte=5) | models.Q(n_game__isnull=True),
                                   name="game_number_between_1_and_5"),
        ]

    def save(self, *args, **kwargs):
        """Valida el partido con clean() antes de guardarlo."""
        self.clean()  # Llamar a la validación antes de guardar
        super().save(*args, **kwargs)


    PLAYER_SLOTS = ("player_1_local", "player_2_local", "player_1_visiting", "player_2_visiting")

    def player_name(self, slot):
        """Nombre del jugador de esa posición, también si ya se ha eliminado."""
        player = getattr(self, slot)
        return str(player) if player else proper_name(self.removed_player_names.get(slot, ""))

    def _pair_label(self, first, second):
        """'Jugador 1 / Jugador 2' de esas dos posiciones; '' si falta alguno."""
        names = [self.player_name(first), self.player_name(second)]
        return " / ".join(names) if all(names) else ""

    @property
    def local_pair_label(self):
        """Nombre de la pareja local ('' si no hay)."""
        return self._pair_label("player_1_local", "player_2_local")

    @property
    def visiting_pair_label(self):
        """Nombre de la pareja visitante ('' si no hay)."""
        return self._pair_label("player_1_visiting", "player_2_visiting")

    @property
    def pair_label(self):
        """Nombre de la pareja propia (solo se guarda la del equipo del club)."""
        return self.local_pair_label or self.visiting_pair_label

    def __str__(self):
        """Enfrentamiento, número de partido y pareja local; si no hay, la pareja visitante."""
        if self.player_1_local:
            return f'{self.match}-{self.n_game}: {self.player_1_local} - {self.player_2_local}'
        else:
            return f'{self.player_1_visiting} - {self.player_2_visiting}'


@receiver(pre_delete, sender=Player)
def keep_name_in_games(sender, instance, **kwargs):
    """Antes de eliminar un jugador guarda su nombre en sus partidos (el FK pasará a NULL)."""
    for slot in Game.PLAYER_SLOTS:
        for game in Game.objects.filter(**{slot: instance}).only("id", "removed_player_names"):
            game.removed_player_names = {**game.removed_player_names, slot: str(instance)}
            # update() en lugar de save(): save() valida el partido y aquí solo cambia el nombre.
            Game.objects.filter(pk=game.pk).update(removed_player_names=game.removed_player_names)


def validate_set_value(value):
    """Validador de campo: los juegos de un set deben estar entre 0 y 30.

    El límite es amplio para admitir un super tie-break en el tercer set; las reglas
    completas de pádel están en match/scoring.py (Result.clean).
    """
    if value < 0 or value > 30:
        raise ValidationError(gettext('El valor debe estar entre 0 y 30.'))


class Result(PublicIdModel):
    """Resultado por sets de un partido (uno por partido); el set 3 es opcional."""
    PUBLIC_ID_PREFIX = "RES"
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name='results')
    result = models.CharField(max_length=100, null = True)
    set1_local = models.IntegerField(validators=[validate_set_value])
    set1_visiting = models.IntegerField(validators=[validate_set_value])
    # set 2 solo puede faltar si el partido acabó por lesión (retired)
    set2_local = models.IntegerField(validators=[validate_set_value], null=True)
    set2_visiting = models.IntegerField(validators=[validate_set_value], null=True)
    set3_local = models.IntegerField(validators=[validate_set_value], null=True)
    set3_visiting = models.IntegerField(validators=[validate_set_value], null=True)
    draft_mode = models.BooleanField(default=True)
    # Partido finalizado por lesión: admite un resultado incompleto; gana quien iba ganando
    retired = models.BooleanField(default=False)
    # Pareja lesionada ('local' o 'visiting') en las competiciones que completan el partido
    # para la pareja sana (``Competition.injury_completes``: SNP y LAPI); vacío en los resultados antiguos.
    INJURED_SIDES = [("local", _("Local")), ("visiting", _("Visitante"))]
    injured_side = models.CharField(_("Pareja lesionada"), max_length=8, choices=INJURED_SIDES, blank=True, default="")
    # Sets finales que no se jugaron: los que se rellenan al completar un partido por lesión (``complete_retired_result``).
    # Cuentan para el marcador y el ganador, pero no para las estadísticas de sets. 0 en los resultados antiguos.
    filled_sets = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [
            # Un solo resultado por partido
            models.UniqueConstraint(fields=["game"], name="unique_result_per_game"),
        ]

    def sets(self):
        """Los tres sets como lista de tuplas (local, visitante); el set 3 puede ser (None, None)."""
        return [
            (self.set1_local, self.set1_visiting),
            (self.set2_local, self.set2_visiting),
            (self.set3_local, self.set3_visiting),
        ]

    @property
    def score_text(self):
        """Los sets jugados en una línea: «6-3 6-4»."""
        return " ".join(f"{local}-{visiting}" for local, visiting in self.sets() if None not in (local, visiting))

    def clean(self):
        """Valida el resultado con las reglas del pádel y normaliza el set 3 no jugado.

        Si acabó por lesión en una competición que lo completa (LAPI), rellena los juegos de la
        pareja sana (``scoring.complete_retired_result``).
        """
        values = [scoring.to_int(v) for pair in self.sets() for v in pair]
        sets = (values[0], values[1]), (values[2], values[3]), (values[4], values[5])
        if self.retired and self.game.match.club.rules.injury_completes:
            entered = tuple(sets)
            sets, self._winner = scoring.complete_retired_result(*sets, injured=self.injured_side)
            # clean() se llama dos veces (formulario y save): la segunda ya recibe el resultado completado y no
            # debe olvidar cuántos sets se rellenaron en la primera.
            if entered != getattr(self, "_completed_sets", None):
                self.filled_sets = scoring.filled_count(entered, sets)
            self._completed_sets = tuple(sets)
        else:
            self.filled_sets = 0
            if not self.retired:
                self.injured_side = ""
            validate = scoring.validate_retired_result if self.retired else scoring.validate_padel_result
            sets, self._winner = validate(*sets)
        (self.set1_local, self.set1_visiting), (self.set2_local, self.set2_visiting), \
            (self.set3_local, self.set3_visiting) = sets

    def determine_winner(self):
        """'Victoria Local' o 'Victoria Visitante'; valida el resultado si aún no se ha hecho."""
        winner = getattr(self, "_winner", None)
        if winner is None:
            self.clean()
            winner = self._winner
        return outcomes.LOCAL_WIN if winner == "local" else outcomes.VISITING_WIN

    def save(self, *args, **kwargs):
        """Valida y normaliza el resultado con clean() antes de guardarlo."""
        self.clean() 
        super().save(*args, **kwargs)
        








class MatchResultDelivery(PublicIdModel):
    """
    Aviso por email del resultado de un enfrentamiento a un miembro del club (uno por enfrentamiento
    y cuenta). Hace de cola, como ``ReportDelivery``: al cerrar el acta se intenta enviar al momento
    y, si falla, ``send_call_reports`` lo reintenta con esperas crecientes. ``result_points`` es el
    marcador avisado: si se reabre el acta y se cierra con otro marcador, la fila vuelve a pendiente
    como corrección (``correction``, con el marcador anterior en ``previous_points``).
    """
    PUBLIC_ID_PREFIX = "MRD"
    PENDING, SENT, FAILED = "pending", "sent", "failed"
    STATUS_CHOICES = [(PENDING, _("Pendiente")), (SENT, _("Enviado")), (FAILED, _("Fallido"))]

    match = models.ForeignKey(Match, on_delete=models.CASCADE, related_name="result_deliveries")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="match_result_deliveries")
    email = models.EmailField()
    result_points = models.CharField(max_length=20, blank=True, default="")
    previous_points = models.CharField(max_length=20, blank=True, default="")
    correction = models.BooleanField(default=False)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["match", "user"], name="unique_match_result_delivery")]
        indexes = [models.Index(fields=["status", "next_attempt_at"])]

    def __str__(self):
        """Enfrentamiento, destinatario y estado del envío."""
        return f"Resultado de {self.match} a {self.email} ({self.get_status_display()})"
