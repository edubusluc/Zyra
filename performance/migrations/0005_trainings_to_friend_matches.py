"""El resultado y los nombres de cada entrenamiento salen de la fila del pulso y pasan a un partido de ``friends``."""
from django.db import migrations
from django.utils import timezone

from core.public_id import new_public_id


def move_out(apps, schema_editor):
    """Crea un partido por cada entrenamiento que tenga resultado o nombres y apunta la grabación a él."""
    recording_model = apps.get_model("performance", "Recording")
    match_model, player_model = apps.get_model("friends", "FriendMatch"), apps.get_model("friends", "FriendMatchPlayer")
    fields = ("pk", "user_id", "started_at", "training_sets", "training_partner", "training_rivals")
    for recording in recording_model.objects.filter(kind="training", friend_match=None).only(*fields):
        partner, rivals = recording.training_partner, recording.training_rivals[:2]
        if not (recording.training_sets or partner or rivals):
            continue
        match = match_model.objects.create(public_id=new_public_id("FRM"), creator_id=recording.user_id, sets=recording.training_sets,
                                           played_on=timezone.localtime(recording.started_at).date())
        player_model.objects.create(match=match, slot=1, user_id=recording.user_id)
        for slot, name in zip((2, 3, 4), (partner, *rivals)):
            if name:
                player_model.objects.create(match=match, slot=slot, name=name)
        recording_model.objects.filter(pk=recording.pk).update(friend_match=match)


def move_back(apps, schema_editor):
    """Vuelta atrás: copia los datos en la grabación y borra esos partidos."""
    recording_model = apps.get_model("performance", "Recording")
    match_model = apps.get_model("friends", "FriendMatch")
    for recording in recording_model.objects.exclude(friend_match=None).select_related("friend_match"):
        match = recording.friend_match
        names = dict(match.players.values_list("slot", "name"))
        recording_model.objects.filter(pk=recording.pk).update(
            training_sets=match.sets, training_partner=names.get(2, ""), training_rivals=[names[s] for s in (3, 4) if s in names],
            friend_match=None)
        match_model.objects.filter(pk=match.pk).delete()


class Migration(migrations.Migration):
    """Mueve los datos en los dos sentidos."""

    dependencies = [("performance", "0004_recording_friend_match")]

    operations = [migrations.RunPython(move_out, move_back)]
