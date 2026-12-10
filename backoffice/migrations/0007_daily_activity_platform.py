from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    """Plataforma (web/app) en la actividad diaria y desglose por plataforma en el resumen diario."""

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("backoffice", "0006_mass_email_queue"),
    ]

    operations = [
        migrations.AddField(
            model_name="dailyactivity", name="platform",
            field=models.CharField(choices=[("web", "Web"), ("app", "App"), ("unknown", "Sin clasificar")], default="unknown", max_length=7),
        ),
        migrations.RemoveConstraint(model_name="dailyactivity", name="unique_daily_activity"),
        migrations.AddConstraint(
            model_name="dailyactivity",
            constraint=models.UniqueConstraint(fields=("user", "date", "platform"), name="unique_daily_activity_platform"),
        ),
        *[
            migrations.AddField(model_name="dailymetric", name=f"{period}_{kind}", field=models.PositiveIntegerField(default=0))
            for period in ("dau", "wau", "mau") for kind in ("web", "app", "both")
        ],
    ]
