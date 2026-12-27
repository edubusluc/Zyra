"""Escrituras y consultas de los partidos que apunta una persona."""
from django.db import transaction

from .models import CREATOR_SLOT, PARTNER_SLOT, RIVAL_SLOTS, FriendMatch, FriendMatchPlayer


@transaction.atomic
def save_match(creator, played_on, sets, partner, rivals, match=None):
    """
    Guarda el partido que apunta ``creator`` y lo devuelve; con ``match`` cambia ese. ``sets`` son pares [propios, rivales]. Sin
    resultado ni nombres no hay partido que guardar: devuelve None y borra el que hubiera.
    """
    if not (sets or partner or rivals):
        if match:
            match.delete()
        return None
    match = match or FriendMatch(creator=creator)
    match.played_on, match.sets = played_on, sets
    match.save()
    FriendMatchPlayer.objects.get_or_create(match=match, slot=CREATOR_SLOT, defaults={"user": creator})
    names = dict(zip((PARTNER_SLOT, *RIVAL_SLOTS), (partner, *rivals)))
    names = {slot: name for slot, name in names.items() if name}
    FriendMatchPlayer.objects.filter(match=match).exclude(slot__in=(CREATOR_SLOT, *names)).delete()
    for slot, name in names.items():
        FriendMatchPlayer.objects.update_or_create(match=match, slot=slot, defaults={"name": name})
    return match


def names_played_with(user):
    """Nombres que ``user`` escribió en sus partidos, del más reciente al más antiguo y con su pareja primero (pueden repetirse)."""
    players = FriendMatchPlayer.objects.filter(match__creator=user).exclude(name="") \
        .order_by("-match__played_on", "-match_id", "slot")
    return list(players.values_list("name", flat=True))
