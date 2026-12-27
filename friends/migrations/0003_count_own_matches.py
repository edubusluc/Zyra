"""Los partidos ya apuntados cuentan para quien los apuntó, que lo tiene aceptado desde el principio."""
from django.db import migrations


def count_own(apps, schema_editor):
    """Marca como aceptado el puesto de quien apuntó cada partido, con su día y su resultado."""
    players = apps.get_model("friends", "FriendMatchPlayer")
    for player in players.objects.filter(user__isnull=False, state="").select_related("match").iterator():
        player.state, player.counted_on, player.counted_sets = "accepted", player.match.played_on, player.match.sets
        player.save(update_fields=["state", "counted_on", "counted_sets"])


class Migration(migrations.Migration):
    """Va aparte del cambio de columnas: PostgreSQL no admite las dos cosas en la misma transacción."""
    dependencies = [("friends", "0002_shared_matches")]
    operations = [migrations.RunPython(count_own, migrations.RunPython.noop)]
