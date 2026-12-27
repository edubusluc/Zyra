"""Quita de la grabación el resultado y los nombres, que ya están en su partido, y evita que dos grabaciones usen el mismo."""
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    """Borra las tres columnas y añade la restricción."""

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("friends", "0001_initial"),
        ("performance", "0005_trainings_to_friend_matches"),
    ]

    operations = [
        migrations.RemoveField("recording", "training_sets"),
        migrations.RemoveField("recording", "training_partner"),
        migrations.RemoveField("recording", "training_rivals"),
        migrations.AddConstraint(
            model_name="recording",
            constraint=models.UniqueConstraint(condition=models.Q(("friend_match__isnull", False)), fields=("user", "friend_match"),
                                               name="unique_recording_user_friend"),
        ),
    ]
