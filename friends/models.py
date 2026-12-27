"""
Modelos de Amigos: perfiles, seguidores y los partidos que una persona apunta y otras aceptan.

Un partido es de quienes lo juegan; la grabación del reloj es solo de su dueño y vive en ``performance``. Por eso esta app **no conoce**
``performance``: ni la importa ni tiene ningún camino hacia una grabación (``friends/tests.py`` lo comprueba).
"""
from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from core.images import connect_photo_cleanup, profile_photo_path
from core.public_id import PublicIdModel

# Puestos de la primera pareja (la de quien apunta el partido, que ocupa el 1) y de la segunda.
PAIRS = ((1, 2), (3, 4))
CREATOR_SLOT, PARTNER_SLOT, RIVAL_SLOTS = 1, 2, (3, 4)
OTHER_SLOTS = (PARTNER_SLOT, *RIVAL_SLOTS)


def turned(sets):
    """Los mismos sets vistos desde la otra pareja."""
    return [[b, a] for a, b in sets]


class FriendProfile(PublicIdModel):
    """
    Perfil de una cuenta en Amigos. Sin fila no hay perfil: nace cuando la persona entra en Amigos y elige si es público o privado.
    Público quiere decir visible para quien tiene cuenta en Zyra, nunca en internet.
    """
    PUBLIC_ID_PREFIX = "PRO"

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="friend_profile")
    public = models.BooleanField()
    # La sube la persona aquí: la de su ficha de jugador es de su equipo y no se copia.
    photo = models.ImageField(upload_to=profile_photo_path, null=True, blank=True)
    # Qué enseña a quien puede ver el perfil. Los datos del reloj no tienen interruptor: nunca se enseñan.
    show_matches = models.BooleanField(default=False)
    show_balance = models.BooleanField(default=False)
    # Enlace o QR para que alguien de fuera le siga. Solo vale el último y caduca.
    link_token = models.CharField(max_length=64, unique=True, null=True, blank=True)
    link_expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        """Cuenta a la que pertenece."""
        return f"Perfil de {self.user}"


connect_photo_cleanup(FriendProfile)


class Follow(models.Model):
    """``follower`` sigue a ``followed``. Sin aceptar es una solicitud a un perfil privado."""
    follower = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    followed = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    accepted = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["follower", "followed"], name="unique_follow"),
            models.CheckConstraint(condition=~models.Q(follower=models.F("followed")), name="follow_not_self"),
        ]

    def __str__(self):
        """Quién sigue a quién."""
        return f"{self.follower} → {self.followed}"


class Block(PublicIdModel):
    """``blocker`` ha bloqueado a ``blocked``: dejan de verse en las dos direcciones."""
    PUBLIC_ID_PREFIX = "BLO"

    blocker = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    blocked = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["blocker", "blocked"], name="unique_block"),
            models.CheckConstraint(condition=~models.Q(blocker=models.F("blocked")), name="block_not_self"),
        ]

    def __str__(self):
        """Quién bloquea a quién."""
        return f"{self.blocker} ✕ {self.blocked}"


class Report(PublicIdModel):
    """Denuncia de una persona, para que la revise el personal. Con motivos cerrados: no hay texto libre."""
    PUBLIC_ID_PREFIX = "DEN"
    IDENTITY, NAME, FAKE_MATCHES, HARASSMENT, OTHER = "identity", "name", "fake_matches", "harassment", "other"
    REASONS = [(IDENTITY, _("Se hace pasar por otra persona")), (NAME, _("Nombre o foto ofensivos")),
               (FAKE_MATCHES, _("Apunta partidos falsos")), (HARASSMENT, _("Me molesta o me acosa")), (OTHER, _("Otro motivo"))]

    reporter = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    reported = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    reason = models.CharField(max_length=20, choices=REASONS)
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        """Motivo y a quién."""
        return f"{self.get_reason_display()}: {self.reported}"


class FriendMatch(PublicIdModel):
    """
    Un partido apuntado por una persona: día, jugadores y resultado. Nada de esto sale del reloj. Sin ``creator``, quien lo apuntó lo
    borró o eliminó su cuenta y lo conservan quienes lo aceptaron; ya nadie puede cambiarlo.
    """
    PUBLIC_ID_PREFIX = "FRM"

    creator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="friend_matches")
    played_on = models.DateField()
    # La hora y el lugar los escribe la persona. Nunca se copian de la grabación: dirían cuándo empezó a medir el reloj.
    start_time = models.TimeField(null=True, blank=True)
    place = models.CharField(max_length=100, blank=True, default="")
    # Pares [primera pareja, segunda pareja].
    sets = models.JSONField(default=list, blank=True)
    # Sube al cambiar el día, el resultado o los jugadores: así nadie acepta algo distinto de lo que vio.
    version = models.PositiveIntegerField(default=1)
    # Quienes dijeron «Yo no jugué»: no se les puede volver a poner en este partido.
    refused = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name="+", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["creator", "-played_on"], name="friendmatch_creator_day_idx")]

    def slot_of(self, user):
        """El puesto (``FriendMatchPlayer``) que ocupa ``user``, o None si no lo juega."""
        return next((p for p in self.players.all() if user.pk and p.user_id == user.pk), None)

    def seen_by(self, user, known=None, hidden=None):
        """
        El partido como le cuenta a ``user``: ``{"sets", "partner", "rivals"}`` desde su lado, con el resultado que aceptó; None si no
        lo jugó o no lo ha aceptado. ``known`` y ``hidden``, como en ``people.match_names``.
        """
        from .people import match_names  # import tardío: people usa estos modelos

        me = self.slot_of(user)
        if me is None or me.counted_on is None:
            return None
        names = match_names(self, user, known, hidden)
        own, other = PAIRS if me.slot in PAIRS[0] else PAIRS[::-1]
        return {"sets": me.from_side(me.counted_sets), "partner": next((names[s] for s in own if s != me.slot and s in names), ""),
                "rivals": [names[s] for s in other if s in names]}

    def __str__(self):
        """Día y quién lo apuntó."""
        return f"{self.played_on:%Y-%m-%d} · {self.creator or '—'}"


class FriendMatchPlayer(models.Model):
    """
    Quién ocupa un puesto del partido: una cuenta o, si no la tiene, el nombre que se escribió. Sin ninguno de los dos, es alguien que
    se quitó o que eliminó su cuenta y sale como «Jugador».
    """
    PENDING, ACCEPTED, DISPUTED = "pending", "accepted", "disputed"
    STATES = [(PENDING, _("Por aceptar")), (ACCEPTED, _("Aceptado")), (DISPUTED, _("Propone otro resultado"))]

    match = models.ForeignKey(FriendMatch, on_delete=models.CASCADE, related_name="players")
    slot = models.PositiveSmallIntegerField()
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    name = models.CharField(max_length=100, blank=True, default="")
    # Solo para cuentas; quien lo apunta lo tiene aceptado siempre.
    state = models.CharField(max_length=10, choices=STATES, blank=True, default="")
    # Desde cuándo espera respuesta: la petición caduca (``services.REQUEST_DAYS``).
    asked_at = models.DateTimeField(null=True, blank=True)
    # Lo que aceptó y le cuenta. Si el partido se corrige, sigue contando esto hasta que responda.
    counted_on = models.DateField(null=True, blank=True)
    counted_sets = models.JSONField(default=list, blank=True)
    # Resultado que propone en lugar del apuntado. Como los demás, en el orden del partido.
    proposed_sets = models.JSONField(default=list, blank=True)
    # Enlace de un solo uso para que ocupe el puesto alguien que aún no tiene cuenta.
    link_token = models.CharField(max_length=64, unique=True, null=True, blank=True)
    link_expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["slot"]
        constraints = [
            models.UniqueConstraint(fields=["match", "slot"], name="unique_friendmatch_slot"),
            models.UniqueConstraint(fields=["match", "user"], condition=models.Q(user__isnull=False), name="unique_friendmatch_user"),
            models.CheckConstraint(condition=models.Q(slot__range=(1, 4)), name="friendmatch_slot_1_to_4"),
        ]

    def from_side(self, sets):
        """Sets del partido vistos desde la pareja de este puesto (y al revés: la operación es la misma)."""
        return [list(pair) for pair in sets] if self.slot in PAIRS[0] else turned(sets)

    def count(self, match):
        """El partido, tal y como está ahora, le cuenta (sin guardar)."""
        self.state, self.counted_on, self.counted_sets, self.proposed_sets = self.ACCEPTED, match.played_on, match.sets, []

    def __str__(self):
        """Puesto y nombre."""
        return f"{self.slot}: {self.name or self.user or '—'}"


class Notice(models.Model):
    """Aviso de Amigos para ``user``: qué ha hecho ``actor``. Solo dice quién y, si es de un partido, de qué día."""
    FOLLOW, FOLLOW_REQUEST, FOLLOW_ACCEPTED = "follow", "follow_request", "follow_accepted"
    MATCH_ADDED, MATCH_CHANGED, MATCH_ACCEPTED, MATCH_LEFT = "match_added", "match_changed", "match_accepted", "match_left"
    PROPOSED, PROPOSAL_ACCEPTED, PROPOSAL_REJECTED = "proposed", "proposal_accepted", "proposal_rejected"
    KINDS = [(k, k) for k in (FOLLOW, FOLLOW_REQUEST, FOLLOW_ACCEPTED, MATCH_ADDED, MATCH_CHANGED, MATCH_ACCEPTED, MATCH_LEFT, PROPOSED,
                              PROPOSAL_ACCEPTED, PROPOSAL_REJECTED)]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    kind = models.CharField(max_length=20, choices=KINDS)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    match = models.ForeignKey(FriendMatch, on_delete=models.CASCADE, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField()
    read = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["user", "-created_at"], name="friends_notice_user_idx")]

    def __str__(self):
        """Tipo y destinatario."""
        return f"{self.kind} · {self.user}"
