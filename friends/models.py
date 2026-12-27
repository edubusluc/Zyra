"""
Modelos de Amigos: los partidos que una persona apunta por su cuenta.

Un partido es de quienes lo juegan; la grabación del reloj es solo de su dueño y vive en ``performance``. Por eso esta app **no conoce**
``performance``: ni la importa ni tiene ningún camino hacia una grabación (``friends/tests.py`` lo comprueba).
"""
from django.conf import settings
from django.db import models

from core.public_id import PublicIdModel

# Puestos de la primera pareja (la de quien apunta el partido, que ocupa el 1) y de la segunda.
PAIRS = ((1, 2), (3, 4))
CREATOR_SLOT, PARTNER_SLOT, RIVAL_SLOTS = 1, 2, (3, 4)


class FriendMatch(PublicIdModel):
    """Un partido apuntado por una persona: día, jugadores y resultado. Nada de esto sale del reloj."""
    PUBLIC_ID_PREFIX = "FRM"

    creator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="friend_matches")
    played_on = models.DateField()
    # Pares [primera pareja, segunda pareja].
    sets = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["creator", "-played_on"], name="friendmatch_creator_day_idx")]

    def seen_by(self, user):
        """El partido desde el lado de ``user``: ``{"sets", "partner", "rivals"}``; None si no lo jugó."""
        players = {p.slot: p for p in self.players.all()}
        slot = next((s for s, p in players.items() if p.user_id == user.pk), None)
        if slot is None:
            return None
        own, other = PAIRS if slot in PAIRS[0] else PAIRS[::-1]
        partner = next((players[s].name for s in own if s != slot and s in players), "")
        return {"sets": [[a, b] if own == PAIRS[0] else [b, a] for a, b in self.sets], "partner": partner,
                "rivals": [players[s].name for s in other if s in players]}

    def __str__(self):
        """Día y quién lo apuntó."""
        return f"{self.played_on:%Y-%m-%d} · {self.creator}"


class FriendMatchPlayer(models.Model):
    """Quién ocupa un puesto del partido: una cuenta o, si no la tiene, el nombre que se escribió."""
    match = models.ForeignKey(FriendMatch, on_delete=models.CASCADE, related_name="players")
    slot = models.PositiveSmallIntegerField()
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    name = models.CharField(max_length=100, blank=True, default="")

    class Meta:
        ordering = ["slot"]
        constraints = [
            models.UniqueConstraint(fields=["match", "slot"], name="unique_friendmatch_slot"),
            models.UniqueConstraint(fields=["match", "user"], condition=models.Q(user__isnull=False), name="unique_friendmatch_user"),
            models.CheckConstraint(condition=models.Q(slot__range=(1, 4)), name="friendmatch_slot_1_to_4"),
        ]

    def __str__(self):
        """Puesto y nombre."""
        return f"{self.slot}: {self.name or self.user}"
