"""Los rivales de un entrenamiento pasan de un texto libre a una lista de uno o dos nombres."""
import re

from django.db import migrations, models


def split_names(apps, schema_editor):
    """«Leo y Dani» o «Leo / Dani» son dos rivales; lo que no se sabe partir en dos queda como uno."""
    recording_model = apps.get_model("performance", "Recording")
    for recording in recording_model.objects.exclude(training_rivals_text="").only("pk", "training_rivals_text"):
        names = [n.strip()[:100] for n in re.split(r"\s*[/,]\s*|\s+y\s+", recording.training_rivals_text) if n.strip()]
        if len(names) > 2:
            names = [recording.training_rivals_text.strip()[:100]]
        recording_model.objects.filter(pk=recording.pk).update(training_rivals=names)


def join_names(apps, schema_editor):
    """Vuelta atrás: los nombres en un solo texto."""
    recording_model = apps.get_model("performance", "Recording")
    for recording in recording_model.objects.exclude(training_rivals=[]).only("pk", "training_rivals"):
        recording_model.objects.filter(pk=recording.pk).update(training_rivals_text=" / ".join(recording.training_rivals)[:200])


class Migration(migrations.Migration):
    """Renombra el texto, crea la lista, reparte los nombres y quita el texto."""

    dependencies = [("performance", "0002_settings_save_pulse")]

    operations = [
        migrations.RenameField("recording", "training_rivals", "training_rivals_text"),
        migrations.AddField("recording", "training_rivals", models.JSONField(blank=True, default=list)),
        migrations.RunPython(split_names, join_names),
        migrations.RemoveField("recording", "training_rivals_text"),
    ]
