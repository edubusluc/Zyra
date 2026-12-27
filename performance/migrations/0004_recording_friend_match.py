"""Enlace de la grabación con el partido apuntado, que pasa a tener registro propio en ``friends``."""
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    """Solo crea la columna: los datos y el borrado de las antiguas van en migraciones aparte (PostgreSQL no deja mezclarlos)."""

    dependencies = [("friends", "0001_initial"), ("performance", "0003_training_rivals_list")]

    operations = [
        migrations.AddField(
            model_name="recording",
            name="friend_match",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+",
                                    to="friends.friendmatch"),
        ),
    ]
